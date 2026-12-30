"""3-Tier Universal Language Engine: Tier-2 structural parser (40+ languages) + Tier-3 universal fallback.

Tier 1 (7 Tree-sitter grammars: Python, JS, TS, TSX, Go, Java, Rust) remains handled by
`allfather.parsing.symbols` for exact AST parity.
Tier 2 parses 40+ mainstream and systems languages (C, C++, C#, Kotlin, Swift, Ruby, PHP,
Scala, Dart, Elixir, Zig, Shell, Lua, R, Perl, Haskell, OCaml, Solidity, SQL, HCL/Terraform,
Vue/Svelte/Astro, Objective-C, Julia, Erlang, Clojure, F#, Nim, Fortran, Proto, GraphQL, etc.)
with comment/string-aware scope tracking, call-site extraction, import extraction, and AST-clean
reference discovery—with zero native binary dependencies.
Tier 3 splits any remaining non-binary code/config/text file into clean structural line blocks
so literally every repository in any language is searchable and rankable out of the box.
"""

from __future__ import annotations

import re

from allfather.parsing import symbols as tier1
from allfather.parsing.python_symbols import CLASS, FUNCTION, METHOD, Symbol

TIER2_EXTENSIONS: dict[str, str] = {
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
}

TIER3_TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".yaml",
        ".yml",
        ".toml",
        ".xml",
        ".html",
        ".htm",
        ".css",
        ".scss",
        ".sass",
        ".less",
        ".tex",
        ".ini",
        ".cfg",
        ".conf",
        ".prisma",
        ".thrift",
        ".avsc",
        ".jsonc",
        ".json5",
        ".bzl",
        ".star",
        ".ps1",
        ".psm1",
        ".bat",
        ".cmd",
        ".vim",
        ".el",
        ".lisp",
        ".scm",
        ".rkt",
        ".awk",
        ".sed",
        ".glsl",
        ".hlsl",
        ".wgsl",
        ".metal",
    }
)

SPECIAL_FILENAMES: dict[str, str] = {
    "makefile": "makefile",
    "gnumakefile": "makefile",
    "dockerfile": "dockerfile",
    "cmakelists.txt": "cmake",
    "gemfile": "ruby",
    "rakefile": "ruby",
    "vagrantfile": "ruby",
    "podfile": "ruby",
    "justfile": "makefile",
    "build": "starlark",
    "build.bazel": "starlark",
    "workspace": "starlark",
}

BINARY_OR_SKIP_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".svg",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".jar",
        ".war",
        ".whl",
        ".wasm",
        ".bin",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".o",
        ".a",
        ".lib",
        ".obj",
        ".pyc",
        ".pyo",
        ".class",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".eot",
        ".mp3",
        ".mp4",
        ".wav",
        ".ogg",
        ".webm",
        ".avi",
        ".mov",
        ".sqlite",
        ".sqlite3",
        ".db",
        ".npy",
        ".npz",
        ".pt",
        ".pth",
        ".onnx",
        ".safetensors",
        ".parquet",
        ".arrow",
        ".lock",
        ".sum",
        ".map",
        ".jsonl",
        ".csv",
        ".tsv",
        ".txt",
        ".md",
        ".rst",
        ".json",
    }
)

SKIP_FILENAMES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "uv.lock",
        "cargo.lock",
        "composer.lock",
        "gemfile.lock",
        "go.sum",
        "flake.lock",
    }
)


def detect_language(path: str, *, allow_tier3: bool = True) -> str | None:
    """Return canonical language name across Tier 1 (Tree-sitter), Tier 2 (40+ languages),
    or Tier 3 (`text`) for any searchable source/config file. Returns None for binaries/lockfiles."""
    norm = path.replace("\\", "/")
    low = norm.lower()
    if low.endswith((".min.js", ".min.css", ".d.ts", ".bundle.js")):
        return None
    name = low.rsplit("/", 1)[-1]
    if name in SKIP_FILENAMES:
        return None

    t1 = tier1.language_of(norm)
    if t1 is not None:
        return t1

    if name in SPECIAL_FILENAMES:
        return SPECIAL_FILENAMES[name]

    dot = name.rfind(".")
    if dot >= 0:
        ext = name[dot:]
        if ext in TIER2_EXTENSIONS:
            return TIER2_EXTENSIONS[ext]
        if ext in TIER3_TEXT_EXTENSIONS:
            return ext[1:] if allow_tier3 else None
        if ext in BINARY_OR_SKIP_EXTENSIONS:
            return None
        return "text" if allow_tier3 else None
    return None


def language_tier(path: str) -> int:
    """1 = Tree-sitter deep AST, 2 = structural declaration parser, 3 = universal block fallback, 0 = skip."""
    if tier1.language_of(path) is not None:
        return 1
    lang = detect_language(path, allow_tier3=True)
    if lang is None:
        return 0
    low = path.replace("\\", "/").lower()
    name = low.rsplit("/", 1)[-1]
    if name in SPECIAL_FILENAMES:
        return 2
    dot = name.rfind(".")
    if dot >= 0 and name[dot:] in TIER2_EXTENSIONS:
        return 2
    return 3


def is_universal_test_path(path: str) -> bool:
    """Test-file detection spanning Tier 1 + Tier 2 languages (C/C++, C#, Kotlin, Swift, Ruby, PHP, Dart, Elixir, Scala, Solidity)."""
    if tier1.is_test_path(path):
        return True
    parts = path.replace("\\", "/").split("/")
    name = parts[-1].lower()
    dirs = [p.lower() for p in parts[:-1]]
    if any(
        d in ("spec", "specs", "test", "tests", "__tests__", "testing", "unit_tests") for d in dirs
    ):
        return True
    stem = name.rsplit(".", 1)[0] if "." in name else name
    if name.endswith(".t.sol"):
        return True
    return any(
        stem.endswith(suf)
        for suf in (
            "_test",
            "_tests",
            "_spec",
            ".test",
            ".spec",
            "test",
            "tests",
            "spec",
            "suite",
        )
    ) and any(
        name.endswith(ext)
        for ext in (
            ".c",
            ".cc",
            ".cpp",
            ".cs",
            ".kt",
            ".swift",
            ".rb",
            ".php",
            ".scala",
            ".dart",
            ".ex",
            ".exs",
            ".zig",
            ".sol",
            ".lua",
            ".jl",
            ".cr",
            ".gleam",
        )
    )


