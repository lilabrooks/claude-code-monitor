"""Local transcript summaries and a counts-only export. No classifiers or saved labels."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from .classify import attribute
from .monthly import TOKEN_COLUMNS

UTC = timezone.utc


def windows(day: date | None, days: int, now: datetime):
    """Equal UTC windows, cutting both final days at the same clock time for live reports."""
    day = day or now.date()
    if day > now.date():
        raise ValueError("Choose a UTC date on or before today.")
    stop = datetime.combine(day + timedelta(days=1), time.min, UTC)
    length = timedelta(days=days)
    start = stop - length
    return (start, min(now, stop)), (start - length, min(now, stop) - length)


def _owners(ds):
    # Match the scanner even for a worker whose launching prompt predates the window.
    tasks = attribute(ds.full if ds.full is not None else ds).tasks
    return {call.key: n for n, task in enumerate(tasks) for call in task.calls}


def _counts(calls, owners):
    tokens = {name: sum(getattr(c.usage, name) for c in calls) for name in TOKEN_COLUMNS}
    owned = [c for c in calls if c.key in owners]
    return dict(calls=len(calls), active_tasks=len({owners[c.key] for c in owned}),
                unattributed_calls=len(calls) - len(owned), tokens=tokens, total_tokens=sum(tokens.values()),
                attributed_tokens=sum(c.usage.context + c.usage.output for c in owned))


def export_counts(ds, directory: Path):
    """Allow only UTC months and numeric usage. Never filter a private report after the fact."""
    owners = _owners(ds)
    months = defaultdict(list)
    for call in ds.calls:
        months[call.ts.astimezone(UTC).strftime("%Y-%m")].append(call)
    result = {"version": 1, "totals": _counts(ds.calls, owners),
              "months_utc": {k: _counts(v, owners) for k, v in sorted(months.items())}}
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "aggregate.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Share only {path} (UTC months and usage counts).")


def _cost(calls, book):
    """Match the dashboard's per-call rounding. A priced zero is still known."""
    amount = 0
    excluded = Counter()
    for call in calls:
        parts = book.cost(call.model, call.usage, speed=call.speed)
        if parts is None:
            excluded[book.unpriced_label(call.model, speed=call.speed)] += 1
        else:
            amount += round(parts["total"] * 1e9)
    return (amount / 1e9 if excluded.total() < len(calls) else None), excluded


def _dollars(amount):
    if amount is None:
        return "unavailable"
    return "<$0.01" if 0 < amount < .01 else f"${amount:,.2f}"


def _quantity(n, noun):
    return f"{n:,} {noun}{'' if n == 1 else 's'}"


def _exclusions(excluded, total):
    # Model IDs are supplied by local transcripts. Don't emit terminal controls.
    labels = ", ".join(f"{model if model.isprintable() else ascii(model)} ({_quantity(count, 'call')})"
                       for model, count in sorted(excluded.items()))
    return f"{excluded.total():,} of {_quantity(total, 'call')} excluded from cost · {labels}"


def _estimate(cost, excluded, total):
    label = _dollars(cost)
    if excluded:
        if cost is not None:
            label += " partial"
        label += " · " + _exclusions(excluded, total)
    return label


def top_sessions(ds, book, by, limit):
    groups = defaultdict(list)
    for call in ds.calls:
        groups[call.session_id or call.chain].append(call)
    rows = []
    missing = Counter()
    for n, calls in enumerate(groups.values(), 1):
        cost, excluded = _cost(calls, book)
        missing.update(excluded)
        tokens = sum(c.usage.context + c.usage.output for c in calls)
        metric = tokens if by == "tokens" else cost
        last = calls[-1].ts.astimezone(UTC).strftime("%Y-%m-%d %H:%M")
        rows.append((metric, f"Session {n} · last {last} UTC · {_quantity(len(calls), 'call')} · "
                             f"{tokens:,} tokens · est. {_estimate(cost, excluded, len(calls))}"))
    print(f"Top sessions by {by} · tokens include cache reads")
    if missing and by == "cost":
        if missing.total() == len(ds.calls):
            print("Cost ranking unavailable. No sessions have priced calls.")
        else:
            print("Partial ranking by known cost. Sessions with no priced calls sort last.")
    for _, label in sorted(rows, key=lambda r: r[0] if r[0] is not None else -1, reverse=True)[:limit]:
        print(label)
    if missing and len(rows) > limit:
        print("Across all sessions · " + _exclusions(missing, len(ds.calls)))
    if not rows:
        print("No recorded calls.")


def quick_summary(ds, book, periods):
    owners = _owners(ds)
    results = []
    for name, (start, end) in zip(("Current", "Previous"), periods):
        calls = [c for c in ds.calls if start <= c.ts < end]
        print(f"{name} · {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC (end excluded)")
        if not calls:
            print("No recorded calls.")
            results.append(None)
            continue
        counts = _counts(calls, owners)
        tasks = counts["active_tasks"]
        average = counts["attributed_tokens"] / tasks if tasks else None
        cost, excluded = _cost(calls, book)
        avg = f"{average:,.0f}" if average is not None else "unavailable"
        print(f"{_quantity(len(calls), 'call')} · {_quantity(tasks, 'active task')} · "
              f"{counts['total_tokens']:,} tokens incl. reads · "
              f"{avg} attributed tokens/task · est. {_estimate(cost, excluded, len(calls))}")
        results.append((counts["total_tokens"], average, None if excluded else cost))
    if len(results) == 2:
        if None in results:
            print("Change unavailable. Both periods need recorded calls.")
            return
        changes = []
        for label, now, before in zip(("tokens", "tokens/task", "est. cost"), *results):
            value = "unavailable" if now is None or not before else f"{(now / before - 1):+.1%}"
            changes.append(f"{label} {value}")
        print("Change · " + " · ".join(changes))
