/** The cost stop: the real Durable Object class against a fake container, storage and clock. No network. */
import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { beforeEach, mock, test } from "node:test";

// `cloudflare:workers` exists only in the Workers runtime.
const stub = "export class DurableObject { constructor(ctx, env) { this.ctx = ctx; this.env = env; } }";
registerHooks({
  resolve: (name, context, next) =>
    name === "cloudflare:workers"
      ? { url: `data:text/javascript,${encodeURIComponent(stub)}`, shortCircuit: true }
      : next(name, context),
});
const { DashboardDO, default: worker } = await import("../src/index.ts");
const { isBot } = await import("../src/visitors.ts");
const { COST_LIMIT_USD, INSTANCE, TICK_MS, USD_PER_SECOND } = await import("../src/meter.ts");

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;
const START = Date.UTC(2026, 11, 30, 12);

globalThis.scheduler = { wait: async () => {} };

const CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36";
const PAGE = { "user-agent": CHROME, "sec-fetch-mode": "navigate" };
const request = (path, headers, method = "GET") => new Request(`https://dashboard.test${path}`, { method, headers });

/** One end of a WebSocket: `send` delivers to the other end. */
class Socket extends EventTarget {
  accept() {}
  send(data) {
    this.peer.dispatchEvent(Object.assign(new Event("message"), { data }));
  }
  close() {}
}
function pair() {
  const [a, b] = [new Socket(), new Socket()];
  a.peer = b;
  b.peer = a;
  return [a, b];
}
let browser; // the browser's end of the last session
globalThis.WebSocketPair = function () {
  const [client, server] = pair();
  browser = client;
  return { 0: client, 1: server };
};

function world() {
  const data = new Map();
  const w = { alarm: null, starts: 0, ranMs: 0, startedAt: 0, destroyFails: false, healthy: true };
  const container = {
    running: false,
    images: { base: "image" },
    start(options) {
      assert.deepEqual(options?.instance ?? INSTANCE, INSTANCE, "started with a size other than the priced one");
      assert.notEqual(w.alarm, null, "the container started without an alarm");
      this.running = true;
      w.starts++;
      w.startedAt = Date.now();
    },
    async destroy() {
      if (w.destroyFails) throw new Error("destroy failed");
      if (this.running) w.ranMs += Date.now() - w.startedAt;
      this.running = false;
    },
    async setInactivityTimeout() {},
    getTcpPort: () => ({
      fetch: async (url) => {
        if (!container.running || !w.healthy) throw new Error("not listening");
        if (url.endsWith("/_stcore/stream")) {
          const [worker, app] = pair();
          w.app = app;
          return { status: 200, headers: {}, webSocket: worker };
        }
        return new Response("ok");
      },
    }),
  };
  const storage = {
    kv: { get: (k) => structuredClone(data.get(k)), put: (k, v) => data.set(k, structuredClone(v)), delete: (k) => data.delete(k) },
    get: async (k) => data.get(k),
    put: async (k, v) => void data.set(k, v),
    getAlarm: async () => w.alarm,
    setAlarm: async (t) => void (w.alarm = t),
    deleteAlarm: async () => void (w.alarm = null),
  };
  w.container = container;
  w.env = { CF_VERSION_METADATA: { id: "v1" } };
  w.boot = async () => {
    let blocked;
    w.object = new DashboardDO({ container, storage, blockConcurrencyWhile: (f) => (blocked = f()) }, w.env);
    await blocked;
  };
  w.visit = () => w.object.fetch(request("/", PAGE));
  /** Open a page and its session, as a browser does. */
  w.open = async () => {
    await w.visit();
    await w.object.fetch(request("/_stcore/stream", { "user-agent": CHROME, "sec-fetch-mode": "websocket" }));
  };
  /** Move the clock, firing each alarm when due. */
  w.pass = async (ms, visitEvery = 0) => {
    const end = Date.now() + ms;
    let nextVisit = visitEvery ? Date.now() + visitEvery : Infinity;
    for (;;) {
      const next = Math.min(w.alarm ?? Infinity, nextVisit);
      if (next > end) break;
      mock.timers.setTime(Math.max(next, Date.now()));
      if (next === nextVisit) {
        nextVisit += visitEvery;
        await w.visit();
      } else {
        w.alarm = null;
        await w.object.alarm().catch(() => {});
      }
    }
    mock.timers.setTime(end);
  };
  w.cost = () => ((w.ranMs + (container.running ? Date.now() - w.startedAt : 0)) / 1000) * USD_PER_SECOND;
  return w;
}

