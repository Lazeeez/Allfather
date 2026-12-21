"""Run sequential investigations over the existing authored fixture; no natural-bug claims."""

import argparse
import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from allfather.diagnosis import fixture  # noqa: E402
from allfather.diagnosis.episode import investigate  # noqa: E402
from allfather.eval.execution import bind_run, digest, make_plan, source_hashes  # noqa: E402
from scripts.diagnostic_pilot import DEFAULT_MANIFEST, load_cases, write_json  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    cases = load_cases(DEFAULT_MANIFEST)
    inputs = {
        c["id"]: {
            "repo": c["group"],
            "base_commit": digest(fixture.program(c["fault"]).encode()),
            "text": fixture.state(c["old"], c["new"]).issue,
        }
        for c in cases
    }
    plan = make_plan(
        list(inputs),
        inputs,
        {
            "schema": "diagnostic-episode-smoke-v1",
            "manifest_sha256": digest(DEFAULT_MANIFEST.read_bytes()),
            "sources": source_hashes(
                ROOT, ["scripts/diagnostic_episode_smoke.py", "scripts/diagnostic_pilot.py"]
            ),
            "python": sys.version,
            "platform": platform.platform(),
            "budget_seconds": 3,
            "action_seconds": 1,
            "max_steps": 4,
            "policies": ["cheapest", "gini"],
        },
        37,
    )
    target = args.out / "episodes.jsonl"
    identity, done = bind_run(target, plan)
    by_id = {c["id"]: c for c in cases}
    for case_id in plan["ids"]:
        if case_id in done:
            continue
        case = by_id[case_id]

        def execute(action, timeout, case=case):
            return fixture.execute(case["fault"], case["old"], case["new"], action.id, timeout)

        episodes = {
            name: investigate(
                fixture.state(case["old"], case["new"]),
                execute,
                budget_seconds=3,
                action_seconds=1,
                max_steps=4,
                policy=name,
            )
            for name in ("cheapest", "gini")
        }
        row = {"id": case_id, "episodes": episodes, "execution_manifest_sha256": identity}
        with target.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, allow_nan=False) + "\n")
    rows = [json.loads(line) for line in target.read_bytes().splitlines()]
    report = {
        "schema": "diagnostic-episode-smoke-report-v1",
        "scope": "Six authored fixtures with complete handwritten hypothesis tables; not natural bugs, calibrated diagnosis or generalization.",
        "execution_manifest_sha256": identity,
        "episodes_sha256": digest(target.read_bytes()),
        "cases": len(rows),
        "policies": {
            name: {
                "episodes": len(rows),
                "single_consistent": sum(
                    r["episodes"][name]["stop"] == "single_consistent_hypothesis" for r in rows
                ),
                "mean_actions": sum(len(r["episodes"][name]["steps"]) for r in rows) / len(rows),
                "seconds": sum(r["episodes"][name]["seconds"] for r in rows),
            }
            for name in ("cheapest", "gini")
        },
        "training_eligible": False,
    }
    write_json(args.out / "report.json", report)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
