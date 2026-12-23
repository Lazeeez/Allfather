# Methodology

How Allfather is tested, and how to run the tests yourself. The results are in [benchmarks](benchmarks.md).

## Evaluation methodology

- **Ground truth** comes from the gold patch, mapped onto a Tree-sitter parse of each file *as it existed at `base_commit`* (details below).
- **Unseen projects for the website.** The browser's rankers are cross-validated with whole projects as folds, and scored on 30 SWE-rebench projects that appear in no training fold, so the reported numbers are what a visitor's new repository gets.
- **Held-out tuning.** Anything with a knob is tuned off Lite: fusion and expansion on SWE-bench Verified minus Lite (407 issues, `allfather tune`), learned rankers on SWE-bench test minus Lite (1,941 issues, `allfather ltr`, 5-fold CV grouped by query), and the reranker's depth and weights on 250 issues held out from its training (`allfather ce-tune`), with the selection rule written down before looking.
- **How often Lite has been looked at.** I trained or tuned no number here on Lite, but Lite is not untouched: I have scored it 92 times, and [results/test-evals.log](../results/test-evals.log) lists each one with what was decided from it. Most are one run per reported row. The exceptions: I scored the early browser pipeline on Lite at several rerank depths and with two stage-2 models (I chose its settings on dev data and cross-validation, but I looked at Lite each time), and I rejected the distilled reranker on a Lite result, a decision taken on the test set, in the conservative direction. Every later evaluation appends to the log.
- **A sealed holdout for what comes next.** 324 issues created on or after 2025-09-01, after the cascade's models were published, from 189 projects that appear in no training, dev or test data here; 311 of them have a function-level target. Only three final configurations may ever be evaluated on it, each once per level, and `allfather eval` refuses anything else ([ADR 0013](decisions/0013-sealed-holdout.md)). allfather-fast has used its run ([ADR 0032](decisions/0032-freeze-allfather-fast.md)).
- **Written before the results.** The fresh-2026 comparison was fixed in [ADR 0033](decisions/0033-frontier-comparison-protocol.md) before its answer keys were scored, and every later change is a dated amendment written before the results it affects; so were the six-language reranker ([ADR 0034](decisions/0034-gpu-reranker-other-languages.md)), the long-report test ([ADR 0036](decisions/0036-reranker-reads-the-whole-report.md)) and the Long Code Arena entry ([ADR 0035](decisions/0035-long-code-arena.md)). Every run on a test set, fresh-2026 included, is logged in [results/test-evals.log](../results/test-evals.log).
- **No leakage through features.** Git history uses only strict ancestors of the base commit (`git rev-list`). Earlier-issue features only see issues opened at least 30 days before the query. Both boundaries have tests.
- **Reproducibility.** Cached features and trained models carry a fingerprint of the source code that produced them, and a model refuses to load against different feature code. Result files written by `allfather eval` record the git commit, library versions, model hashes and command line; some early files and the derived summaries do not.
- **Significance.** `allfather compare` reports Δ, a 95% paired-bootstrap interval (10k resamples), a two-sided p-value from a paired randomization test (exact McNemar when the outcome is yes or no; Urbano et al., SIGIR 2019) and win/loss counts. Tables of several tests also give Holm-adjusted p-values. A difference that isn't significant is reported as such.
- **Known optimism.** The learned rankers' cross-validation folds are grouped by issue, not by project. Re-run with whole projects as folds, function hit@10 moves from 81.0% to 80.4% (five folds) or 80.5% (one project per fold), not significant, and file level does not move ([results/research/e1_grouped_cv.json](../results/research/e1_grouped_cv.json), ADR 0033's E1). The dense model (jina-code-embeddings-0.5b) lists SWE-bench among its training data, which may flatter Lite and development numbers by an amount not yet measured; the sealed holdout is outside it.
- **Honest latency.** Index construction is timed separately from query latency, and both are reported with p50/p95/p99.
- **Per-repo breakdown** is in every result file, so django (108 of 291 issues) cannot hide a regression elsewhere.

<details>
<summary>Per-repository results, function level: BM25 vs hybrid</summary>

