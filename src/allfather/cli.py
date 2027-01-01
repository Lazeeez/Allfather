from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

DEFAULT_CACHE = Path(".cache/repos")
DEFAULT_GOLD_DIR = Path("data/gold")
DATASET_NAMES = ["lite", "verified", "full", "rebench"]
HOLDOUT = "holdout"
EVALUATION_ONLY = [HOLDOUT, "postcutoff", "fresh"]


def _gold_path(dataset: str, split: str) -> Path:
    if dataset == HOLDOUT:
        from allfather.eval.holdout import GOLD

        return GOLD
    return DEFAULT_GOLD_DIR / f"swebench_{dataset}_{split}.jsonl"


def cmd_gold(args: argparse.Namespace) -> None:
    from allfather.eval.dataset import load_instances
    from allfather.eval.ground_truth import build_gold, write_gold
    from allfather.repos import RepoCache

    instances = load_instances(args.dataset, args.split)
    if args.repo:
        instances = [i for i in instances if i.repo == args.repo]
    if args.limit:
        instances = instances[: args.limit]
    start = time.perf_counter()
    entries = build_gold(instances, RepoCache(args.cache), workers=args.workers)
    out = args.out or _gold_path(args.dataset, args.split)
    if args.dataset == HOLDOUT and out.exists():
        sys.exit(f"{out} exists; the holdout's ground truth is built once")
    write_gold(entries, out)
    n = len(entries)
    stats = {
        "instances": n,
        "seconds": round(time.perf_counter() - start, 1),
        "with_function_target": sum(bool(e.functions) for e in entries),
        "module_level_only": sum(
            bool(e.module_level_files) and not e.functions and not e.classes for e in entries
        ),
        "multi_file": sum(len(e.files) > 1 for e in entries),
        "with_added_files": sum(bool(e.added_files) for e in entries),
        "errors": sum(bool(e.errors) for e in entries),
        "avg_files": round(sum(len(e.files) for e in entries) / max(n, 1), 2),
        "avg_functions": round(sum(len(e.functions) for e in entries) / max(n, 1), 2),
        "by_repo": dict(Counter(e.repo for e in entries).most_common()),
    }
    print(json.dumps(stats, indent=2))
    print(f"wrote {out}")


def _progress(done: int, total: int) -> None:
    if done == total or done % 10 == 0:
        print(f"\r  {done}/{total}", end="\n" if done == total else "", file=sys.stderr)


def _load_eval_set(args: argparse.Namespace):
    """Gold entries and issue texts, minus any dataset named in --exclude.

    Tuning on SWE-bench Verified with `--exclude lite` leaves 407 issues from the same repos
    that share no instance with the Lite test set, which keeps reported numbers held out.
    """
    from allfather.eval.dataset import load_instances
    from allfather.eval.ground_truth import read_gold

    gold = read_gold(args.gold or _gold_path(args.dataset, args.split))
    if args.repo:
        gold = [g for g in gold if g.repo == args.repo]
    for name in args.exclude or []:
        held_out = {g.instance_id for g in read_gold(_gold_path(name, "test"))}
        gold = [g for g in gold if g.instance_id not in held_out]
    queries = {i.instance_id: i.problem_statement for i in load_instances(args.dataset, args.split)}
    return gold, queries


def _load_holdout(args: argparse.Namespace):
    from allfather.eval import holdout
    from allfather.eval.ground_truth import read_gold

    if args.repo or args.exclude or args.gold or args.out:
        sys.exit("the holdout is evaluated whole: no --repo, --exclude, --gold or --out")
    try:
        queries, seal = holdout.unseal(args.config, args.unseal, args.level, args.retriever)
    except holdout.HoldoutRefused as refusal:
        sys.exit(f"refused: {refusal}")
    gold = [g for g in read_gold(holdout.GOLD) if g.instance_id in queries]
    return gold, queries, seal