_HASH_COMMENT_LANGS = frozenset(
    {
        "ruby",
        "elixir",
        "shell",
        "r",
        "perl",
        "hcl",
        "julia",
        "nim",
        "crystal",
        "mojo",
        "nix",
        "cmake",
        "makefile",
        "dockerfile",
        "yaml",
        "yml",
        "toml",
    }
)
_DASH_COMMENT_LANGS = frozenset({"lua", "haskell", "sql", "ada"})
_SEMI_COMMENT_LANGS = frozenset({"clojure", "assembly", "wat", "el", "lisp", "scm", "rkt"})
_PERCENT_COMMENT_LANGS = frozenset({"erlang", "tex"})

_END_BLOCK_LANGS = frozenset({"ruby", "elixir", "lua", "julia", "crystal"})
_INDENT_OR_TOP_LANGS = frozenset(
    {
        "haskell",
        "ocaml",
        "fsharp",
        "nim",
        "mojo",
        "sql",
        "fortran",
        "erlang",
        "clojure",
        "makefile",
        "dockerfile",
        "cmake",
        "nix",
        "ada",
        "cobol",
        "assembly",
    }
)

_C_STYLE_KEYWORDS = frozenset(
    {
        "if",
        "else",
        "for",
        "foreach",
        "while",
        "switch",
        "case",
        "catch",
        "try",
        "return",
        "throw",
        "sizeof",
        "typeof",
        "alignof",
        "decltype",
        "static_assert",
        "lock",
        "fixed",
        "checked",
        "unchecked",
        "new",
        "delete",
        "using",
        "namespace",
        "typedef",
        "struct",
        "class",
        "enum",
        "union",
        "interface",
        "trait",
        "impl",
        "match",
        "when",
        "guard",
        "defer",
        "repeat",
        "do",
        "def",
        "defp",
        "defmodule",
        "fn",
        "fun",
        "func",
        "function",
        "sub",
        "proc",
        "end",
        "begin",
        "then",
        "elsif",
        "elif",
        "unless",
        "until",
        "rescue",
        "ensure",
        "require",
        "import",
        "include",
        "export",
        "module",
        "package",
        "public",
        "private",
        "protected",
        "static",
        "const",
        "let",
        "var",
        "val",
        "mut",
        "pub",
        "async",
        "await",
        "yield",
        "assert",
        "print",
        "println",
        "echo",
        "super",
        "this",
        "self",
        "true",
        "false",
        "null",
        "nil",
        "none",
        "void",
    }
)


def strip_comments_and_strings(lines: list[str], lang: str) -> list[str]:
    """Return same-length lines with comments and string contents blanked out (preserving line numbers)."""
    hash_c = lang in _HASH_COMMENT_LANGS
    dash_c = lang in _DASH_COMMENT_LANGS
    semi_c = lang in _SEMI_COMMENT_LANGS
    pct_c = lang in _PERCENT_COMMENT_LANGS
    slash_c = not (hash_c or dash_c or semi_c or pct_c) or lang in ("php", "hcl", "perl")

    in_block = False
    out: list[str] = []
    for ln in lines:
        buf: list[str] = []
        i = 0
        n = len(ln)
        quote: str | None = None
        while i < n:
            ch = ln[i]
            nxt = ln[i + 1] if i + 1 < n else ""
            if in_block:
                if ch == "*" and nxt == "/":
                    in_block = False
                    buf.append("  ")
                    i += 2
                else:
                    buf.append(" ")
                    i += 1
                continue
            if quote is not None:
                if ch == "\\" and i + 1 < n:
                    buf.append("  ")
                    i += 2
                elif ch == quote:
                    quote = None
                    buf.append(ch)
                    i += 1
                else:
                    buf.append(" ")
                    i += 1
                continue
            if slash_c and ch == "/" and nxt == "*":
                in_block = True
                buf.append("  ")
                i += 2
                continue
            if slash_c and ch == "/" and nxt == "/":
                break
            if hash_c and ch == "#":
                break
            if dash_c and ch == "-" and nxt == "-":
                break
            if semi_c and ch == ";":
                break
            if pct_c and ch == "%":
                break
            if ch in ('"', "'", "`"):
                if (
                    ch == "'"
                    and lang == "cpp"
                    and i > 0
                    and i + 1 < n
                    and ln[i - 1] in "0123456789abcdefABCDEF"
                    and nxt in "0123456789abcdefABCDEF"
                ):
                    buf.append(ch)
                    i += 1
                    continue
                quote = ch
                buf.append(ch)
                i += 1
                continue
            buf.append(ch)
            i += 1
        out.append("".join(buf))
    return out


