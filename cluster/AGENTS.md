# PACE storage requirement

The user has a 300 GB shared scratch quota. For all large PACE tasks, put the active
workspace, downloaded data/models, caches, checkpoints, intermediate results, detailed
logs and archive construction in the allocated compute node's `/tmp` directory.
Do not use shared scratch or a login node's `/tmp` for large active work.

Read existing code/environment inputs without copying large environments into scratch.
Check the small persistent return destination before expensive work, then publish only
bounded final artifacts. Prefer `~/diagnostic-results` for this diagnostic pilot; make the
destination explicit in submission instructions. Never delete unrelated scratch data.
Handle ordinary failures and early Slurm termination by returning partial evidence.
Node-local storage is temporary: do not promise recovery after allocation termination.

The current pilot implementation is `scripts/diagnostic_pace_job.py`, launched by
`cluster/research/diagnostic-teacher-pilot.sbatch`. See `docs/diagnostic-workflow.md`.
