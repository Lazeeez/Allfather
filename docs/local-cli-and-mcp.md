# Local CLI, Multi-Repo Daemon, Epzero ANN & 10-Tool MCP Reference

Allfather runs completely offline on private local repositories in **50+ programming languages** with zero API keys required.

> **New to Allfather?** Start with the [5-Minute Getting Started Guide](getting-started.md) for quick copy-paste recipes before diving into the full reference below.

---

## 1. Installation & Optional Extras

### Install from PyPI (`0.2.0+`)
```bash
# Run immediately with zero setup using uvx
uvx allfather doctor

# Or install globally with pip
pip install allfather
```

### Optional Extras
Add extras only for the features you need (you can combine them, e.g. `pip install "allfather[watch,epzero,languages]"`):

| Extra | Command | What it adds |
|---|---|---|
| **`watch`** | `pip install "allfather[watch]"` | Native OS filesystem watcher (`watchfiles`) instead of polling for `--watch` |
| **`epzero`** | `pip install "allfather[epzero]"` | C++20 SIMD HNSW vector ANN backend ([epzero.dev](https://epzero.dev)) for sub-2 ms semantic search on 5k–500k+ function monorepos |
| **`languages`** | `pip install "allfather[languages]"` | True Tree-sitter C-side AST grammars upgrading Tier-2 **C/C++, C#, Ruby, and PHP** to full AST precision |
| **`onnx`** | `pip install "allfather[onnx]"` | Lightweight INT8 ONNX dense code embeddings on CPU/DirectML/CoreML with zero PyTorch |
| **`dense`** | `pip install "allfather[dense]"` | Full PyTorch GPU cascade (`jina-code-embeddings-0.5b` + Qwen3-Reranker LoRA fine-tuning & inference). The embedding model is CC-BY-NC-4.0: non-commercial use only |

### Verify your environment
```bash
allfather doctor --path .          # human-readable diagnostics
allfather doctor --path . --json   # JSON output for scripts / CI
```

---

## 2. Universal 3-Tier Language Support

| Tier | Languages | Parser & Capabilities |
|---|---|---|
| **Tier 1** | Python, JavaScript, TypeScript, TSX, Go, Java, Rust | Built-in Tree-sitter AST, call graphs, import graphs, comment/string-immune references, calibrated confidence (7,843-bug out-of-project CV) |
| **Tier 2** | C, C++, C#, Kotlin, Swift, Ruby, PHP, Scala, Dart, Elixir, Zig, Shell, Lua, R, Perl, Haskell, OCaml, Solidity, SQL, HCL/Terraform, Vue, Svelte, Astro, Objective-C, Groovy, Julia, Erlang, Clojure, F#, Nim, Fortran, Verilog, Protobuf, GraphQL, Crystal, Gleam, Odin, Mojo, Move, Cairo, Nix, CMake, Makefile, Dockerfile | Upgraded structural parser (templates, macros, out-of-line C++ methods, operators, C# generics/properties/expression-bodied members, header↔impl linking, C# `using` namespaces), universal tracebacks, empirical Platt adjustment (PACE job `7867662`). Automatically upgrades **C/C++, C#, Ruby, and PHP** to full Tree-sitter AST when `allfather[languages]` is installed |
| **Tier 3** | YAML, TOML, Starlark, XML, shaders, any non-binary text | Clean ~60-line structural block chunking |

---

## 3. CLI Command Reference (With Examples)

### `allfather locate` — Rank Culprit Functions & Files for a Bug
Combines BM25 + static/ONNX/dense embeddings + multi-view MaxSim + LambdaMART + call/import graphs + Git co-change history.

```bash
# Basic bug report search (runs offline in seconds)
allfather locate "redirect drops Authorization header on retry" --path .

# Narrow search to a specific folder
allfather locate "JWT expiry off by one" --path . --scope src/auth/

# Output formats for humans, scripts, LLMs, or editors
allfather locate "crash in parser" --path . --json            # full JSON payload
allfather locate "crash in parser" --path . --context-pack    # token-budgeted Markdown for LLM prompts
allfather locate "crash in parser" --path . --format vimgrep  # file:line:col:text for Neovim/Helix/VS Code

# Accuracy & scale boosters
allfather locate "crash in parser" --path . --boost-history --cluster    # past-fix commit prior + call cluster
allfather locate "crash in parser" --path . --rerank --rerank-depth 80   # Stage-3 Qwen3 cross-encoder (GPU)
allfather locate "crash in parser" --path . --listwise                   # Stage-4 BYOK / Ollama listwise rerank
allfather locate "crash in parser" --path . --ann epzero                 # force Epzero C++20 HNSW backend
```

### `allfather query` — Structured Code Search (Filters + Trigram `/regex/`)
Backed by a lazy **Zoekt-style character trigram inverted index** for fast literal and regex prefiltering:

```bash
# Filter by language, path, symbol name, and regex
allfather query "lang:cpp path:include/ sym:format /noexcept\s*\(/" --path .

# Find TypeScript code calling verifyJwt, excluding legacy folders and tests
allfather query "lang:ts calls:verifyJwt -path:legacy tests:no" --path .

# Find who calls a function (or what a file imports) in editor-ready vimgrep format
allfather query "calledby:parse_header imports:urllib" --path . --format vimgrep
```

**Filter Cheat Sheet:**

| Filter | Example | Meaning |
|---|---|---|
| `lang:` | `lang:py`, `lang:ts`, `lang:cpp` | Restrict to a language |
| `path:` / `-path:` | `path:src/auth/`, `-path:vendor/` | Include or exclude path substring |
| `file:` | `file:sessions.py` | Match filename |
| `kind:` | `kind:function`, `kind:class`, `kind:method` | Restrict symbol kind |
| `sym:` | `sym:rebuild_auth` | Match symbol name |
| `calls:` | `calls:verifyJwt` | Functions that call `verifyJwt` |
| `calledby:` | `calledby:handle_request` | Functions called by `handle_request` |
| `imports:` | `imports:sqlalchemy` | Files importing a module |
| `tests:` | `tests:no`, `tests:yes`, `tests:only` | Exclude, include, or isolate test files |
| `/regex/` | `/TODO:\s*fix/i` | Regex match (`i` for case-insensitive), accelerated by trigram index |

### `allfather refs` — Comment/String-Immune References
```bash
# List definitions and true call/reference sites (skips comments and string literals)
allfather refs validate_token --path .
allfather refs validate_token --path . --format vimgrep
```

### `allfather impact` — Diff & PR Blast-Radius Analysis
```bash
# Analyze uncommitted working-tree edits
allfather impact --path .

# Analyze a commit or branch range (impacted callers, forgotten co-changes, tests to run)
allfather impact --ref HEAD~1 --path .
allfather impact --ref main..HEAD --path . --json
```

### `allfather cochange` — Git Temporal Co-Change Intelligence
```bash
# Discover files that historically change together with a file, plus companion tests
allfather cochange src/auth.py --path .
```

### `allfather inspect` — Read a Symbol + Call Graph
```bash
# Show exact source lines, callers, and callees for a path::qualname symbol
allfather inspect src/auth.py::verify_jwt --path .
```

### `allfather probe` — Deterministic Read-Only Diagnostic Probes
```bash
# Check AST symbols, call sites, branch guards, or regex matches inside a symbol
allfather probe --kind ast_symbol_exists --target-path src/auth.py --params '{"symbol":"verify_jwt"}'
```

### `allfather benchmark-repo` — Self-Benchmark on Your Own Repo
```bash
# Replay recent fix commits in your repo at their pre-fix parent commit and report Hit@1/5/10 & MRR
allfather benchmark-repo --path . --limit 25
```

### `allfather hook` — Pre-Turn Agent Context Hook (`UserPromptSubmit`)
Injects a compact, confidence-calibrated `<allfather-context>` block (top-k candidate functions, 1-hop callers/callees, related tests, and anti-anchoring guidance) before each substantive coding-agent turn while skipping trivial chat turns and slash commands with zero latency overhead:

```bash
# Claude Code UserPromptSubmit hook mode (reads JSON stdin, emits hookSpecificOutput JSON)
echo '{"prompt":"redirect drops Authorization header on retry","cwd":"."}' | allfather hook --format claude

# Plain-text preview on an explicit prompt
allfather hook --path . --prompt "redirect drops Authorization header on retry" --format text --top-k 5 --max-chars 2800
```

---

## 4. Persistent Multi-Repo Daemon (`allfather serve`) & Browser Bridge

Keep one or more repositories hot in memory with live background file watching and Epzero HNSW:

```bash
# Single repository
allfather serve --repo . --watch

# Multiple repositories at once
allfather serve --repo api=../api --repo web=../web --watch --ann auto
```

What you get automatically:
- **Sub-25 ms repeat CLI calls:** `allfather serve` writes its active port to `~/.cache/allfather/daemon.json`. Subsequent `allfather locate`, `query`, and `refs` calls automatically forward to the warm daemon (pass `--no-daemon` to bypass).
- **Fast cold CLI starts:** Even without a daemon, unchanged repositories reload their compiled BM25/call-graph snapshot from `~/.cache/allfather/local/*.snap.pkl`.
- **Browser Bridge (`allfather.dev`):** `allfather serve` serves strict localhost CORS headers for `https://allfather.dev` and `http://localhost:*`. Open **[allfather.dev/search](https://allfather.dev/search)**, click **Local daemon**, and search giant private monorepos visually with zero cloud upload.

**HTTP API (`http://127.0.0.1:7777` by default):**
- `GET /health` — daemon status, loaded repos, and ANN backend
- `GET /repos` — list registered repositories and symbol counts
- `POST /locate` — `{"repo": "api", "query": "redirect drops auth header", "top_k": 10}`
- `POST /query` — `{"repo": "api", "query": "lang:py calls:verify_jwt"}`
- `POST /context-pack` — `{"repo": "api", "query": "...", "budget_tokens": 4000}`
- `POST /refs` — `{"repo": "api", "symbol": "verify_jwt"}`
- `POST /impact` — `{"repo": "api", "ref": "HEAD~1"}`

---

## 5. MCP Server for Coding Agents (10 Tools)

### 1-Command Setup (Recommended)
```bash
# Auto-detect Claude Code, Cursor, VS Code, Codex, and Windsurf + install agent rules & pre-turn hook
uvx allfather init --rules --hook

# Or configure one specific client
uvx allfather init --target claude --rules --hook
uvx allfather init --target cursor --rules
uvx allfather init --target vscode --rules
uvx allfather init --target codex --rules
```

Passing `--hook` idempotently registers `allfather hook --format claude` as a Claude Code `UserPromptSubmit` hook in `.claude/settings.local.json` without overwriting any existing hooks or settings.

### Manual JSON Snippet (Any MCP-Compatible Client)
```json
{
  "mcpServers": {
    "allfather": {
      "command": "uvx",
      "args": ["allfather", "mcp", "--path", ".", "--watch"]
    }
  }
}
```

### All 10 Exposed MCP Tools

| MCP Tool | When your AI coding agent uses it |
|---|---|
| `locate_bug` | First step on any bug report: returns top functions & files with calibrated confidence (`high`/`medium`/`low`), why-bars, callers/callees, co-changes, similar commits, and related tests |
| `get_context_pack` | Pulls a single token-budgeted Markdown pack (ranked definitions + 1-hop neighbor signatures + confidence guidance) instead of 10 separate file reads |
| `search_code` | Runs structured code search (`lang:`, `path:`, `sym:`, `calls:`, trigram `/regex/`, and semantic ranking) |
| `inspect_symbol` | Reads a symbol's exact source span and call-graph neighbors |
| `find_references` | Finds every real definition, call, and reference while ignoring comments and strings |
| `call_neighbors` | Walks callers and callees 1–3 hops deep |
| `co_change_neighbors` | Checks Git history for files and tests that usually change together with the target file |
| `diff_impact` | Computes blast radius for working-tree edits or any Git ref/range before opening a PR |
| `run_probe` | Runs deterministic read-only probes (`ast_symbol_exists`, `call_site_check`, `branch_guard_check`, `regex_in_symbol`) |
| `repo_status` | Reports index health, language breakdown, installed Tier-2 AST grammars, ANN backend (`epzero`/`exact`), and watcher status |

---

## 6. Editor Integrations & Optional Accelerators

- **VS Code / Cursor:** See [extensions/vscode/README.md](../extensions/vscode/README.md) (MCP auto-registration + 5 Command Palette commands).
- **Neovim:** See [contrib/nvim/README.md](../contrib/nvim/README.md) (Telescope / Quickfix via `--format vimgrep`).
- **INT8 ONNX Dense Embeddings (Zero PyTorch at Runtime):**
  ```bash
  pip install "allfather[onnx]"
  python scripts/export_onnx_dense.py --model BAAI/bge-small-en-v1.5 --out ~/.cache/allfather/onnx-dense
  export ALLFATHER_ONNX_MODEL=~/.cache/allfather/onnx-dense
  allfather locate "memory leak in cache eviction" --path .
  ```
- **Stage-4 BYOK / Ollama Listwise Reranking:**
  ```bash
  export ALLFATHER_LLM_PROVIDER=ollama          # or openai / anthropic / openrouter
  export ALLFATHER_LLM_MODEL=qwen2.5-coder:7b
  allfather locate "bug report" --path . --listwise
  ```
- **Epzero Scale Benchmark (verify HNSW speedup on your machine):**
  ```bash
  pip install "allfather[epzero]"
  python benchmarks/bench_epzero_scale.py --sizes 10000 50000 100000
  ```
