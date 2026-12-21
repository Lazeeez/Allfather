# ADR 0038: Local Incremental Engine, MCP Server, Local-Folder Browser Search, and Dual Research Architecture

Date: 2026-12-16
Status: Accepted (implementation complete; empirical research runs pending PACE/confirmation freeze)

## Context

Allfather's ranking engine reaches 77.6% strict function hit@10 on `fresh-2026` (matching
SweRankEmbed-Large at a small fraction of compute) and runs client-side in six languages.
However, two structural gaps limited both daily developer adoption and research progress:

1. **Product adoption gap:** Developers work on private repositories with uncommitted local
   edits inside terminals, IDEs, and coding agents (Claude Code, Codex, Cursor, Antigravity).
   Previously, `allfather.dev` only loaded public GitHub repos, `allfather search` cloned bare
   GitHub mirrors and ran raw BM25 (ignoring the shipped LambdaMART ranker, static embeddings,
   and calibrated confidence model), and there was no Model Context Protocol (MCP) server.
2. **Research bottlenecks:**
   - Pure static reranker/routing refinements hit diminishing returns in the 47-row pilot and
     generic confidence deferral is crowded prior work (`docs/research-direction.md`).
   - On `research/diagnostic-action-learning`, single-shot free-form Python script generation
     in JSON produced 0/6 approved executable actions across both pilot 7445063 and pilot
     7457999 (`docs/diagnostic-teacher-7457999.md`) due to syntax errors, Markdown fences, and
     inert dictionary literals.

## Decision

Unify the developer product and both research tracks around one offline, incremental engine:

### 1. Offline Incremental Local Engine (`src/allfather/local.py`, `src/allfather/search/static.py`)
- Add `LocalStaticModel` to load the shipped int8 `static-model.bin` completely offline on CPU
  (no PyTorch, no Hugging Face network access).
- Add `LocalEngine` to index any local working directory (respecting `git ls-files` and
  `.gitignore`, with mtime/size + content-hash caching for both AST chunks and unit vectors).
- Run the full 6-language Tree-sitter + BM25 + static-embedding + LambdaMART function/file
  cascade, vectorized occlusion explanations ("Why #1?"), resolved call-graph neighbors,
  calibrated confidence, and retrieval disagreement diagnostics (`lexical_semantic_agreement`,
  `mention_coverage`, `file_dispersion`, anti-anchoring `guidance`).
- Expose `allfather locate`, `allfather inspect`, `allfather probe`, and `allfather mcp` in
  `src/allfather/cli.py`, and upgrade `scripts/allfather_action.py` to index `--workspace`
  directly (supporting private repos, `#Lstart-Lend` deep links, and evidence signals).

### 2. Zero-Dependency MCP Stdio Server (`src/allfather/mcp.py`)
- Implement JSON-RPC 2.0 over stdio (both `Content-Length` framed and newline-delimited) with
  five tools: `locate_bug`, `inspect_symbol`, `call_neighbors`, `run_probe`, and `repo_status`.
- Keeps one warm `LocalEngine` per session so edits incrementally re-index in milliseconds.

### 3. Browser Local-Folder Search & Agent Context Pack (`web/`)
- Add `loadLocalRepo` (`web/src/engine/repo.ts`) and an **Open local folder** button in
  `web/src/pages/Search.tsx` so developers can search private local projects entirely in-tab.
  Local loads suppress telemetry, URL rewriting, GitHub API calls, and server GPU calls.
- Add `buildContextPack` (`web/src/lib/contextPack.ts`) and a **Copy context pack** action
  exporting ranked functions, line spans, calibrated confidence, and source snippets as
  Markdown for pasting into an AI assistant or PR/issue.

### 4. Dual Research Instrumentation
- **Track A — Calibrated Localizer-as-Agent-Tool & Retrieval Anchoring Mitigation:**
  Extend `scripts/open_agent.py` with four matched conditions (`none`, `raw_tool`,
  `calibrated_tool`, `calibrated_probe_tool`) and add `src/allfather/eval/anchoring.py` to
  measure paired hit@k deltas, turn/token efficiency, and retrieval anchoring failure rates on
  localizer misses stratified by confidence band.
  *Falsifiable hypothesis:* Uncalibrated top-k hints (`raw_tool`) save tokens on high-confidence
  bugs but induce anchoring failures when the localizer misses; surfacing calibrated uncertainty
  and retrieval disagreement (`calibrated_tool`) preserves speedups while reducing miss-anchoring
  harm. Any confirmed claim requires prospectively sealed post-cutoff data disjoint from
  `fresh-2026`.
- **Track B — Typed, Verifiable Diagnostic Probe DSL & Two-Stage Teacher (`src/allfather/diagnosis/probes.py`):**
  Replace single-shot raw Python script synthesis with five read-only, deterministic, schema-
  validated probe operators (`regex_probe`, `ast_symbol`, `call_site`, `branch_guard`,
  `text_pattern`) plus a two-stage validation contract separating Stage-1 competing hypotheses
  from Stage-2 discriminating probes. Inert literal scripts become impossible by construction,
  and the same safe probe executor runs locally, in MCP, and on pinned Git snapshots.

## Consequences

- Developers can immediately use Allfather on private local codebases via CLI (`allfather locate`),
  MCP (`allfather mcp`), browser local folders, and GitHub Actions without any cloud account.
- Existing evaluation pipelines, sealed holdout guards, browser parity, and frozen historical
  research artifacts remain untouched.
- Both research directions now have runnable local contracts, unit tests, and paired evaluation
  metrics ready before spending any PACE GPU hours.

## Addendum (2026-12-21): Universal Languages, Git Intelligence, Diff Impact, and Browser Power Features

Following initial ADR 0038 implementation, the local engine, MCP server, CLI, and browser app were
expanded to cover every programming language and end-to-end daily code-search workflows:

- **3-Tier Universal Language Engine** (`src/allfather/parsing/universal.py`, `web/src/engine/universal.ts`):
  Tier 1 keeps exact Tree-sitter ASTs (7 grammars); Tier 2 adds zero-dependency comment/string-stripped
  structural parsing, call/import edges, comment-immune references, and universal tracebacks (C/C++ GDB,
  C#/.NET, Ruby, PHP) for 45+ languages; Tier 3 chunks any remaining non-binary text/code files into
  clean structural blocks, with an explicit uncalibrated-confidence guard when top hits are Tier 2/3.
  Verified for chunk-level Python↔TypeScript parity under Node 24 (`tests/js/universal_chunk.mjs`).
- **Git Co-Change Intelligence, Dual-Mode Search, Diff Impact, Local Reranker & Watcher:**
  Added `src/allfather/git_intel.py`, expanded the CLI (`query`, `refs`, `cochange`, `impact`,
  `--rerank`, `--watch`) and MCP server to 9 tools (`locate_bug`, `search_code`, `inspect_symbol`,
  `find_references`, `call_neighbors`, `co_change_neighbors`, `diff_impact`, `run_probe`, `repo_status`),
  plus optional native OS filesystem watching (`watchfiles`) with polling fallback and a zero-dependency
  VS Code / Cursor extension (`extensions/vscode/`).
- **Browser Power Features:** Added structured filters (`lang:`, `path:`, `sym:`, `/regex/`), client
  call-graph navigation chips and RepoMap call-link overlays, client-only private GitHub PAT support
  (direct to `api.github.com`, no proxy/cache/analytics/GPU), File System Access API (`showDirectoryPicker`)
  with one-click folder refresh and IndexedDB caching, and inline client-side diagnostic probes in
  `Investigation.tsx` preserving the clean `allfather-investigation-v1` export schema.