# Declaration regexes per language family
_TYPE_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|export|abstract|final|sealed|open|data|value|"
    r"partial|static|readonly|pub(?:\([^)]*\))?|unsafe|extern|declare)\s+)*"
    r"(?:class|struct|interface|trait|protocol|enum|record|object|extension|contract|library|"
    r"namespace|module|service|message|type|union|mixin)\s+([A-Za-z_][\w:.$]*)"
)
_KW_FUNC_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|export|static|inline|override|open|final|"
    r"abstract|virtual|extern|suspend|async|unsafe|pub(?:\([^)]*\))?|local|comptime|pure|"
    r"view|payable|mutating|nonmutating|class|shared|tailrec|operator|infix|const)\s+)*"
    r"(?:function|func|fun|fn|defmacro|defguard|defp|def|constructor|deinit|init|modifier|"
    r"method|proc|sub)\b\s*(?:<[^>]*>\s*)?([A-Za-z_][\w.:$]*)?"
)
_C_FUNC_RE = re.compile(
    r"^\s*(?:template\s*<[^>]*>\s*)?"
    r"(?:(?:static|inline|extern|virtual|constexpr|consteval|explicit|friend|override|final|"
    r"public|private|protected|internal|async|unsafe|readonly|sealed|new|partial|unsigned|"
    r"signed|const|volatile|struct|enum|typename|__global__|__device__|__host__)\s+)*"
    r"[A-Za-z_][\w:<>,*\[\]&?\s]{0,80}?\s+([A-Za-z_~][\w:~]*)\s*\([^;]*\)\s*"
    r"(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?(?:final\s*)?(?:throws\s+[\w.,\s]+)?(?:\{|$)"
)
_RUBY_ELIXIR_CLASS_RE = re.compile(
    r"^\s*(?:class|module|defmodule|defprotocol|defimpl)\s+([A-Za-z_][\w.:]*)"
)
_RUBY_ELIXIR_DEF_RE = re.compile(r"^\s*(?:def|defp|defmacro|defmacrop)\s+([A-Za-z_][\w.!?=]*)\b")
_LUA_FUNC_RE = re.compile(
    r"^\s*(?:local\s+)?function\s+([A-Za-z_][\w.:]*)\s*\(|^\s*([A-Za-z_][\w.]*)\s*=\s*function\s*\("
)
_SHELL_FUNC_RE = re.compile(
    r"^\s*(?:function\s+([A-Za-z_][\w-]*)(?:\s*\(\s*\))?|([A-Za-z_][\w-]*)\s*\(\s*\))\s*\{?"
)
_R_FUNC_RE = re.compile(r"^\s*([A-Za-z_.][\w.]*)\s*(?:<-|=)\s*function\s*\(")
_SQL_DDL_RE = re.compile(
    r"^\s*create\s+(?:or\s+replace\s+)?(?:temp(?:orary)?\s+)?"
    r"(function|procedure|view|materialized\s+view|table|trigger|index)\s+"
    r"(?:if\s+not\s+exists\s+)?([A-Za-z_\"`][\w.\"`]*)",
    re.I,
)
_HCL_BLOCK_RE = re.compile(
    r'^\s*(resource|data|module|variable|output|provider|locals)\s+(?:"([^"]+)"(?:\s+"([^"]+)")?)?'
)
_CLOJURE_DEF_RE = re.compile(
    r"^\s*\((?:defn-?|defmacro|defmethod|defmulti|defprotocol|defrecord|deftype|def|ns)\s+([A-Za-z_*+!?<>=/-][\w.*+!?<>=/-]*)"
)
_HASKELL_DECL_RE = re.compile(
    r"^(?:(data|newtype|type|class|instance)\s+([A-Z][\w']*)|([a-z_][\w']*)\s*(?:::|[^=\n]*=(?!=)))"
)
_OCAML_DECL_RE = re.compile(
    r"^\s*(?:(module|type|class)\s+([A-Za-z_][\w']*)|let(?:\s+rec)?\s+([a-z_][\w']*))"
)
_OBJC_DECL_RE = re.compile(
    r"^\s*(?:@(?:interface|implementation|protocol)\s+([A-Za-z_]\w*)|[-+]\s*\([^)]+\)\s*([A-Za-z_]\w*))"
)
_ZIG_TYPE_RE = re.compile(
    r"^\s*(?:pub\s+)?const\s+([A-Za-z_]\w*)\s*=\s*(?:packed\s+|extern\s+)?(?:struct|enum|union)\b"
)
_FORTRAN_DECL_RE = re.compile(
    r"^\s*(?:(?:pure|elemental|recursive|impure)\s+)*(module|program|subroutine|function|type)\s+([A-Za-z_]\w*)",
    re.I,
)
_ERLANG_FN_RE = re.compile(r"^([a-z_][\w@]*)\s*\(")
_MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9_./-]+)\s*:(?!=)")
_DOCKER_STAGE_RE = re.compile(r"^\s*FROM\s+\S+(?:\s+AS\s+([A-Za-z0-9_.-]+))?", re.I)

_END_OPENERS_RE = re.compile(
    r"\b(?:class|module|def|defp|defmodule|defprotocol|defimpl|defmacro|function|do|if|unless|case|begin|while|for)\b"
)
_END_CLOSE_RE = re.compile(r"\bend\b")


def _extract_sfc_script(lines: list[str]) -> tuple[int, list[str]]:
    """For Vue/Svelte/Astro SFCs, locate the <script> block and preserve 1-based line offsets."""
    start = -1
    for i, ln in enumerate(lines):
        if re.search(r"<script\b", ln, re.I):
            start = i + 1
            break
    if start < 0:
        return 0, lines
    end = len(lines)
    for j in range(start, len(lines)):
        if re.search(r"</script>", lines[j], re.I):
            end = j
            break
    masked = [""] * start + lines[start:end] + [""] * (len(lines) - end)
    return start, masked


def _fallback_blocks(lines: list[str], path: str, target_lines: int = 60) -> list[Symbol]:
    """Tier-3 universal structural block chunker: breaks cleanly at blank lines/headings."""
    n = len(lines)
    if n == 0:
        return []
    blocks: list[Symbol] = []
    start = 1
    while start <= n:
        # skip leading blank lines
        while start <= n and not lines[start - 1].strip():
            start += 1
        if start > n:
            break
        end = min(n, start + target_lines - 1)
        if end < n:
            # look backwards up to 15 lines for a clean blank-line break
            best = end
            for probe in range(end, max(start + 15, end - 18), -1):
                if not lines[probe - 1].strip():
                    best = probe - 1
                    break
            end = max(start, best)
        while end > start and not lines[end - 1].strip():
            end -= 1
        blocks.append(
            Symbol(
                path=path,
                qualname=f"block@L{start}-L{end}",
                kind=FUNCTION,
                start_line=start,
                end_line=end,
                col=0,
                nested=False,
            )
        )
        start = end + 1
    return blocks


