"""Local, retrospective output estimates for the dashboard's policy suggestions."""
from collections import defaultdict
from statistics import median

from .classify import EFFORTS, POLICY, SIZES


MIN_SESSIONS = 5


def _session_medians(history, before, exclude):
    observations = defaultdict(list)
    for last_day, session, output_per_call in history:
        if last_day < before and session != exclude:
            observations[session].append(output_per_call)
    return sorted(median(values) for values in observations.values())


def _estimate(history, key, task, session, calls, target):
    # A model switch already has a price delta. Measure the effort contrast
    # within the proposed model so the model change isn't counted twice.
    before = min(task["requested"][:10], min(task["days"]))
    higher, lower = (_session_medians(history[key, level], before, session)
                     for level in (task["e"], target))
    result = dict(sessions=[len(higher), len(lower)])
    if min(result["sessions"]) < MIN_SESSIONS:
        return dict(result, status="sparse")

    # Take the smallest median gap that survives leaving out a session on
    # either side. This sensitivity check is not a confidence interval.
    high, low = median(higher[:-1]), median(lower[1:])
    result["outputPerCall"] = [round(high, 2), round(low, 2)]
    if high <= low:
        return dict(result, status="unclear")
    observed = sum(event["output"] for event, _ in calls) / len(calls)
    if observed <= low:
        return dict(result, status="alreadyLow")

    # Cap the difference at both the historical gap and the task's own
    # excess above the lower-effort benchmark. Scale each output component
    # at its actual target rate (context, endpoint and speed can vary).
    fraction = (min(high, observed) - low) / observed
    slices = defaultdict(lambda: [0, 0])
    for event, output_price in calls:
        tokens = int(event["output"] * fraction)
        if tokens:
            values = slices[event["project"], event["ts"][:10]]
            values[0] += round(output_price * tokens / event["output"])
            values[1] += tokens
    if not slices:
        return dict(result, status="alreadyLow")
    return dict(result, status="estimated",
                slices=[[project, day, *values] for (project, day), values in slices.items()])


def effort_history(tasks, rows, main_calls):
    """Return only numbers, status and report-local project labels, never raw session IDs."""
    history = defaultdict(list)
    candidates = []
    estimates = {}
    for row in rows:
        tid = row["id"]
        task, calls = tasks[tid], main_calls.get(tid)
        if not calls or task["e"] not in EFFORTS:
            continue
        target = task["trials"][0][2] if task.get("suggested") else None
        reduction = target in EFFORTS and EFFORTS.index(target) < EFFORTS.index(task["e"])
        session = row.get("session")
        eligible = (session and task["whole"] and task["c"] in POLICY and task["s"] in SIZES
                    and all(event["model"] == task["m"] and event["effort"] == task["e"]
                            for event, _ in calls))
        if eligible:
            key = task["m"], task["c"], task["s"]
            output = sum(event["output"] for event, _ in calls) / len(calls)
            history[key, task["e"]].append((max(task["days"]), session, output))
        if not reduction:
            continue
        if not eligible or task.get("gaps") or any(price is None for _, price in calls):
            estimates[task["n"]] = dict(status="incomplete")
            continue
        candidates.append((task, session, calls, target))

    for task, session, calls, target in candidates:
        key = task["suggested"], task["c"], task["s"]
        estimates[task["n"]] = _estimate(history, key, task, session, calls, target)
    return dict(minSessions=MIN_SESSIONS, tasks=estimates)
