// 3-Tier Universal Language Engine for the browser (TypeScript port of allfather/parsing/universal.py).
// Tier 1 (7 Tree-sitter WASM grammars): Python, JS, TS, TSX, Go, Java, Rust (exact AST parity).
// Tier 2 (40+ languages): zero-WASM structural declaration & scope parser (C, C++, C#, Kotlin,
//   Swift, Ruby, PHP, Scala, Dart, Elixir, Zig, Shell, Lua, R, Perl, Haskell, OCaml, Solidity,
//   SQL, HCL/Terraform, Vue/Svelte/Astro, ObjC, Groovy, Julia, Erlang, Clojure, F#, Nim, Fortran,
//   Verilog, Proto, GraphQL, Crystal, Gleam, Odin, Mojo, Move, Cairo, Nix, CMake, Makefile, Dockerfile).
// Tier 3 (universal fallback): clean structural line blocks for every other non-binary text/code file.
import { isTestPathAny, languageOf } from "./languages-rules.ts";
import type { Chunk, UnitKind } from "./types.ts";

export const TIER2_EXTENSIONS: Readonly<Record<string, string>> = {
  ".c": "c",
  ".h": "c",
  ".cc": "cpp",
  ".cpp": "cpp",
  ".cxx": "cpp",
  ".c++": "cpp",
  ".hh": "cpp",
  ".hpp": "cpp",
  ".hxx": "cpp",
  ".ipp": "cpp",
  ".cu": "cpp",
  ".cuh": "cpp",
  ".cs": "csharp",
  ".kt": "kotlin",
  ".kts": "kotlin",
  ".swift": "swift",
  ".rb": "ruby",
  ".rake": "ruby",
  ".gemspec": "ruby",
  ".php": "php",
  ".phtml": "php",
  ".scala": "scala",
  ".sc": "scala",
  ".dart": "dart",
  ".ex": "elixir",
  ".exs": "elixir",
  ".zig": "zig",
  ".sh": "shell",
  ".bash": "shell",
  ".zsh": "shell",
  ".fish": "shell",
  ".lua": "lua",
  ".r": "r",
  ".pl": "perl",
  ".pm": "perl",
  ".hs": "haskell",
  ".lhs": "haskell",
  ".ml": "ocaml",
  ".mli": "ocaml",
  ".sol": "solidity",
  ".sql": "sql",
  ".tf": "hcl",
  ".tfvars": "hcl",
  ".hcl": "hcl",
  ".vue": "vue",
  ".svelte": "svelte",
  ".astro": "astro",
  ".m": "objc",
  ".mm": "objc",
  ".groovy": "groovy",
  ".gradle": "groovy",
  ".jl": "julia",
  ".erl": "erlang",
  ".hrl": "erlang",
  ".clj": "clojure",
  ".cljs": "clojure",
  ".cljc": "clojure",
  ".fs": "fsharp",
  ".fsi": "fsharp",
  ".fsx": "fsharp",
  ".nim": "nim",
  ".v": "vlang",
  ".f90": "fortran",
  ".f95": "fortran",
  ".f03": "fortran",
  ".f": "fortran",
  ".for": "fortran",
  ".sv": "verilog",
  ".svh": "verilog",
  ".proto": "proto",
  ".graphql": "graphql",
  ".gql": "graphql",
  ".cr": "crystal",
  ".gleam": "gleam",
  ".odin": "odin",
  ".mojo": "mojo",
  ".move": "move",
  ".cairo": "cairo",
  ".d": "d",
  ".pas": "pascal",
  ".adb": "ada",
  ".ads": "ada",
  ".cob": "cobol",
  ".cbl": "cobol",
  ".asm": "assembly",
  ".s": "assembly",
  ".wat": "wat",
  ".nix": "nix",
  ".cmake": "cmake",
  ".mk": "makefile",
  ".dockerfile": "dockerfile",
};

const TIER3_TEXT_EXTENSIONS = new Set([
  ".yaml", ".yml", ".toml", ".xml", ".html", ".htm", ".css", ".scss", ".sass", ".less",
  ".tex", ".ini", ".cfg", ".conf", ".prisma", ".thrift", ".avsc", ".jsonc", ".json5",
  ".bzl", ".star", ".ps1", ".psm1", ".bat", ".cmd", ".vim", ".el", ".lisp", ".scm",
  ".rkt", ".awk", ".sed", ".glsl", ".hlsl", ".wgsl", ".metal",
]);

const SPECIAL_FILENAMES: Readonly<Record<string, string>> = {
  makefile: "makefile",
  gnumakefile: "makefile",
  dockerfile: "dockerfile",
  "cmakelists.txt": "cmake",
  gemfile: "ruby",
  rakefile: "ruby",
  vagrantfile: "ruby",
  podfile: "ruby",
  justfile: "makefile",
  build: "starlark",
  "build.bazel": "starlark",
  workspace: "starlark",
};

const BINARY_OR_SKIP_EXTENSIONS = new Set([
  ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svg", ".pdf",
  ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar", ".jar", ".war", ".whl",
  ".wasm", ".bin", ".exe", ".dll", ".so", ".dylib", ".o", ".a", ".lib", ".obj",
  ".pyc", ".pyo", ".class", ".woff", ".woff2", ".ttf", ".otf", ".eot",
  ".mp3", ".mp4", ".wav", ".ogg", ".webm", ".avi", ".mov",
  ".sqlite", ".sqlite3", ".db", ".npy", ".npz", ".pt", ".pth", ".onnx",
  ".safetensors", ".parquet", ".arrow", ".lock", ".sum", ".map",
  ".jsonl", ".csv", ".tsv", ".txt", ".md", ".rst", ".json",
]);

