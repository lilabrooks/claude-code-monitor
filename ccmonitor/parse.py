"""Read Claude Code transcripts (~/.claude/projects) into flat records.

Transcript facts this parser relies on (checked against real files, Claude Code 2.1.x):

* One API response is written as several ``type == "assistant"`` lines, one per
  content block, each repeating the same ``message.id``/``requestId`` and the
  same ``message.usage``. Calls are de-duplicated on that pair; tool_use names
  are collected across all the lines.
* Subagent runs live in ``<project>/<session-id>/subagents/agent-*.jsonl`` and, for
  workflow agents, ``.../subagents/workflows/<workflow>/agent-*.jsonl``, each with an
  ``agent-*.meta.json`` beside it carrying ``agentType``.
* The lines of one response can carry provisional usage (e.g. 1 output token and no
  stop reason) before the final figures; the latest, largest usage is kept.
* A main session can span several transcript files, so main-thread calls are
  chained by session id; each subagent file is its own chain.
* ``usage.cache_creation`` splits writes into ``ephemeral_5m_input_tokens`` and
  ``ephemeral_1h_input_tokens``; when absent the write is counted as 5m.
* ``model == "<synthetic>"`` lines are client-generated (errors, interrupts),
  not billed API calls, and are skipped.
* A call without ``requestId`` is keyed on ``message.id`` within its session, so two
  sessions that reuse a message id stay two calls.
* Agent ownership (see classify.attribute): a subagent's ``.meta.json`` carries the
  launching ``toolUseId``; workflow agents sit under ``workflows/<runId>/`` and the
  launching Workflow call's ``toolUseResult.runId`` names that run. The launch
  record's ``parentUuid`` ancestry leads to the human prompt that owns the run.
  Children also carry a ``promptId``, which several parent records can share.
"""

from __future__ import annotations

import bisect
import json
import re
from dataclasses import dataclass, field
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Iterator

from .pricing import ModelId, Usage, normalize_model

DEFAULT_PROJECTS_DIR = Path.home() / ".claude" / "projects"


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass
class Call:
    key: tuple
    ts: datetime
    chain: str  # transcript file this call belongs to
    session_id: str
    project: str
    is_subagent: bool
    agent_type: str | None
    model: ModelId
    usage: Usage
    thinking_tokens: int = 0
    effort: str | None = None
    stop_reason: str | None = None
    tools: list[str] = field(default_factory=list)
    bash_cmds: list[str] = field(default_factory=list)  # command name of each Bash call
    tool_ids: set = field(default_factory=set, repr=False)
    web_search_requests: int = 0
    git_branch: str | None = None
    entrypoint: str | None = None
    ttl_known: bool = True
    cwd: str | None = None  # raw cwd of the record; None = unknown (never matches --project)
    uuid: str | None = None  # record uuid of the response's first line, for ancestry
    speed: str = ""  # explicit usage.speed only
    unknown_write_tokens: int = 0  # subset of usage.cache_write_5m priced by assumption


@dataclass
class ToolResult:
    ts: datetime
    chain: str
    session_id: str
    project: str
    tool: str
    chars: int
    is_error: bool
    cwd: str | None = None
    is_sidechain: bool = False


@dataclass
class Event:
    ts: datetime
    chain: str
    session_id: str
    kind: str  # "prompt" | "compact" | "api_error"
    detail: dict = field(default_factory=dict)
    cwd: str | None = None
    is_sidechain: bool = False
    record_uuid: str | None = None


@dataclass
class AgentRun:
    """One subagent transcript file, with what links it to its launch."""
    chain: str
    session_id: str
    agent_id: str | None
    agent_type: str
    tool_use_id: str | None  # from .meta.json
    workflow_run: str | None  # workflows/<runId>/ directory
    prompt_id: str | None  # promptId on the child's first record


@dataclass
class Dataset:
    calls: list[Call]
    tool_results: list[ToolResult]
    events: list[Event]
    files_read: int
    bad_lines: int
    # chain -> last call before a time filter's window, for comparisons at the window edge
    prior: dict = field(default_factory=dict)
    # Ownership evidence, from main and agent transcripts.
    agents: dict = field(default_factory=dict)  # chain -> AgentRun
    links: dict = field(default_factory=dict)  # chain -> uuid -> Link
    launches: dict = field(default_factory=dict)  # Agent/Task/Workflow tool_use id -> [(chain, record uuid)]
    launch_results: dict = field(default_factory=dict)  # ("run", runId) | ("agent", agentId) -> tool_use id
    project: str | None = None  # the --project rule a filter applied, if any
    # Set by a filter: the unfiltered dataset (task identity, ownership, footprint) and
    # out-of-window compactions needed only for edge comparisons, not for counts.
    full: "Dataset | None" = None
    context_events: list = field(default_factory=list)


