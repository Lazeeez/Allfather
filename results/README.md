# Results

Every number in the top-level README comes from a file in this folder or from `web/public/data/lite.json`. `scripts/check_readme.py` recomputes each of them and CI fails if one drifts (`make check-readme`).

## What a result file holds

`<retriever>_<level>_lite_test.json`, written by `allfather eval`:

- `summary`: the metrics (recall@k, hit@k, all@k, MRR), 95% bootstrap intervals, the number of issues scored (`n`) and skipped (`skipped_no_target`), latency and index statistics, and a per-repository breakdown.
- `per_instance`: for each issue, the gold locations, the ranked list and the rank of the first gold item. `allfather compare A.json B.json` runs the paired bootstrap from these, so any significance claim can be recomputed from a clone.
- `provenance`: git commit, library versions, hashes of the model files and the command line.

Function-level files score 291 of the 300 Lite issues: the 9 whose fix touches only module-level code have no function or class target and are skipped. File-level files score all 300.

## Files

| File | Backs |
|---|---|
| `random_file`, `oracle_file` | sanity bounds of the harness |
| `bm25-naive_*`, `bm25-code_*`, `bm25-code-notests_*`, `bm25-code-notests-graph_function` | lexical rows and the tokenizer, test-exclusion and call-graph comparisons |
| `dense-notests_*`, `hybrid-notests_*` | dense and hybrid rows ([ADR 0005](../docs/decisions/0005-dense-hybrid-retrieval.md)) |
| `ltr-notests_*` | learning to rank ([ADR 0006](../docs/decisions/0006-learning-to-rank.md)) |
| `ltr-ce-notests_*` | the final system: headline results ([ADR 0007](../docs/decisions/0007-fine-tuned-cross-encoder.md)) |
| `ltr-ce-distilled-notests_*` | the distilled single reranker, tried and not adopted |
| `ltr-v1_*` | the learned ranker measured on the corrupted embedding store; superseded, kept as the record for [ADR 0008](../docs/decisions/0008-embedding-store-corruption.md) |
| `browser_old_vs_new.json` | paired bootstrap of the website's rankers against the ones they replaced ([ADR 0011](../docs/decisions/0011-website-at-scale.md)) |
| `cache_cold.json`, `cache_warm.json` | earlier analysis-cache timings, written without provenance; superseded by `perf/lite_index_2026-10-13.json` and no longer cited |
| `perf/lite_index_2026-10-13.json` | the README's Performance table: indexing every Lite snapshot with no, a cold and a warm analysis cache (`benchmarks/bench_lite_index.py`). No metric is computed, so it is not a test-set evaluation |
| `perf/bench_batching_2026-10-13.json`, `perf/bench_search_2026-10-13.json` | the printed output of the batching and exact-versus-HNSW benchmarks, saved with hardware and provenance (`benchmarks/save_output.py`) |
| `comparison/locagent-lite_2026-10-13.json` | the stored rankings of four stages scored under the LocAgent protocol, with per-issue outcomes ([docs/comparison.md](../docs/comparison.md), `scripts/score_protocol.py`) |
| `comparison/cosil-lite_2026-10-14.json` | the four stages scored under the CoSIL protocol |
| `reproductions/swerank-embed-small_lite_2026-10-14.json` | SweRankEmbed-Small reproduced with its authors' corpora and evaluator: sources, settings, the check against their unmodified script, and the rankings |
| `reproductions/swerank-embed-large_lite_2026-10-14.json`, `reproductions/swerank-llm-small_lite_2026-10-14.json`, `reproductions/swerank-llm-large_lite_2026-10-14.json` | SweRank's 7B retriever and its 7B and 32B rerankers reproduced on PACE with the authors' pipeline: sources, revisions, environment changes, hardware, and the top 100 for each of the 274 issues |
| `runs/swerank-embed-small-lite-pace/result.json` | the same manifest run on a PACE L40S: identical metrics to the laptop run, the first check that the cluster pipeline gives the same answers |
| `runs/NAME/result.json` | a manifest run, verified and scored by `allfather import-run` ([ADR 0015](../docs/decisions/0015-manifest-runs.md)). `swerank-embed-small-lite` is SweRankEmbed-Small inside Allfather's index |
| `perf/unit_slots_2026-10-13.json` | unit slots and distinct unit texts over the evaluated snapshots (`benchmarks/count_unit_slots.py`) |
| `ties/*_lite_test.json` | all 17 rows run again after ties at a cut-off were made deterministic ([ADR 0016](../docs/decisions/0016-deterministic-ties.md)): 33 of 5,019 rankings changed, no metric changed. The README check reads these first |
| `parity_pinned_2026-10-13b.json` | the pinned parity check after that fix: 46 of 46 top-10 lists identical. `parity_pinned.json` is the run before it |
| `holdout/allfather-fast_function.json`, `holdout/allfather-fast_file.json` | the frozen allfather-fast's one run on the sealed holdout ([ADR 0032](../docs/decisions/0032-freeze-allfather-fast.md)); their provenance shows `git_dirty: true` from the guard's own log line and lists only the top-level rankers, as the ADR explains |
| `frozen/allfather-fast_*_lite.json` | the frozen configuration's one run on Lite |
| `frozen/report.json` | every metric ADR 0032 declared, with 95% intervals, for those four runs (`scripts/frozen_report.py`) |
| `fingerprint/mention_parity.json` | the check that the mention parser is unchanged for Python issues since the rankers were trained ([ADR 0032](../docs/decisions/0032-freeze-allfather-fast.md)) |
| `parity_pinned.json` | the website's TypeScript chunker and BM25 against the Python engine on pinned commits of django, sympy and requests (`scripts/parity_run.py`) |
| `research/tier2_*.json` (the four rows below) | Queries are fix-commit messages, not bug reports, and each Brier score is measured on the bugs its calibration was fitted to. The later runs were compared on the same bugs, so none is a clean held-out test |
| `research/tier2_benchmark_7867662.json` | baseline CPU-only Tier-2 empirical benchmark & Platt calibration on 82 mined bugs across C++, C#, Ruby, PHP, and Kotlin (PACE job `7867662`) |
| `research/tier2_gpu_7875249_base.json` | full-cascade Tier-2 PACE GPU benchmark (`allfather[languages]` AST + `jina-code-embeddings-0.5b` + base `Qwen3-Reranker-0.6B`, n=93): **90.3% File Hit@10**, 81.7% Function Hit@10 |
| `research/tier2_gpu_7875246_univ_ce.json` | full-cascade Tier-2 PACE GPU benchmark with trained `ce_universal` 11-language LoRA (n=93): **82.8% Function Hit@10**, **0.631 Function MRR**, **46.2% Function All@10**, 0.118 calibration Brier |
| `research/tier2_gpu_7877509_univ_ce_blended.json` | unified `ce_universal` + scale-free log-rank CE→file blend (n=95): **0.716 File MRR**, **62.1% File Hit@1**, **89.5% File Hit@10**, **83.2% Function Hit@10**, **0.639 Function MRR**, **47.4% Function All@10**, **0.1159 Brier** |
| `research/listwise_7877945_n370_snapshot.json` | Stage-4 listwise call-graph cluster reranker snapshot on fresh-2026 (`Qwen/Qwen3-Coder-30B-A3B-Instruct`, n=370/580): **Function Hit@1 45.7% → 58.1% (+12.4 pts, p < 0.0005, 66 wins / 20 losses)**, **MRR 0.552 → 0.640 (+8.8 pts)** |

