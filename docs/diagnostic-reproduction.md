# Controlled component reproduction

The third research slice reproduces the Immich config-decoding failure in extracted source
methods, with contrasting inputs, environments and a locally authored candidate repair.
It runs on local CPU in the existing bounded Docker runner. No models, packages or images
are downloaded, and no paid service or PACE job is invoked.

## Run

Start local Docker with `python:3.12-slim` already cached, then run from the repository root:

```powershell
.venv/Scripts/python.exe scripts/diagnostic_reproduce.py --out runs/component-check-01 --plan-only
.venv/Scripts/python.exe scripts/diagnostic_reproduce.py --out runs/component-check-01
```

`--plan-only` resolves the existing image and freezes the execution plan without reading or
executing repository source. Missing Docker/images fail preflight; there is no host fallback.
The run writes `reproductions.execution.json`, `reproductions.jsonl` and `summary.json`.
Resume skips all recorded cases. Changed scripts, registry, source, image or runtime require
a new output directory, as does retrying a recorded failure.

The public six-case manifest remains unchanged. Private reproduction declarations live in
`data/research/diagnostic-reproductions-v1.json`, with a separate script hash and pinned commit.
They are validation controls, not candidate actions supplied to the learned policy. All six
cases remain in the results: one implemented reproduction and five `not_implemented` rows.
The command exits successfully when implemented cases pass; this is not six-case coverage.

## What actually executes

For `immich-app/immich#31075`, the runner materializes only
`machine-learning/immich_ml/models/clip/textual.py` at commit
`762f93798dd012609aa5855e3dbbfc8e49089614`. Inside the container the harness extracts these
methods from `BaseCLIPTextualEncoder`:

- `model_cfg`, `tokenizer_file`, `tokenizer_cfg`, including their `cached_property` decorators.
- Their three path properties, including the original property decorators.

It builds a standalone class from those six methods and supplies their standard-library
dependencies. It does not import the application module or its base class, load models,
invoke tokenizer inference, or start services. Each observation gets a fresh instance so
cached properties cannot conceal changed fixture bytes.

The original methods are unchanged. The candidate repair adds only `encoding="utf-8"` to
the three relevant `Path.open()` calls in an in-memory AST copy. Structural preconditions
reject a changed method set or different call shape. This intervention was authored from
the report and source; it is not an upstream fixed revision or an independently reviewed fix.
Source, extracted-code and fixture hashes accompany the observations.

The harness executes a crossed control matrix:

| Input | Original, ASCII locale | Original, UTF-8 locale | UTF-8 repair, either locale |
|---|---|---|---|
| Valid ASCII JSON | Exact decoded value | Exact decoded value | Exact decoded value |
| Valid non-ASCII UTF-8 JSON | `UnicodeDecodeError` | Exact decoded value | Exact decoded value |
| Malformed ASCII JSON | `JSONDecodeError` | `JSONDecodeError` | `JSONDecodeError` |

Three methods × three fixtures × two locales × two code variants gives **36 checks**.
These are deterministic control cells, not 36 independent bugs or statistical samples.
The non-ASCII fixture contains accented Latin and Japanese characters; it is authored data,
not the user's original tokenizer file.

Four isolated child processes run inside one bounded container. Each disables Python UTF-8
mode with `-X utf8=0`, sets `LC_CTYPE` to `C` or `C.UTF-8` after startup, and records the
actual default file encoding and UTF-8 mode. This avoids mistaking startup UTF-8 behavior
for an ASCII control. See Python's [command-line options](https://docs.python.org/3.12/using/cmdline.html#cmdoption-X)
and [locale API](https://docs.python.org/3.12/library/locale.html#locale.setlocale).
An unavailable locale or unexpected runtime encoding fails validation; it is not counted
as evidence of the reported bug. We deliberately create the ASCII condition, so this run
does not establish whether a default Immich deployment enters that condition.

Each child has a four-second timeout. The existing outer container retains its 20-second
execution cap, 16 KiB output bound, disabled network, read-only mounts and resource limits.
Setup/cleanup add wall time. Only reviewed harness code and pinned source run there.

## Verification and observed result

The host verifier requires every cell exactly once, the declared actual encodings, matching
source/fixture hashes, consistent extracted code and the expected repair scope. It compares
returned values or exact exception classes. An exit code of zero, a generic exception,
suppression of all errors, missing controls or unchanged repair cannot establish success.
This checks the harness's recorded evidence; it is not independent tracing of every operation
or a defense against a deliberately dishonest probe.

The local 2026-12-01 run in `runs/diagnostic-component-v1` matched all 36 checks in about
1.8 seconds including materialization/execution/cleanup. Its coverage is:

| Status | Cases |
|---|---:|
| Component reproduced with controls | 1 |
| Reproduction not implemented | 5 |
| Full application reproduced | 0 |

The encoding intervention removes this component's controlled decoding failure and preserves
the malformed-JSON error. This supports the reported mechanism within the tested boundary.
It does not establish smart-search HTTP behavior, production locale configuration, end-to-end
repair correctness, a unique cause for all similar symptoms, or learned-policy performance.

All summaries remain `training_eligible: false`. Report provenance, original user fixtures,
full application behavior, independent review, competing hypotheses and a fresh confirmation
set remain outstanding. Neither this manually authored repair nor its private control results
should enter the policy's initial state. The next experiment should test whether public
diagnostic actions distinguish encoding failures from other config-loading failures before
training a selector.
