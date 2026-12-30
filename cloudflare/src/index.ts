/**
 * Worker in front of the TikTok Operation dashboard container (fictional simulation).
 *
 * Every request, including Streamlit's WebSocket, goes to one container instance. The container gets the database
 * URLs and API keys from Worker secrets at start; nothing secret is in the image or the repository.
 * The instance sleeps after 5 minutes without use, and only opening a page wakes it, so the first visit after that waits
 * while it starts. An open but unused tab, bots and other automatic requests neither keep it awake nor wake it.
 * It is stopped, and not started again, while its estimated cost is at the limit in meter.ts.
 */
import { DurableObject } from "cloudflare:workers";
import { COST_LIMIT_USD, CostMeter, INSTANCE, TICK_MS, WINDOW_DAYS } from "./meter.ts";
import { isBot, opensPage, ROBOTS_TXT } from "./visitors.ts";

interface Env {
  /** Legacy application (`default` scheduling, deprecated). Kept only for rollback; it receives no traffic. */
  /** Live application (`durable_object` scheduling). */
  DASHBOARD_DO: DurableObjectNamespace<DashboardDO>;
  SUPABASE_DB_READONLY_URL?: string;
  SUPABASE_DB_AGENT_URL?: string;
  GOV_API_KEY?: string;
  GOV_REVIEWER_KEY?: string;
  /** n8n (Ask the agents). See deploy/n8n_bootstrap.py. */
  GOV_WEBHOOK_KEY?: string;
  N8N_ENCRYPTION_KEY?: string;
  GEMINI_API_KEY?: string;
  GEMINI_API_KEY_1?: string;
  GEMINI_API_KEY_2?: string;
  GEMINI_API_KEY_3?: string;
  GEMINI_API_KEY_4?: string;
  GEMINI_API_KEY_5?: string;
  CF_VERSION_METADATA?: WorkerVersionMetadata;
}

const PASSED = [
  "SUPABASE_DB_READONLY_URL",
  "SUPABASE_DB_AGENT_URL",
  "GOV_API_KEY",
  "GOV_REVIEWER_KEY",
  "GOV_WEBHOOK_KEY",
  "N8N_ENCRYPTION_KEY",
  "GEMINI_API_KEY",
  "GEMINI_API_KEY_1",
  "GEMINI_API_KEY_2",
  "GEMINI_API_KEY_3",
  "GEMINI_API_KEY_4",
  "GEMINI_API_KEY_5",
] as const;

/** Only the listed runtime secrets reach the container, and only when set. */
function runtimeEnv(env: Env): Record<string, string> {
  const out: Record<string, string> = {};
  for (const name of PASSED) {
    const value = env[name];
    if (value) out[name] = value;
  }
  return out;
}

const PORT = 8501;
/** Not lower than the longest wait for an answer in Ask the agents (TIMEOUT_S in dashboard/queries/agent_chat.py). */
const INACTIVITY_TIMEOUT_MS = 5 * 60 * 1000;
/** A session older than this no longer keeps the container awake. Reloading the page starts a new one. */
const SESSION_MAX_MS = 30 * 60 * 1000;
const CONTAINER_VERSION_KEY = "containerVersion"; // Worker version that started the running container
const LAST_ACTIVITY_KEY = "lastActivity"; // time of the last page opened or session message
const ACTIVITY_WRITE_MS = 10 * 1000; // do not write the time for every message
const READY_ATTEMPTS = 300; // x 200 ms wait (+ up to 1 s per try): Streamlit cold start is usually 5-20 s.
/**
 * Live class on the `durable_object` scheduling policy, using the Durable Object Container API directly.
 * It starts the container on the first request, waits for Streamlit's health endpoint, then proxies every request,
 * including Streamlit's WebSocket, to port 8501.
 *
 * While the container runs, an alarm fires every minute to meter its cost and stop it at the limit. The alarm keeps
 * the Durable Object active, so the inactivity timeout alone would never stop an idle container: the alarm does that
 * too, and the timeout stays as a backstop in case the alarms stop.
 */
