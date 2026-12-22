# Allfather Documentation Hub

Welcome! Every guide, runbook, benchmark table, and architecture decision record in this repository is indexed below by what you want to do.

---

## New to Allfather? Pick Your Path

| I want to... | Start here |
|---|---|
| **Try Allfather in 5 minutes (beginner walkthrough + examples)** | [**Getting Started Guide**](getting-started.md) |
| **Look up every CLI flag, query filter, daemon endpoint, or MCP tool** | [**Local CLI, Daemon & 10-Tool MCP Reference**](local-cli-and-mcp.md) |
| **Use Allfather inside VS Code, Cursor, or Neovim** | [**VS Code / Cursor**](../extensions/vscode/README.md) · [**Neovim**](../contrib/nvim/README.md) |
| **See verified accuracy numbers & how Allfather compares to agents/SweRank** | [**README.md**](../README.md) · [**Comparison**](comparison.md) · [**Results Catalog**](../results/README.md) |
| **Self-host `allfather.dev` (Cloudflare Worker + Modal GPU reranker)** | [**Deployment Guide**](deploy.md) |
| **Run large GPU/CPU experiments on PACE** | [**PACE Runbook**](../cluster/RUNBOOK.md) · [**Active Research Suite**](../cluster/research/README.md) |
| **Contribute code or run CI checks locally** | [**CONTRIBUTING.md**](../CONTRIBUTING.md) |

---

## 1. User Guides & Integrations

| Guide | What it covers |
|---|---|
| [Getting Started (5-Minute Guide)](getting-started.md) | Beginner-friendly install, 6 everyday copy-paste recipes with sample outputs, optional extras chooser, and FAQ |
| [Local CLI, Multi-Repo Daemon, Epzero ANN & 10-Tool MCP Guide](local-cli-and-mcp.md) | Full reference for `init`, `doctor`, `locate`, `query`, `refs`, `cochange`, `impact`, `inspect`, `probe`, `serve`, `benchmark-repo`, all 10 MCP tools, Epzero HNSW, trigram search, and ONNX INT8 export |
| [VS Code & Cursor Extension](../extensions/vscode/README.md) | Step-by-step setup, Command Palette commands, settings, and MCP auto-registration |
| [Chrome & Firefox Browser Extension](../extensions/browser/README.md) | Manifest V3 extension adding a 1-click "Find culprit (Allfather) ↗" button to every GitHub Issue, PR, and repository |
| [Neovim Plugin](../contrib/nvim/README.md) | `lazy.nvim` & `init.lua` setup, Telescope/Quickfix support, and keymap examples |
| [Homebrew Formula](../Formula/allfather.rb) | Ready-to-use Homebrew formula pinned to PyPI `allfather 0.2.0` |
| [README.md](../README.md) | Project overview, 30-second quickstart, verified headline benchmarks, GitHub Action setup, and repository layout |
| [Deployment Guide](deploy.md) | Deploying `allfather.dev` on Cloudflare Workers (relay + API + static bundle + localhost daemon bridge) and the Modal GPU reranker |

---

## 2. Benchmarks, Cost & Evaluation

| Document | What it covers |
|---|---|
| [Results Directory Index](../results/README.md) | Complete catalog of committed JSON result files checked by `scripts/check_readme.py` |
| [Comparison with Published Systems](comparison.md) | Head-to-head tables against LocAgent, CoSIL, OpenHands, and SweRank under their own protocols |
| [Cost & Latency Breakdown](cost.md) | Per-stage timings and dollar-per-issue analysis on laptop GPU (RTX 4050) vs cluster GPU (L40S) |
| [Error Analysis](error-analysis.md) | Categorized failure modes on the 250-issue validation split |
| [Escalation Novelty Search](novelty-escalation.md) | Literature check on confidence-based selective escalation |
| [Repository Audit (2026-10)](audit-2026-10.md) | Pre-publication audit of provenance, test-set hygiene, and reproducibility |
| [Dataset & Model Licenses](../data/LICENSES.md) | Upstream licenses for datasets and pretrained models |

---

## 3. PACE Cluster & Research Operations

| Document | What it covers |
|---|---|
| [PACE Storage & Job Rules](../cluster/AGENTS.md) | Mandatory node-local `$TMPDIR` rules, 300 GB scratch quota policy, and bounded return artifacts |
| [PACE Cluster Runbook](../cluster/RUNBOOK.md) | Step-by-step setup (`site.env`, `preflight.sh`, `setup.sh`, `stage_models.sh`) and job submission |
| [PACE Research Jobs Guide](../cluster/research/README.md) | Active parallel GPU/CPU research jobs (`submit_all.sh`, Tier-2 GPU rerank, universal LoRA training, listwise vLLM, anchoring study) + historical audit logs |
| [Study Runbook](study-runbook.md) | End-to-end reproduction instructions for the fresh-2026 study |

---

## 4. Architecture Decision Records (ADRs)

Every major design choice—including negative results that were tested and rejected—is documented in [`docs/decisions/`](decisions/):

