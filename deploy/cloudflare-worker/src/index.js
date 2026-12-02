/**
 * Public HTTPS entry point for the Code Explainer API on *.workers.dev.
 *
 * Forwards /api/*, /healthz and /readyz to the EC2 origin (env.ORIGIN_URL) and proves the
 * request came from this Worker with the secret X-Origin-Verify header (env.ORIGIN_VERIFY).
 * The client IP is passed as X-Viewer-IP because Cloudflare rewrites CF-Connecting-IP on
 * Worker subrequests. Responses, including CORS headers, come from the API unchanged.
 */

const FORWARDED_PATHS = /^\/(api\/|healthz$|readyz$)/;
// Clients must never be able to set these; the Worker sets the trusted values itself.
const STRIPPED_HEADERS = ["x-origin-verify", "x-viewer-ip", "x-real-ip", "x-forwarded-for"];

export default {
  async fetch(request, env) {
    const incoming = new URL(request.url);
    if (!FORWARDED_PATHS.test(incoming.pathname)) {
      return new Response("Not Found", { status: 404 });
    }

    const target = new URL(incoming.pathname + incoming.search, env.ORIGIN_URL);
    const headers = new Headers(request.headers);
    for (const name of STRIPPED_HEADERS) headers.delete(name);
    headers.set("X-Origin-Verify", env.ORIGIN_VERIFY);
    headers.set("X-Viewer-IP", request.headers.get("CF-Connecting-IP") ?? "");

    const hasBody = request.method !== "GET" && request.method !== "HEAD";
    return fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? request.body : undefined,
      redirect: "manual",
    });
  },
};