def _result_chars(content) -> int:
    if isinstance(content, str):
        return len(content)
    n = 0
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict):
                if b.get("type") == "text":
                    n += len(b.get("text") or "")
                elif b.get("type") == "image":
                    # Images are billed by pixels, not characters; ~1.6k tokens is a
                    # typical screenshot. Express it in chars (x4) for one unit.
                    n += 1600 * 4
    return n


_SEGMENT = re.compile(r"&&|\|\||;|\||\n")


def _first_word(cmd) -> str:
    """Command name of the first real command: ``cd x && git status`` -> ``git``."""
    if not isinstance(cmd, str):
        return ""
    for seg in _SEGMENT.split(cmd):
        toks = [t for t in seg.split() if not ("=" in t and not t.startswith("-"))]  # drop FOO=bar
        while toks and (toks[0] in ("sudo", "time", "env", "command", "exec") or toks[0].startswith("-")):
            toks = toks[1:]
        if not toks or toks[0] in ("cd", "pushd", "popd", "export", "set", "source", "."):
            continue
        return toks[0].rsplit("/", 1)[-1][:40]
    return ""


# Closed or unclosed (truncated) reminder blocks are removed before anything is kept.
_INJECTED = re.compile(r"<(system-reminder|local-command-stdout|command-message)\b[^>]*>.*?(</\1\s*>|\Z)", re.S)
# Wrappers the client or hooks embed in text; removed from assistant replies before any cut.
_ASSISTANT_INJECTED = re.compile(
    r"<(system-reminder|local-command-stdout|local-command-stderr|local-command-caveat|command-message|"
    r"command-name|command-args|task-notification|bash-input|bash-stdout|bash-stderr|"
    r"user-prompt-submit-hook|ci-monitor-event|side-sessions-event)\b[^>]*>.*?(</\1\s*>|\Z)", re.S)
_AUTOMATED = ("<task-notification", "<side-sessions-event", "<ci-monitor-event", "<local-command",
              "<bash-stdout", "<bash-input", "[artifact comment", "[request interrupted")


def head_tail(text: str, limit: int, tail: int) -> str:
    """Bounded excerpt that keeps the end too: a pasted document often ends with the instruction."""
    if len(text) <= limit:
        return text
    return text[:limit - tail - 7] + "\n[...]\n" + text[-tail:]


def _prompt_text(d: dict, limit: int = 4000) -> str:
    c = (d.get("message") or {}).get("content")
    images = 0
    if isinstance(c, list):
        images = sum(1 for b in c if isinstance(b, dict) and b.get("type") == "image")
        c = "\n".join(b.get("text") or "" for b in c if isinstance(b, dict) and b.get("type") == "text")
    text = _INJECTED.sub(" ", c or "").strip()  # strip before truncating
    if not text and images:
        text = "[image]"
    return head_tail(text, limit, 1000)


def _is_human_prompt(d: dict) -> bool:
    if d.get("isMeta") or d.get("toolUseResult") is not None:
        return False
    if d.get("isCompactSummary") or d.get("isVisibleInTranscriptOnly"):
        return False  # compaction summaries are machine-written
    c = (d.get("message") or {}).get("content")
    if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
        return False
    if not isinstance(c, (str, list)):
        return False
    return not _prompt_text(d).lower().startswith(_AUTOMATED)


def _queued_prompt(d: dict) -> str | None:
    """The text of a queued human instruction at the point it was delivered, else None.

    A prompt typed while Claude is working is written three ways: queue-operation
    enqueue/remove records (bookkeeping, no uuid), and one ``attachment`` record of type
    ``queued_command`` linked into the conversation where it was delivered. Only the
    attachment is delivery. Task notifications, CI and other automated events use the same
    record with another ``commandMode`` or ``origin.kind``, or an automated tag, and are not
    human prompts.
    """
    if d.get("type") != "attachment" or d.get("isSidechain"):
        return None
    a = d.get("attachment")
    if not isinstance(a, dict) or a.get("type") != "queued_command" or a.get("commandMode") != "prompt":
        return None
    origin = a.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if kind not in ("human", None):
        return None
    text = a.get("prompt")
    if isinstance(text, list):
        text = "\n".join(b.get("text") or "" for b in text if isinstance(b, dict) and b.get("type") == "text")
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if stripped.lower().startswith(_AUTOMATED):  # an automated event, judged before any stripping
        return None
    # hook, shell-output and notification wrappers are not the user's words
    text = head_tail(_ASSISTANT_INJECTED.sub(" ", _INJECTED.sub(" ", stripped)).strip(), 4000, 1000)
    if not text or text.lower().startswith(_AUTOMATED):
        return None
    return text


def _is_interrupt(d: dict) -> bool:
    c = (d.get("message") or {}).get("content")
    if isinstance(c, list):
        c = " ".join(b.get("text") or "" for b in c if isinstance(b, dict) and b.get("type") == "text")
    return isinstance(c, str) and c.lstrip().lower().startswith("[request interrupted")


