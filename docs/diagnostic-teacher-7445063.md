# Teacher pilot 7445063: complete generation, no usable proposals

Reviewed on 2026-12-01. The returned six-case PACE run completed all generations on one
NVIDIA L40S, but **0/6 responses passed the existing proposal contract**. No response was
repaired, accepted, executed or used for training. This is a failed exploratory pipeline
pilot, not a negative evaluation of diagnostic accuracy or a comparison of research methods.

## Retained evidence and integrity

The [retained run](../results/research/diagnostic-teacher-7445063/) contains the original
download record, execution manifest, setup record, raw generations and summary. Their bytes
are unchanged from `teacher-7445063-return.tar.gz`. The integrity record binds the return
archive, original package, source commit, tasks and output hashes. Original package source
commit: `6d0ba27637e8561209343a5f845b6eeb8df1ff8e`.
`input-package.tar.gz` retains the exact original code and public teacher inputs, so verification
does not depend on reconstructing an old prompt or re-collecting source windows. Its SHA256 is
recorded in `integrity.json`. The full local HTML review packet is in `runs/teacher-7445063-review`.

The local audit initially rejected an extra asset hash:
`.cache/huggingface/trees/c03e6d358207e414f1eca0bb1891e29f1db0e242.json`.
Hugging Face created that cache file under the model directory; the original runner's recursive
asset scanner included it. The audit now recognizes this exact legacy cache path only for
the original scanner's source hash. It retains the original model identity, rather than
rewriting the recorded run or ignoring an arbitrary extra file. New runs exclude `.cache`
metadata from model asset identity. Regression tests cover both behaviors.

All four recorded weight SHA256 values match the publisher's metadata at the pinned revision
of [Qwen2.5-Coder-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct/tree/c03e6d358207e414f1eca0bb1891e29f1db0e242).
The fetched weight metadata is retained as `publisher-weights.json`. This strengthens the
weight identity check but is not independent attestation of remote execution or training-data
isolation. No model weights were downloaded to the laptop for this audit.

## Failure inspection

| Case | Generated tokens | Recorded rejection / inspection |
|---|---:|---|
| RAGFlow #18649 | 28 | Observation object instead of proposal; also Markdown-fenced |
| Immich #31143 | 11 | Observation object instead of proposal |
| RAGFlow #18132 | 19 | Observation object instead of proposal |
| Hermes #83636 | 16 | Observation object instead of proposal; also Markdown-fenced |
| Hermes #80465 | 31 | Observation object instead of proposal; also Markdown-fenced |
| Immich #31075 | 544 | Proposal-shaped response with incomplete prediction maps |

The sixth completion also proposes a nonexistent placeholder config path, an action with no
declared source files, environment modification and scripts that do not emit the required
observation. Its two hypotheses describe related steps in the same encoding failure chain,
so their suitability as competing explanations is questionable independently of syntax.
Removing Markdown fences would not fix any of the first five responses' missing structure.

The original prompt instructed the teacher to return hypotheses/actions, then said “Output
exactly one JSON object” while describing the generated script's observation format. Five
responses followed that inner format. This is strong evidence of a prompt ambiguity; it does
not prove that ambiguity is the sole cause or that revised wording will produce useful probes.
There were no recorded context-limit, CUDA OOM or generation-runtime errors. All inputs were
between 5,138 and 8,499 tokens, below the 12,000-token limit.

## Observed compute

| Stage | Reported time |
|---|---:|
| Model download, 15,242,788,143 bytes | 17.1 s |
| Asset hashing, imports and model loading | 122.8 s |
| Six generation calls combined | 41.0 s |
| Slurm-reported job wall time | 4 min 40 s |

These are differently scoped measurements and are not expected to sum exactly. The first
generation includes warm-up overhead; the very short invalid responses make this unsuitable
for estimating the throughput of valid diagnostic proposals. The returned log does not give
the Slurm exit code. The runner intentionally returns nonzero for an invalid batch; that is
consistent with this outcome. No inference-provider API was called.

## Next run: explicit proposal/script separation

A separate v2 package will retain all six original cases and identical public contexts and
context hashes. The revised system prompt explicitly separates the outer teacher object from
the output produced later by each script. It repeats the complete hypothesis-prediction map
requirement and rules out placeholder paths, undeclared dependencies, printing a guessed cause
and proposing repairs as checks. The model revision, greedy decoding, token/time limits and
container action contract remain the same. Model identity additionally excludes local cache
metadata; the underlying model files are unchanged.

This is a prompt/harness repair informed by exposed failures, not a new confirmation trial.
The original failed run stays in the record. A valid next response still needs semantic and
execution review; passing JSON/schema checks cannot establish diagnostic usefulness. Do not
train a selector until an action pool, observed outcomes and independently supported labels
justify doing so.
