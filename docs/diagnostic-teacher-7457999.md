# Teacher pilot 7457999: schema-valid suggestions, no approved actions

Audited on 2026-12-02 against the retained v3 package, source commit
`5f9eda83ce28c3a35345d1e51e821218a97808ef`. All six generations completed. Three responses
passed the original proposal contract, but all six actions in those responses were rejected
by assistant review. No teacher-generated script was executed and no training label was created.

## Storage and integrity

The node-local storage fix worked: staging and inference used compute-node `/tmp`, and the
bounded archive was published to `~/diagnostic-results`. The launcher reported exit 1 because
the teacher requires all responses to pass validation before exporting the complete batch.
There was no recorded quota failure or CUDA OOM in this run. `complete: true` in the review
means all six generation records are present; it does not mean every proposal is valid.

The return archive SHA256 is
`70aa7b1db1b983a415e187be2438acc21e9834549687ec1ce6092f9ba33bb2b4`.
The original v3 package SHA256 is
`d6b8dd02a1a60c3badb4db8fc90fc8e107313e7fb9decde5fe7b4da442a6d8e5`.
Both archives, the copied Slurm log, integrity record, review decisions, skipped-action ledger
and evaluation are preserved under `results/research/diagnostic-teacher-7457999/`.
The four weight hashes match the publisher metadata retained during the first pilot's audit
at the same pinned model revision. This is artifact consistency, not independent attestation
of remote execution or model training-data provenance.

The v3 retry used exactly the v2 public task/context bytes. The newer source-planning fix was
not in these teacher inputs; in particular, the Hermes title context still contains the
irrelevant constructor windows identified in the later context audit.

## Review outcome

| Case | Original contract | Main finding |
|---|---|---|
| RAGFlow manual DOC routing #18649 | Invalid | Malformed Python script syntax; proposed script fields confuse code with observation data. |
| Immich RKNN pairing #31143 | Valid | Two bare dictionary expressions, no reads or stdout; one prediction table is non-discriminating. |
| RAGFlow dependency installation #18132 | Valid | Program text is inert inside dictionary literals. Embedded installation is prohibited; the other program treats TOML as JSON. |
| Hermes titles #83636 | Invalid | Markdown-fenced JSON; raw response also cites invented evidence IDs and supplies inert observation literals. |
| Hermes delegation #80465 | Invalid | Markdown-fenced JSON; raw response supplies inert literals rather than executable diagnostics. |
| Immich encoding #31075 | Valid | Program text is inert inside dictionary literals; embedded code assumes undeclared config files and never prints its result. |

A Python dictionary expression is syntactically valid source. Executed as a script, the six
accepted examples would evaluate literals and discard them. They would neither run the strings
stored under `observation` nor emit stdout. That is why a syntax check alone accepted them.
The original contract result remains **3/6**; it is not retrospectively rewritten.

No Markdown fences were stripped, code strings unwrapped, paths invented or scripts repaired.
Such edits would constitute new authored actions and would need separate provenance. The
embedded text is discussed only to explain additional defects, not as something that ran.
Review attribution is explicitly `assistant`, not independent human review.

The review packet now flags literal-only scripts, mismatched literal categories and program
text embedded in an observation literal. This check parses ASTs without execution. It is a
narrow warning, not a general safety or semantic validator: scripts without warnings can
still be incorrect, unsafe, non-discriminating or ungrounded. Regression tests preserve this
distinction and the frozen proposal contract.

## Accounting and implications

- Recorded cases: 6/6; original schema-valid proposals: 3/6.
- Reviewed actions: 6; approved: 0; rejected: 6; Docker attempts: 0.
- Diagnosis accuracy, repair success and action-value targets: unavailable.
- All cases, reviews and observations remain `training_eligible: false`.

Recorded download time was 18.42 seconds for 15.24 GB. The orchestrator's staging stage took
100.14 seconds, which includes more than the download timer. Teacher preparation took 121.20
seconds, and the six generation calls totaled 99.40 seconds. The complete teacher subprocess
took 222.14 seconds; Slurm reported wall time 5:28 and host memory 17,426,164 KiB. These timers
overlap and must not be added indiscriminately. Host memory is not GPU VRAM or consumer latency.

The first pilot had 0/6 schema-valid responses, while this revised-prompt run had 3/6. Both
yielded zero approved executable teacher actions. Six exposed cases and a prompt change do
not establish a statistical improvement, diagnostic utility or a research contribution.
Scaling training or repeating this GPU job unchanged is not supported by this evidence.

The next experiment should separate hypothesis construction from executable action construction
and enforce the code-versus-observation distinction with local contract fixtures before another
GPU submission. A bounded executor/template interface is an alternative worth testing alongside
free-form code generation; it must preserve evidence grounding and cannot manufacture cause
labels. Any new prompt, context or action representation needs a separately frozen pilot. The
existing private component controls must not be inserted into public teacher inputs as answers.

## Local reproduction of the audit

```powershell
.venv/Scripts/python.exe scripts/diagnostic_review.py --package runs/diagnostic-package-check-v3/diagnostic-pace-v3 --archive results/research/diagnostic-teacher-7457999/teacher-7457999-return.tar.gz --out runs/review-7457999-new
.venv/Scripts/python.exe scripts/diagnostic_evaluate.py --package runs/diagnostic-package-check-v3/diagnostic-pace-v3 --archive results/research/diagnostic-teacher-7457999/teacher-7457999-return.tar.gz --reviews results/research/diagnostic-teacher-7457999/reviews-decisions.jsonl --collection results/research/diagnostic-teacher-7457999/collection --out runs/evaluation-7457999-new
```

Use new output directories. The retained `input-package.tar.gz` can reconstruct the original
package when the local extracted copy is unavailable. These commands do not load a model or
execute proposed code. The initial HTML packet is in `runs/teacher-7457999-review-v2/review.html`.