def transcript_files(projects_dir: Path) -> Iterator[tuple[Path, str | None]]:
    """Yield (path, subagent agentType or None) for every transcript."""
    for p in sorted(projects_dir.glob("*/*.jsonl")):
        yield p, None
    for p in sorted(projects_dir.glob("*/*/subagents/**/*.jsonl")):
        yield p, _meta(p).get("agentType") or "unknown"


def _meta(p: Path) -> dict:
    meta = p.with_suffix(".meta.json")
    try:
        d = json.loads(meta.read_text()) if meta.exists() else {}
    except (OSError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


_LAUNCH_TOOLS = {"Agent", "Task", "Workflow"}


def call_key(msg_id, request_id, session_id, chain, record_uuid) -> tuple:
    """One API response. Lines of one response share message id and request id."""
    if request_id:
        return (msg_id, request_id)
    if msg_id:
        return (msg_id, None, session_id)  # message ids are only trusted within a session
    return (None, None, chain, record_uuid)


def _usage(u: dict) -> tuple[Usage, bool, int]:
    cc = u.get("cache_creation")
    split = cc if isinstance(cc, dict) else {}
    cw5 = split.get("ephemeral_5m_input_tokens") or 0
    cw1 = split.get("ephemeral_1h_input_tokens") or 0
    # Old records may have only a total, or an empty duration breakdown.
    # Use the five-minute price for unallocated tokens, flag the split as uncertain.
    unallocated = max(0, (u.get("cache_creation_input_tokens") or 0) - cw5 - cw1)
    cw5 += unallocated
    ttl_known = bool(split) and not unallocated
    usage = Usage(input=u.get("input_tokens") or 0, cache_write_5m=cw5, cache_write_1h=cw1,
                  cache_read=u.get("cache_read_input_tokens") or 0, output=u.get("output_tokens") or 0)
    return usage, ttl_known, unallocated


@dataclass(frozen=True)
class Link:
    parent: str | None  # parentUuid, or logicalParentUuid across a compaction
    prompt_id: str | None
    human: bool  # a human prompt record
    kind: str  # "human" | "user" | "assistant" | "compact" | "interrupt" | "other"
    msg_id: str | None = None  # assistant records: message id, to gather all text of one response
    cwd: str | None = None  # the record's own working directory
    ts: datetime | None = None  # the record's timestamp
    parent_conflict: bool = False  # resumed copies disagree about this edge


def _components(path: str) -> list[str]:
    return [c for c in path.split("/") if c]


def _match_end(project: str, cwd: str) -> int | None:
    """Number of cwd components up to the end of the first match of ``project``, or None.

    An absolute path matches that directory and its descendants. A bare name ("my-repo") or
    relative path ("code/my-repo") matches any directory whose path contains those whole
    components in sequence, and its descendants. Matching is on path components and is
    case-sensitive: "/work" does not match "/work-copy" or "/homework".
    """
    want, have = _components(project), _components(cwd)
    if not want:
        return None
    if project.startswith("/") or project.startswith("~"):
        if project.startswith("~"):
            want = _components(str(Path(project).expanduser()))
        return len(want) if have[:len(want)] == want else None
    for i in range(len(have) - len(want) + 1):
        if have[i:i + len(want)] == want:
            return i + len(want)
    return None


def project_matches(project: str | None, cwd: str | None) -> bool:
    """The --project rule. A record with no cwd is uncertain and never matches."""
    return project is None or (cwd is not None and _match_end(project, cwd) is not None)


def project_roots(project: str, cwds) -> list[str]:
    """The distinct directories a --project value selects in this data (more than one = ambiguous)."""
    roots = set()
    for cwd in cwds:
        if cwd:
            n = _match_end(project, cwd)
            if n is not None:
                roots.add("/" + "/".join(_components(cwd)[:n]))
    return sorted(roots)


ANTECEDENT_KEEP = 2000
_BACKTICKS = re.compile(r"`+")
# A fenced block or a blank line terminates the search for an inline closer.
_INLINE_END = {width: re.compile(r"(?<!`)" + "`" * width + r"(?!`)|\n(?:[ \t]*\n| {0,3}(?=`{3}))")
               for width in (1, 2)}


def code_ranges(text: str):
    """Yield opener start, body start, body end and span end for backtick-delimited text.

    Fences can cross paragraphs and close on a run at least as wide as their opener.
    With no closer, the last two bounds coincide. An unmatched inline opener is
    literal prose; returning it lets clipping preserve that marker without masking it.
    """
    pos = 0
    while opener := _BACKTICKS.search(text, pos):
        start, body = opener.span()
        width = body - start
        if width in _INLINE_END:
            closer = _INLINE_END[width].search(text, body)
            if closer is None or text[closer.start()] == "\n":
                # Another-width span can still open between the literal and the paragraph end.
                stop = closer.start() if closer else len(text)
                next_opener = _BACKTICKS.search(text, body, stop)
                pos = next_opener.start() if next_opener else stop
                yield start, body, pos, pos
                continue
        else:
            closer = next((run for run in _BACKTICKS.finditer(text, body)
                           if run.end() - run.start() >= width), None)
        close, pos = closer.span() if closer else (len(text), len(text))
        yield start, body, close, pos


def clip_tail(text: str, limit: int) -> str:
    """Keep the last limit source characters, allowing four extra characters to reopen code."""
    if len(text) <= limit:
        return text
    cut = len(text) - limit
    for start, body, close, end in code_ranges(text):
        if start >= cut:
            break
        if end <= cut:
            continue
        if cut >= close:  # only the end of a closing delimiter remains
            return text[end:]
        # Keep the original delimiter width. For wide fences pay for the extra
        # delimiter characters out of the quoted body, never the prose after it.
        width = body - start
        if width > limit + 4:
            return text[end:]
        opener = text[start:body]
        if width >= 3:
            opener += "\n"
        elif text.startswith("`", max(cut, body)):
            opener += " "  # do not join a literal backtick to the restored opener
        cut = max(cut, body, len(text) - limit - 4 + len(opener))
        return opener + text[cut:] if cut < close else text[end:]
    return text[cut:]


def related_dirs(a: str | None, b: str | None) -> bool:
    """Same project for context purposes: equal, or one inside the other. Unknown is not a change."""
    if a is None or b is None:
        return True
    ca, cb = _components(a), _components(b)
    n = min(len(ca), len(cb))
    return ca[:n] == cb[:n]


def _context(links: dict, texts: dict, chain: str, start: str | None, cwd0: str | None,
             same_request: frozenset = frozenset()) -> tuple:
    """What came just before a prompt, by parentUuid: (previous human prompt uuid, reply fragments, stop).

    The walk goes up from the prompt's parent. The reply is every text fragment, as
    (text, cwd) in order, of the nearest assistant response with text; the caller drops the
    fragments from an unrelated directory and says so. The previous prompt is the nearest human prompt above,
    whether or not it was billed. The walk stops, returning what it found so far, at a
    compaction, an interrupt marker, a record in an unrelated directory (a project change),
    or a missing record (a resumed file without its history, or another session's record).
    ``same_request`` holds queued copies that were merged into a human record: they are the
    same request, not a predecessor, so the walk passes through them to what came before.
    """
    seen, u, frags, reply_id = set(), start, None, None
    while u and u not in seen and len(seen) < 100_000:
        seen.add(u)
        rec = links.get(u)
        if rec is None:
            return None, frags or [], "broken link"
        if rec.kind == "compact":
            return None, frags or [], "compaction"
        if rec.kind == "interrupt":
            return None, frags or [], "interrupt"
        if rec.parent_conflict and (not rec.human or u in same_request):
            return None, frags or [], "conflicting parents"
        in_reply = rec.kind == "assistant" and (chain, rec.msg_id) in texts
        if in_reply and frags is None:  # one response: judged fragment by fragment, not as a record
            frags, reply_id = list(texts[(chain, rec.msg_id)]), rec.msg_id
            if (any(not related_dirs(cwd0, c) for _, c in frags)
                    and not any(c is not None and related_dirs(cwd0, c) for _, c in frags)):
                # written elsewhere, with no fragment known to be here: nothing older is context
                return None, frags, "project change"
        elif not (reply_id is not None and rec.msg_id == reply_id) and not related_dirs(cwd0, rec.cwd):
            return None, frags or [], "project change"  # any older record from another directory
        if rec.human and u not in same_request:
            return u, frags or [], "previous prompt"
        u = rec.parent
    return None, frags or [], "start of session"


def _prompt_ancestry(chain: str, recs: dict[str, Link], children: dict) -> dict:
    """Index each record's subtree interval and number of human prompts on its parent path.

    A missing parent starts a new tree. A disputed edge or cycle leaves the affected
    subtree unindexed. Either endpoint in such a component rules out a merge.
    """
    subtrees = {}
    order = 0
    stack = [(u, 0, None) for u, rec in recs.items() if rec.parent not in recs and not rec.parent_conflict]
    while stack:
        u, humans, entered = stack.pop()
        if entered is not None:
            subtrees[u] = (entered, order, humans)
            continue
        humans += recs[u].human
        stack.append((u, humans, order))  # close the interval after visiting all descendants
        order += 1
        stack.extend((kid, humans, None) for kid in children.get((chain, u), ()))
    return subtrees


def _mark_unordered_queue_candidates(events, queued, ancestry_for):
    """Mark timestamp candidates a delivered queue could still have followed.

    Before its first dated child the pending-window check already applies. At that
    bound only the latest candidate can be picked by time. Once a newer prompt
    arrives strictly after the bound, this queue can no longer overtake it.
    """
    bounded = defaultdict(list)
    for q in queued:
        end = q.detail["delivered_by"]
        if end is not None and q.ts < end:
            bounded[q.session_id].append(q)
    if not bounded:
        return
    prompts = defaultdict(list)
    for e in events:
        if e.kind == "prompt" and e.session_id in bounded:
            prompts[e.session_id].append(e)
    for sid, queues in bounded.items():
        ordered = sorted(prompts[sid], key=lambda e: e.ts)
        times = [e.ts for e in ordered]
        for q in queues:
            i = bisect.bisect_right(times, q.detail["delivered_by"]) - 1
            candidate = ordered[i]
            if candidate.ts <= q.ts or (i and times[i - 1] == times[i]):
                continue  # Q itself, or a timestamp tie handled by the attribution rule
            if candidate.chain == q.chain:
                tree = ancestry_for(q.chain)
                before, after = tree.get(q.detail["uuid"]), tree.get(candidate.detail.get("uuid"))
                if before and after and before[0] < after[0] < before[1]:
                    continue  # recorded ancestry puts Q before this candidate
            candidate.detail["unordered_queue_delivery"] = True


def _settle_queued(events: list, links: dict, rec_ts: dict) -> tuple[list, dict]:
    """One event per prompt record, queued deliveries dated, mirrored copies mapped.

    Returns (events, alias): alias maps (chain, uuid) of a dropped queued copy to the human
    record that represents the same prompt, so replies linked under either belong to it.

    - A record copied into a resumed file is the same prompt. Copies that disagree merge
      the same way whatever the file order: the earliest time, the sole recorded parent if
      unambiguous, and only agreed text, directory and prompt ID.
    - A queued prompt mirrored by an ordinary human record is one prompt. The mirror is the
      record named by ``source_uuid``, or the only same-text child when no response sits
      anywhere under the queued record outside that child's branch (an identical request
      typed again after a response is a new prompt). Either way no other prompt may come
      between the two. The alias serves ownership only: for context, the merged copy is
      passed through, so the mirror's predecessor is the queued record's own.
    - A delivery is dated no earlier than the record it is linked under, settled in chain
      order when that record is itself a queued delivery. ``delivered_by`` is the first
      record under it, or None while there is none: between enqueue and that time, time
      alone cannot say which turn a call belongs to.
    - ``delivered_into`` is the promptId of the turn it arrived in: records after it keep
      that promptId, so a promptId alone cannot tell the two apart.
    """
    copies: dict[tuple, Event] = {}
    unique = []
    for e in events:
        if e.kind == "prompt" and e.detail.get("uuid"):
            k = (e.chain, e.detail["uuid"])
            if k in copies:
                _merge_copy(copies[k], e)
                continue
            e.detail["parent"] = links[e.chain][e.detail["uuid"]].parent
            copies[k] = e
        unique.append(e)
    ordinary = {(e.chain, e.detail.get("uuid")): e for e in unique
                if e.kind == "prompt" and not e.detail.get("queued")}
    children: dict[tuple, list] = defaultdict(list)
    for chain, recs in links.items():
        for u, rec in recs.items():
            if rec.parent:
                children[(chain, rec.parent)].append(u)
    alias: dict = {}
    out, queued = [], []
    prompt_times: dict[str, list] = defaultdict(list)  # chain -> [(time, uuid)] of every prompt record
    for e in unique:
        if e.kind == "prompt":
            prompt_times[e.chain].append((e.ts, e.detail.get("uuid")))

    def responded(chain: str, u: str, skip: str) -> bool:
        """A response anywhere under ``u`` outside ``skip``'s branch, up to the next human record."""
        recs, todo, seen = links.get(chain, {}), [c for c in children.get((chain, u), []) if c != skip], set()
        while todo and len(seen) < 100_000:
            c = todo.pop()
            if c in seen:
                continue
            seen.add(c)
            rec = recs.get(c)
            if rec is None or rec.human:
                continue
            if rec.kind == "assistant":
                return True
            todo.extend(children.get((chain, c), []))
        return False

    ancestry: dict = {}  # build only for chains that need an order check

    def ancestry_for(chain):
        if chain not in ancestry:
            ancestry[chain] = _prompt_ancestry(chain, links[chain], children)
        return ancestry[chain]

    def between(chain: str, start, end, queued_uuid: str, mirror_uuid: str) -> bool:
        """Another prompt between the records by time or recorded parentage."""
        lo, hi = min(start, end), max(start, end)
        if any(lo < t < hi for t, u in prompt_times[chain] if u not in (queued_uuid, mirror_uuid)):
            return True
        tree = ancestry_for(chain)
        first, last = tree.get(queued_uuid), tree.get(mirror_uuid)
        if first is None or last is None:
            return True  # cyclic or disputed ancestry
        if first[0] > last[0]:
            first, last = last, first
        # In the same subtree the deeper endpoint adds one human. Any more are intervening prompts.
        return last[0] < first[1] and last[2] - first[2] > 1

    for e in unique:
        if e.kind != "prompt" or not e.detail.get("queued"):
            out.append(e)
            continue
        u = e.detail["uuid"]
        src = e.detail.get("source_uuid")
        mirror = src if src and (e.chain, src) in ordinary else None
        if mirror is None:
            kids = children.get((e.chain, u), [])
            same = [c for c in kids if (e.chain, c) in ordinary and ordinary[(e.chain, c)].detail.get("text")
                    == e.detail["text"]]
            mirror = same[0] if len(same) == 1 and not responded(e.chain, u, same[0]) else None
        if mirror:
            candidate = ordinary[(e.chain, mirror)]
            if (e.detail["text"] is None or candidate.detail["text"] is None
                    or between(e.chain, e.detail["enqueued_at"], candidate.ts, u, mirror)):
                mirror = None  # disputed records or an intervening prompt keep the requests separate
        if mirror:
            alias[(e.chain, u)] = mirror
            ordinary[(e.chain, mirror)].detail.setdefault("aliases", []).append(u)
            continue
        queued.append(e)
        out.append(e)
    settled: dict = {}  # (chain, uuid) -> delivery time of a queued record
    for _ in range(len(queued) + 1):
        changed = False
        for e in queued:
            k = (e.chain, e.detail.get("parent"))
            pts = settled.get(k) or rec_ts.get(k)
            ts = max(e.detail["enqueued_at"], pts) if pts is not None else e.detail["enqueued_at"]
            if ts != e.ts:
                e.ts, changed = ts, True
            settled[(e.chain, e.detail["uuid"])] = ts
        if not changed:
            break
    for e in queued:
        u, recs = e.detail["uuid"], links.get(e.chain, {})
        kid_ts = [t for c in children.get((e.chain, u), [])
                  if (t := settled.get((e.chain, c)) or rec_ts.get((e.chain, c))) is not None]
        # nothing under it yet: when the delivery ended is unknown, not "at once"
        e.detail["delivered_by"] = max(e.ts, min(kid_ts)) if kid_ts else None
        e.detail["delivered_into"] = (_turn_prompt_id(recs, e.detail.get("parent"))
                                      if recs.get(e.detail.get("parent")) else None)
    _mark_unordered_queue_candidates(out, queued, ancestry_for)
    return out, alias


def _agree(a, b):
    """One value for a field two copies of a record give: theirs if equal, else unknown."""
    return a if a == b else None


def _merge_copy(kept: "Event", other: "Event") -> None:
    """Fold another copy of one prompt record into ``kept``, independent of which came first."""
    d, o = kept.detail, other.detail
    kept.ts = min(kept.ts, other.ts)
    kept.cwd = _agree(kept.cwd, other.cwd)
    d["text"] = _agree(d.get("text"), o.get("text"))
    d["prompt_id"] = _agree(d.get("prompt_id"), o.get("prompt_id"))
    for k in ("enqueued_at",):
        if d.get(k) is not None and o.get(k) is not None:
            d[k] = min(d[k], o[k])
    if d.get("source_uuid") != o.get("source_uuid"):
        d["source_uuid"] = None


def _merge_link(a: "Link", b: "Link") -> "Link":
    """Two copies of one record's link, merged the same way in either order."""
    # Missing parent metadata supplies no competing edge. A previous conflict stays disputed.
    conflict = a.parent_conflict or b.parent_conflict or (
        a.parent is not None and b.parent is not None and a.parent != b.parent)
    parent = None if conflict else a.parent or b.parent
    return Link(parent, _agree(a.prompt_id, b.prompt_id), a.human or b.human,
                a.kind if a.kind == b.kind else ("human" if "human" in (a.kind, b.kind) else min(a.kind, b.kind)),
                _agree(a.msg_id, b.msg_id) if a.msg_id and b.msg_id else (a.msg_id or b.msg_id),
                _agree(a.cwd, b.cwd), min((x for x in (a.ts, b.ts) if x is not None), default=None),
                conflict)


def _turn_prompt_id(recs: dict, u: str | None) -> str | None:
    seen = set()
    while u and u not in seen and len(seen) < 100_000:
        seen.add(u)
        rec = recs.get(u)
        if rec is None:
            return None
        if rec.prompt_id:
            return rec.prompt_id
        u = rec.parent
    return None


def load(projects_dir: Path = DEFAULT_PROJECTS_DIR) -> Dataset:
    calls: dict[tuple, Call] = {}
    results: list[ToolResult] = []
    events: list[Event] = []
    files = bad = 0

    agents: dict[str, AgentRun] = {}
    links: dict[str, dict] = {}
    launches: dict[str, list] = {}
    launch_results: dict[tuple, str] = {}
    texts: dict[tuple, list] = {}  # (chain, message id) -> [(text fragment, cwd)]
    rec_ts: dict[tuple, datetime] = {}  # (chain, uuid) -> timestamp, to date queued deliveries
    for path, agent_type in transcript_files(projects_dir):
        files += 1
        is_sub = agent_type is not None
        tool_names: dict[str, str] = {}
        project_fallback = path.parts[len(projects_dir.parts)]
        run: AgentRun | None = None
        if is_sub:
            meta = _meta(path)
            wf = path.parent.name if path.parent.parent.name == "workflows" else None
            aid = path.stem[len("agent-"):] if path.stem.startswith("agent-") else None
            run = agents[str(path)] = AgentRun(str(path), "", aid, agent_type, meta.get("toolUseId"), wf, None)
        try:
            fh = path.open(encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    bad += 1
                    continue
                if not isinstance(d, dict):
                    bad += 1
                    continue
                t = d.get("type")
                ts = _ts(d.get("timestamp"))
                sid = d.get("sessionId") or ""
                chain = str(path) if is_sub else f"session:{sid or path}"
                cwd = d.get("cwd") if isinstance(d.get("cwd"), str) and d.get("cwd") else None
                project = cwd or project_fallback
                if run is not None and not run.session_id and sid:
                    run.session_id, run.prompt_id = sid, d.get("promptId")
                queued = None if is_sub or ts is None else _queued_prompt(d)
                if d.get("uuid"):
                    if ts is not None:
                        k = (chain, d["uuid"])
                        rec_ts[k] = min(rec_ts[k], ts) if k in rec_ts else ts
                    human = not is_sub and ts is not None and (
                        (t == "user" and _is_human_prompt(d)) or queued is not None)
                    msg = d.get("message") if isinstance(d.get("message"), dict) else {}
                    kind = ("human" if human else "compact" if (t == "system" and d.get("subtype") == "compact_boundary")
                            else "interrupt" if t == "user" and _is_interrupt(d)
                            else t if t in ("user", "assistant") else "other")
                    link = Link(d.get("parentUuid") or d.get("logicalParentUuid"), d.get("promptId"), human, kind,
                                msg.get("id") if t == "assistant" else None, cwd, ts)
                    recs = links.setdefault(chain, {})
                    # a record copied into another file: one merged link, whichever file came first
                    recs[d["uuid"]] = _merge_link(recs[d["uuid"]], link) if d["uuid"] in recs else link

                if t == "assistant":
                    m = d.get("message") if isinstance(d.get("message"), dict) else {}
                    blocks = [b for b in (m.get("content") or []) if isinstance(b, dict)]
                    uses = [b for b in blocks if b.get("type") == "tool_use"]
                    for b in uses:
                        if b.get("id"):
                            tool_names[b["id"]] = b.get("name") or "?"
                            if b.get("name") in _LAUNCH_TOOLS and d.get("uuid"):
                                sites = launches.setdefault(b["id"], [])
                                if (chain, d["uuid"]) not in sites:
                                    sites.append((chain, d["uuid"]))
                    synthetic = m.get("model") == "<synthetic>" or bool(d.get("isApiErrorMessage"))
                    if not is_sub and m.get("id") and not synthetic:  # client status/error text is not a reply
                        text = "\n".join(b.get("text") or "" for b in blocks if b.get("type") == "text")
                        # strip wrappers before any cut: a cut could drop an opening tag and keep a body
                        text = clip_tail(_ASSISTANT_INJECTED.sub(" ", text).strip(), ANTECEDENT_KEEP)
                        if text:  # every text fragment of one response, in order, with its own cwd
                            parts = texts.setdefault((chain, m["id"]), [])
                            if all(text != t for t, _ in parts):
                                parts.append((text, cwd))
                    u = m.get("usage")
                    if not isinstance(u, dict) or m.get("model") == "<synthetic>" or ts is None:
                        continue
                    key = call_key(m.get("id"), d.get("requestId"), sid, chain, d.get("uuid"))
                    usage, ttl_known, unknown_write_tokens = _usage(u)
                    c = calls.get(key)
                    if c is None:
                        c = calls[key] = Call(
                            key=key, ts=ts, chain=chain, session_id=sid, project=project,
                            is_subagent=is_sub or bool(d.get("isSidechain")), agent_type=agent_type,
                            model=normalize_model(m.get("model")), usage=usage,
                            effort=d.get("effort"), git_branch=d.get("gitBranch"),
                            entrypoint=d.get("entrypoint"), ttl_known=ttl_known, cwd=cwd, uuid=d.get("uuid"),
                            unknown_write_tokens=unknown_write_tokens,
                        )
                    elif usage.output >= c.usage.output:
                        c.usage, c.ttl_known = usage, ttl_known  # later line = final figures
                        c.unknown_write_tokens = unknown_write_tokens
                    # A later fragment can omit the marker. Never silently quote a
                    # standard price if any part of this response reported fast.
                    if u.get("speed") in ("standard", "fast") and c.speed != "fast":
                        c.speed = u["speed"]
                    if usage.output >= c.usage.output:
                        c.thinking_tokens = (u.get("output_tokens_details") or {}).get("thinking_tokens") or 0
                        c.web_search_requests = (u.get("server_tool_use") or {}).get("web_search_requests") or 0
                    if m.get("stop_reason"):
                        c.stop_reason = m["stop_reason"]
                    for b in uses:
                        tid = b.get("id") or f"{key}:{len(c.tool_ids)}"
                        if tid in c.tool_ids:
                            continue  # same block seen in another line or file
                        c.tool_ids.add(tid)
                        if b.get("name"):
                            c.tools.append(b["name"])
                        if b.get("name") == "Bash":
                            c.bash_cmds.append(_first_word((b.get("input") or {}).get("command")))

                elif t == "user" and ts is not None:
                    c = (d.get("message") or {}).get("content")
                    tur = d.get("toolUseResult")
                    if isinstance(tur, dict) and isinstance(c, list):
                        tids = [b.get("tool_use_id") for b in c if isinstance(b, dict) and b.get("tool_use_id")]
                        if len(tids) == 1:
                            if isinstance(tur.get("runId"), str):
                                launch_results[("run", tur["runId"])] = tids[0]
                            if isinstance(tur.get("agentId"), str):
                                launch_results[("agent", tur["agentId"])] = tids[0]
                    if isinstance(c, list):
                        for b in c:
                            if isinstance(b, dict) and b.get("type") == "tool_result":
                                results.append(ToolResult(
                                    ts=ts, chain=chain, session_id=sid, project=project,
                                    tool=tool_names.get(b.get("tool_use_id"), "?"),
                                    chars=_result_chars(b.get("content")),
                                    is_error=bool(b.get("is_error")), cwd=cwd, is_sidechain=bool(d.get("isSidechain")),
                                ))
                    if not is_sub and _is_interrupt(d):  # bounds the context of prompts without links
                        events.append(Event(ts, chain, sid, "interrupt", {}, cwd))
                    if not is_sub and _is_human_prompt(d):
                        events.append(Event(ts, chain, sid, "prompt", {
                            "text": _prompt_text(d), "uuid": d.get("uuid"), "prompt_id": d.get("promptId"),
                            "parent": d.get("parentUuid")}, cwd))

                elif queued is not None and d.get("uuid"):
                    a = d["attachment"]
                    events.append(Event(ts, chain, sid, "prompt", {
                        "text": queued, "uuid": d["uuid"], "prompt_id": d.get("promptId"),
                        "queued": True,
                        "enqueued_at": ts, "source_uuid": a.get("source_uuid")}, cwd))

                elif t == "system" and ts is not None:
                    st = d.get("subtype")
                    if st == "compact_boundary":
                        events.append(Event(ts, chain, sid, "compact", d.get("compactMetadata") or {}, cwd,
                                            is_sidechain=bool(d.get("isSidechain")), record_uuid=d.get("uuid")))
                    elif st == "api_error":
                        events.append(Event(ts, chain, sid, "api_error", {}, cwd, is_sidechain=bool(d.get("isSidechain"))))

    events, alias = _settle_queued(events, links, rec_ts)
    merged: dict = defaultdict(set)  # chain -> queued copies merged into their mirror
    for chain, u in alias:
        merged[chain].add(u)
    merged = {k: frozenset(v) for k, v in merged.items()}
    for e in events:  # what came just before: "do both" may only make sense with it
        if e.kind == "prompt":
            recs = links.get(e.chain, {})
            rec = recs.get(e.detail.get("uuid"))
            parent = e.detail.pop("parent", None)
            if rec and rec.parent_conflict:
                prev, frags, stop = None, [], "conflicting parents"
            else:
                prev, frags, stop = _context(recs, texts, e.chain, parent, e.cwd, merged.get(e.chain, frozenset()))
            e.detail["antecedent_parts"] = frags
            e.detail["antecedent"] = clip_tail("\n".join(t for t, c in frags if related_dirs(e.cwd, c)), ANTECEDENT_KEEP)
            e.detail["previous_uuid"] = prev
            e.detail["context_stop"] = stop
    ordered = sorted(calls.values(), key=lambda c: c.ts)
    return Dataset(ordered, results, events, files, bad, agents=agents, links=links, launches=launches,
                   launch_results=launch_results)