const SKIP_FILENAMES = new Set([
  "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock",
  "cargo.lock", "composer.lock", "gemfile.lock", "go.sum", "flake.lock",
]);

/** Canonical language name across Tier 1 (Tree-sitter), Tier 2 (40+ languages), or Tier 3 (`text`). */
export function detectAnyLanguage(path: string, allowTier3 = true): string | null {
  const norm = path.replace(/\\/g, "/");
  const low = norm.toLowerCase();
  if (low.endsWith(".min.js") || low.endsWith(".min.css") || low.endsWith(".d.ts") || low.endsWith(".bundle.js")) return null;
  const name = low.slice(low.lastIndexOf("/") + 1);
  if (SKIP_FILENAMES.has(name)) return null;

  const t1 = languageOf(norm);
  if (t1) return t1;
  if (name in SPECIAL_FILENAMES) return SPECIAL_FILENAMES[name];

  const dot = name.lastIndexOf(".");
  if (dot >= 0) {
    const ext = name.slice(dot);
    if (ext in TIER2_EXTENSIONS) return TIER2_EXTENSIONS[ext];
    if (TIER3_TEXT_EXTENSIONS.has(ext)) return allowTier3 ? ext.slice(1) : null;
    if (BINARY_OR_SKIP_EXTENSIONS.has(ext)) return null;
    return allowTier3 ? "text" : null;
  }
  return null;
}

export function languageTier(path: string): 0 | 1 | 2 | 3 {
  if (languageOf(path)) return 1;
  const lang = detectAnyLanguage(path, true);
  if (!lang) return 0;
  const low = path.replace(/\\/g, "/").toLowerCase();
  const name = low.slice(low.lastIndexOf("/") + 1);
  if (name in SPECIAL_FILENAMES) return 2;
  const dot = name.lastIndexOf(".");
  if (dot >= 0 && name.slice(dot) in TIER2_EXTENSIONS) return 2;
  return 3;
}

export function isUniversalTestPath(path: string): boolean {
  if (isTestPathAny(path)) return true;
  const parts = path.replace(/\\/g, "/").split("/");
  const name = parts[parts.length - 1].toLowerCase();
  const dirs = parts.slice(0, -1).map((d) => d.toLowerCase());
  if (
    dirs.some(
      (d) =>
        d === "spec" ||
        d === "specs" ||
        d === "test" ||
        d === "tests" ||
        d === "__tests__" ||
        d === "testing" ||
        d === "unit_tests",
    )
  ) return true;
  if (name.endsWith(".t.sol")) return true;
  const dot = name.lastIndexOf(".");
  const stem = dot >= 0 ? name.slice(0, dot) : name;
  const ext = dot >= 0 ? name.slice(dot) : "";
  const testExt = new Set([".c", ".cc", ".cpp", ".cs", ".kt", ".swift", ".rb", ".php", ".scala", ".dart", ".ex", ".exs", ".zig", ".sol", ".lua", ".jl", ".cr", ".gleam"]);
  if (!testExt.has(ext)) return false;
  return ["_test", "_tests", "_spec", ".test", ".spec", "test", "tests", "spec", "suite"].some((s) => stem.endsWith(s));
}

const HASH_COMMENT_LANGS = new Set(["ruby", "elixir", "shell", "r", "perl", "hcl", "julia", "nim", "crystal", "mojo", "nix", "cmake", "makefile", "dockerfile", "yaml", "yml", "toml"]);
const DASH_COMMENT_LANGS = new Set(["lua", "haskell", "sql", "ada"]);
const SEMI_COMMENT_LANGS = new Set(["clojure", "assembly", "wat", "el", "lisp", "scm", "rkt"]);
const PERCENT_COMMENT_LANGS = new Set(["erlang", "tex"]);
const END_BLOCK_LANGS = new Set(["ruby", "elixir", "lua", "julia", "crystal"]);
const TOPLEVEL_LANGS = new Set(["haskell", "ocaml", "fsharp", "nim", "mojo", "sql", "fortran", "erlang", "clojure", "makefile", "dockerfile", "cmake", "nix", "ada", "cobol", "assembly"]);

const KEYWORDS = new Set([
  "if", "else", "for", "foreach", "while", "switch", "case", "catch", "try", "return", "throw",
  "sizeof", "typeof", "alignof", "decltype", "static_assert", "lock", "fixed", "checked", "unchecked",
  "new", "delete", "using", "namespace", "typedef", "struct", "class",
  "enum", "union", "interface", "trait", "impl", "match", "when", "guard", "defer",
  "repeat", "do", "def", "defp", "defmodule", "fn", "fun", "func", "function", "sub",
  "proc", "end", "begin", "then", "elsif", "elif", "unless", "until", "rescue", "ensure",
  "require", "import", "include", "export", "module", "package", "public", "private",
  "protected", "static", "const", "let", "var", "val", "mut", "pub", "async", "await",
  "yield", "assert", "print", "println", "echo", "super", "this", "self", "true", "false",
  "null", "nil", "none", "void",
]);