let w;
beforeEach(async () => {
  mock.timers.reset();
  mock.timers.enable({ apis: ["Date"], now: START });
  mock.method(console, "log", () => {});
  mock.method(console, "error", () => {});
  w = world();
  await w.boot();
});

test("the price is the published rate for 1/2 vCPU, 2 GiB and 4 GB", () => {
  assert.ok(Math.abs(USD_PER_SECOND - 0.00001528) < 1e-12);
});

test("constant traffic stops the container just under the limit, and visits do not restart it", async () => {
  assert.equal((await w.visit()).status, 200);
  await w.pass(2 * DAY, 4 * MINUTE);
  assert.equal(w.container.running, false);
  assert.equal(w.starts, 1);
  assert.ok(w.cost() < COST_LIMIT_USD && w.cost() > COST_LIMIT_USD - 0.01, `cost ${w.cost()}`);
  const response = await w.visit();
  assert.equal(response.status, 503);
  assert.match(await response.text(), /paused.*\$2 cost limit.*2027-01-31/);
  assert.equal(w.alarm, null);
});

test("no 31-day period passes the limit over 75 days of constant traffic", async () => {
  await w.visit();
  const daily = [];
  for (let day = 0; day < 75; day++) {
    const before = w.cost();
    await w.pass(DAY, 4 * MINUTE);
    daily.push(w.cost() - before);
  }
  for (let i = 0; i + 31 <= daily.length; i++) {
    const sum = daily.slice(i, i + 31).reduce((a, b) => a + b, 0);
    // The days here start at noon and the meter's at midnight UTC: the hardest case for a day-based meter.
    assert.ok(sum < COST_LIMIT_USD, `31 days from ${i}: ${sum}`);
  }
  assert.ok(w.starts > 1, "it starts again when old usage leaves the window");
});

test("an idle container stops after 5 minutes and costs nothing after that", async () => {
  await w.visit();
  await w.pass(DAY);
  assert.equal(w.container.running, false);
  assert.ok(w.ranMs >= 5 * MINUTE && w.ranMs <= 7 * MINUTE, `ran ${w.ranMs / MINUTE} min`);
  assert.equal(w.alarm, null);
  assert.equal((await w.visit()).status, 200);
});

test("usage survives restarts of the Durable Object and deploys", async () => {
  await w.visit();
  for (let i = 0; i < 40; i++) {
    await w.pass(60 * MINUTE, 4 * MINUTE);
    w.env = { CF_VERSION_METADATA: { id: `v${i + 2}` } };
    await w.boot();
  }
  assert.equal(w.container.running, false);
  assert.ok(w.cost() < COST_LIMIT_USD, `cost ${w.cost()}`);
  assert.equal((await w.visit()).status, 503);
});

test("a container already running when the limit is first deployed gets metered", async () => {
  w.alarm = 1;
  w.container.start();
  w.alarm = null;
  await w.boot();
  assert.equal(w.alarm, START + TICK_MS);
});

test("a container that never becomes ready is still metered and stopped", async () => {
  w.healthy = false;
  assert.equal((await w.visit()).status, 503);
  await w.pass(DAY);
  assert.equal(w.container.running, false);
});

