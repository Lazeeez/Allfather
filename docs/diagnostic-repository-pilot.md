# Natural-issue diagnostic collection

The second research slice collects auditable observations from pinned Git objects and runs
explicit Python probes in local Docker. It does not train a selector, establish root causes,
or reproduce complete applications. Production browser search is unchanged.

## Run locally

From the repository root, using the existing environment:

```powershell
.venv/Scripts/python.exe scripts/diagnostic_repositories.py run --out runs/natural-source-01 --plan-only
.venv/Scripts/python.exe scripts/diagnostic_repositories.py run --out runs/natural-source-01
```

Source collection needs Git and the cached mirrors under `.cache/repos`; missing objects are
reported, never fetched automatically. It reads committed blobs directly, without checking out
files, applying filters, running hooks or executing repository code on the host.

To include the registered probe, start local Docker and use an already cached Python image:

```powershell
.venv/Scripts/python.exe scripts/diagnostic_repositories.py run --out runs/natural-probes-01 --execute-probes --image python:3.12-slim
```

The runner never starts Docker or pulls an image. If the image is absent, prepare it separately.
Only local socket contexts are accepted. The tag is resolved to an immutable image ID before
freezing the run. No GPU, API key, Modal invocation or cloud account is needed. Docker Desktop
itself can retain background CPU/RAM usage after the experiment. PACE execution is not yet
implemented here; do not assume this Docker runner is supported on compute nodes.

Each run writes `observations.execution.json`, `observations.jsonl` and `summary.json`.
The execution manifest binds the case order, input/source hashes, runtime, cache location and
container identity. Resume skips already recorded cases, including failures. Changed inputs or
code, enabling probes, or retrying a failure requires a new output directory. `--plan-only`
does not collect observations; with `--execute-probes`, it still performs Docker/image preflight.

## Cases and information boundary

`data/research/diagnostic-natural-v1.json` contains six issue/PR rows across Hermes Agent,
Immich and RAGFlow. Selection orders Python projects by SHA256(seed:lowercase repository),
then issue rows by SHA256(seed:row ID), using seed 37, three projects and two issues each.
All rows for a selected underlying issue are retained. Gold files/functions and saved model
outcomes are not used by selection or collection.

To produce a separate manifest with the same recipe:

```powershell
.venv/Scripts/python.exe scripts/diagnostic_repositories.py prepare --out runs/natural-manifest.json
```

Selection uses the existing `data/fresh/gold.jsonl` as its source, but exports only public case
fields and probe declarations. These issues were previously inspected, so they remain
**exploratory**. Stored report completeness and initial-report timestamps are not independently
verified. Some reports already suggest the cause. Selection is reproducible, not representative
or a sealed evaluation split; project separation for training/testing has not been assigned.

Source actions resolve paths mentioned in reports and add common dependency manifests, up to
six files per case. Each excerpt is bounded to the first 100 lines/8,000 characters and includes
the complete blob hash and truncation flag. This can miss the relevant lines in a long file.
It is an initial observation pool, not a learned retrieval or action-generation method.

The probe registry is explicit and manually authored. RAGFlow issue 18621 (row
`infiniflow/ragflow#18649`) names `rag/app/manual.py` and the suspected suffix expression.
The registered probe parses that file's AST and evaluates matching literal regexes on lowercase
`.doc`, `.docx` and `.pdf` names, without importing RAGFlow. It does not reproduce the full call's
flags/context, parser dispatch, document ingestion, or a repair. No fixed version is consulted.

## Execution boundary

Each probe receives only declared regular files from the pinned commit and its own script.
Git metadata, symlinks, submodules, host credentials and other repository files are not mounted.
The source manifest records that this is an **explicit selected-file snapshot**, not a complete
checkout. Files are limited to 2 MB each and 64 MB total; ambiguous/unsafe paths are rejected.

The container runs as UID 65534 with network disabled, a read-only root and source mounts,
all capabilities dropped, no privilege escalation, one CPU, 512 MiB memory, 64 processes and
a 64 MiB temporary filesystem. Default execution is capped at 20 seconds and 16 KiB of output.
Git clients and Docker cleanup have separate time bounds; setup and cleanup can make total
wall time exceed the probe execution cap. This is defense in depth, not a guarantee against
container/kernel vulnerabilities. Use reviewed probe scripts and a trusted local image.

Output must contain a JSON object with an `observation` field. Timeout, nonzero exit, overflow,
invalid output and cleanup failure remain explicit statuses. A uniquely named container is
force-removed after each attempt, including when the client is interrupted. Cleanup failure
is recorded as failure rather than successful evidence; external termination of the entire
runner can still bypass cleanup. There is no host-execution fallback.

## Observed pilot and remaining work

The local 2026-12-01 run in `runs/diagnostic-natural-v2` collected all six cases: 21 successful
source reads and one successful Python probe, in about 4.4 seconds total collection time.
At commit `4afa19e7e478ac534d976778082eae22def83a1d`, the probe found the expression at
line 286 accepts `.doc` and `.docx`, and rejects `.pdf`. This confirms the reported condition
only. Repeating the collection command resumed without changing the recorded observations.
Run artifacts are local/ignored; the manifests, probe and runner are versioned.

Separate real-container checks confirmed UID 65534, loopback-only interfaces, read-only source
and root, writable temporary storage, and cleanup after timeout and output overflow. Unit tests
also exercise snapshot identity, path restrictions, public-field selection, bounded capture and
resume/input binding. CI does not require Docker.

Every summary sets `training_eligible` to false. Before generating research training labels:

The separate [component reproduction runner](diagnostic-reproduction.md) now validates the
Immich encoding issue with 36 controls and request/result pairing with 16 forced-schedule
scenarios. It also checks Hermes delegation constructor wiring and RAGFlow manual-parser
dispatch with dependency doubles, 36 controls each, plus Hermes automatic title routing with
28 controls. These are two component behavior reproductions and three narrower wiring checks
across three projects. The remaining dependency-installation case has an offline artifact and
report audit, but its build failure and all full-application behavior remain unreproduced.
No result is a validated training label.

1. Independently review report provenance and construct reproducible failures with negative
   and repaired controls, including required dependencies and fixtures. Count setup failures.
2. Generate competing hypotheses and candidate actions from the declared initial information,
   without relying on patches or reference causes. Check for missing hypotheses.
3. Execute alternative actions under equal total budgets and validate diagnosis/repair outcomes.
   Record all failures and proposal/setup costs before deriving action-value targets.
4. Freeze project-disjoint training/development splits and a fresh, uninspected confirmation set.
   Compare simple information-gain and cost baselines before scaling teacher training on PACE.

These observations alone support neither a learned-policy advantage nor a novelty claim.
