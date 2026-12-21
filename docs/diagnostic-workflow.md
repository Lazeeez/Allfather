# Local investigation and teacher handoff

This branch now has a consumer investigation notebook, public source-context export, a
bounded sequential policy loop and an offline teacher-generation handoff. They are distinct
stages: user notes and teacher suggestions are not verified labels, and the toy policy is
not used to diagnose users' repositories.

## Browser investigation

After a repository finishes loading, select **Add to investigation** on a function result.
Record a check, its observed outcome and whether it supports, contradicts or leaves the
candidate inconclusive. The issue remains editable. Changing the search query does not
replace the investigation's issue or existing notes. Up to 20 candidates are supported.

Notes stay in tab memory by default, including when switching repositories and returning.
**Remember this investigation on this device** explicitly enables localStorage persistence.
Storage failures are reported; export provides a local JSON copy. Clear removes the current
notebook and its saved copy, with an in-product confirmation. Browser data clearing also
removes saved copies. No account, new service or model call is required.

Exported `allfather-investigation-v1` records include repository, reference, content snapshot,
folder scope, issue, candidate locations, selection rank/stage and user notes. They omit source
text and ranking scores. Imports are bounded, schema-validated and accepted only for the same
repository snapshot and scope. Import does not overwrite an existing notebook silently or
automatically enable persistence. Imported text is rendered as text, never executed.
The shared import bound is 2,000,000 UTF-8 bytes, accommodating full multilingual notebooks
and JSON-escaped notes. A known commit snapshot must agree with its source-link reference.

The existing browser loader uses both `commit:<hash>` identities and Git tree/content hashes.
They are not interchangeable. Known commit hashes now pin source links; tree/content identities
are labelled accordingly and their reference-based GitHub links may move. A changed snapshot
gets a separate notebook. Source identity is not proof that the user-recorded outcome occurred.

The notebook never passes notes to ranking, analytics, teacher generation or the GPU endpoint.
The existing search report can still be sent when the user explicitly enables the GPU reranker;
notebook notes are a separate local state. See the updated in-product privacy page.

Initial validation: 110 Vitest tests, the production build, the Chromium regression suite, and the new
notebook workflow/narrow-layout checks in Chromium, Firefox and WebKit. The notebook was also
visually inspected at 390 px width. External GPU mock tests use CI's ordinary preview server;
production CSP intentionally blocks their fake external domain.
The import-bound and commit-reference fixes pass 113 Vitest tests, the production build and
both notebook Chromium workflows; earlier Firefox/WebKit checks were not repeated for these fixes.

## Public source context

The current planner excludes module filenames from symbol matching: a report mentioning
`plugins/provider/__init__.py` must not select every unrelated constructor. It also follows
distinctive report identifiers to their Python name/attribute references, including constants
such as `_FAST_MODEL_TASKS`. After prioritizing quoted code and source locations, it skips
anchors already fully visible in selected windows. Character truncation does not count as
coverage; leading context is shortened when necessary to reach an anchor within 6,000 characters.
An individual source line longer than that bound can still be truncated. No reference labels,
private reproduction controls or execution outcomes enter planning.

The separate local run `runs/diagnostic-context-v5` retains the same six issue texts and commits
as the submitted teacher context, collecting all cases in about 8.6 seconds. Its 33 windows
contain 73,946 displayed characters, versus 42 windows and 85,681 characters before this fix.
These are repeated-window character counts, not unique-source coverage or model token counts.
For the Hermes title case, the old eight windows all targeted constructors; the new context
includes the actual `_FAST_MODEL_TASKS` routing condition. Evidence, manifests and a descriptive
comparison are preserved in `results/research/diagnostic-context-v5/`.

This corrects an observed planning defect, not a measured teacher-quality or latency improvement.
The heuristic can still miss dependencies, truncate functions, and over-prioritize hints in the
report. It has only been inspected on exposed exploratory cases. Job `7450291` continues using
its original frozen inputs; no replacement teacher task or new GPU job has been submitted.

