// Lightweight client-side call graph over indexed units (same-file preference + fanout cap).
// Powers interactive caller/callee chips in Search and call-link overlays in RepoMap.
import { detectAnyLanguage } from "./universal.ts";
import type { Unit } from "./types.ts";

function langFamily(path: string): string {
  const lang = detectAnyLanguage(path, true) ?? "python";
  if (lang === "javascript" || lang === "typescript" || lang === "tsx" || lang === "vue" || lang === "svelte" || lang === "astro") return "jsts";
  if (lang === "c" || lang === "cpp" || lang === "objc") return "cfamily";
  return lang;
}

const CALL_RE = /(?:^|[^\w$])([A-Za-z_][A-Za-z0-9_]*)\s*\(/g;
const KEYWORDS = new Set([
  "if", "for", "while", "switch", "catch", "with", "return", "throw", "typeof", "sizeof",
  "new", "delete", "await", "yield", "def", "class", "function", "func", "fn", "match",
  "elif", "except", "assert", "print", "super", "import", "from", "export", "const", "let", "var",
]);
const MAX_CANDIDATES = 48;
const MAX_FANOUT = 5;

export interface CallGraph {
  callers(unitId: string, limit?: number): string[];
  callees(unitId: string, limit?: number): string[];
  /** File-level cross-file call edges [fromPath, toPath, edgeCount]. */
  fileEdges(): [string, string, number][];
}

export function buildCallGraph(units: readonly Unit[]): CallGraph {
  const byShort = new Map<string, number[]>();
  const idToIdx = new Map<string, number>();
  const families = new Array<string>(units.length);
  for (let i = 0; i < units.length; i++) {
    idToIdx.set(units[i].id, i);
    families[i] = langFamily(units[i].path);
    const q = units[i].qualname;
    const short = q.slice(q.lastIndexOf(".") + 1);
    if (short.length <= 2) continue;
    let list = byShort.get(short);
    if (!list) {
      list = [];
      byShort.set(short, list);
    }
    list.push(i);
  }

  const outEdges: number[][] = Array.from({ length: units.length }, () => []);
  const inEdges: number[][] = Array.from({ length: units.length }, () => []);
  const fileEdgeCounts = new Map<string, number>();

  for (let caller = 0; caller < units.length; caller++) {
    const u = units[caller];
    const callerFamily = families[caller];
    const seenCallee = new Set<number>();
    const seenName = new Set<string>();
    const body = u.text;
    const nl = body.indexOf("\n");
    const scanText = nl >= 0 ? body.slice(nl + 1) : body;
    CALL_RE.lastIndex = 0;
    let m: RegExpExecArray | null;
    while ((m = CALL_RE.exec(scanText)) !== null) {
      const name = m[1];
      if (name.length <= 2 || KEYWORDS.has(name) || seenName.has(name)) continue;
      seenName.add(name);
      const cands = byShort.get(name);
      if (!cands || cands.length > MAX_CANDIDATES) continue;
      const nonSelf = cands.filter((c) => c !== caller && families[c] === callerFamily);
      if (!nonSelf.length) continue;
      const local = nonSelf.filter((c) => units[c].path === u.path);
      const kept = local.length ? local : nonSelf;
      if (kept.length > MAX_FANOUT) continue;
      for (const callee of kept) {
        if (seenCallee.has(callee)) continue;
        seenCallee.add(callee);
        outEdges[caller].push(callee);
        inEdges[callee].push(caller);
        if (u.path !== units[callee].path) {
          const key = `${u.path}\0${units[callee].path}`;
          fileEdgeCounts.set(key, (fileEdgeCounts.get(key) ?? 0) + 1);
        }
      }
    }
  }

  let cachedFileEdges: [string, string, number][] | null = null;
  return {
    callers(unitId: string, limit = 6): string[] {
      const idx = idToIdx.get(unitId);
      if (idx === undefined) return [];
      return inEdges[idx].slice(0, limit).map((i) => units[i].id);
    },
    callees(unitId: string, limit = 6): string[] {
      const idx = idToIdx.get(unitId);
      if (idx === undefined) return [];
      return outEdges[idx].slice(0, limit).map((i) => units[i].id);
    },
    fileEdges(): [string, string, number][] {
      if (!cachedFileEdges) {
        cachedFileEdges = [...fileEdgeCounts.entries()]
          .map(([k, count]): [string, string, number] => {
            const sep = k.indexOf("\0");
            return [k.slice(0, sep), k.slice(sep + 1), count];
          })
          .sort((a, b) => b[2] - a[2]);
      }
      return cachedFileEdges;
    },
  };
}
