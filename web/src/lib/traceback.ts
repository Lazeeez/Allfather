/**
 * Lightweight multi-language stack-trace & error extractor for the live Search UI.
 * Recognizes Python, JavaScript/TypeScript, Go, Java, Rust, C/C++ (GDB), C#, Ruby, and PHP frames.
 */

export interface TraceFrame {
  file: string;
  basename: string;
  line: number | null;
  symbol: string | null;
  language: string;
}

export interface TraceSummary {
  errorType: string | null;
  frames: TraceFrame[];
}

const SKIP_FILES = /(?:node_modules|site-packages|dist-packages|<frozen|internal\/|\/usr\/lib\/|\/usr\/local\/|runtime\/)/i;

function basenameOf(p: string): string {
  const clean = p.replace(/\\/g, "/");
  const idx = clean.lastIndexOf("/");
  return idx >= 0 ? clean.slice(idx + 1) : clean;
}

function normalizePath(p: string): string {
  return p.replace(/\\/g, "/").replace(/^\/+/, "").replace(/^\.\//, "");
}

const ERROR_PATTERNS: RegExp[] = [
  /\b([A-Z][A-Za-z0-9_]*(?:Error|Exception|Fault|Panic|Failure))\s*:/,
  /\bpanic:\s*([^\n]{3,60})/,
  /\bfatal error:\s*([^\n]{3,60})/i,
  /\b(SIGSEGV|SIGABRT|Segmentation fault)\b/,
];

export function extractTraceback(text: string): TraceSummary {
  if (!text || text.length < 12) return { errorType: null, frames: [] };

  let errorType: string | null = null;
  for (const rx of ERROR_PATTERNS) {
    const m = text.match(rx);
    if (m) {
      errorType = m[1].trim().slice(0, 48);
      break;
    }
  }

  const frames: TraceFrame[] = [];
  const seen = new Set<string>();
  const add = (file: string, line: number | null, symbol: string | null, language: string) => {
    const norm = normalizePath(file.trim());
    if (!norm || norm.length > 240 || SKIP_FILES.test(norm)) return;
    const base = basenameOf(norm);
    if (!base.includes(".")) return;
    const sym = symbol && symbol !== "<module>" && symbol !== "anonymous" ? symbol.trim() : null;
    const key = `${base}:${line ?? ""}:${sym ?? ""}`;
    if (seen.has(key)) return;
    seen.add(key);
    frames.push({ file: norm, basename: base, line, symbol: sym, language });
  };

  // Python: File "path/to/file.py", line 42, in func_name
  for (const m of text.matchAll(/File\s+"([^"]+\.py)"\s*,\s*line\s+(\d+)(?:\s*,\s*in\s+([A-Za-z_][\w.<>]*))?/g)) {
    add(m[1], Number(m[2]), m[3] ?? null, "python");
  }

  // JS / TS: at funcName (path/file.ts:42:10) or at path/file.js:42:10
  for (const m of text.matchAll(/at\s+(?:([A-Za-z_$][\w$.<>]*)\s+\()?([^()\s]+\.(?:[cm]?[jt]sx?)):(\d+)(?::\d+)?\)?/g)) {
    add(m[2], Number(m[3]), m[1] ?? null, "javascript");
  }

  // Go: \t/path/to/file.go:123 +0x... (optionally preceded by pkg.Func(...))
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    const gm = lines[i].match(/^\s+([^\s:]+\.go):(\d+)(?:\s+\+0x[0-9a-f]+)?\s*$/);
    if (gm) {
      const prev = i > 0 ? lines[i - 1].trim() : "";
      const fnMatch = prev.match(/([A-Za-z_][\w.*()/-]*)\([^)]*\)\s*$/);
      const sym = fnMatch ? fnMatch[1].split("/").pop() ?? null : null;
      add(gm[1], Number(gm[2]), sym, "go");
    }
  }

  // Java: at com.foo.Bar.baz(Bar.java:42)
  for (const m of text.matchAll(/at\s+([\w.$]+)\(([A-Za-z0-9_$-]+\.java):(\d+)\)/g)) {
    const parts = m[1].split(".");
    const sym = parts.length >= 2 ? `${parts[parts.length - 2]}.${parts[parts.length - 1]}` : m[1];
    add(m[2], Number(m[3]), sym, "java");
  }

  // Rust: at src/lib.rs:42:5 or --> src/lib.rs:42:5
  for (const m of text.matchAll(/(?:at|-->)\s+([^\s:]+\.rs):(\d+)(?::\d+)?/g)) {
    add(m[1], Number(m[2]), null, "rust");
  }

  // C / C++ GDB: #0  0x... in Foo::bar (...) at src/foo.cpp:88
  for (const m of text.matchAll(/#\d+\s+(?:0x[0-9a-f]+\s+in\s+)?([A-Za-z_~][\w:~<>]*)\s*\([^)]*\)\s+at\s+([^\s:]+\.(?:c|cc|cpp|cxx|h|hpp)):(\d+)/g)) {
    add(m[2], Number(m[3]), m[1], "cpp");
  }

  // C#: at Namespace.Class.Method(...) in C:\path\File.cs:line 42
  for (const m of text.matchAll(/at\s+([\w.<>`]+)\([^)]*\)\s+in\s+((?:[A-Za-z]:)?[^\r\n:]+\.cs):line\s+(\d+)/g)) {
    const parts = m[1].split(".");
    const sym = parts.length >= 2 ? `${parts[parts.length - 2]}.${parts[parts.length - 1]}` : m[1];
    add(m[2], Number(m[3]), sym, "csharp");
  }

  // Ruby: path/file.rb:42:in `method_name'
  for (const m of text.matchAll(/([^\s:]+\.rb):(\d+):in\s+[`']([^'`]+)['`]/g)) {
    add(m[1], Number(m[2]), m[3], "ruby");
  }

  // PHP: #0 /app/src/Foo.php(42): Bar->baz()
  for (const m of text.matchAll(/#\d+\s+([^\s(]+\.php)\((\d+)\):\s*([A-Za-z_\\][\w\\:>-]*)/g)) {
    add(m[1], Number(m[2]), m[3], "php");
  }

  return { errorType, frames: frames.slice(0, 8) };
}
