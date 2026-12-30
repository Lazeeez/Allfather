import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

RANKER = ROOT / "web" / "src" / "assets" / "ranker.json"
CONFIDENCE = ROOT / "web" / "src" / "assets" / "confidence.json"
API = "https://api.github.com"
SITE = "https://allfather.dev"
MARK = "<!-- allfather-action -->"
ISSUE_CHARS = 4000


def github(path: str, token: str, method: str = "GET", body: dict | None = None):
    request = urllib.request.Request(
        f"{API}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "allfather-action",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"null")


def rank(
    repo: str, sha: str, text: str, top: int
) -> tuple[list[str], list[str], int, float | None]:
    import browser_ltr as bl

    from allfather.rank.browser import extract, predict_many

    ranker = json.loads(RANKER.read_text(encoding="utf-8"))
    bl.MULTILANG = bool(ranker["meta"].get("multilang"))
    snaps = bl.Snapshots()
    try:
        fn, M, names = snaps.get(repo, sha)
        lex, title_lex, code_lex, sem, tsem, m, _ = snaps.signals(fn, M, text)
        rows, X = extract(fn, lex, title_lex, code_lex, m, names, sem, tsem)
        if rows is None or not len(rows):
            return [], [], len(fn.ids), None
        scores = predict_many(ranker["semantic"], X)
        ranked = [fn.ids[rows[i]] for i in bl.order(scores)]
        sure = None
        from allfather.rank.confidence import MIN_CHARS

        if CONFIDENCE.exists() and len(text.strip()) >= MIN_CHARS:
            from allfather.rank.confidence import confidence_features, predict_confidence

            model = json.loads(CONFIDENCE.read_text(encoding="utf-8"))
            sure = float(predict_confidence(model, confidence_features(scores, X, len(text)))[0])
    finally:
        snaps.close()
    files = list(dict.fromkeys(u.split("::", 1)[0] for u in ranked))
    return ranked[:top], files[:top], len(fn.ids), sure


def _md_cell(value: str) -> str:
    return (
        str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")
    )


def rank_workspace(
    workspace: Path, text: str, top: int
) -> tuple[list[dict], list[str], int, float | None, str | None]:
    from allfather.local import LocalEngine

    with LocalEngine(workspace, assets_dir=RANKER.parent) as engine:
        res = engine.locate(text, top_k_results=top)
    hits = [
        {
            "id": h.id,
            "path": h.path,
            "qualname": h.qualname,
            "start_line": h.start_line,
            "end_line": h.end_line,
            "reasons": list(h.reasons),
            "why": [f"{lbl} ({val:+.2f})" for lbl, val in h.why[:2]],
        }
        for h in res.hits
    ]
    files = [f.path for f in res.files[:top]]
    return hits, files, res.units_indexed, res.diagnostics.confidence, res.diagnostics.guidance


def comment(
    repo: str,
    sha: str,
    issue_text: str,
    functions: list[str] | list[dict],
    files: list[str],
    units: int,
    sure: float | None = None,
    guidance: str | None = None,
) -> str:
    blob = f"https://github.com/{repo}/blob/{sha}"
    structured = bool(functions and isinstance(functions[0], dict))
    lines = [
        MARK,
        f"**Allfather** searched {units:,} functions in `{repo}` at `{sha[:7]}` for this issue. Most likely places to change:",
        "",
        "| # | Function | File | Signals |" if structured else "| # | Function | File |",
        "|---|---|---|---|" if structured else "|---|---|---|",
    ]
    for i, item in enumerate(functions, 1):
        if isinstance(item, dict):
            path = item["path"]
            name = _md_cell(item["qualname"])
            span = f"#L{item['start_line']}-L{item['end_line']}"
            sig = _md_cell(
                ", ".join(item.get("reasons") or item.get("why") or ["lexical/semantic match"])
            )
            lines.append(
                f"| {i} | `{name}` | [{_md_cell(path)}:{item['start_line']}]({blob}/{urllib.parse.quote(path)}{span}) | {sig} |"
            )
        else:
            path, name = item.split("::", 1)
            lines.append(
                f"| {i} | `{_md_cell(name)}` | [{_md_cell(path)}]({blob}/{urllib.parse.quote(path)}) |"
            )
    if sure is not None:
        level = "High" if sure >= 0.8 else "Medium" if sure >= 0.5 else "Low"
        tip = (
            f" {guidance}"
            if guidance
            else (
                " Adding the stack trace, the error message or the name of a function involved usually helps."
                if sure < 0.5
                else ""
            )
        )
        lines += [
            "",
            f"**{level} confidence:** {round(sure * 100)}% chance a function the fix changes is in Allfather's top 10."
            + tip,
        ]
    lines += [
        "",
        "Files: " + ", ".join(f"[`{f}`]({blob}/{urllib.parse.quote(f)})" for f in files),
        "",
    ]
    query = (
        urllib.parse.urlencode({"repo": repo})
        + "#"
        + urllib.parse.urlencode({"q": issue_text[:500]})
    )
    lines.append(
        f"<sub>Ranked by the same models as [allfather.dev]({SITE}) (keywords, what the issue names, and meaning; no GPU), "
        f"[open this search there]({SITE}/search?{query}) to see why each ranks where it does. "
        "Nothing about this issue is stored externally.</sub>"
    )
    return "\n".join(lines)


def pr_impact_comment(
    repo: str, sha: str, pr_number: int, impact: dict, *, warning: str | None = None
) -> str:
    """Render a zero-LLM-cost PR blast-radius, co-change risk, and test-selection review comment."""
    blob = f"https://github.com/{repo}/blob/{sha}"
    changed = impact.get("changed_files") or []
    callers = impact.get("impacted_callers") or []
    importers = impact.get("impacted_importers") or []
    forgotten = impact.get("likely_forgotten_co_changes") or []
    tests = impact.get("recommended_tests") or []
    lines = [
        MARK,
        f"**Allfather PR Impact** analyzed **{len(changed)}** changed file(s) in `{repo}` at `{sha[:7]}` (zero LLM cost, `{impact.get('query_ms', 0):.0f} ms`).",
        "",
    ]
    if warning:
        lines += [f"> **Warning:** {warning}", ""]
    if forgotten:
        lines += [
            "### Likely Forgotten Co-Changes (Git History)",
            "| File | Co-changed with | Shared commits | Confidence |",
            "|---|---|---|---|",
        ]
        for f in forgotten[:6]:
            p = f["path"]
            lines.append(
                f"| [`{_md_cell(p)}`]({blob}/{urllib.parse.quote(p)}) | `{_md_cell(f['co_changed_with'])}` "
                f"| {f['shared_commits']} | {round(f['confidence'] * 100)}% |"
            )
        lines.append("")
    if callers:
        lines += [
            "### Impacted Callers",
            "| Caller | File | Calls modified symbol(s) |",
            "|---|---|---|",
        ]
        for c in callers[:8]:
            p = c["path"]
            ln = c.get("start_line", 1)
            calls = _md_cell(", ".join(f"`{s}`" for s in (c.get("calls_modified") or [])[:2]))
            lines.append(
                f"| `{_md_cell(c['id'].split('::', 1)[-1])}` | [{_md_cell(p)}:{ln}]({blob}/{urllib.parse.quote(p)}#L{ln}) | {calls} |"
            )
        lines.append("")
    if importers:
        lines.append(
            "**Impacted importers:** "
            + ", ".join(
                f"[`{imp['path']}`]({blob}/{urllib.parse.quote(imp['path'])})"
                for imp in importers[:8]
            )
        )
        lines.append("")
    if tests:
        lines += ["### Recommended Tests to Run"]
        for t in tests[:8]:
            p = t["path"]
            why = "; ".join(t.get("reasons") or [])
            lines.append(
                f"- [`{p}`]({blob}/{urllib.parse.quote(p)})" + (f" — {why}" if why else "")
            )
        lines.append("")
    if not (forgotten or callers or importers or tests):
        lines.append("No downstream callers, co-change risks, or impacted test suites detected.")
        lines.append("")
    lines.append(
        f"<sub>Computed offline by [Allfather]({SITE}/{repo}/pull/{pr_number}) from AST call/import graphs and Git co-change history.</sub>"
    )
    return "\n".join(lines)


def _write_step_summary(body: str) -> bool:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return False
    try:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write("\n" + body + "\n")
        return True
    except OSError:
        return False


def _upsert_comment(repo: str, number: int, body: str, token: str) -> bool:
    try:
        existing = github(f"/repos/{repo}/issues/{number}/comments?per_page=100", token)
        mine = next((c for c in existing if MARK in (c.get("body") or "")), None)
        if mine:
            github(f"/repos/{repo}/issues/comments/{mine['id']}", token, "PATCH", {"body": body})
        else:
            github(f"/repos/{repo}/issues/{number}/comments", token, "POST", {"body": body})
        return True
    except urllib.error.HTTPError as err:
        print(
            f"warning: unable to post comment on {repo}#{number} (HTTP {err.code}; "
            "common on read-only fork PR tokens) — falling back to GITHUB_STEP_SUMMARY",
            file=sys.stderr,
        )
        if not _write_step_summary(body):
            print(body)
        return False


def _check_shallow_diff_warning(workspace: Path, base_ref: str | None) -> str | None:
    shallow = subprocess.run(
        ["git", "rev-parse", "--is-shallow-repository"],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    )
    is_shallow = shallow.returncode == 0 and shallow.stdout.strip() == "true"
    if base_ref:
        probe = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}"],
            cwd=workspace,
            capture_output=True,
            check=False,
        )
        if probe.returncode != 0:
            return (
                f"Base commit `{base_ref}` is not present in the local checkout"
                + (" (shallow clone detected)" if is_shallow else "")
                + ". Configure `actions/checkout` with `fetch-depth: 0` so Allfather can compute PR diff impact and Git co-change history."
            )
    elif is_shallow:
        return (
            "Shallow clone detected (`fetch-depth: 1`). Configure `actions/checkout` with "
            "`fetch-depth: 0` so Allfather can compute PR diff impact and Git co-change history."
        )
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--issue", type=int)
    ap.add_argument("--pr", type=int, help="pull request number for blast-radius impact review")
    ap.add_argument("--base-ref", help="base git ref or SHA for PR diff impact (e.g. origin/main)")
    ap.add_argument("--sha", required=True)
    ap.add_argument("--workspace", type=Path, help="local checked-out repository directory")
    ap.add_argument("--text")
    ap.add_argument("--top", type=int, default=int(os.environ.get("ALLFATHER_TOP", "5")))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    token = os.environ.get("GITHUB_TOKEN", "")

    if args.pr:
        if not args.workspace or not args.workspace.is_dir():
            sys.exit("--pr mode requires --workspace pointing to a local checkout")
        from allfather.local import LocalEngine

        warning = _check_shallow_diff_warning(args.workspace, args.base_ref)
        ref = f"{args.base_ref}...HEAD" if args.base_ref else "HEAD~1"
        with LocalEngine(args.workspace, assets_dir=RANKER.parent, use_semantic=False) as engine:
            try:
                impact = engine.diff_impact(ref=ref, depth=2, limit=15)
            except ValueError as err:
                warning = warning or (
                    f"Unable to diff `{ref}` ({err}). Configure `actions/checkout` with "
                    "`fetch-depth: 0` so Allfather can compute PR diff impact."
                )
                impact = {
                    "ref": ref,
                    "changed_files": [],
                    "impacted_callers": [],
                    "impacted_importers": [],
                    "likely_forgotten_co_changes": [],
                    "recommended_tests": [],
                    "query_ms": 0.0,
                }
        if warning:
            print(f"warning: {warning}", file=sys.stderr)
        body = pr_impact_comment(args.repo, args.sha, args.pr, impact, warning=warning)
        if args.dry_run or not token:
            print(body)
            return 0
        if _upsert_comment(args.repo, args.pr, body, token):
            print(f"commented PR impact on {args.repo}#{args.pr}")
        return 0

    if args.text is None:
        if not args.issue or not token:
            sys.exit("give --text, or --issue with GITHUB_TOKEN set")
        issue = github(f"/repos/{args.repo}/issues/{args.issue}", token)
        if issue.get("pull_request"):
            print("a pull request, not an issue: nothing to do")
            return 0
        args.text = f"{issue['title']}\n\n{(issue.get('body') or '')[:ISSUE_CHARS]}"
    guidance = None
    if args.workspace and args.workspace.is_dir():
        functions, files, units, sure, guidance = rank_workspace(
            args.workspace, args.text, args.top
        )
    else:
        functions, files, units, sure = rank(args.repo, args.sha, args.text, args.top)
    if not functions:
        print("no functions to rank in this repository")
        return 0
    body = comment(args.repo, args.sha, args.text, functions, files, units, sure, guidance)
    if args.dry_run or not args.issue:
        print(body)
        return 0
    if _upsert_comment(args.repo, args.issue, body, token):
        print(f"commented on {args.repo}#{args.issue}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