def _detect_decl(clean_line: str, raw_line: str, lang: str) -> tuple[str, str] | None:
    """Return (name, kind) if `clean_line` starts a declaration in `lang`, else None."""
    s = clean_line.strip()
    if not s:
        return None
    if lang in ("ruby", "elixir", "crystal"):
        m = _RUBY_ELIXIR_CLASS_RE.match(clean_line)
        if m:
            return m.group(1), CLASS
        m = _RUBY_ELIXIR_DEF_RE.match(clean_line)
        if m:
            return m.group(1), FUNCTION
        return None
    if lang == "lua":
        m = _LUA_FUNC_RE.match(clean_line)
        if m:
            return (m.group(1) or m.group(2)), FUNCTION
        return None
    if lang == "shell":
        m = _SHELL_FUNC_RE.match(clean_line)
        if m:
            name = m.group(1) or m.group(2)
            if name and name.lower() not in _C_STYLE_KEYWORDS:
                return name, FUNCTION
        return None
    if lang == "r":
        m = _R_FUNC_RE.match(clean_line)
        if m:
            return m.group(1), FUNCTION
        return None
    if lang == "sql":
        m = _SQL_DDL_RE.match(clean_line)
        if m:
            obj = m.group(1).lower()
            name = m.group(2).strip('"`')
            return name, (CLASS if "table" in obj or "view" in obj else FUNCTION)
        return None
    if lang == "hcl":
        m = _HCL_BLOCK_RE.match(raw_line)
        if m:
            kind_kw, a, b = m.group(1), m.group(2), m.group(3)
            parts = [p for p in (kind_kw, a, b) if p]
            return ".".join(parts), (
                CLASS if kind_kw in ("resource", "data", "module") else FUNCTION
            )
        return None
    if lang == "clojure":
        m = _CLOJURE_DEF_RE.match(clean_line)
        if m:
            return m.group(1), FUNCTION
        return None
    if lang == "haskell":
        m = _HASKELL_DECL_RE.match(clean_line)
        if m:
            if m.group(2):
                return m.group(2), CLASS
            if m.group(3) and m.group(3) not in _C_STYLE_KEYWORDS:
                return m.group(3), FUNCTION
        return None
    if lang in ("ocaml", "fsharp"):
        m = _OCAML_DECL_RE.match(clean_line)
        if m:
            if m.group(2):
                return m.group(2), CLASS
            if m.group(3):
                return m.group(3), FUNCTION
        return None
    if lang == "objc":
        m = _OBJC_DECL_RE.match(clean_line)
        if m:
            if m.group(1):
                return m.group(1), CLASS
            if m.group(2):
                return m.group(2), METHOD
    if lang == "zig":
        m = _ZIG_TYPE_RE.match(clean_line)
        if m:
            return m.group(1), CLASS
    if lang == "fortran":
        m = _FORTRAN_DECL_RE.match(clean_line)
        if m:
            kw = m.group(1).lower()
            return m.group(2), (CLASS if kw in ("module", "type", "program") else FUNCTION)
        return None
    if lang == "erlang":
        m = _ERLANG_FN_RE.match(clean_line)
        if m:
            return m.group(1), FUNCTION
        return None
    if lang == "makefile":
        m = _MAKE_TARGET_RE.match(clean_line)
        if m and not m.group(1).startswith("."):
            return m.group(1), FUNCTION
        return None
    if lang == "dockerfile":
        m = _DOCKER_STAGE_RE.match(raw_line)
        if m:
            return f"stage.{m.group(1) or 'base'}", CLASS
        return None

    # Generic keyword-based type or function declaration (Kotlin, Swift, PHP, Scala, Zig, Solidity, Nim, Julia, etc.)
    m = _TYPE_RE.match(clean_line)
    if m:
        name = m.group(1).replace("::", ".")
        if name.lower() not in _C_STYLE_KEYWORDS:
            return name, CLASS

    m = _KW_FUNC_RE.match(clean_line)
    if m:
        name = (m.group(1) or "").replace("::", ".")
        if not name and ("constructor" in s or "init" in s):
            name = "constructor" if "constructor" in s else "init"
        if name and (name in ("init", "constructor") or name.lower() not in _C_STYLE_KEYWORDS):
            return name, FUNCTION

    # C / C++ / C# / Dart / Groovy / ObjC / D / V / Odin typed function/method signatures
    if (
        lang in ("c", "cpp", "csharp", "dart", "groovy", "objc", "d", "vlang", "odin", "java")
        and "(" in s
        and not s.endswith(";")
        and not s.startswith(("return ", "else ", "case "))
    ):
        m = _C_FUNC_RE.match(clean_line)
        if m:
            raw_name = m.group(1)
            short = raw_name.rsplit("::", 1)[-1].lstrip("~")
            if short and short.lower() not in _C_STYLE_KEYWORDS:
                return raw_name.replace("::", "."), FUNCTION
    return None


_C_LIKE_LANGS = frozenset(
    {"c", "cpp", "csharp", "dart", "groovy", "objc", "d", "vlang", "odin", "java"}
)
_LEADING_ATTR_RE = re.compile(r"^\s*(?:\[\[[^\]]*\]\]|\[[^\]]*\])\s*")
_LEADING_TEMPLATE_RE = re.compile(r"^\s*template\s*<[^;{}]*>\s*")
_LEADING_MACRO_RE = re.compile(r"^\s*[A-Z][A-Z0-9_]{2,}(?:\([^)]*\))?\s+")
_C_OPERATOR_RE = re.compile(
    r"(?:([A-Za-z_]\w*(?:<[^;{}()]*>)?(?:::[A-Za-z_]\w*(?:<[^;{}()]*>)?)*)::)?(operator\s*(?:\(\)|\[\]|<<=|>>=|<=|>=|==|!=|<=>|&&|\|\||->\*|->|\+\+|--|<<|>>|\+=|-=|\*=|/=|%=|&=|\|=|\^=|[+\-*/%^&|~!=<>,]))\s*\("
)
_C_QUAL_NAME_RE = re.compile(
    r"(?:^|[\s*&>])((?:[A-Za-z_]\w*(?:<[^;{}()]*>)?::)*~?[A-Za-z_]\w*)(?:<[^;{}()]*>)?\s*\("
)
_C_CTOR_RE = re.compile(
    r"^\s*(?:(?:explicit|constexpr|consteval|inline|public|private|protected|internal|static|virtual)\s+)*"
    r"((?:[A-Za-z_]\w*(?:<[^;{}()]*>)?::)?~?[A-Za-z_]\w*)\s*\("
)
_CS_PROP_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|virtual|override|abstract|sealed|new|readonly|required|unsafe|extern)\s+)+"
    r"[A-Za-z_][\w.<>,?\[\]\s]{0,60}?\s+([A-Za-z_]\w*)\s*(?:=>|\{)"
)
_STRIP_TEMPLATE_ARGS_RE = re.compile(r"<[^<>]*>")