```powershell
.venv/Scripts/python.exe scripts/diagnostic_context.py --out runs/context-new --plan-only
.venv/Scripts/python.exe scripts/diagnostic_context.py --out runs/context-new
.venv/Scripts/python.exe scripts/diagnostic_proposals.py prepare --contexts runs/context-new/contexts.jsonl --out runs/context-new/teacher-tasks.jsonl
```

The source planner inspects up to six report-named/dependency files and proposes at most eight
windows per case. It follows path/line references, Python tracebacks, exact quoted source and
named Python functions/classes before file overviews. Each observation is capped at 60 lines
and 6,000 characters. Snapshot observations now record their starting and ending line.

Planning parses full bounded source files for structure. Its time and bytes read are recorded;
it is not a free oracle or a learned action generator. Execution only reads Git blobs and does
not run repository code. Missing files, invalid syntax and out-of-range references remain
visible. Existing inspected reports may already name a likely cause.

`runs/diagnostic-context-v2` collected all six cases and 42 source windows in about 8.7 seconds
locally on 2026-12-01. It also contains six public teacher tasks. Prompt projection excludes
private labels, reproduction registry/probes and control outcomes, including unknown fields
attached to source observations. Frozen manifests and hashes bind source/input/runtime for
collection; changed recipes require a fresh output directory.

## Sequential investigation

```powershell
.venv/Scripts/python.exe scripts/diagnostic_episode_smoke.py --out runs/episodes-new
```

The loop passes only the current public state to action selection. It removes attempted
actions, measures elapsed time, includes selection overhead and passes remaining time to the
executor. An executor must enforce that timeout; the loop cannot preempt arbitrary callbacks.
Late results and failed execution do not eliminate hypotheses. Unknown categorical outcomes
stop with `needs_new_hypotheses`, preserving beliefs. Automatic hypothesis regeneration is not
implemented. One remaining hypothesis is labelled `single_consistent_hypothesis`, not a
verified diagnosis.

In `runs/diagnostic-episodes-v1`, both policies reached one consistent hypothesis on all six
authored fixtures. Cheapest-first used 2.67 actions on average; information gain used 1.67.
The hypotheses and prediction tables are handwritten and complete. This is a sequential
plumbing check, not a natural-bug result, statistical comparison or novelty claim. Actual
process time is recorded separately from the selection policy's estimated costs.

## Offline teacher generation on PACE

`scripts/diagnostic_teacher.py` accepts a locally staged safetensors chat model. It hashes
weights/tokenizer/config assets, records library versions, uses local-only loading with remote
code disabled, and requires a CUDA GPU for actual generation. It never downloads a model,
calls a provider API or executes generated code. The chosen model must fit one allocated GPU.
The generic launcher expects an explicitly selected local model. The separate manual PACE
pilot below now stages one pinned model on its allocated compute node.

On a configured PACE checkout with its existing environment and staged public tasks/model:

```bash
.venv/bin/python scripts/diagnostic_teacher.py \
  --tasks runs/context-new/teacher-tasks.jsonl \
  --model-dir /PATH/TO/LOCAL/CHAT_MODEL --model-name OWNER/MODEL \
  --out runs/teacher-pilot --plan-only

export TEACHER_TASKS="$PWD/runs/context-new/teacher-tasks.jsonl"
export TEACHER_MODEL_DIR=/PATH/TO/LOCAL/CHAT_MODEL
export TEACHER_MODEL_NAME=OWNER/MODEL
export TEACHER_OUT="$PWD/runs/teacher-pilot"
sbatch --account=YOUR_ACCOUNT --partition=YOUR_GPU_PARTITION \
  --gres=gpu:1 --cpus-per-task=4 --mem=64G --time=01:00:00 \
  cluster/research/diagnostic-teacher.sbatch
```

