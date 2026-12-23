# Architecture

How Allfather is built, how fast it runs and where the code lives. The reasoning behind each choice is in the [decision records](README.md#decision-records).

## The deployed system

The system as deployed: ranking runs in the visitor's browser, one Cloudflare Worker serves the site and relays GitHub and the GPU, and a research pipeline on a laptop and the PACE cluster trains every model the site ships.

![The system as deployed: the browser, a Cloudflare Worker, a GPU reranker on Modal, GitHub, and the offline research pipeline](../web/public/system.svg)

The search pipeline inside it:

```mermaid
flowchart LR
    I[issue text] --> T[code-aware tokenizer]
    subgraph index["snapshot index (per base_commit)"]
      G[(blobless git mirror)] -->|ls-tree| E[tree entries: path, blob id]
      E -->|unseen blob ids| P[process pool: tree-sitter parse, chunk, count]
      P --> M[(blob-id memo)]
      M --> X[CSC matrix of BM25 weights]
      M --> CG[call graph via array joins]
      P -->|new unit texts| EM[GPU encoder, length-bucketed]
      EM --> ES[(content-hash embedding store)]
    end
    T --> S[sparse mat-vec]
    X --> S
    I --> QE[query encoder] --> D[exact dense mat-vec]
    ES --> D
    S --> F[z-score fusion]
    D --> F
    F --> R[top-k functions, or files by best function]
```

The ranking cascade on top: each stage is more expensive per candidate and sees fewer of them.

```mermaid
flowchart LR
    A["BM25 + dense<br/>all units (~40k)"] --> B["candidate pool<br/>~450 units, 96.7% contain a gold unit<br/>(dev set)"]
    B --> C["LambdaMART<br/>52 features: retrieval, mentions,<br/>tracebacks, git history, past fixes"]
    C --> D["fine-tuned cross-encoder<br/>top 20, shared-prefix KV cache"]
    D --> E[ranked functions and files]
```

The same cascade in the browser, with an optional GPU stage:

```mermaid
flowchart LR
    U["repository link<br/>+ bug report"] --> W[search worker]
    W -->|"one .tar.gz via the relay,<br/>or tree API, then files"| GH[(GitHub)]
    W --> PT["parser threads<br/>Tree-sitter WASM"]
    PT --> BM[code-aware BM25]
    PT --> SE["static embeddings<br/>every function, int8"]
    BM --> L1["LambdaMART, instant<br/>33 features"]
    SE --> L2["LambdaMART, semantic<br/>+7 features"]
    L1 --> L2 --> RR["MiniLM rerank<br/>top 20, WebGPU or WASM"]
    RR -->|"if switched on"| GPU["fine-tuned reranker, six languages<br/>top 50, GPU server (Modal)"]
    L2 -.->|"Python: skips MiniLM when the GPU answers"| GPU
    L2 --> FR[file ranker]
    PT --> IDB[(IndexedDB: parsed repos<br/>by tree hash, vectors by content)]
```

- **Chunk = the unit ground truth is labelled with.** Each non-nested function, method and class is a chunk. A class chunk holds only the lines its methods don't own (header, docstring, attributes). Everything else is a module chunk used for file-level search.
- **Every issue is searched at its own `base_commit`.** Searching at HEAD leaks the fix ([ADR 0002](decisions/0002-index-at-base-commit.md)).

## Language support

Allfather runs locally on private repositories of any programming language with zero cloud dependencies, using a **3-Tier Universal Language Architecture** (shared between Python and the browser TypeScript engine with verified chunk parity):

- **Tier 1 (Built-in Tree-sitter AST, 7 grammars):** Python, JavaScript, TypeScript, TSX, Go, Java, and Rust — full AST symbol extraction, call graphs, import graphs, comment/string-immune references, and calibrated confidence.
- **Tier 2 (Structural parser + optional Tree-sitter AST, 45+ languages):** C, C++, C#, Kotlin, Swift, Ruby, PHP, Scala, Dart, Elixir, Zig, Shell, Lua, R, Perl, Haskell, OCaml, Solidity, SQL, HCL/Terraform, Vue, Svelte, Astro, Objective-C, Groovy, Julia, Erlang, Clojure, F#, Nim, Fortran, Verilog, Protobuf, GraphQL, Crystal, Gleam, Odin, Mojo, Move, Cairo, Nix, CMake, Makefile, Dockerfile, and more — templates/macros/operators/C# properties, header↔impl & C# namespace linking, universal tracebacks, empirical Platt adjustment (PACE job `7867662`), and automatic full Tree-sitter AST upgrade for C/C++, C#, Ruby, and PHP when `allfather[languages]` is installed.
- **Tier 3 (Universal fallback):** Any other non-binary text/code file (YAML, TOML, Starlark, XML, shaders, etc.) split into clean ~60-line structural blocks. On repositories dominated by Tier-2/3 files, Allfather marks confidence scores clearly rather than overstating certainty.

**How well Tier 2 is tested.** On 95 bugs from ten C++, C#, Ruby, PHP and Kotlin projects, one configuration finds a changed file in the top 10 for 89.5% (95% interval 81.7 to 94.2) and a changed function for 83.2% (74.4 to 89.4) (`results/research/tier2_gpu_7877509_univ_ce_blended.json`). The queries are the maintainers' fix-commit messages, which describe the change more directly than a bug report does, so expect lower numbers on real reports. The run used the GPU cascade; the other 40 or so Tier-2 languages have not been measured.

## Website

`web/` is the product site: **TypeScript + Vite + Preact**, deployed to [allfather.dev](https://allfather.dev/) as a Cloudflare Worker with static assets ([docs/deploy.md](deploy.md)). Searching runs in the visitor's browser; the only work done elsewhere is the optional GPU reranker, which is off until the visitor switches it on. Every page has its own address for search engines ([ADR 0031](decisions/0031-path-routes.md)): Home, `/search`, `/how-it-works`, `/benchmarks`, `/explore/<issue>`, `/case-study` and `/privacy`; older `#/…`, `?repo=` and `#issue=` links redirect.

- **Search any public repository in Python, JavaScript, TypeScript, Go, Java or Rust.** It accepts `owner/name`, https or ssh URLs, and links to a branch, a folder (the search is then limited to it), a file, an issue or a pull request. Over the browser budget (6,000 files, 60 MB) it keeps the project's own code and drops docs, examples and vendored code first; committed virtualenvs are skipped. A Web Worker lists the repository through GitHub's API and downloads its source files (or one `.tar.gz` through an optional CORS relay, `proxy/`), parser threads split them into functions with Tree-sitter compiled to WebAssembly, and a code-aware BM25 index is built. Large repositories are searchable while they load. A learned ranker (LambdaMART, exported as JSON trees) orders candidates using what the issue names: traceback frames, quoted identifiers, module paths and title matches. In the background, a static code-embedding model (Model2Vec potion-code-16M, int8, 16.8 MB) embeds every function in seconds, a second ranker adds meaning to the evidence, and the fine-tuned reranker on a GPU server re-reads the top 50; when it is off or does not answer, a small language model in the browser (MiniLM, WebGPU or WebAssembly) reranks the top 20 instead. A file ranker orders whole files. Parsed repositories are cached in IndexedDB by git tree hash, embeddings by content hash; the main thread never blocks.
- **Measured on projects it never saw.** `scripts/browser_ltr.py` trains the browser's rankers on 7,843 issues from 192 projects (SWE-bench minus Lite, 120 projects sampled from SWE-rebench, and 61 projects in five other languages from Multi-SWE-RL), choosing settings by project-grouped cross-validation, then scores this exact pipeline once on held-out data. On 747 bugs from 30 projects kept out of training entirely, a function the fix changed is in the top 10 for 76.6% (hit@10; keyword search alone 66.0%), and the file ranker finds the file in the top 10 for 94.2%. A parity test runs the TypeScript features, tokenizer and embeddings against the Python ones, value for value. See [ADR 0011](decisions/0011-website-at-scale.md).
- **Replayed results of the full pipeline.** Stage-by-stage metrics with confidence intervals, significance tests, per-project tables, and an explorer that tells each of the 300 Lite issues as a story: the report, the answer key, and where every stage ranked the fix. Explorer views are deep-linkable (`/explore/django__django-11019`); *Beat Allfather* (`/explore?mode=game`) lets visitors guess the fixed file against Allfather's pick.
- **UX.** Real open issues from the loaded repository as one-click queries; "Why #1?" bars showing what each kind of evidence added to a result's score; when a result's file last changed; a map of the repository with the results lit; an "Allfather this" bookmarklet that opens any GitHub issue in Allfather; a command palette (Ctrl+K); Functions/Files views, syntax-highlighted code, shareable `/search?repo=&q=` links, cancel, recent repositories, `/` to focus, and a light/dark toggle (light by default).

The engine in `web/src/engine/` is a port of the chunker, tokenizer and BM25. `tests/test_site_engine.py` runs that TypeScript source directly under Node 24 and requires unit-for-unit agreement with the Python chunker, identical BM25 rankings and scores, identical ranker features and identical static embeddings, on Allfather's own source files and a set of adversarial strings. `scripts/parity_run.py` (`make parity`, also a weekly CI job) repeats the chunker and BM25 comparison on pinned commits of django, sympy and requests: 1,845 files and 31,892 units chunk identically, scores agree to within 1e-5, and 46 of 46 queries return the same top 10 ([results/parity_pinned_2026-10-13b.json](../results/parity_pinned_2026-10-13b.json)). Before ties at a cut-off were broken by index in Python as in the browser, 2 of the 46 differed by tied units ([ADR 0016](decisions/0016-deterministic-ties.md)). `web/test/` holds Vitest unit tests, including a check that highlighted repository code can never inject markup.

```bash
cd web && npm ci && npm run dev        # http://localhost:5173
npm test && npm run typecheck          # Vitest + strict TypeScript
uv run python scripts/export_site.py   # refresh web/public/data/ from results/*.json
```

The page is 41 KB of JavaScript and 13 KB of CSS (gzipped); the map, the game and the command palette are separate 1–2 KB chunks loaded on first use. Searching adds the workers, about 140 KB (gzipped) of parser WebAssembly for Python and 36 to 132 KB for each other language a repository contains, the ranker (387 KB gzipped) and the 16.8 MB static embedding model, each fetched once and cached. The browser's language model, needed only when the GPU reranker is off or does not answer, comes from Hugging Face, its runtime from unpkg. `npm run e2e` runs the Playwright suite against a built preview: 95 test runs across Chromium, Firefox and WebKit, plus Android and iPhone profiles. CI runs it with the Python tests, the Vitest unit tests, the TypeScript type check, ruff and a check of the benchmark numbers in the docs.

**Archive relay.** `proxy/cloudflare-worker.js` passes GitHub's repository archives through, so a repository downloads as one `.tar.gz` instead of one request per file: Django is ready in 3.5 s instead of 13.8 s, transformers in 5.8 s instead of about a minute. It runs in the same Worker as the site, at `/relay` on the same origin, and answers only the site's own pages. With the relay on, the file list and the commit also come from the archive, so loading makes no call to GitHub's API and its limit of 60 requests an hour does not apply ([ADR 0012](decisions/0012-archive-file-list.md)). A build without `VITE_ARCHIVE_PROXY`, or a relay that is down, falls back to listing files through the API and loading them one by one.

## Performance

Indexing every Lite snapshot at function level and answering its issue with `bm25-code-notests`: 291 snapshots, 188,880 files. Measured on 2026-10-13 on a laptop (Core i5-13420H, 12 logical cores, 32 GB, Windows 11) by `benchmarks/bench_lite_index.py`; the output is [results/perf/lite_index_2026-10-13.json](../results/perf/lite_index_2026-10-13.json).

| | No disk cache | Cold disk cache | Warm disk cache |
|---|---|---|---|
| End-to-end wall time | 110 s | 119 s | **43 s** |
| Index build p50 / p95 | 276 / 630 ms | 304 / 762 ms | **101 / 216 ms** |
| Query latency p50 / p99 | 0.43 / 1.14 ms | 0.39 / 0.89 ms | 0.38 / 0.96 ms |
| Blobs parsed | 26,159 | 26,148 | 0 |

- **Within one run, 86% of files are never parsed.** They are byte-identical to a file in a snapshot already indexed, so 188,880 files cost 26,159 parses.
- **The analysis cache** (SQLite, keyed by blob id plus a fingerprint of the parser and tokenizer *source code*, so editing either invalidates exactly the stale entries) carries that reuse across runs: a repeat run takes 43 s.
- **The ranked output is identical in all three runs.** The benchmark hashes every ranking and compares.

An earlier version of this table compared against the project's first working version. That code predates the git history and cannot be run again, so the comparison was removed rather than kept unverifiable.

Where the time went, and what fixed it:

- **Git reads.** One long-lived `git cat-file --batch` process instead of two subprocesses per file.
- **Content addressing: 7× less parsing.** Work is memoized by blob id, and most files in a snapshot are byte-identical to a file in a snapshot already indexed.
- **Bulk fetch.** Each repository's missing blobs for every needed commit are found with one `cat-file --batch-check` (lazy fetch disabled) and downloaded with one `git fetch --stdin`, instead of one lazy round trip per object.
- **No Python loop over documents.** BM25 weights are precomputed into a scipy CSC matrix, so a query is a column slice plus one sparse mat-vec. Path terms are added to every chunk with a single sparse product, and the call graph is resolved with sorted-array joins.
- **Tokenization collapses repeats in C.** `Counter(re.findall(...))` runs first, so each distinct identifier is split once, not once per occurrence.
- **Parsing in a process pool.** Tree-sitter holds the GIL, so threads did nothing. Workers return compact arrays against a blob-local term table, and the main process interns each blob's distinct terms with one gather.

### Dense retrieval

| | |
|---|---|
| Unit slots across the 684 snapshots evaluated at function level (291 Lite, 393 dev) | 6.67M |
| Distinct unit texts actually embedded (content-hash store) | **185k (36.1× fewer)** |
| GPU time to embed them at the 204 units/s measured below (RTX 4050, fp16) | about 15 min, instead of about 9 h |
| Units that needed embedding for the Lite run after dev tuning | 8.5k |

Batching (4000 django units, `benchmarks/bench_batching.py`, output in [results/perf/bench_batching_2026-10-13.json](../results/perf/bench_batching_2026-10-13.json)):

| Strategy | Units/s | Real / padded tokens |
|---|---|---|
| Fixed batches of 32 in file order | 42 | 21% |
| Length-sorted, batches of 32 | 199 | 98% |
| **Length-sorted, 4096-token budget** | **204** | 98% |

Sorting is nearly all of the 4.9× gain. Budget packing adds about 3%, and larger budgets are slower once the GPU is saturated.

**Why not A\*, WAND or HNSW?** Pruning search (best-first graph search in HNSW, admissible upper bounds in WAND/MaxScore) buys cheaper scoring with extra build work. On a django snapshot of 8,863 units (`benchmarks/bench_search.py`, output in [results/perf/bench_search_2026-10-13.json](../results/perf/bench_search_2026-10-13.json)):

| Step | ms |
|---|---|
| Encode the issue text (GPU) | 27 |
| BM25 over all units | 0.06 |
| Exact dense search, GPU / CPU | 0.14 / 0.49 |
| HNSW build (FAISS, M=16 / M=32) | 639 / 666 |
| HNSW query | 0.07 to 0.24 |

Each snapshot answers one query, so HNSW would need about 10,000 queries on the same commit to repay its build against exact search on the GPU (639 ms of build for 0.06 ms saved per query). Exact search is both faster and lossless here. The time that matters is query encoding and indexing new code, which is where the optimization went.

## Tech stack

| Layer | Tools |
|---|---|
| Research pipeline | Python 3.11+, uv, Tree-sitter, NumPy/SciPy (sparse BM25), PyTorch + sentence-transformers (jina-code embeddings), LightGBM (LambdaMART), Hugging Face PEFT/LoRA on Qwen3 (cross-encoder), SQLite (analysis cache), git (blobless mirrors, `cat-file --batch`) |
| Website | TypeScript (strict), Preact, Vite, Web Workers, Tree-sitter compiled to WebAssembly (six languages), Model2Vec static embeddings (int8), Transformers.js + ONNX Runtime (MiniLM on WebGPU or WASM, the fallback), IndexedDB, a service worker (COOP/COEP isolation, offline cache) |
| Hosting | One Cloudflare Worker at allfather.dev (`deploy/cloudflare/`, `proxy/`): static files, a relay for repository archives (`/relay`), a GitHub API proxy with a token and an edge cache (`/gh`), search counts and votes in D1 (`/api`), and the GPU reranker's front door (`/rerank`), which checks, rate-limits and caches requests to a Modal endpoint (`deploy/modal/reranker.py`) |
| Quality | pytest, Vitest, Playwright end-to-end tests (desktop and phone), a Python/TypeScript parity suite, ruff, GitHub Actions CI, axe accessibility checks |
| Research computing | The PACE cluster at Georgia Tech (Slurm; L40S, A100 and H100 GPUs) for reranker training and open-weight models served with vLLM; a 6 GB laptop GPU (RTX 4050) for everything else |
| Frontier comparison | Codex CLI (gpt-6-luna, gpt-6-astra), Claude Code (Claude Opus 5.5), the Gemini API, vLLM (Qwen3-Coder-Next, gpt-oss-120b) in a read-only agent harness of my own, SweRank's published retrievers |
| Paper | LaTeX (ACM `acmart`), every table, figure and number generated from the run records by `scripts/paper_tables.py` |
| Data | SWE-bench (Lite, Verified, full), SWE-rebench (CC-BY-4.0) for 150 more projects, Multi-SWE-RL, SWE-bench Multilingual, SWE-PolyBench, Long Code Arena, and fresh-2026, built here from GitHub |

## Layout

```
src/allfather/
  repos.py                    blobless mirrors, batch blob reader, bulk missing-blob fetch
  local.py                    offline incremental engine, parallel cold parse, snapshot cache, Epzero/trigram, reranker & watcher
  daemon.py                   persistent multi-repo localhost HTTP daemon, auto-discovery registry, strict CORS for allfather.dev
  init_setup.py               1-command MCP & agent rules configurator (Claude Code, Cursor, VS Code, Codex, Windsurf)
  mcp.py                      zero-dependency 10-tool stdio MCP server (including token-budgeted get_context_pack)
  git_intel.py                local Git co-change partners, companion test discovery, similar past commits, working-tree/ref diffs
  cli.py                      CLI entry point (init, doctor, locate, query, refs, cochange, impact, inspect, probe, serve, mcp, benchmark-repo, eval)
  parsing/python_symbols.py   thread-safe Tree-sitter Python symbols (qualified names, spans, nesting), call sites
  parsing/symbols.py          thread-safe 6-language Tree-sitter symbols, call sites, imports, and comment-immune references
  parsing/tier2_ast.py        optional Tree-sitter AST upgrade for Tier-2 C/C++, C#, Ruby, and PHP (`allfather[languages]`)
  parsing/universal.py        3-tier universal parser (45+ Tier-2 languages + Tier-3 fallback + universal tracebacks)
  diagnosis/probes.py         read-only deterministic diagnostic probe DSL (AST, call-site, branch-guard, regex)
  index/chunker.py            single-pass file -> retrieval-unit chunks with outgoing calls across all languages
  index/snapshot.py           content-addressed snapshot indexer, process pool, call graph
  index/store.py              SQLite analysis cache keyed by blob id + source-code fingerprint
  search/tokenize.py          naive vs identifier-aware tokenizers
  search/bm25.py              vocabulary, precomputed-weight sparse BM25, top-k
  search/trigram.py           Zoekt-style character trigram inverted index for fast literal & /regex/ code search
  search/epzero_index.py      optional Epzero (epzero.dev) C++20 HNSW & MultiVectorIndex backend (`allfather[epzero]`)
  search/onnx_dense.py        optional zero-PyTorch ONNX Runtime dense code embedder (`allfather[onnx]`)
  search/graph.py             one-hop call-graph expansion
  search/dense.py             embedding store, length-bucketed encoder, exact search, fusion
  search/dense_train.py       embedding-model fine-tuning on bug reports (tried, not adopted)
  search/static.py            Model2Vec static encoder, CPU LocalStaticModel, and int8 browser export
  search/retriever.py         Query, Retriever protocol, BM25Retriever, HybridRetriever
  eval/dataset.py             SWE-bench and SWE-rebench loaders
  eval/goldpatch.py           unified diff -> removed lines + indented insertion points
  eval/ground_truth.py        diff + symbols -> gold files/functions per issue
  eval/metrics.py             recall/hit/all@k, MRR, bootstrap CIs, paired randomization test, Holm
  eval/anchoring.py           paired retrieval-anchoring and confidence-stratified agent metrics
  eval/runner.py              eval loop, baselines, retriever registry
  eval/tune.py                dev-set grid search (expansion, fusion) reusing one pass of scores
  eval/provenance.py          git commit, versions and model hashes recorded with every result
  rank/mentions.py            names, dotted paths, code spans and traceback frames in an issue
  rank/history.py             git history evidence from ancestors of the base commit
  rank/past_issues.py         fixes of similar earlier issues, visible only after they merged
  rank/features.py            candidate pools and ranking features, per function and per file
  rank/ltr.py                 LambdaMART training, grouped CV, LTR and cascade retrievers
  rank/cross_encoder.py       LLM reranker with shared-prefix KV caching
  rank/ce_train.py            LoRA fine-tuning with a listwise loss over hard negatives
  rank/ce_tune.py             reranker depth and blend weights on held-out training issues
  rank/listwise.py            opt-in Stage-4 BYOK / Ollama / vLLM listwise call-graph cluster reranker
  rank/browser.py             the website's ranker features, pools and tree predictions
contrib/nvim/                 Neovim Telescope / fzf-lua / quickfix plugin (`allfather.lua`)
extensions/vscode/            zero-dependency VS Code & Cursor extension wrapping the 10-tool MCP server and CLI
Formula/                      Homebrew formula template (`allfather.rb`)
scripts/                      browser ranker training and export, site data, wheel asset staging, PACE evals
  build_wheel_assets.py       stages offline model assets for self-contained PyPI / uvx wheel builds
  export_onnx_dense.py        1-command INT8 ONNX dense code embedder exporter
  tier2_benchmark.py          empirical Tier-2 benchmark & Platt calibration (C++, C#, Ruby, PHP, Kotlin)
  pace_train_universal_ce.py  universal 11-language LoRA fine-tuning on strictly disjoint repos
  pace_listwise_eval.py       resumable Stage-4 listwise call-graph reranker evaluator on vLLM
  pace_anchoring_eval.py      ADR 0038 Track A 4-condition retrieval-anchoring agent evaluator
  fresh_set.py                fresh-2026: mining, vetting and sealing post-cutoff bugs
  frontier.py                 runs every compared system (Codex, Claude Code, Gemini, vLLM, SweRank)
  open_agent.py               the read-only agent harness for open-weight models
  fresh_analysis.py           the pre-registered analysis: paired tests, intervals, escalation
  paper_tables.py             the paper's tables, figures and numbers from the run records
  lca_bug_localization.py     Allfather on Long Code Arena
cluster/                      Slurm jobs for PACE (`submit_all.sh`, reranker training, vLLM models, Tier-2 GPU/CPU)
deploy/                       Cloudflare Worker config and the Modal GPU reranker
docs/                         complete documentation hub (`docs/README.md`), CLI/MCP guide, ADRs, paper draft
web/                          the website: engine/ (universal TS port, callgraph, filters), worker/, pages/, e2e/
proxy/                        Cloudflare Worker relay for repository archives
tests/                        pytest, including Python/TypeScript parity (tests/js/)
data/                         committed ground truth and the SWE-rebench project sample
benchmarks/                   batching throughput, query-time breakdown, and Epzero ANN vs exact scale benchmark
docs/decisions/               why things are the way they are (38 ADRs)
```
