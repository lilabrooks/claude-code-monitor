"""Classify tasks with Claude Haiku instead of the keyword heuristic.

Two backends share one prompt, schema, batching and on-disk cache:

* ``claude-cli`` runs ``claude -p`` (Claude Code's non-interactive mode). It uses
  whatever provider and credentials Claude Code is already configured with, so
  at work it goes through the same approved Bedrock setup as interactive use.
  No new credentials. Runs are not saved as sessions, so they don't show up in
  the next analysis.
* ``bedrock`` calls Claude in Amazon Bedrock directly with the Anthropic SDK
  (``pip install "anthropic[bedrock]"``). Only for when this tool has been given
  its own AWS access.

What is sent (prompt v4): for each task routed for its own label, the prompt text
with injected system reminders removed, bounded to 1,200 characters (the first 800
and the last 400, so an instruction at the end of a pasted document survives); the
first 200 characters of the previous prompt in the session; for short prompts (40
words or fewer) only, the last 400 characters of the assistant reply immediately
before, so an acceptance like "do both" can be read against the proposal it
accepts; and the names of any of those excerpts --project left out. Every excerpt
must itself pass --project (see classify.plan_tasks). No tool-activity summary:
class and scope are judged from the request, not from how much work followed.
Anything the user typed or pasted, or the assistant wrote, inside those excerpts
is sent as-is, including private names or secrets; nothing else from the transcript.

Several tasks share one request, so text in one prompt can in principle sway
another task's label. The schema limits answers to the known classes and unknown; labels
only feed the report.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .classify import (POLICY, SIZES, UNKNOWN_CLASS, UNKNOWN_SCOPE, TaskPlan, clean_prompt,
                       inherited_confidence, plan_tasks, task_id)
from .parse import Dataset, clip_tail, head_tail

# v2 added scope. v3: no activity line, head+tail prompt, assistant text before short
# prompts, and an explicit "unknown" scope. v4: assistant_before is the immediately preceding
# reply only (never across a human turn, compaction or resume), each excerpt must pass
# --project, an "omitted" list says which context was left out, and class "unknown" exists for
# an acceptance of something not shown. Answers from older versions are never reused.
PROMPT_VERSION = "v5"
PROMPT_CHARS, PROMPT_TAIL = 1200, 400
PREV_CHARS = 200
ANTECEDENT_CHARS, ANTECEDENT_MAX_WORDS = 400, 40

SYSTEM = """You classify software-engineering requests that a developer gave to an AI coding assistant.
Each task has the developer's prompt (long prompts keep their start and end, joined by [...]), the
start of the previous prompt in the session, and, for short prompts, the end of the assistant reply
just before (assistant_before), which a reply like "do both" may be accepting. "omitted" lists context
that exists but was deliberately left out; do not guess what it said.
Pick the ONE class that describes the work the prompt asked for:

- architecture: designing systems, data models, ADRs, plans, roadmaps, approach or trade-off decisions
- analysis: reviewing code or documents, auditing, assessing, comparing options, investigating, judging whether
  something is needed or correct, giving advice or recommendations
- debugging: diagnosing and fixing failures, errors, failing CI or tests
- implementation: writing or changing code, docs or config to build something already decided
- research: gathering outside information from the web or documentation
- exploration: locating or explaining existing code or files without changing them
- chore: routine mechanics: git commit/push/merge/rebase, PR housekeeping, renames, formatting, installs,
  cleanup, running a known command, status updates like "pr merged"
- conversation: greetings, thanks, short acknowledgements, small talk with no real work
- unknown: the prompt only approves or answers something that is not shown, so the work cannot be told

Judge by what was asked: "review the uncommitted changes" is analysis even though it will run git. A prompt
asking whether something is worth doing, needed, or the best approach is analysis or architecture, not a chore.

Also give the scope of the request, from the request and the text it responds to:
- small: a quick answer, a status check, a one-line or one-file change, a single command
- medium: a focused change or question that needs some investigation or a few files
- large: multi-file or multi-step work, a full review of a PR or document, a design, a migration
- unknown: the text shown does not say how much work is asked for (e.g. an acceptance whose proposal is
  not shown, or a reference to something not quoted). Prefer unknown to a guess.