Add the allocation's required QOS/GPU type; these placeholders are not verified cluster
settings. The plan hashes assets but does not load weights. Actual generation uses the model's
chat template, greedy decoding, at most 12,000 input and 4,096 output tokens by default, and
a 120-second soft generation limit per case. Oversized contexts are recorded rather than
silently truncated. Transformers' [`max_time`](https://huggingface.co/docs/transformers/main/en/main_classes/text_generation)
can finish the current pass after the limit; Slurm provides the job wall-time bound.

Generation logs retain failed cases, raw completions, token counts, actual wall time and
context/model identity. Setup records include asset-hashing/model-load time, GPU and CUDA
information. Completed cases, including failures, are not silently rerun on resume. The runner
exports `responses.jsonl` only if every task passes the proposal contract. Otherwise review
failures and use a new output directory for a revised attempt. A successful syntax/contract
check is not verification of an action's usefulness or safety.

```powershell
.venv/Scripts/python.exe scripts/diagnostic_proposals.py ingest --tasks runs/context-new/teacher-tasks.jsonl --responses runs/teacher-pilot/responses.jsonl --out runs/teacher-pilot/proposals.jsonl
```

Responses need 2–8 hypotheses and 2–8 actions, predictions for every hypothesis, declared
source files, bounded valid Python syntax and finite cost estimates. Actual model provenance
is attached by the generation harness, not trusted from the model's completion. Model asset
identity is a content hash; the model name remains the operator's declared identifier.
Imported priors are uniform assumptions. Every proposal/script stays `unreviewed` and every
artifact remains `training_eligible: false`.

The first real GPU run, job 7445063, completed all six generations but produced zero valid
proposals. Its [audit and failure analysis](diagnostic-teacher-7445063.md) retain the original
evidence and explain the revised prompt. The user runs cluster commands manually. No policy
training or teacher-generated diagnostic execution has occurred.

The revised-prompt v3 run, job 7457999, completed all six generations and passed the storage
handoff. Three responses passed the original schema, but assistant review rejected all six
candidate actions: their exact scripts are inert dictionary expressions. The
[audit and review](diagnostic-teacher-7457999.md) preserve the original 3/6 contract result,
zero approved actions and all raw evidence. No teacher-generated script was executed.

### Manual PACE pilot prepared on 2026-12-01

The user reported PyTorch 2.14.0+cu130, Transformers 5.17.0, huggingface-hub 1.33.0
and safetensors 0.8.0 in `~/scratch/Odin/.venv`, with L40S GPUs listed in `coc-gpu`.
The checked model locations had no model configurations. Existing untracked adapters,
research results and logs in that checkout must be preserved.

`cluster/research/diagnostic-teacher-pilot.sbatch` launches the node-local job orchestrator.
It reads that existing Python environment and a separate extracted code/input package.
It stages [Qwen2.5-Coder-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct)
at revision `c03e6d358207e414f1eca0bb1891e29f1db0e242`, verified against the publisher's
Hub metadata. This is a conservative pipeline baseline, not a selected final research teacher.
The BF16 weights contain about 15.2 GB of parameters. One L40S is expected to accommodate
the model and bounded pilot context; actual memory and throughput remain unmeasured here.

The staging helper requests an exact file list and revision with no authentication token,
requires an allocated CUDA GPU and at least 25 GiB free under node-local `/tmp`, and records
download success/failure, revision, bytes and elapsed time. All model/framework caches go
to a unique compute-node `/tmp` directory. Since the storage fix below, code, inputs, detailed
logs, generation outputs and archive construction also live there. Model loading and inference
run with Hugging Face offline settings. Generated scripts are validated but never executed.

Job `7450291` failed with exit `1:0` after 4:30, with reported host MaxRSS 17,377,728 KiB.
Its log shows successful model staging/loading followed by `Errno 122: Disk quota exceeded`
at the generation-output write. The v2 launcher put model/cache data in `/tmp` but still wrote
results to shared scratch. This is a storage failure, not evidence of model or proposal quality;
the complete returned files have not yet been audited. The user reports a 300 GB scratch quota.

