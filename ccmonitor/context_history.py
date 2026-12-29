"""Export anonymous thread and project references for the offline timeline."""
import hashlib
import json
from collections import Counter
from datetime import timezone
from uuid import uuid4

from .analyze import BIG_RESULT_TOKENS, CHARS_PER_TOKEN


def utc_stamp(timestamp):
    return timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _token_count(value):
    return value if type(value) is int and value >= 0 else None


def project_id(scope, path, known=True):
    """Keep the same project identity across scans without exposing directory paths."""
    key = json.dumps(["project", scope, known, path]).encode()
    return hashlib.sha256(key).hexdigest()


def context_threads(dataset, scope=""):
    sessions, workers, threads = {}, Counter(), {}
    indices = {}
    call_threads = {}
    # A CSV row from a different scan must never pick up this report's compactions.
    run = uuid4().hex

    def marker_project(record):
        # A session can visit another directory even without a model call there.
        return project_id(scope, record.cwd) if record.cwd else None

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
            # Keep the original timestamp and size arrays readable by older versions.
            threads[ref] = dict(n=n, label=f"Session {session_n} · {name}", compactions=[],
                                api_errors=[], large_results=[], error_projects=[], result_projects=[])
        return indices[identity]

    for call in dataset.calls:
        call_threads[call.key] = thread(call.chain, call.session_id, call.is_subagent, call.key)
    seen_markers = set()
    for index, event in enumerate(dataset.events):
        if event.kind == "api_error":
            ref = thread(event.chain, event.session_id, event.chain in dataset.agents or event.is_sidechain,
                         ("error", index))
            threads[ref]["api_errors"].append(utc_stamp(event.ts))
            threads[ref]["error_projects"].append(marker_project(event))
            continue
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
            before=_token_count(details.get("preTokens")), after=_token_count(details.get("postTokens")),
            projectId=marker_project(event)))
    # Keep only sizes and timestamps. A tool result has no reliable task owner.
    for index, result in enumerate(dataset.tool_results):
        tokens = result.chars // CHARS_PER_TOKEN
        if tokens >= BIG_RESULT_TOKENS:
            ref = thread(result.chain, result.session_id, result.chain in dataset.agents or result.is_sidechain,
                         ("result", index))
            threads[ref]["large_results"].append([utc_stamp(result.ts), tokens])
            threads[ref]["result_projects"].append(marker_project(result))
    return call_threads, threads


def timeline(threads):
    """Restore markers only from a report that provides thread-aware scan data."""
    return {ref: dict(n=thread["n"], label=thread["label"], events=list(thread["compactions"]),
                      errors=thread.get("api_errors"), results=thread.get("large_results"),
                      errorProjects=thread.get("error_projects"), resultProjects=thread.get("result_projects"))
            for ref, thread in threads.items()}


def call_event(row, timestamp, owner, usage):
    event = dict(
        kind="call", ts=utc_stamp(timestamp), task=owner or None, context=usage.context, input=usage.input,
        cache_read=usage.cache_read, cache_write_5m=usage.cache_write_5m, cache_write_1h=usage.cache_write_1h,
        write_ttl_known=row.get("cache_write_ttl_known") == "1", output=usage.output,
        model=row["model"], effort=row.get("effort") or "unset", worker=row["is_subagent"] == "1")
    if row.get("cache_write_unknown") and not event["write_ttl_known"]:
        event["unknownWrites"] = int(row["cache_write_unknown"])
    if row.get("possible_overlap"):
        event["overlap"] = int(row["possible_overlap"])
    for key in ("model_switch", "session_start", "max_tokens_stop"):
        if row.get(key) == "1":
            event[key] = True
    return event
