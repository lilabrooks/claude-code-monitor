"""Build an offline HTML dashboard from the analyzer's task and call reports."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import context_history, overview_summary, repositories
from .analyze import BIG_RESULT_TOKENS, CHARS_PER_TOKEN, REBUILD_MIN_TOKENS
from .classify import EFFORTS, POLICY, SIZES, TIERS, TIER_EXAMPLE, policy_for, tier_of
from .config import add_config_options, load_config
from .effort import effort_history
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


def _task_row(row, number, include_requests):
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
    data["verdict"] = row["verdict"]
    data["reviewKey"] = row.get("review_key") or hashlib.sha256(("legacy:" + row["id"]).encode()).hexdigest()
    data["requested"] = context_history.utc_stamp(datetime.fromisoformat(row["ts"]))
    data["whole"] = row.get("task_calls") == row["calls"]
    data["tier"] = tier_of(row["model"])
    data["alternatives"] = {}
    observed = []
    for pair, share in row.get("config_mix", {}).items():
        model, effort = pair.rsplit(" / ", 1)
        observed.append([_friendly(model), effort, share])
    data["observed"] = observed
    if data["flag"] or include_requests:
        data.update(request=row["prompt"] or "No written request in the report.",
                    offer=row.get("accepted_offer"), unclear=row.get("route") == "uncertain")
    options = []
    if data["flag"]:
        data["mainByDay"] = Counter()
        options = _trials(row)
        if not observed:
            observed.append([_friendly(row["model"]), row["effort"], 1])
        data["suggested"] = options[0][1] if len(options) == 1 else None
        data.update(why=row["reasons"],
                    trials=[[size, _friendly(model), effort] for size, model, effort, _ in options])
    return data, options


def _cost(parts):
    return None if parts is None else round(parts["total"] * 1_000_000_000)


def _components(parts):
    """Round running subtotals so components reconcile with the per-call nanodollar total."""
    if parts is None:
        return None
    values = []
    amounts = [parts[key] for key in TOKEN_COLUMNS]
    previous = 0
    for end in range(1, len(amounts) + 1):
        subtotal = round(sum(amounts[:end]) * 1_000_000_000)
        values.append(subtotal - previous)
        previous = subtotal
    return values


def _price_call(task, day, model, actual, worker, targets, quote):
    """Keep all known spend, but compare every policy option on the same calls."""
    prices = task["pricesByDay"].setdefault(day, [None] * (1 + len(targets)))
    if targets and not worker:
        task["mainByDay"][day] += 1
    if actual is not None:
        prices[0] = (prices[0] or 0) + actual
        amounts = [quote(target) for target in targets]
        if None not in amounts:
            for i, value in enumerate(amounts, 1):
                prices[i] = (prices[i] or 0) + value
            return

    # A missing recorded rate takes precedence. Never count a call twice if
    # several scope options need the same missing price.
    gap = task.setdefault("gaps", {}).setdefault(day, dict(
        recorded=Counter(), policy=Counter(), unmatched=0, excludedCost=0, excludedMain=0))
    if actual is None:
        gap["recorded"][model] += 1
    else:
        gap["policy"].update({m for m, value in zip(targets, amounts) if value is None})
        gap["unmatched"] += 1
        gap["excludedCost"] += actual
    if targets and not worker:
        gap["excludedMain"] += 1


def _label_projects(projects, include_names):
    """Resolve labels across the full report before the browser filters any calls."""
    names = [re.split(r"[/\\]", path.rstrip("/\\"))[-1].strip() if include_names and known else ""
             for path, known in projects]
    counts = Counter(names)
    # Labels are also filter keys. Reserve literal names such as "api (Project 1)".
    reserved = set(names)
    labels = {}
    for number, (name, project) in enumerate(zip(names, projects), 1):
        label = name
        if not name or counts[name] > 1:
            suffix = f"Project {number}"
            label = f"{name} ({suffix})" if name else suffix
            while label in reserved:
                suffix = f"[{suffix}]"
                label = f"{name} {suffix}" if name else suffix
            reserved.add(label)
        labels[project] = label
        for event in projects[project]:
            event["project"] = label
    return labels


def _project_views(tasks, labels, buckets, scope):
    """Reuse whole single-project tasks. Only mixed tasks need extra daily prices in the HTML."""
    views = {}
    for project, rows in buckets.items():
        parts = {}
        for tid, totals in rows.items():
            task = tasks[tid]
            if totals["days"] != task["days"]:
                # A worker-only slice has no main model to change. Keep the original
                # task identity and classification for reviews across projects.
                totals.update(whole=False, flag=task["flag"] and bool(totals["mainByDay"]))
                parts[task["n"]] = totals
        identity = context_history.project_id(scope, *project) if project[0] else None
        views[labels[project]] = dict(parts=parts, id=identity)
    return views


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def rates_digest(book):
    return _digest(book.table())


def _check_month(reviews, month, expected):
    if month not in reviews:
        raise ValueError("Choose a month in this report.")
    if expected is not None and expected != _digest(reviews[month]):
        raise ValueError("Monthly figures differ from the dashboard. Check the report directory and preview again.")


def snapshot(report_dir, book, *, report=None, threads=None, inspection=None, include_requests=False, models=()):
    if report is None:
        report = _read_report(report_dir)
    task_bytes = (report_dir / "tasks.json").read_bytes()
    if "tasks_sha256" in report and report["tasks_sha256"] != hashlib.sha256(task_bytes).hexdigest():
        raise ValueError("tasks.json does not match tasks_sha256 in usage.json. Use files from the same scan.")
    rows = json.loads(task_bytes)
    tasks = {}
    trials = {}
    projects, sessions = {}, {}
    main_calls = defaultdict(list)
    buckets = defaultdict(dict)
    review_keys = set()
    for n, row in enumerate(rows, 1):
        tid = row["id"]
        if tid in tasks:
            raise ValueError("Duplicate task ID in tasks.json; regenerate the reports with distinct task IDs.")
        tasks[tid], trials[tid] = _task_row(row, n, include_requests)
        key = tasks[tid]["reviewKey"]
        if not re.fullmatch(r"[0-9a-f]{64}", key) or key in review_keys:
            raise ValueError("Invalid or duplicate task review key. Run a fresh scan.")
        review_keys.add(key)

    with (report_dir / "calls.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if not {"task_id", "is_subagent"} <= set(reader.fieldnames or []):
            raise ValueError("Regenerate the reports with this version of ccmonitor to include call ownership.")
        if threads is not None and not {"context_thread", "cache_write_ttl_known"} <= set(reader.fieldnames):
            raise ValueError("Context history and calls.csv are from different scans. Regenerate the reports together.")
        if inspection is not None:
            signals = {"possible_overlap", "model_switch", "session_start", "max_tokens_stop"}
            inspection["signals"] = signals <= set(reader.fieldnames)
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
            path = call.get("project") or ""
            # In older exports an encoded transcript folder can stand in for
            # a missing cwd. Only absolute paths can be trusted as directories.
            known = (call["project_cwd_known"] == "1" if "project_cwd_known" in call
                     else bool(re.match(r"^(?:/|[A-Za-z]:[/\\]|\\\\)", path)))
            project = (path, known and bool(path))
            targets = [task]
            if inspection is not None:
                rows_by_task = buckets[project]
                if tid not in rows_by_task:
                    rows_by_task[tid] = dict(days={}, pricesByDay={}, mainByDay=Counter(), gaps={}, alternatives={})
                targets.append(rows_by_task[tid])
            model = call["model"]
            usage = Usage(*values)
            endpoint = call["endpoint"]
            mid = ModelId(call.get("model_raw") or model, model, endpoint)
            speed = call.get("speed") or ""
            parts = book.cost(mid, usage, speed=speed)
            actual = _cost(parts)
            recorded = model if actual is not None else book.unpriced_label(mid, speed=speed)
            worker = call["is_subagent"] == "1"
            policy_models = [model if worker else _capped_model(model, ceiling) for *_, ceiling in trials[tid]]
            # The task's trial labels describe its dominant model. Preserve the exact
            # targets used for other main models when a task spans several models.
            if policy_models and not worker and model != task["m"]:
                task.setdefault("modelTrials", {})[model] = policy_models

            quotes = {model: parts}

            def quote(target):
                if target not in quotes:
                    quotes[target] = book.cost(ModelId(mid.raw, target, endpoint), usage, speed=speed)
                return _cost(quotes[target])

            for bucket in targets:
                daily = bucket["days"].setdefault(day, [0] * 6)
                for i, value in enumerate([1, *values]):
                    daily[i] += value
                _price_call(bucket, day, recorded, actual, worker, policy_models, quote)
            # Price before aggregating so thresholds, endpoints and cache durations
            # match recorded costs. Interactive alternatives use priced main calls only.
            if models and tid and not worker and actual is not None:
                totals = [bucket["alternatives"].setdefault(day, [0] * len(models)) for bucket in targets]
                for i, target in enumerate(models):
                    price = quote(target)
                    for amounts in totals:
                        if amounts[i] is not None:
                            amounts[i] = None if price is None else amounts[i] + price
            if threads is not None or inspection is not None:
                event = context_history.call_event(call, timestamp, task["n"], usage)
                projects.setdefault(project, []).append(event)
                event.update(parts=_components(parts), cost=actual)
                if inspection is not None and tid and not worker:
                    target = quotes.get(task.get("suggested"))
                    output_price = None if target is None else round(target["output"] * 1_000_000_000)
                    main_calls[tid].append((event, output_price))
                if speed == "fast":
                    event["speed"] = speed
                if recorded != model:
                    event["unpriced"] = recorded
                if endpoint in ("regional", "global"):
                    event["endpoint"] = endpoint
                if threads is not None:
                    thread = threads.get(call.get("context_thread"))
                    if thread is None:
                        raise ValueError("Context history and calls.csv are from different scans. Regenerate the reports together.")
                    thread["events"].append(event)
                else:
                    event["session"] = sessions.setdefault(call.get("session"), f"Session {len(sessions) + 1}")
                    inspection["legacy"].append(event)

    labels = _label_projects(projects, inspection is None or inspection["projectNames"])
    if inspection is not None:
        inspection["projects"] = _project_views(tasks, labels, buckets, inspection.get("projectScope", ""))
        inspection["effortHistory"] = effort_history(tasks, rows, main_calls)
        catalog = report.get("project_catalog", {})
        for view in inspection["projects"].values():
            if view["id"] in catalog:
                view["info"] = repositories.display_info(catalog[view["id"]], inspection["projectNames"])
    for row in rows:
        days = tasks[row["id"]]["days"].values()
        counts = [sum(day[i] for day in days) for i in range(6)]
        tokens = row["token_categories"]
        if counts[:2] + [counts[2] + counts[3], *counts[4:]] != [
                row["calls"], tokens["input"], tokens["cache_write"], tokens["cache_read"], tokens["output"]]:
            raise ValueError("Task totals differ from calls.csv. Use reports from the same run.")
    return list(tasks.values())


def render(report_dir, destination, book, *, report=None, summarize_month=None, model=None, region=None,
           include_requests=False, include_project_names=True, available_models=None, mode=None, price_origin=None,
           expect_month=None, ai_summary=None, summary_period="all", expect_summary=None):
    if destination.suffix.lower() != ".html":
        raise ValueError("Choose an .html output file.")
    if report is None:
        report = _read_report(report_dir)
    source = report.get("source", {})
    filters = source.get("filters", {})
    fallback = [source.get("projects_dir") or str(report_dir.resolve()), filters.get("project"), filters.get("entrypoint")]
    scope = report.get("review_scope") or hashlib.sha256(json.dumps(fallback).encode()).hexdigest()
    threads = context_history.timeline(report["context_threads"]) if "context_threads" in report else None
    inspection = dict(requests=include_requests, projectNames=include_project_names, legacy=[], projectScope=scope,
                      rebuildMin=REBUILD_MIN_TOKENS, resultMin=BIG_RESULT_TOKENS, charsPerToken=CHARS_PER_TOKEN)
    models = list(dict.fromkeys(available_models)) if available_models else list(book.models)
    if any(not name.strip() for name in models):
        raise ValueError("Provide a nonempty model ID for --available-model.")
    data = snapshot(report_dir, book, report=report, threads=threads, inspection=inspection, include_requests=include_requests,
                    models=models)
    digest = rates_digest(book)
    saved = source.get("pricing_table") == book.table()
    bundled = book.table() == PriceBook().table()
    inspection["reporting"] = dict(mode=mode, generated=report.get("generated_at"),
                                   confidence=source.get("min_confidence"), limitedModels=bool(available_models),
                                   since=filters.get("since"), until=filters.get("until"),
                                   known="since" in filters and "until" in filters,
                                   bundled=bundled, verified="tasks_sha256" in report,
                                   ratesDigest=digest, priceOrigin=price_origin, ratesSaved=saved,
                                   namesHiddenAtScan=source.get("include_project_names") is False,
                                   needsPricing=not saved and (not bundled or "pricing_table" in source),
                                   repriced=source.get("pricing_sha256", digest) != digest or
                                   ("pricing_table" in source and not saved))
    settings = dict(scope=scope, legacyScopes=report.get("review_legacy_scopes", []),
                    models=[dict(id=m, name=_friendly(m) if m.startswith("claude-") else m, tier=tier_of(m),
                                 example=m in TIER_EXAMPLE.values()) for m in models],
                    efforts=EFFORTS, classes=sorted(POLICY), policy=POLICY)
    history = {"available": threads is not None, "threads": list((threads or {}).values())}
    for thread in history["threads"]:
        thread["events"].sort(key=lambda event: event["ts"])
    reviews = monthly_reviews(data, report)
    # Bind commands to the exact preview, even if a later scan replaces all three files.
    if summarize_month:
        _check_month(reviews, summarize_month, expect_month)
    inspection["reporting"]["monthDigests"] = {m: _digest(row) for m, row in reviews.items()}
    if any(row["current"]["totals"]["calls"] for row in reviews.values()):
        figures = overview_summary.evidence(data, summary_period)
        inspection["reporting"]["summaryDigest"] = _digest(figures)
        if ai_summary:
            _check_summary(figures, expect_summary)
            inspection["overviewSummary"] = overview_summary.generate(report_dir, figures, ai_summary, model, region)
    elif ai_summary:
        raise ValueError("Choose a report with recorded calls for the AI summary.")
    add_narratives(reviews, report_dir, summarize_month, model, region)
    assets = files("ccmonitor").joinpath("assets")
    template = assets.joinpath("dashboard.html").read_text(encoding="utf-8")
    template = template.replace("__LAYOUT_CSS__", assets.joinpath("layout.css").read_text(encoding="utf-8"))
    for script in ("inspection", "projects", "organization", "reviews", "trends", "navigation", "settings",
                   "overview", "help"):
        template = template.replace(f"__{script.upper()}_JS__", assets.joinpath(f"{script}.js").read_text(encoding="utf-8"))
    # Substitute once so neither transcript nor model text can act as a template marker.
    payloads = {"__TASKS_JSON__": data, "__MONTHLY_JSON__": reviews, "__CONTEXT_JSON__": history,
                "__INSPECTION_JSON__": inspection, "__REVIEW_SETTINGS__": settings}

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


def add_render_options(parser):
    parser.add_argument("--include-requests", action="store_true",
                        help="embed request excerpts for all tasks in the HTML (default: flagged only)")
    names = parser.add_mutually_exclusive_group()
    # Distinguish an explicit request for names from the default for --aggregate-only.
    names.add_argument("--include-project-names", action="store_true", default=None,
                       help="show project directory names in the HTML (default). Only duplicates get numbers")
    names.add_argument("--hide-project-names", dest="include_project_names", action="store_false", default=None,
                       help="use numbered project labels instead of directory names in the HTML")
    parser.add_argument("--available-model", action="append", metavar="MODEL_ID",
                        help="limit interactive comparisons to this model ID (repeatable, default: all priced models)")
    parser.add_argument("--mode", choices=("api", "subscription", "bedrock", "task"),
                        help="initial reporting mode for Overview and Trends")
    parser.add_argument("--ai-summary", choices=("claude-cli", "bedrock"),
                        help="opt in to an Overview summary from aggregate usage statistics")
    parser.add_argument("--summary-model", metavar="MODEL_ID",
                        help="summary model (Claude CLI default: haiku, required for Bedrock)")
    parser.add_argument("--summary-period", metavar="YYYY-MM",
                        help="limit the Overview summary to one month (default: all dates)")


def check_summary_options(parser, args):
    monthly = getattr(args, "summarize_month", None)
    preview = getattr(args, "preview_summary", False)
    if args.ai_summary and (monthly or getattr(args, "preview_month", None) or preview
                            or getattr(args, "aggregate_only", False) or getattr(args, "dry_run", False)):
        parser.error("--ai-summary requires a dashboard build without previews, monthly commentary or dry runs")
    if args.summary_model is not None and not args.summary_model.strip():
        parser.error("Provide a nonempty --summary-model")
    if (monthly or args.ai_summary == "bedrock") and not args.summary_model:
        parser.error("Bedrock summaries require --summary-model")
    if args.summary_model and not (monthly or args.ai_summary):
        parser.error("--summary-model requires --ai-summary or --summarize-month")
    if args.summary_period is not None and not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", args.summary_period):
        parser.error("--summary-period requires a month in YYYY-MM format")
    if (args.summary_period is not None or getattr(args, "expect_summary", None)) and not (args.ai_summary or preview):
        parser.error("--summary-period and --expect-summary require --ai-summary or --preview-summary")


def _check_summary(figures, expected):
    if expected is not None and _digest(figures) != expected:
        raise ValueError("Summary figures differ from the dashboard. Check the report and preview again.")


def build_dashboard(args, report_dir, destination, prices, report):
    try:
        names = args.include_project_names
        if names is None:
            names = report.get("source", {}).get("include_project_names", True)
        render(report_dir, destination, prices, report=report, summarize_month=getattr(args, "summarize_month", None),
               model=getattr(args, "summary_model", None), region=args.aws_region, mode=args.mode,
               include_requests=args.include_requests, include_project_names=names is True, price_origin=args.price_origin,
               available_models=args.available_model, expect_month=getattr(args, "expect_month", None),
               ai_summary=args.ai_summary, summary_period=args.summary_period or "all",
               expect_summary=getattr(args, "expect_summary", None))
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f"Dashboard: {error}", file=sys.stderr)
        return 1
    path = destination.resolve()
    if getattr(args, "open", False):
        import webbrowser
        try:
            opened = webbrowser.open(path.as_uri())
        except (OSError, webbrowser.Error):
            opened = False
        if opened:
            print(f"Dashboard saved to {path}")
            print("If your browser didn't open the dashboard, open the file above.")
        else:
            print(f"Could not launch a browser. Open {path} manually.", file=sys.stderr)
    else:
        print(f"Open {path} in your browser.")
    return 0


def dashboard_main(argv):
    parser = argparse.ArgumentParser(prog="ccmonitor dashboard", description=__doc__)
    add_config_options(parser)
    parser.add_argument("--from", dest="report_dir", type=Path, default=Path("out"),
                        help="directory containing tasks.json and calls.csv (default: out)")
    parser.add_argument("--output", type=Path, help="HTML destination (default: REPORT_DIR/dashboard.html)")
    parser.add_argument("--pricing", type=Path, help="override the saved report rates with a local USD price table")
    parser.add_argument("--expect-pricing", metavar="SHA256", help="require the same rates as the displayed dashboard")
    parser.add_argument("--expect-month", metavar="SHA256", help="verify monthly figures before preview or commentary")
    parser.add_argument("--expect-summary", metavar="SHA256", help="require the same Overview figures as the preview")
    add_render_options(parser)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--summarize-month", metavar="YYYY-MM",
                      help="generate or reuse a Bedrock narrative for this month")
    mode.add_argument("--preview-month", metavar="YYYY-MM",
                      help="print the monthly aggregate input locally and exit")
    mode.add_argument("--preview-summary", action="store_true",
                      help="print the Overview summary input locally without making any requests")
    parser.add_argument("--aws-region", help="AWS region for the optional summary")
    args = parser.parse_args(argv)
    check_summary_options(parser, args)
    if args.aws_region and not (args.summarize_month or args.ai_summary == "bedrock"):
        parser.error("--aws-region requires --summarize-month or --ai-summary bedrock")
    if args.expect_month and not (args.summarize_month or args.preview_month):
        parser.error("--expect-month requires --preview-month or --summarize-month")
    destination = args.output or args.report_dir / "dashboard.html"
    try:
        config = load_config(args.config, args.no_config)
        report = _read_report(args.report_dir)
        prices = _dashboard_prices(report, args.pricing, config.pricing or DEFAULT_PRICING)
        source = report.get("source", {})
        args.price_origin = ("explicit" if args.pricing else "saved" if "pricing_table" in source
                             else "configured" if config.pricing else "bundled")
        digest = rates_digest(prices)
        if args.expect_pricing is not None and digest != args.expect_pricing:
            raise ValueError("Rates differ from the dashboard. Supply its original --pricing file or rebuild and preview again.")
        if "tasks_sha256" not in report:
            print("Dashboard: unverified legacy tasks. No tasks_sha256 in usage.json.", file=sys.stderr)
        if source.get("pricing_sha256", digest) != digest:
            if not args.pricing and not args.expect_pricing:
                raise ValueError("Rates differ from this scan. Pass --pricing explicitly to restore or change them.")
            print("Dashboard: rates differ from this scan. Estimates have been recalculated.", file=sys.stderr)
        if args.preview_month or args.preview_summary:
            data = snapshot(args.report_dir, prices, report=report)
            if args.preview_summary:
                figures = overview_summary.evidence(data, args.summary_period or "all")
                _check_summary(figures, args.expect_summary)
                print(json.dumps(figures, sort_keys=True, indent=2))
                return 0
            reviews = monthly_reviews(data, report)
            _check_month(reviews, args.preview_month, args.expect_month)
            print(json.dumps(reviews[args.preview_month], sort_keys=True, indent=2))
            return 0
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f"Dashboard: {error}", file=sys.stderr)
        return 1
    return build_dashboard(args, args.report_dir, destination, prices, report)
