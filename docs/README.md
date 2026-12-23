# Allfather documentation

New here? Start with [getting started](getting-started.md). It takes about five minutes.

## Use Allfather

| Guide | What it covers |
|---|---|
| [Getting started](getting-started.md) | Installing, six everyday recipes with sample output, and common questions |
| [CLI and MCP reference](local-cli-and-mcp.md) | Every command, query filter, daemon endpoint and MCP tool, and the optional extras |
| [VS Code and Cursor](../extensions/vscode/README.md) | The editor extension |
| [Neovim](../contrib/nvim/README.md) | The plugin, with Telescope and quickfix support |
| [Chrome and Firefox](../extensions/browser/README.md) | A "Find culprit" button on GitHub issues, pull requests and repositories |
| [GitHub Action](../README.md#github-action) | Comments on new issues and pull requests |

## Understand the results

| Document | What it covers |
|---|---|
| [Benchmarks](benchmarks.md) | Every result, with intervals and significance tests |
| [Methodology](methodology.md) | How the answer keys and tests are built, and how to rerun them |
| [Comparison with published systems](comparison.md) | LocAgent, CoSIL, OpenHands and SweRank under their own protocols |
| [Cost and latency](cost.md) | Time and dollars per issue, stage by stage |
| [Error analysis](error-analysis.md) | What goes wrong on the 250-issue validation split |
| [Result files](../results/README.md) | The committed files behind the numbers |
| [Dataset and model licences](../data/LICENSES.md) | What you may and may not use commercially |

## Work on the project

| Document | What it covers |
|---|---|
| [Contributing](../CONTRIBUTING.md) | Local setup, checks and the rules for test sets |
| [Architecture](architecture.md) | Design, language support, speed and code layout |
| [Roadmap](roadmap.md) | What is done and what comes next |
| [Deployment](deploy.md) | Hosting the website and the GPU reranker |
| [Study runbook](study-runbook.md) | Reproducing the fresh-2026 study |
| [PACE cluster](../cluster/RUNBOOK.md) | Running large experiments, with the [storage rules](../cluster/AGENTS.md) and [research jobs](../cluster/research/README.md) |
| [October 2026 audit](audit-2026-10.md) | A check of provenance and test hygiene before publication |
| [Novelty search](novelty-escalation.md) | Earlier work on escalating hard cases |

## Decision records

Each major choice has a record in [`decisions/`](decisions/), including ideas that were tested and rejected.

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

## Research notes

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
