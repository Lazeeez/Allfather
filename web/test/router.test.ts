import { afterEach, describe, expect, it, vi } from "vitest";
import { href, interceptLinks, legacyTarget, parsePath, searchHref } from "../src/lib/router.ts";

describe("page addresses", () => {
  it("reads a page, its parameter and its query from a path", () => {
    expect(parsePath("/", "").page).toBe("home");
    expect(parsePath("/benchmarks").page).toBe("benchmarks");
    const deep = parsePath("/explore/django__django-11019", "?set=languages");
    expect([deep.page, deep.param, deep.query.get("set")]).toEqual(["explore", "django__django-11019", "languages"]);
    expect(parsePath("/no-such-page").page).toBe("notfound");
    expect(parsePath("/a/b/unknown/extra").page).toBe("notfound");

    // Drop-in GitHub URL shortcuts: allfather.dev/owner/repo[/issues/N|/pull/N|/tree/...]
    const ghRepo = parsePath("/pallets/flask");
    expect([ghRepo.page, ghRepo.query.get("repo")]).toEqual(["search", "pallets/flask"]);
    const ghIssue = parsePath("/pallets/flask/issues/5120");
    expect([ghIssue.page, ghIssue.query.get("repo"), ghIssue.query.get("issue")]).toEqual(["search", "pallets/flask", "5120"]);
    const ghPr = parsePath("/pallets/flask/pull/99");
    expect([ghPr.page, ghPr.query.get("repo"), ghPr.query.get("pr")]).toEqual(["search", "pallets/flask", "99"]);
    const ghTree = parsePath("/pallets/flask/tree/main/src/flask");
    expect([ghTree.page, ghTree.query.get("repo")]).toEqual(["search", "pallets/flask/tree/main/src/flask"]);
  });

  it("writes paths that read back as the same page", () => {
    expect(href("home")).toBe("/");
    expect(href("search", null, { repo: "pallets/flask", q: undefined })).toBe("/search?repo=pallets%2Fflask");
    expect(href("explore", "a/b")).toBe("/explore/a%2Fb");
    expect(parsePath("/explore/a%2Fb").param).toBe("a/b");
  });

  it("sends every old link to its page", () => {
    expect(legacyTarget("/", "", "#/benchmarks")).toBe("/benchmarks");
    expect(legacyTarget("/", "", "#/search?repo=a/b&q=x")).toBe("/search?repo=a%2Fb#q=x");
    expect(legacyTarget("/", "", "#/")).toBe("/");
    expect(legacyTarget("/", "?repo=a/b&q=x", "")).toBe("/search?repo=a%2Fb#q=x");
    expect(legacyTarget("/search", "?repo=a/b&q=x+y", "")).toBe("/search?repo=a%2Fb#q=x+y");
    expect(legacyTarget("/search", "?repo=a/b", "")).toBeNull();
    expect(legacyTarget("/", "", "#issue=django__django-1")).toBe("/explore/django__django-1");
    expect(legacyTarget("/", "", "#results")).toBe("/benchmarks");
    expect(legacyTarget("/benchmarks", "", "")).toBeNull();
  });
});

describe("search links", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("keep the bug report out of the query string", () => {
    expect(searchHref({ repo: "a/b" }, "crash in x()")).toBe("/search?repo=a%2Fb#q=crash+in+x%28%29");
    expect(searchHref({ repo: "a/b" })).toBe("/search?repo=a%2Fb");
  });

  it("preserves #q= fragments when intercepting internal link clicks", () => {
    let clickHandler: ((e: MouseEvent) => void) | null = null;
    const pushed: string[] = [];
    vi.stubGlobal("location", new URL("https://allfather.dev/"));
    vi.stubGlobal("history", {
      pushState: (_s: unknown, _t: string, url: string) => pushed.push(url),
    });
    vi.stubGlobal("dispatchEvent", () => true);
    vi.stubGlobal("document", {
      addEventListener: (_type: string, fn: (e: MouseEvent) => void) => {
        clickHandler = fn;
      },
      removeEventListener: () => {},
    });
    const dispose = interceptLinks();
    const anchor = {
      href: "https://allfather.dev/search?repo=psf%2Frequests#q=redirect+auth",
      target: "",
      hasAttribute: () => false,
      getAttribute: () => null,
    };
    let prevented = false;
    clickHandler!({
      defaultPrevented: false,
      button: 0,
      metaKey: false,
      ctrlKey: false,
      shiftKey: false,
      altKey: false,
      target: { closest: () => anchor },
      preventDefault: () => {
        prevented = true;
      },
    } as unknown as MouseEvent);
    dispose();
    expect(prevented).toBe(true);
    expect(pushed).toEqual(["/search?repo=psf%2Frequests#q=redirect+auth"]);
  });
});
