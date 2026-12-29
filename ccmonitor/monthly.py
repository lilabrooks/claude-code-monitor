"""Calendar-month comparisons from the dashboard's priced task-day records."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from .classify import POLICY

TOKEN_COLUMNS = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")


def _fields():
    return dict.fromkeys(("tasks", "calls", *TOKEN_COLUMNS, "cost", "savings", "flagged",
                          "unpriced", "unpriced_trials", "trial_calls"), 0)


def _timestamp(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc) if value else None


def _period(task_days, start, end, since, until, known_window):
    totals, types = _fields(), {}
    last_day = end.isoformat()
    for task, days in task_days:
        included = [day for day in days if day <= last_day]
        if not included:
            continue
        # Only fixed taxonomy names may enter the optional Bedrock request.
        category = "unattributed" if task.get("unattributed") else task["c"]
        if category not in POLICY and category != "unattributed":
            category = "unknown"
        group = types.setdefault(category, _fields())
        actual = matched = missing = main = excluded = 0
        alternatives = []
        for day in included:
            recorded, *options = task["pricesByDay"][day]
            calls = task["days"][day][0]
            gap = task.get("gaps", {}).get(day, {})
            missing += calls if recorded is None else sum(gap.get("recorded", {}).values())
            actual += recorded or 0
            if not task["flag"]:
                continue
            candidates = task["mainByDay"].get(day, 0) if "mainByDay" in task else calls
            main += candidates
            if recorded is None or not options or None in options:
                excluded += candidates
                continue
            excluded += gap.get("excludedMain", 0)
            matched += recorded - gap.get("excludedCost", 0)
            if not alternatives:
                alternatives = [0] * len(options)
            for i, price in enumerate(options):
                alternatives[i] += price
        # Select a scope once per task, after summing the matched calls across days.
        saving = matched - max(alternatives, default=0)
        usage = [sum(values) for values in zip(*(task["days"][day] for day in included))]
        for bucket in (group, totals):
            bucket["tasks"] += int(not task.get("unattributed"))
            bucket["flagged"] += int(task["flag"] and main > 0)
            bucket["unpriced"] += missing
            bucket["unpriced_trials"] += excluded
            bucket["trial_calls"] += main
            bucket["cost"] += actual
            bucket["savings"] += saving
            for name, count in zip(("calls", *TOKEN_COLUMNS), usage):
                bucket[name] += count
    for bucket in (totals, *types.values()):
        main = bucket.pop("trial_calls")
        priced = bucket["calls"] > bucket["unpriced"]
        comparable = not main or main > bucket["unpriced_trials"]
        bucket["cost"] = bucket["cost"] / 1e9 if priced else None
        bucket["savings"] = bucket["savings"] / 1e9 if priced and comparable else None
    midnight = datetime.combine(start, time.min, timezone.utc)
    after = datetime.combine(end + timedelta(days=1), time.min, timezone.utc)
    clipped = not known_window or (since and since > midnight) or (until and until < after)
    coverage = "empty" if not totals["calls"] else ("partial" if clipped else "observed")
    return dict(start=start.isoformat(), end=end.isoformat(), coverage=coverage, totals=totals, types=types)


def monthly_reviews(tasks, report):
    """Build the local UI and optional model input from the same aggregate evidence."""
    grouped = defaultdict(list)
    for task in tasks:
        months = defaultdict(list)
        for day in task["days"]:
            months[day[:7]].append(day)
        for month, days in months.items():
            grouped[month].append((task, days))
    generated = _timestamp(report.get("generated_at"))
    filters = report.get("source", {}).get("filters", {})
    since, until = (_timestamp(filters.get(key)) for key in ("since", "until"))
    as_of = generated.date() if generated else None
    months = set(grouped)
    if generated:
        month_start = generated.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if (until is None or until > month_start) and (since is None or since <= generated):
            months.add(as_of.strftime("%Y-%m"))
    periods = {}

    def period(start, end):
        if (start, end) not in periods:
            periods[start, end] = _period(grouped[start.strftime("%Y-%m")], start, end, since, until,
                                          generated is not None and "since" in filters and "until" in filters)
        return periods[start, end]

    reviews = {}
    for month in sorted(months):
        start = date.fromisoformat(month + "-01")
        end = start.replace(day=monthrange(start.year, start.month)[1])
        prior_end = start - timedelta(days=1)
        prior_start = prior_end.replace(day=1)
        scan_month = as_of is not None and start <= as_of <= end
        if scan_month:
            end = as_of
            prior_end = prior_end.replace(day=min(end.day, prior_end.day))
        reviews[month] = dict(current=period(start, end), previous=period(prior_start, prior_end),
                              as_of=as_of.isoformat() if scan_month else None)
    return reviews
