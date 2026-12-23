import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import live_readme  # noqa: E402

LEVEL = {"hit@10": 0.5, "hit@10_ci95": [0.4, 0.6]}
METRICS = {
    "bugs": 1234,
    "projects": 7,
    "function": LEVEL,
    "file": LEVEL,
    "merged": ["2026-10-08", "2026-12-21"],
}
SUMMARY = {
    "all_time": METRICS,
    "all_time_new_projects": METRICS,
    "all_time_trained_projects": {"bugs": 0, "projects": 0},
    "last_30_days": METRICS,
    "last_30_days_by_language": {"rust": {k: v for k, v in METRICS.items() if k != "file"}},
}


def test_block_reports_counts_and_intervals():
    text = live_readme.render(SUMMARY)
    row = "| All bugs so far | 1,234 | 7 | 50.0% [40.0, 60.0] | 50.0% [40.0, 60.0] |"
    assert row in text
    assert "from 2026-10-08 to 2026-12-21" in text
    assert "| Last 30 days, Rust | 1,234 | 7 | 50.0% [40.0, 60.0] |  |" in text
    assert "never trained on" in text
    assert "Projects the rankers trained on" not in text  # no bugs yet, so no row


def test_only_the_block_changes_and_a_second_run_is_a_no_op():
    page = f"above\n{live_readme.START}\nold\n{live_readme.END}\nbelow\n"
    once = live_readme.replace_block(page, SUMMARY)
    assert once.startswith("above\n") and once.endswith("\nbelow\n") and "old" not in once
    assert live_readme.replace_block(once, SUMMARY) == once


def test_missing_markers_fail_loudly():
    with pytest.raises(ValueError):
        live_readme.replace_block("no markers", SUMMARY)


def test_committed_readme_matches_the_committed_summary():
    summary = json.loads(live_readme.SUMMARY.read_text(encoding="utf-8"))
    text = live_readme.README.read_text(encoding="utf-8")
    assert live_readme.replace_block(text, summary) == text
