"""Per-task token reconciliation for one session window, and an optional ccusage cross-check.

    python3 -B scripts/reconcile.py SESSION_ID [--since ISO] [--until ISO] [--ccusage export.json]

Prints input / cache write / cache read / output for each task's main thread and
subagent calls in the window, the unattributed bucket, and the session total, and
checks that assigned + unattributed == total in every category. With --ccusage, the
file is the output of `ccusage claude session --id SESSION_ID --json --offline
--no-cost`; its entry timestamps are matched to the source lines of each deduplicated
response, using token counts to resolve ties, and the totals are compared. ccusage is an
independent offline check only; nothing here imports or runs it.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccmonitor.classify import CATEGORIES, attribute, categories, task_id  # noqa: E402
from ccmonitor.parse import DEFAULT_PROJECTS_DIR, load  # noqa: E402


def _ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _row(name, cats):
    tot = sum(cats.values())
    return f"{name:<22}" + " / ".join(f"{cats[k]:>9,}" for k in CATEGORIES) + f"   = {tot:,}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("session")
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--ccusage", type=Path)
    ap.add_argument("--projects-dir", type=Path, default=DEFAULT_PROJECTS_DIR)
    a = ap.parse_args(argv)
    since, until = _ts(a.since), _ts(a.until)
    inwin = lambda c: (since is None or c.ts >= since) and (until is None or c.ts < until)

    ds = load(a.projects_dir)
    att = attribute(ds)  # built on all data; the window only selects calls
    sess = [c for c in ds.calls if c.session_id == a.session]
    win = [c for c in sess if inwin(c)]
    print(f"session {a.session}: {len(sess)} calls, {sum(sum(categories([c]).values()) for c in sess):,} tokens; "
          f"window: {len(win)} calls")
    print(" " * 22 + " / ".join(f"{k:>9}" for k in CATEGORIES))
    assigned = {k: 0 for k in CATEGORIES}
    for i, t in enumerate(sorted((t for t in att.tasks if t.session_id == a.session), key=lambda t: t.ts)):
        tw = [c for c in t.calls if inwin(c)]
        if not tw:
            continue
        for part, cs in (("main", [c for c in tw if not c.is_subagent]), ("agent", [c for c in tw if c.is_subagent])):
            if cs:
                cats = categories(cs)
                for k in CATEGORIES:
                    assigned[k] += cats[k]
                print(_row(f"task {t.ts[11:23]} {part}", cats))
    un = categories([c for c, _ in att.unattributed if c.session_id == a.session and inwin(c)])
    total = categories(win)
    print(_row("unattributed", un))
    print(_row("total", total))
    ok = all(assigned[k] + un[k] == total[k] for k in CATEGORIES)
    print("assigned + unattributed == total in every category:", ok)
    for chain, (tid, how) in att.owners.items():
        run = ds.agents[chain]
        if run.session_id == a.session:
            print(f"agent {run.agent_id}: owner {tid} via {how}")

    if a.ccusage:
        data = json.loads(a.ccusage.read_text())
        entries = (data.get("entries") or data.get("data") or data) if isinstance(data, dict) else data
        if isinstance(entries, dict):
            entries = entries.get("entries", [])
        if not isinstance(entries, list):
            entries = []
        bad = sum(1 for e in entries if not isinstance(e, dict))
        entries = [e for e in entries if isinstance(e, dict)]  # null or non-object rows are skipped, counted
        print(f"ccusage export: {len(entries)} entries" + (f" ({bad} non-object rows skipped)" if bad else ""))
        return _compare(entries, sess, ok, a.projects_dir, a.session, att)
    return 0 if ok else 1


def _line_index(projects_dir: Path, session: str) -> dict:
    """call key -> (every timestamp its lines were written with, final usage), from the raw files."""
    from ccmonitor.parse import _usage, call_key
    idx: dict = {}
    files = [*projects_dir.glob(f"*/{session}.jsonl"), *projects_dir.glob(f"*/{session}/subagents/**/*.jsonl")]
    for f in files:
        with f.open(encoding="utf-8", errors="replace") as records:
            for line in records:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):  # JSON null, a list or a scalar: skip, keep reading
                    continue
                m = d.get("message")
                if d.get("type") != "assistant" or not isinstance(m, dict) or not isinstance(m.get("usage"), dict):
                    continue
                if not isinstance(d.get("timestamp"), str):
                    continue
                if m.get("model") == "<synthetic>":
                    continue
                chain = str(f) if "/subagents/" in str(f) else f"session:{d.get('sessionId') or f}"
                k = call_key(m.get("id"), d.get("requestId"), d.get("sessionId") or "", chain, d.get("uuid"))
                ts_set, _ = idx.get(k, (set(), None))
                ts_set.add(_ts(d.get("timestamp")))
                idx[k] = (ts_set, _usage(m["usage"])[0])
    return idx


def _compare(entries, calls, ok, projects_dir, session, att) -> int:
    fields = {"input": "inputTokens", "cache_write": "cacheCreationTokens", "cache_read": "cacheReadTokens",
              "output": "outputTokens"}
    theirs = {k: sum(int(e.get(v) or 0) for e in entries) for k, v in fields.items()}
    ours = categories(calls)
    by_key = {c.key: c for c in calls}
    first_ts = {c.ts for c in calls}
    single = sum(1 for e in entries if isinstance(e.get("timestamp"), str) and _ts(e["timestamp"]) in first_ts)
    print(f"matched on this tool's one retained timestamp per call: {single} of {len(entries)}")
    idx = _line_index(projects_dir, session)
    owner = {c.key: task_id(t) for t in att.tasks for c in t.calls}
    matched, ambiguous, unmatched, used = 0, 0, 0, set()
    per_task: dict = {}
    for e in entries:
        ets = _ts(e.get("timestamp")) if isinstance(e.get("timestamp"), str) else None
        cands = [k for k, (tss, _) in idx.items() if ets in tss and k in by_key and k not in used]
        if len(cands) > 1:  # same timestamp on several responses: use the usage to choose
            cands = [k for k in cands if all(
                getattr(idx[k][1], category) == int(e[field])
                for category, field in fields.items() if e.get(field) is not None
            )]
        if len(cands) == 1:
            matched += 1
            used.add(cands[0])
            tk = owner.get(cands[0], "unattributed")
            acc = per_task.setdefault(tk, {k: 0 for k in CATEGORIES})
            for k, v in fields.items():
                acc[k] += int(e.get(v) or 0)
        elif cands:
            ambiguous += 1
        else:
            unmatched += 1
    print(f"matched to a unique response via all its line timestamps and usage: {matched} of {len(entries)} "
          f"(ambiguous {ambiguous}, unmatched {unmatched}, left unattributed)")
    for k in CATEGORIES:
        print(f"  {k:<12} ccmonitor {ours[k]:>12,}   ccusage {theirs[k]:>12,}   diff {ours[k] - theirs[k]:,}")
    mine = {}
    for c in calls:
        tk = owner.get(c.key, "unattributed")
        acc = mine.setdefault(tk, {k: 0 for k in CATEGORIES})
        for k in CATEGORIES:
            acc[k] += getattr(c.usage, k)
    same = all(mine.get(t) == v for t, v in per_task.items()) and set(mine) == set(per_task)
    print(f"per-task totals, ccusage entries routed through the matched responses vs ccmonitor: "
          f"{'identical' if same else 'DIFFER'} across {len(mine)} tasks")
    return 0 if ok and matched == len(entries) == len(calls) and ours == theirs and same else 1


if __name__ == "__main__":
    raise SystemExit(main())
