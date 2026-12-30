import { afterEach, describe, expect, it, vi } from "vitest";

type Relay = { fetch(request: Request, env: Record<string, string>): Promise<Response> };

const relay = ((await import("../../proxy/cloudflare-worker.js" as string)) as { default: Relay }).default;

const SITE = "https://allfather.example";
const ENV = { ALLOWED_ORIGINS: SITE };

const upstream = () => {
  const calls: string[] = [];
  vi.stubGlobal("fetch", async (url: string) => {
    calls.push(url);
    return new Response("archive", { status: 200, headers: { "content-type": "application/x-gzip" } });
  });
  return calls;
};

afterEach(() => vi.unstubAllGlobals());

describe("archive relay", () => {
  it("passes an archive through for an allowed origin", async () => {
    const calls = upstream();
    const response = await relay.fetch(new Request("https://relay.example/psf/requests/HEAD", { headers: { Origin: SITE } }), ENV);
    expect(response.status).toBe(200);
    expect(response.headers.get("Access-Control-Allow-Origin")).toBe(SITE);
    expect(calls).toEqual(["https://codeload.github.com/psf/requests/tar.gz/HEAD"]);
  });

  it("refuses another site", async () => {
    const calls = upstream();
    const response = await relay.fetch(new Request("https://relay.example/psf/requests/HEAD", { headers: { Origin: "https://elsewhere.example" } }), ENV);
    expect(response.status).toBe(403);
    expect(calls).toEqual([]);
  });

  it("serves the site's own pages under a route prefix, where browsers send no Origin", async () => {
    const calls = upstream();
    const env = { ...ENV, ROUTE_PREFIX: "/relay" };
    const sameOrigin = new Request(`${SITE}/relay/django/django/stable/5.0.x`, { headers: { "Sec-Fetch-Site": "same-origin" } });
    expect((await relay.fetch(sameOrigin, env)).status).toBe(200);
    expect(calls).toEqual(["https://codeload.github.com/django/django/tar.gz/stable/5.0.x"]);
    expect((await relay.fetch(new Request(`${SITE}/relay/django/django/main`), env)).status).toBe(403);
    expect((await relay.fetch(new Request(`${SITE}/elsewhere/django/django/main`, { headers: { Origin: SITE } }), env)).status).toBe(302);
  });

  it("sends readable page addresses to the page and anything else home, never an error", async () => {
    const calls = upstream();
    const env = { ...ENV, ROUTE_PREFIX: "/relay" };
    const go = async (path: string) => {
      const response = await relay.fetch(new Request(`${SITE}${path}`, { headers: { "Sec-Fetch-Site": "none" } }), env);
      return [response.status, response.headers.get("Location")];
    };
    expect(await go("/search?repo=psf/requests")).toEqual([301, `${SITE}/#/search?repo=psf/requests`]);
    expect(await go("/explore/django__django-11019")).toEqual([301, `${SITE}/#/explore/django__django-11019`]);
    expect(await go("/how-it-works")).toEqual([301, `${SITE}/#/how-it-works`]);
    expect(await go("/favicon.ico")).toEqual([301, `${SITE}/favicon.svg`]);
    expect(await go("/no/such/page")).toEqual([302, `${SITE}/`]);
    expect(await go("/searching")).toEqual([302, `${SITE}/`]);
    expect(await go("/")).toEqual([404, null]);
    expect(calls).toEqual([]);
  });

  it("proxies nothing but GitHub archives", async () => {
    const calls = upstream();
    const headers = { Origin: SITE };
    expect((await relay.fetch(new Request("https://relay.example/psf", { headers }), ENV)).status).toBe(400);
    expect((await relay.fetch(new Request("https://relay.example/psf/requests/HEAD", { method: "POST", headers }), ENV)).status).toBe(405);
    expect((await relay.fetch(new Request("https://relay.example/psf/requests/main/..%2fsecret", { headers }), ENV)).status).toBe(400);
    expect((await relay.fetch(new Request("https://relay.example/psf/requests/a/%2e%2e%2fb", { headers }), ENV)).status).toBe(400);
    expect((await relay.fetch(new Request("https://relay.example/./requests/HEAD", { headers }), ENV)).status).toBe(400);
    expect((await relay.fetch(new Request("https://relay.example/psf/../HEAD", { headers }), ENV)).status).toBe(400);
    expect((await relay.fetch(new Request("https://relay.example/psf/requests/a/..%2f../b", { headers }), ENV)).status).toBe(400);
    expect((await relay.fetch({ url: "https://relay.example/psf/requests/a/../b", method: "GET", headers: new Headers(headers) } as Request, ENV)).status).toBe(400);
    expect(calls).toEqual([]);
  });

  it("rate-limits archive relay requests and handles CORS preflight", async () => {
    const calls = upstream();
    const limited = { ...ENV, LIMITER: { limit: async () => ({ success: false }) } } as unknown as Record<string, string>;
    expect((await relay.fetch(new Request("https://relay.example/psf/requests/HEAD", { headers: { Origin: SITE } }), limited)).status).toBe(429);
    const pre = await relay.fetch(new Request("https://relay.example/rerank", { method: "OPTIONS", headers: { Origin: SITE } }), ENV);
    expect(pre.status).toBe(204);
    expect(pre.headers.get("Access-Control-Allow-Origin")).toBe(SITE);
    expect(calls).toEqual([]);
  });
});
