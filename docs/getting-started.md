# Getting Started with Allfather (5-Minute Guide)

**Allfather finds the exact functions and files you need to edit when you have a bug report, stack trace, or feature task.** It runs offline on your own machine across **50+ programming languages** with zero API keys required.

---

## Pick the fastest way to start

| Want to... | Do this | Time |
|---|---|---|
| **Try it with zero install** | Open **[allfather.dev](https://allfather.dev/)**, or replace `github.com` with `allfather.dev` in any GitHub repo/issue/PR URL | 10 sec |
| **Search your local private repo from the terminal** | `uvx allfather locate "your bug description" --path .` | 30 sec |
| **Give Claude Code / Cursor / VS Code / Codex code search tools** | `uvx allfather init --rules` inside your repo | 30 sec |
| **Install permanently via pip** | `pip install allfather` | 1 min |

> **Privacy note:** By default, 100% of parsing, indexing, embedding, and ranking runs locally on your CPU. Your code never leaves your machine unless you explicitly turn on the optional GPU reranker (`allfather.dev` toggle) or BYOK listwise flag (`--listwise`).

---

## Step 1: Install (or run without installing)

### Option A — Run instantly with `uvx` (recommended)
If you have [uv](https://docs.astral.sh/uv/) installed, you don't even need a virtual environment:

```bash
uvx allfather doctor
```

### Option B — Install with `pip`
```bash
pip install allfather
allfather doctor
```

### Verify everything is healthy
`allfather doctor` checks that the bundled offline ranker (`ranker.json`), calibration table (`confidence.json`), and static code embeddings (`static-model.bin`) are ready:

```bash
allfather doctor --path .
```

Example output:
```text
Allfather 0.2.0 (Python 3.12)
  Assets:  ranker.json (0.8 MB), static-model.bin (16.0 MB), confidence.json -> OK
  Git:     detected repository at /path/to/your-repo
  Status:  OK
```

---

## Step 2: 6 Everyday Recipes (Copy & Paste)

### Recipe 1 — Find the bug from a description or stack trace
Paste a plain-English bug report, GitHub issue body, or traceback straight into `allfather locate`:

```bash
allfather locate "Redirect drops Authorization header when retrying a 307 response" --path .
```

Example output:
```text
Confidence: high (p=0.84) — top-10 very likely contains the culprit

Top functions:
  1. src/client/sessions.py::SessionRedirectMixin.rebuild_auth  (lines 241-289)
     why: lexical + semantic + call-graph neighbor
     callers: resolve_redirects | callees: should_strip_auth, get_netrc_auth
  2. src/client/sessions.py::SessionRedirectMixin.resolve_redirects (lines 112-239)
  3. src/client/auth.py::HTTPBasicAuth.__call__ (lines 72-104)

Top files:
  1. src/client/sessions.py
  2. src/client/auth.py
```

**Useful output flags:**
- `--context-pack` — prints a clean Markdown summary ready to paste into any LLM chat.
- `--json` — machine-readable JSON with scores, callers, callees, co-change files, and tests.
- `--format vimgrep` — `file:line:col:text` lines for Neovim, Helix, Vim, or VS Code tasks.

---

### Recipe 2 — Search code with smart filters & regex
Unlike plain `grep`, `allfather query` understands languages, symbol names, call graphs, test files, and uses a trigram index for fast `/regex/` search:

```bash
# Find functions in TypeScript calling verifyJwt, skipping legacy code and tests
allfather query "lang:ts calls:verifyJwt -path:legacy tests:no" --path .

# Combine a regex with a path filter in C++ headers
allfather query "lang:cpp path:include/ /noexcept\s*\(/" --path .

# Find only definitions matching a symbol name
allfather query "sym:parse_config kind:function" --path .
```

---

### Recipe 3 — Find every real reference to a symbol (no comments or strings)
Plain text search drowns you in comments, log strings, and unrelated words. `allfather refs` uses AST parsing to show only real definitions and call sites:

```bash
allfather refs rebuild_auth --path .
```

Example output:
```text
Definitions (1):
  src/client/sessions.py:241  def rebuild_auth(self, prepared_request, response)

References (4):
  src/client/sessions.py:198  [call]  self.rebuild_auth(prepared_request, resp)
  tests/test_redirects.py:84  [call]  s.rebuild_auth(req, resp)
```

---

### Recipe 4 — Check blast radius before opening a Pull Request
See every caller, importer, forgotten co-change partner (from Git history), and recommended test affected by your current branch or uncommitted edits:

```bash
# Uncommitted working-tree changes
allfather impact --path .

# Everything changed in your last commit or feature branch
allfather impact --ref HEAD~1 --path .
allfather impact --ref main..HEAD --path .
```

---

### Recipe 5 — See which files always change together
Before refactoring a file, ask Git history which companion files and tests usually need to be updated alongside it:

```bash
allfather cochange src/client/sessions.py --path .
```

---

### Recipe 6 — Connect your AI coding agent in one command
Give **Claude Code, Cursor, VS Code, Codex, or Windsurf** all 10 Allfather MCP tools (plus best-practice agent instructions) automatically:

```bash
# Auto-detect installed clients and write MCP config + agent rules
uvx allfather init --rules

# Or target a specific tool explicitly
uvx allfather init --target claude --rules
uvx allfather init --target cursor --rules
uvx allfather init --target vscode --rules
```

Once configured, your AI agent can call `locate_bug`, `get_context_pack`, `search_code`, `find_references`, `call_neighbors`, `co_change_neighbors`, and `diff_impact` directly instead of burning dozens of grep turns.

---

## Step 3: Search Large Private Repos Instantly (Daemon + Web UI)

If you work in a large repository (5k–500k+ functions) or switch between multiple repos:

```bash
# Keep one or more repos hot in memory with live file watching
allfather serve --repo api=../api --repo web=../web --watch
```

Once `allfather serve` is running:
1. **Repeat CLI commands finish in < 25 ms** — `allfather locate`, `query`, and `refs` automatically talk to the warm daemon (pass `--no-daemon` to bypass it).
2. **Use the visual Web UI on your private repo with zero upload** — open **[allfather.dev/search](https://allfather.dev/search)**, click **Local daemon**, and search your local `http://127.0.0.1:7777` index directly from the browser.

---

## Step 4: Which optional extra should I install?

Allfather works out of the box with zero extras. Add extras only when you want extra speed or precision:

| Your situation | Install command | What you get |
|---|---|---|
| Using `--watch` or `allfather serve` daily | `pip install "allfather[watch]"` | Instant OS file-system events (`watchfiles`) instead of polling |
| Large monorepo (10k–500k+ functions) | `pip install "allfather[epzero]"` | [Epzero](https://epzero.dev) C++20 SIMD HNSW vector search (< 2 ms semantic lookup) |
| Working in **C/C++, C#, Ruby, or PHP** | `pip install "allfather[languages]"` | Upgrades those 4 languages to full native Tree-sitter AST parsing |
| Stronger local semantic search on CPU (no PyTorch) | `pip install "allfather[onnx]"` | INT8 ONNX Runtime dense embeddings |
| You have a CUDA GPU for maximum accuracy | `pip install "allfather[dense]"` | Full PyTorch `jina-code-embeddings-0.5b` + Qwen3-Reranker cascade. The embedding model is CC-BY-NC-4.0: non-commercial use only |

You can combine extras freely:
```bash
pip install "allfather[watch,epzero,languages]"
```

---

## Frequently Asked Questions

### What do `high`, `medium`, and `low` confidence mean?
Allfather outputs a **calibrated probability** that the true culprit is in its top 10 (trained via out-of-project cross-validation):
- **`high`** — Very likely in the top 10. Start reading from #1 immediately.
- **`medium`** — Good starting shortlist, but check callers/callees (`allfather inspect` or `allfather refs`) to confirm.
- **`low`** — The query may be vague, cross-cutting, or missing concrete identifiers. Try adding an error message, symbol name, or path filter (`--scope src/payments/`).

### Does Allfather send my code to any server?
**No.** The CLI, local daemon, and 10-tool MCP server run 100% locally. Even on `allfather.dev`, parsing and ranking run inside your own browser tab (WebAssembly + Web Worker), and the optional GPU reranker stays off unless you toggle it on.

### How fast is indexing, and where is the cache stored?
The first run parses your repository in parallel across CPU cores and stores a compact incremental SQLite + snapshot cache under `~/.cache/allfather/local/`. Subsequent runs only re-parse files that changed. To start fresh, delete `~/.cache/allfather/local/` or pass `--no-cache`.

### How do I benchmark Allfather on my own repository?
Run `allfather benchmark-repo --path . --limit 25`. It replays your repo's own recent bug-fix commits at their pre-fix parent commits and reports your real-world Hit@1 / Hit@5 / Hit@10 and MRR.

---

## Where to go next

- **Full command, filter, daemon & 10-tool MCP reference:** [docs/local-cli-and-mcp.md](local-cli-and-mcp.md)
- **VS Code & Cursor extension:** [extensions/vscode/README.md](../extensions/vscode/README.md)
- **Chrome & Firefox GitHub extension:** [extensions/browser/README.md](../extensions/browser/README.md)
- **Neovim plugin:** [contrib/nvim/README.md](../contrib/nvim/README.md)
- **Complete documentation map (benchmarks, PACE cluster, all 38 ADRs):** [docs/README.md](README.md)
