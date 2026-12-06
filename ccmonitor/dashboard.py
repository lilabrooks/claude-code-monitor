"""Build an offline HTML dashboard from the analyzer's task and call reports."""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import context_history
from .classify import EFFORTS, SIZES, TIERS, TIER_EXAMPLE, policy_for, tier_of
from .config import add_config_options, load_config
from .monthly import TOKEN_COLUMNS, monthly_reviews
from .monthly_narrative import add_narratives
from .pricing import DEFAULT_PRICING, ModelId, PriceBook, Usage


def _trials(row):
    """Apply the same scope rule as the verdict, including its footprint relaxation."""
    options = []
    for size in [row["size"]] if row["size"] in SIZES else SIZES:
        _, floor, ceiling, effort_cap = policy_for(
            row["class"], size, row["size_source"] == "footprint")
        model = _capped_model(row["model"], ceiling)
        effort = row["effort"]
        if effort == "unset":
            effort = effort_cap or floor
        elif effort in EFFORTS and effort_cap and EFFORTS.index(effort) > EFFORTS.index(effort_cap):
            effort = effort_cap
        options.append((size, model, effort, ceiling))
    if len({option[1:] for option in options}) == 1:
        return [("", *options[0][1:])]
    return options


def _capped_model(model, ceiling):
    tier = tier_of(model)
    if tier and ceiling and TIERS.index(tier) > TIERS.index(ceiling):
        return TIER_EXAMPLE[ceiling]
    return model


def _friendly(model):
    return model.removeprefix("claude-").replace("-", " ", 1).replace("-", ".").title()


def _task_row(row, number):
    source = row["source"]
    if source.startswith("inherited"):
        label = "Inherited"
    elif source.startswith("heuristic"):
        label = "Heuristic"
    elif source in ("awaiting classification", "omitted"):
        label = source.capitalize()
    else:
        label = "Direct"
    data = dict(id=row["id"], n=number, c=row["class"], s=row["size"], m=row["model"],
                e=row["effort"], src=label, labelSource=source, conf=row["confidence"],
                date=row["ts"][:10], flag=row["verdict"] == "over-provisioned", days={}, pricesByDay={})
    options = []
    if data["flag"]:
        options = _trials(row)
        observed = []
        for pair, share in row["config_mix"].items():
            model, effort = pair.rsplit(" / ", 1)
            observed.append([_friendly(model), effort, share])
        if not observed:
            observed.append([_friendly(row["model"]), row["effort"], 1])
        data.update(request=row["prompt"] or "No written request in the report.",
                    offer=row.get("accepted_offer"), unclear=row.get("route") == "uncertain",
                    why=row["reasons"], observed=observed,
                    trials=[[size, _friendly(model), effort] for size, model, effort, _ in options])
    return data, options


def _cost(book, model, endpoint, usage):
    parts = book.cost(ModelId(model, model, endpoint), usage)
    return None if parts is None else round(parts["total"] * 1_000_000_000)


