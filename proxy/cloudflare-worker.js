// A CORS relay for GitHub repository archives, so the website can download a whole repository
// in one request instead of one per file (seconds instead of a minute for large projects).
// GitHub serves archives from codeload.github.com without CORS headers for other sites; this
// passes them through, streaming, with those headers added. /api/ (api.js), /gh/ (github.js) and
// /rerank (rerank.js) are the only other routes.
//
// Deploy (free plan is plenty): `npx wrangler deploy` in this folder, then set the repository
// variable ARCHIVE_PROXY to the worker's URL (Settings -> Secrets and variables -> Actions ->
// Variables). The next Pages build picks it up; without it the site downloads file by file.

import { api, publishLive } from "./api.js";
import { github } from "./github.js";
import { rerank, warm } from "./rerank.js";

const PATH = /^\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_./-]+)$/;

// Only the site itself may use the relay, so nobody else spends this account's free quota:
// ALLOWED_ORIGINS (wrangler.toml) lists the site's origins, comma-separated. Browsers always
// send Origin on these cross-origin requests; unset, the relay is open to any site.
const allowed = (env, request, origin) => {
  const list = (env.ALLOWED_ORIGINS ?? "").split(",").map((s) => s.trim()).filter(Boolean);
  const sameSite = !origin && request.headers.get("Sec-Fetch-Site") === "same-origin";
  return !list.length || list.includes(origin) || sameSite;
};

const PAGES = /^\/(search|benchmarks|explore|how-it-works|case-study)(\/[^]*)?$/;

const sitePath = (url, prefix) => {
  if (!prefix || url.pathname.startsWith(`${prefix}/`) || url.pathname.startsWith("/api/") || url.pathname.startsWith("/gh/") || url.pathname.startsWith("/rerank")) return null;
  if (url.pathname === "/") return new Response("not found", { status: 404 });
  if (url.pathname === "/favicon.ico") return Response.redirect(`${url.origin}/favicon.svg`, 301);
  const page = url.pathname.match(PAGES);
  return page ? Response.redirect(`${url.origin}/#${url.pathname}${url.search}`, 301) : Response.redirect(`${url.origin}/`, 302);
};

const withCors = (response, cors) => {
  const headers = new Headers(response.headers);
  for (const [k, v] of Object.entries(cors)) headers.set(k, v);
  return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
};

const hasDotSegment = (s) => s.split("/").some((seg) => !seg || seg === "." || seg === "..");

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const prefix = (env.ROUTE_PREFIX ?? "").replace(/\/+$/, "");
    const page = sitePath(url, prefix);
    if (page) return page;
    if (url.pathname === "/api/live" && request.method === "POST") return publishLive(request, env);
    const origin = request.headers.get("Origin") ?? "";
    const cors = { "Access-Control-Allow-Origin": origin || "*", "Cross-Origin-Resource-Policy": "cross-origin", Vary: "Origin" };
    if (!allowed(env, request, origin)) return new Response("origin not allowed", { status: 403, headers: cors });
    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          ...cors,
          "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
          "Access-Control-Allow-Headers": "Content-Type",
        },
      });
    }
    if (url.pathname.startsWith("/api/")) return withCors(await api(request, env, url.pathname.slice(4)), cors);
    if (url.pathname.startsWith("/gh/")) return withCors(await github(request, env, url), cors);
    if (url.pathname === "/rerank") return withCors(await rerank(request, env), cors);
    if (url.pathname === "/rerank/warm") return withCors(await warm(request, env, ctx), cors);
    if (request.method !== "GET") return new Response("GET only", { status: 405, headers: cors });
    const pathname = url.pathname;
    if (prefix && !pathname.startsWith(`${prefix}/`)) return new Response("not found", { status: 404, headers: cors });
    const relPath = pathname.slice(prefix.length);
    const rawPath = request.url.replace(/^[a-z]+:\/\/[^/?#]*/i, "").split(/[?#]/, 1)[0];
    if (relPath.includes("%") || rawPath.includes("%") || hasDotSegment(rawPath.slice(prefix.length).replace(/^\/+/, ""))) {
      return new Response("invalid path", { status: 400, headers: cors });
    }
    const m = relPath.match(PATH);
    if (!m) return new Response("usage: /<owner>/<repo>/<ref>", { status: 400, headers: cors });
    const [, owner, repo, ref] = m;
    if (owner === "." || owner === ".." || repo === "." || repo === ".." || hasDotSegment(ref)) {
      return new Response("invalid path", { status: 400, headers: cors });
    }
    if (env.LIMITER) {
      const { success } = await env.LIMITER.limit({ key: `rl:${request.headers.get("CF-Connecting-IP") ?? "unknown"}` });
      if (!success) return new Response("slow down", { status: 429, headers: cors });
    }
    const upstream = await fetch(`https://codeload.github.com/${owner}/${repo}/tar.gz/${ref}`, {
      cf: { cacheEverything: true, cacheTtl: ref === "HEAD" ? 300 : 86400 },
    });
    const headers = new Headers(cors);
    for (const h of ["content-type", "content-length", "etag"]) if (upstream.headers.get(h)) headers.set(h, upstream.headers.get(h));
    return new Response(upstream.body, { status: upstream.status, headers });
  },
};
