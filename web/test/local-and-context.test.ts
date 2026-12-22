import { describe, expect, it } from "vitest";
import { loadLocalRepo, type Parsing } from "../src/engine/repo.ts";
import { unitCounts } from "../src/engine/bm25.ts";
import { buildCallGraph } from "../src/engine/callgraph.ts";
import { confidenceFeatures } from "../src/engine/confidence.ts";
import { parseBrowserQuery, unitMatchesFilter } from "../src/engine/filters.ts";
import { buildAiFixPrompt, buildContextPack, buildGithubComment } from "../src/lib/contextPack.ts";
import type { Unit } from "../src/engine/types.ts";

const fakeParsing: Parsing = {
  threads: 1,
  async parse(path, text) {
    const units: Unit[] = [];
    const lines = text.split("\n");
    lines.forEach((ln, idx) => {
      const m = ln.match(/(?:def|function)\s+([A-Za-z_]\w*)/);
      if (m) {
        units.push({
          id: `${path}::${m[1]}`,
          path,
          qualname: m[1],
          kind: "function",
          line: idx + 1,
          text: ln,
        });
      }
    });
    return { units, counts: units.map(unitCounts) };
  },
  count: async (units) => units.map(unitCounts),
};

describe("loadLocalRepo", () => {
  it("indexes local private files across languages, excludes tests by default, and builds a local snapshot sha", async () => {
    const loaded = await loadLocalRepo(
      fakeParsing,
      "my private app",
      [
        { path: "src/auth.py", text: "def strip_auth(headers):\n    return headers\n", size: 42 },
        { path: "src/router.ts", text: "export function matchRoute(p: string) { return p; }\n", size: 52 },
        { path: "tests/test_auth.py", text: "def test_strip_auth():\n    pass\n", size: 32 },
      ],
      { includeTests: false, languages: new Set(["python", "typescript"]) },
    );
    expect(loaded.repo).toBe("local/my-private-app");
    expect(loaded.via).toBe("local folder");
    expect(loaded.sha).toMatch(/^local-[0-9a-f]{24}$/);
    expect(loaded.files).toBe(2);
    expect(loaded.units.map((u) => u.id)).toEqual(["src/auth.py::strip_auth", "src/router.ts::matchRoute"]);
    expect(loaded.notes.some((n) => n.includes("stays entirely in this browser tab"))).toBe(true);
  });
});

describe("buildContextPack", () => {
  it("renders calibrated confidence guidance, line spans, evidence signals, and bounded snippets", () => {
    const md = buildContextPack({
      info: { repo: "local/app", branch: "working-tree", scope: null, via: "local folder", files: 12, units: 80 },
      query: "Redirect drops Authorization header when switching hosts across domains in auth.py",
      stage: "semantic",
      confidence: 0.32,
      hits: [
        {
          id: "src/auth.py::strip_auth",
          path: "src/auth.py",
          qualname: "strip_auth",
          kind: "function",
          line: 10,
          text: "def strip_auth(headers):\n    headers.pop('Authorization', None)\n",
          score: 2.1,
          bm25: 4.5,
          semantic: 0.61,
          reasons: ["named in issue"],
          why: [["Words shared with the issue", 1.15]],
        },
      ],
      files: [{ path: "src/auth.py", score: 2.1, functions: [], count: 1 }],
    });
    expect(md).toContain("# Allfather Localization Context Pack");
    expect(md).toContain("LOW (~32%");
    expect(md).toContain("do not anchor on #1");
    expect(md).toContain("`src/auth.py:10-12`");
    expect(md).toContain("Words shared with the issue (+1.15)");
    expect(md).toContain("## Top Candidate Files");

    const prompt = buildAiFixPrompt({
      info: { repo: "psf/requests", branch: "main", scope: null, via: "archive", files: 40, units: 300, sha: "abc1234" },
      query: "Redirect drops Authorization header when switching hosts across domains in auth.py",
      stage: "semantic",
      confidence: 0.85,
      hits: [
        {
          id: "src/auth.py::strip_auth",
          path: "src/auth.py",
          qualname: "strip_auth",
          kind: "function",
          line: 10,
          text: "def strip_auth(headers):\n    return headers\n",
          score: 2.1,
          bm25: 4.5,
          semantic: 0.61,
          reasons: ["named in issue"],
        },
      ],
    });
    expect(prompt).toContain("Identify the root cause");
    expect(prompt).toContain("HIGH (~85%");

    const comment = buildGithubComment({
      info: { repo: "psf/requests", branch: "main", scope: null, via: "archive", files: 40, units: 300, sha: "abc1234" },
      query: "Redirect drops Authorization header when switching hosts across domains in auth.py",
      stage: "semantic",
      confidence: 0.85,
      hits: [
        {
          id: "src/auth.py::strip_auth",
          path: "src/auth.py",
          qualname: "strip_auth",
          kind: "function",
          line: 10,
          text: "def strip_auth(headers):\n    return headers\n",
          score: 2.1,
          bm25: 4.5,
          semantic: 0.61,
          reasons: ["named in issue"],
        },
      ],
    });
    expect(comment).toContain("| 1 | `strip_auth` |");
    expect(comment).toContain("https://github.com/psf/requests/blob/abc1234/src/auth.py#L10");
  });
});