confidence is 0-1 and is about the class only. reason is at most 12 words."""

SCHEMA = {
    "type": "object",
    "properties": {
        "tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "class": {"type": "string", "enum": [*POLICY, UNKNOWN_CLASS]},
                    "scope": {"type": "string", "enum": [*SIZES, UNKNOWN_SCOPE]},
                    "confidence": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["id", "class", "scope", "confidence", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["tasks"],
    "additionalProperties": False,
}


@dataclass
class Item:
    task_id: str
    key: str
    payload: dict
    record_id: tuple[str, str] | None = None  # local cache only: session and prompt UUID


@dataclass
class Result:
    overrides: dict = field(default_factory=dict)
    sent: int = 0  # tasks in requests that returned
    attempted: int = 0  # tasks in requests made, including ones that failed
    cached: int = 0
    skipped_follow_ups: int = 0
    not_sent_over_limit: int = 0  # uncached tasks left for a later run by --classifier-limit
    cache_rows_ignored: int = 0  # cache rows of another prompt version or scope
    # task_id -> why a selected task has no answer: "not sent: ..." (pending) or "failed" (heuristic fallback)
    status: dict = field(default_factory=dict)
    cache_hits: Counter = field(default_factory=Counter)  # exact | payload | ambiguous (asked again)
    scope: str = "all"
    failed: int = 0
    requests: int = 0
    classifier_usage: Counter = field(default_factory=Counter)
    output_estimate_basis: str = ""  # dry runs only
    models_used: Counter = field(default_factory=Counter)
    errors: list = field(default_factory=list)


def scope_of(project: str | None) -> str:
    """The effective --project scope an answer was produced under ("all" when unrestricted).

    An answer is shaped by its batchmates as well as its own payload: an unrestricted batch can
    carry personal text into a work task's class or reason. So answers are never shared across
    scopes, even when the task's own payload is identical.
    """
    if project is None:
        return "all"
    return "project=" + (str(Path(project).expanduser()) if project.startswith("~") else project)


def cache_file(out: Path, project: str | None) -> Path:
    """One cache file per scope. Unrestricted keeps the historical name; a scoped run never opens it."""
    sc = scope_of(project)
    if sc == "all":
        return out / "classify-cache.jsonl"
    return out / f"classify-cache.scope-{hashlib.sha256(sc.encode()).hexdigest()[:12]}.jsonl"


def identity(backend, scope: str = "all") -> str:
    """Everything that changes the answer: backend, model, effort, bare mode, prompt version, scope."""
    return "|".join(str(x) for x in (PROMPT_VERSION, backend.name, getattr(backend, "model", ""),
                                      getattr(backend, "effort", ""), getattr(backend, "bare", False), scope))


def payload_for(pl: TaskPlan) -> dict:
    """What Haiku sees for one task: the request and its eligible antecedents, bounded.

    Built only from excerpts the plan cleared for --project; anything left out is named in
    ``omitted`` (a reason, never its text).
    """
    text = clean_prompt(pl.task.prompt)
    before = ""
    if len(text.split()) <= ANTECEDENT_MAX_WORDS:
        before = clip_tail(re.sub(r"\s+", " ", pl.antecedent).strip(), ANTECEDENT_CHARS)
    return {"prompt": head_tail(text, PROMPT_CHARS, PROMPT_TAIL), "previous_prompt": pl.previous_prompt[:PREV_CHARS],
            "assistant_before": before, "omitted": list(dict.fromkeys(o.split(":")[0] for o in pl.omitted))}


SEND_ROUTES = ("direct", "accept", "uncertain")
INVALID_SCOPE = "<invalid>"  # an answer whose scope was present but not a string (e.g. a number)


def select_items(ds: Dataset, ident: str) -> tuple[list[Item], int]:
    """The tasks Haiku should label, from the same plan the report uses.

    A task is needed when it owns a selected call and is routed for its own label, or when a
    selected task inherits from it through a chain of plain continuations, even if the
    ancestor itself is outside the time window. Tasks whose prompt fails --project are never
    sent. Returns (items, inheriting tasks not sent).
    """
    plans, _, keep = plan_tasks(ds)
    needed: set[int] = set()
    skipped = 0
    for pl in plans:
        if not pl.eligible or (keep is not None and not pl.selected):
            continue
        if pl.route.kind in SEND_ROUTES:
            needed.add(id(pl))
            continue
        skipped += 1  # inherit: follow the chain to the task whose label it carries
        anc, seen = pl.parent, set()
        while anc is not None and anc.eligible and id(anc) not in seen:
            seen.add(id(anc))
            if anc.route.kind in SEND_ROUTES:
                needed.add(id(anc))
                break
            anc = anc.parent
    items = []
    for pl in plans:
        if id(pl) in needed:
            payload = payload_for(pl)
            key = hashlib.sha256(json.dumps([ident, payload], sort_keys=True).encode()).hexdigest()
            t = pl.task
            record_id = (t.session_id, t.uuid) if t.session_id and t.uuid else None
            items.append(Item(task_id(t), key, payload, record_id))
    return items, skipped


def user_message(batch: list[Item]) -> str:
    rows = [{"id": f"t{i}", **it.payload} for i, it in enumerate(batch)]
    return ("Classify each task. Return one entry per id.\n\n" + json.dumps(rows, ensure_ascii=False, indent=0))


# Measured 2026-12-05, full run of 49 requests via claude -p without --bare: about 11k input
# tokens per request against a ~3.9k payload estimate (Claude Code adds its own context,
# e.g. the global CLAUDE.md), and about 2.1k output tokens per request (thinking included).
CLI_OVERHEAD_INPUT_TOKENS = 7_000
OUTPUT_TOKENS_PER_REQUEST = 2_100


def estimate_input_tokens(batch: list[Item]) -> int:
    """Payload only: system prompt + schema + tasks, at 4 characters per token."""
    return (len(SYSTEM) + len(json.dumps(SCHEMA)) + len(user_message(batch))) // 4


def estimate_output_tokens(backend, batches: list[list[Item]]) -> tuple[int, str]:
    """Planning estimate for uncached tasks, including any output thinking tokens."""
    requests = len(batches)
    tasks = sum(len(batch) for batch in batches)
    if not tasks:
        return 0, "No requests planned."

    if (backend.name == "claude-cli" and backend.model in ("haiku", "claude-haiku-5-5")
            and backend.effort == "low" and not backend.bare and PROMPT_VERSION == "v5"):
        # Fit on 12 random-packet batches from the matching prompt in #30.
        # The local CLI login and the version behind an alias are unknown offline.
        per_task, per_request = 96, 184
        basis = ("Claude Pro CLI reference for claude-haiku-5-5 at low effort: "
                 f"{per_task} tokens/task + {per_request} tokens/request. Local route and resolved model unverified.")
        if any(len(batch) > 16 for batch in batches):
            basis += " Uncalibrated extrapolation above 16 tasks/request."
        return per_task * tasks + per_request * requests, basis

    # Historical 2,100-token allowance at batch size 25, expressed per task so
    # regrouping a fixed population doesn't change its estimated output.
    per_task = OUTPUT_TOKENS_PER_REQUEST // 25
    return tasks * per_task, f"Uncalibrated fallback: {per_task} tokens/task."


# ---------------- backends ----------------

class ClaudeCLIBackend:
    """``claude -p`` with no tools, no MCP servers, no session saved."""

    name = "claude-cli"

    def __init__(self, model: str = "haiku", effort: str = "low", bare: bool = False,
                 claude_bin: str | None = None, timeout: int = 600, runner=subprocess.run,
                 *, system: str = SYSTEM, schema: dict = SCHEMA):
        self.model, self.effort, self.bare, self.timeout, self.runner = model, effort, bare, timeout, runner
        self.system, self.schema = system, schema
        self.bin = claude_bin or shutil.which("claude") or "claude"

    def command(self) -> list[str]:
        cmd = [self.bin, "-p", "--model", self.model, "--output-format", "json",
               "--json-schema", json.dumps(self.schema), "--system-prompt", self.system,
               "--tools", "", "--strict-mcp-config", "--no-session-persistence"]
        if self.effort:
            cmd += ["--effort", self.effort]
        if self.bare:
            cmd.append("--bare")
        return cmd

    def run(self, text: str) -> tuple[dict, dict]:
        with tempfile.TemporaryDirectory() as cwd:  # empty dir: no project CLAUDE.md picked up
            p = self.runner(self.command(), input=text, capture_output=True, text=True,
                            timeout=self.timeout, cwd=cwd, env=os.environ.copy())
        if p.returncode != 0:
            raise RuntimeError(f"claude exited {p.returncode}: {(p.stderr or p.stdout)[-500:]}")
        out = json.loads(p.stdout)
        if out.get("is_error"):
            raise RuntimeError(f"claude reported an error: {str(out.get('result'))[:500]}")
        # Confirmed live (Claude Code 2.1.332): the schema-validated answer is in
        # "structured_output"; "result" carries the same JSON as text.
        data = out.get("structured_output")
        if data is None:
            data = _loads_lenient(out.get("result") or "")
        usage = dict(out.get("usage") or {})
        usage["models"] = list((out.get("modelUsage") or {}).keys())  # what the alias resolved to
        return data, usage


def bedrock_client(region=None):
    """Create the direct Bedrock SDK client only when a request is needed."""
    try:
        from anthropic import AnthropicBedrockMantle
    except ImportError as e:  # pragma: no cover - depends on local install
        raise RuntimeError('the bedrock backend needs: pip install -U "anthropic[bedrock]"') from e
    return AnthropicBedrockMantle(aws_region=region) if region else AnthropicBedrockMantle()


class BedrockBackend:
    """Claude in Amazon Bedrock (bedrock-mantle) via the Anthropic SDK."""

    name = "bedrock"

    def __init__(self, model: str = "anthropic.claude-haiku-5-5", region: str | None = None,
                 effort: str = "low", client=None):
        self.model, self.effort, self.region, self.client = model, effort, region, client

    def _client(self):
        if self.client is None:  # created on first use so --dry-run needs no SDK or credentials
            self.client = bedrock_client(self.region)
        return self.client

    def run(self, text: str) -> tuple[dict, dict]:
        r = self._client().messages.create(
            model=self.model,
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": text}],
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": SCHEMA}},
        )
        if r.stop_reason == "refusal":
            raise RuntimeError(f"refused: {getattr(r, 'stop_details', None)}")
        if r.stop_reason == "max_tokens":
            raise RuntimeError("hit max_tokens; lower --classifier-batch")
        txt = next(b.text for b in r.content if b.type == "text")
        u = r.usage
        usage = {"models": [getattr(r, "model", None) or self.model],
                 "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                 "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
                 "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0}
        return json.loads(txt), usage


_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def _loads_lenient(s: str) -> dict:
    s = s.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1].rsplit("```", 1)[0]
    return json.loads(s)


# ---------------- cache + driver ----------------

# In one prior format, tied timestamp IDs ended with the full prompt UUID.
# Earlier formats appended an ordinal; a bare timestamp proves no record identity.
_LEGACY_UUID_ID = re.compile(
    r"(.+)@[0-9]{4}-[0-9]{2}-[0-9]{2}T[^@#]+#"
    r"([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})"
)


def _cached_record_id(row: dict) -> tuple[str, str] | None:
    if "record_id_v1" in row:
        pair = row["record_id_v1"]
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(s, str) and s for s in pair):
            return pair[0], pair[1]
        return None
    tid = row.get("task_id")
    match = _LEGACY_UUID_ID.fullmatch(tid) if isinstance(tid, str) else None
    return (match[1], match[2]) if match else None


class Cache:
    """Answers from earlier runs. Rows of another prompt version or scope are ignored, never deleted."""

    def __init__(self, path: Path, scope: str = "all"):
        self.path = path
        self.scope = scope
        self.data: dict[str, dict] = {}  # payload key -> latest row (kept for readers of the old shape)
        # Each payload has one group per known record and one for rows without a provable owner.
        self.by_key: dict[str, dict[tuple[str, str] | None, list[dict]]] = {}
        self.ignored = 0  # rows of another version or scope (legacy caches, reused output dirs)
        if path.exists():
            for line in path.read_text().splitlines():
                try:
                    d = json.loads(line)
                    if not isinstance(d, dict) or d.get("v") != PROMPT_VERSION or d.get("scope_id") != scope:
                        self.ignored += isinstance(d, dict)
                        continue  # an older or other-scope answer must not acquire this run's meaning
                    self._index(d)
                except (ValueError, KeyError, TypeError):
                    continue

    def _index(self, r: dict) -> None:
        self.data[r["key"]] = r
        groups = self.by_key.setdefault(r["key"], {})
        groups.setdefault(_cached_record_id(r), []).append(r)

    def lookup(self, record_id: tuple[str, str] | None, key: str,
               min_confidence: float = 0.5) -> tuple[dict | None, str]:
        """Return a record's own answer when its identity and payload both match.

        Without that evidence only agreement across the payload's answers permits reuse.
        An unowned row cannot supersede another: the same legacy timestamp may have
        belonged to two different records before and after an upgrade.
        """
        groups = self.by_key.get(key, {})
        if record_id is not None and record_id in groups:
            row = _agreed(_current(groups[record_id]), min_confidence)
            return (row, "exact") if row else (None, "ambiguous")
        rows = [r for owner, answers in groups.items()
                for r in (_current(answers) if owner is not None else answers)]
        row = _agreed(rows, min_confidence) if rows else None
        return (row, "payload") if row else (None, "ambiguous" if rows else "miss")

    def add(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            for r in rows:
                self._index(r)
                f.write(json.dumps(r) + "\n")

    def predecessors(self, item: Item) -> list[str]:
        """Only this task's provably owned, current answers can be retired by its retry."""
        if item.record_id is None:
            return []
        rows = self.by_key.get(item.key, {}).get(item.record_id, [])
        return sorted({_row_digest(row) for row in _current(rows)})