def _clean_cpp_qualname(raw: str) -> str:
    s = raw.strip()
    for _ in range(3):
        nxt = _STRIP_TEMPLATE_ARGS_RE.sub("", s)
        if nxt == s:
            break
        s = nxt
    s = re.sub(r"\s+", "", s)
    return s.replace("::", ".")


def _strip_c_prefixes(sig: str) -> str:
    s = sig.strip()
    for _ in range(6):
        prev = s
        s = _LEADING_ATTR_RE.sub("", s)
        s = _LEADING_TEMPLATE_RE.sub("", s)
        s = _LEADING_MACRO_RE.sub("", s)
        if s == prev:
            break
    return s


def _detect_c_like_decl(
    sig: str, lang: str, parent_classes: list[str]
) -> tuple[str, str, bool] | None:
    """Detect C/C++/C# functions, out-of-line methods, templates, operators, constructors,
    and C# properties / expression-bodied members (`=>`). Returns (name, kind, is_expr_bodied)."""
    s = _strip_c_prefixes(sig)
    if not s:
        return None
    if lang == "csharp" and "(" not in s:
        mp = _CS_PROP_RE.match(s)
        if mp:
            pname = mp.group(1)
            if pname and pname.lower() not in _C_STYLE_KEYWORDS:
                return pname, FUNCTION, "=>" in s
        return None
    if "(" not in s:
        return None
    if s.startswith(("#", "return ", "else ", "case ", "throw ", "delete ", "using ")):
        return None
    # Find the matching closing paren of the parameter list
    open_p = s.find("(")
    depth = 0
    close_p = -1
    for i in range(open_p, len(s)):
        ch = s[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                close_p = i
                break
    if close_p < 0:
        return None

    head = s[: open_p + 1]
    tail = s[close_p + 1 :].strip()
    is_expr_bodied = lang == "csharp" and tail.startswith("=>")

    # Reject function calls / prototypes ending with `;` (unless C# `=>` expression-bodied member)
    if not is_expr_bodied:
        if tail.startswith(";"):
            return None
        if "{" not in tail and (
            not tail
            or tail[0]
            not in (
                "{",
                ":",
                "-",
                "c",
                "n",
                "o",
                "f",
                "v",
                "r",
                "w",
                "t",
                "A",
                "F",
                "N",
                "J",
                "M",
            )
        ):
            return None
        if ";" in tail and "{" not in tail:
            return None

    # 1. C++ operator overloads (e.g. `operator<<`, `basic_json::operator[]`; also inside `.h` headers)
    if lang in ("c", "cpp") and "operator" in head:
        mop = _C_OPERATOR_RE.search(head)
        if mop:
            prefix = f"{_clean_cpp_qualname(mop.group(1))}." if mop.group(1) else ""
            op_name = re.sub(r"\s+", "", mop.group(2))
            return f"{prefix}{op_name}", FUNCTION, False

    # 2. Standard return-type + qualified/generic name before `(`
    m = _C_FUNC_RE.match(s)
    if m:
        raw_name = m.group(1)
        cleaned = _clean_cpp_qualname(raw_name)
        short = cleaned.rsplit(".", 1)[-1].lstrip("~")
        if short and short.lower() not in _C_STYLE_KEYWORDS:
            return cleaned, FUNCTION, is_expr_bodied

    # 3. Multi-word / template / generic / out-of-line signatures: scan last identifier before `(`
    before_paren = s[:open_p].rstrip()
    # Reject control-flow or assignment statements like `auto x = foo(`
    if "=" in before_paren and "operator" not in before_paren:
        return None
    matches = list(_C_QUAL_NAME_RE.finditer(head))
    if matches:
        raw_name = matches[-1].group(1)
        cleaned = _clean_cpp_qualname(raw_name)
        short = cleaned.rsplit(".", 1)[-1].lstrip("~")
        if short and short.lower() not in _C_STYLE_KEYWORDS:
            # Must either have a return-type token before it, OR be a constructor/destructor
            prefix_before = head[: matches[-1].start()].strip()
            parent_short = parent_classes[-1].rsplit(".", 1)[-1] if parent_classes else ""
            is_ctor_dtor = (
                short == parent_short
                or raw_name.startswith("~")
                or ("::" in raw_name and raw_name.split("::")[-2].split("<")[0] == short)
            )
            if prefix_before or is_ctor_dtor:
                return cleaned, FUNCTION, is_expr_bodied

    # 4. Bare constructor / destructor with optional modifiers
    mc = _C_CTOR_RE.match(head)
    if mc:
        cleaned = _clean_cpp_qualname(mc.group(1))
        short = cleaned.rsplit(".", 1)[-1].lstrip("~")
        parent_short = parent_classes[-1].rsplit(".", 1)[-1] if parent_classes else ""
        if (
            short
            and short.lower() not in _C_STYLE_KEYWORDS
            and (short == parent_short or cleaned.startswith("~") or "." in cleaned)
        ):
            return cleaned, FUNCTION, is_expr_bodied

    return None


def _join_c_signature(clean: list[str], idx: int, max_lines: int = 6) -> tuple[str, int]:
    """Join a potentially multi-line C/C++/C# signature starting at `idx`, returning (sig, last_idx)."""
    first = clean[idx].strip()
    if not first or first.startswith("#"):
        return clean[idx], idx
    # Only look ahead when the line has an open paren without closing, or a trailing `)` without `{`/`;`
    opens = first.count("(")
    closes = first.count(")")
    needs_more = (opens > closes) or (
        opens > 0
        and opens == closes
        and "{" not in first
        and ";" not in first
        and "=>" not in first
    )
    if not needs_more:
        return clean[idx], idx
    parts = [first]
    last = idx
    n = len(clean)
    for j in range(idx + 1, min(n, idx + max_lines)):
        nxt = clean[j].strip()
        if not nxt:
            break
        parts.append(nxt)
        last = j
        opens += nxt.count("(")
        closes += nxt.count(")")
        if "{" in nxt or ";" in nxt or "=>" in nxt:
            break
        if opens > 0 and opens == closes and nxt.endswith(")"):
            # Peek one more line for `{`, `where`, `->`, `:` or `=>`
            continue
    return " ".join(parts), last


def _extract_brace_symbols(
    lines: list[str], clean: list[str], path: str, lang: str
) -> list[Symbol]:
    n = len(lines)
    symbols: list[Symbol] = []
    # Stack entries: [qualname, kind, start_line, open_depth, pending_brace, max_pending_span]
    stack: list[list] = []
    brace_depth = 0
    skip_until = -1

    for idx in range(n):
        ln_no = idx + 1
        c_ln = clean[idx]
        opens = c_ln.count("{")
        closes = c_ln.count("}")

        if idx > skip_until:
            in_func = any(item[1] in (FUNCTION, METHOD) for item in stack)
            parent_scopes = [item[0] for item in stack if item[1] == CLASS]
            decl = _detect_decl(c_ln, lines[idx], lang)
            expr_end_line: int | None = None
            max_pending = 2

            if decl is None and not in_func and lang in _C_LIKE_LANGS:
                sig_str, sig_end = _join_c_signature(clean, idx)
                c_decl = _detect_c_like_decl(sig_str, lang, parent_scopes)
                if c_decl is not None:
                    raw_name, kind, is_expr = c_decl
                    decl = (raw_name, kind)
                    max_pending = max(3, (sig_end - idx) + 3)
                    if is_expr:
                        # Scan forward to `;` for C# expression-bodied member
                        end_j = sig_end
                        while end_j < min(n - 1, sig_end + 8) and ";" not in clean[end_j]:
                            end_j += 1
                        expr_end_line = end_j + 1
                        skip_until = end_j
                    elif sig_end > idx:
                        # Avoid re-matching continuation lines of the same signature
                        skip_until = sig_end - 1

            if decl is not None and not in_func:
                raw_name, kind = decl
                if parent_scopes and "." not in raw_name:
                    qual = f"{parent_scopes[-1]}.{raw_name}"
                    if kind == FUNCTION:
                        kind = METHOD
                else:
                    qual = raw_name
                if expr_end_line is not None:
                    symbols.append(
                        Symbol(
                            path=path,
                            qualname=qual,
                            kind=kind,
                            start_line=ln_no,
                            end_line=expr_end_line,
                            col=len(lines[idx]) - len(lines[idx].lstrip()),
                            nested=False,
                        )
                    )
                else:
                    pending = opens == 0
                    stack.append([qual, kind, ln_no, brace_depth, pending, max_pending])

        brace_depth = max(0, brace_depth + opens - closes)

        # Resolve pending brace if this line opened one
        if opens > 0:
            for item in stack:
                if item[4]:
                    item[4] = False

        # Close any stack frames whose brace block has finished
        while stack and not stack[-1][4] and brace_depth <= stack[-1][3]:
            qual, kind, start_line, _, _, _ = stack.pop()
            symbols.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=kind,
                    start_line=start_line,
                    end_line=ln_no,
                    col=len(lines[start_line - 1]) - len(lines[start_line - 1].lstrip()),
                    nested=False,
                )
            )
        # Drop pending forward declarations / prototypes cleanly
        if stack and stack[-1][4]:
            if ";" in c_ln and "{" not in c_ln and lang in _C_LIKE_LANGS:
                # C/C++/C# prototype ending with `;` without body
                stack.pop()
            elif (ln_no - stack[-1][2]) >= stack[-1][5] and "{" not in c_ln:
                qual, kind, start_line, _, _, _ = stack.pop()
                if lang not in _C_LIKE_LANGS:
                    symbols.append(
                        Symbol(
                            path=path,
                            qualname=qual,
                            kind=kind,
                            start_line=start_line,
                            end_line=start_line,
                            col=len(lines[start_line - 1]) - len(lines[start_line - 1].lstrip()),
                            nested=False,
                        )
                    )

    while stack:
        qual, kind, start_line, _, _, _ = stack.pop()
        symbols.append(
            Symbol(
                path=path,
                qualname=qual,
                kind=kind,
                start_line=start_line,
                end_line=n,
                col=len(lines[start_line - 1]) - len(lines[start_line - 1].lstrip()),
                nested=False,
            )
        )
    symbols.sort(key=lambda s: (s.start_line, -s.end_line))
    return symbols


