/**
 * Worker in front of the TikTok Operation dashboard container (fictional simulation).
 *
 * Every request goes to one container instance, which serves the HTML dashboard (dashboard/web). The container gets the database
 * URLs and API keys from Worker secrets at start; nothing secret is in the image or the repository.
 * The instance sleeps after 15 minutes without traffic, so the first visit after that takes a few seconds.
 */
import { DurableObject } from "cloudflare:workers";

interface Env {
  /** Legacy application (`default` scheduling, deprecated). Kept only for rollback; it receives no traffic. */
  /** Live application (`durable_object` scheduling). */
  DASHBOARD_DO: DurableObjectNamespace<DashboardDO>;
  SUPABASE_DB_READONLY_URL?: string;
  SUPABASE_DB_AGENT_URL?: string;
  GOV_API_KEY?: string;
  GOV_REVIEWER_KEY?: string;
  /** n8n (Ask the agents and the Telegram bot). See deploy/n8n_bootstrap.py. */
  GOV_WEBHOOK_KEY?: string;
  N8N_ENCRYPTION_KEY?: string;
  GEMINI_API_KEY?: string;
  GEMINI_API_KEY_1?: string;
  GEMINI_API_KEY_2?: string;
  GEMINI_API_KEY_3?: string;
  GEMINI_API_KEY_4?: string;
  GEMINI_API_KEY_5?: string;
  GEMINI_API_KEY_TELEGRAM?: string;
  TELEGRAM_BOT_TOKEN?: string;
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
  "GEMINI_API_KEY_TELEGRAM",
  "TELEGRAM_BOT_TOKEN",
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
const N8N_PORT = 5678;
/**
 * The only n8n path reachable from the Internet: the Telegram Trigger's webhook (its webhookId in
 * n8n/tiktok-governance-intelligence.workflow.json). n8n checks Telegram's secret token header on it. The editor,
 * the REST API and the governance-chat webhook stay private: only the dashboard inside the container calls that one.
 */
const TELEGRAM_WEBHOOK_PREFIX = "/webhook/62b953ec-e867-436b-a010-ea0a0aa40127/";
const N8N_READY_ATTEMPTS = 150; // x 200 ms wait (+ up to 1 s per try): n8n imports and publishes before it listens.
const INACTIVITY_TIMEOUT_MS = 15 * 60 * 1000;
const CONTAINER_VERSION_KEY = "containerVersion"; // Worker version that started the running container
const TELEGRAM_SEEN_KEY = "telegramSeen"; // update_ids already forwarded to n8n, newest last
const TELEGRAM_SEEN_MAX = 500;
const READY_ATTEMPTS = 300; // x 200 ms wait (+ up to 1 s per try): a cold start is usually 5-20 s.

/**
 * Live class on the `durable_object` scheduling policy, using the Durable Object Container API directly.
 * It starts the container on the first request, waits for the dashboard's health endpoint, then proxies every request
 * to port 8501 (WebSockets are still bridged, though the HTML dashboard opens none).
 */
export class DashboardDO extends DurableObject<Env> {
  private starting: Promise<void> | undefined;
  // Telegram deliveries still being forwarded, by update_id: a redelivery of the same update waits for this one.
  private telegramInFlight = new Map<number, Promise<number>>();

  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    const container = ctx.container;
    // A Durable Object restarted by a deploy starts without a timeout, so set it again.
    if (container?.running) {
      void ctx.blockConcurrencyWhile(() => container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS));
    }
  }

  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname.startsWith(TELEGRAM_WEBHOOK_PREFIX)) {
      if (request.method !== "POST") return new Response("Method not allowed", { status: 405 });
      return this.telegram(request);
    }

    if (!(await this.ready())) {
      return new Response("The dashboard is starting. Reload in a few seconds.", {
        status: 503,
        headers: { "retry-after": "5", "content-type": "text/plain; charset=utf-8" },
      });
    }

    // The runtime presents "Host: container" to the container whatever the URL says; deploy/start.sh gives the
    // dashboard the public origin (WEB_PUBLIC_ORIGIN) so its same-origin check on POSTs still passes.
    const response = await this.ctx.container!.getTcpPort(PORT).fetch(request.url.replace("https:", "http:"), request);
    return response.webSocket ? bridge(response) : response;
  }

  /** Start the container if needed and wait for the dashboard. Concurrent requests share one attempt. */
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

  /**
   * Forward one Telegram update to n8n, at most once. A cold start can take longer than Telegram waits, and Telegram
   * then delivers the same update again; without this the bot answered twice. A redelivery that arrives while the
   * first copy is in flight waits for its result, and one that arrives after a successful forward is acknowledged
   * without reaching n8n. A failed forward is not recorded, so Telegram's retry still gets through.
   */
  private async telegram(request: Request): Promise<Response> {
    const body = await request.text();
    let updateId: number | undefined;
    try {
      const id = (JSON.parse(body) as { update_id?: unknown }).update_id;
      if (typeof id === "number" && Number.isSafeInteger(id)) updateId = id;
    } catch {
      // not JSON: n8n rejects it
    }
    const forward = async (): Promise<number> => {
      if (!(await this.ready())) return 503;
      const n8n = this.ctx.container!.getTcpPort(N8N_PORT);
      if (!(await waitFor(n8n, "http://container/healthz", N8N_READY_ATTEMPTS))) return 503;
      const response = await n8n.fetch(request.url.replace("https:", "http:"), {
        method: "POST",
        headers: request.headers,
        body,
      });
      await response.body?.cancel();
      return response.status;
    };
    const reply = (status: number) =>
      status < 300
        ? new Response(null, { status: 200 })
        : new Response("Starting", { status: status === 503 ? 503 : status, headers: { "retry-after": "10" } });

    if (updateId === undefined) return reply(await forward());
    const seen = (await this.ctx.storage.get<number[]>(TELEGRAM_SEEN_KEY)) ?? [];
    if (seen.includes(updateId)) {
      console.log("telegram redelivery skipped");
      return reply(200);
    }
    const running = this.telegramInFlight.get(updateId);
    if (running) {
      console.log("telegram redelivery joined the delivery in flight");
      return reply(await running);
    }
    const attempt = forward();
    this.telegramInFlight.set(updateId, attempt);
    try {
      const status = await attempt;
      if (status < 300) {
        const latest = (await this.ctx.storage.get<number[]>(TELEGRAM_SEEN_KEY)) ?? [];
        await this.ctx.storage.put(TELEGRAM_SEEN_KEY, [...latest, updateId].slice(-TELEGRAM_SEEN_MAX));
      }
      return reply(status);
    } finally {
      this.telegramInFlight.delete(updateId);
    }
  }

  private async startAndWaitForPort(): Promise<void> {
    const container = this.ctx.container;
    if (!container) throw new Error("No container is configured for this Durable Object");
    // A durable_object container keeps running across deploys. Restart it once per Worker version, so a deploy
    // reaches the running site instead of waiting for the container to go idle.
    const version = this.env.CF_VERSION_METADATA?.id;
    if (container.running && version && (await this.ctx.storage.get<string>(CONTAINER_VERSION_KEY)) !== version) {
      console.log("restarting the container for a new deploy");
      await container.destroy();
      for (let i = 0; i < 50 && container.running; i++) await scheduler.wait(200);
    }
    if (!container.running) {
      container.start({
        image: container.images.base,
        // 4 GiB: the dashboard, the Governance API and n8n (with its Code-node task runner) share this instance.
        instance: "standard-1",
        // The dashboard reads Supabase over the Internet; the Container class allowed this by default, start() does not.
        enableInternet: true,
        env: runtimeEnv(this.env),
      });
      if (version) await this.ctx.storage.put(CONTAINER_VERSION_KEY, version);
    }
    await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS);

    if (!(await waitFor(container.getTcpPort(PORT), "http://container/healthz", READY_ATTEMPTS))) {
      throw new Error(`Container did not become ready on port ${PORT}`);
    }
  }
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
 * through would not keep the Durable Object (and so the container) active while a session is open.
 */
function bridge(response: Response): Response {
  const upstream = response.webSocket!;
  const [client, server] = Object.values(new WebSocketPair());
  upstream.accept();
  server.accept();
  const relay = (from: WebSocket, to: WebSocket) => {
    from.addEventListener("message", (event) => {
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
    return env.DASHBOARD_DO.getByName("main").fetch(request);
  },
} satisfies ExportedHandler<Env>;