def cmd_eval(args: argparse.Namespace) -> None:
    from allfather.eval.runner import RETRIEVERS, run_eval

    seal = None
    if args.dataset == HOLDOUT:
        gold, queries, seal = _load_holdout(args)
    else:
        gold, queries = _load_eval_set(args)
    retriever = RETRIEVERS[args.retriever]()
    report = run_eval(retriever, gold, queries, ks=args.k, level=args.level, progress=_progress)
    from allfather.eval.provenance import provenance

    models = sorted(Path("models").rglob("*.txt")) if args.retriever.startswith("ltr") else []
    if "-ce" in args.retriever:
        models += sorted(Path("models").rglob("reranker*.json"))
        models += sorted(Path("models").glob("ce_adapter*/adapter_model.safetensors"))
    report["provenance"] = provenance(models) | {
        "argv": sys.argv[1:],
        "gold_file": str(args.gold or _gold_path(args.dataset, args.split)),
        "fusion": str(getattr(retriever, "fusion", "")),
    }
    if seal:
        from allfather.eval import holdout

        args.out = holdout.result_path(seal["config"], args.level)
        report["holdout"] = seal
        holdout.record(
            seal["config"],
            args.retriever,
            args.level,
            len(gold),
            seal["issues_created_on_or_after"],
        )

    out = (
        args.out
        or Path("results") / f"{args.retriever}_{args.level}_{args.dataset}_{args.split}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary = {k: v for k, v in report["summary"].items() if k != "by_repo"}
    print(json.dumps(summary, indent=2))
    print(f"wrote {out}")


def cmd_run(args: argparse.Namespace) -> None:
    from allfather.eval import runs

    try:
        if args.fetch_only:
            print(json.dumps(runs.fetch(args.manifest), indent=2))
            return
        if not args.out:
            sys.exit("--out is required unless --fetch-only is given")
        record = runs.execute(args.manifest, args.out, args.local)
    except runs.RunRefused as refusal:
        sys.exit(f"refused: {refusal}")
    print(json.dumps({k: v for k, v in record.items() if k != "provenance"}, indent=2))
    print(f"wrote {args.out}")


def cmd_import_run(args: argparse.Namespace) -> None:
    from allfather.eval import runs

    try:
        out = runs.import_run(args.run, args.label)
    except runs.RunRefused as refusal:
        sys.exit(f"refused: {refusal}")
    summary = json.loads(out.read_text(encoding="utf-8"))["summary"]
    print(json.dumps(summary, indent=2))
    print(f"wrote {out}")


def _print_table(rows) -> None:
    rows = sorted(rows, key=lambda r: (r[1]["recall@10"], r[1]["mrr"]), reverse=True)
    print(f"{'setting':<48}{'r@1':>7}{'r@5':>7}{'r@10':>7}{'mrr':>7}")
    for label, m in rows:
        print(
            f"{label!s:<48}{m['recall@1']:>7.3f}{m['recall@5']:>7.3f}"
            f"{m['recall@10']:>7.3f}{m['mrr']:>7.3f}"
        )


def cmd_tune(args: argparse.Namespace) -> None:
    gold, queries = _load_eval_set(args)
    if args.what == "fusion":
        from allfather.eval.tune import tune_fusion
        from allfather.search.dense import FusionParams, SentenceEncoder
        from allfather.search.retriever import HybridRetriever

        grid = [FusionParams("rrf", w, k) for k in (10, 30, 60, 100) for w in (0.3, 0.5, 0.7)]
        grid += [FusionParams("zsum", w) for w in (0.2, 0.35, 0.5, 0.65, 0.8)]
        retriever = HybridRetriever(SentenceEncoder(), exclude_tests=True)
        if args.paths:
            from allfather.search.path_aware import PathAwareRetriever

            retriever = PathAwareRetriever(SentenceEncoder())
        _print_table(tune_fusion(retriever, gold, queries, grid, args.level, progress=_progress))
        return

    from allfather.eval.tune import tune_expansion
    from allfather.search.graph import ExpandParams
    from allfather.search.retriever import BM25Retriever

    grid = [ExpandParams()] + [
        ExpandParams(alpha, callers, seeds, indegree_power)
        for alpha in (0.05, 0.1, 0.25, 0.5)
        for callers in (0.0, 0.5)
        for seeds in (1, 5, 20)
        for indegree_power in (0.0, 0.5)
    ]
    retriever = BM25Retriever(tokenizer=args.tokenizer, exclude_tests=args.exclude_tests)
    _print_table(tune_expansion(retriever, gold, queries, grid, progress=_progress))


def cmd_ltr(args: argparse.Namespace) -> None:
    """Learn to rank: build features (cached), cross-validate and train both levels."""
    from allfather.eval.runner import DEV_SELECTED_FUSION
    from allfather.rank.features import FeatureExtractor
    from allfather.rank.ltr import LEVELS, RankingData, build_ranking_data, cross_validate, train
    from allfather.search.dense import SentenceEncoder
    from allfather.search.retriever import HybridRetriever

    gold, queries = _load_eval_set(args)
    stem = f"results/ltr_features_{args.dataset}_minus_{'_'.join(args.exclude)}"
    if args.paths:
        stem += "_paths"
    paths = {level: Path(f"{stem}_{level}.npz") for level in LEVELS}
    data = {level: RankingData.load(p) for level, p in paths.items()}
    if any(d is None for d in data.values()):
        from allfather.rank.ltr import issue_memory

        retriever = HybridRetriever(SentenceEncoder(), fusion=DEV_SELECTED_FUSION)
        if args.paths:
            from allfather.search.path_aware import PathAwareRetriever

            retriever = PathAwareRetriever(SentenceEncoder(), fusion=DEV_SELECTED_FUSION)
        extractor = FeatureExtractor(retriever, DEV_SELECTED_FUSION, memory=issue_memory(retriever))
        data = build_ranking_data(extractor, gold, queries, _progress)
        retriever.close()
        for level, d in data.items():
            d.save(paths[level])
    for level, (names, baseline, model_path) in LEVELS.items():
        if args.paths:
            model_path = model_path.parent / "paths" / model_path.name
        d = data[level]
        print(f"{level}: {len(d.group)} queries, {len(d.y)} candidates, {int(d.y.sum())} gold")
        rounds, cv, base = cross_validate(d, baseline, names, folds=args.folds)
        print(f"{'5-fold CV':<22}{'r@1':>8}{'r@5':>8}{'r@10':>8}{'mrr':>8}")
        for label, m in (("hybrid (baseline)", base), (f"LTR ({rounds} rounds)", cv)):
            print(
                f"{label:<22}{m['recall@1']:>8.3f}{m['recall@5']:>8.3f}"
                f"{m['recall@10']:>8.3f}{m['mrr']:>8.3f}"
            )
        meta = {"trained_on": f"{args.dataset} minus {args.exclude}", "cv": cv, "cv_baseline": base}
        train(d, rounds, names, model_path, meta)
        d.save(paths[level])  # now with out-of-fold scores, for mining reranker negatives
        print(f"wrote {model_path}")


def cmd_ce_train(args: argparse.Namespace) -> None:
    """Fine-tune the cross-encoder reranker on training issues, minus a validation split."""
    from allfather.eval.runner import DEV_SELECTED_FUSION
    from allfather.rank.ce_train import (
        build_ce_data,
        build_ce_data_from_ltr,
        train_cross_encoder,
        validation_split,
    )
    from allfather.rank.ltr import RankingData
    from allfather.search.dense import SentenceEncoder
    from allfather.search.retriever import HybridRetriever

    gold, queries = _load_eval_set(args)
    val = validation_split([g.instance_id for g in gold if g.functions or g.classes])
    if args.data.exists():
        records = [json.loads(line) for line in args.data.open(encoding="utf-8")]
    else:
        retriever = HybridRetriever(SentenceEncoder(), fusion=DEV_SELECTED_FUSION)
        stem = f"results/ltr_features_{args.dataset}_minus_{'_'.join(args.exclude)}"
        ltr = RankingData.load(Path(f"{stem}_function.npz"))
        if args.negatives == "ltr" and ltr is not None and ltr.oof is not None:
            records = build_ce_data_from_ltr(retriever, ltr, gold, queries, progress=_progress)
        else:
            records = build_ce_data(
                retriever, DEV_SELECTED_FUSION, gold, queries, progress=_progress
            )
        retriever.close()
        args.data.parent.mkdir(parents=True, exist_ok=True)
        with args.data.open("w", encoding="utf-8", newline="\n") as fh:
            for r in records:
                fh.write(json.dumps(r) + "\n")
    train_records = [r for r in records if r["qid"] not in val]
    if args.limit:
        train_records = train_records[: args.limit]
    print(f"{len(train_records)} training issues, {len(val)} held out for validation")
    if args.distill_from:
        # Soft labels from the current ensemble, cached next to the training data.
        from allfather.rank.ce_train import score_teacher
        from allfather.rank.cross_encoder import CrossEncoderEnsemble

        cache = args.data.with_name(args.data.stem + "_teacher.jsonl")
        if cache.exists():
            scored = {r["qid"]: r["teacher"] for r in map(json.loads, cache.open(encoding="utf-8"))}
            for r in train_records:
                if r["qid"] in scored:
                    r["teacher"] = scored[r["qid"]]
        if any("teacher" not in r for r in train_records):
            recipe = json.loads(args.distill_from.read_text(encoding="utf-8"))
            teacher = CrossEncoderEnsemble([Path(a) for a in recipe["adapters"]])
            score_teacher(train_records, teacher)
            del teacher
            with cache.open("w", encoding="utf-8", newline="\n") as fh:
                for r in train_records:
                    fh.write(json.dumps({"qid": r["qid"], "teacher": r["teacher"]}) + "\n")
    train_cross_encoder(
        train_records, args.out, epochs=args.epochs, group=args.group, lr=args.lr,
        distill=args.distill if args.distill_from else 0.0, base=args.base, full=args.full,
    )  # fmt: skip
    print(f"wrote {args.out}")


def cmd_ce_tune(args: argparse.Namespace) -> None:
    from allfather.eval.runner import DEV_SELECTED_FUSION
    from allfather.rank.ce_tune import save_choice, tune_cross_encoder
    from allfather.rank.cross_encoder import CrossEncoderEnsemble
    from allfather.rank.ltr import LEVELS, RankingData
    from allfather.search.dense import SentenceEncoder
    from allfather.search.retriever import HybridRetriever

    gold, queries = _load_eval_set(args)
    stem = f"results/ltr_features_{args.dataset}_minus_{'_'.join(args.exclude)}"
    data = {level: RankingData.load(Path(f"{stem}_{level}.npz")) for level in LEVELS}
    if any(d is None for d in data.values()):
        raise SystemExit("LTR features are missing or stale; run `allfather ltr` first")
    retriever = HybridRetriever(SentenceEncoder(), fusion=DEV_SELECTED_FUSION)
    ce = CrossEncoderEnsemble(args.adapter)
    result = tune_cross_encoder(
        retriever, DEV_SELECTED_FUSION, ce, gold, queries, data, progress=_progress
    )
    retriever.close()
    for level in ("function", "file"):
        print(f"\n{level} (validation, {result['validation_issues']} issues)")
        print(f"{'setting':<24}{'r@1':>8}{'r@5':>8}{'r@10':>8}{'mrr':>8}")
        for r in sorted(result[level], key=lambda r: -r["mrr"]):
            print(
                f"{str(r['setting']):<24}{r['recall@1']:>8.3f}{r['recall@5']:>8.3f}"
                f"{r['recall@10']:>8.3f}{r['mrr']:>8.3f}"
            )
    save_choice(result, args.out, args.adapter)
    print(f"wrote {args.out}")
    print(f"chosen: {result['chosen_function']} (function), {result['chosen_file']} (file)")


def cmd_dense_train(args: argparse.Namespace) -> None:
    """Fine-tune the embedding model on training issues; report a held-out proxy score."""
    from allfather.rank.ce_train import validation_split
    from allfather.search.dense import SentenceEncoder
    from allfather.search.dense_train import hard_negative_mrr, train_embedder

    records = [json.loads(line) for line in args.data.open(encoding="utf-8")]
    val = validation_split([r["qid"] for r in records])
    train_records = [r for r in records if r["qid"] not in val]
    val_records = [r for r in records if r["qid"] in val]
    if not args.skip_train:
        print(f"{len(train_records)} training issues, {len(val_records)} held out")
        train_embedder(train_records, args.out, epochs=args.epochs, batch=args.batch, lr=args.lr)
    for label, adapter in (("base", None), ("fine-tuned", args.out)):
        enc = SentenceEncoder(adapter=adapter)
        m = hard_negative_mrr(enc, val_records)
        print(
            f"{label:<11} gold vs 20 hardest negatives: MRR {m['mrr']:.3f}  hit@1 {m['hit@1']:.3f}"
        )
        del enc


def cmd_compare(args: argparse.Namespace) -> None:
    from allfather.eval.metrics import metric_values, paired_bootstrap, score

    runs = [json.loads(p.read_text(encoding="utf-8")) for p in (args.a, args.b)]
    rows = [{r["instance_id"]: r for r in run["per_instance"]} for run in runs]
    common = sorted(rows[0].keys() & rows[1].keys())
    names = [run["summary"]["retriever"] for run in runs]
    ks = sorted({int(m.split("@")[1]) for m in args.metrics if "@" in m} | {1})
    print(f"{names[0]} -> {names[1]} on {len(common)} shared queries\n")
    print(f"{'metric':<12}{'A':>8}{'B':>8}{'delta':>9}{'95% CI':>20}{'p':>8}{'W/L':>9}")
    for metric in args.metrics:
        vals = [
            metric_values(
                [score(rows[i][q]["ranked"], rows[i][q]["gold"], ks) for q in common], metric
            )
            for i in (0, 1)
        ]
        d = paired_bootstrap(vals[0], vals[1])
        ci = f"[{d.ci95[0]:+.3f}, {d.ci95[1]:+.3f}]"
        print(
            f"{metric:<12}{vals[0].mean():>8.3f}{vals[1].mean():>8.3f}{d.delta:>+9.3f}"
            f"{ci:>20}{d.p_value:>8.3f}{f'{d.wins}/{d.losses}':>9}"
        )


def cmd_search(args: argparse.Namespace) -> None:
    from allfather.repos import RepoCache
    from allfather.search.retriever import BM25Retriever, Query

    cache = RepoCache(args.cache)
    commit = args.commit
    if commit is None:
        from allfather.repos import _git

        commit = _git(["rev-parse", "HEAD"], cwd=cache.ensure_mirror(args.repo)).decode().strip()
    retriever = BM25Retriever(tokenizer=args.tokenizer, exclude_tests=args.no_tests, cache=cache)
    q = Query("adhoc", args.repo, commit, " ".join(args.query))
    t0 = time.perf_counter()
    retriever.prepare(q, args.level)
    t1 = time.perf_counter()
    ranked = retriever.retrieve(q, args.level, args.k)
    t2 = time.perf_counter()
    print(
        f"{args.repo}@{commit[:10]}  index {1000 * (t1 - t0):.0f} ms  query {1000 * (t2 - t1):.1f} ms"
    )
    for i, item in enumerate(ranked, start=1):
        print(f"{i:>3}. {item}")


def _output_format(args: argparse.Namespace) -> str:
    if getattr(args, "json", False):
        return "json"
    return getattr(args, "format", "text") or "text"


def _print_locate_vimgrep(hits: list[dict]) -> None:
    for h in hits:
        path = h["path"]
        line = int(h.get("start_line") or 1)
        qual = h.get("qualname") or ""
        score = h.get("score")
        reasons = ", ".join(h.get("reasons") or ())
        suffix = f" [{reasons}]" if reasons else ""
        sc = f" (score={score})" if score is not None else ""
        print(f"{path}:{line}:1:{qual}{sc}{suffix}")


def _format_why_items(why_items: Any) -> str:
    parts: list[str] = []
    for w in (why_items or ())[:2]:
        if isinstance(w, dict):
            label = w.get("label", "")
            val = float(w.get("contribution", 0.0))
        elif isinstance(w, (list, tuple)) and len(w) >= 2:
            label, val = w[0], float(w[1])
        else:
            continue
        parts.append(f"{label} {val:+.2f}")
    return ", ".join(parts)


def _print_locate_text(data: dict, *, files_only: bool = False) -> None:
    if data.get("federated") or "diagnostics" not in data:
        repos = ", ".join(data.get("repos") or ()) or "federated"
        print(f"Federated locate ({repos})\n")
        for i, hit in enumerate(data.get("hits") or (), start=1):
            why = _format_why_items(hit.get("why"))
            repo_prefix = f"[{hit['repo']}] " if hit.get("repo") else ""
            meta = f"  [{', '.join(hit['reasons'])}]" if hit.get("reasons") else ""
            print(
                f"{i:>2}. {repo_prefix}{hit['path']}:{hit['start_line']}-{hit['end_line']}  "
                f"{hit['qualname']}{meta}"
            )
            if why:
                print(f"      why: {why}")
        return
    d = data["diagnostics"]
    conf_val = d.get("confidence")
    conf = (
        f"{d['confidence_band']} ({round(conf_val * 100)}%)"
        if conf_val is not None
        else "too_short"
    )
    print(
        f"{data['root']}  [{data['stage']}]  {data['files_indexed']} files / {data['units_indexed']} units  "
        f"index {data['index_ms']:.0f} ms  query {data['query_ms']:.1f} ms"
    )
    print(f"confidence: {conf}  |  {d['guidance']}\n")
    if files_only:
        for i, fh in enumerate(data.get("files") or (), start=1):
            fns = ", ".join((fh.get("functions") or ())[:3])
            print(f"{i:>2}. {fh['path']}" + (f"  ({fns})" if fns else ""))
        return
    for i, hit in enumerate(data.get("hits") or (), start=1):
        why = _format_why_items(hit.get("why"))
        meta = f"  [{', '.join(hit['reasons'])}]" if hit.get("reasons") else ""
        print(
            f"{i:>2}. {hit['path']}:{hit['start_line']}-{hit['end_line']}  {hit['qualname']}{meta}"
        )
        if why:
            print(f"      why: {why}")
        if hit.get("callers") or hit.get("callees"):
            parts = []
            if hit.get("callers"):
                parts.append(f"callers: {', '.join(hit['callers'][:3])}")
            if hit.get("callees"):
                parts.append(f"callees: {', '.join(hit['callees'][:3])}")
            print(f"      {' | '.join(parts)}")
    if data.get("similar_commits"):
        print("\nSimilar past commits:")
        for c in data["similar_commits"][:4]:
            tag = "fix, " if c.get("is_fix") else ""
            print(f"  - {c['sha']} ({tag}{c['age_days']}d ago): {c['subject']}")
    if data.get("co_changes"):
        print("\nFrequently co-changed files:")
        for c in data["co_changes"][:4]:
            print(f"  - {c['path']}  ({c['shared_commits']}x with {c['with']})")
    if data.get("related_tests"):
        print("\nRelated tests:")
        for t in data["related_tests"][:4]:
            print(f"  - {t['path']}  ({'; '.join(t['reasons'])})")


def cmd_locate(args: argparse.Namespace) -> None:
    import os

    from allfather.daemon import try_daemon_call
    from allfather.local import (
        LocalEngine,
        default_assets_dir,
        default_reranker_adapter,
        format_context_pack,
    )
    from allfather.search.epzero_index import default_ann_mode
    from allfather.search.onnx_dense import default_onnx_model_dir

    query = " ".join(args.query)
    if args.file:
        query = Path(args.file).read_text(encoding="utf-8")
    if not query.strip():
        sys.exit("give a query string or --file")

    fmt = _output_format(args)
    can_use_daemon = (
        not getattr(args, "no_daemon", False)
        and not args.context_pack
        and not args.assets
        and not args.no_semantic
        and not args.rerank
        and not args.rerank_adapter
        and not args.onnx_model
        # These overrides are local to a request and absent from the daemon protocol.
        and args.ann is None
        and not os.environ.get("ALLFATHER_ANN")
        and not os.environ.get("ALLFATHER_ONNX_MODEL")
        and not args.boost_history
        and not args.cluster
    )
    if can_use_daemon:
        remote = try_daemon_call(
            args.path,
            "/locate",
            {
                "query": query,
                "top_k": args.k,
                "include_tests": args.include_tests,
                "scope": args.scope,
                "include_text": args.with_source,
                "listwise": args.listwise,
            },
            timeout=35.0 if args.listwise else 2.5,
        )
        if remote is not None and "hits" in remote:
            if fmt == "json":
                print(json.dumps(remote, indent=2))
            elif fmt == "vimgrep":
                _print_locate_vimgrep(remote["hits"])
            elif "diagnostics" in remote or remote.get("federated"):
                _print_locate_text(remote, files_only=args.files)
            else:
                print(json.dumps(remote, indent=2))
            return

    adapter = (
        args.rerank_adapter
        if args.rerank_adapter
        else (default_reranker_adapter() if args.rerank else None)
    )
    onnx_dir = args.onnx_model or default_onnx_model_dir()
    with LocalEngine(
        root=args.path,
        assets_dir=args.assets or default_assets_dir(),
        use_semantic=not args.no_semantic,
        rerank_adapter=adapter,
        rerank_depth=args.rerank_depth,
        onnx_model=onnx_dir,
        ann=getattr(args, "ann", None) or default_ann_mode(),
    ) as engine:
        res = engine.locate(
            query,
            top_k_results=args.k,
            include_tests=args.include_tests,
            scope=args.scope,
            include_text=args.context_pack or args.with_source,
            listwise=args.listwise,
            boost_history=args.boost_history,
            cluster=args.cluster,
        )
    if fmt == "json":
        print(json.dumps(res.to_dict(include_text=args.with_source), indent=2))
        return
    if args.context_pack:
        print(format_context_pack(res, query, max_functions=args.k))
        return
    if fmt == "vimgrep":
        _print_locate_vimgrep([h.to_dict(include_text=False) for h in res.hits])
        return
    _print_locate_text(res.to_dict(include_text=False), files_only=args.files)


def cmd_init(args: argparse.Namespace) -> None:
    from allfather.init_setup import run_init

    targets = args.target if args.target else None
    out = run_init(
        args.path,
        targets=targets,
        command=args.command_bin,
        watch=not args.no_watch,
        rerank=args.rerank,
        rules=args.rules,
        hook=args.hook,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(out, indent=2))
        return
    mode = "Dry run" if out["dry_run"] else "Configured"
    print(f"{mode} Allfather MCP in {out['root']} ({', '.join(out['targets'])}):")
    for f in out["files"]:
        print(f"  [{f['status']}] {f['target']:<9} -> {f['path']}")
    if out["rules"]:
        print(f"  [{out['rules']['status']}] rules     -> {out['rules']['path']}")
    if out.get("hook"):
        print(f"  [{out['hook']['status']}] hook      -> {out['hook']['path']}")


def cmd_hook(args: argparse.Namespace) -> None:
    from allfather.hooks import run_preturn_hook

    try:
        stdin_text: str | None = None
        if args.prompt is None and not sys.stdin.isatty():
            stdin_text = sys.stdin.read()
        res = run_preturn_hook(
            prompt=args.prompt,
            stdin_text=stdin_text,
            path=args.path,
            top_k=args.top_k,
            max_chars=args.max_chars,
            min_chars=args.min_chars,
            deadline_ms=args.deadline_ms,
            output_format=args.format,
            assets_dir=args.assets,
            use_semantic=not args.no_semantic,
            no_daemon=args.no_daemon,
        )
        output = res.get("output") or ""
        if output:
            print(output)
    except Exception:
        if getattr(args, "format", "claude") != "text":
            print("{}")


def cmd_serve(args: argparse.Namespace) -> None:
    from allfather.daemon import (
        WorkspaceHub,
        make_http_server,
        parse_repo_specs,
        register_daemon,
        unregister_daemon,
    )
    from allfather.local import default_reranker_adapter
    from allfather.search.epzero_index import default_ann_mode

    specs = args.repo or [str(args.path)]
    repos = parse_repo_specs(specs)
    adapter = (
        args.rerank_adapter
        if args.rerank_adapter
        else (default_reranker_adapter() if args.rerank else None)
    )
    hub = WorkspaceHub(
        repos,
        assets_dir=args.assets,
        use_semantic=not args.no_semantic,
        rerank_adapter=adapter,
        watch=args.watch,
        ann=getattr(args, "ann", None) or default_ann_mode(),
    )
    server = make_http_server(hub, host=args.host, port=args.port)
    url = f"http://{args.host}:{server.server_address[1]}"
    register_daemon(url, repos)
    print(
        f"Allfather daemon listening on {url} (repos: {', '.join(sorted(repos))})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        unregister_daemon(url)
        server.server_close()
        hub.close()


def cmd_query(args: argparse.Namespace) -> None:
    from allfather.daemon import try_daemon_call
    from allfather.local import LocalEngine, default_assets_dir

    query = " ".join(args.query)
    if not query.strip():
        sys.exit("give a structured code-search query")
    fmt = _output_format(args)
    res: dict | None = None
    if (
        not getattr(args, "no_daemon", False)
        and not args.assets
        and not args.no_semantic
        and not args.no_modules
    ):
        res = try_daemon_call(
            args.path,
            "/query",
            {
                "query": query,
                "top_k": args.k,
                "scope": args.scope,
                "regex": args.regex,
                "case_sensitive": args.case_sensitive,
            },
        )
    if res is None:
        with LocalEngine(
            root=args.path,
            assets_dir=args.assets or default_assets_dir(),
            use_semantic=not args.no_semantic,
        ) as engine:
            res = engine.search_code(
                query,
                top_k_results=args.k,
                scope=args.scope,
                regex=args.regex,
                case_sensitive=args.case_sensitive,
                include_modules=not args.no_modules,
            )
    if fmt == "json":
        print(json.dumps(res, indent=2))
        return
    if "error" in res:
        sys.exit(res["error"])
    if fmt == "vimgrep":
        for h in res["hits"]:
            matches = h.get("matches") or []
            if matches:
                for m in matches:
                    print(f"{h['path']}:{m['line']}:1:{m['text']}")
            else:
                first_line = (h.get("preview") or h["qualname"]).splitlines()[0].strip()
                print(f"{h['path']}:{h['start_line']}:1:{first_line}")
        return
    print(
        f"{res['total_matched']} matches  (index {res['index_ms']:.0f} ms, query {res['query_ms']:.1f} ms)\n"
    )
    for i, h in enumerate(res["hits"], start=1):
        print(
            f"{i:>2}. {h['path']}:{h['start_line']}-{h['end_line']}  {h['qualname']} ({h['kind']})"
        )
        for m in h["matches"][:2]:
            print(f"      L{m['line']}: {m['text']}")


def cmd_refs(args: argparse.Namespace) -> None:
    from allfather.daemon import try_daemon_call
    from allfather.local import LocalEngine, default_assets_dir

    fmt = _output_format(args)
    res: dict | None = None
    if not getattr(args, "no_daemon", False) and not args.assets and not args.scope:
        res = try_daemon_call(
            args.path,
            "/refs",
            {
                "symbol": args.symbol,
                "include_tests": not args.no_tests,
                "limit": args.limit,
            },
        )
    if res is None:
        with LocalEngine(
            root=args.path,
            assets_dir=args.assets or default_assets_dir(),
            use_semantic=False,
        ) as engine:
            res = engine.find_references(
                args.symbol,
                scope=args.scope,
                include_tests=not args.no_tests,
                limit=args.limit,
            )
    if fmt == "json":
        print(json.dumps(res, indent=2))
        return
    if fmt == "vimgrep":
        for r in res["references"]:
            text = r.get("snippet") or f"[{r['kind']}] {r['enclosing']}"
            print(f"{r['path']}:{r['line']}:1:{text}")
        return
    print(f"{res['total']} AST references to `{res['target_name']}` ({res['query_ms']:.1f} ms)\n")
    for r in res["references"]:
        print(f"  [{r['kind']:<10}] {r['path']}:{r['line']}  ({r['enclosing']})")
        if r["snippet"]:
            print(f"               {r['snippet']}")


def cmd_cochange(args: argparse.Namespace) -> None:
    from allfather.local import LocalEngine, default_assets_dir

    with LocalEngine(
        root=args.path,
        assets_dir=args.assets or default_assets_dir(),
        use_semantic=False,
    ) as engine:
        res = engine.co_change_neighbors(
            args.target, limit=args.limit, include_tests=not args.no_tests
        )
    if args.json:
        print(json.dumps(res, indent=2))
        return
    print(
        f"{res['path']}  (90d churn: {res['churn_90d']}, 365d churn: {res['churn_365d']}, "
        f"fix commits: {res['fix_churn_365d']})"
    )
    if res["co_changes"]:
        print("\nCo-changed files:")
        for c in res["co_changes"]:
            print(
                f"  - {c['path']}  (shared={c['shared_commits']}, conf={round(c['confidence'] * 100)}%)"
            )
    if res["imports"]:
        print(f"\nImports: {', '.join(res['imports'][:8])}")
    if res["imported_by"]:
        print(f"Imported by: {', '.join(res['imported_by'][:8])}")
    if res["related_tests"]:
        print("\nRelated tests:")
        for t in res["related_tests"]:
            print(f"  - {t['path']}  ({'; '.join(t['reasons'])})")


def cmd_impact(args: argparse.Namespace) -> None:
    from allfather.local import LocalEngine, default_assets_dir

    with LocalEngine(
        root=args.path,
        assets_dir=args.assets or default_assets_dir(),
        use_semantic=False,
    ) as engine:
        res = engine.diff_impact(ref=args.ref, depth=args.depth, limit=args.limit)
    if args.json:
        print(json.dumps(res, indent=2))
        return
    print(
        f"Diff impact ({res['ref']}) — {len(res['changed_files'])} changed files, "
        f"{len(res['modified_symbols'])} modified symbols ({res['query_ms']:.1f} ms)"
    )
    if res["modified_symbols"]:
        print("\nModified symbols:")
        for s in res["modified_symbols"]:
            print(f"  - {s['id']} ({s['start_line']}-{s['end_line']})")
    if res["impacted_callers"]:
        print("\nImpacted callers:")
        for c in res["impacted_callers"]:
            print(f"  - {c['id']}  (calls {', '.join(c['calls_modified'][:2])})")
    if res["likely_forgotten_co_changes"]:
        print("\nLikely forgotten co-changes:")
        for f in res["likely_forgotten_co_changes"]:
            print(
                f"  - {f['path']}  ({f['shared_commits']}x with {f['co_changed_with']}, "
                f"conf {round(f['confidence'] * 100)}%)"
            )
    if res["recommended_tests"]:
        print("\nRecommended tests:")
        for t in res["recommended_tests"]:
            print(f"  - {t['path']}  ({'; '.join(t['reasons'])})")


def cmd_inspect(args: argparse.Namespace) -> None:
    from allfather.local import LocalEngine, default_assets_dir

    with LocalEngine(
        root=args.path,
        assets_dir=args.assets or default_assets_dir(),
        use_semantic=False,
    ) as engine:
        info = engine.inspect_symbol(args.symbol, context_lines=args.context)
    if info is None:
        sys.exit(f"symbol not found or ambiguous: {args.symbol}")
    if args.json:
        print(json.dumps(info, indent=2))
        return
    print(f"{info['id']} ({info['kind']})  {info['path']}:{info['start_line']}-{info['end_line']}")
    if info["callers"]:
        print(f"callers: {', '.join(info['callers'][:8])}")
    if info["callees"]:
        print(f"callees: {', '.join(info['callees'][:8])}")
    print("-" * 60)
    print(info["text"])


def cmd_probe(args: argparse.Namespace) -> None:
    from allfather.diagnosis.probes import execute_probe_local

    params = json.loads(args.params)
    payload = {
        "id": args.id,
        "kind": args.kind,
        "path": args.target_path,
        "description": args.description,
        "params": params,
    }
    out = execute_probe_local(args.repo_path, payload)
    print(json.dumps(out, indent=2))
    if out.get("status") != "ok":
        sys.exit(1)


def cmd_doctor(args: argparse.Namespace) -> None:
    import importlib.metadata
    import importlib.util
    import os
    import platform
    import shutil

    from allfather.daemon import discover_daemon
    from allfather.local import (
        _default_local_cache_path,
        default_assets_dir,
        default_reranker_adapter,
    )
    from allfather.parsing.tier2_ast import installed_tier2_grammars
    from allfather.search.epzero_index import epzero_available
    from allfather.search.onnx_dense import default_onnx_model_dir

    root = args.path.resolve()
    assets = (args.assets or default_assets_dir()).resolve()
    try:
        pkg_version = importlib.metadata.version("allfather")
    except importlib.metadata.PackageNotFoundError:
        pkg_version = "dev"

    asset_files = {}
    for name in ("ranker.json", "confidence.json", "static-model.bin"):
        p = assets / name
        asset_files[name] = {
            "present": p.is_file(),
            "size_mb": round(p.stat().st_size / (1024 * 1024), 2) if p.is_file() else 0.0,
        }

    def _has_mod(name: str) -> bool:
        return importlib.util.find_spec(name) is not None

    adapter = default_reranker_adapter()
    onnx_dir = default_onnx_model_dir()
    cache_path = _default_local_cache_path(root)
    mcp_candidates = {
        "claude": root / ".mcp.json",
        "cursor": root / ".cursor" / "mcp.json",
        "vscode": root / ".vscode" / "mcp.json",
        "codex": root / ".codex" / "config.toml",
        "windsurf": root / ".windsurf" / "mcp.json",
    }
    configured_mcp: list[str] = []
    for name, cfg_path in mcp_candidates.items():
        if cfg_path.is_file():
            try:
                if "allfather" in cfg_path.read_text(encoding="utf-8", errors="ignore").lower():
                    configured_mcp.append(name)
            except OSError:
                pass

    hints: list[str] = []
    if not all(v["present"] for v in asset_files.values()):
        hints.append(
            "Offline model assets missing; run `python scripts/build_wheel_assets.py` or reinstall `allfather`."
        )
    if not _has_mod("watchfiles"):
        hints.append(
            "Install `watchfiles` (`pip install 'allfather[watch]'`) for native OS file watching instead of polling."
        )
    if not configured_mcp:
        hints.append(
            "No MCP client configured in this repo yet; run `allfather init --rules` for 1-click setup."
        )

    report = {
        "version": pkg_version,
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        "root": str(root),
        "git": {
            "binary": shutil.which("git") is not None,
            "is_repo": (root / ".git").exists(),
        },
        "assets_dir": str(assets),
        "assets": asset_files,
        "cache": {
            "path": str(cache_path),
            "exists": cache_path.is_file(),
            "size_mb": (
                round(cache_path.stat().st_size / (1024 * 1024), 2) if cache_path.is_file() else 0.0
            ),
        },
        "extras": {
            "watchfiles": _has_mod("watchfiles"),
            "epzero": epzero_available(),
            "tier2_ast_grammars": installed_tier2_grammars(),
            "onnxruntime": _has_mod("onnxruntime"),
            "onnx_model": str(onnx_dir) if onnx_dir else None,
            "torch": _has_mod("torch"),
            "peft": _has_mod("peft"),
            "reranker_adapter": str(adapter) if adapter else None,
            "listwise_provider": os.environ.get("ALLFATHER_LLM_PROVIDER") or None,
        },
        "daemon": (
            {"url": d_info[0], "mounted_repo": d_info[1]}
            if (d_info := discover_daemon(root)) is not None
            else None
        ),
        "mcp_clients": configured_mcp,
        "hints": hints,
        "ok": all(v["present"] for v in asset_files.values()),
    }
    if args.json:
        print(json.dumps(report, indent=2))
        return

    print(f"Allfather {report['version']}  (Python {report['python']}, {report['platform']})")
    print(f"Repo:   {report['root']}  (git={'yes' if report['git']['is_repo'] else 'no'})")
    print(f"Assets: {report['assets_dir']}")
    for name, info in asset_files.items():
        mark = "OK" if info["present"] else "MISSING"
        print(f"  [{mark:<7}] {name:<18} ({info['size_mb']:.2f} MB)")
    print(
        f"Cache:  {report['cache']['path']} "
        f"({'present, ' + str(report['cache']['size_mb']) + ' MB' if report['cache']['exists'] else 'not created yet'})"
    )
    print(
        "Extras: "
        f"watchfiles={'yes' if report['extras']['watchfiles'] else 'no (polling fallback)'}, "
        f"epzero={'yes' if report['extras']['epzero'] else 'no'}, "
        f"onnxruntime={'yes' if report['extras']['onnxruntime'] else 'no'}, "
        f"torch/peft={'yes' if (report['extras']['torch'] and report['extras']['peft']) else 'no'}, "
        f"rerank_adapter={'yes' if report['extras']['reranker_adapter'] else 'no'}, "
        f"listwise={report['extras']['listwise_provider'] or 'off'}"
    )
    if report["daemon"]:
        print(
            f"Daemon: {report['daemon']['url']} (repo={report['daemon']['mounted_repo'] or 'auto'})"
        )
    print(
        "MCP:    " + (", ".join(configured_mcp) if configured_mcp else "none detected in this repo")
    )
    if hints:
        print("\nNext steps:")
        for h in hints:
            print(f"  - {h}")


def cmd_benchmark_repo(args: argparse.Namespace) -> None:
    """Self-benchmark Allfather on a local Git repository's own merged bug-fix history."""
    import re as _re
    import subprocess as _sp
    import tempfile

    from allfather.eval.goldpatch import parse_patch
    from allfather.eval.metrics import QueryScore, aggregate, score
    from allfather.local import LocalEngine, default_assets_dir, default_reranker_adapter
    from allfather.parsing import universal

    root = args.path.resolve()
    if not (root / ".git").exists():
        sys.exit(f"{root} is not a Git repository")

    fix_re = _re.compile(r"\b(fix|bug|crash|regression|incorrect|prevent|resolve)\b", _re.I)
    log = _sp.run(
        ["git", "log", "--no-merges", f"-n{max(args.limit * 10, 120)}", "--format=%H\t%P\t%s"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if log.returncode != 0:
        sys.exit("failed to read git log")

    assets = (args.assets or default_assets_dir()).resolve()
    adapter = (
        args.rerank_adapter
        if args.rerank_adapter
        else (default_reranker_adapter() if args.rerank else None)
    )
    ks = (1, 5, 10)
    fn_scores: list[QueryScore] = []
    file_scores: list[QueryScore] = []
    evaluated = 0
    t0 = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="allfather-bench-") as tmp:
        wt = Path(tmp) / "wt"
        for ln in log.stdout.decode("utf-8", "replace").splitlines():
            if evaluated >= args.limit:
                break
            parts = ln.split("\t", 2)
            if len(parts) != 3:
                continue
            fix_sha, parents_s, subject = parts
            parents = parents_s.split()
            if len(parents) != 1 or not fix_re.search(subject):
                continue
            base_sha = parents[0]
            body = (
                _sp.run(
                    ["git", "show", "-s", "--format=%B", fix_sha],
                    cwd=root,
                    capture_output=True,
                    check=False,
                )
                .stdout.decode("utf-8", "replace")
                .strip()
            )
            if len(body) < 25:
                continue
            diff_raw = _sp.run(
                ["git", "diff", "--unified=0", "--no-color", f"{base_sha}..{fix_sha}"],
                cwd=root,
                capture_output=True,
                check=False,
            ).stdout
            if not diff_raw:
                continue
            try:
                edits = parse_patch(diff_raw.decode("utf-8", "replace"))
            except Exception:
                continue
            gold_files: list[str] = []
            gold_funcs: list[str] = []
            for edit in edits:
                if edit.status in ("added", "removed"):
                    continue
                rel = (edit.path or "").replace("\\", "/")
                if not rel or universal.is_universal_test_path(rel):
                    continue
                if universal.detect_language(rel, allow_tier3=False) is None:
                    continue
                blob = _sp.run(
                    ["git", "show", f"{base_sha}:{rel}"], cwd=root, capture_output=True, check=False
                ).stdout
                if not blob or b"\0" in blob:
                    continue
                syms = universal.extract_universal_symbols(blob, rel)
                matched_names: set[str] = set()
                for line in edit.removed_lines:
                    for s in syms:
                        if s.start_line <= line <= s.end_line:
                            matched_names.add(s.qualname)
                for ins in edit.insertions:
                    best = None
                    for s in syms:
                        inside = s.start_line <= ins.after and ins.before <= s.end_line
                        indented_touch = ins.indent > s.col and (
                            s.start_line <= ins.after <= s.end_line
                            or s.start_line <= ins.before <= s.end_line
                        )
                        if (inside or indented_touch) and (
                            best is None
                            or (s.end_line - s.start_line) < (best.end_line - best.start_line)
                        ):
                            best = s
                    if best is not None:
                        matched_names.add(best.qualname)
                matched = [f"{rel}::{q}" for q in sorted(matched_names)]
                if matched:
                    gold_files.append(rel)
                    gold_funcs.extend(matched)
            if not gold_funcs or len(gold_files) > 5 or len(gold_funcs) > 10:
                continue
            if wt.exists():
                _sp.run(
                    ["git", "worktree", "remove", "--force", str(wt)],
                    cwd=root,
                    capture_output=True,
                    check=False,
                )
            add_wt = _sp.run(
                ["git", "worktree", "add", "--detach", str(wt), base_sha],
                cwd=root,
                capture_output=True,
                check=False,
            )
            if add_wt.returncode != 0:
                continue
            try:
                with LocalEngine(
                    wt,
                    assets_dir=assets,
                    use_semantic=not args.no_semantic,
                    persist_cache=False,
                    rerank_adapter=adapter,
                ) as eng:
                    loc = eng.locate(body[:3000], top_k_results=10, cluster=args.cluster)
                fn_scores.append(score([h.id for h in loc.hits[:10]], set(gold_funcs), ks))
                file_scores.append(score([f.path for f in loc.files[:10]], set(gold_files), ks))
                evaluated += 1
            finally:
                _sp.run(
                    ["git", "worktree", "remove", "--force", str(wt)],
                    cwd=root,
                    capture_output=True,
                    check=False,
                )

    report = {
        "root": str(root),
        "commits_evaluated": evaluated,
        "elapsed_s": round(time.perf_counter() - t0, 1),
        "function": aggregate(fn_scores, ks) if fn_scores else {"n": 0},
        "file": aggregate(file_scores, ks) if file_scores else {"n": 0},
    }
    if args.json:
        print(json.dumps(report, indent=2))
        return
    print(
        f"Allfather self-benchmark on {root} ({evaluated} fix commits in {report['elapsed_s']}s):"
    )
    if evaluated == 0:
        print("  No qualifying bug-fix commits found in recent history.")
        return
    for label in ("function", "file"):
        m = report[label]
        print(
            f"  {label:<9} hit@1={m['hit@1']:.3f}  hit@5={m['hit@5']:.3f}  "
            f"hit@10={m['hit@10']:.3f}  mrr={m['mrr']:.3f}"
        )


def cmd_mcp(args: argparse.Namespace) -> None:
    from allfather.local import default_reranker_adapter
    from allfather.mcp import serve_stdio

    adapter = (
        args.rerank_adapter
        if args.rerank_adapter
        else (default_reranker_adapter() if args.rerank else None)
    )
    code = serve_stdio(
        args.path,
        assets_dir=args.assets,
        use_semantic=not args.no_semantic,
        rerank_adapter=adapter,
        watch=args.watch,
    )
    raise SystemExit(code)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="allfather")
    sub = parser.add_subparsers(dest="command", required=True)

    gold = sub.add_parser("gold", help="build ground truth from SWE-bench gold patches")
    gold.add_argument("--dataset", default="lite", choices=[*DATASET_NAMES, *EVALUATION_ONLY])
    gold.add_argument("--split", default="test")
    gold.add_argument("--repo")
    gold.add_argument("--limit", type=int)
    gold.add_argument("--workers", type=int, default=8)
    gold.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    gold.add_argument("--out", type=Path)
    gold.set_defaults(func=cmd_gold)

    ev = sub.add_parser("eval", help="score a retriever against ground truth")
    ev.add_argument("--retriever", required=True)
    ev.add_argument("--level", default="file", choices=["file", "function"])
    ev.add_argument("--dataset", default="lite", choices=[*DATASET_NAMES, *EVALUATION_ONLY])
    ev.add_argument("--unseal", action="store_true")
    ev.add_argument("--config")
    ev.add_argument("--split", default="test")
    ev.add_argument("--repo", help="only evaluate issues from this repository")
    ev.add_argument("--exclude", nargs="+", choices=DATASET_NAMES, help="hold out")
    ev.add_argument("--gold", type=Path)
    ev.add_argument("--k", type=int, nargs="+", default=[1, 5, 10])
    ev.add_argument("--out", type=Path)
    ev.set_defaults(func=cmd_eval)

    rn = sub.add_parser("run", help="rank every issue of a manifest into a run directory")
    rn.add_argument("--manifest", type=Path, required=True)
    rn.add_argument("--out", type=Path)
    rn.add_argument("--fetch-only", action="store_true", help="download what the job needs")
    rn.add_argument("--local", type=int, metavar="N", help="test the job on the first N issues")
    rn.set_defaults(func=cmd_run)

    im = sub.add_parser("import-run", help="verify a run directory and score it")
    im.add_argument("run", type=Path)
    im.add_argument("--label", help="import under this name instead of the manifest's")
    im.set_defaults(func=cmd_import_run)

    tu = sub.add_parser("tune", help="grid-search call-graph expansion on a dev set")
    tu.add_argument("--dataset", default="verified", choices=DATASET_NAMES)
    tu.add_argument("--split", default="test")
    tu.add_argument("--exclude", nargs="+", default=["lite"], choices=DATASET_NAMES)
    tu.add_argument("--repo")
    tu.add_argument("--gold", type=Path)
    tu.add_argument("--tokenizer", default="code", choices=["naive", "code"])
    tu.add_argument("--exclude-tests", action="store_true")
    tu.add_argument("--what", default="expansion", choices=["expansion", "fusion"])
    tu.add_argument("--level", default="function", choices=["file", "function"])
    tu.add_argument("--paths", action="store_true", help="embed units with their file path")
    tu.set_defaults(func=cmd_tune)

    lt = sub.add_parser("ltr", help="train the learning-to-rank model on the dev set")
    lt.add_argument("--dataset", default="full", choices=DATASET_NAMES)
    lt.add_argument("--split", default="test")
    lt.add_argument("--exclude", nargs="+", default=["lite"], choices=DATASET_NAMES)
    lt.add_argument("--repo")
    lt.add_argument("--gold", type=Path)
    lt.add_argument("--folds", type=int, default=5)
    lt.add_argument("--paths", action="store_true", help="embed units with their file path")
    lt.set_defaults(func=cmd_ltr)

    ct = sub.add_parser("ce-train", help="fine-tune the cross-encoder reranker")
    ct.add_argument("--dataset", default="full", choices=DATASET_NAMES)
    ct.add_argument("--split", default="test")
    ct.add_argument("--exclude", nargs="+", default=["lite"], choices=["lite", "verified"])
    ct.add_argument("--repo")
    ct.add_argument("--gold", type=Path)
    ct.add_argument("--data", type=Path, default=Path("results/ce_train_ltr_negatives.jsonl"))
    ct.add_argument("--out", type=Path, default=Path("models/ce_adapter"))
    ct.add_argument("--base", help="base reranker model; the default is Qwen3-Reranker-0.6B")
    ct.add_argument(
        "--full", action="store_true", help="update every weight instead of a LoRA adapter"
    )
    ct.add_argument(
        "--distill-from", type=Path, default=None,
        help="a reranker recipe (e.g. models/reranker.json) whose ensemble to distill into one model",
    )  # fmt: skip
    ct.add_argument("--distill", type=float, default=0.5, help="weight of the soft-label loss")
    ct.add_argument("--epochs", type=int, default=1)
    ct.add_argument("--group", type=int, default=4)
    ct.add_argument("--lr", type=float, default=1e-4)
    ct.add_argument("--limit", type=int, help="train on the first N issues (smoke tests)")
    ct.add_argument(
        "--negatives", default="ltr", choices=["ltr", "hybrid"],
        help="mine hard negatives from out-of-fold LTR scores or from hybrid retrieval",
    )  # fmt: skip
    ct.set_defaults(func=cmd_ce_train)

    cu = sub.add_parser("ce-tune", help="choose reranking depth and weights on validation")
    cu.add_argument("--dataset", default="full", choices=DATASET_NAMES)
    cu.add_argument("--split", default="test")
    cu.add_argument("--exclude", nargs="+", default=["lite"], choices=["lite", "verified"])
    cu.add_argument("--repo")
    cu.add_argument("--gold", type=Path)
    cu.add_argument("--adapter", type=Path, nargs="+", default=[Path("models/ce_adapter")])
    cu.add_argument("--out", type=Path, default=Path("models/reranker.json"))
    cu.set_defaults(func=cmd_ce_tune)

    dt = sub.add_parser("dense-train", help="fine-tune the embedding model on bug reports")
    dt.add_argument("--data", type=Path, default=Path("results/ce_train_ltr_negatives.jsonl"))
    dt.add_argument("--out", type=Path, default=Path("models/embed_adapter"))
    dt.add_argument("--epochs", type=int, default=1)
    dt.add_argument("--batch", type=int, default=16)
    dt.add_argument("--lr", type=float, default=5e-5)
    dt.add_argument("--skip-train", action="store_true", help="only score existing adapter")
    dt.set_defaults(func=cmd_dense_train)

    cmp = sub.add_parser("compare", help="paired bootstrap significance test between two runs")
    cmp.add_argument("a", type=Path)
    cmp.add_argument("b", type=Path)
    cmp.add_argument("--metrics", nargs="+", default=["recall@1", "recall@5", "recall@10", "mrr"])
    cmp.set_defaults(func=cmd_compare)

    se = sub.add_parser("search", help="search a repository at a commit")
    se.add_argument("repo", help="owner/name, e.g. psf/requests")
    se.add_argument("query", nargs="+")
    se.add_argument("--commit", help="defaults to the mirror's HEAD")
    se.add_argument("--level", default="function", choices=["file", "function"])
    se.add_argument("--tokenizer", default="code", choices=["naive", "code"])
    se.add_argument("--no-tests", action="store_true", help="skip test files")
    se.add_argument("-k", type=int, default=10)
    se.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    se.set_defaults(func=cmd_search)

    loc = sub.add_parser("locate", help="localize a bug in any local repository (offline cascade)")
    loc.add_argument("query", nargs="*", help="bug report, error message, or description")
    loc.add_argument(
        "--path",
        "--repo",
        dest="path",
        type=Path,
        default=Path("."),
        help="local repository directory",
    )
    loc.add_argument("--file", type=Path, help="read query text from a file")
    loc.add_argument("--scope", help="restrict search to a relative subfolder")
    loc.add_argument("--include-tests", action="store_true", help="include test files")
    loc.add_argument("--no-semantic", action="store_true", help="skip static embeddings")
    loc.add_argument(
        "--rerank",
        action="store_true",
        help="run local Qwen3 cross-encoder reranker over top 50 (requires dense extra + adapter)",
    )
    loc.add_argument("--rerank-adapter", type=Path, help="explicit path to a local LoRA adapter")
    loc.add_argument(
        "--rerank-depth",
        type=int,
        default=50,
        help="number of Stage-2 candidates re-read by Stage-3 cross-encoder (default: 50)",
    )
    loc.add_argument(
        "--onnx-model",
        type=Path,
        help="optional ONNX dense embedding model directory (requires onnx extra)",
    )
    loc.add_argument(
        "--listwise",
        action="store_true",
        help="opt-in Stage-4 BYOK/Ollama listwise reranking over top 10 candidates",
    )
    loc.add_argument(
        "--boost-history",
        action="store_true",
        help="softly boost files touched by similar historical fix commits",
    )
    loc.add_argument(
        "--cluster",
        action="store_true",
        help="promote tightly coupled call/import/co-change siblings into top-10 for multi-file bugs",
    )
    loc.add_argument(
        "--ann",
        choices=["auto", "exact", "epzero"],
        help="vector ANN backend (auto uses Epzero HNSW on large repos when installed)",
    )
    loc.add_argument("--no-daemon", action="store_true", help="bypass any running localhost daemon")
    loc.add_argument("--files", action="store_true", help="show ranked files instead of functions")
    loc.add_argument("--with-source", action="store_true", help="include function source in JSON")
    loc.add_argument("--context-pack", action="store_true", help="emit Markdown agent context pack")
    loc.add_argument(
        "--format",
        choices=["text", "json", "vimgrep"],
        default="text",
        help="output format (vimgrep emits path:line:col:text for Neovim/Helix/VS Code)",
    )
    loc.add_argument("--json", action="store_true", help="emit structured JSON output")
    loc.add_argument("-k", type=int, default=10, help="number of results")
    loc.add_argument(
        "--assets", type=Path, help="directory containing ranker.json/static-model.bin"
    )
    loc.set_defaults(func=cmd_locate)

    ins = sub.add_parser("inspect", help="inspect a symbol's source and call-graph neighbors")
    ins.add_argument("symbol", help="path::qualname (or unique qualname)")
    ins.add_argument(
        "--path",
        "--repo",
        dest="path",
        type=Path,
        default=Path("."),
        help="local repository directory",
    )
    ins.add_argument("--context", type=int, default=0, help="extra surrounding lines")
    ins.add_argument("--json", action="store_true")
    ins.add_argument("--assets", type=Path)
    ins.set_defaults(func=cmd_inspect)

    prb = sub.add_parser("probe", help="run a safe read-only typed diagnostic probe locally")
    prb.add_argument("--kind", required=True)
    prb.add_argument("--target-path", required=True, help="relative file path inside the repo")
    prb.add_argument("--params", required=True, help="JSON object of probe parameters")
    prb.add_argument("--id", default="p1")
    prb.add_argument("--description", default="ad-hoc diagnostic probe")
    prb.add_argument("--repo-path", type=Path, default=Path("."))
    prb.set_defaults(func=cmd_probe)

    mcp = sub.add_parser("mcp", help="start Allfather as an MCP stdio server for coding agents")
    mcp.add_argument(
        "--path",
        "--repo",
        dest="path",
        type=Path,
        default=Path("."),
        help="local repository directory",
    )
    mcp.add_argument(
        "--assets", type=Path, help="directory containing ranker.json/static-model.bin"
    )
    mcp.add_argument("--no-semantic", action="store_true")
    mcp.add_argument(
        "--watch",
        action="store_true",
        help="keep the local index warm in a background watcher thread",
    )
    mcp.add_argument("--rerank", action="store_true", help="enable local cross-encoder reranking")
    mcp.add_argument("--rerank-adapter", type=Path, help="explicit path to a local LoRA adapter")
    mcp.set_defaults(func=cmd_mcp)

    ini = sub.add_parser(
        "init",
        help="auto-configure Allfather MCP for Claude Code, Cursor, VS Code, Codex, Windsurf",
    )
    ini.add_argument(
        "--path", "--repo", dest="path", type=Path, default=Path("."), help="project directory"
    )
    ini.add_argument(
        "--target",
        action="append",
        choices=["claude", "cursor", "vscode", "codex", "windsurf"],
        help="specific agent config(s) to write (repeatable; defaults to auto-detect)",
    )
    ini.add_argument("--command-bin", default="uvx", help="command executable (default: uvx)")
    ini.add_argument("--no-watch", action="store_true", help="omit --watch flag from MCP args")
    ini.add_argument("--rerank", action="store_true", help="enable --rerank in MCP args")
    ini.add_argument(
        "--rules",
        action="store_true",
        help="add Allfather MCP guidance block to CLAUDE.md or AGENTS.md",
    )
    ini.add_argument(
        "--hook",
        action="store_true",
        help="install Claude Code UserPromptSubmit pre-turn context hook into .claude/settings.local.json",
    )
    ini.add_argument("--dry-run", action="store_true", help="preview changes without writing files")
    ini.add_argument("--json", action="store_true")
    ini.set_defaults(func=cmd_init)

    hk = sub.add_parser(
        "hook",
        help="run the Track A pre-turn context hook (Claude Code UserPromptSubmit or raw text)",
    )
    hk.add_argument(
        "--path",
        "--repo",
        dest="path",
        type=Path,
        default=None,
        help="local repository directory (defaults to JSON stdin `cwd` or `.`)",
    )
    hk.add_argument("--prompt", help="explicit user prompt text (otherwise reads stdin)")
    hk.add_argument("--top-k", type=int, default=5, help="max candidate functions to inject")
    hk.add_argument(
        "--max-chars", type=int, default=2800, help="maximum character budget for injected context"
    )
    hk.add_argument(
        "--min-chars",
        type=int,
        default=24,
        help="minimum prompt length required to trigger localization",
    )
    hk.add_argument(
        "--format",
        choices=["claude", "text", "json"],
        default="claude",
        help="output format (`claude` emits UserPromptSubmit hookSpecificOutput JSON)",
    )
    hk.add_argument(
        "--deadline-ms", type=int, default=1500, help="total lookup budget including fallback"
    )
    hk.add_argument("--no-daemon", action="store_true", help="bypass any running localhost daemon")
    hk.add_argument("--no-semantic", action="store_true", help="skip static embeddings")
    hk.add_argument("--assets", type=Path, help="directory containing ranker.json/static-model.bin")
    hk.set_defaults(func=cmd_hook)

    srv = sub.add_parser(
        "serve", help="run a persistent localhost HTTP daemon over one or more warm repositories"
    )
    srv.add_argument(
        "--repo",
        action="append",
        help="repository to mount as `name=path` or `path` (repeatable for multi-repo search)",
    )
    srv.add_argument("--path", type=Path, default=Path("."), help="default repo if --repo omitted")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=7777)
    srv.add_argument("--watch", action="store_true")
    srv.add_argument("--no-semantic", action="store_true")
    srv.add_argument("--rerank", action="store_true")
    srv.add_argument("--rerank-adapter", type=Path)
    srv.add_argument("--ann", choices=["auto", "exact", "epzero"])
    srv.add_argument("--assets", type=Path)
    srv.set_defaults(func=cmd_serve)

    qry = sub.add_parser(
        "query", help="dual-mode structured code search (filters, regex, semantic)"
    )
    qry.add_argument("query", nargs="+", help="query with optional lang:/path:/sym:/calls:/regex")
    qry.add_argument("--path", "--repo", dest="path", type=Path, default=Path("."))
    qry.add_argument("--scope")
    qry.add_argument("--regex", action="store_true")
    qry.add_argument("--case-sensitive", action="store_true")
    qry.add_argument("--no-modules", action="store_true")
    qry.add_argument("--no-semantic", action="store_true")
    qry.add_argument("--no-daemon", action="store_true")
    qry.add_argument("-k", type=int, default=20)
    qry.add_argument("--format", choices=["text", "json", "vimgrep"], default="text")
    qry.add_argument("--json", action="store_true")
    qry.add_argument("--assets", type=Path)
    qry.set_defaults(func=cmd_query)

    refs = sub.add_parser("refs", help="find AST-accurate symbol references across all 6 languages")
    refs.add_argument("symbol", help="symbol name or path::qualname")
    refs.add_argument("--path", "--repo", dest="path", type=Path, default=Path("."))
    refs.add_argument("--scope")
    refs.add_argument("--no-tests", action="store_true")
    refs.add_argument("--no-daemon", action="store_true")
    refs.add_argument("--limit", type=int, default=50)
    refs.add_argument("--format", choices=["text", "json", "vimgrep"], default="text")
    refs.add_argument("--json", action="store_true")
    refs.add_argument("--assets", type=Path)
    refs.set_defaults(func=cmd_refs)

    coc = sub.add_parser("cochange", help="git co-change partners, imports, and related tests")
    coc.add_argument("target", help="file path or path::qualname")
    coc.add_argument("--path", "--repo", dest="path", type=Path, default=Path("."))
    coc.add_argument("--no-tests", action="store_true")
    coc.add_argument("--limit", type=int, default=8)
    coc.add_argument("--json", action="store_true")
    coc.add_argument("--assets", type=Path)
    coc.set_defaults(func=cmd_cochange)

    imp = sub.add_parser("impact", help="analyze git diff blast radius and recommended tests")
    imp.add_argument("--ref", help="git ref or range (defaults to working tree vs HEAD)")
    imp.add_argument("--path", "--repo", dest="path", type=Path, default=Path("."))
    imp.add_argument("--depth", type=int, default=2)
    imp.add_argument("--limit", type=int, default=15)
    imp.add_argument("--json", action="store_true")
    imp.add_argument("--assets", type=Path)
    imp.set_defaults(func=cmd_impact)

    doc = sub.add_parser(
        "doctor", help="check offline assets, optional extras, cache, and MCP client configs"
    )
    doc.add_argument("--path", "--repo", dest="path", type=Path, default=Path("."))
    doc.add_argument("--assets", type=Path)
    doc.add_argument("--json", action="store_true")
    doc.set_defaults(func=cmd_doctor)

    bch = sub.add_parser(
        "benchmark-repo",
        help="self-benchmark Allfather on this local Git repo's own merged bug-fix history",
    )
    bch.add_argument("--path", "--repo", dest="path", type=Path, default=Path("."))
    bch.add_argument("--limit", type=int, default=20, help="max fix commits to evaluate")
    bch.add_argument("--no-semantic", action="store_true")
    bch.add_argument("--rerank", action="store_true")
    bch.add_argument("--rerank-adapter", type=Path)
    bch.add_argument("--cluster", action="store_true")
    bch.add_argument("--json", action="store_true")
    bch.add_argument("--assets", type=Path)
    bch.set_defaults(func=cmd_benchmark_repo)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