All future large PACE work must use the allocated compute node's `/tmp`, including active
results and checkpoints. The policy is also recorded in `cluster/AGENTS.md`. Existing scratch
data is preserved. The new launcher verifies and copies only checksum-listed package inputs,
not existing run directories, into node-local storage. It reserves 8 MiB plus checksum bytes
in `~/diagnostic-results` using actual writes and `fsync` before downloading the model.
A full persistent quota therefore stops at preflight. The final archive is capped at 8 MiB
and contains only package metadata, job status, teacher evidence and the detailed log.
No weights, framework caches or source checkout are returned.

Completed or failed stages produce a return archive and checksum automatically. A 120-second
early Slurm TERM signal permits child-process shutdown and partial-evidence export. Successful
publication includes read-back hashing, then removes the owned `/tmp` workspace. If publication
fails, the local workspace is retained and its location printed; availability after the
allocation ends is not guaranteed. Reservation does not protect against filesystem outages,
quota-policy changes, hard kills or node failure. Never treat an unsaved run as successful.
`ALLFATHER_RESULTS_DIR` can select another explicitly chosen persistent small-output directory.

Copy `diagnostic-pace-v3.tar.gz` and its checksum into `~/diagnostic-handoff/`, then submit:

```bash
cd ~/diagnostic-handoff
sha256sum -c diagnostic-pace-v3.tar.gz.sha256
test ! -e diagnostic-pace-v3
tar -xzf diagnostic-pace-v3.tar.gz
cd diagnostic-pace-v3
sha256sum -c FILES.sha256
mkdir -p "$HOME/diagnostic-results"
sbatch --account=coc --qos=coc-ice --partition=coc-gpu \
  --nodes=1 --ntasks=1 --gres=gpu:l40s:1 --cpus-per-task=4 --mem=64G \
  --time=01:00:00 --job-name=diagnostic-teacher-v3 \
  --output="$HOME/diagnostic-results/slurm-%j.log" \
  cluster/research/diagnostic-teacher-pilot.sbatch
```

These account/QOS settings come from the user's previously successful PACE allocation.
The hour is a wall-time ceiling, not a runtime estimate; queue wait is additional.
The code/input handoff is small; all active work goes to compute-node `/tmp`. Copy back
`~/diagnostic-results/teacher-JOBID-return.tar.gz` and its `.sha256` file, plus the separate
small `slurm-JOBID.log` and `sacct` output. The detailed child log is already inside the archive.
Contract failures still produce a nonzero exit and retain their recorded evidence.
No manual `tar` command or write to shared scratch is needed after the job.
Only a fully valid six-case batch proceeds automatically to proposal ingestion; the resulting
proposals still require review and are not training labels.

The storage-only v3 retry retains the exact v2 task, context and summary bytes, model revision,
decoding and generation limits. It does not switch to the newly improved v5 source contexts.
Old packages and failed-run evidence remain frozen. The launcher tests cover quota preflight,
read-only inputs, success/failure export, publication failure, cleanup and interruptions.
Local Linux container checks additionally exercised the CLI and a real TERM during a child
process; they used inert fixtures, not model inference or a PACE allocation.

### Package and return verification

The original v1 package remains frozen after its completed run. Future
packages can be produced from committed code with:

```powershell
.venv/Scripts/python.exe scripts/diagnostic_package.py --contexts runs/diagnostic-teacher-inputs-v2 --out runs/diagnostic-pace-v3.tar.gz
```

This packages Git `HEAD`, not uncommitted source edits. It verifies that tasks match the
public contexts and current prompt, records the source commit, and refuses to overwrite
an existing archive or checksum. Both checksum files are written with LF on Windows as well
as Linux. The original v1 sidecar had CRLF, which caused Linux `sha256sum` to treat the carriage
return as part of the filename; only that sidecar needed correction. Its archive was unchanged.
The new packager has a regression test for that failure and produces deterministic archives
for identical files and package names.

