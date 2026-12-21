export const SERVER = { depth: 50, maxChars: 8000, timeoutMs: 90_000, settleMs: 500 } as const;

import { type Lang, languageOf } from "./languages-rules.ts";
import { detectAnyLanguage } from "./universal.ts";

export const SERVER_WEIGHTS: Readonly<Record<string, number>> = { python: 1, go: 2, java: 2, javascript: 2, typescript: 2, rust: 2 };

export const SERVER_LANGUAGES: ReadonlySet<string> = new Set(Object.keys(SERVER_WEIGHTS));

export const SKIP_LANGUAGE_MODEL: ReadonlySet<string> = new Set(["python"]);

const family = (lang: Lang | null): string | null => (lang === "tsx" ? "typescript" : lang);

export function forServer(paths: string[]): string | null {
  return serverLanguage(paths.slice(0, SERVER.depth));
}

/** Universal GPU routing: Qwen3-Reranker-0.6B understands 100+ languages zero-shot (ADR 0034). */
export function forServerUniversal(paths: string[]): string | null {
  const exact = forServer(paths);
  if (exact) return exact;
  const slice = paths.slice(0, SERVER.depth);
  if (!slice.length) return null;
  const counts = new Map<string, number>();
  for (const p of slice) {
    const lang = detectAnyLanguage(p, true);
    if (lang) counts.set(lang, (counts.get(lang) ?? 0) + 1);
  }
  if (!counts.size) return null;
  const top = [...counts].sort((a, b) => b[1] - a[1])[0];
  return top ? top[0] : "multilang";
}

export function serverLanguage(paths: readonly string[]): string | null {
  const counts = new Map<string, number>();
  for (const p of paths) {
    const lang = family(languageOf(p));
    if (lang) counts.set(lang, (counts.get(lang) ?? 0) + 1);
  }
  const found = [...counts].find(([lang, n]) => SERVER_LANGUAGES.has(lang) && n * 2 > paths.length);
  return found ? found[0] : null;
}

export function servedLanguage(paths: readonly string[]): boolean {
  return serverLanguage(paths) !== null;
}

export class ServerUnavailable extends Error {
  readonly permanent: boolean;

  constructor(message: string, permanent = false) {
    super(message);
    this.permanent = permanent;
  }
}

const z = (x: number[]): number[] => {
  const mean = x.reduce((a, b) => a + b, 0) / x.length;
  const std = Math.sqrt(x.reduce((a, b) => a + (b - mean) ** 2, 0) / x.length);
  return std > 0 ? x.map((v) => (v - mean) / std) : x.map(() => 0);
};

export function blend<T>(items: T[], scores: number[][], depth: number = SERVER.depth, weight = 1): T[] {
  const n = Math.min(depth, items.length, ...scores.map((s) => s.length));
  if (!scores.length || n < 2) return items;
  const members = scores.map((s) => z(s.slice(0, n)));
  const base = z(Array.from({ length: n }, (_, i) => -Math.log1p(i + 1)));
  const combined = base.map((b, i) => b + weight * (members.reduce((a, m) => a + m[i], 0) / members.length));
  const order = combined.map((_, i) => i).sort((i, j) => combined[j] - combined[i] || i - j);
  return [...order.map((i) => items[i]), ...items.slice(n)];
}

export async function serverScores(endpoint: string, query: string, texts: string[], signal?: AbortSignal): Promise<number[][]> {
  const body = JSON.stringify({ query: query.slice(0, SERVER.maxChars), texts: texts.slice(0, SERVER.depth).map((t) => t.slice(0, SERVER.maxChars)) });
  const timeout = AbortSignal.timeout(SERVER.timeoutMs);
  const response = await fetch(endpoint, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body,
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  }).catch((err: unknown) => {
    if (signal?.aborted) throw err;
    throw new ServerUnavailable("no answer from the GPU server");
  });
  if (response.status === 501 || response.status === 404) throw new ServerUnavailable("not set up on this site", true);
  if (response.status === 429) throw new ServerUnavailable("too many requests from this address; try again in a minute");
  if (!response.ok) throw new ServerUnavailable("the GPU server did not answer");
  const out = (await response.json()) as { scores?: number[][] };
  if (!Array.isArray(out.scores) || !out.scores.length) throw new ServerUnavailable("the GPU server sent an unexpected answer");
  return out.scores;
}