### Core Retrieval, Indexing & Ranking
- [0001 — Evaluation harness first](decisions/0001-eval-first.md)
- [0002 — Index and label every issue at `base_commit`](decisions/0002-index-at-base-commit.md)
- [0003 — Content-addressed sparse BM25 index](decisions/0003-content-addressed-sparse-index.md)
- [0004 — Call-graph expansion (opt-in negative result)](decisions/0004-call-graph-expansion.md)
- [0005 — Dense hybrid retrieval](decisions/0005-dense-hybrid-retrieval.md)
- [0006 — Learning to rank with LambdaMART](decisions/0006-learning-to-rank.md)
- [0007 — Fine-tuned cross-encoder reranker](decisions/0007-fine-tuned-cross-encoder.md)
- [0008 — Embedding store corruption & integrity checks](decisions/0008-embedding-store-corruption.md)
- [0018 — File path in embedded text](decisions/0018-file-path-in-embedded-text.md)
- [0019 — More ranker training data](decisions/0019-more-ranker-training-data.md)
- [0020 — Larger reranker (`allfather-max`)](decisions/0020-odin-max-larger-reranker.md)
- [0029 — Calibrated confidence estimation](decisions/0029-confidence.md)
- [0036 — Reranker reading the whole report (negative result)](decisions/0036-reranker-reads-the-whole-report.md)

### Browser Engine, Website & Ecosystem
- [0009 — In-browser search](decisions/0009-in-browser-search.md)
- [0010 — Learned ranker in the browser](decisions/0010-browser-ranker.md)
- [0011 — Website at scale (150+ projects, semantic search)](decisions/0011-website-at-scale.md)
- [0012 — Archive file list](decisions/0012-archive-file-list.md)
- [0021 — Website GPU reranker server](decisions/0021-website-server-reranker.md)
- [0022 — Website feedback & telemetry](decisions/0022-website-feedback.md)
- [0024 — GitHub API proxy](decisions/0024-github-api-proxy.md)
- [0025 — Multilingual support beyond Python](decisions/0025-more-languages.md)
- [0026 — Skip browser LM when GPU reranker answers](decisions/0026-skip-browser-language-model.md)
- [0027 — Rust test modules](decisions/0027-rust-test-modules.md)
- [0028 — Allfather GitHub Action](decisions/0028-github-action.md)
- [0030 — Rename from Odin to Allfather](decisions/0030-rename-to-allfather.md)
- [0031 — Clean path routes](decisions/0031-path-routes.md)
- [0034 — One multilingual GPU reranker for six languages](decisions/0034-gpu-reranker-other-languages.md)
- [0038 — Local incremental engine, MCP server, universal languages & diagnostic probes](decisions/0038-local-engine-mcp-and-diagnostic-probes.md)

### Evaluation Protocols & Scientific Rigor
- [0013 — Sealed holdout](decisions/0013-sealed-holdout.md)
- [0014 — Comparison protocols](decisions/0014-comparison-protocols.md)
- [0015 — Manifest runs](decisions/0015-manifest-runs.md)
- [0016 — Deterministic tie-breaking](decisions/0016-deterministic-ties.md)
- [0017 — Holdout freeze & contamination set](decisions/0017-holdout-freeze-and-contamination-set.md)
- [0023 — Nightly live accuracy](decisions/0023-live-accuracy.md)
- [0032 — Freeze `allfather-fast`](decisions/0032-freeze-allfather-fast.md)
- [0033 — Frontier comparison protocol (`fresh-2026`)](decisions/0033-frontier-comparison-protocol.md)
- [0035 — Long Code Arena evaluation](decisions/0035-long-code-arena.md)
- [0037 — Research corrections & inventory scoring](decisions/0037-research-corrections.md)

---

## 5. Research Studies, Diagnostic Workflow & Paper Draft

### Active Research & Paper
- [Research Status](research-status.md) · [Research Direction](research-direction.md) · [Project Plan](../PLAN.md)
- [Paper Draft & Build Instructions](paper/README.md) · [Paper Outline](paper/outline.md)

### Diagnostic Teacher & Pilot Workflow
- [Diagnostic Workflow](diagnostic-workflow.md) · [Diagnostic Learning](diagnostic-learning.md) · [Repository Pilot](diagnostic-repository-pilot.md) · [Reproduction](diagnostic-reproduction.md)
- Teacher runs: [7445063](diagnostic-teacher-7445063.md) · [7457999](diagnostic-teacher-7457999.md)

### Historical Research Reports (Chronological Archive)
- **2026-11-14:** [Development Results](research-development-results-2026-11-14.md) · [Evidence](research-evidence-2026-11-14.md) · [Fit Evidence](research-fit-evidence-2026-11-14.md) · [Text-View Results](research-text-view-results-2026-11-14.md)
- **2026-11-15:** [Text-View Validation](research-text-view-validation-2026-11-15.md) · [Coverage Probe](research-coverage-probe-2026-11-15.md) · [Accounting & Mining](research-accounting-and-mining-2026-11-15.md) · [Task Audit v1](research-task-audit-v1.md) · [Task Audit Progress](research-task-audit-progress-2026-11-15.md) · [Task Audit Results](research-task-audit-results-2026-11-15.md) · [Broader Audit v1](research-broader-audit-v1.md) · [Broader Audit Prep](research-broader-audit-preparation-2026-11-15.md)
- **Protocols & Audits:** [Development Replay](development-replay.md) · [Execution Manifests](research-execution-manifests.md) · [Review Handoff](research-review-handoff.md) · [SweRank Membership Protocol](research-swerank-membership.md) · [SweRank Membership 7056950](research-swerank-membership-results-7056950.md)

---

## 6. Contributing

See [CONTRIBUTING.md](../CONTRIBUTING.md) for beginner-friendly local setup, CI checks (`make test`, `make lint`, `make check-readme`, `make web-check`), and non-negotiable scientific hygiene rules.
