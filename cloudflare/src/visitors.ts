/** Who may use the container: it is billed while it runs, so only a person opening a page should start it. */

/** The dashboard is a demo with nothing to index. */
export const ROBOTS_TXT = "User-agent: *\nDisallow: /\n";

/** Crawlers, link previews, uptime monitors and scripts that name themselves. Others are stopped by `opensPage`.
 * CUBOT is a phone brand. */
const BOT =
  /(?<!cu)bot(?:\b|_)|crawl|spider|slurp|preview|externalhit|facebookcatalog|headless|lighthouse|pingdom|uptime|monitor|scan|censys|curl\/|wget|python|go-http|okhttp|java\/|libwww|axios|node-fetch|undici|scrapy|httpx|^node$/i;

export function isBot(request: Request): boolean {
  const agent = request.headers.get("user-agent");
  return !agent || BOT.test(agent);
}

/**
 * True when a browser opens a page in a tab. Browsers send `Sec-Fetch-Mode: navigate` for that alone, not for a page's
 * own requests, reconnects or WebSocket; most scripts do not send it. A prefetch is a guess by the browser, not a visit.
 */
export function opensPage(request: Request): boolean {
  return (
    request.method === "GET" &&
    request.headers.get("sec-fetch-mode") === "navigate" &&
    !request.headers.get("sec-purpose")?.includes("prefetch")
  );
}
