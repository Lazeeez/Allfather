# Benchmarks

Every result I report for Allfather, with the size of the test, the uncertainty and what it does not show. For how the tests are built, see [methodology](methodology.md). For speed and cost of the engine, see [architecture](architecture.md#performance).

`scripts/check_readme.py` compares the numbers on this page with the result files on every push.

**Contents:** [Recent bugs, six languages](#on-recent-bugs-in-six-languages-fresh-2026) · [SWE-bench Lite](#on-swe-bench-lite) · [Sealed holdout](#on-bugs-filed-after-its-models-in-projects-it-never-saw) · [Published systems](#next-to-published-systems) · [Cost](#what-it-costs) · [Browser](#in-the-browser-on-projects-it-never-saw) · [GPU reranker](#the-websites-gpu-reranker) · [Live](#live-on-bugs-fixed-this-week) · [Other languages](#in-the-browser-in-other-languages) · [Long Code Arena](#on-a-public-leaderboard-long-code-arena) · [Every retriever](#every-retriever) · [Each step](#what-each-step-bought)

## On recent bugs in six languages (fresh-2026)

I built **fresh-2026** to test Allfather on bugs newer than the models it is compared with: 580 bugs from 74 popular projects in Python, JavaScript, TypeScript, Go, Java and Rust, every one reported between 1 August and 2 November 2026. Of 9,270 candidate issues, 4,072 qualified; I drew up to 100 per language with at most 12 per project, excluded issues and fixes written by bots or AI agents, and sealed the answer keys by hash before anything ran on them. The comparison was written down in advance ([ADR 0033](decisions/0033-frontier-comparison-protocol.md)). Each system gets the full bug report and returns ten functions; agents get a read-only checkout and tools to list, search and read files, with web access off, on a stratified 198-bug subset.

Every answer is matched against the complete list of declarations in that bug's code snapshot, the same way for every system, without consulting the answer key; a name that matches more than one declaration earns no credit ([scoring and evidence](research-status.md)). Function hit@10, strict matching:

| System | All 580 bugs | 198-bug agent subset |
|---|---|---|
| **Allfather + GPU reranker** | **77.6%** | 75.8% |
| **Allfather, browser only** | 74.8% | 76.3% |
| SweRankEmbed-Large | 76.9% | 75.8% |
| SweRankEmbed-Small | 70.0% | 65.2% |
| gpt-6-astra agent (Codex) | | 86.4% |
| gpt-6-luna agent (Codex) | | 75.3% |
| Qwen3-Coder-Next agent | | 59.6% |
| gpt-oss-120b agent | | 49.5% |
| gpt-6-astra, one call | 52.6% | 57.1% |
| Gemini 3.8 Flash, one call | 51.6% | 51.5% |
| gpt-6-luna, one call | 38.1% | 39.4% |
| Qwen3-Coder-Next, one call | 35.3% | 39.4% |
| gpt-oss-120b, one call | 23.8% | 27.8% |

On all 580 bugs, Allfather with the GPU reranker and SweRankEmbed-Large finish within a point of each other: +0.7 points for Allfather, with a project-bootstrap interval of −2.7 to +4.0, so neither is ahead. The GPU reranker adds 2.8 points over the browser alone on the full set (interval +0.4 to +5.3). The paid agent's lead over the browser pipeline is 10.1 points on the subset (interval +4.4 to +15.9).

What I tried to push accuracy further, each tested on development projects with a rule fixed before it ran:

- **Choosing the next step per bug.** On a 47-bug pilot I ran six actions on every bug (wider candidate pools, deeper reranking, both) to see whether picking one per bug would help. Reranking the top 50 every time already found everything the best choice would have, so the site keeps that.
- **What the reranker reads.** Reading the start and end of long reports and long functions, instead of their beginnings, helped one bug on the projects it was designed on and lost one on the validation projects.
- **Building the candidate list differently.** Full-report BM25, field fusion and following names the report mentions added no coverage on more than one project.
- **A reranker for long reports** ([ADR 0036](decisions/0036-reranker-reads-the-whole-report.md)): retrained on 2,048-token reports, it gained 1.3 points on long reports, short of the 2-point bar I set, so the site keeps the original.

Next: human-reviewed answer keys. Two reviewers read each bug report, then the maintainers' fix, and mark which edits are the behavior change, which are supporting work and which are incidental; the first set covers 95 bugs from 50 projects. The design, tools and every result file are in [docs/research-status.md](research-status.md) and [results/research/](../results/research/).

## On SWE-bench Lite

SWE-bench Lite test, 300 issues across 12 repositories, each searched at its own `base_commit`, out of 399 to 30,836 candidate functions per snapshot (about 10,900 on average). Nothing was trained or tuned on these issues, but the rankers trained on other issues from the same 12 projects and Lite guided development, so the sealed holdout below is the clean test. File-level rows score all 300; function-level rows score 291, the 300 minus the 9 whose fix touches only module-level code and so has no function or class to find.

| Final system (`ltr-ce-notests`) | hit@1 | hit@5 | hit@10 | recall@10 | MRR |
|---|---|---|---|---|---|
| **File that must change** (300 issues) | 69.0% | **89.3%** | **93.0%** | 0.930 [0.90, 0.96] | 0.783 |
| **Function that must change** (291 issues) | 45.0% | 73.9% | **79.4%** | 0.772 [0.72, 0.82] | 0.560 |

*hit@k*: at least one location the maintainers' fix touched is in the top k. Brackets are 95% bootstrap intervals.

For reference, plain BM25 started this project at 32.6% function hit@10 (recall@10 0.308, against 0.772 now).

## On bugs filed after its models, in projects it never saw

The question Lite cannot answer: does it hold up on bugs its models could not have seen, in unfamiliar projects? I built a sealed holdout for that before evaluating anything on it: issues created on or after 2025-09-01, after every pretrained model in the cascade was published (Allfather's own rankers and adapters were trained later, on other projects), from 184 projects that appear nowhere in training, tuning or testing ([ADR 0013](decisions/0013-sealed-holdout.md)). I froze allfather-fast, hashed every model and declared every metric in advance, and then scored it once ([ADR 0032](decisions/0032-freeze-allfather-fast.md)). The frozen configuration uses the rankers trained on more data ([ADR 0019](decisions/0019-more-ranker-training-data.md)), so its Lite row is scored again here.

| Frozen allfather-fast | Bugs | hit@1 | hit@5 | hit@10 | all@10 | MRR |
|---|---|---|---|---|---|---|
| **Holdout, function** | 311 | 51.4% | 71.1% | **79.7%** [74.9, 83.9] | 47.3% | 0.602 |
| **Holdout, file** | 321 | 67.0% | **90.3%** | 94.7% [92.2, 96.9] | 81.0% | 0.771 |
| Lite, function | 291 | 43.3% | 72.2% | 78.4% [73.5, 82.8] | 73.5% | 0.543 |
| Lite, file | 300 | 68.3% | 88.7% | 93.0% [90.0, 95.7] | 93.0% | 0.777 |

It finds one of the changed functions as often on the holdout as on Lite. Finding all of them is harder there: its fixes change 3.0 functions on average against 1.2 on Lite, so all@10 falls from 73.5% to 47.3%. The two sets differ in projects, fix size and date, so this is a description, not a controlled comparison. Every declared metric with its interval is in [results/frozen/report.json](../results/frozen/report.json).

## Next to published systems

Scored the way LocAgent and SweRank score themselves: 274 Lite issues, and an issue counts only when every location its fix changed is in the top k (Acc@k, in %).

| System | Models | Source | File Acc@1 | File Acc@5 | Function Acc@5 | Function Acc@10 |
|---|---|---|---|---|---|---|
| OpenHands | Claude 3.5 | reported | 76.28 | 90.15 | 68.25 | 70.07 |
| LocAgent | Claude 3.5 | reported | 77.74 | 94.16 | 73.36 | 77.37 |
| SweRank | 7B retriever, 32B reranker | reported | 83.21 | 95.99 | 81.39 | 88.69 |
| Allfather (`ltr-ce-notests`) | 0.5B retriever, 0.6B reranker | scored here | 68.98 | 90.51 | 70.80 | 76.28 |

Allfather is level with the best agent of the LocAgent paper at function level and behind SweRank, with models an order of magnitude smaller; it is behind both at file level. The other rows are copied from the papers' tables and have not been re-run here. Sources, every other row, intervals, costs and what this means for the plan are in [docs/comparison.md](comparison.md); the rules were fixed beforehand in [ADR 0014](decisions/0014-comparison-protocols.md).

## What it costs

The full cascade takes 0.44 seconds per issue on an NVIDIA L40S (median 0.40), and the reranker is the largest stage. At a public rental price for that GPU that is about $0.0002 per issue, against $0.011 to $0.015 for SweRank's rerankers and $0.46 to $0.79 for agents running Claude 3.5, as their papers report them. On the laptop's 6 GB GPU (RTX 4050) the same cascade takes 8.8 seconds per issue, median 3.5 seconds, and the reranker is 96% of that; priced the same way, that is about $0.0025 per issue. The stage-by-stage table, the assumptions behind the dollar figure and the chart are in [docs/cost.md](cost.md).

![Function Acc@10 against cost per issue on SWE-bench Lite](img/cost-accuracy.svg)

## In the browser, on projects it never saw

The website runs a lighter pipeline in the browser (no git history) with rankers trained on 7,843 issues from 192 projects: 5,115 Python issues from 131 projects, and 2,728 from 61 projects in JavaScript, TypeScript, Go, Java and Rust ([ADR 0025](decisions/0025-more-languages.md)). It is scored on 30 projects kept out of training entirely, the situation of every repository a visitor pastes: 747 bugs, the 785 sampled minus the 38 with no function or class target ([ADR 0011](decisions/0011-website-at-scale.md)):

| In-browser stage | hit@1 | hit@10 | MRR |
|---|---|---|---|
| keyword search only | 32.9% | 66.0% | 0.435 |
| instant learned ranking | 44.2% | 74.7% | 0.542 |
| + static-embedding semantic index | 43.9% | **76.6%** | 0.544 |
| + MiniLM rerank of the top 20 | 44.0% | 76.4% | **0.549** |
| **file ranker** (the file that must change) | 68.0% | **94.2%** | 0.774 |

Against the Python-only ranker these replace (77.2% function hit@10 after either stage, 94.4% for files), adding five languages and the Rust rule of [ADR 0027](decisions/0027-rust-test-modules.md) moved Python by under a point (76.6% and 76.4%, 94.2%); that ranker's per-issue results were not kept, so the change is not tested for significance. On SWE-bench Lite (291 issues) the browser pipeline reaches 69.1% function hit@10 against the GPU pipeline's 79.4%.

## The website's GPU reranker

The site can send the bug report and its top 50 functions to a GPU server (Modal), where a fine-tuned reranker scores them, and blend the scores into the browser's order. The first version, two LoRA adapters on Qwen3-Reranker-0.6B trained on Python, served Python repositories only. I measured it before building it, out of fold on 3,174 bugs from 119 projects the reranker never trained on ([ADR 0021](decisions/0021-website-server-reranker.md)): function hit@10 79.3% → 81.9% (+2.6 points, 95% interval [1.8, 3.4], p < 0.001) and hit@1 44.3% → 50.0%. With it, the browser's own language model adds nothing measurable (hit@10 81.9% with it, 81.7% without, p = 0.32), so the site skips that 50 MB download whenever the GPU answers ([ADR 0026](decisions/0026-skip-browser-language-model.md)). Scored once on held-out data with the site's final configuration: function hit@10 67.0% → 73.5% on Lite (+6.5 points, 95% interval [3.4, 10.0], p < 0.001) and 76.6% → 79.3% on the 30 unseen projects (+2.7, [1.1, 4.3], p = 0.002).

Since November 2026 the server runs one LoRA adapter trained on bugs from all six languages, chosen from three candidates by a rule fixed in advance ([ADR 0034](decisions/0034-gpu-reranker-other-languages.md)). Cross-validated with whole projects held out, it lifts function hit@10 in every language: Python 79.3% → 83.6%, Go 68.9% → 73.3%, Java 62.9% → 70.1%, JavaScript 68.3% → 72.8%, TypeScript 56.3% → 61.3% and Rust 73.3% → 83.3%. Its scores are blended with weight 1 in Python and 2 elsewhere. The browser skips its own language model when the GPU answers only for Python, the one language where I have tested that it costs nothing (hit@10 +0.1 points, 95% interval [−0.3, 0.5], p = 0.77); in the other five the GPU re-reads the language model's order, as in the configuration I evaluated. The reranker is off until a visitor switches it on, because it sends the bug report and the top 50 functions off the device; the search page offers it next to the results, more firmly when its own confidence is low.

The reranker reads at most 512 tokens of a report, and most fresh-2026 reports are longer. I tested two fixes on the training bugs against a rule fixed in advance ([ADR 0036](decisions/0036-reranker-reads-the-whole-report.md)): the same adapter reading 2,048 tokens gained 0.6 points of function hit@10 on reports over 2,000 characters (not significant), and an adapter retrained on 2,048 tokens gained 1.3 points (p = 0.015). The rule asked for 2 points, so the site keeps the current adapter; reading more of a report helps, but by less than its cost in a new release.

## Live, on bugs fixed this week

A nightly job collects bugs that popular projects in all six languages fixed in the past week, runs the website's pipeline at the commit before each fix, and scores where the changed function ranked ([ADR 0023](decisions/0023-live-accuracy.md), [results/live/](../results/live/)). The first night, 2026-10-15, with the Python-only ranker: 80 bugs from 13 projects, function hit@10 66.3% [56.3, 76.3], file hit@10 90.0%. Since 2026-10-16 it also covers JavaScript, TypeScript, Go, Java and Rust projects and reports each language. The site's live page shows the last 30 days.

<!-- live:start (generated by scripts/live_readme.py) -->
Bugs fixed from 2026-10-08 to 2026-12-27, with 95% bootstrap intervals in brackets:

| Bugs | Count | Projects | Function hit@10 | File hit@10 |
|---|---|---|---|---|
| All bugs so far | 2,050 | 47 | 71.2% [69.2, 73.1] | 89.2% [87.8, 90.5] |
| Projects the rankers never trained on | 1,127 | 29 | 72.8% [70.1, 75.3] | 88.2% [86.3, 90.1] |
| Projects the rankers trained on | 923 | 18 | 69.3% [66.4, 72.3] | 90.4% [88.4, 92.2] |
| Last 30 days | 726 | 40 | 73.0% [70.0, 76.2] | 90.5% [88.3, 92.6] |
| Last 30 days, Go | 121 | 3 | 68.6% [60.3, 76.9] | 81.8% [74.4, 88.4] |
| Last 30 days, Java | 41 | 4 | 87.8% [78.0, 97.6] | 95.1% [87.8, 100.0] |
| Last 30 days, JavaScript | 46 | 4 | 76.1% [63.0, 87.0] | 89.1% [80.4, 97.8] |
| Last 30 days, Python | 443 | 23 | 74.3% [70.2, 78.3] | 93.9% [91.6, 96.2] |
| Last 30 days, Rust | 16 | 4 | 87.5% [68.8, 100.0] | 100.0% [100.0, 100.0] |
| Last 30 days, TypeScript | 59 | 6 | 55.9% [44.1, 67.8] | 78.0% [67.8, 88.1] |
<!-- live:end -->

Languages with few recent bugs have wide intervals, so compare them with care.

## In the browser, in other languages

The same rankers on bugs in other languages, from two public test sets and projects they never trained on, against ranking by keywords and meaning alone (function hit@10). The sets were rescored after label and cache fixes, each run logged and nothing decided from them. p is an exact paired test per row; the last column adjusts it for the eight rows with Holm's method, after which only the PolyBench gains are significant:

| Language | Test set | Bugs | Allfather | Keywords and meaning | Change | Holm-adjusted p |
|---|---|---|---|---|---|---|
| Go | SWE-bench Multilingual | 37 | 64.9% | 46.0% | +18.9 (p = 0.039) | 0.196 |
| Java | SWE-bench Multilingual | 43 | 81.4% | 67.4% | +14.0 (p = 0.070) | 0.281 |
| JavaScript | SWE-bench Multilingual | 26 | 57.7% | 50.0% | +7.7 (p = 0.625) | 0.625 |
| Rust | SWE-bench Multilingual | 41 | 65.8% | 53.7% | +12.2 (p = 0.180) | 0.375 |
| TypeScript | SWE-bench Multilingual | 14 | 50.0% | 21.4% | +28.6 (p = 0.125) | 0.375 |
| Java | SWE-PolyBench | 125 | 71.2% | 55.2% | +16.0 (p < 0.001) | <0.001 |
| JavaScript | SWE-PolyBench | 115 | 79.1% | 55.6% | +23.5 (p < 0.001) | <0.001 |
| TypeScript | SWE-PolyBench | 100 | 60.0% | 44.0% | +16.0 (p < 0.001) | 0.002 |

## On a public leaderboard: Long Code Arena

JetBrains' Long Code Arena scores bug localization by the set of files a system names: precision, recall and F1, no credit for ranking ([ADR 0035](decisions/0035-long-code-arena.md)). Allfather reads its Python and Java bugs but not Kotlin. I chose how many files to name on 150 training bugs per language (Python: the top file; Java: the top two and their test files), then ran the hand-checked test split once: F1 0.401 on the 100 Python and Java bugs, precision 0.51, recall 0.41. On the leaderboard's F1 that sits between GPT-4o mini (0.416) and Llama 3.1 70B (0.351), though their scores also include Kotlin. The ranking is stronger than the set score suggests: a changed file is first for 60 of the 100 bugs and in the top five for 88. A fixed number of files cannot follow how many files a fix changes, which is where the language models gain; I have not submitted this entry.

## Every retriever

File rows: 300 issues. Function rows: 291 issues (300 minus the 9 that are module-level only).

| Retriever | Level | Recall@1 | Recall@5 | Recall@10 | All@10 | MRR |
|---|---|---|---|---|---|---|
| random | file | 0.003 | 0.013 | 0.017 [0.00, 0.03] | 0.017 | 0.008 |
| bm25-naive | file | 0.340 | 0.617 | 0.693 [0.64, 0.75] | 0.693 | 0.457 |
| bm25-code | file | 0.363 | 0.647 | 0.727 [0.67, 0.78] | 0.727 | 0.487 |
| bm25-code-notests | file | 0.457 | 0.723 | 0.790 [0.74, 0.83] | 0.790 | 0.571 |
| dense-notests | file | 0.483 | 0.800 | 0.873 [0.83, 0.91] | 0.873 | 0.621 |
| hybrid-notests | file | 0.583 | 0.850 | 0.917 [0.88, 0.95] | 0.917 | 0.698 |
| ltr-notests | file | 0.627 | 0.883 | 0.930 [0.90, 0.96] | 0.930 | 0.741 |
| **ltr-ce-notests** | file | **0.690** | **0.893** | **0.930** [0.90, 0.96] | 0.930 | **0.783** |
| bm25-naive | function | 0.141 | 0.249 | 0.308 [0.26, 0.36] | 0.289 | 0.203 |
| bm25-code | function | 0.154 | 0.329 | 0.428 [0.37, 0.49] | 0.406 | 0.247 |
| bm25-code-notests | function | 0.190 | 0.427 | 0.519 [0.46, 0.58] | 0.491 | 0.307 |
| bm25-code-notests-graph | function | 0.194 | 0.427 | 0.523 [0.47, 0.58] | 0.495 | 0.312 |
| dense-notests | function | 0.225 | 0.479 | 0.586 [0.53, 0.64] | 0.564 | 0.365 |
| hybrid-notests | function | 0.269 | 0.569 | 0.642 [0.59, 0.69] | 0.622 | 0.416 |
| ltr-notests | function | 0.344 | 0.643 | 0.729 [0.68, 0.78] | 0.708 | 0.497 |
| **ltr-ce-notests** | function | **0.407** | **0.706** | **0.772** [0.72, 0.82] | 0.746 | **0.560** |

I made every tunable choice on data disjoint from Lite: a dev set (SWE-bench Verified minus Lite) for fusion and expansion, and SWE-bench test minus Lite (1,941 issues) for the learned rankers.

## What each step bought

Paired tests at function level on 291 issues: the 300 minus the 9 whose fix is module-level only.

| Change | ΔRecall@10 | 95% CI | p | Wins / losses |
|---|---|---|---|---|
| naive → code-aware tokenizer | **+0.121** | [+0.076, +0.166] | <0.001 | 50 / 11 |
| + exclude test files | **+0.091** | [+0.058, +0.126] | <0.001 | 32 / 2 |
| + call-graph expansion (dev-tuned) | +0.003 | [+0.000, +0.010] | 1.00 | 1 / 0 |
| BM25 → dense embeddings alone | +0.066 | [+0.002, +0.129] | 0.042 | 63 / 43 |
| dense → hybrid (dev-tuned fusion) | **+0.057** | [+0.019, +0.096] | 0.003 | 30 / 11 |
| **BM25 → hybrid, overall** | **+0.123** | [+0.070, +0.174] | <0.001 | 57 / 17 |
| hybrid → learning to rank (LambdaMART) | **+0.087** | [+0.049, +0.128] | <0.001 | 36 / 9 |
| LTR → + fine-tuned cross-encoder (ensemble of 2) | **+0.043** | [+0.013, +0.074] | 0.005 | 24 / 7 |

The cross-encoder's main job is the top of the list: function MRR +0.063 and recall@1 +0.063 (both p < 0.01), file MRR +0.042 and recall@1 +0.063 (p < 0.01).

- **Code-aware tokenization** splits `get_queryset` and `HTTPServerError` into parts and keeps the whole identifier too, so both prose ("query set") and exact mentions match. It helps most at depth. At recall@1 the gain (+0.012) is not significant.
- **Excluding tests** is the largest lexical win at recall@1 (+0.037, p = 0.006); hybrid retrieval, learning to rank and the cross-encoder each add more later. Test methods reuse every identifier in the issue, so they crowd out the source.
- **Call-graph expansion does not pay for itself.** I tuned it on a held-out dev set and confirmed it on test. [ADR 0004](decisions/0004-call-graph-expansion.md) shows why: only 15% of misses are one call away from a top hit, so the ceiling is low. It ships as opt-in.
- **Learning to rank turns many weak signals into one ordering** ([ADR 0006](decisions/0006-learning-to-rank.md)). The candidate pool already held a gold unit for 96.7% of issues, measured on the dev set, so the remaining errors were about order. LambdaMART learns it from 52 features: retrieval scores, the issue title and code spans scored separately, traceback frames and names mentioned in the issue, file structure, git history from strict ancestors of the base commit (BugLocator-style churn and similar past commits), and fixes of similar earlier issues.
- **A fine-tuned LLM reranker reads the issue and the code together** ([ADR 0007](decisions/0007-fine-tuned-cross-encoder.md)). Zero-shot it added nothing, but after one LoRA epoch on in-domain hard negatives it lifts the top ranks. It runs only on the top 20, with a shared-prefix KV cache so the issue is encoded once per query rather than once per candidate.
- **Hybrid is the big win, because the two retrievers fail differently.** Dense alone is only marginally better than BM25 (p = 0.042), but fusing them beats both. Recall@10 is +12.7 points at file level too, with 42 wins to 4 losses. The largest gains are where issues aren't written in identifiers: sympy recall@10 went from 0.37 to 0.59 and pytest from 0.30 to 0.56 ([ADR 0005](decisions/0005-dense-hybrid-retrieval.md)).

Reproduce any row: `make eval RETRIEVER=bm25-code-notests LEVEL=function`, then `uv run allfather compare results/A.json results/B.json`.
