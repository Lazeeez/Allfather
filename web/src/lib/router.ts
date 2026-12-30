import { useEffect, useMemo, useState } from "preact/hooks";
import { type LinkPage, PAGE_PATHS, type Page } from "./pages.ts";

export type { LinkPage, Page } from "./pages.ts";

export interface Route {
  page: Page;
  param: string | null;
  query: URLSearchParams;
}

const PAGES = Object.fromEntries(Object.entries(PAGE_PATHS).map(([page, path]) => [path, page])) as Record<string, Page>;
const NAVIGATE = "allfather:navigate";

const RESERVED_PREFIX = new Set(["relay", "api", "gh", "rerank", "data", "assets", "icons"]);
const GH_SEG = /^[\w.-]+$/;

/**
 * Parse site routes plus drop-in GitHub URL shortcuts:
 *   /owner/repo
 *   /owner/repo/issues/123
 *   /owner/repo/pull/456
 *   /owner/repo/tree/<ref>[/<folder>]
 *   /owner/repo/blob/<ref>/<file>
 */
export function parsePath(pathname: string, search = ""): Route {
  const parts = pathname.replace(/^\/+|\/+$/g, "").split("/").filter(Boolean);
  const [first = "", ...rest] = parts;
  const known = PAGES[first];
  if (known) {
    return { page: known, param: rest.length ? decodeURIComponent(rest.join("/")) : null, query: new URLSearchParams(search) };
  }
  if (parts.length >= 2 && !RESERVED_PREFIX.has(first) && GH_SEG.test(first) && GH_SEG.test(parts[1])) {
    const query = new URLSearchParams(search);
    const repo = `${first}/${parts[1]}`;
    if (parts.length === 2) {
      query.set("repo", repo);
      return { page: "search", param: null, query };
    }
    if (parts.length === 4 && parts[2] === "issues" && /^\d+$/.test(parts[3])) {
      query.set("repo", repo);
      query.set("issue", parts[3]);
      return { page: "search", param: null, query };
    }
    if (parts.length === 4 && (parts[2] === "pull" || parts[2] === "pulls") && /^\d+$/.test(parts[3])) {
      query.set("repo", repo);
      query.set("pr", parts[3]);
      return { page: "search", param: null, query };
    }
    if (parts.length >= 4 && (parts[2] === "tree" || parts[2] === "blob")) {
      query.set("repo", `${repo}/${parts.slice(2).join("/")}`);
      return { page: "search", param: null, query };
    }
  }
  return { page: "notfound", param: null, query: new URLSearchParams(search) };
}

export function href(page: LinkPage, param?: string | null, query?: Record<string, string | undefined>): string {
  let h = `/${PAGE_PATHS[page]}`;
  if (param) h += `${h.endsWith("/") ? "" : "/"}${encodeURIComponent(param)}`;
  const qs = new URLSearchParams(Object.entries(query ?? {}).filter((e): e is [string, string] => !!e[1])).toString();
  return qs ? `${h}?${qs}` : h;
}

export function searchHref(query: Record<string, string | undefined>, q?: string): string {
  const h = href("search", null, query);
  return q ? `${h}#${new URLSearchParams({ q })}` : h;
}

const here = () => `${location.pathname}${location.search}${location.hash}`;

export function navigate(url: string): void {
  if (url === here()) return;
  history.pushState(null, "", url);
  dispatchEvent(new Event(NAVIGATE));
}

export function replaceUrl(url: string): void {
  if (url !== here()) history.replaceState(null, "", url);
}

export function useRoute(): Route {
  const [url, setUrl] = useState(here);
  useEffect(() => {
    const onChange = () => {
      upgradeLegacyUrl();
      setUrl(here());
    };
    addEventListener("popstate", onChange);
    addEventListener("hashchange", onChange);
    addEventListener(NAVIGATE, onChange);
    return () => {
      removeEventListener("popstate", onChange);
      removeEventListener("hashchange", onChange);
      removeEventListener(NAVIGATE, onChange);
    };
  }, []);
  return useMemo(() => {
    const cut = url.indexOf("#");
    const main = cut < 0 ? url : url.slice(0, cut);
    const at = main.indexOf("?");
    const route = parsePath(at < 0 ? main : main.slice(0, at), at < 0 ? "" : main.slice(at));
    const q = cut < 0 ? null : new URLSearchParams(url.slice(cut + 1)).get("q");
    if (q != null) route.query.set("q", q);
    return route;
  }, [url]);
}

export function interceptLinks(): () => void {
  const onClick = (e: MouseEvent) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = (e.target as Element | null)?.closest?.("a");
    if (!a || a.target || a.hasAttribute("download") || a.getAttribute("rel")?.includes("external")) return;
    const url = new URL(a.href, location.href);
    if (url.origin !== location.origin || /^\/(relay|api|gh|rerank|data|assets|icons)\//.test(url.pathname) || /\.\w+$/.test(url.pathname)) return;
    if (url.pathname === location.pathname && url.search === location.search && url.hash) return;
    e.preventDefault();
    navigate(`${url.pathname}${url.search}${url.hash}`);
  };
  document.addEventListener("click", onClick);
  return () => document.removeEventListener("click", onClick);
}

export function legacyTarget(pathname: string, search: string, hash: string): string | null {
  if (hash.startsWith("#/")) {
    const inner = new URL(hash.slice(1), "https://allfather.dev");
    return legacyTarget(inner.pathname, inner.search, "") ?? `${inner.pathname}${inner.search}`;
  }
  const query = new URLSearchParams(search);
  if (pathname.replace(/\/+$/, "") === "/search" && query.has("q")) {
    const q = query.get("q")!;
    query.delete("q");
    return searchHref(Object.fromEntries(query), q);
  }
  if (pathname !== "/") return null;
  if (query.get("repo")) return searchHref({ repo: query.get("repo")! }, query.get("q") ?? undefined);
  if (hash.startsWith("#issue=")) return href("explore", decodeURIComponent(hash.slice(7)));
  const anchors: Record<string, LinkPage> = { "#try": "search", "#explorer": "explore", "#results": "benchmarks", "#pipeline": "how", "#engineering": "how", "#top": "home" };
  return anchors[hash] ? href(anchors[hash]) : null;
}

export function upgradeLegacyUrl(): void {
  const next = legacyTarget(location.pathname, location.search, location.hash);
  if (next) history.replaceState(null, "", next);
}