function splitLines(text: string): string[] {
  const lines = text.split(/\r\n|\r|\n/);
  if (lines.length && lines[lines.length - 1] === "") lines.pop();
  return lines;
}

export function stripCommentsAndStrings(lines: readonly string[], lang: string): string[] {
  const hashC = HASH_COMMENT_LANGS.has(lang);
  const dashC = DASH_COMMENT_LANGS.has(lang);
  const semiC = SEMI_COMMENT_LANGS.has(lang);
  const pctC = PERCENT_COMMENT_LANGS.has(lang);
  const slashC = !(hashC || dashC || semiC || pctC) || lang === "php" || lang === "hcl" || lang === "perl";
  let inBlock = false;
  return lines.map((ln) => {
    let out = "";
    let quote: string | null = null;
    for (let i = 0; i < ln.length; i++) {
      const ch = ln[i];
      const nxt = ln[i + 1] ?? "";
      if (inBlock) {
        if (ch === "*" && nxt === "/") {
          inBlock = false;
          out += "  ";
          i++;
        } else out += " ";
        continue;
      }
      if (quote) {
        if (ch === "\\" && i + 1 < ln.length) {
          out += "  ";
          i++;
        } else if (ch === quote) {
          quote = null;
          out += ch;
        } else out += " ";
        continue;
      }
      if (slashC && ch === "/" && nxt === "*") {
        inBlock = true;
        out += "  ";
        i++;
        continue;
      }
      if (slashC && ch === "/" && nxt === "/") break;
      if (hashC && ch === "#") break;
      if (dashC && ch === "-" && nxt === "-") break;
      if (semiC && ch === ";") break;
      if (pctC && ch === "%") break;
      if (ch === '"' || ch === "'" || ch === "`") {
        if (
          ch === "'" &&
          lang === "cpp" &&
          i > 0 &&
          i + 1 < ln.length &&
          /[0-9a-fA-F]/.test(ln[i - 1]) &&
          /[0-9a-fA-F]/.test(nxt)
        ) {
          out += ch;
          continue;
        }
        quote = ch;
        out += ch;
        continue;
      }
      out += ch;
    }
    return out;
  });
}