Keep the original package locally. Audit a returned run against that retained copy, not the
current working tree and not source metadata supplied only by the returned archive:

```powershell
.venv/Scripts/python.exe scripts/diagnostic_review.py --package runs/diagnostic-package-check/diagnostic-pace-v1 --archive runs/teacher-JOBID-return.tar.gz --out runs/teacher-JOBID-review
```

`--run PATH/TO/teacher-JOBID` also accepts an already extracted directory. The archive form
accepts only the expected metadata, one job's output directory and log; it rejects links,
special files, traversal, duplicate entries, mixed jobs and oversized contents. Extraction
uses a temporary directory. It never restores or executes packaged source or proposed scripts.

The audit verifies original package checksums, task identities, frozen execution order,
source hashes, pilot budgets, model asset hash consistency, raw completion/response agreement,
summaries and optional response/proposal exports. Missing artifacts and unfinished cases stay
visible, including failures before any generation. Hash consistency is not independent proof
of remote execution or of the model files' contents after the temporary weights were removed.

The output contains `audit.json`, an HTML review packet with escaped text and no JavaScript,
and `reviews.jsonl` with pending decisions bound to context/response/script hashes. The packet
shows public evidence, hypotheses, scripts, predicted categories and failures. It flags
non-discriminating actions, hypotheses indistinguishable under every predicted action, and
identical script bodies. These are static properties of tentative proposals, not measured
headroom or diagnostic utility. All cases remain in the denominator. No proposal is approved
or made training-eligible by preparing the packet.

### Reviewed action collection

`scripts/diagnostic_actions.py` independently re-audits the returned teacher artifacts before
accepting any review decisions. Copy the packet's `reviews.jsonl` to a separate decisions file
and edit only `decision`, `reviewer`, `reviewer_kind` and `rationale`. Keep all rows, including
actions that remain pending. Context, response and script hashes must remain unchanged.

Decisions are `pending`, `approve`, `reject` or `defer`. A non-pending decision needs a named
reviewer, nonempty rationale and a declared kind (`author`, `assistant` or `independent`).
These fields document attribution; they do not authenticate identity or establish independence.
Assistant review must be labelled `assistant`. Approval means the exact proposed action was
reviewed for execution, not that its predictions are correct or its outcome is a valid label.
Revising a script requires a separately bound proposal/review; a stale approval cannot authorize it.

First prepare the action plan locally, without accessing Docker or running source:

```powershell
.venv/Scripts/python.exe scripts/diagnostic_actions.py --package runs/diagnostic-package-check/diagnostic-pace-v1 --archive runs/teacher-JOBID-return.tar.gz --reviews runs/teacher-JOBID-review/reviews-decisions.jsonl --out runs/actions-JOBID-v1
```

Inspect `action-plan.json`. To collect the approved actions, run the same command with
`--execute-approved`. Only approved rows reach the existing bounded local Docker runner.
The image must already be cached; this command does not pull images, fetch missing Git objects,
install dependencies, contact PACE or call any model/provider. It uses the pinned pre-fix
snapshots and mounts only the action's declared source paths. Full-file SHA256 values must
match the public evidence supplied to the teacher. A mismatch stops that action before execution.

The container retains the existing no-network, read-only filesystem, unprivileged user,
512 MiB memory, one CPU, 64-process and 16 KiB output bounds. The per-process timeout is at most
20 seconds. The default collection budget is 300 seconds (`--budget-seconds`), including
per-action snapshot reads, execution and cleanup; startup/cleanup can overrun it. Validation
and Docker preflight are recorded separately in per-invocation records. Unstarted actions
remain `budget_exhausted`; failed and skipped actions are never removed from the output.

An observation must contain exactly one `observation` field with a nonempty categorical string
of at most 200 characters. Duplicate keys, nonfinite values, extra fields and structured values
are rejected. An unpredicted category is `unexpected_outcome`, not evidence for a surviving
hypothesis. Late execution is retained but not accepted as an observed outcome. Even a predicted
category only establishes agreement with a tentative table, not diagnostic correctness.