export class DashboardDO extends DurableObject<Env> {
  private starting: Promise<void> | undefined;
  private readonly meter: CostMeter;

  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    this.meter = new CostMeter(ctx.storage.kv, INACTIVITY_TIMEOUT_MS + TICK_MS);
    const container = ctx.container;
    // A Durable Object restarted by a deploy starts without a timeout, so set it again.
    if (container?.running) {
      void ctx.blockConcurrencyWhile(async () => {
        this.meter.start(Date.now());
        if ((await ctx.storage.getAlarm()) === null) await ctx.storage.setAlarm(Date.now() + TICK_MS);
        await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS);
      });
    }
  }

  async fetch(request: Request): Promise<Response> {
    if (this.meter.limitReached(Date.now())) {
      if (this.ctx.container?.running) await this.stop("cost limit reached");
      return this.paused();
    }
    if (opensPage(request)) this.touch();
    // A tab left open reconnects by itself for as long as it is open. Only a person opening a page starts the container.
    else if (!this.ctx.container?.running) return text("The dashboard is asleep. Reload the page to wake it.", 503);
    if (!(await this.ready())) {
      if (this.meter.limitReached(Date.now())) return this.paused();
      return text("The dashboard is starting. Reload in a few seconds.", 503, { "retry-after": "5" });
    }

    // The runtime presents "Host: container" to the container whatever the URL says; deploy/start.sh allows the public
    // origin in Streamlit so its WebSocket origin check still passes.
    const response = await this.ctx.container!.getTcpPort(PORT).fetch(request.url.replace("https:", "http:"), request);
    if (!response.webSocket) return response;
    const opened = Date.now();
    return bridge(response, () => {
      if (Date.now() - opened < SESSION_MAX_MS) this.touch();
    });
  }

  /** Every minute while the container runs: charge the time, then stop it if it is at the cost limit or idle. */
  async alarm(): Promise<void> {
    // Schedule the next run first, so a failure below cannot leave a running container unmetered.
    await this.ctx.storage.setAlarm(Date.now() + TICK_MS);
    const now = Date.now();
    const running = this.ctx.container?.running ?? false;
    this.meter.settle(now, running);
    if (!running) {
      // A request may be starting the container right now; its next alarm finds it running.
      if (!this.starting) await this.ctx.storage.deleteAlarm();
      return;
    }
    if (this.meter.limitReached(now)) await this.stop("cost limit reached");
    else if (now - (this.ctx.storage.kv.get<number>(LAST_ACTIVITY_KEY) ?? 0) >= INACTIVITY_TIMEOUT_MS) await this.stop("idle");
  }

  private touch(): void {
    const now = Date.now();
    if (now - (this.ctx.storage.kv.get<number>(LAST_ACTIVITY_KEY) ?? 0) >= ACTIVITY_WRITE_MS) {
      this.ctx.storage.kv.put(LAST_ACTIVITY_KEY, now);
    }
  }

  /** Stop the container and charge its time up to now. */
  private async stop(reason: string): Promise<void> {
    const container = this.ctx.container!;
    await container.destroy();
    for (let i = 0; i < 50 && container.running; i++) await scheduler.wait(200);
    this.meter.settle(Date.now(), container.running);
    const cost = this.meter.costUsd(Date.now()).toFixed(2);
    console.log(`container stopped (${reason}); estimated cost in the last ${WINDOW_DAYS} days: $${cost}`);
  }

  private paused(): Response {
    const now = Date.now();
    const resumes = this.meter.resumesAt(now);
    return text(
      `This dashboard is paused: its hosting reached the $${COST_LIMIT_USD} cost limit for ${WINDOW_DAYS} days. ` +
        `It can start again on ${resumes.toISOString().slice(0, 10)} (UTC).`,
      503,
      { "retry-after": String(Math.ceil((resumes.getTime() - now) / 1000)) },
    );
  }

  /** Start the container if needed and wait for Streamlit. Concurrent requests share one attempt. */
  private async ready(): Promise<boolean> {
    this.starting ??= this.startAndWaitForPort().finally(() => {
      this.starting = undefined;
    });
    try {
      await this.starting;
      return true;
    } catch (error) {
      console.error("dashboard container did not become ready", error);
      return false;
    }
  }

  private async startAndWaitForPort(): Promise<void> {
    const container = this.ctx.container;
    if (!container) throw new Error("No container is configured for this Durable Object");
    // A durable_object container keeps running across deploys. Restart it once per Worker version, so a deploy
    // reaches the running site instead of waiting for the container to go idle.
    const version = this.env.CF_VERSION_METADATA?.id;
    if (container.running && version && (await this.ctx.storage.get<string>(CONTAINER_VERSION_KEY)) !== version) {
      await this.stop("new deploy");
    }
    if (!container.running) {
      // Close the books on a container that stopped by itself, then refuse a start that would pass the limit.
      this.meter.settle(Date.now(), false);
      if (this.meter.limitReached(Date.now())) throw new Error("Cost limit reached");
      // Meter first: without the alarm the container must not start.
      await this.ctx.storage.setAlarm(Date.now() + TICK_MS);
      this.meter.start(Date.now());
      container.start({
        image: container.images.base,
        instance: INSTANCE,
        // The dashboard reads Supabase over the Internet; the Container class allowed this by default, start() does not.
        enableInternet: true,
        env: runtimeEnv(this.env),
      });
      if (version) await this.ctx.storage.put(CONTAINER_VERSION_KEY, version);
    }
    await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS);
    if (!(await waitFor(container.getTcpPort(PORT), "http://container/_stcore/health", READY_ATTEMPTS))) {
      throw new Error(`Container did not become ready on port ${PORT}`);
    }
  }
}

