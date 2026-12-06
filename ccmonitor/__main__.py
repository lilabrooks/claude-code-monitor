"""Token and cache analysis of Claude Code transcripts.

Examples:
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import llm_classify
from .analyze import Analyzer, filter_dataset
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


def _nonneg(s: str) -> int:
    v = int(s)
    if v < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return v


def _args(argv):
    ap = argparse.ArgumentParser(prog="ccmonitor", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    add_config_options(ap)
    ap.add_argument("--projects-dir", type=Path, default=DEFAULT_PROJECTS_DIR)
    ap.add_argument("--since", type=_date, help="ISO date/time or Nd (e.g. 30d)")
    ap.add_argument("--until", type=_date)
    ap.add_argument("--project", help="a directory and everything under it, matched on whole path components "
                    "per record: /abs/path or ~/path from the root; a bare name or relative path (my-repo, "
                    "code/my-repo) anywhere in the path, and refused if it selects more than one directory")
    ap.add_argument("--entrypoint", help="e.g. cli, claude-desktop, sdk-cli")
    ap.add_argument("--min-confidence", type=float, default=0.5, help="task classification threshold")
    ap.add_argument("--out", type=Path, default=Path("out"))
    ap.add_argument("--cost", action="store_true", help="include estimated USD using the local price table")
    ap.add_argument("--pricing", type=Path, help="override the configured or bundled local price table")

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
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["dashboard"]:
        from .dashboard import dashboard_main
        return dashboard_main(argv[1:])
    a = _args(argv)
    try:
        config = load_config(a.config, a.no_config)
        a.classifier = a.classifier or config.classifier
        if a.classifier_model is None and a.classifier == config.classifier:
            a.classifier_model = config.classifier_model
        a.pricing = a.pricing or config.pricing or DEFAULT_PRICING
        prices = PriceBook(a.pricing) if a.cost else None
    except OSError as exc:
        print(f"Cannot read price table {a.pricing}: {exc.strerror}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    raw = load(a.projects_dir)
    if a.project is not None:
        cwds = {c.cwd for c in raw.calls} | {e.cwd for e in raw.events} | {r.cwd for r in raw.tool_results}
        roots = project_roots(a.project, cwds)
        if len(roots) > 1:
            print(f"--project {a.project!r} selects {len(roots)} different directories; pass the full path "
                  "of the one you mean:\n  " + "\n  ".join(roots), file=sys.stderr)
            return 2
    ds = filter_dataset(raw, a.since, a.until, a.project, a.entrypoint)
    if not ds.calls:
        print("No API calls matched.", file=sys.stderr)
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
    call_threads, threads = context_threads(ds)
    task_bytes = json.dumps(tasks, indent=2, default=str).encode("utf-8")
    report = {
        "tasks_sha256": hashlib.sha256(task_bytes).hexdigest(),
        "context_threads": threads,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": {"projects_dir": str(a.projects_dir), "files": ds.files_read, "bad_lines": ds.bad_lines,
                   "filters": {"since": a.since and a.since.isoformat(), "until": a.until and a.until.isoformat(),
                               "project": a.project, "entrypoint": a.entrypoint},
                   "cost": str(a.pricing) if a.cost else None,
                   **({"pricing_table": prices.table()} if prices is not None else {})},
        **agg,
        "findings": findings,
    }
    (a.out / "usage.json").write_text(json.dumps(report, indent=2, default=str))
    (a.out / "tasks.json").write_bytes(task_bytes)
    with (a.out / "calls.csv").open("w", newline="") as f:
        w = csv.writer(f)
        head = ["ts", "session", "project", "subagent_type", "model_raw", "model", "endpoint", "effort",
                "input", "cache_write_5m", "cache_write_1h", "cache_read", "output", "thinking", "context", "tools"]
        w.writerow(head + (["usd"] if a.cost else []) + ["task_id", "is_subagent", "context_thread", "cache_write_ttl_known"])
        for c in ds.calls:
            row = [c.ts.isoformat(), c.session_id, c.project, c.agent_type or "", c.model.raw,
                   c.model.canonical, c.model.endpoint, c.effort or "", c.usage.input,
                   c.usage.cache_write_5m, c.usage.cache_write_1h, c.usage.cache_read, c.usage.output,
                   c.thinking_tokens, c.usage.context, " ".join(c.tools)]
            if a.cost:
                total = an.cost[c.key].get("total")
                row.append(round(total, 6) if total is not None else "")
            w.writerow(row + [call_owners.get(c.key, ""), int(c.is_subagent), call_threads[c.key], int(c.ttl_known)])

    t = agg["totals"]
    tk = t["tokens"]
    print(f"{t['calls']:,} API calls  {agg['range']['first'][:10]} -> {agg['range']['last'][:10]}  "
          f"input {tk['input']:,} | cache write {tk['cache_write']:,} | cache read {tk['cache_read']:,} | "
          f"output {tk['output']:,}  cache hit "
          f"{'n/a' if t['cache_hit_rate'] is None else format(t['cache_hit_rate'], '.0%')}")
    for fd in findings:
        print(f"- {fd['title']}: {fd['finding']}")
    print(f"Wrote {a.out}/usage.json, tasks.json, calls.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