test("a failed stop is retried on the next alarm", async () => {
  await w.visit();
  w.destroyFails = true;
  await w.pass(38 * 60 * MINUTE, 4 * MINUTE).catch(() => {});
  assert.equal(w.container.running, true);
  w.destroyFails = false;
  await w.pass(2 * MINUTE);
  assert.equal(w.container.running, false);
});

test("an open but unused tab does not keep the container awake, and cannot wake it", async () => {
  await w.open();
  await w.pass(DAY);
  assert.equal(w.container.running, false);
  assert.ok(w.ranMs <= 7 * MINUTE, `ran ${w.ranMs / MINUTE} min`);
  // What the tab keeps sending by itself, and what Telegram still sends.
  for (const r of [
    request("/_stcore/health", { "user-agent": CHROME, "sec-fetch-mode": "cors" }),
    request("/_stcore/stream", { "user-agent": CHROME, "sec-fetch-mode": "websocket" }),
    request("/", { ...PAGE, "sec-purpose": "prefetch;prerender" }),
    request("/webhook/x", { "user-agent": CHROME }, "POST"),
  ]) {
    assert.equal((await w.object.fetch(r)).status, 503);
  }
  assert.equal(w.starts, 1);
  assert.equal((await w.visit()).status, 200);
  assert.equal(w.starts, 2);
});

test("a tab polling a running container does not keep it awake", async () => {
  await w.visit();
  for (let i = 0; i < 20 && w.container.running; i++) {
    await w.pass(MINUTE / 2);
    await w.object.fetch(request("/_stcore/health", { "user-agent": CHROME, "sec-fetch-mode": "cors" }));
  }
  assert.equal(w.container.running, false);
});

test("session messages keep the container awake, for at most 30 minutes per session", async () => {
  await w.open();
  for (let i = 0; i < 29; i++) {
    await w.pass(MINUTE);
    browser.send("rerun");
  }
  assert.equal(w.container.running, true);
  for (let i = 0; i < 10; i++) {
    await w.pass(MINUTE);
    browser.send("rerun");
  }
  assert.equal(w.container.running, false);
  assert.ok(w.ranMs <= 37 * MINUTE, `ran ${w.ranMs / MINUTE} min`);
});

test("a slow answer leaves its reader five more minutes", async () => {
  await w.open();
  browser.send("question");
  await w.pass(4 * MINUTE);
  w.app.send("answer");
  await w.pass(4 * MINUTE);
  assert.equal(w.container.running, true);
  await w.pass(3 * MINUTE);
  assert.equal(w.container.running, false);
});

test("robots.txt and bots are answered without the container", async () => {
  let reached = 0;
  const env = { DASHBOARD_DO: { getByName: () => ({ fetch: async () => (reached++, new Response("page")) }) } };
  const robots = await worker.fetch(request("/robots.txt", { "user-agent": "Googlebot/2.1" }), env);
  assert.equal(robots.status, 200);
  assert.match(await robots.text(), /Disallow: \/\n/);
  assert.equal((await worker.fetch(request("/", { ...PAGE, "user-agent": "GPTBot/1.2" }), env)).status, 403);
  assert.equal(reached, 0);
  assert.equal((await worker.fetch(request("/", PAGE), env)).status, 200);
  assert.equal(reached, 1);
});

test("bots are told apart from browsers", () => {
  const bot = (agent) => isBot(request("/", agent ? { "user-agent": agent } : {}));
  for (const agent of [
    "",
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (compatible; AhrefsBot/7.0; +http://ahrefs.com/robot/)",
    "facebookexternalhit/1.1",
    "curl/8.9.1",
    "python-requests/2.32",
  ])
    assert.equal(bot(agent), true, agent);
  for (const agent of [
    CHROME,
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 14; CUBOT KINGKONG X) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64; rv:145.0) Gecko/20100101 Firefox/145.0",
  ])
    assert.equal(bot(agent), false, agent);
});
