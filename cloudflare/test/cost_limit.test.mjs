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
const { DashboardDO } = await import("../src/index.ts");
const { COST_LIMIT_USD, TICK_MS, USD_PER_SECOND } = await import("../src/meter.ts");

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;
const START = Date.UTC(2026, 11, 30, 12);

globalThis.scheduler = { wait: async () => {} };

function world() {
  const data = new Map();
  const w = { alarm: null, starts: 0, ranMs: 0, startedAt: 0, destroyFails: false, healthy: true };
  const container = {
    running: false,
    images: { base: "image" },
    start() {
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
      fetch: async () => {
        if (!container.running || !w.healthy) throw new Error("not listening");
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
  w.visit = () => w.object.fetch(new Request("https://dashboard.test/"));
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

test("the price is the published standard-1 rate", () => {
  assert.ok(Math.abs(USD_PER_SECOND - 0.00002056) < 1e-12);
});

test("constant traffic stops the container just under the limit, and visits do not restart it", async () => {
  assert.equal((await w.visit()).status, 200);
  await w.pass(2 * DAY, 5 * MINUTE);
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
    await w.pass(DAY, 10 * MINUTE);
    daily.push(w.cost() - before);
  }
  for (let i = 0; i + 31 <= daily.length; i++) {
    const sum = daily.slice(i, i + 31).reduce((a, b) => a + b, 0);
    // The days here start at noon and the meter's at midnight UTC: the hardest case for a day-based meter.
    assert.ok(sum < COST_LIMIT_USD, `31 days from ${i}: ${sum}`);
  }
  assert.ok(w.starts > 1, "it starts again when old usage leaves the window");
});

test("an idle container stops after 15 minutes and costs nothing after that", async () => {
  await w.visit();
  await w.pass(DAY);
  assert.equal(w.container.running, false);
  assert.ok(w.ranMs >= 15 * MINUTE && w.ranMs <= 17 * MINUTE, `ran ${w.ranMs / MINUTE} min`);
  assert.equal(w.alarm, null);
  assert.equal((await w.visit()).status, 200);
});

test("usage survives restarts of the Durable Object and deploys", async () => {
  await w.visit();
  for (let i = 0; i < 40; i++) {
    await w.pass(60 * MINUTE, 5 * MINUTE);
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
  await w.pass(28 * 60 * MINUTE, 5 * MINUTE).catch(() => {});
  assert.equal(w.container.running, true);
  w.destroyFails = false;
  await w.pass(2 * MINUTE);
  assert.equal(w.container.running, false);
});
