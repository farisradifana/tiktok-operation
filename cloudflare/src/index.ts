/**
 * Worker in front of the TikTok Operation dashboard container (fictional simulation).
 *
 * Every request, including Streamlit's WebSocket, goes to one container instance. The container gets the database
 * URLs and API keys from Worker secrets at start; nothing secret is in the image or the repository.
 * The instance sleeps after 15 minutes without traffic, so the first visit after that takes a few seconds.
 */
import { Container, getContainer } from "@cloudflare/containers";

interface Env {
  DASHBOARD: DurableObjectNamespace<Dashboard>;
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

export class Dashboard extends Container<Env> {
  defaultPort = 8501;
  sleepAfter = "15m";

  // Field initialisers run after the base constructor, so this.env is set here.
  envVars = runtimeEnv(this.env);
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    return getContainer(env.DASHBOARD, "main").fetch(request);
  },
} satisfies ExportedHandler<Env>;
