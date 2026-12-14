/**
 * Worker in front of the TikTok Operation dashboard container (fictional simulation).
 *
 * Every request, including Streamlit's WebSocket, goes to one container instance. The container gets the database
 * URLs and API keys from Worker secrets at start; nothing secret is in the image or the repository.
 * The instance sleeps after 15 minutes without traffic, so the first visit after that takes a few seconds.
 */
import { Container } from "@cloudflare/containers";
import { DurableObject } from "cloudflare:workers";

interface Env {
  /** Legacy application (`default` scheduling, deprecated). Kept only for rollback; it receives no traffic. */
  DASHBOARD: DurableObjectNamespace<Dashboard>;
  /** Live application (`durable_object` scheduling). */
  DASHBOARD_DO: DurableObjectNamespace<DashboardDO>;
  SUPABASE_DB_READONLY_URL?: string;
  SUPABASE_DB_AGENT_URL?: string;
  GOV_API_KEY?: string;
  GOV_REVIEWER_KEY?: string;
}

const PASSED = ["SUPABASE_DB_READONLY_URL", "SUPABASE_DB_AGENT_URL", "GOV_API_KEY", "GOV_REVIEWER_KEY"] as const;

/** Only the four runtime secrets reach the container, and only when set. */
function runtimeEnv(env: Env): Record<string, string> {
  const out: Record<string, string> = {};
  for (const name of PASSED) {
    const value = env[name];
    if (value) out[name] = value;
  }
  return out;
}

/**
 * Legacy class on the deprecated `default` scheduling policy. No traffic reaches it any more.
 * Remove it (with a `deleted_classes` migration) once the old Container application has been deleted.
 */
export class Dashboard extends Container<Env> {
  defaultPort = 8501;
  sleepAfter = "15m";

  // Field initialisers run after the base constructor, so this.env is set here.
  envVars = runtimeEnv(this.env);
}

const PORT = 8501;
const INACTIVITY_TIMEOUT_MS = 15 * 60 * 1000;
const READY_ATTEMPTS = 300; // x 200 ms wait (+ up to 1 s per try): Streamlit cold start is usually 5-20 s.

/**
 * Live class on the `durable_object` scheduling policy, using the Durable Object Container API directly.
 * It starts the container on the first request, waits for Streamlit's health endpoint, then proxies every request,
 * including Streamlit's WebSocket, to port 8501.
 */
export class DashboardDO extends DurableObject<Env> {
  private starting: Promise<void> | undefined;

  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    const container = ctx.container;
    // A Durable Object restarted by a deploy starts without a timeout, so set it again.
    if (container?.running) {
      void ctx.blockConcurrencyWhile(() => container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS));
    }
  }

  async fetch(request: Request): Promise<Response> {
    // Concurrent requests share one startup and readiness check; a failed attempt is retried by the next request.
    this.starting ??= this.startAndWaitForPort().finally(() => {
      this.starting = undefined;
    });
    try {
      await this.starting;
    } catch (error) {
      console.error("dashboard container did not become ready", error);
      return new Response("The dashboard is starting. Reload in a few seconds.", {
        status: 503,
        headers: { "retry-after": "5", "content-type": "text/plain; charset=utf-8" },
      });
    }

    // Keep the public Host header: Streamlit (Tornado) rejects a WebSocket whose Origin does not match the Host.
    const url = new URL(request.url);
    url.protocol = "http:";
    const forwarded = new Request(url, request);
    return this.ctx.container!.getTcpPort(PORT).fetch(forwarded);
  }

  private async startAndWaitForPort(): Promise<void> {
    const container = this.ctx.container;
    if (!container) throw new Error("No container is configured for this Durable Object");
    if (!container.running) {
      container.start({
        image: container.images.base,
        instance: "basic",
        // The dashboard reads Supabase over the Internet; the Container class allowed this by default, start() does not.
        enableInternet: true,
        env: runtimeEnv(this.env),
      });
    }
    await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS);

    const port = container.getTcpPort(PORT);
    let lastError: unknown;
    for (let attempt = 0; attempt < READY_ATTEMPTS; attempt++) {
      try {
        const response = await port.fetch("http://container/_stcore/health", { signal: AbortSignal.timeout(1000) });
        await response.body?.cancel();
        if (response.ok) return;
        lastError = new Error(`Health check returned ${response.status}`);
      } catch (error) {
        lastError = error;
      }
      await scheduler.wait(200);
    }
    throw new Error(`Container did not become ready on port ${PORT}`, { cause: lastError });
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    return env.DASHBOARD_DO.getByName("main").fetch(request);
  },
} satisfies ExportedHandler<Env>;