CONFIDENCE_TOLERANCE = 1e-9  # float representation noise, e.g. 0.1 + 0.2 against 0.3


def _row_digest(row: dict) -> str:
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _current(rows: list) -> list:
    """Keep rows no retry for this record and payload explicitly replaced."""
    replaced = {digest for row in rows if isinstance(row.get("replaces"), list)
                for digest in row["replaces"] if isinstance(digest, str)}
    if not replaced:
        return rows
    return [row for row in rows if _row_digest(row) not in replaced]


def _agreed(rows: list, min_confidence: float) -> dict | None:
    """The answer when every row gives the same class, scope and confidence, else None.

    Confidences agree within representation noise only, so values on either side of a
    review threshold never merge. Agreeing rows with different reasons yield the lexically
    first reason, so the explanation does not depend on row order.
    """
    if len({(r.get("class"), r.get("scope")) for r in rows}) != 1:
        return None
    confs = [r.get("confidence") for r in rows]
    if all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in confs):
        low, high = min(confs), max(confs)
        if high - low > CONFIDENCE_TOLERANCE or low < min_confidence <= high:
            return None
        # The first inherited follow-up rounds its parent's confidence to two decimals.
        # Equal inherited values also stay equal on every further continuation.
        if inherited_confidence(low) != inherited_confidence(high):
            return None
    elif len(set(map(repr, confs))) != 1:
        return None
    return min(rows, key=lambda r: (str(r.get("reason", "")), repr(r.get("confidence"))))