def snapshot(report_dir, book, *, threads=None):
    rows = json.loads((report_dir / "tasks.json").read_text(encoding="utf-8"))
    tasks = {}
    trials = {}
    for n, row in enumerate(rows, 1):
        tid = row["id"]
        if tid in tasks:
            raise ValueError("Duplicate task ID in tasks.json; regenerate the reports with distinct task IDs.")
        tasks[tid], trials[tid] = _task_row(row, n)

    with (report_dir / "calls.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if not {"task_id", "is_subagent"} <= set(reader.fieldnames or []):
            raise ValueError("Regenerate the reports with this version of ccmonitor to include call ownership.")
        if threads is not None and not {"context_thread", "cache_write_ttl_known"} <= set(reader.fieldnames):
            raise ValueError("Context history and calls.csv are from different scans. Regenerate the reports together.")
        for call in reader:
            tid = call["task_id"]
            if not tid and tid not in tasks:
                tasks[tid] = dict(n=0, c="unattributed", src="Unattributed", flag=False,
                                  unattributed=True, days={}, pricesByDay={})
                trials[tid] = []
            if tid not in tasks:
                raise ValueError("A call references a missing task. Use reports from the same run.")
            task = tasks[tid]
            timestamp = datetime.fromisoformat(call["ts"]).astimezone(timezone.utc)
            day = timestamp.date().isoformat()
            values = [int(call[k]) for k in TOKEN_COLUMNS]
            daily = task["days"].setdefault(day, [0] * 6)
            for i, value in enumerate([1, *values]):
                daily[i] += value

            model = call["model"]
            usage = Usage(*values)
            if threads is not None:
                context_history.add_call(threads, call, timestamp, task["n"], usage)
            actual = _cost(book, model, call["endpoint"], usage)
            prices = task["pricesByDay"].setdefault(day, [0] * (1 + len(trials[tid])))
            amounts = [actual]
            for _, _, _, ceiling in trials[tid]:
                target = model if call["is_subagent"] == "1" else _capped_model(model, ceiling)
                amounts.append(actual if target == model else _cost(book, target, call["endpoint"], usage))
            for i, value in enumerate(amounts):
                prices[i] = None if value is None or prices[i] is None else prices[i] + value

    for row in rows:
        days = tasks[row["id"]]["days"].values()
        counts = [sum(day[i] for day in days) for i in range(6)]
        tokens = row["token_categories"]
        if counts[:2] + [counts[2] + counts[3], *counts[4:]] != [
                row["calls"], tokens["input"], tokens["cache_write"], tokens["cache_read"], tokens["output"]]:
            raise ValueError("Task totals differ from calls.csv. Use reports from the same run.")
    return list(tasks.values())


def render(report_dir, destination, book, *, report=None, summarize_month=None, model=None, region=None):
    if destination.suffix.lower() != ".html":
        raise ValueError("Choose an .html output file.")
    if report is None:
        report = _read_report(report_dir)
    threads = context_history.timeline(report["context_threads"]) if "context_threads" in report else None
    data = snapshot(report_dir, book, threads=threads)
    history = {"available": threads is not None, "threads": list((threads or {}).values())}
    for thread in history["threads"]:
        thread["events"].sort(key=lambda event: event["ts"])
    reviews = monthly_reviews(data, report)
    add_narratives(reviews, report_dir, summarize_month, model, region)
    template = files("ccmonitor").joinpath("assets", "dashboard.html").read_text(encoding="utf-8")
    # Substitute once so neither transcript nor model text can act as a template marker.
    payloads = {"__TASKS_JSON__": data, "__MONTHLY_JSON__": reviews, "__CONTEXT_JSON__": history}

    def encode(match):
        return json.dumps(payloads[match[0]], separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")

    html = re.sub("|".join(payloads), encode, template)
    with NamedTemporaryFile("w", dir=destination.parent, encoding="utf-8", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(html)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(destination)
    finally:
        tmp.unlink(missing_ok=True)


def _read_report(report_dir):
    try:
        return json.loads((report_dir / "usage.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _dashboard_prices(report, override, default):
    if not isinstance(report, dict) or not isinstance(report.get("source", {}), dict):
        raise ValueError("Invalid source metadata in usage.json.")
    source = report.get("source", {})
    if not isinstance(source.get("filters", {}), dict):
        raise ValueError("Invalid filters in usage.json.")
    if override is not None:
        return PriceBook(override)
    if "pricing_table" in source:
        if not isinstance(source["pricing_table"], dict):
            raise ValueError("Invalid saved pricing_table in usage.json.")
        return PriceBook(source["pricing_table"])
    return PriceBook(default)


def dashboard_main(argv):
    parser = argparse.ArgumentParser(prog="ccmonitor dashboard", description=__doc__)
    add_config_options(parser)
    parser.add_argument("--from", dest="report_dir", type=Path, default=Path("out"),
                        help="directory containing tasks.json and calls.csv (default: out)")
    parser.add_argument("--output", type=Path, help="HTML destination (default: REPORT_DIR/dashboard.html)")
    parser.add_argument("--pricing", type=Path, help="override the saved report rates with a local USD price table")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--summarize-month", metavar="YYYY-MM",
                      help="generate or reuse a Bedrock narrative for this month")
    mode.add_argument("--preview-month", metavar="YYYY-MM",
                      help="print the monthly aggregate input locally and exit")
    parser.add_argument("--summary-model", metavar="MODEL_ID", help="approved Bedrock model for the narrative")
    parser.add_argument("--aws-region", help="AWS region for the optional summary")
    args = parser.parse_args(argv)
    if bool(args.summarize_month) != bool(args.summary_model):
        parser.error("--summarize-month and --summary-model must be used together")
    if args.aws_region and not args.summarize_month:
        parser.error("--aws-region requires --summarize-month")
    destination = args.output or args.report_dir / "dashboard.html"
    try:
        config = load_config(args.config, args.no_config)
        report = _read_report(args.report_dir)
        prices = _dashboard_prices(report, args.pricing, config.pricing or DEFAULT_PRICING)
        if args.preview_month:
            reviews = monthly_reviews(snapshot(args.report_dir, prices), report)
            if args.preview_month not in reviews:
                raise ValueError("Choose a month in this report.")
            print(json.dumps(reviews[args.preview_month], sort_keys=True, indent=2))
            return 0
        render(args.report_dir, destination, prices, report=report, summarize_month=args.summarize_month,
               model=args.summary_model, region=args.aws_region)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f"Dashboard: {error}", file=sys.stderr)
        return 1
    print(f"Open {destination.resolve()} in your browser.")
    return 0
