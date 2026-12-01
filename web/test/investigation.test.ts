import { afterEach, describe, expect, it, vi } from "vitest";
import { addCandidate, candidateUrl, createInvestigation, investigationKey, MAX_CANDIDATES, MAX_INVESTIGATION_BYTES, parseInvestigation, persistInvestigation, readInvestigation, sameSnapshot, sourceReference } from "../src/lib/investigation.ts";
import type { RepoInfo, WireHit } from "../src/worker/protocol.ts";

const info: RepoInfo = { repo: "owner/project", branch: "main", scope: null, via: "archive", sha: "commit:" + "a".repeat(40), files: 1, units: 1, notes: [], fromCache: false, timings: { loadMs: 1, indexMs: 1 } };
const hit: WireHit = { id: "a", path: "src/a b.py", line: 12, qualname: "load", kind: "function", text: "def load(): pass", score: 1, bm25: 1, semantic: null, reasons: [] };
afterEach(() => vi.unstubAllGlobals());

describe("local investigations", () => {
  it("preserves snapshot identity and does not confuse tree hashes with commits", () => {
    expect(sourceReference(info)).toBe("a".repeat(40));
    expect(sourceReference({ ...info, sha: "b".repeat(40) })).toBe("main");
    const doc = addCandidate(createInvestigation(info, "bug"), hit, 3, "instant");
    expect(candidateUrl(doc, doc.candidates[0])).toBe(`https://github.com/owner/project/blob/${"a".repeat(40)}/src/a%20b.py#L12`);
    expect(sameSnapshot(doc, { ...info, sha: "b".repeat(40) })).toBe(false);
    expect(sameSnapshot(doc, { ...info, scope: "src" })).toBe(false);
    expect(() => createInvestigation({ ...info, sha: null })).toThrow();
    expect(() => createInvestigation({ ...info, partial: { filesDone: 1, filesTotal: 2 } })).toThrow();
  });
  it("deduplicates candidates without losing notes and bounds notebook size", () => {
    let doc = addCandidate(createInvestigation(info), hit, 1, "semantic");
    doc.candidates[0].outcome = "observed";
    expect(addCandidate(doc, hit, 2, "server")).toBe(doc);
    for (let i = 1; i < MAX_CANDIDATES; i++) doc = addCandidate(doc, { ...hit, id: String(i) }, 1, "instant");
    expect(() => addCandidate(doc, { ...hit, id: "extra" }, 1, "instant")).toThrow(/20/);
  });
  it("round trips only notebook fields and stores no source text or private labels", () => {
    const doc = addCandidate(createInvestigation(info, "<script>alert(1)</script>"), hit, 1, "instant");
    const restored = parseInvestigation(JSON.stringify({ ...doc, reference_hypothesis: "private", candidates: [{ ...doc.candidates[0], text: hit.text }] }));
    expect(restored).toEqual(doc);
    expect(JSON.stringify(restored)).not.toContain("def load");
    expect(JSON.stringify(restored)).not.toContain("reference_hypothesis");
  });
  it.each(["../secret", "/absolute", "bad\\path", "a/../../x", "a\u0000b"])("rejects unsafe imported paths: %s", path => {
    const doc = addCandidate(createInvestigation(info), { ...hit, path }, 1, "instant");
    expect(() => parseInvestigation(JSON.stringify(doc))).toThrow();
  });
  it("rejects oversized, duplicate and invalid candidates", () => {
    const doc = addCandidate(createInvestigation(info), hit, 1, "instant");
    expect(() => parseInvestigation("x".repeat(MAX_INVESTIGATION_BYTES + 1))).toThrow(/large/);
    expect(() => parseInvestigation("界".repeat(Math.ceil(MAX_INVESTIGATION_BYTES / 3)))).toThrow(/large/);
    expect(() => parseInvestigation(JSON.stringify({ ...doc, candidates: [...doc.candidates, ...doc.candidates] }))).toThrow();
    expect(() => parseInvestigation(JSON.stringify({ ...doc, candidates: [{ ...doc.candidates[0], status: "confirmed-cause" }] }))).toThrow();
  });
  it.each(["界", "\ud800"])("round trips full notebooks with multilingual or escaped notes: %s", character => {
    let doc = createInvestigation(info, character.repeat(10000));
    for (let i = 0; i < MAX_CANDIDATES; i++) {
      doc = addCandidate(doc, { ...hit, id: String(i) }, 1, "instant");
      doc.candidates[i].check = character.repeat(2000);
      doc.candidates[i].outcome = character.repeat(4000);
    }
    const exported = JSON.stringify(doc, null, 2) + "\n";
    expect(new TextEncoder().encode(exported).byteLength).toBeGreaterThan(200000);
    expect(new TextEncoder().encode(exported).byteLength).toBeLessThan(MAX_INVESTIGATION_BYTES);
    expect(parseInvestigation(exported)).toEqual(doc);
  });
  it("rejects commit links that disagree with the imported snapshot", () => {
    const doc = createInvestigation(info);
    for (const reference of ["main", "b".repeat(40)]) {
      expect(() => parseInvestigation(JSON.stringify({ ...doc, reference }))).toThrow(/commit snapshot/);
    }
    expect(parseInvestigation(JSON.stringify({ ...doc, reference: "A".repeat(40) })).snapshot).toBe(info.sha);
    const tree = createInvestigation({ ...info, sha: "b".repeat(40) });
    expect(parseInvestigation(JSON.stringify(tree)).reference).toBe("main");
  });
  it("handles unavailable storage without silently reporting success", () => {
    vi.stubGlobal("localStorage", { getItem() { throw new Error(); }, setItem() { throw new Error(); }, removeItem() { throw new Error(); } });
    expect(readInvestigation(info).error).toBeTruthy();
    expect(persistInvestigation(info, createInvestigation(info))).toBe(false);
    expect(persistInvestigation(info, null)).toBe(false);
  });
  it("writes only on explicit persistence and rejects mismatched saved state", () => {
    const entries = new Map<string, string>();
    vi.stubGlobal("localStorage", { getItem: (k: string) => entries.get(k) ?? null, setItem: (k: string, v: string) => entries.set(k, v), removeItem: (k: string) => entries.delete(k) });
    const doc = createInvestigation(info, "private report");
    expect(entries.size).toBe(0);
    expect(persistInvestigation(info, doc)).toBe(true);
    expect(readInvestigation(info).doc).toEqual(doc);
    entries.set(investigationKey(info), JSON.stringify({ ...doc, snapshot: "other" }));
    expect(readInvestigation(info).doc).toBeNull();
    expect(persistInvestigation(info, null)).toBe(true);
    expect(entries.size).toBe(0);
  });
});