def run(ds: Dataset, backend, cache_path: Path, batch_size: int = 25, limit: int | None = None,
        workers: int = 4, dry_run: bool = False, min_confidence: float = 0.5) -> Result:
    """Label the selected tasks: cache hits are always used; ``limit`` caps only new requests."""
    scope = scope_of(ds.project)
    items, skipped = select_items(ds, identity(backend, scope))
    cache = Cache(cache_path, scope)
    res = Result(skipped_follow_ups=skipped, cache_rows_ignored=cache.ignored, scope=scope)
    todo = []
    for it in items:
        hit, how = cache.lookup(it.record_id, it.key, min_confidence)
        if hit:
            res.cached += 1
            res.cache_hits[how] += 1
            res.overrides[it.task_id] = {**hit, "source": f"{backend.name}:{hit.get('model', '')} (cached)",
                                         "cache_match": how}
        else:
            if how == "ambiguous":
                res.cache_hits["ambiguous"] += 1
            todo.append(it)
    if limit is not None:
        res.not_sent_over_limit = max(0, len(todo) - max(0, limit))
        kept = todo[-limit:] if limit > 0 else []  # most recent; 0 means no requests
        for it in todo[:len(todo) - len(kept)]:
            amb = cache.lookup(it.record_id, it.key, min_confidence)[1] == "ambiguous"
            res.status[it.task_id] = ("not sent: cached answers for this payload disagree" if amb
                                      else "not sent: over --classifier-limit")
        todo = kept
    batches = [todo[i:i + batch_size] for i in range(0, len(todo), batch_size)]
    if dry_run:
        res.requests = len(batches)
        res.sent = len(todo)
        payload = sum(estimate_input_tokens(b) for b in batches)
        overhead = CLI_OVERHEAD_INPUT_TOKENS * len(batches) if backend.name == "claude-cli" else 0
        res.classifier_usage["estimated_input_tokens"] = payload + overhead
        res.classifier_usage["estimated_payload_input_tokens"] = payload
        res.classifier_usage["estimated_cli_input_tokens"] = overhead
        output_tokens, res.output_estimate_basis = estimate_output_tokens(backend, batches)
        res.classifier_usage["estimated_output_tokens"] = output_tokens
        return res

    # Take the snapshot before any request starts. Independent retries of the same
    # history can replace their shared parents, but neither can replace its sibling.
    replaces = {it.task_id: cache.predecessors(it) for it in todo}

    def one(batch: list[Item]):
        data, usage = backend.run(user_message(batch))
        by_id: dict = {}
        for d in (data or {}).get("tasks", []):
            if isinstance(d, dict) and d.get("id") not in by_id:
                by_id[d.get("id")] = d  # first answer per id wins; later repeats are ignored
        rows = []
        for i, it in enumerate(batch):
            d = by_id.get(f"t{i}")
            if d and (d.get("class") in POLICY or d.get("class") == UNKNOWN_CLASS):
                sc = d.get("scope")
                rows.append({"key": it.key, "task_id": it.task_id, "class": d["class"], "v": PROMPT_VERSION,
                             "scope_id": scope, "record_id_v1": it.record_id,
                             # kept as answered (bounded) so fit_report can tell unknown, missing and invalid apart
                             "scope": (_CTRL.sub(" ", sc)[:20] if isinstance(sc, str) else
                                       None if sc is None else INVALID_SCOPE),
                             "confidence": max(0.0, min(1.0, float(d.get("confidence", 0)))),
                             "reason": _CTRL.sub(" ", str(d.get("reason", "")))[:120], "model": backend.model,
                             "replaces": replaces.get(it.task_id, [])})
        return batch, rows, usage

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futures = [ex.submit(one, b) for b in batches]
        for b, f in zip(batches, futures):
            res.requests += 1
            res.attempted += len(b)
            try:
                batch, rows, usage = f.result()
            except Exception as e:  # one bad batch falls back to the heuristic, the rest continue
                res.errors.append(str(e)[:300])
                res.status.update((it.task_id, "failed") for it in b)
                continue
            answered = {r["task_id"] for r in rows}
            res.status.update((it.task_id, "failed") for it in batch if it.task_id not in answered)
            cache.add(rows)
            for r in rows:
                res.overrides[r["task_id"]] = {**r, "source": f"{backend.name}:{backend.model}"}
            res.sent += len(batch)
            res.failed += len(batch) - len(rows)
            for m in usage.get("models") or []:
                res.models_used[m] += 1
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                res.classifier_usage[k] += int(usage.get(k) or 0)
    res.failed += len(todo) - res.sent  # tasks in batches that errored
    return res