def _extract_end_block_symbols(
    lines: list[str], clean: list[str], path: str, lang: str
) -> list[Symbol]:
    n = len(lines)
    symbols: list[Symbol] = []
    # Stack of (qualname, kind, start_line, depth_before)
    stack: list[tuple[str, str, int, int]] = []
    depth = 0
    for idx in range(n):
        ln_no = idx + 1
        c_ln = clean[idx]
        decl = _detect_decl(c_ln, lines[idx], lang)
        if decl is not None:
            raw_name, kind = decl
            parent_classes = [s[0] for s in stack if s[1] == CLASS]
            if parent_classes and "." not in raw_name:
                qual = f"{parent_classes[-1]}.{raw_name}"
                if kind == FUNCTION:
                    kind = METHOD
            else:
                qual = raw_name
            in_func = any(s[1] in (FUNCTION, METHOD) for s in stack)
            if not in_func:
                stack.append((qual, kind, ln_no, depth))
        opens = len(_END_OPENERS_RE.findall(c_ln))
        # Avoid double-counting `def foo ... do` on one line in Elixir
        if lang == "elixir" and re.search(
            r"\b(?:def|defp|defmodule|defprotocol|defimpl|defmacro)\b.*\bdo\b", c_ln
        ):
            opens = max(1, opens - 1)
        closes = len(_END_CLOSE_RE.findall(c_ln))
        depth = max(0, depth + opens - closes)
        while stack and depth <= stack[-1][3]:
            qual, kind, start_line, _ = stack.pop()
            symbols.append(
                Symbol(
                    path=path,
                    qualname=qual,
                    kind=kind,
                    start_line=start_line,
                    end_line=ln_no,
                    col=len(lines[start_line - 1]) - len(lines[start_line - 1].lstrip()),
                    nested=False,
                )
            )
    while stack:
        qual, kind, start_line, _ = stack.pop()
        symbols.append(
            Symbol(
                path=path,
                qualname=qual,
                kind=kind,
                start_line=start_line,
                end_line=n,
                col=0,
                nested=False,
            )
        )
    symbols.sort(key=lambda s: (s.start_line, -s.end_line))
    return symbols


