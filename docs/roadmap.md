# Roadmap

What is done, what is running and what I would try next. The detailed state of the research is in [research status](research-status.md).

| Phase | Scope | State |
|---|---|---|
| 1 | Eval harness: SWE-bench ground truth, metrics, runner | done |
| 2 | Tree-sitter chunker, content-addressed snapshot index | done |
| 3a | BM25, naive vs code-aware tokens, significance testing | done |
| 4 | Call graph + one-hop expansion, dev-tuned | done (negative result, ADR 0004) |
| 3b | Dense code embeddings cached by content hash, hybrid fusion | done (ADR 0005) |
| 6 | Learning to rank (LambdaMART), git history and past-issue features | done (ADR 0006) |
| 7 | Fine-tuned cross-encoder reranking, shared-prefix KV cache | done (ADR 0007) |
| 9 | In-browser rankers trained on 131 projects, static-embedding semantic index | done (ADR 0010, 0011) |
| 10 | The fine-tuned reranker for the website on a GPU server | done (ADR 0021, 0026, 0034): one adapter for all six languages, off by default |
| 11 | Universal language support (Tier-1 Tree-sitter in 6 languages + Tier-2 45+ languages + optional Tier-2 AST + Tier-3 fallback) | done (ADR 0025, ADR 0038); measured in five Tier-2 languages on 95 fix commits (89.5% file and 83.2% function hit@10 in one GPU run, `results/research/tier2_gpu_7877509_univ_ce_blended.json`) |
| 12 | Live accuracy on bugs fixed each week | running (ADR 0023) |
| 13 | fresh-2026: 580 bugs reported August to November 2026, Allfather against SweRank, frontier models and coding agents | scored with inventory-based matching (ADR 0033, 0037); human-reviewed answer keys in progress |
| 14 | A public leaderboard entry: Long Code Arena bug localization, Python and Java | first version scored (F1 0.401), not submitted (ADR 0035) |
| 15 | A GPU reranker that reads the whole report | tested, not adopted (ADR 0036) |
| 16 | Local CLI, 10-tool MCP server, Epzero ANN, trigram search, multi-repo daemon & browser bridge, Git co-change & diff impact, VS Code & Neovim plugins | done (ADR 0038) |
| 17 | Allfather as an optional tool for a coding agent, and whether showing its confidence stops the agent from following a wrong list (ADR 0038, Track A) | first run done, no benefit found: 60 `fresh-full` bugs with Qwen3-Coder-30B, function hit@10 46.7% without the tool, 46.7% with a plain list (95% CI of the difference -11.7 to +11.7 points), 43.3% with confidence (-13.3 to +6.7) and 35.0% with confidence and probes (-25.0 to +1.7). The two confidence versions used 42% and 60% more tokens. The agent called the locator in only 25 or 26 of the 60 runs per version, and its first query, often too short, put a changed function in the top 10 in 40 to 44% of those, so this does not measure the locator on full bug reports |
| 8 | Opt-in Stage-4 listwise call-graph cluster reranker (BYOK / Ollama / vLLM) | shipped (`rank/listwise.py`); paired evaluation on all 580 bugs of the `fresh-full` set with Qwen3-Coder-30B: hit@1 41.7% to 55.3% (+13.6 points, 95% CI 9.8 to 17.4), hit@5 65.5% to 69.3%, MRR 0.516 to 0.614; hit@10 cannot change because it only reorders the top 10 |
| 5 | Persistent on-disk SQLite + compiled snapshot cache, parallel cold indexing, and native OS file watcher (`watchfiles`) | done (ADR 0038) |

What would move the numbers further, in expected order of impact. Each is developed on training data and measured on a new set of bugs sealed before it runs:

1. **Ranking first, not just top 10.** Frontier agents put a changed function first far more often than Allfather does. A model reading Allfather's top 10, an open model on the GPU server or an agent starting from Allfather's shortlist, targets exactly that, and the cascade already reduces each bug to a few candidates.
2. **More of the right candidates.** On reports that name neither a function nor a file, the browser's small static embeddings carry the search; a stronger embedding model on the GPU tier and more training bugs outside Python (Java and TypeScript trail Python by about 10 points) should raise recall before the reranker starts.
3. **Naming the right number of files.** A count chosen from Allfather's own confidence, instead of a fixed one, for set-scored leaderboards such as Long Code Arena.
4. **A bigger reranker base model.** I adopted a 4B LoRA reranker for allfather-max: first place +6 points, top 10 unchanged ([ADR 0020](decisions/0020-odin-max-larger-reranker.md)); the 8B base is next. More epochs, LTR-mined negatives and a two-adapter ensemble were tried earlier and kept ([ADR 0007](decisions/0007-fine-tuned-cross-encoder.md)). Fine-tuning the embedding model was tried and did not help.

Tried recently and not adopted: distilling the two-adapter reranker into one (better on validation, MRR 0.634 vs 0.623, but file hit@1 fell 0.690 → 0.660 on Lite, p = 0.049, so I kept the two adapters), and a learned query projection for the static embeddings (semantic-only MRR 0.287 → 0.220 on held-out projects). The website's *How it works* page lists every result that did and didn't work.