describe("parseBrowserQuery & unitMatchesFilter", () => {
  const sampleUnits: Unit[] = [
    { id: "src/auth.py::strip_auth", path: "src/auth.py", qualname: "strip_auth", kind: "function", line: 1, text: "def strip_auth(h):\n    return h.pop('Authorization')" },
    { id: "src/router.ts::matchRoute", path: "src/router.ts", qualname: "matchRoute", kind: "function", line: 1, text: "export function matchRoute(p: string) { return strip_auth(p); }" },
  ];

  it("leaves plain bug reports untouched (hasFilters = false)", () => {
    const q = parseBrowserQuery("TypeError: redirect drops Authorization header in auth.py");
    expect(q.hasFilters).toBe(false);
    expect(q.freeText).toContain("redirect drops Authorization");
  });

  it("parses lang:, path:, sym:, and /regex/ filters accurately", () => {
    const q = parseBrowserQuery("lang:ts path:src sym:match* /strip_auth/");
    expect(q.hasFilters).toBe(true);
    expect(q.langs).toEqual(["typescript", "tsx"]);
    expect(q.badges).toContain("lang:ts");
    expect(q.badges).toContain("/strip_auth/");
    expect(sampleUnits.filter((u) => unitMatchesFilter(u, q)).map((u) => u.id)).toEqual(["src/router.ts::matchRoute"]);
  });
});

describe("buildCallGraph", () => {
  it("resolves callers, callees, and cross-file call edges", () => {
    const units: Unit[] = [
      { id: "src/a.ts::outer", path: "src/a.ts", qualname: "outer", kind: "function", line: 1, text: "function outer() {\n  return helper();\n}" },
      { id: "src/b.ts::helper", path: "src/b.ts", qualname: "helper", kind: "function", line: 1, text: "export function helper() {\n  return 42;\n}" },
    ];
    const cg = buildCallGraph(units);
    expect(cg.callees("src/a.ts::outer")).toEqual(["src/b.ts::helper"]);
    expect(cg.callers("src/b.ts::helper")).toEqual(["src/a.ts::outer"]);
    expect(cg.fileEdges()).toEqual([["src/a.ts", "src/b.ts", 1]]);
  });
});

describe("confidenceFeatures extreme spread", () => {
  it("never produces NaN entropy on extreme score spreads", () => {
    const feats = confidenceFeatures(
      [
        { score: 1000, row: 0, x: new Float64Array(10) },
        { score: 0, row: 1, x: new Float64Array(10) },
      ],
      ["frame_name", "frame_both", "qual_mentioned", "name_in_code", "path_mentioned", "module_mentioned"],
      "A sufficiently long bug report describing an issue in detail.",
    );
    expect(feats.every((v) => Number.isFinite(v))).toBe(true);
  });
});
