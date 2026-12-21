# Controlled component reproduction

This research slice reproduces Immich's config-decoding and RKNN request/result-pairing
failures in extracted source methods, with contrasting controls and locally authored repairs.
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
cases remain in the results: two implemented reproductions and four `not_implemented` rows.
The command exits successfully when implemented cases pass; this is not six-case coverage.

## Encoding: what actually executes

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

The encoding component matched all 36 checks in the local 2026-12-01 runs. The initial
single-component artifact is `runs/diagnostic-component-v1`; the combined run is described below.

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

## RKNN request/result pairing

For `immich-app/immich#31143`, the runner pins commit
`fa8a191aaa7703f1f1c8d286f7fd6ec3480aebdf` and materializes both
`machine-learning/immich_ml/sessions/rknn/rknnpool.py` and its sibling `__init__.py`.
The harness extracts `RknnPoolExecutor.put`, `RknnPoolExecutor.get` and `RknnSession.run`.
It does not run module initialization, hardware detection, model loading or destructors.
Type annotations are postponed to avoid importing numpy; `ascontiguousarray` is explicitly
an identity shim. A real thread pool with up to two workers returns tagged synthetic results
or a tagged `ValueError`; a separate caller pool executes the extracted session method.

A condition-variable scheduler gates operations at the caller/pool boundary. It forces these
complete operation orders, where `A` and `B` are distinct requests:

| Schedule | Operation order | Original ownership | Candidate repair ownership |
|---|---|---|---|
| Serial | A.put, A.get, B.put, B.get | Preserved | Preserved |
| FIFO | A.put, B.put, A.get, B.get | Preserved | Preserved |
| Reversed | A.put, B.put, B.get, A.get | Swapped | Preserved |
| Mirrored | B.put, A.put, A.get, B.get | Swapped | Preserved |

Each schedule runs with a successful backend and with request A's backend raising a tagged
exception, for both original and repaired code: **16 scenarios**, each checking both callers.
The verifier requires the actual operation trace, complete outcomes, two submissions and no
unconsumed queue entries. A generic crash, lost output, swallowed exception or different
schedule does not establish reproduction. In the adversarial original-code cases, B receives
A's exception while A receives B's successful output; the repaired code returns each to its owner.

The candidate repair is an in-memory AST intervention: `put` returns its submitted future
instead of placing it in the shared result queue, and `run` waits on that specific future.
The same scheduling gates apply to the repaired future's `result()` call. Source preconditions
guard both edits, and source/AST hashes record their scope. This is an executable control,
not an upstream patch, production API migration or reviewed replacement implementation.

The forced schedules demonstrate the possibility of misassociation. They do not estimate its
frequency under a real workload. No RKNN runtime, NPU core, actual tensor or inference model is
used; NPU concurrency safety, throughput and the separately reported `self.num` counter race
are untested. Submissions are deliberately ordered here. The repair's hardware scheduling,
types and public API compatibility require separate work before any production use.

## Combined local result

The 2026-12-01 run in `runs/diagnostic-component-v2` passed all 36 encoding checks and all
16 pairing scenarios in about 2.7 seconds of total collection time. Counts remain separate:
these control cells are not independent natural bugs or statistical samples.

| Status | Cases |
|---|---:|
| Component reproduced with controls | 2 |
| Reproduction not implemented | 4 |
| Full application reproduced | 0 |

Both implemented cases belong to Immich. This is still one project's exploratory evidence,
with no cross-project generalization result. `training_eligible` remains false for all results.
The expanded private registry and source recipe invalidate older run directories for resume;
use a fresh directory for this version.

## Hermes delegation constructor wiring

The next local check covers `NousResearch/hermes-agent#80465`, pinned to
`b7329647a9d7caea531032bd8a9026abbd807594`. It executes the actual extracted
`_build_child_agent` function from `tools/delegate_tool.py` inside the bounded container.
It does not import the full module. A fake `AIAgent` constructor records its keyword arguments;
configuration, tools, prompts, credential-pool resolution, delegation context and lifecycle
hooks use explicit dependency doubles. No provider, API credentials, session database or model
inference is involved. This is reported as `component_wiring_reproduced`, separately from the
two component behavior reproductions above.

The full crossed matrix contains 36 constructor calls:

- Parent fallback: absent, empty or one configured fallback entry.
- Provider override: absent, explicitly the parent's provider or a different provider.
- Model override: absent or an explicit child model.
- Code: original or a locally authored candidate repair.

