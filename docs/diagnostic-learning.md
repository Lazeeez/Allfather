# Diagnostic action learning prototype

This branch explores whether executed alternative actions on failures with similar symptoms
can train a compact local diagnostic policy. Training and teacher generation belong on PACE;
default inference belongs in the browser. Modal remains optional, with no paid service required
by this prototype. The browser now includes a local investigation notebook; the diagnostic
policy remains experimental. No live endpoint or deployed model is changed.

## First runnable slice

```sh
uv run python scripts/diagnostic_pilot.py --out runs/diagnostic-smoke-v1 --plan-only
uv run python scripts/diagnostic_pilot.py --out runs/diagnostic-smoke-v1
```

The smoke pilot uses only Python, numpy and locally authored fixture programs. It downloads
nothing and contacts no API. Existing environments can invoke their Python directly instead
of `uv run`. On Windows the repository environment is `.venv/Scripts/python.exe`.

Six cases cover three faults in a setting loader, adapter and cache. Within each group the
same report and initial wrong output have different causes. The runner verifies the faulty
output and the corrected output, then executes every alternative observation in a fresh
directory/process. Case labels are used only for offline supervision and analysis.

**These are plumbing checks, not research results.** Both fit/check groups share a tiny
program template. Hypotheses and their predicted observations are hand-authored and complete.
The gini baseline has access to that same table. No teacher, natural bug, learned hypothesis
generator, calibrated causal inference, or synthetic-to-real transfer is demonstrated here.

The runner produces:

| Artifact | Purpose |
|---|---|
| `observations.execution.json` | Frozen case order, source/input hashes, runtime versions and budget recipe |
| `observations.jsonl` | Public states, separate private references, actual outcomes, failures, controls and wall times |
| `policy.json` | Five-feature ridge baseline, feature schema and data provenance |
| `report.json` | Cheapest/random/gini/learned one-step comparisons and offline oracle regret |

Changed inputs, source, runtime, seed or budgets require a new output directory. Completed
cases are resumed without repeating execution. Incomplete collection stops before training;
inspect the captured failures and use a new directory for a retry. A truncated JSONL record
is rejected rather than silently repaired. Collection wall time includes all actions and both
controls, not only the action selected in replay. The policy uses estimated action costs;
these synthetic estimates are not measured browser or real-repository latency.

`--case-seconds` caps time available to launch processes within a case and
`--action-seconds` bounds each subprocess wait. Temporary-directory and process-start/cleanup
overhead may exceed these values; this is not an OS-wide resource limit. Only the bundled
trusted, non-spawning fixture program is executed. A subprocess is **not a security sandbox**.
This fixture runner does not accept arbitrary shell commands or downloaded repositories.
The separate [natural-issue adapter](diagnostic-repository-pilot.md) now supports pinned source
reads and explicitly declared Python probes in a bounded local Docker container.

## Training boundary and browser contract

`src/allfather/diagnosis/policy.py` accepts only issue text, current beliefs, candidate actions,
predicted observations and estimated costs. It never accepts a reference fault or an action's
future actual outcome. Unexpected observations yield an unresolved update; execution errors
do not eliminate hypotheses. The fixed toy diagnoser uses consistency with predicted outcomes.

`learning.py` measures the change in multiclass Brier loss against a reference hypothesis
after an actual observation. This is a useful test target for the plumbing, not a substitute
for verified diagnosis or repair success in the real experiment. Ridge regression is a cheap
control. Check outcomes are not read during fitting, and groups cannot cross splits.

`web/src/engine/diagnostic-policy.ts` evaluates the exported dot product without a runtime or
model dependency. Python and TypeScript share a numerical contract test. Browser candidate
generation, feature extraction, model loading and UI integration are not implemented yet.
The smoke weights are not shipped as a product model.

The [natural-issue collection](diagnostic-repository-pilot.md) and
[controlled component reproduction](diagnostic-reproduction.md) now provide exploratory
repository evidence. They remain separate from the toy trainer and do not export policy labels.
The [workflow guide](diagnostic-workflow.md) covers the browser notebook, public source contexts,
sequential loop and offline teacher handoff.

## PACE

The smoke job is CPU-only. After configuring a permitted account/CPU partition, submit:

```sh
sbatch --account=YOUR_ACCOUNT --partition=YOUR_CPU_PARTITION \
  --cpus-per-task=1 --mem=2G --time=00:05:00 \
  cluster/research/diagnostic-smoke.sbatch
```

It uses the repository's existing environment; `ALLFATHER_PYTHON` can select another one.
No job has to be submitted to validate this slice locally. GPU teacher training is a later
stage after the action collection and natural-bug protocol are established.

## Next experiments

1. Extend the six-case exploratory source/probe pilot into reproducible natural Python issues,
   with immutable pre-fix snapshots,
   declared initial information and project-disjoint groups. Keep the existing 580 inspected
   issues exploratory. Seal a fresh confirmation set before evaluating a proposed method.
2. Extend the local Docker adapter to dependency-aware reproductions and a PACE-supported
   execution environment. Record environment failures. Do not execute untrusted repositories
   through the synthetic fixture runner.
3. Introduce source-derived candidate actions and teacher-generated hypotheses. Measure
   action-pool coverage and offline headroom before training an expensive selector.
4. Train on outcomes of alternative actions, including failures, and student-encountered
   investigation states. Compare ordinary teacher imitation, random mutations and symptom-matched
   faults with equal student architectures, training budgets and candidate actions.
5. Add sequential rollouts, unknown-hypothesis recovery and interacting-fault tests. Evaluate
   real diagnosis/repair success under total budgets, including setup, proposals and retries.
6. Quantize and profile candidate encoders on actual browser hardware. A model-size target is
   not evidence of acceptable download size, peak memory, battery use or latency.

The novelty hypothesis concerns execution-derived supervision on ambiguous faults and its
transfer, not distillation or information gain alone. Close comparisons include
[RLFDC](https://arxiv.org/abs/2501.02216),
[AutoSD](https://link.springer.com/article/10.1007/s10664-024-10594-x),
[SemLoc](https://arxiv.org/abs/2603.29109),
[ActionOPD](https://arxiv.org/abs/2610.19820), and
[Harness-Aware Distillation](https://arxiv.org/abs/2610.02858).