def _extract_toplevel_symbols(
    lines: list[str], clean: list[str], path: str, lang: str
) -> list[Symbol]:
    n = len(lines)
    starts: list[tuple[int, str, str]] = []
    for idx in range(n):
        decl = _detect_decl(clean[idx], lines[idx], lang)
        if decl is not None:
            name, kind = decl
            starts.append((idx + 1, name, kind))
    symbols: list[Symbol] = []
    for i, (sl, name, kind) in enumerate(starts):
        el = (starts[i + 1][0] - 1) if i + 1 < len(starts) else n
        while el > sl and not lines[el - 1].strip():
            el -= 1
        symbols.append(
            Symbol(
                path=path,
                qualname=name,
                kind=kind,
                start_line=sl,
                end_line=el,
                col=len(lines[sl - 1]) - len(lines[sl - 1].lstrip()),
                nested=False,
            )
        )
    return symbols


def _extract_symbols_from_lines(
    lines: list[str], clean: list[str], path: str, lang: str
) -> list[Symbol]:
    if not lines:
        return []
    if lang in ("vue", "svelte", "astro"):
        _, masked = _extract_sfc_script(lines)
        sfc_clean = strip_comments_and_strings(masked, "javascript")
        syms = _extract_brace_symbols(masked, sfc_clean, path, "javascript")
        return syms if syms else _fallback_blocks(lines, path)
    if language_tier(path) == 3:
        return _fallback_blocks(lines, path)
    if lang in _END_BLOCK_LANGS:
        syms = _extract_end_block_symbols(lines, clean, path, lang)
    elif lang in _INDENT_OR_TOP_LANGS:
        syms = _extract_toplevel_symbols(lines, clean, path, lang)
    else:
        syms = _extract_brace_symbols(lines, clean, path, lang)
    return syms if syms else _fallback_blocks(lines, path)


def _call_sites_from_clean(lines: list[str], clean: list[str], lang: str) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for i, ln in enumerate(clean, start=1):
        decl = _detect_decl(ln, lines[i - 1], lang)
        decl_short = decl[0].rsplit(".", 1)[-1] if decl is not None else None
        for m in _CALL_TOKEN_RE.finditer(ln):
            name = m.group(1)
            if len(name) > 1 and name.lower() not in _C_STYLE_KEYWORDS and name != decl_short:
                out.append((name, i))
    return out


def _imports_from_lines(lines: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for ln in lines:
        for pat in _IMPORT_PATTERNS:
            m = pat.match(ln)
            if m:
                spec = m.group(1).strip().strip("\"'")
                if spec and spec not in seen:
                    seen.add(spec)
                    out.append(spec)
                break
    return out


def _references_from_clean(
    clean: list[str], calls: set[tuple[str, int]]
) -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    for i, ln in enumerate(clean, start=1):
        for m in _IDENT_TOKEN_RE.finditer(ln):
            name = m.group(1)
            if len(name) <= 1 or name.lower() in _C_STYLE_KEYWORDS:
                continue
            kind = "call" if (name, i) in calls else "reference"
            out.append((name, i, kind))
    return out


def analyze_universal(
    source: bytes, path: str, lang: str | None = None
) -> tuple[list[Symbol], list[tuple[str, int]], list[str], list[tuple[str, int, str]]]:
    """Single-pass Tier-2/3 analysis: decode & strip comments/strings once for symbols, calls, imports, refs."""
    lang = lang or detect_language(path, allow_tier3=True)
    if lang is None:
        return [], [], [], []
    lines = source.decode("utf-8", "replace").splitlines()
    if not lines:
        return [], [], [], []
    clean = strip_comments_and_strings(lines, lang)
    from allfather.parsing import tier2_ast

    ast_syms = tier2_ast.extract_tier2_ast_symbols(source, path, lang)
    syms = ast_syms if ast_syms else _extract_symbols_from_lines(lines, clean, path, lang)
    sites = _call_sites_from_clean(lines, clean, lang)
    imports = _imports_from_lines(lines)
    refs = _references_from_clean(clean, set(sites))
    return syms, sites, imports, refs


def extract_universal_symbols(source: bytes, path: str, lang: str | None = None) -> list[Symbol]:
    """Extract symbols for ANY Tier-2 or Tier-3 language (falls back to clean structural blocks).

    Automatically upgrades C/C++, C#, Ruby, and PHP to true Tree-sitter AST parsing when
    `allfather[languages]` is installed.
    """
    lang = lang or detect_language(path, allow_tier3=True)
    if lang is None:
        return []
    if tier1.language_of(path) is not None:
        return tier1.extract_symbols(source, path)
    from allfather.parsing import tier2_ast

    ast_syms = tier2_ast.extract_tier2_ast_symbols(source, path, lang)
    if ast_syms:
        return ast_syms
    lines = source.decode("utf-8", "replace").splitlines()
    if not lines:
        return []
    clean = (
        []
        if lang in ("vue", "svelte", "astro") or language_tier(path) == 3
        else strip_comments_and_strings(lines, lang)
    )
    return _extract_symbols_from_lines(lines, clean, path, lang)


_CALL_TOKEN_RE = re.compile(r"(?:^|[^\w$])([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_IDENT_TOKEN_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\b")
_IMPORT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r'^\s*#\s*include\s+[<"]([^>"]+)[>"]'),
    re.compile(r"^\s*using\s+(?:static\s+)?([A-Za-z_][\w.]*)\s*;"),
    re.compile(r"^\s*(?:import|@import)\s+(?:static\s+)?([A-Za-z_\"'][\w./:@\"'*-]*)"),
    re.compile(
        r"""^\s*(?:require|require_relative|include|require_once|include_once)\s*\(?\s*['"]([^'"]+)['"]"""
    ),
    re.compile(r"^\s*use\s+([A-Za-z_][\w:\\/.-]*)"),
    re.compile(r"""^\s*(?:source|\.)\s+['"]?([^\s'"]+)['"]?"""),
)