The original function forwards the parent's configured fallback entry even with an explicit
provider override. Neighboring provider-preference filters are already cleared in that case.
The candidate repair changes exactly one assignment: use no inherited fallback when
`override_provider` is truthy, otherwise retain the original expression. It preserves inherited
fallback for unpinned-provider controls. An explicit model without an explicit provider still
inherits fallback in this candidate; broader model-pinning semantics are not addressed.

The verifier checks the complete matrix, the forwarded provider/model/fallback/filter values,
quiet mode, exactly one constructor call per cell, unchanged parent attributes, source hashes
and original/repaired function AST identities. It rejects a repair that clears fallback for
every child, changes model forwarding or silently drops control cells.

This establishes a configuration-forwarding mechanism only. It does **not** establish that
the real constructor retains that chain, that an API error activates fallback, that the child
silently switches models, or that the candidate repair preserves production behavior. Those
runtime and integration checks remain open. The report already describes the mechanism;
this is exposed exploratory evidence, not a blind diagnostic task or a new research result.

The 2026-12-01 run `runs/diagnostic-component-v3` passed all 36 wiring checks and retained the
36 encoding checks and 16 pairing scenarios in about 3.9 seconds total:

| Status | Cases |
|---|---:|
| Component behavior reproduced with controls | 2 |
| Constructor wiring reproduced with doubles | 1 |
| Reproduction not implemented | 3 |
| Full application reproduced | 0 |

The wiring evidence adds a second project, but does not turn these cases into independent,
validated training labels or a generalization evaluation. `training_eligible` remains false.
The original PACE package and its public teacher inputs are unchanged; this private validation
harness was not supplied to that running teacher job.

## RAGFlow manual-parser dispatch

The local controls now cover `infiniflow/ragflow#18649`, pinned to
`4afa19e7e478ac534d976778082eae22def83a1d`. The harness extracts the complete `chunk`
function and `Docx.__call__` from `rag/app/manual.py`, whose SHA256 is
`b50c51d3b2622f64d13bc8185f7cbb05cb387e3e914f4a401cab09c68d895598`.
It executes those functions in the bounded container, replacing tokenizer helpers and parser
entry points with explicit doubles. `Document` and the PDF parser record arguments and stop
execution at their boundaries. Module initialization, parser base classes, python-docx,
document iteration, OCR, figure processing and model calls do not execute.

The 36-cell matrix crosses original/candidate code with six filenames (`report.doc`,
`report.DOC`, `report.docx`, `report.DOCX`, `report.pdf`, `report.docx.bak`) and three inputs:
a filename with no binary argument, the eight-byte OLE header, and the four-byte ZIP header.
These headers are authored byte-forwarding fixtures, not valid documents.

The original code sends both DOC and DOCX names to the extracted `Docx.__call__`, which
forwards a filename or `BytesIO` to `Document`. The candidate changes exactly one regex
constant in `chunk`, from `\.docx?$` to `\.docx$`. Both DOC case variants then reach the
existing unsupported-format error. DOCX and PDF routing and their supplied arguments remain
unchanged; `.docx.bak` remains unsupported. The verifier requires the full matrix, exact
boundary arguments, expected rejection messages, one or zero parser calls as appropriate,
source hashes and original/changed AST identities. Missing cells, unrelated exceptions,
blanket rejection and changed payloads do not count as passing controls.

This establishes dispatch wiring, not the reported python-docx exception or successful parsing.
The candidate rejects legacy DOC; it does not add conversion or legacy-format support. An OLE
header under a DOCX name still reaches `Document` in both variants. Content sniffing, malformed
document handling, user-facing conversion guidance and integration with valid documents remain
untested. The report already discloses the mechanism, so this is exploratory validation rather
than a blind diagnosis or research contribution.

The run `runs/diagnostic-component-v4` passed all 36 dispatch checks in about 0.95 seconds and
retained all existing encoding, pairing and delegation checks. Total collection time was about
5.2 seconds. The execution manifest, raw results and summary are preserved under
`results/research/diagnostic-component-v4/`.

| Status | Cases |
|---|---:|
| Component behavior reproduced with controls | 2 |
| Component wiring reproduced with doubles | 2 |
| Reproduction not implemented | 2 |
| Full application reproduced | 0 |