`observations.jsonl` and `summary.json` retain every action decision and every original case,
including teacher failures. Resume uses the same frozen review, script, source, runtime, image
and budget recipe; completed rows, including failures, are not retried. Changed decisions or
recipes require a fresh output directory. Do not collect concurrently into the same directory.
Every artifact remains `training_eligible: false`. This collects alternative-action evidence;
it does not yet run a learned sequential policy on natural bugs.

Local validation includes mocked failure/budget/resume tests and an authored Docker contract
check in `runs/diagnostic-action-contract-v1`: a script read one declared RAGFlow source file
without importing or executing that repository's code, returning the expected `present`
category in about 1.1 seconds. This is a runner check, not a teacher-generated diagnostic or
an additional natural-bug reproduction. No teacher proposals have been executed at this stage.

### Coverage, cost and offline replay

After preparing or collecting an action plan, evaluate it against the same original package,
returned teacher archive and exact review file. For job `7450291`, once its return archive is
available and reviewed:

```powershell
.venv/Scripts/python.exe scripts/diagnostic_evaluate.py --package runs/diagnostic-package-check-v2/diagnostic-pace-v2 --archive runs/teacher-7450291-return.tar.gz --reviews runs/teacher-7450291-review/reviews-decisions.jsonl --collection runs/actions-7450291-v1 --out runs/evaluation-7450291-v1 --budgets 1 5 20 60
```

This runs locally without Docker, a GPU or inference. It re-audits teacher evidence, rebuilds
the reviewed action plan and verifies recorded script/source/image identities, output
categories, timing, order and summary counts. It checks internal artifact consistency;
it does not authenticate the machine or person who produced the records. Use a fresh output
directory. The output is `evaluation.json` plus a per-case `cases.csv`.

All original cases remain in coverage denominators, including invalid proposals. Missing
actions remain visible, and ratios with no observations are null. Preparation, generation,
collection and per-action costs are separated; overlapping collection and action costs must
not be added. Missing invocation timing is unknown, not zero. Interrupted work can leave
unmeasured cost. None of these offline costs measures consumer browser latency.

Replay compares cheapest-first, Gini and one seeded random ordering on the same approved
pool, using uniform tentative priors. Selection sees only predictions and estimated costs;
recorded outcomes and measured costs become visible after selection. Missing or previously
late observations censor replay. Outputs arriving after the replay budget cannot eliminate
hypotheses. Execution failures consume recorded time without updating beliefs. An unexpected
category stops replay with a request for new hypotheses.

A separate post-hoc intersection checks whether all recorded predicted categories agree on
any hypothesis. It can expose contradictions even when a policy stopped early with one
hypothesis remaining. It is never supplied to the selector. A surviving hypothesis is not a
validated diagnosis. `diagnosis_accuracy` and `repair_success` remain null, and all artifacts
remain ineligible for training. Reusing one cached observation and cost per action does not
measure latency variability, stateful interactions, selection overhead or online performance.
The seeded random replay is a descriptive baseline, not a statistical comparison.

Applying this workflow to the failed first pilot (`7445063`) retains all six cases, reports
proposal coverage `0/6`, and leaves accuracy undefined. It supplies no evidence for policy
quality or a benefit from training.

## Next gates

1. Repair the proposal-to-executable-action interface and verify it with local fixtures before
   another separately frozen teacher experiment. Job 7450291 hit scratch quota; the storage-fixed
   7457999 run was audited and produced no approved actions.
2. Review future hypotheses and scripts, then execute only approved diagnostic alternatives with
   the existing bounded repository runner. Keep unexpected outcomes and environment failures.
3. Validate action-pool coverage and measured headroom before training. The two component
   behavior reproductions and three wiring checks do not supply independently verified natural-bug labels.
4. Expand reproduction and independent review across projects, and seal a fresh confirmation set.
   Source proposals, distillation and information gain alone do not establish the research contribution.
