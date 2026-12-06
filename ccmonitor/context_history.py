"""Export anonymous thread references and recorded compactions for the offline timeline."""
from collections import Counter
from datetime import timezone
from uuid import uuid4


def utc_stamp(timestamp):
    return timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _token_count(value):
    return value if type(value) is int and value >= 0 else None


def context_threads(dataset):
    sessions, workers, threads = {}, Counter(), {}
    indices = {}
    call_threads = {}
    # A CSV row from a different scan must never pick up this report's compactions.
    run = uuid4().hex

    def thread(chain, session, worker, record_key):
        unlinked = worker and chain not in dataset.agents
        identity = (chain, record_key if unlinked else None)
        if identity not in indices:
            sid = session or (dataset.agents[chain].session_id if chain in dataset.agents else None) or chain
            session_n = sessions.setdefault(sid, len(sessions) + 1)
            name = "Main"
            if worker:
                workers[session_n] += 1
                name = ("Unlinked worker event" if unlinked else "Worker") + f" {workers[session_n]}"
            n = len(threads) + 1
            ref = f"{run}-{n}"
            indices[identity] = ref
            threads[ref] = dict(n=n, label=f"Session {session_n} · {name}", compactions=[])
        return indices[identity]

    for call in dataset.calls:
        call_threads[call.key] = thread(call.chain, call.session_id, call.is_subagent, call.key)
    seen_markers = set()
    for index, event in enumerate(dataset.events):
        if event.kind != "compact":
            continue
        if event.record_uuid:
            marker = (event.chain, event.record_uuid)
            if marker in seen_markers:
                continue
            seen_markers.add(marker)
        worker = event.chain in dataset.agents or event.is_sidechain
        ref = thread(event.chain, event.session_id, worker, ("compaction", index))
        details = event.detail
        trigger = details.get("trigger")
        threads[ref]["compactions"].append(dict(
            kind="compaction", ts=utc_stamp(event.ts), trigger=trigger if trigger in ("auto", "manual") else "unknown",
            before=_token_count(details.get("preTokens")), after=_token_count(details.get("postTokens"))))
    return call_threads, threads


def timeline(threads):
    """Restore markers only from a report that provides thread-aware scan data."""
    return {ref: dict(n=thread["n"], label=thread["label"], events=list(thread["compactions"]))
            for ref, thread in threads.items()}


def add_call(threads, row, timestamp, owner, usage):
    thread = threads.get(row.get("context_thread"))
    if thread is None:
        raise ValueError("Context history and calls.csv are from different scans. Regenerate the reports together.")
    thread["events"].append(dict(
        kind="call", ts=utc_stamp(timestamp), task=owner or None, context=usage.context, input=usage.input,
        cache_read=usage.cache_read, cache_write_5m=usage.cache_write_5m, cache_write_1h=usage.cache_write_1h,
        write_ttl_known=row["cache_write_ttl_known"] == "1"))