function text(body: string, status: number, headers: Record<string, string> = {}): Response {
  return new Response(body, {
    status,
    headers: { "cache-control": "no-store", "content-type": "text/plain; charset=utf-8", ...headers },
  });
}

/** Poll a health URL on a container port until it answers 2xx. Returns false after the given number of attempts. */
async function waitFor(port: Fetcher, url: string, attempts: number): Promise<boolean> {
  for (let attempt = 0; attempt < attempts; attempt++) {
    try {
      const response = await port.fetch(url, { signal: AbortSignal.timeout(1000) });
      await response.body?.cancel();
      if (response.ok) return true;
    } catch {
      // not listening yet
    }
    await scheduler.wait(200);
  }
  return false;
}

/**
 * Accept both ends of a container WebSocket inside the Durable Object and relay messages. A socket that only passed
 * through would hide the session's messages, which are what counts as use of the dashboard.
 * `onMessage` runs for each message in either direction. The dashboard only sends in reply to the browser, so an unused
 * tab is silent, while an answer that took minutes still leaves its reader time to read it.
 */
function bridge(response: Response, onMessage: () => void): Response {
  const upstream = response.webSocket!;
  const [client, server] = Object.values(new WebSocketPair());
  upstream.accept();
  server.accept();
  const relay = (from: WebSocket, to: WebSocket) => {
    from.addEventListener("message", (event) => {
      onMessage();
      try {
        to.send(event.data);
      } catch {
        from.close(1011, "relay failed");
      }
    });
    from.addEventListener("close", (event) => {
      // 1005 and 1006 are reserved and cannot be sent in a close frame.
      const code = event.code === 1005 || event.code === 1006 ? 1000 : event.code;
      try {
        to.close(code, event.reason);
      } catch {
        /* already closed */
      }
    });
    from.addEventListener("error", () => {
      try {
        to.close(1011, "peer error");
      } catch {
        /* already closed */
      }
    });
  };
  relay(server, upstream);
  relay(upstream, server);
  return new Response(null, { status: response.status, headers: response.headers, webSocket: client });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (new URL(request.url).pathname === "/robots.txt") return text(ROBOTS_TXT, 200, { "cache-control": "max-age=86400" });
    if (isBot(request)) return text("Automated visits are not served.", 403);
    return env.DASHBOARD_DO.getByName("main").fetch(request);
  },
} satisfies ExportedHandler<Env>;
