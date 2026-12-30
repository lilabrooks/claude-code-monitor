"""Token and cache analysis of Claude Code transcripts.

Examples:
  ccmonitor report --since 30d --cost --open
  ccmonitor today
  ccmonitor top --by tokens --limit 5
  ccmonitor compare --days 7
  ccmonitor report --aggregate-only --out out/share
  python -m ccmonitor --since 30d --project my-work-repo
  python -m ccmonitor --classifier claude-cli --dry-run      # what Haiku classification would send
  python -m ccmonitor --classifier claude-cli --classifier-limit 50
  python -m ccmonitor dashboard --from out
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import __version__, llm_classify, reporting, repositories
from .analyze import Analyzer, filter_dataset, rebuild_bound
from .classify import fit_report
from .config import BACKENDS, add_config_options, load_config
from .context_history import context_threads
from .parse import DEFAULT_PROJECTS_DIR, load, project_roots
from .pricing import DEFAULT_PRICING, PriceBook


def _date(s: str) -> datetime:
    if s.endswith("d") and s[:-1].isdigit():
        return datetime.now(timezone.utc) - timedelta(days=int(s[:-1]))
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.astimezone()


class _DateFilter(argparse.Action):
    """Keep the user's spelling (such as 30d) for a usable retry hint."""

    def __call__(self, parser, namespace, values, option_string=None):
        try:
            value = _date(values)
        except (ValueError, OverflowError) as exc:
            raise argparse.ArgumentError(self, "expected an ISO date/time or a duration such as 30d") from exc
        setattr(namespace, self.dest, value)
        setattr(namespace, self.dest + "_text", values)


def _nonneg(s: str) -> int:
    v = int(s)
    if v < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return v


