// Structured code-search filter parser & matcher for the browser engine.
// When a query contains no filters or /regex/, `hasFilters` is false so standard bug-report
// ranking stays 100% identical to Python parity.
import { detectAnyLanguage } from "./universal.ts";
import type { Unit } from "./types.ts";

const LANG_ALIASES: Record<string, string[]> = {
  py: ["python"],
  python: ["python"],
  js: ["javascript"],
  javascript: ["javascript"],
  jsx: ["javascript"],
  ts: ["typescript", "tsx"],
  typescript: ["typescript", "tsx"],
  tsx: ["tsx"],
  go: ["go"],
  golang: ["go"],
  java: ["java"],
  rs: ["rust"],
  rust: ["rust"],
  c: ["c"],
  cpp: ["cpp"],
  "c++": ["cpp"],
  cxx: ["cpp"],
  cs: ["csharp"],
  csharp: ["csharp"],
  "c#": ["csharp"],
  kt: ["kotlin"],
  kotlin: ["kotlin"],
  swift: ["swift"],
  rb: ["ruby"],
  ruby: ["ruby"],
  php: ["php"],
  scala: ["scala"],
  dart: ["dart"],
  ex: ["elixir"],
  elixir: ["elixir"],
  zig: ["zig"],
  sh: ["shell"],
  bash: ["shell"],
  zsh: ["shell"],
  shell: ["shell"],
  lua: ["lua"],
  r: ["r"],
  pl: ["perl"],
  perl: ["perl"],
  hs: ["haskell"],
  haskell: ["haskell"],
  ml: ["ocaml"],
  ocaml: ["ocaml"],
  sol: ["solidity"],
  solidity: ["solidity"],
  sql: ["sql"],
  tf: ["hcl"],
  terraform: ["hcl"],
  hcl: ["hcl"],
  vue: ["vue"],
  svelte: ["svelte"],
  astro: ["astro"],
  objc: ["objc"],
  groovy: ["groovy"],
  jl: ["julia"],
  julia: ["julia"],
  erl: ["erlang"],
  erlang: ["erlang"],
  clj: ["clojure"],
  clojure: ["clojure"],
  fs: ["fsharp"],
  fsharp: ["fsharp"],
  nim: ["nim"],
  proto: ["proto"],
  graphql: ["graphql"],
  gql: ["graphql"],
  dockerfile: ["dockerfile"],
  docker: ["dockerfile"],
  makefile: ["makefile"],
  make: ["makefile"],
};

export interface BrowserQuery {
  freeText: string;
  langs: string[];
  paths: string[];
  excludePaths: string[];
  files: string[];
  kinds: string[];
  syms: string[];
  regex: RegExp | null;
  regexRaw: string | null;
  badges: string[];
  hasFilters: boolean;
}

function splitTokens(raw: string): string[] {
  const out: string[] = [];
  let cur = "";
  let quote: string | null = null;
  for (let i = 0; i < raw.length; i++) {
    const ch = raw[i];
    if (quote) {
      if (ch === quote) quote = null;
      else cur += ch;
    } else if (ch === '"' || ch === "'") {
      quote = ch;
    } else if (/\s/.test(ch)) {
      if (cur) {
        out.push(cur);
        cur = "";
      }
    } else {
      cur += ch;
    }
  }
  if (cur) out.push(cur);
  return out;
}

function globToRegex(pat: string): RegExp {
  const escaped = pat.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".");
  return new RegExp(`^${escaped}$`, "i");
}

