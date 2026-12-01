import type { RankStage, RepoInfo, WireHit } from "../worker/protocol.ts";

export const INVESTIGATION_SCHEMA = "allfather-investigation-v1";
export const MAX_CANDIDATES = 20;
// Fits every bounded field, including JSON escapes and multilingual notes.
export const MAX_INVESTIGATION_BYTES = 2_000_000;
export type EvidenceStatus = "unreviewed" | "supports" | "contradicts" | "inconclusive";
export interface Candidate {
  id: string; path: string; line: number; qualname: string;
  rank: number; stage: RankStage; status: EvidenceStatus; check: string; outcome: string;
}
export interface Investigation {
  schema: typeof INVESTIGATION_SCHEMA;
  repo: string; reference: string; snapshot: string; scope: string | null;
  issue: string; candidates: Candidate[];
}

/** Tree hashes identify content but cannot be used as GitHub blob commit URLs. */
export function sourceReference(info: Pick<RepoInfo, "sha" | "branch">): string {
  return /^commit:[0-9a-f]{40}$/i.test(info.sha ?? "") ? info.sha!.slice(7) : info.branch;
}
export function pinnedReference(reference: string): boolean { return /^[0-9a-f]{40}$/i.test(reference); }
export function investigationKey(info: Pick<RepoInfo, "repo" | "sha" | "scope">): string {
  return `allfather:investigation:${JSON.stringify([info.repo, info.sha, info.scope])}`;
}
export function createInvestigation(info: RepoInfo, issue = ""): Investigation {
  if (!info.sha || info.partial) throw new Error("Wait for the repository to finish loading.");
  return { schema: INVESTIGATION_SCHEMA, repo: info.repo, reference: sourceReference(info), snapshot: info.sha,
    scope: info.scope, issue: issue.slice(0, 10000), candidates: [] };
}
export function addCandidate(doc: Investigation, hit: WireHit, rank: number, stage: RankStage): Investigation {
  if (doc.candidates.some(c => c.id === hit.id)) return doc;
  if (doc.candidates.length >= MAX_CANDIDATES) throw new Error(`Keep up to ${MAX_CANDIDATES} candidates per investigation. Export this one before starting another.`);
  return { ...doc, candidates: [...doc.candidates, { id: hit.id, path: hit.path, line: hit.line, qualname: hit.qualname,
    rank, stage, status: "unreviewed", check: "", outcome: "" }] };
}
function text(value: unknown, max: number): value is string { return typeof value === "string" && value.length <= max; }
function path(value: unknown): value is string {
  return text(value, 1000) && !!value && !value.startsWith("/") && !/[\\\u0000-\u001f]/.test(value) && !value.split("/").some(p => p === ".." || p === "." || !p);
}
export function parseInvestigation(raw: string): Investigation {
  if (raw.length > MAX_INVESTIGATION_BYTES || new TextEncoder().encode(raw).byteLength > MAX_INVESTIGATION_BYTES) throw new Error("Investigation file is too large.");
  const d = JSON.parse(raw) as Investigation;
  if (!d || d.schema !== INVESTIGATION_SCHEMA || !text(d.repo, 200) || !/^[\w.-]+\/[\w.-]+$/.test(d.repo)
    || d.repo.split("/").some(p => p === "." || p === "..") || !text(d.reference, 200) || !d.reference
    || !text(d.snapshot, 200) || !d.snapshot || !(d.scope === null || path(d.scope)) || !text(d.issue, 10000)
    || !Array.isArray(d.candidates) || d.candidates.length > MAX_CANDIDATES) throw new Error("Invalid investigation file.");
  if (/^commit:[0-9a-f]{40}$/i.test(d.snapshot) && d.reference.toLowerCase() !== d.snapshot.slice(7).toLowerCase()) throw new Error("Investigation source reference does not match its commit snapshot.");
  const seen = new Set<string>();
  for (const c of d.candidates) {
    if (!c || !text(c.id, 2000) || !c.id || seen.has(c.id) || !path(c.path) || !text(c.qualname, 1000)
      || !Number.isSafeInteger(c.line) || c.line < 1 || !Number.isSafeInteger(c.rank) || c.rank < 1 || c.rank > 1000
      || !["instant", "semantic", "rerank", "server"].includes(c.stage)
      || !["unreviewed", "supports", "contradicts", "inconclusive"].includes(c.status)
      || !text(c.check, 2000) || !text(c.outcome, 4000)) throw new Error("Invalid investigation candidate.");
    seen.add(c.id);
  }
  // Copy only public notebook fields; imported extras never become model inputs or HTML.
  return { schema: INVESTIGATION_SCHEMA, repo: d.repo, reference: d.reference, snapshot: d.snapshot, scope: d.scope, issue: d.issue,
    candidates: d.candidates.map(c => ({ id: c.id, path: c.path, line: c.line, qualname: c.qualname, rank: c.rank, stage: c.stage, status: c.status, check: c.check, outcome: c.outcome })) };
}
export function sameSnapshot(doc: Investigation, info: RepoInfo): boolean {
  return doc.repo === info.repo && doc.snapshot === info.sha && doc.scope === info.scope;
}
export function candidateUrl(doc: Investigation, candidate: Candidate): string {
  return `https://github.com/${doc.repo}/blob/${encodeURIComponent(doc.reference)}/${candidate.path.split("/").map(encodeURIComponent).join("/")}#L${candidate.line}`;
}
export function readInvestigation(info: RepoInfo): { doc: Investigation | null; error: string | null } {
  try {
    const raw = localStorage.getItem(investigationKey(info));
    if (raw === null) return { doc: null, error: null };
    const doc = parseInvestigation(raw);
    if (!sameSnapshot(doc, info)) throw new Error("Saved investigation belongs to another snapshot.");
    return { doc, error: null };
  } catch { return { doc: null, error: "Saved notes could not be read. Import an exported copy or start in this tab." }; }
}
export function persistInvestigation(info: RepoInfo, doc: Investigation | null): boolean {
  try {
    if (doc) localStorage.setItem(investigationKey(info), JSON.stringify(doc));
    else localStorage.removeItem(investigationKey(info));
    return true;
  } catch { return false; }
}