def _args(argv, command=""):
    quick = command in ("today", "top", "compare")
    description = "Read a local usage summary without running a classifier or writing reports." if quick else __doc__
    ap = argparse.ArgumentParser(prog=("ccmonitor " + command).rstrip(), description=description,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    if not command:
        ap.add_argument("--version", action="version", version=f"ccmonitor {__version__}")
    ap.set_defaults(command=command, aggregate_only=False, since=None, until=None)
    add_config_options(ap)
    ap.add_argument("--projects-dir", type=Path, default=DEFAULT_PROJECTS_DIR)
    if command in ("today", "compare"):
        ap.add_argument("--date", type=date.fromisoformat, help="last UTC day, YYYY-MM-DD (default today)")
        if command == "compare":
            ap.add_argument("--days", type=int, default=7, help="days in each period (default 7)")
    else:
        ap.add_argument("--since", action=_DateFilter, help="ISO date/time or Nd (e.g. 30d)")
        ap.add_argument("--until", action=_DateFilter)
    ap.add_argument("--project", help="a directory and everything under it, matched on whole path components "
                    "per record: /abs/path or ~/path from the root; a bare name or relative path (my-repo, "
                    "code/my-repo) anywhere in the path, and refused if it selects more than one directory")
    ap.add_argument("--entrypoint", help="e.g. cli, claude-desktop, sdk-cli")
    ap.add_argument("--pricing", type=Path, help="override the configured or bundled local price table")
    if quick:
        if command == "top":
            ap.add_argument("--limit", type=int, default=10)
            ap.add_argument("--by", choices=("cost", "tokens"), default="cost")
        args = ap.parse_args(argv)
        if getattr(args, "limit", 1) < 1 or getattr(args, "days", 1) < 1:
            ap.error("Choose a positive limit or number of days.")
        return args
    ap.add_argument("--min-confidence", type=float, default=0.5, help="task classification threshold")
    ap.add_argument("--out", type=Path, default=Path("out"))
    ap.add_argument("--cost", action="store_true", help="include estimated USD using the local price table")
    if command == "report":
        from .dashboard import add_render_options, check_summary_options
        add_render_options(ap)
        output = ap.add_mutually_exclusive_group()
        output.add_argument("--open", action="store_true", help="open the resulting HTML in your browser")
        output.add_argument("--aggregate-only", action="store_true",
                            help="only write aggregate.json with UTC months and usage counts, without classification")

    g = ap.add_argument_group("task classifier")
    g.add_argument("--classifier", choices=BACKENDS, help="override the configured classifier (default: heuristic)")
    g.add_argument("--classifier-model", help="default: 'haiku' for claude-cli, 'anthropic.claude-haiku-5-5' for bedrock")
    g.add_argument("--classifier-effort", default="low")
    g.add_argument("--classifier-batch", type=int, default=25, help="tasks per request")
    g.add_argument("--classifier-limit", type=_nonneg, help="only the N most recent tasks (0 sends none)")
    g.add_argument("--classifier-workers", type=int, default=4)
    g.add_argument("--classifier-bare", action="store_true",
                   help="pass --bare to claude -p (skips hooks and CLAUDE.md; Bedrock/Vertex or API-key auth only)")
    g.add_argument("--aws-region", help="bedrock backend; else AWS_REGION / profile")
    g.add_argument("--dry-run", action="store_true", help="show what the classifier would send; make no calls")
    args = ap.parse_args(argv)
    if command == "report":
        check_summary_options(ap, args)
    if args.aggregate_only and (args.dry_run or args.include_requests or args.include_project_names):
        ap.error("--aggregate-only cannot include private details or a classifier dry run")
    return args


def _empty_report_message(args, raw):
    filters = []
    if args.since:
        filters.append(f"--since {args.since_text}")
    if args.until:
        filters.append(f"--until {args.until_text}")
    if args.project is not None:
        filters.append(f"--project {args.project!r}")
    if args.entrypoint is not None:
        filters.append(f"--entrypoint {args.entrypoint!r}")
    scope = f" ({' '.join(filters)})" if filters else ""
    lines = [f"No API calls matched{scope}. No dashboard was written."]
    if raw.calls:
        if args.since and not args.until:
            lines.append(f"For older sessions, remove --since {args.since_text} or choose an earlier start date.")
        elif args.until:
            lines.append("Widen the date range or remove the date filters.")
        if args.project is not None or args.entrypoint is not None:
            lines.append("Check the selected project or entrypoint.")
    folder = "~/.claude/projects" if args.projects_dir == DEFAULT_PROJECTS_DIR else args.projects_dir
    lines.append(f"Check for Claude Code transcripts in {folder} or use --projects-dir to specify another folder.")
    return "\n".join(lines)


def _review_scopes(args, root, cwds):
    """Keep the collection stable across equivalent selectors, including date-limited scans."""
    collection = str(args.projects_dir.resolve())

    def scope(selector):
        return hashlib.sha256(json.dumps([collection, selector, args.entrypoint]).encode()).hexdigest()

    canonical = scope(root)
    if root is None:
        return canonical, []
    # These are migration candidates only. A short name could have identified
    # another directory in an older scan, so the UI must ask before importing.
    parts = root.strip("/").split("/")
    selectors = {args.project, root}
    selectors.update("/".join(parts[i:]) for i, part in enumerate(parts) if not part.startswith("~"))
    if Path(root).is_relative_to(Path.home()):
        selectors.add(str(Path("~") / Path(root).relative_to(Path.home())))
    selectors.update(s + "/" for s in list(selectors) if not s.endswith("/"))
    legacy = {scope(s) for s in selectors if s != root and project_roots(s, cwds) == [root]}
    return canonical, sorted(legacy)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["dashboard"]:
        from .dashboard import dashboard_main
        return dashboard_main(argv[1:])
    command = argv[0] if argv and argv[0] in ("report", "today", "top", "compare") else ""
    a = _args(argv[1:] if command else argv, command)
    quick = command in ("today", "top", "compare")
    periods = ()
    try:
        config = load_config(a.config, a.no_config)
        if not quick:
            a.classifier = a.classifier or config.classifier
            if a.classifier_model is None and a.classifier == config.classifier:
                a.classifier_model = config.classifier_model
        if command in ("today", "compare"):
            periods = reporting.windows(a.date, getattr(a, "days", 1), datetime.now(timezone.utc))
            if command == "today":
                periods = periods[:1]
            a.since, a.until = periods[-1][0], periods[0][1]
        a.price_origin = "explicit" if a.pricing else "configured" if config.pricing else "bundled"
        a.pricing = a.pricing or config.pricing or DEFAULT_PRICING
        book = PriceBook(a.pricing) if not a.aggregate_only and (command or a.cost) else None
        prices = book if not quick and a.cost else None
    except OSError as exc:
        print(f"Cannot read price table {a.pricing}: {exc.strerror}", file=sys.stderr)
        return 2
    except (ValueError, OverflowError) as exc:
        print(exc, file=sys.stderr)
        return 2
    raw = load(a.projects_dir)
    roots, cwds = [], set()
    if a.project is not None:
        cwds = {c.cwd for c in raw.calls} | {e.cwd for e in raw.events} | {r.cwd for r in raw.tool_results}
        roots = project_roots(a.project, cwds)
        if len(roots) > 1:
            print(f"--project {a.project!r} selects {len(roots)} different directories; pass the full path "
                  "of the one you mean:\n  " + "\n  ".join(roots), file=sys.stderr)
            return 2
    ds = filter_dataset(raw, a.since, a.until, a.project, a.entrypoint)
    if command == "top":
        reporting.top_sessions(ds, book, a.by, a.limit)
        return 0
    if quick:
        reporting.quick_summary(ds, book, periods)
        return 0
    if a.aggregate_only:
        try:
            reporting.export_counts(ds, a.out)
        except OSError as exc:
            print(f"Export failed: {exc}", file=sys.stderr)
            return 1
        return 0
    if not ds.calls:
        print(_empty_report_message(a, raw) if command == "report" else "No API calls matched.", file=sys.stderr)
        return 1

    overrides, clf_info = None, {"classifier": "heuristic"}
    if a.classifier != "heuristic":
        if a.classifier == "claude-cli":
            backend = llm_classify.ClaudeCLIBackend(a.classifier_model or "haiku", a.classifier_effort, a.classifier_bare)
        else:
            backend = llm_classify.BedrockBackend(a.classifier_model or "anthropic.claude-haiku-5-5",
                                                  a.aws_region, a.classifier_effort)
        res = llm_classify.run(ds, backend, llm_classify.cache_file(a.out, a.project), a.classifier_batch,
                               a.classifier_limit, a.classifier_workers, a.dry_run, min_confidence=a.min_confidence)
        clf_info = {"classifier": f"{backend.name}:{backend.model}", "requests": res.requests,
                    "tasks_attempted": res.attempted, "tasks_returned": res.sent, "tasks_cached": res.cached, "follow_ups_not_sent": res.skipped_follow_ups,
                    "tasks_not_sent_over_limit": res.not_sent_over_limit,
                    "cache_matches": dict(res.cache_hits), "cache_scope": res.scope, "cache_rows_ignored_other_version_or_scope": res.cache_rows_ignored,
                    "tasks_failed_fell_back_to_heuristic": res.failed, "classifier_tokens": dict(res.classifier_usage),
                    "models_used": dict(res.models_used),
                    "errors": res.errors[:10]}
        if a.dry_run:
            print(f"Dry run, {backend.name} ({backend.model}): {res.sent} tasks in {res.requests} requests, "
                  f"~{res.classifier_usage['estimated_input_tokens']:,} input and "
                  f"~{res.classifier_usage['estimated_output_tokens']:,} output tokens (estimate); "
                  f"{res.cached} already cached; {res.skipped_follow_ups} follow-ups inherit instead; "
                  f"{res.not_sent_over_limit} left for a later run by --classifier-limit.")
            usage = res.classifier_usage
            print(f"Input estimate: {usage['estimated_payload_input_tokens']:,} payload tokens "
                  f"+ {usage['estimated_cli_input_tokens']:,} CLI allowance tokens (uncalibrated).")
            print(f"Output estimate basis: {res.output_estimate_basis}")
            print("Actual usage: no requests sent.")
            if a.classifier == "claude-cli":
                print("Command:", " ".join(backend.command()[:4]), "... (prompt via stdin)")
            return 0
        overrides = res.overrides
        failed = sum(1 for v in res.status.values() if v == "failed")
        if failed:
            print(f"Classifier: {failed} task(s) got no usable answer ({len(res.errors)} request(s) failed); "
                  "they fall back to the local heuristic and their source says 'classifier failed'."
                  + (f" First error: {res.errors[0]}" if res.errors else ""), file=sys.stderr)
        if res.not_sent_over_limit:
            print(f"Classifier: {res.not_sent_over_limit} task(s) not sent (--classifier-limit) and not cached; "
                  "they are reported as 'awaiting classification', with no verdict.", file=sys.stderr)

    an = Analyzer(ds, prices)
    agg = an.aggregates()
    findings = an.findings()
    call_owners = {}
    fit = fit_report(ds, a.min_confidence, overrides, call_owners=call_owners,
                     label_status=res.status if overrides is not None else None)
    tasks = fit.pop("tasks")
    fit["classifier"] = clf_info
    findings.insert(0, fit)

    a.out.mkdir(parents=True, exist_ok=True)
    scope, legacy_scopes = _review_scopes(a, roots[0] if roots else None, cwds)
    call_threads, threads = context_threads(ds, scope)
    task_bytes = json.dumps(tasks, indent=2, default=str).encode("utf-8")
    report = {
        "tasks_sha256": hashlib.sha256(task_bytes).hexdigest(),
        "review_scope": scope,
        "review_legacy_scopes": legacy_scopes,
        "context_threads": threads,
        "project_catalog": repositories.discover(ds.calls, scope),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": {"projects_dir": str(a.projects_dir), "files": ds.files_read, "bad_lines": ds.bad_lines,
                   "filters": {"since": a.since and a.since.isoformat(), "until": a.until and a.until.isoformat(),
                               "project": a.project, "entrypoint": a.entrypoint},
                   "min_confidence": a.min_confidence,
                   "cost": str(a.pricing) if a.cost else None,
                   **({"pricing_table": prices.table()} if prices is not None else {})},
        **agg,
        "findings": findings,
    }
    if book is not None:
        from .dashboard import rates_digest
        report["source"].update(pricing_sha256=rates_digest(book), price_origin=a.price_origin)
    if command == "report":
        report["source"]["include_project_names"] = a.include_project_names is not False
    (a.out / "usage.json").write_text(json.dumps(report, indent=2, default=str))
    (a.out / "tasks.json").write_bytes(task_bytes)
    with (a.out / "calls.csv").open("w", newline="") as f:
        w = csv.writer(f)
        head = ["ts", "session", "project", "subagent_type", "model_raw", "model", "endpoint", "effort",
                "input", "cache_write_5m", "cache_write_1h", "cache_read", "output", "thinking", "context", "tools"]
        w.writerow(head + (["usd"] if a.cost else []) + [
            "task_id", "is_subagent", "context_thread", "cache_write_ttl_known",
            "possible_overlap", "model_switch", "session_start", "max_tokens_stop", "project_cwd_known", "speed", "cache_write_unknown"])
        for c in ds.calls:
            row = [c.ts.isoformat(), c.session_id, c.project, c.agent_type or "", c.model.raw,
                   c.model.canonical, c.model.endpoint, c.effort or "", c.usage.input,
                   c.usage.cache_write_5m, c.usage.cache_write_1h, c.usage.cache_read, c.usage.output,
                   c.thinking_tokens, c.usage.context, " ".join(c.tools)]
            if a.cost:
                total = an.cost[c.key].get("total")
                row.append(round(total, 6) if total is not None else "")
            prev = an.previous.get(c.key)
            w.writerow(row + [call_owners.get(c.key, ""), int(c.is_subagent), call_threads[c.key], int(c.ttl_known),
                              rebuild_bound(prev, c), int(prev is not None and prev.model.canonical != c.model.canonical),
                              int(prev is None and not c.is_subagent), int(c.stop_reason == "max_tokens"),
                              int(bool(c.cwd)), c.speed, c.unknown_write_tokens])

    t = agg["totals"]
    tk = t["tokens"]
    print(f"{t['calls']:,} API calls  {agg['range']['first'][:10]} -> {agg['range']['last'][:10]}  "
          f"input {tk['input']:,} | cache write {tk['cache_write']:,} | cache read {tk['cache_read']:,} | "
          f"output {tk['output']:,}  cache hit "
          f"{'n/a' if t['cache_hit_rate'] is None else format(t['cache_hit_rate'], '.0%')}")
    for fd in findings:
        print(f"- {fd['title']}: {fd['finding']}")
    print(f"Wrote {a.out}/usage.json, tasks.json, calls.csv")
    if command == "report":
        from .dashboard import build_dashboard
        return build_dashboard(a, a.out, a.out / "dashboard.html", book, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