The four implemented checks span Immich, Hermes and RAGFlow. Different control cells are not
independent bug samples, and the wiring checks are not equivalent to behavior reproductions.
Hermes title generation and RAGFlow Python 3.13 dependency installation remain unimplemented.
All results remain `training_eligible: false`. The submitted PACE package is unchanged.

## Hermes automatic title-model routing

For case `NousResearch/hermes-agent#83636`, the next harness extracts the complete
`_resolve_auto_route` function and `_FAST_MODEL_TASKS` declaration at commit
`9da6d455c9e1f2bf74bb9f47766ee9fc52e17bfb`. Provider catalog lookup, client resolution,
configuration reads, logging and fallback resolution use explicit doubles. Unexpected
dependency paths fail the run. No full-module import, credentials, network, UI or generation
is involved.

The 28 controls cover both `opencode-zen` and `opencode-go`, title generation and compression,
and three fake fast-model choices: absent, equal to the main model, or different. Four additional
failure-path cells are included in that total: both provider names and both code variants when
title client resolution returns unavailable and a configured fallback succeeds.

The original route requests a fast model for titles and forwards a different nonempty choice
to client resolution. Compression retains the main model. The candidate changes only the
fast-task declaration, removing title generation; the route function AST remains identical.
It preserves the main model for titles and retains compression, runtime credential/API-mode
forwarding, unchanged input configuration and the tested fallback behavior. This candidate
changes the automatic policy; it is not an implemented user-selectable override.

The test supplies fake fast-model values. It does not establish what a real catalog or provider
profile returns, whether a UI choice reaches this function, or what explicit per-task model
overrides do. It cannot establish malformed title output, JSON-schema compliance, model quality,
latency or cost. Keeping the main model may have a latency/cost tradeoff, which is unmeasured.

The local run `runs/diagnostic-component-v5` passed all 28 title-routing controls and retained
all earlier checks in about 5.9 seconds total. Exact run artifacts are preserved under
`results/research/diagnostic-component-v5/`, with Git newline conversion disabled to preserve
their hash bindings. The resulting counts are two component behavior reproductions, three
component wiring checks, one unimplemented reproduction, and zero full-application reproductions.
All remain exploratory and ineligible for training.

## Python 3.13 dependency case: evidence audit, not reproduction

Case `infiniflow/ragflow#18132` links to [issue 18107](https://github.com/infiniflow/ragflow/issues/18107).
Its pinned project requires Python `>=3.13,<3.14` and `editdistance==0.8.1`. The
[release metadata](https://pypi.org/project/editdistance/0.8.1/) inspected on 2026-12-01 declares
Python `>=3.8` and includes a source distribution. The offline audit finds no compatible
non-yanked wheel for standard CPython 3.13 on Windows x86, x86-64 or ARM64. Python 3.12 has
Windows x86/x86-64 wheels, but that interpreter violates this pinned project's requirement.

The report's two screenshots show a failed source build through Poetry/PDM, including
Cythonization and a backend exception. They do not show the decisive compiler diagnostic
or the complete build environment. The license-metadata warning visible in the first image
does not by itself establish the failure cause. Missing wheels can explain taking a source-build
path, but do not establish that the source is incompatible with Python 3.13. The local build
failure has not been reproduced, so this case remains `not_implemented` in the component runner.

The frozen metadata, pinned project file, screenshots, download hashes and audit output are in
`results/research/diagnostic-dependency-audit-v1/`. To reproduce the metadata audit locally:

```powershell
.venv/Scripts/python.exe scripts/diagnostic_dependency_audit.py --metadata results/research/diagnostic-dependency-audit-v1/release.json --out runs/dependency-audit-new
```

The script reads the cached pinned Git snapshot and uses the installed
[packaging tag APIs](https://packaging.pypa.io/en/stable/tags.html), recording their version.
It considers stable ABI and universal wheels as well as exact interpreter tags, excludes
yanked artifacts and incompatible `Requires-Python` values, and never installs or builds code.
It does not model Conda channels, custom indexes, debug/free-threaded Python or historical index
completeness. The PyPI fetch did not download package archives or wheels.

A controlled Windows build with pinned build dependencies, compiler version and complete logs
is still needed to distinguish a missing toolchain from a build-tool or CPython compatibility
failure. Neither downgrading the project interpreter nor changing the dependency pin is a
validated repair here. `build_success` remains null and `root_cause_verified` remains false.