def universal_call_sites(
    source: bytes, path: str, lang: str | None = None
) -> list[tuple[str, int]]:
    """Extract (callee_name, 1-based line) for Tier-2/3 languages with comments/strings stripped."""
    lang = lang or detect_language(path, allow_tier3=True)
    if lang is None:
        return []
    lines = source.decode("utf-8", "replace").splitlines()
    clean = strip_comments_and_strings(lines, lang)
    return _call_sites_from_clean(lines, clean, lang)


def universal_imports(source: bytes, path: str, lang: str | None = None) -> list[str]:
    """Extract raw import/include/require/use specifiers for Tier-2/3 languages."""
    lang = lang or detect_language(path, allow_tier3=True)
    if lang is None:
        return []
    return _imports_from_lines(source.decode("utf-8", "replace").splitlines())


def universal_references(
    source: bytes, path: str, lang: str | None = None
) -> list[tuple[str, int, str]]:
    """Comment/string-immune identifier & call references for Tier-2/3 languages."""
    lang = lang or detect_language(path, allow_tier3=True)
    if lang is None:
        return []
    lines = source.decode("utf-8", "replace").splitlines()
    clean = strip_comments_and_strings(lines, lang)
    calls = set(_call_sites_from_clean(lines, clean, lang))
    return _references_from_clean(clean, calls)


_CPP_GDB_FRAME = re.compile(
    r"^[ \t]*#\d+\s+(?:0x[0-9a-f]+\s+in\s+)?([A-Za-z_~][\w:~<>]*)\s*\([^)\n]*\)\s+at\s+([^\s:()]+):\d+",
    re.M,
)
_CSHARP_FRAME = re.compile(
    r"^[ \t]*at\s+([\w.<>+`]+)\([^)\n]*\)\s+in\s+(.+?\.cs):line\s+\d+",
    re.M,
)
_RUBY_FRAME = re.compile(
    r"^[ \t]*(?:from\s+)?([^\s:]+\.rb):\d+:in\s+[`'](?:block\s+in\s+)?([^'\n]+)'",
    re.M,
)
_PHP_STACK_FRAME = re.compile(
    r"^[ \t]*#\d+\s+([^\s(]+\.php)\(\d+\):\s*(?:[\w\\]+(?:->|::))?([A-Za-z_]\w*)\(",
    re.M,
)
_PHP_LINE_ERR = re.compile(r"\bin\s+([^\s]+\.php)\s+on\s+line\s+\d+")
_GENERIC_PATH_LINE = re.compile(
    r"(?<![A-Za-z0-9_])([\w./\\-]+\.(?:c|h|cc|cpp|cxx|hh|hpp|hxx|cs|kt|kts|swift|rb|php|scala|dart|ex|exs|zig|sh|lua|sol|sql|tf|vue|svelte|m|mm|jl|erl|clj|fs|nim|proto|graphql|ya?ml|toml)):(\d+)\b"
)
_UNIVERSAL_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])([\w./\\-]+\.(?:c|h|cc|cpp|cxx|hh|hpp|hxx|cs|kt|kts|swift|rb|php|scala|dart|ex|exs|zig|sh|lua|sol|sql|tf|vue|svelte|m|mm|jl|erl|clj|fs|nim|proto|graphql|ya?ml|toml))\b"
)


def _clean_frame_path(path: str) -> str:
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _short_fn(name: str) -> str:
    n = name.strip().split("<", 1)[0]
    for sep in ("::", ".", "->"):
        if sep in n:
            n = n.rsplit(sep, 1)[-1]
    return n.lstrip("~") if n and "{" not in n else ""


def extract_universal_mentions(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Extract Tier-2/3 stack frames `(path, func_name)` and file paths from bug reports."""
    frames: list[tuple[str, str]] = []
    for fn, p in reversed(_CPP_GDB_FRAME.findall(text)):
        frames.append((_clean_frame_path(p), _short_fn(fn)))
    for fn, p in reversed(_CSHARP_FRAME.findall(text)):
        frames.append((_clean_frame_path(p), _short_fn(fn)))
    for p, fn in reversed(_RUBY_FRAME.findall(text)):
        frames.append((_clean_frame_path(p), _short_fn(fn)))
    for p, fn in reversed(_PHP_STACK_FRAME.findall(text)):
        frames.append((_clean_frame_path(p), _short_fn(fn)))
    frames.extend((_clean_frame_path(p), "") for p in _PHP_LINE_ERR.findall(text))
    seen_frame_paths = {fp for fp, _ in frames}
    for p, _ in _GENERIC_PATH_LINE.findall(text):
        cp = _clean_frame_path(p)
        if cp not in seen_frame_paths:
            seen_frame_paths.add(cp)
            frames.append((cp, ""))
    paths = list(dict.fromkeys(_clean_frame_path(p) for p in _UNIVERSAL_PATH_RE.findall(text)))
    return frames, paths
