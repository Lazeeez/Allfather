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

The existing browser loader uses both `commit:<hash>` identities and Git tree/content hashes.
They are not interchangeable. Known commit hashes now pin source links; tree/content identities
are labelled accordingly and their reference-based GitHub links may move. A changed snapshot
gets a separate notebook. Source identity is not proof that the user-recorded outcome occurred.

The notebook never passes notes to ranking, analytics, teacher generation or the GPU endpoint.
The existing search report can still be sent when the user explicitly enables the GPU reranker;
notebook notes are a separate local state. See the updated in-product privacy page.

Validation: 110 Vitest tests, the production build, the Chromium regression suite, and the new
notebook workflow/narrow-layout checks in Chromium, Firefox and WebKit. The notebook was also
visually inspected at 390 px width. External GPU mock tests use CI's ordinary preview server;
production CSP intentionally blocks their fake external domain.

## Public source context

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
No model is selected or downloaded automatically; access to the cluster and available assets
must be checked before choosing the pilot model and allocation.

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

The GPU runner currently has contract and mocked-generation tests; it has not completed a
real teacher run. The configured PACE SSH endpoint timed out from this machine. No PACE job,
teacher inference, new trained policy, deployment or paid-service call was performed.

## Next gates

1. Restore PACE access, inspect the available model/runtime and run the frozen six-case teacher pilot.
2. Review generated hypotheses and scripts, then execute approved diagnostic alternatives with
   the existing bounded repository runner. Keep unexpected outcomes and environment failures.
3. Validate action-pool coverage and measured headroom before training. Two component
   reproductions from one project do not supply independently verified natural-bug labels.
4. Expand reproduction and independent review across projects, and seal a fresh confirmation set.
   Source proposals, distillation and information gain alone do not establish the research contribution.
