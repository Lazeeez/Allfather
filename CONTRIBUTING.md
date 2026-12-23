# Contributing to Allfather

Issues, bug reports, and pull requests are very welcome! A bug report is most helpful when it includes the repository you searched, your query, and what you expected to find.

---

## Quick Local Setup (First-Time Contributors)

```bash
# 1. Clone the repository
git clone https://github.com/Lazeeez/Allfather.git
cd Allfather

# 2. Install Python dependencies with uv (https://docs.astral.sh/uv/)
uv sync                                     # core offline engine + tests
uv sync --extra watch --extra epzero        # optional: native watcher + Epzero C++20 HNSW ANN
uv sync --extra languages                   # optional: Tree-sitter AST for C++, C#, Ruby, PHP
uv sync --extra dense                       # optional: PyTorch GPU embeddings & cross-encoder reranker

# 3. Verify your local environment works
uv run allfather doctor --path .

# 4. (Optional) Set up the web UI (Node 24+)
cd web && npm ci && cd ..
```

New to the codebase? Read the [5-Minute Getting Started Guide](docs/getting-started.md) and the full [documentation](docs/README.md).

---

## Common Dev Commands

```bash
# Run a single fast test file while iterating
uv run pytest tests/test_competitive_upgrades.py -q

# Full check suite (matches GitHub Actions CI)
make test                  # full Python test suite
make lint                  # ruff check + format check
make check-readme          # checks the benchmark numbers in README.md and docs/ against results/
make web-check             # TypeScript typecheck, unit tests, and production web build
cd web && npm run e2e      # end-to-end Playwright suite (after npm run build)
```

---

## Rules That Are Not Negotiable

1. **Nothing is tuned on a test set.** Settings are chosen on the dev split or by project-grouped cross-validation. SWE-bench Lite and the 30 unseen projects are for reporting only, and every evaluation on them is appended to [results/test-evals.log](results/test-evals.log).
2. **The holdout is sealed.** `allfather eval --dataset holdout` runs only for the configurations in `data/holdout/allowed.json`, once each. No holdout project may enter a training or dev set. See [ADR 0013](docs/decisions/0013-sealed-holdout.md).
3. **A claim needs a paired bootstrap.** `allfather compare a.json b.json` prints the difference, its 95% interval, the p-value, and wins and losses. A difference that is not significant is reported as not significant.
4. **Results are never overwritten.** A new run writes a new file; result files carry their provenance (commit, library versions, model hashes, command line).
5. **Numbers come from files.** A number in the README or an ADR must be recomputable from a committed result file. A number from another system cites its paper's table, or says it was reproduced here.
6. **Latency names its hardware.**

---

## Style

- One focused change per commit, with a clear message explaining what changed.
- Major design decisions (including negative results) get an ADR in [docs/decisions/](docs/decisions/).
- New code avoids redundant inline comments; clear names and ADRs do the explaining.
- The website's Python and TypeScript engines must agree: `make parity` and `tests/test_site_engine.py` enforce exact parity.

---

## Licences

The code is MIT. Datasets and models keep their own licences, listed in [data/LICENSES.md](data/LICENSES.md). By contributing you agree that your contribution is released under the MIT licence.
