# Local CLI, Multi-Repo Daemon, Epzero ANN & 10-Tool MCP Guide

Allfather runs completely offline on private local repositories in **50+ programming languages** with zero API keys required.

---

## 1. Installation & Optional Extras

```bash
# Instant zero-install setup (once published to PyPI) or from a local checkout:
uvx allfather init --rules
allfather doctor
```

Install optional performance and accuracy extras depending on your workload:

| Extra | Command | What it adds |
|---|---|---|
| **`watch`** | `pip install 'allfather[watch]'` | Native OS filesystem watcher (`watchfiles`) instead of polling for `--watch` |
| **`epzero`** | `pip install 'allfather[epzero]'` | C++20 HNSW vector ANN backend ([epzero.dev](https://epzero.dev)) for sub-2 ms semantic search on 5k–500k+ function monorepos |
| **`languages`** | `pip install 'allfather[languages]'` | True Tree-sitter C-side AST grammars upgrading Tier-2 **C/C++, C#, Ruby, and PHP** to full AST precision |
| **`onnx`** | `pip install 'allfather[onnx]'` | Lightweight INT8 ONNX dense code embeddings on CPU/DirectML/CoreML with zero PyTorch |
| **`dense`** | `pip install 'allfather[dense]'` | Full PyTorch GPU cascade (`jina-code-embeddings-0.5b` + Qwen3-Reranker LoRA fine-tuning & inference) |

Check what is active in your environment at any time:

```bash
allfather doctor --path .
allfather doctor --path . --json
```

---

## 2. Universal 3-Tier Language Support

| Tier | Languages | Parser & Capabilities |
|---|---|---|
| **Tier 1** | Python, JavaScript, TypeScript, TSX, Go, Java, Rust | Built-in Tree-sitter AST, call graphs, import graphs, comment/string-immune references, calibrated confidence (7,843-bug out-of-project CV) |
| **Tier 2** | C, C++, C#, Kotlin, Swift, Ruby, PHP, Scala, Dart, Elixir, Zig, Shell, Lua, R, Perl, Haskell, OCaml, Solidity, SQL, HCL/Terraform, Vue, Svelte, Astro, Objective-C, Groovy, Julia, Erlang, Clojure, F#, Nim, Fortran, Verilog, Protobuf, GraphQL, Crystal, Gleam, Odin, Mojo, Move, Cairo, Nix, CMake, Makefile, Dockerfile | Upgraded structural parser (templates, macros, out-of-line C++ methods, operators, C# generics/properties/expression-bodied members, header↔impl linking, C# `using` namespaces), universal tracebacks, empirical Platt adjustment (PACE job `7867662`). Automatically upgrades C/C++, C#, Ruby, and PHP to full Tree-sitter AST when `allfather[languages]` is installed |
| **Tier 3** | YAML, TOML, Starlark, XML, shaders, any non-binary text | Clean ~60-line structural block chunking |

---

## 3. CLI Command Reference

### Bug Localization (`allfather locate`)
```bash
# Offline cascade (BM25 + static embeddings + multi-view MaxSim + LambdaMART + call graph + git co-change)
allfather locate "redirect drops Authorization header on retry" --path .

# Structured output formats (text, json, vimgrep for Neovim/Helix/VS Code, or Markdown context pack)
allfather locate "crash in parser" --path . --json
allfather locate "crash in parser" --path . --format vimgrep
allfather locate "crash in parser" --path . --context-pack

# Accuracy boosters
allfather locate "crash in parser" --path . --rerank --rerank-depth 80   # Stage-3 Qwen3 cross-encoder
allfather locate "crash in parser" --path . --listwise                   # Stage-4 BYOK/Ollama listwise reranker
allfather locate "crash in parser" --path . --boost-history --cluster    # Past-fix commit prior + call/import cluster
allfather locate "crash in parser" --path . --ann epzero                 # Force Epzero C++20 HNSW backend
```

### Structured Code Search (`allfather query`)
Powered by a lazy **Zoekt-style trigram inverted index** for literal and `/regex/` queries:
```bash
# Combine filters, regex, and hybrid semantic ranking
allfather query "lang:cpp path:include/ sym:format /noexcept\s*\(/" --path .
allfather query "lang:ts calls:verifyJwt -path:legacy" --path . --format vimgrep
```
Supported filters: `lang:`, `path:`, `-path:`, `file:`, `kind:`, `sym:`, `calls:`, `calledby:`, `imports:`, `tests:yes|only|no`, and `/regex/` (or `/regex/i`).

### References, Git Intelligence & Diagnostics
```bash
allfather refs validate_token --path . --format vimgrep   # Comment/string-immune AST references
allfather cochange src/auth.py --path .                   # Git co-change partners, imports, related tests
allfather impact --ref HEAD~1 --path .                    # PR/branch blast radius, callers, forgotten co-changes, tests
allfather inspect src/auth.py::verify_jwt --path .        # Full symbol source + callers/callees
allfather probe --kind ast_symbol_exists --target-path src/auth.py --params '{"symbol":"verify_jwt"}'
allfather benchmark-repo --path . --limit 25              # Self-benchmark Allfather on your own repo's fix commits
```

---

## 4. Persistent Multi-Repo Daemon (`allfather serve`) & Browser Bridge

Keep one or more repositories warm in memory (with background watchers and Epzero HNSW):

```bash
allfather serve --repo api=../api --repo web=../web --watch --ann auto
```

- **Instant CLI calls (< 25 ms):** `allfather serve` registers itself in `~/.cache/allfather/daemon.json`. Subsequent `allfather locate`, `query`, and `refs` calls automatically forward to the warm daemon (`--no-daemon` to bypass).
- **Cold CLI snapshot cache:** Even without a running daemon, unchanged repositories reload their compiled BM25/call-graph snapshot from `~/.cache/allfather/local/*.snap.pkl`.
- **Browser bridge (`allfather.dev`):** `allfather serve` serves strict localhost CORS headers for `https://allfather.dev` and `http://localhost:*`. Open **allfather.dev/search**, click **Local daemon**, and search giant private monorepos visually with zero cloud upload.

HTTP endpoints on `http://127.0.0.1:7777`: `GET /health`, `GET /repos`, `POST /locate`, `POST /query`, `POST /context-pack`, `POST /refs`, `POST /impact`.

---

## 5. MCP Server for Coding Agents (10 Tools)

Configure Claude Code, Cursor, VS Code, Codex, and Windsurf in one command:

```bash
uvx allfather init --rules
```

| MCP Tool | Purpose |
|---|---|
| `locate_bug` | Rank culprit functions & files with calibrated confidence (`high`/`medium`/`low`), why-bars, callers/callees, co-changes, similar commits, and related tests |
| `get_context_pack` | Token-budgeted Markdown context pack (ranked definitions + 1-hop neighbor signatures + confidence guidance) for coding agents |
| `search_code` | Dual-mode structured search (`lang:`, `path:`, `sym:`, `calls:`, `/regex/` with trigram prefiltering + semantic ranking) |
| `inspect_symbol` | Read a symbol's exact source span and call-graph neighbors |
| `find_references` | Comment/string-immune symbol definitions, calls, and references |
| `call_neighbors` | Multi-hop (depth 1–3) callers and callees |
| `co_change_neighbors` | Git temporal co-change partners, churn metrics, imports, and companion tests |
| `diff_impact` | Blast radius for working-tree edits or any Git ref/range (impacted callers, forgotten co-changes, recommended tests) |
| `run_probe` | Deterministic read-only diagnostic probes (`ast_symbol_exists`, `call_site_check`, `branch_guard_check`, `regex_in_symbol`) |
| `repo_status` | Index health, language breakdown, installed Tier-2 AST grammars, ANN backend (`epzero`/`exact`), and watcher status |

---

## 6. Editor Integrations & Optional Accelerators

- **VS Code / Cursor:** See [extensions/vscode/README.md](../extensions/vscode/README.md) (registers MCP automatically and adds Locate, Search, References, Diff Impact, and Doctor commands).
- **Neovim (Telescope / `fzf-lua` / Quickfix):** Load [contrib/nvim/allfather.lua](../contrib/nvim/allfather.lua) to get `:AllfatherLocate`, `:AllfatherQuery`, and `:AllfatherRefs`.
- **INT8 ONNX Dense Embeddings (Zero PyTorch at Runtime):**
  ```bash
  python scripts/export_onnx_dense.py --model BAAI/bge-small-en-v1.5 --out ~/.cache/allfather/onnx-dense
  export ALLFATHER_ONNX_MODEL=~/.cache/allfather/onnx-dense
  ```
- **Stage-4 BYOK / Ollama Listwise Reranking:**
  ```bash
  export ALLFATHER_LLM_PROVIDER=ollama          # or openai / anthropic / openrouter
  export ALLFATHER_LLM_MODEL=qwen2.5-coder:7b
  allfather locate "bug report" --listwise
  ```
- **Epzero Scale Benchmark:**
  ```bash
  python benchmarks/bench_epzero_scale.py --sizes 10000 50000 100000
  ```