export function parseBrowserQuery(raw: string): BrowserQuery {
  const langs: string[] = [];
  const paths: string[] = [];
  const excludePaths: string[] = [];
  const files: string[] = [];
  const kinds: string[] = [];
  const syms: string[] = [];
  const badges: string[] = [];
  const free: string[] = [];
  let regex: RegExp | null = null;
  let regexRaw: string | null = null;

  // Only inspect tokens when a filter prefix or /regex/ syntax is plausibly present
  // (fast path keeps multiline bug reports untouched).
  if (!/(?:^|\s)(?:-?(?:lang|language|path|file|kind|sym|symbol):|\/\S+\/i?(?:\s|$))/i.test(raw)) {
    return {
      freeText: raw,
      langs,
      paths,
      excludePaths,
      files,
      kinds,
      syms,
      regex,
      regexRaw,
      badges,
      hasFilters: false,
    };
  }

  for (const tok of splitTokens(raw)) {
    if (tok.length >= 3 && tok.startsWith("/") && (tok.endsWith("/") || tok.endsWith("/i"))) {
      const ci = tok.endsWith("/i");
      const pat = ci ? tok.slice(1, -2) : tok.slice(1, -1);
      try {
        regex = new RegExp(pat, ci ? "i" : "");
        regexRaw = tok;
        badges.push(tok);
        continue;
      } catch {
        // invalid regex falls back to literal query token
      }
    }
    const colon = tok.indexOf(":");
    if (colon > 0 && !tok.includes("::")) {
      const k = tok.slice(0, colon).toLowerCase();
      const v = tok.slice(colon + 1).trim();
      if (v) {
        if (k === "lang" || k === "language") {
          const matched: string[] = [];
          for (const part of v.toLowerCase().split(",")) {
            const trimmed = part.trim();
            if (!trimmed) continue;
            const mapped = LANG_ALIASES[trimmed] ?? [trimmed];
            matched.push(...mapped);
          }
          if (matched.length) {
            langs.push(...matched);
            badges.push(`lang:${v.toLowerCase()}`);
            continue;
          }
        } else if (k === "path") {
          paths.push(v.toLowerCase().replace(/\\/g, "/"));
          badges.push(`path:${v}`);
          continue;
        } else if (k === "-path" || k === "!path") {
          excludePaths.push(v.toLowerCase().replace(/\\/g, "/"));
          badges.push(`-path:${v}`);
          continue;
        } else if (k === "file") {
          files.push(v.toLowerCase());
          badges.push(`file:${v}`);
          continue;
        } else if (k === "kind") {
          const ks = v.toLowerCase().split(",").map((s) => s.trim()).filter(Boolean);
          if (ks.length) {
            kinds.push(...ks);
            badges.push(`kind:${v.toLowerCase()}`);
            continue;
          }
        } else if (k === "sym" || k === "symbol") {
          syms.push(v.toLowerCase());
          badges.push(`sym:${v}`);
          continue;
        }
      }
    }
    free.push(tok);
  }

  const dedupLangs = [...new Set(langs)];
  const dedupKinds = [...new Set(kinds)];
  const hasFilters =
    dedupLangs.length > 0 ||
    paths.length > 0 ||
    excludePaths.length > 0 ||
    files.length > 0 ||
    dedupKinds.length > 0 ||
    syms.length > 0 ||
    regex !== null;

  return {
    freeText: hasFilters ? free.join(" ") : raw,
    langs: dedupLangs,
    paths,
    excludePaths,
    files,
    kinds: dedupKinds,
    syms,
    regex,
    regexRaw,
    badges,
    hasFilters,
  };
}

export function unitMatchesFilter(u: Unit, q: BrowserQuery): boolean {
  if (!q.hasFilters) return true;
  if (q.langs.length) {
    const lang = detectAnyLanguage(u.path, true);
    if (!lang || !q.langs.includes(lang)) return false;
  }
  if (q.kinds.length && !q.kinds.includes(u.kind)) return false;
  const pLow = u.path.toLowerCase();
  for (const inc of q.paths) if (!pLow.includes(inc)) return false;
  for (const exc of q.excludePaths) if (pLow.includes(exc)) return false;
  if (q.files.length) {
    const fname = pLow.slice(pLow.lastIndexOf("/") + 1);
    for (const f of q.files) {
      if (!fname.includes(f) && !globToRegex(f).test(fname)) return false;
    }
  }
  if (q.syms.length) {
    const qLow = u.qualname.toLowerCase();
    const short = qLow.slice(qLow.lastIndexOf(".") + 1);
    for (const s of q.syms) {
      const re = globToRegex(s);
      if (!qLow.includes(s) && !re.test(qLow) && !re.test(short)) return false;
    }
  }
  if (q.regex && !q.regex.test(u.text) && !q.regex.test(u.qualname)) return false;
  return true;
}