Each `*` stands for `_file_lite_test.json` and `_function_lite_test.json`.

## Test-set evaluations

[test-evals.log](test-evals.log) lists every evaluation on a held-out test set, with the reason it was run and what was decided from it: 92 on SWE-bench Lite, 8 on the unseen-project set, 5 on SWE-bench Multilingual, 4 on SWE-PolyBench and 2 on the sealed holdout as of 2026-11-02. New evaluations append a line.

Thirteen files in this folder (`random`, `oracle`, the `bm25-*`, `dense-notests` and `hybrid-notests` rows) were written before provenance was recorded. They are kept, and each was run again on 2026-10-13 into `provenance/` with a provenance block; the README check reads the re-run where one exists.

- The nine lexical and sanity rows reproduce exactly, ranking for ranking.
- The four dense and hybrid rows reproduce every recall, hit and all@k figure, and every number the README prints. Their MRR differs in the fourth decimal (at most 0.0006) and 24 to 35 issues per file have near-tied items in a different order. Two runs today are identical to each other, so this is not run-to-run noise. The likely cause, not confirmed, is that the stored files predate the change that routed query vectors through the embedding cache ([ADR 0008](../docs/decisions/0008-embedding-store-corruption.md)).

## Not here

Training logs, feature caches and reranker training sets stay local: they are large (2.6 GB) and rebuildable with the commands in the README. Results are never overwritten; a superseded number keeps its file and is marked as superseded where it is cited.