const TYPE_RE = /^\s*(?:(?:public|private|protected|internal|export|abstract|final|sealed|open|data|value|partial|static|readonly|pub(?:\([^)]*\))?|unsafe|extern|declare)\s+)*(?:class|struct|interface|trait|protocol|enum|record|object|extension|contract|library|namespace|module|service|message|type|union|mixin)\s+([A-Za-z_][\w:.$]*)/;
const KW_FUNC_RE = /^\s*(?:(?:public|private|protected|internal|export|static|inline|override|open|final|abstract|virtual|extern|suspend|async|unsafe|pub(?:\([^)]*\))?|local|comptime|pure|view|payable|mutating|nonmutating|class|shared|tailrec|operator|infix|const)\s+)*(?:function|func|fun|fn|defmacro|defguard|defp|def|constructor|deinit|init|modifier|method|proc|sub)\b\s*(?:<[^>]*>\s*)?([A-Za-z_][\w.:$]*)?/;
const C_FUNC_RE = /^\s*(?:template\s*<[^>]*>\s*)?(?:(?:static|inline|extern|virtual|constexpr|consteval|explicit|friend|override|final|public|private|protected|internal|async|unsafe|readonly|sealed|new|partial|unsigned|signed|const|volatile|struct|enum|typename|__global__|__device__|__host__)\s+)*[A-Za-z_][\w:<>,*[\]&?\s]{0,80}?\s+([A-Za-z_~][\w:~]*)\s*\([^;]*\)\s*(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?(?:final\s*)?(?:throws\s+[\w.,\s]+)?(?:\{|$)/;
const RUBY_CLASS_RE = /^\s*(?:class|module|defmodule|defprotocol|defimpl)\s+([A-Za-z_][\w.:]*)/;
const RUBY_DEF_RE = /^\s*(?:def|defp|defmacro|defmacrop)\s+([A-Za-z_][\w.!?=]*)\b/;
const LUA_FUNC_RE = /^\s*(?:local\s+)?function\s+([A-Za-z_][\w.:]*)\s*\(|^\s*([A-Za-z_][\w.]*)\s*=\s*function\s*\(/;
const SHELL_FUNC_RE = /^\s*(?:function\s+([A-Za-z_][\w-]*)(?:\s*\(\s*\))?|([A-Za-z_][\w-]*)\s*\(\s*\))\s*\{?/;
const R_FUNC_RE = /^\s*([A-Za-z_.][\w.]*)\s*(?:<-|=)\s*function\s*\(/;
const SQL_DDL_RE = /^\s*create\s+(?:or\s+replace\s+)?(?:temp(?:orary)?\s+)?(function|procedure|view|materialized\s+view|table|trigger|index)\s+(?:if\s+not\s+exists\s+)?([A-Za-z_"`][\w."`]*)/i;
const HCL_BLOCK_RE = /^\s*(resource|data|module|variable|output|provider|locals)\s+(?:"([^"]+)"(?:\s+"([^"]+)")?)?/;
const CLOJURE_DEF_RE = /^\s*\((?:defn-?|defmacro|defmethod|defmulti|defprotocol|defrecord|deftype|def|ns)\s+([A-Za-z_*+!?<>=/-][\w.*+!?<>=/-]*)/;
const HASKELL_DECL_RE = /^(?:(data|newtype|type|class|instance)\s+([A-Z][\w']*)|([a-z_][\w']*)\s*(?:::|[^=\n]*=(?!=)))/;
const OCAML_DECL_RE = /^\s*(?:(module|type|class)\s+([A-Za-z_][\w']*)|let(?:\s+rec)?\s+([a-z_][\w']*))/;
const OBJC_DECL_RE = /^\s*(?:@(?:interface|implementation|protocol)\s+([A-Za-z_]\w*)|[-+]\s*\([^)]+\)\s*([A-Za-z_]\w*))/;
const ZIG_TYPE_RE = /^\s*(?:pub\s+)?const\s+([A-Za-z_]\w*)\s*=\s*(?:packed\s+|extern\s+)?(?:struct|enum|union)\b/;
const FORTRAN_DECL_RE = /^\s*(?:(?:pure|elemental|recursive|impure)\s+)*(module|program|subroutine|function|type)\s+([A-Za-z_]\w*)/i;
const ERLANG_FN_RE = /^([a-z_][\w@]*)\s*\(/;
const MAKE_TARGET_RE = /^([A-Za-z0-9_./-]+)\s*:(?!=)/;
const DOCKER_STAGE_RE = /^\s*FROM\s+\S+(?:\s+AS\s+([A-Za-z0-9_.-]+))?/i;
const END_OPENERS_RE = /\b(?:class|module|def|defp|defmodule|defprotocol|defimpl|defmacro|function|do|if|unless|case|begin|while|for)\b/g;
const END_CLOSE_RE = /\bend\b/g;

interface Span {
  qualname: string;
  kind: UnitKind;
  startLine: number;
  endLine: number;
}

function detectDecl(cleanLine: string, rawLine: string, lang: string): [string, UnitKind] | null {
  const s = cleanLine.trim();
  if (!s) return null;
  if (lang === "ruby" || lang === "elixir" || lang === "crystal") {
    const mc = RUBY_CLASS_RE.exec(cleanLine);
    if (mc) return [mc[1], "class"];
    const md = RUBY_DEF_RE.exec(cleanLine);
    if (md) return [md[1], "function"];
    return null;
  }
  if (lang === "lua") {
    const m = LUA_FUNC_RE.exec(cleanLine);
    return m ? [m[1] || m[2], "function"] : null;
  }
  if (lang === "shell") {
    const m = SHELL_FUNC_RE.exec(cleanLine);
    const name = m ? (m[1] || m[2]) : "";
    return name && !KEYWORDS.has(name.toLowerCase()) ? [name, "function"] : null;
  }
  if (lang === "r") {
    const m = R_FUNC_RE.exec(cleanLine);
    return m ? [m[1], "function"] : null;
  }
  if (lang === "sql") {
    const m = SQL_DDL_RE.exec(cleanLine);
    if (!m) return null;
    const obj = m[1].toLowerCase();
    return [m[2].replace(/^["`]|["`]$/g, ""), obj.includes("table") || obj.includes("view") ? "class" : "function"];
  }
  if (lang === "hcl") {
    const m = HCL_BLOCK_RE.exec(rawLine);
    if (!m) return null;
    const parts = [m[1], m[2], m[3]].filter(Boolean);
    return [parts.join("."), m[1] === "resource" || m[1] === "data" || m[1] === "module" ? "class" : "function"];
  }
  if (lang === "clojure") {
    const m = CLOJURE_DEF_RE.exec(cleanLine);
    return m ? [m[1], "function"] : null;
  }
  if (lang === "haskell") {
    const m = HASKELL_DECL_RE.exec(cleanLine);
    if (m?.[2]) return [m[2], "class"];
    if (m?.[3] && !KEYWORDS.has(m[3])) return [m[3], "function"];
    return null;
  }
  if (lang === "ocaml" || lang === "fsharp") {
    const m = OCAML_DECL_RE.exec(cleanLine);
    if (m?.[2]) return [m[2], "class"];
    if (m?.[3]) return [m[3], "function"];
    return null;
  }
  if (lang === "objc") {
    const m = OBJC_DECL_RE.exec(cleanLine);
    if (m?.[1]) return [m[1], "class"];
    if (m?.[2]) return [m[2], "method"];
  }
  if (lang === "zig") {
    const m = ZIG_TYPE_RE.exec(cleanLine);
    if (m) return [m[1], "class"];
  }
  if (lang === "fortran") {
    const m = FORTRAN_DECL_RE.exec(cleanLine);
    if (!m) return null;
    const kw = m[1].toLowerCase();
    return [m[2], kw === "module" || kw === "type" || kw === "program" ? "class" : "function"];
  }
  if (lang === "erlang") {
    const m = ERLANG_FN_RE.exec(cleanLine);
    return m ? [m[1], "function"] : null;
  }
  if (lang === "makefile") {
    const m = MAKE_TARGET_RE.exec(cleanLine);
    return m && !m[1].startsWith(".") ? [m[1], "function"] : null;
  }
  if (lang === "dockerfile") {
    const m = DOCKER_STAGE_RE.exec(rawLine);
    return m ? [`stage.${m[1] || "base"}`, "class"] : null;
  }
  const mt = TYPE_RE.exec(cleanLine);
  if (mt) {
    const name = mt[1].replace(/::/g, ".");
    if (!KEYWORDS.has(name.toLowerCase())) return [name, "class"];
  }
  const mf = KW_FUNC_RE.exec(cleanLine);
  if (mf) {
    let name = (mf[1] || "").replace(/::/g, ".");
    if (!name && (s.includes("constructor") || s.includes("init"))) name = s.includes("constructor") ? "constructor" : "init";
    if (name && (name === "init" || name === "constructor" || !KEYWORDS.has(name.toLowerCase()))) return [name, "function"];
  }
  if (["c", "cpp", "csharp", "dart", "groovy", "objc", "d", "vlang", "odin"].includes(lang)) {
    if (s.includes("(") && !s.endsWith(";") && !s.startsWith("return ") && !s.startsWith("else ") && !s.startsWith("case ")) {
      const mc = C_FUNC_RE.exec(cleanLine);
      if (mc) {
        const rawName = mc[1];
        const short = rawName.split("::").pop()!.replace(/^~/, "");
        if (short && !KEYWORDS.has(short.toLowerCase())) return [rawName.replace(/::/g, "."), "function"];
      }
    }
  }
  return null;
}

function fallbackBlocks(lines: readonly string[], target = 60): Span[] {
  const n = lines.length;
  const out: Span[] = [];
  let start = 1;
  while (start <= n) {
    while (start <= n && !lines[start - 1].trim()) start++;
    if (start > n) break;
    let end = Math.min(n, start + target - 1);
    if (end < n) {
      let best = end;
      for (let p = end; p > Math.max(start + 15, end - 18); p--) {
        if (!lines[p - 1].trim()) {
          best = p - 1;
          break;
        }
      }
      end = Math.max(start, best);
    }
    while (end > start && !lines[end - 1].trim()) end--;
    out.push({ qualname: `block@L${start}-L${end}`, kind: "function", startLine: start, endLine: end });
    start = end + 1;
  }
  return out;
}

const C_LIKE_LANGS = new Set(["c", "cpp", "csharp", "dart", "groovy", "objc", "d", "vlang", "odin", "java"]);
const LEADING_ATTR_RE = /^\s*(?:\[\[[^\]]*\]\]|\[[^\]]*\])\s*/;
const LEADING_TEMPLATE_RE = /^\s*template\s*<[^;{}]*>\s*/;
const LEADING_MACRO_RE = /^\s*[A-Z][A-Z0-9_]{2,}(?:\([^)]*\))?\s+/;
const C_OPERATOR_RE = /(?:([A-Za-z_]\w*(?:<[^;{}()]*>)?(?:::[A-Za-z_]\w*(?:<[^;{}()]*>)?)*)::)?(operator\s*(?:\(\)|\[\]|<<=|>>=|<=|>=|==|!=|<=>|&&|\|\||->\*|->|\+\+|--|<<|>>|\+=|-=|\*=|\/=|%=|&=|\|=|\^=|[+\-*/%^&|~!=<>,]))\s*\(/;
const C_QUAL_NAME_RE = /(?:^|[\s*&>])((?:[A-Za-z_]\w*(?:<[^;{}()]*>)?::)*~?[A-Za-z_]\w*)(?:<[^;{}()]*>)?\s*\(/g;
const C_CTOR_RE = /^\s*(?:(?:explicit|constexpr|consteval|inline|public|private|protected|internal|static|virtual)\s+)*((?:[A-Za-z_]\w*(?:<[^;{}()]*>)?::)?~?[A-Za-z_]\w*)\s*\(/;
const CS_PROP_RE = /^\s*(?:(?:public|private|protected|internal|static|virtual|override|abstract|sealed|new|readonly|required|unsafe|extern)\s+)+[A-Za-z_][\w.<>,?[\]\s]{0,60}?\s+([A-Za-z_]\w*)\s*(?:=>|\{)/;

function cleanCppQualname(raw: string): string {
  let s = raw.trim();
  for (let i = 0; i < 3; i++) {
    const nxt = s.replace(/<[^<>]*>/g, "");
    if (nxt === s) break;
    s = nxt;
  }
  return s.replace(/\s+/g, "").replace(/::/g, ".");
}

function stripCPrefixes(sig: string): string {
  let s = sig.trim();
  for (let i = 0; i < 6; i++) {
    const prev = s;
    s = s.replace(LEADING_ATTR_RE, "").replace(LEADING_TEMPLATE_RE, "").replace(LEADING_MACRO_RE, "");
    if (s === prev) break;
  }
  return s;
}

function detectCLikeDecl(sig: string, lang: string, parentClasses: string[]): [string, UnitKind, boolean] | null {
  const s = stripCPrefixes(sig);
  if (!s) return null;
  if (lang === "csharp" && !s.includes("(")) {
    const mp = CS_PROP_RE.exec(s);
    if (mp && mp[1] && !KEYWORDS.has(mp[1].toLowerCase())) return [mp[1], "function", s.includes("=>")];
    return null;
  }
  if (!s.includes("(")) return null;
  if (/^(?:#|return |else |case |throw |delete |using )/.test(s)) return null;
  const openP = s.indexOf("(");
  let depth = 0;
  let closeP = -1;
  for (let i = openP; i < s.length; i++) {
    if (s[i] === "(") depth++;
    else if (s[i] === ")") {
      depth--;
      if (depth === 0) {
        closeP = i;
        break;
      }
    }
  }
  if (closeP < 0) return null;
  const head = s.slice(0, openP + 1);
  const tail = s.slice(closeP + 1).trim();
  const isExprBodied = lang === "csharp" && tail.startsWith("=>");
  if (!isExprBodied) {
    if (tail.startsWith(";")) return null;
    if (tail.includes(";") && !tail.includes("{")) return null;
    if (!tail.includes("{") && (!tail || !/^[{:\-cnofvrwtAFNJM]/.test(tail))) return null;
  }
  if ((lang === "cpp" || lang === "c") && head.includes("operator")) {
    const mop = C_OPERATOR_RE.exec(head);
    if (mop) {
      const prefix = mop[1] ? `${cleanCppQualname(mop[1])}.` : "";
      return [`${prefix}${mop[2].replace(/\s+/g, "")}`, "function", false];
    }
  }
  const mf = C_FUNC_RE.exec(s);
  if (mf) {
    const cleaned = cleanCppQualname(mf[1]);
    const short = cleaned.split(".").pop()!.replace(/^~/, "");
    if (short && !KEYWORDS.has(short.toLowerCase())) return [cleaned, "function", isExprBodied];
  }
  const beforeParen = s.slice(0, openP).trimEnd();
  if (beforeParen.includes("=") && !beforeParen.includes("operator")) return null;
  const matches = [...head.matchAll(C_QUAL_NAME_RE)];
  if (matches.length) {
    const lastM = matches[matches.length - 1];
    const rawName = lastM[1];
    const cleaned = cleanCppQualname(rawName);
    const short = cleaned.split(".").pop()!.replace(/^~/, "");
    if (short && !KEYWORDS.has(short.toLowerCase())) {
      const prefixBefore = head.slice(0, lastM.index ?? 0).trim();
      const parentShort = parentClasses.length ? parentClasses[parentClasses.length - 1].split(".").pop()! : "";
      const parts = rawName.split("::");
      const isCtor = short === parentShort || rawName.startsWith("~")
        || (parts.length >= 2 && parts[parts.length - 2].split("<")[0] === short);
      if (prefixBefore || isCtor) return [cleaned, "function", isExprBodied];
    }
  }
  const mc = C_CTOR_RE.exec(head);
  if (mc) {
    const cleaned = cleanCppQualname(mc[1]);
    const short = cleaned.split(".").pop()!.replace(/^~/, "");
    const parentShort = parentClasses.length ? parentClasses[parentClasses.length - 1].split(".").pop()! : "";
    if (short && !KEYWORDS.has(short.toLowerCase()) && (short === parentShort || cleaned.startsWith("~") || cleaned.includes("."))) {
      return [cleaned, "function", isExprBodied];
    }
  }
  return null;
}

function joinCSignature(clean: readonly string[], idx: number, maxLines = 6): [string, number] {
  const first = clean[idx].trim();
  if (!first || first.startsWith("#")) return [clean[idx], idx];
  let opens = (first.match(/\(/g) ?? []).length;
  let closes = (first.match(/\)/g) ?? []).length;
  const needsMore = opens > closes || (opens > 0 && opens === closes && !first.includes("{") && !first.includes(";") && !first.includes("=>"));
  if (!needsMore) return [clean[idx], idx];
  const parts = [first];
  let last = idx;
  for (let j = idx + 1; j < Math.min(clean.length, idx + maxLines); j++) {
    const nxt = clean[j].trim();
    if (!nxt) break;
    parts.push(nxt);
    last = j;
    opens += (nxt.match(/\(/g) ?? []).length;
    closes += (nxt.match(/\)/g) ?? []).length;
    if (nxt.includes("{") || nxt.includes(";") || nxt.includes("=>")) break;
  }
  return [parts.join(" "), last];
}

function extractBraceSpans(lines: readonly string[], clean: readonly string[], lang: string): Span[] {
  const n = lines.length;
  const out: Span[] = [];
  const stack: { qual: string; kind: UnitKind; startLine: number; depth: number; pending: boolean; maxPending: number }[] = [];
  let depth = 0;
  let skipUntil = -1;
  for (let i = 0; i < n; i++) {
    const lnNo = i + 1;
    const cLn = clean[i];
    const opens = (cLn.match(/\{/g) ?? []).length;
    const closes = (cLn.match(/\}/g) ?? []).length;
    if (i > skipUntil) {
      const inFunc = stack.some((s) => s.kind === "function" || s.kind === "method");
      const parentClasses = stack.filter((s) => s.kind === "class").map((s) => s.qual);
      let decl = detectDecl(cLn, lines[i], lang);
      let exprEnd: number | null = null;
      let maxPending = 2;
      if (!decl && !inFunc && C_LIKE_LANGS.has(lang)) {
        const [sigStr, sigEnd] = joinCSignature(clean, i);
        const cDecl = detectCLikeDecl(sigStr, lang, parentClasses);
        if (cDecl) {
          decl = [cDecl[0], cDecl[1]];
          maxPending = Math.max(3, sigEnd - i + 3);
          if (cDecl[2]) {
            let endJ = sigEnd;
            while (endJ < Math.min(n - 1, sigEnd + 8) && !clean[endJ].includes(";")) endJ++;
            exprEnd = endJ + 1;
            skipUntil = endJ;
          } else if (sigEnd > i) {
            skipUntil = sigEnd - 1;
          }
        }
      }
      if (decl && !inFunc) {
        let [qual, kind] = decl;
        if (parentClasses.length && !qual.includes(".")) {
          qual = `${parentClasses[parentClasses.length - 1]}.${qual}`;
          if (kind === "function") kind = "method";
        }
        if (exprEnd != null) {
          out.push({ qualname: qual, kind, startLine: lnNo, endLine: exprEnd });
        } else {
          stack.push({ qual, kind, startLine: lnNo, depth, pending: opens === 0, maxPending });
        }
      }
    }
    depth = Math.max(0, depth + opens - closes);
    if (opens > 0) for (const item of stack) if (item.pending) item.pending = false;
    while (stack.length && !stack[stack.length - 1].pending && depth <= stack[stack.length - 1].depth) {
      const top = stack.pop()!;
      out.push({ qualname: top.qual, kind: top.kind, startLine: top.startLine, endLine: lnNo });
    }
    if (stack.length && stack[stack.length - 1].pending) {
      if (cLn.includes(";") && !cLn.includes("{") && C_LIKE_LANGS.has(lang)) {
        stack.pop();
      } else if (lnNo - stack[stack.length - 1].startLine >= stack[stack.length - 1].maxPending && !cLn.includes("{")) {
        const top = stack.pop()!;
        if (!C_LIKE_LANGS.has(lang)) {
          out.push({ qualname: top.qual, kind: top.kind, startLine: top.startLine, endLine: top.startLine });
        }
      }
    }
  }
  while (stack.length) {
    const top = stack.pop()!;
    out.push({ qualname: top.qual, kind: top.kind, startLine: top.startLine, endLine: n });
  }
  out.sort((a, b) => a.startLine - b.startLine || b.endLine - a.endLine);
  return out;
}

function extractEndBlockSpans(lines: readonly string[], clean: readonly string[], lang: string): Span[] {
  const n = lines.length;
  const out: Span[] = [];
  const stack: { qual: string; kind: UnitKind; startLine: number; depth: number }[] = [];
  let depth = 0;
  for (let i = 0; i < n; i++) {
    const lnNo = i + 1;
    const cLn = clean[i];
    const decl = detectDecl(cLn, lines[i], lang);
    if (decl) {
      let [qual, kind] = decl;
      const parentClasses = stack.filter((s) => s.kind === "class");
      if (parentClasses.length && !qual.includes(".")) {
        qual = `${parentClasses[parentClasses.length - 1].qual}.${qual}`;
        if (kind === "function") kind = "method";
      }
      if (!stack.some((s) => s.kind === "function" || s.kind === "method")) {
        stack.push({ qual, kind, startLine: lnNo, depth });
      }
    }
    let opens = (cLn.match(END_OPENERS_RE) ?? []).length;
    if (lang === "elixir" && /\b(?:def|defp|defmodule|defprotocol|defimpl|defmacro)\b.*\bdo\b/.test(cLn)) {
      opens = Math.max(1, opens - 1);
    }
    const closes = (cLn.match(END_CLOSE_RE) ?? []).length;
    depth = Math.max(0, depth + opens - closes);
    while (stack.length && depth <= stack[stack.length - 1].depth) {
      const top = stack.pop()!;
      out.push({ qualname: top.qual, kind: top.kind, startLine: top.startLine, endLine: lnNo });
    }
  }
  while (stack.length) {
    const top = stack.pop()!;
    out.push({ qualname: top.qual, kind: top.kind, startLine: top.startLine, endLine: n });
  }
  out.sort((a, b) => a.startLine - b.startLine || b.endLine - a.endLine);
  return out;
}

function extractTopLevelSpans(lines: readonly string[], clean: readonly string[], lang: string): Span[] {
  const n = lines.length;
  const starts: { sl: number; qual: string; kind: UnitKind }[] = [];
  for (let i = 0; i < n; i++) {
    const decl = detectDecl(clean[i], lines[i], lang);
    if (decl) starts.push({ sl: i + 1, qual: decl[0], kind: decl[1] });
  }
  return starts.map((item, idx) => {
    let el = idx + 1 < starts.length ? starts[idx + 1].sl - 1 : n;
    while (el > item.sl && !lines[el - 1].trim()) el--;
    return { qualname: item.qual, kind: item.kind, startLine: item.sl, endLine: el };
  });
}

function extractSfcScript(lines: readonly string[]): string[] {
  const start = lines.findIndex((ln) => /<script\b/i.test(ln));
  if (start < 0) return [...lines];
  let end = lines.length;
  for (let i = start + 1; i < lines.length; i++) {
    if (/<\/script>/i.test(lines[i])) {
      end = i;
      break;
    }
  }
  return lines.map((ln, idx) => (idx > start && idx < end ? ln : ""));
}

/** Chunk any Tier-2 or Tier-3 file with zero WASM downloads, preserving exact line ownership. */
export function chunkUniversal(source: string, path: string, lang?: string | null): Chunk[] {
  const detected = lang ?? detectAnyLanguage(path, true);
  if (!detected) return [];
  const lines = splitLines(source);
  if (!lines.length) return [];

  let spans: Span[];
  if (detected === "vue" || detected === "svelte" || detected === "astro") {
    const masked = extractSfcScript(lines);
    const clean = stripCommentsAndStrings(masked, "javascript");
    spans = extractBraceSpans(masked, clean, "javascript");
  } else if (languageTier(path) === 3) {
    spans = fallbackBlocks(lines);
  } else {
    const clean = stripCommentsAndStrings(lines, detected);
    if (END_BLOCK_LANGS.has(detected)) spans = extractEndBlockSpans(lines, clean, detected);
    else if (TOPLEVEL_LANGS.has(detected)) spans = extractTopLevelSpans(lines, clean, detected);
    else spans = extractBraceSpans(lines, clean, detected);
  }
  if (!spans.length) spans = fallbackBlocks(lines);

  const owner = new Int32Array(lines.length + 2).fill(-1);
  spans.forEach((s, i) => {
    for (let ln = s.startLine; ln <= Math.min(s.endLine, lines.length); ln++) owner[ln] = i;
  });
  const owned: string[][] = spans.map(() => []);
  lines.forEach((text, idx) => {
    if (owner[idx + 1] >= 0) owned[owner[idx + 1]].push(text);
  });
  return spans
    .map((s, i) => ({ qualname: s.qualname, kind: s.kind, line: s.startLine, text: owned[i].join("\n") }))
    .filter((c) => c.text.trim().length > 0);
}

const CPP_GDB_FRAME = /^[ \t]*#\d+\s+(?:0x[0-9a-f]+\s+in\s+)?([A-Za-z_~][\w:~<>]*)\s*\([^)\n]*\)\s+at\s+([^\s:()]+):\d+/gm;
const CSHARP_FRAME = /^[ \t]*at\s+([\w.<>+`]+)\([^)\n]*\)\s+in\s+(.+?\.cs):line\s+\d+/gm;
const RUBY_FRAME = /^[ \t]*(?:from\s+)?([^\s:]+\.rb):\d+:in\s+[`'](?:block\s+in\s+)?([^'\n]+)'/gm;
const PHP_STACK_FRAME = /^[ \t]*#\d+\s+([^\s(]+\.php)\(\d+\):\s*(?:[\w\\]+(?:->|::))?([A-Za-z_]\w*)\(/gm;
const PHP_LINE_ERR = /\bin\s+([^\s]+\.php)\s+on\s+line\s+\d+/g;
const GENERIC_PATH_LINE = /(?<![A-Za-z0-9_])([\w./\\-]+\.(?:c|h|cc|cpp|cxx|hh|hpp|hxx|cs|kt|kts|swift|rb|php|scala|dart|ex|exs|zig|sh|lua|sol|sql|tf|vue|svelte|m|mm|jl|erl|clj|fs|nim|proto|graphql|ya?ml|toml)):(\d+)\b/g;
const UNIVERSAL_PATH = /(?<![A-Za-z0-9_])([\w./\\-]+\.(?:c|h|cc|cpp|cxx|hh|hpp|hxx|cs|kt|kts|swift|rb|php|scala|dart|ex|exs|zig|sh|lua|sol|sql|tf|vue|svelte|m|mm|jl|erl|clj|fs|nim|proto|graphql|ya?ml|toml))\b/g;

function cleanFramePath(path: string): string {
  let p = path.trim().replaceAll("\\", "/");
  while (p.startsWith("./")) p = p.slice(2);
  return p;
}

function shortFn(name: string): string {
  let n = name.trim().split("<", 1)[0];
  for (const sep of ["::", ".", "->"]) {
    const idx = n.lastIndexOf(sep);
    if (idx >= 0) n = n.slice(idx + sep.length);
  }
  n = n.replace(/^~/, "");
  return n && !n.includes("{") ? n : "";
}

/** Extract Tier-2/3 stack frames and file paths (C/C++, C#, Ruby, PHP, Swift, Kotlin, etc.). */
export function extractUniversalMentions(text: string): { frames: [string, string][]; paths: string[] } {
  const frames: [string, string][] = [];
  for (const m of [...text.matchAll(CPP_GDB_FRAME)].reverse()) frames.push([cleanFramePath(m[2]), shortFn(m[1])]);
  for (const m of [...text.matchAll(CSHARP_FRAME)].reverse()) frames.push([cleanFramePath(m[2]), shortFn(m[1])]);
  for (const m of [...text.matchAll(RUBY_FRAME)].reverse()) frames.push([cleanFramePath(m[1]), shortFn(m[2])]);
  for (const m of [...text.matchAll(PHP_STACK_FRAME)].reverse()) frames.push([cleanFramePath(m[1]), shortFn(m[2])]);
  for (const m of text.matchAll(PHP_LINE_ERR)) frames.push([cleanFramePath(m[1]), ""]);
  const seen = new Set(frames.map(([p]) => p));
  for (const m of text.matchAll(GENERIC_PATH_LINE)) {
    const cp = cleanFramePath(m[1]);
    if (!seen.has(cp)) {
      seen.add(cp);
      frames.push([cp, ""]);
    }
  }
  const paths = [...new Set(Array.from(text.matchAll(UNIVERSAL_PATH), (m) => cleanFramePath(m[1])))];
  return { frames, paths };
}