| Repository | Issues | BM25 recall@10 | Hybrid recall@10 | BM25 MRR | Hybrid MRR |
|---|---|---|---|---|---|
| django/django | 108 | 0.59 | 0.67 | 0.37 | 0.45 |
| sympy/sympy | 75 | 0.37 | **0.59** | 0.20 | **0.41** |
| matplotlib/matplotlib | 23 | 0.45 | 0.53 | 0.34 | 0.32 |
| scikit-learn/scikit-learn | 23 | 0.61 | 0.70 | 0.38 | 0.49 |
| pytest-dev/pytest | 16 | 0.30 | **0.56** | 0.13 | 0.20 |
| sphinx-doc/sphinx | 16 | 0.66 | 0.75 | 0.28 | 0.35 |
| astropy/astropy | 6 | 0.67 | 0.71 | 0.45 | 0.62 |
| psf/requests | 6 | 0.83 | 0.83 | 0.48 | 0.47 |
| pylint-dev/pylint | 6 | 0.67 | 0.50 | 0.44 | 0.38 |
| pydata/xarray | 5 | 0.40 | 0.60 | 0.25 | 0.37 |
| mwaskom/seaborn | 4 | 0.75 | 0.75 | 0.21 | 0.21 |
| pallets/flask | 3 | 0.50 | 1.00 | 0.39 | 0.78 |

sympy and pytest were the hard cases for BM25: sympy issues are often written in mathematical notation rather than identifiers, and pytest issues describe the behaviour of a tool whose source shares its vocabulary with its tests. Those are exactly the repos where embeddings helped most. The small repos have too few issues to read much into.
</details>

## How ground truth is built

For each issue the gold patch is parsed hunk by hunk against the file **as it existed at `base_commit`**, never at HEAD, since later history contains the fix itself.

- **Removed or modified lines** map to the innermost enclosing symbol (function, method, or class) from a Tree-sitter parse of the original file.
- **Pure insertions** have no original line, so they are attributed by indentation. The owner is the innermost symbol adjacent to the insertion point whose definition is indented less than the inserted code. Appending a line to a method's body lands in that method, while adding a new method lands in the class.
- **Nested functions** are normalized to their enclosing top-level function or method, which is the unit the index retrieves.
- **Blank and comment-only additions** are ignored.
- Edits outside any symbol (imports, module constants) mark the file as module-level. Those issues count at file level but are skipped at function level.

Of the 300 Lite issues, 275 have a function or method target, 16 more are class-level only (new methods, class attributes), and 9 are module-level only. Every Lite gold patch touches exactly one file.

## Metrics

Per issue, with gold set *G* and ranked list *R*:

- **recall@k**: |top-k(R) ∩ G| / |G|
- **hit@k**: at least one gold item in top-k
- **all@k**: every gold item in top-k, which is what a downstream editing agent actually needs
- **MRR**: reciprocal rank of the first gold item

## Reproduce the results

```bash
uv sync                                          # lexical engine only, no PyTorch
uv sync --extra dense                            # + CUDA PyTorch and the embedding model
make gold                                        # ground truth (committed; rebuild to verify)
make eval RETRIEVER=hybrid-notests LEVEL=function
uv run allfather gold --dataset full                  # training ground truth (2,294 issues)
uv run allfather ltr                                  # LambdaMART models (committed in models/)
make adapters                                    # the two reranker adapters from Hugging Face, checksum-verified (private for now: needs a login)
make reranker                                    # or train them: two adapters and the ensemble weights
make eval RETRIEVER=ltr-ce-notests LEVEL=function
uv run allfather compare results/bm25-code_function_lite_test.json \
                    results/bm25-code-notests_function_lite_test.json
uv run allfather search psf/requests "redirect drops the authorization header" --no-tests
make test

# the website's rankers (SWE-bench + 150 SWE-rebench projects; ground truth committed)
uv run python scripts/sample_rebench.py         # the fixed project sample (committed)
uv run allfather gold --dataset rebench --split train
uv run python scripts/browser_ltr.py            # trains, cross-validates, exports web/src/assets/

# fresh-2026 (ADR 0033): run records are committed, so the analysis and the paper rebuild offline
uv run python scripts/fresh_analysis.py --set fresh-full --reference website-gpu --also-reference website
uv run python scripts/paper_tables.py           # every table, figure and number in docs/paper/
uv run python scripts/frontier.py run --set fresh-full-agents --system codex-agent   # rerun one system
```

The first evaluation clones 12 blobless mirrors (about 400 MB) and fetches the source blobs for every needed commit in one request per repository. Later runs are offline.

Retrievers: `random`, `oracle`, `bm25-naive`, `bm25-code`, `bm25-code-notests`, `bm25-code-notests-graph`, and with the `dense` extra `dense-notests`, `hybrid-notests`, `ltr-notests`, `ltr-ce-notests` and `ltr-ce-distilled-notests` (a single distilled reranker; tried, not adopted). The first dense run embeds about 185k units (about 15 minutes on a laptop GPU). Later runs reuse `.cache/embeddings`.

## Adding a retriever

Implement `retrieve(query, level, k) -> list[str]`, returning file paths for `level="file"` or `path::Qualified.name` ids for `level="function"`, and register it in `RETRIEVERS`. Optionally implement `warmup`, `prepare` and `close` (the `Indexing` protocol) so index construction is timed apart from queries.
