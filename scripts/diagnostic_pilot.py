"""CPU-only diagnostic-learning smoke pilot. No network, model download or paid provider."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import platform
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from allfather.diagnosis import fixture  # noqa: E402
from allfather.diagnosis.learning import supervision, train, validate_split  # noqa: E402
from allfather.diagnosis.policy import State, select  # noqa: E402
from allfather.eval.execution import bind_run, digest, make_plan, source_hashes  # noqa: E402

DEFAULT_MANIFEST = ROOT / "data/research/diagnostic-smoke-v1.json"
SCOPE = (
    "Synthetic one-step plumbing check with hand-authored complete hypotheses. "
    "Fit/check groups share a program template: this is not a generalization result."
)


def load_cases(path: Path) -> list[dict]:
    manifest = json.loads(path.read_bytes())
    if manifest.get("schema") != "diagnostic-smoke-cases-v1":
        raise ValueError("unsupported fixture manifest")
    cases = manifest["cases"]
    if not cases:
        raise ValueError("no fixture cases")
    validate_split(cases)
    for case in cases:
        if set(case) != {"id", "group", "split", "fault", "old", "new"}:
            raise ValueError("unexpected fixture fields")
        if not all(isinstance(value, str) and value for value in case.values()):
            raise ValueError("fixture fields must be nonempty strings")
        fixture.program(case["fault"])
        fixture.state(case["old"], case["new"])
    if {c["split"] for c in cases} != {"train", "check"}:
        raise ValueError("pilot requires train and check groups")
    # A group must really contain distinct causes with the same initial symptom.
    for group in {c["group"] for c in cases}:
        members = [c for c in cases if c["group"] == group]
        if len({(c["old"], c["new"]) for c in members}) != 1:
            raise ValueError("fault group has different initial symptoms")
        if len({c["fault"] for c in members}) != len(members) or len(members) < 2:
            raise ValueError("fault group requires distinct alternative faults")
    return cases


def collect(case: dict, *, seed: int, case_seconds: float, action_seconds: float) -> dict:
    started = time.perf_counter()
    public = fixture.state(case["old"], case["new"])

    def execute(fault: str | None, probe: str) -> dict:
        remaining = case_seconds - (time.perf_counter() - started)
        if remaining <= 0:
            return {
                "action_id": probe,
                "status": "budget_exhausted",
                "outcome": None,
                "seconds": 0.0,
            }
        return fixture.execute(
            fault, case["old"], case["new"], probe, min(action_seconds, remaining)
        )

    controls = [execute(case["fault"], "reproduce"), execute(None, "reproduce")]
    valid = all(c["status"] == "ok" for c in controls) and [c["outcome"] for c in controls] == [
        case["old"],
        case["new"],
    ]
    actions = list(public.actions)
    random.Random(f"{seed}:{case['id']}").shuffle(actions)
    observations = [execute(case["fault"], a.id) for a in actions] if valid else []
    complete = valid and all(o["status"] == "ok" for o in observations)
    return {
        "id": case["id"],
        "group": case["group"],
        "split": case["split"],
        "status": "complete" if complete else "incomplete" if valid else "invalid_fixture",
        "public_state": public.to_dict(),
        "reference_hypothesis": case["fault"],
        "program_sha256": digest(fixture.program(case["fault"]).encode()),
        "controls": controls,
        "observations": observations,
        "total_seconds": time.perf_counter() - started,
    }


def evaluate(
    rows: list[dict], model: dict, *, budget: float, cost_weight: float, seed: int
) -> dict:
    """Compare identical action pools; oracle uses measured outcomes ONLY in analysis."""
    details = []
    check = [r for r in rows if r["split"] == "check"]
    for row in check:
        if row["status"] != "complete":
            continue
        public = State.from_dict(row["public_state"])
        measured = {
            o["action_id"]: supervision(public, row["reference_hypothesis"], o)[
                "target_brier_reduction"
            ]
            for o in row["observations"]
        }
        eligible = [a for a in public.actions if a.estimated_seconds <= budget]
        oracle = max(
            (measured[a.id] - cost_weight * a.estimated_seconds for a in eligible), default=0.0
        )
        for name in ("cheapest", "random", "gini", "learned"):
            if name == "random":
                action = random.Random(f"{seed}:{row['id']}").choice(eligible) if eligible else None
            else:
                action = select(
                    public, policy=name, model=model, budget_seconds=budget, cost_weight=cost_weight
                )
            gain = measured[action.id] if action else 0.0
            score = gain - cost_weight * action.estimated_seconds if action else 0.0
            details.append(
                {
                    "id": row["id"],
                    "policy": name,
                    "action_id": action.id if action else None,
                    "brier_reduction": gain,
                    "cost_adjusted_score": score,
                    "oracle_score": oracle,
                    "oracle_regret": oracle - score,
                }
            )
    return {
        "schema": "diagnostic-smoke-report-v1",
        "scope": SCOPE,
        "check_cases": len(check),
        "complete_check_cases": sum(r["status"] == "complete" for r in check),
        "excluded_case_ids": [r["id"] for r in check if r["status"] != "complete"],
        "cost_definition": "Selection uses estimated seconds; actual collection wall time includes all alternative actions and controls.",
        "collected_seconds": sum(r["total_seconds"] for r in rows),
        "policy_budget_seconds": budget,
        "cost_weight": cost_weight,
        "policies": {
            name: {
                "n": len(selected := [d for d in details if d["policy"] == name]),
                "mean_brier_reduction": sum(d["brier_reduction"] for d in selected) / len(selected)
                if selected
                else None,
                "mean_oracle_regret": sum(d["oracle_regret"] for d in selected) / len(selected)
                if selected
                else None,
            }
            for name in ("cheapest", "random", "gini", "learned")
        },
        "decisions": details,
    }


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--out", type=Path, default=ROOT / "runs/diagnostic-smoke-v1")
    parser.add_argument("--seed", type=int, default=37)
    parser.add_argument("--case-seconds", type=float, default=15.0)
    parser.add_argument("--action-seconds", type=float, default=3.0)
    parser.add_argument("--policy-budget", type=float, default=0.1)
    parser.add_argument("--cost-weight", type=float, default=0.1)
    parser.add_argument("--alpha", type=float, default=0.01)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args(argv)
    for name in ("case_seconds", "action_seconds", "policy_budget", "alpha"):
        value = getattr(args, name)
        if not math.isfinite(value) or value <= 0:
            parser.error(f"{name} must be finite and positive")
    if not math.isfinite(args.cost_weight) or args.cost_weight < 0:
        parser.error("cost_weight must be finite and nonnegative")
    cases = load_cases(args.manifest)
    by_id = {c["id"]: c for c in cases}
    items = {
        c["id"]: {
            "repo": c["group"],
            "base_commit": digest(fixture.program(c["fault"]).encode()),
            "text": fixture.state(c["old"], c["new"]).issue,
        }
        for c in cases
    }
    recipe = {
        "schema": "diagnostic-smoke-recipe-v1",
        "scope": SCOPE,
        "manifest_sha256": digest(args.manifest.read_bytes()),
        "sources": source_hashes(ROOT, ["scripts/diagnostic_pilot.py"]),
        "python": sys.version,
        "platform": platform.platform(),
        "numpy": importlib.metadata.version("numpy"),
        **{
            name: getattr(args, name)
            for name in ("case_seconds", "action_seconds", "policy_budget", "cost_weight", "alpha")
        },
    }
    plan = make_plan(list(by_id), items, recipe, args.seed)
    target = args.out / "observations.jsonl"
    identity, done = bind_run(target, plan)
    if args.plan_only:
        print(f"Frozen {len(cases)} fixture cases at {target.with_suffix('.execution.json')}")
        return 0
    for case_id in plan["ids"]:
        if case_id in done:
            continue
        row = collect(
            by_id[case_id],
            seed=args.seed,
            case_seconds=args.case_seconds,
            action_seconds=args.action_seconds,
        )
        row["execution_manifest_sha256"] = identity
        with target.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, allow_nan=False) + "\n")
        print(f"{case_id}: {row['status']}")
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    # Fail closed on collection errors instead of silently fitting a favorable subset.
    if any(r["status"] != "complete" for r in rows):
        print(
            "Incomplete collection; inspect observations and use a new run directory to retry.",
            file=sys.stderr,
        )
        return 1
    model = train(rows, alpha=args.alpha)
    model["execution_manifest_sha256"] = identity
    model["observations_sha256"] = digest(target.read_bytes())
    report = evaluate(
        rows, model, budget=args.policy_budget, cost_weight=args.cost_weight, seed=args.seed
    )
    report["execution_manifest_sha256"] = identity
    report["observations_sha256"] = model["observations_sha256"]
    write_json(args.out / "policy.json", model)
    write_json(args.out / "report.json", report)
    print(json.dumps(report["policies"], indent=2))
    print(SCOPE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
