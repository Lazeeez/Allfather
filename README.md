# Allfather

[![Parity](https://github.com/Lazeeez/Allfather/actions/workflows/parity.yml/badge.svg)](https://github.com/Lazeeez/Allfather/actions/workflows/parity.yml)
[![Live accuracy](https://github.com/Lazeeez/Allfather/actions/workflows/live.yml/badge.svg)](https://github.com/Lazeeez/Allfather/actions/workflows/live.yml)
[![PyPI](https://img.shields.io/pypi/v/allfather.svg)](https://pypi.org/project/allfather/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Website](https://img.shields.io/badge/try_it-allfather.dev-d9a93a.svg)](https://allfather.dev/)

**Paste a bug report and Allfather finds the code that has to change.** It ranks every function in a repository against the report, using keyword search, code embeddings and learned rankers. Try it on any GitHub repository at [allfather.dev](https://allfather.dev/), or run it on your own machine.

## Try it

With [uv](https://docs.astral.sh/uv/) installed, run this inside a repository:

```bash
uvx allfather locate "redirect drops Authorization header on retry" --path .
```

You get the ten most likely functions, the reason for each, and how sure Allfather is. Nothing leaves your machine.

| I want to | Do this |
|---|---|
| Search without installing anything | Open [allfather.dev](https://allfather.dev/), or replace `github.com` with `allfather.dev` in a repository, issue or pull request URL |
| Give Claude Code, Cursor, VS Code, Codex or Windsurf ten search tools (MCP) | `uvx allfather init --rules` |
| Search code with filters and regular expressions | `uvx allfather query "lang:py calls:rebuild_auth -path:tests" --path .` |
| Comment on new issues and pull requests | [Add the GitHub Action](#github-action) |

The [getting started guide](docs/getting-started.md) walks through six everyday tasks with sample output. The [CLI and MCP reference](docs/local-cli-and-mcp.md) covers every command.

## Headline results

*Function hit@10* is the share of bugs where a function the maintainers' own fix changed is among Allfather's first ten.

| Test | Bugs | Function hit@10 |
|---|---|---|
| Bugs reported from August to November 2026, 74 projects, six languages, with the GPU reranker | 580 | **77.6%** |
| The same bugs, in the browser only | 580 | 74.8% |
| Sealed holdout from projects outside its training data, scored once | 311 | **79.7%** |
| SWE-bench Lite, with the full GPU pipeline | 291 | 79.4% |

How that compares, on the same 580 bugs:

- **It is level with the best published retriever I tested.** SweRankEmbed-Large reaches 76.9%, and the difference is within the margin of error.
- **It is ahead of asking a large model once.** gpt-6-astra reaches 52.6% and Gemini 3.8 Flash 51.6%.
- **A strong coding agent still finds more.** On the 198 bugs where agents ran, gpt-6-astra in Codex reaches 86.4% and Allfather in the browser 76.3%.

A nightly job also scores Allfather on bugs that popular projects fixed that week. The [running result](docs/benchmarks.md#live-on-bugs-fixed-this-week) is updated automatically.

Every result, with intervals and what it does not show, is in [benchmarks](docs/benchmarks.md). A check in CI compares those numbers with the result files.

## How it works

1. **Split.** Tree-sitter cuts the repository into functions, methods and classes.
2. **Find.** Keyword search that understands identifiers and an embedding model each propose candidates.
3. **Rank.** A trained ranker weighs dozens of signals, such as names in the report, stack traces and Git history.
4. **Re-read.** A fine-tuned language model reads the report next to the best candidates and reorders them. This step needs a GPU. On the website it is off until you switch it on, because it sends the report and the top 50 functions to a server.

Python, JavaScript, TypeScript, Go, Java and Rust have full support. More than 45 other languages use a simpler parser, and accuracy has been measured for only five of them. See [architecture](docs/architecture.md) for diagrams, speed and the code layout.

## Known limits

- **It finds one changed function more often than all of them.** On the holdout, every changed function was in the top ten for 47.3% of bugs.
- **The first result is often not the answer.** It is right for 51.4% of holdout bugs, so read the list and not only the top line.
- **SWE-bench Lite may flatter it.** One embedding model was trained on data that includes SWE-bench. The holdout avoids that.
- **It locates code. It does not write the fix.**

## GitHub Action

On a new issue, the action comments with the functions most likely to need the fix. On a pull request, it lists callers that may be affected, files that usually change together, and tests to run. It uses no paid model. Add `.github/workflows/allfather.yml`:

```yaml
name: allfather
on:
  issues:
    types: [opened]
  pull_request:
    types: [opened, synchronize]
permissions:
  contents: read
  issues: write
  pull-requests: write
jobs:
  localize:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: Lazeeez/Allfather@v0.2.0
```

The action gets a token that can write to your issues and pull requests, so pin it to a release instead of `@main`. A tag can be moved; for a stricter pin use the commit behind v0.2.0, `441a70ed91f464df67048ef00f403675bc0cb2ac`.

It ranks the repository at the default branch's latest commit with the website's ranker (all six languages, no GPU), comments the top five functions and their files with links, and links to the same search on allfather.dev. A rerun edits its comment. `top` sets how many functions to list. This repository runs it on its own issues.

## Documentation

| Read this | For |
|---|---|
| [Getting started](docs/getting-started.md) | Installing, six recipes and common questions |
| [CLI and MCP reference](docs/local-cli-and-mcp.md) | Every command, filter, tool and optional extra |
| [Benchmarks](docs/benchmarks.md) | Every result and comparison |
| [Methodology](docs/methodology.md) | How the tests are built, and how to rerun them |
| [Architecture](docs/architecture.md) | Design, speed, languages and code layout |
| [Roadmap](docs/roadmap.md) | What is done and what comes next |
| [Everything else](docs/README.md) | Deployment, editor plugins, 38 decision records and research notes |

## Contributing

Bug reports and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) has the setup and the checks to run.

## License

The code is [MIT](LICENSE). Some models it can use are not:

- **`jina-code-embeddings-0.5b` is CC-BY-NC-4.0, which does not allow commercial use.** The `dense` extra and the research GPU cascade use it, including the SWE-bench Lite, holdout and Tier-2 results. The website, the GitHub Action and the default local install do not. Its training data also includes SWE-bench ([ADR 0013](docs/decisions/0013-sealed-holdout.md)), so the Lite numbers may be optimistic.
- **The two research reranker adapters are private for now**, so `make adapters` needs access. `make reranker` trains them from scratch instead.

Every model and dataset licence is listed in [data/LICENSES.md](data/LICENSES.md).
