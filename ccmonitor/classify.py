"""Classify each task and judge whether its model and effort fit.

A *task* is one human prompt in a main session plus every API call that
follows it (main thread and any subagents it spawned) until the next human
prompt. The built-in classification is heuristic and local: prompt wording plus
what the tools actually did. ``llm_classify`` can supply better classes from
Haiku; see fit_report(overrides=...).

Each (class, size) pair has a floor (below it, quality is at risk) and a
ceiling (above it, spend buys little). Medium and large architecture, analysis
and debugging have no ceiling: top model at high-or-above effort is the expected
configuration for them, not waste. Small tasks of any class get a lower floor
and a ceiling.

Size is the scope of the request, judged by Haiku from the prompt when the Haiku
classifier ran. Otherwise it falls back to the task's footprint (calls, edits),
which is circular with effort in both directions: a high-effort model may finish
a big request in a few calls, or make many calls on a small one. So a footprint
size only loosens the medium policy (lower floor of the two, higher ceiling of the
two) and never tightens it. ``size_source`` says which one a verdict used.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

from .parse import _INJECTED, ANTECEDENT_KEEP, Call, Dataset, clip_tail, code_ranges, project_matches, related_dirs

EFFORTS = ["low", "medium", "high", "xhigh", "max"]
TIERS = ["small", "mid", "top"]
TIER_EXAMPLE = {"small": "claude-haiku-5-5", "mid": "claude-sonnet-5-5", "top": "claude-opus-5-5"}

SIZES = ["small", "medium", "large"]

# (min_tier, min_effort, max_tier, max_effort); None = no ceiling. Edit to taste.
POLICY = {
    #                 small                              medium                             large
    "architecture":   {"small": ("mid", "medium", "top", "high"), "medium": ("top", "high", None, None),
                       "large": ("top", "high", None, None)},
    "analysis":       {"small": ("mid", "medium", "top", "high"), "medium": ("top", "high", None, None),
                       "large": ("top", "high", None, None)},
    "debugging":      {"small": ("mid", "medium", "top", "high"), "medium": ("mid", "high", None, None),
                       "large": ("top", "high", None, None)},
    "implementation": {"small": ("small", "low", "mid", "medium"), "medium": ("mid", "medium", "top", "high"),
                       "large": ("mid", "high", "top", "xhigh")},
    "research":       {"small": ("small", "low", "mid", "medium"), "medium": ("mid", "medium", "top", "high"),
                       "large": ("mid", "medium", "top", "xhigh")},
    "exploration":    {"small": ("small", "low", "mid", "medium"), "medium": ("small", "low", "mid", "medium"),
                       "large": ("small", "low", "mid", "high")},
    "chore":          {"small": ("small", "low", "mid", "medium"), "medium": ("small", "low", "mid", "medium"),
                       "large": ("small", "low", "mid", "high")},
    "conversation":   {"small": ("small", "low", "mid", "medium"), "medium": ("small", "low", "mid", "medium"),
                       "large": ("small", "low", "mid", "medium")},
}

# Footprint fallback, from this machine's task distribution (2026-12-05): small is about
# the bottom quarter by main-thread calls; large is about the top 10%.
SMALL_MAX_CALLS, SMALL_MAX_EDITS = 3, 1
LARGE_MIN_CALLS, LARGE_MIN_EDITS, LARGE_MIN_SUBAGENT_CALLS = 33, 10, 20


KEYWORDS = {
    "architecture": [r"architect\w*", r"design\w*", r"adr", r"trade-?offs?", r"system design", r"rfc",
                     r"proposal", r"scal(e|ability|ing)", r"data model", r"approach", r"strategy", r"plan\w*",
                     r"roadmap", r"milestones?"],
    "analysis": [r"analy[sz]\w*", r"review\w*", r"audit\w*", r"assess\w*", r"evaluat\w*", r"compar\w*",
                 r"investigat\w*", r"root cause", r"why (is|does|did)", r"critique", r"tdd", r"spec",
                 r"should (i|we)", r"would (that|this|it) work", r"recommend\w*", r"pros and cons",
                 r"best way", r"do (i|we) (really )?need", r"thoughts on", r"verify", r"validat\w*"],
    "debugging": [r"bug\w*", r"error\w*", r"fail\w*", r"broken", r"traceback", r"exception", r"debug\w*",
                  r"crash\w*", r"not working", r"stack ?trace", r"regression"],
    "implementation": [r"implement\w*", r"build", r"add", r"creat\w*", r"write", r"refactor\w*", r"migrat\w*",
                       r"feature", r"integrat\w*", r"scaffold\w*", r"generat\w*"],
    "research": [r"research\w*", r"look up", r"search the web", r"docs? for", r"latest", r"pricing"],
    "exploration": [r"where is", r"which files?", r"find", r"list", r"show me", r"how does", r"what does",
                    r"locate", r"explain"],
    "chore": [r"commit\w*", r"push", r"pr", r"pull request", r"rename", r"format\w*", r"lint\w*", r"bump",
              r"typo", r"changelog", r"branch\w*", r"merge", r"rebase", r"run the tests", r"install",
              r"update deps?", r"clean ?up", r"delete", r"remove", r"move", r"archive"],
}
_KW = {k: [re.compile(rf"\b{p}\b", re.I) for p in v] for k, v in KEYWORDS.items()}
_SLASH = {"commit": "chore", "ship": "chore", "review": "analysis", "code-review": "analysis",
          "security-review": "analysis", "init": "exploration", "simplify": "implementation"}
_STRIP = _INJECTED
_NEGATED = re.compile(r"\b(do not|don't|never|without)\b[^.\n;:]*", re.I)
_FIRST_SENTENCE = re.compile(r"[^.\n?!]*[.?!]?", re.S)
_CHORE_BASH = {"git", "gh", "ls", "mv", "rm", "cp", "mkdir", "npm", "pnpm", "yarn", "pip", "uv",
               "brew", "make", "pytest", "ruff", "black", "prettier", "eslint", "open"}
_READ_TOOLS = {"Read", "Grep", "Glob", "LS"}
_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def tier_of(model: str) -> str | None:
    if any(k in model for k in ("opus", "fable", "mythos")):
        return "top"
    if "sonnet" in model:
        return "mid"
    if "haiku" in model:
        return "small"
    return None


def _rank(seq, v):
    return seq.index(v) if v in seq else None


@dataclass
class Task:
    session_id: str
    project: str
    ts: str
    prompt: str | None  # None when resumed copies disagree about the request text
    calls: list[Call]
    uuid: str | None = None
    antecedent: str = ""
    cwd: str | None = None  # cwd of the prompt record
    antecedent_parts: list = None  # [(text, cwd)] fragments of the reply just before, in order
    previous_uuid: str | None = None  # nearest human prompt above, by parentUuid (billed or not)
    context_stop: str = ""  # where the context walk stopped
    tid: str | None = None  # stable task id, set by attribute()


@dataclass
class Attribution:
    tasks: list[Task]  # every prompt-owned task with at least one call
    unattributed: list[tuple[Call, str]]  # (call, reason): visible, counted once, owned by no task
    owners: dict  # agent chain -> (task_id or None, method or reason)
    main_methods: dict = None  # main-thread calls by how they were assigned: ancestry / timestamp
    all_tasks: list = None  # every human prompt, billed or not (context and inheritance need both)


_MAX_HOPS = 100_000


def _walk(links: dict, start: str | None) -> tuple[str | None, str | None, str]:
    """Follow parentUuid from a record to the human prompt above it.

    Returns (prompt uuid, None, "ok"), or (None, promptId of the nearest ancestor that has
    one, why the walk stopped: "broken" | "cycle" | "root").
    """
    seen, u, pid = set(), start, None
    while u:
        if u in seen or len(seen) >= _MAX_HOPS:
            return None, pid, "cycle"
        seen.add(u)
        rec = links.get(u)
        if rec is None:
            return None, pid, "broken"
        if rec.human:
            return u, None, "ok"
        if rec.parent_conflict:
            return None, None, "conflicting parents"
        pid = pid or rec.prompt_id
        u = rec.parent
    return None, pid, "root"


def _by_prompt_id(prompts: list, pid: str | None, site_ts=None) -> tuple[str | None, str]:
    if not pid:
        return None, "unattributed: no launch link"
    if any(e.detail.get("delivered_into") == pid and (site_ts is None or site_ts >= e.detail["enqueued_at"])
           for e in prompts):
        # a queued prompt was typed during that turn before the launch, and later records keep
        # the turn's promptId; a launch from before it was typed still belongs to the turn
        return None, "unattributed: prompt id spans a queued prompt"
    hits = [e.detail.get("uuid") for e in prompts if e.detail.get("prompt_id") == pid]
    if len(hits) == 1:
        return hits[0], "launch prompt id"
    if len(hits) > 1:
        return None, f"unattributed: ambiguous prompt id ({len(hits)} prompts)"
    return None, "unattributed: prompt id matches no prompt"


def _run_owner(ds: Dataset, chain: str, prompts_by_session: dict, memo: dict, stack: tuple = ()) -> tuple:
    """(session, prompt uuid) or None, and how, for one agent run; follows nested launches.

    Evidence, strongest first: the launch call (meta toolUseId, or the Workflow result's
    runId) and its parentUuid ancestry, through any launching agents, to a human prompt;
    then the launch turn's own promptId if exactly one human prompt has it. A child's
    spawn-time promptId alone is not used: workflow children carry the turn that was
    active when they spawned, not the turn that launched them.
    """
    if chain in memo:
        return memo[chain]
    if chain in stack:
        return None, "unattributed: launch cycle"
    run = ds.agents[chain]
    tu = (run.tool_use_id or ds.launch_results.get(("run", run.workflow_run))
          or ds.launch_results.get(("agent", run.agent_id)))
    sites = ds.launches.get(tu, []) if tu else []
    # a launch recorded after the run's last record cannot have started it
    end = max((r.ts for r in ds.links.get(chain, {}).values() if r.ts is not None), default=None)
    late = [(sc, u) for sc, u in sites if end is not None
            and (site := ds.links.get(sc, {}).get(u)) is not None and site.ts is not None and site.ts > end]
    sites = [x for x in sites if x not in late]
    owners, pids, reasons = set(), {}, []  # pids: promptId -> latest launch time (None if unknown)
    for site_chain, u in sites:
        if site_chain in ds.agents:  # launched by another agent: inherit that agent's owner
            if site_chain == chain:
                reasons.append("unattributed: launch cycle")
                continue
            got, how = _run_owner(ds, site_chain, prompts_by_session, memo, stack + (chain,))
            owners.add(got) if got else reasons.append(how)
            continue
        if not site_chain.startswith("session:") or site_chain[len("session:"):] != run.session_id:
            continue
        owner, pid, why = _walk(ds.links.get(site_chain, {}), u)
        if owner:
            owners.add((run.session_id, owner))
        else:
            if pid:
                site = ds.links.get(site_chain, {}).get(u)
                t0, t1 = pids.get(pid, False), site.ts if site is not None else None
                pids[pid] = None if t0 is None or t1 is None else max(t0 or t1, t1)
            reasons.append(f"unattributed: launch ancestry {why}")
    if len(owners) == 1:
        res = (owners.pop(), "launch ancestry" + (" (nested)" if any(c in ds.agents for c, _ in sites) else ""))
    elif len(owners) > 1:
        res = (None, f"unattributed: launch ancestry reaches {len(owners)} prompts")
    elif len(pids) == 1:
        (pid, site_ts), = pids.items()
        uuid, how = _by_prompt_id(prompts_by_session.get(run.session_id, []), pid, site_ts)
        res = ((run.session_id, uuid) if uuid else None, how)
    elif not sites:
        res = (None, "unattributed: launch recorded after the run ended" if late else "unattributed: no launch link")
    else:
        res = (None, reasons[0] if reasons else "unattributed: no launch link")
    memo[chain] = res
    return res


def attribute(ds: Dataset) -> Attribution:
    """Assign every call to the task that owns it, or to the unattributed bucket.

    A main-thread call belongs to the human prompt its parentUuid chain leads to; where the
    chain doesn't resolve, to the latest human prompt before it in its session. A subagent
    run belongs, as a whole, to the prompt whose turn launched it (through any agents that
    launched it), even when it finishes after the next prompt. Runs that cannot be linked
    stay unattributed.
    """
    prompts_by_session: dict[str, list] = defaultdict(list)
    for e in ds.events:
        if e.kind == "prompt":
            prompts_by_session[e.session_id].append(e)
    tasks: list[Task] = []
    index: dict[str, tuple[list, list[Task]]] = {}
    by_uuid: dict[tuple, Task] = {}
    queues_by_session = {}
    for sid, ps in prompts_by_session.items():
        queues_by_session[sid] = [p for p in ps if p.detail.get("enqueued_at") is not None]
        ps.sort(key=lambda e: e.ts)
        ts_tasks = [Task(sid, "", p.ts.isoformat(), p.detail.get("text", ""), [], p.detail.get("uuid"),
                         p.detail.get("antecedent", ""), p.cwd, p.detail.get("antecedent_parts") or [],
                         p.detail.get("previous_uuid"), p.detail.get("context_stop", ""))
                    for p in ps]
        index[sid] = ([p.ts for p in ps], ts_tasks)
        # Task IDs are shared by report rows, classifier answers and worker ownership, so
        # they come from the prompt record itself: its own timestamp (a queued prompt's is
        # when it was typed, which later records cannot move) and, when two records share
        # it, the record's UUID. Neither file order nor inferred delivery time enters.
        base = [f"{sid}@{(p.detail.get('enqueued_at') or p.ts).isoformat()}" for p in ps]
        counts = Counter(base)
        seen = Counter()
        for p, t, b in zip(ps, ts_tasks, base):
            if counts[b] == 1:
                t.tid = b
            elif t.uuid:
                t.tid = f"{b}#{t.uuid}"
            else:  # old transcripts without record IDs: numbered in transcript order
                seen[b] += 1
                t.tid = f"{b}#{seen[b]}"
            if t.uuid:
                by_uuid[(sid, t.uuid)] = t
            for a in p.detail.get("aliases", ()):  # a queued copy of this prompt: its replies are this task's
                by_uuid[(sid, a)] = t
        tasks.extend(ts_tasks)

    owners: dict[str, tuple] = {}
    memo: dict = {}
    for chain in ds.agents:
        got, how = _run_owner(ds, chain, prompts_by_session, memo)
        t = by_uuid.get(got) if got else None
        owners[chain] = (task_id(t) if t else None,
                         how if t or not got else "unattributed: owner prompt not loaded")

    unattributed: list[tuple[Call, str]] = []
    main_methods: Counter = Counter()
    tid_map = {task_id(t): t for t in tasks}
    for c in ds.calls:
        if c.chain in owners:
            tid, how = owners[c.chain]
            if tid:
                tid_map[tid].calls.append(c)
            else:
                unattributed.append((c, how))
            continue
        if c.uuid and c.chain in ds.links:  # the response's own ancestry, when it resolves
            owner, _, why = _walk(ds.links[c.chain], c.uuid)
            if why == "conflicting parents":
                unattributed.append((c, "unattributed: conflicting parents"))
                continue
            t = by_uuid.get((c.session_id, owner)) if owner else None
            if t:
                t.calls.append(c)
                main_methods["ancestry"] += 1
                continue
        if c.session_id not in index:
            unattributed.append((c, "unattributed: no human prompt in session"))
            continue
        ts_list, ts_tasks = index[c.session_id]
        i = bisect.bisect_right(ts_list, c.ts) - 1
        if i < 0:
            unattributed.append((c, "unattributed: before the first prompt"))
            continue
        if i > 0 and ts_list[i - 1] == ts_list[i]:
            # two prompts at the same instant: time alone cannot choose, and file order must not
            unattributed.append((c, "unattributed: prompts share a timestamp"))
            continue
        if any(e.detail["enqueued_at"] <= c.ts
               and (e.detail.get("delivered_by") is None or c.ts < e.detail["delivered_by"])
               for e in queues_by_session[c.session_id]):
            # typed but not yet delivered: time alone cannot say which of the two turns this is
            unattributed.append((c, "unattributed: queued prompt pending"))
            continue
        if prompts_by_session[c.session_id][i].detail.get("unordered_queue_delivery"):
            unattributed.append((c, "unattributed: queued delivery order unresolved"))
            continue
        ts_tasks[i].calls.append(c)
        main_methods["timestamp"] += 1
    for t in tasks:
        t.calls.sort(key=lambda c: c.ts)
        if t.calls and not t.project:
            t.project = next((c.project for c in t.calls if not c.is_subagent), t.calls[0].project)
    return Attribution([t for t in tasks if t.calls], unattributed, owners, dict(main_methods), tasks)


def build_tasks(ds: Dataset) -> list[Task]:
    return attribute(ds).tasks


CATEGORIES = ("input", "cache_write", "cache_read", "output")


def categories(calls) -> dict:
    return {k: sum(getattr(c.usage, k) for c in calls) for k in CATEGORIES}


def classify(task: Task) -> tuple[str, float, dict]:
    """Return (class, confidence 0-1, signals)."""
    if task.prompt is None:
        return UNKNOWN_CLASS, 0.0, {}
    text = _STRIP.sub(" ", task.prompt)
    scores: Counter = Counter()
    signals: dict = {}

    m = re.search(r"<command-name>/?([\w:-]+)</command-name>", text)
    if m:
        name = m.group(1).split(":")[-1]
        if name in _SLASH:
            scores[_SLASH[name]] += 5
            signals["slash_command"] = name

    # Keywords inside "do not ..." clauses describe what NOT to do.
    head = _NEGATED.sub(" ", text[:1500])
    lead = _FIRST_SENTENCE.match(head.lstrip()).group(0)[:200]  # the opening instruction says what the task is
    hits = {}
    for cls, pats in _KW.items():
        n = sum(1 for p in pats if p.search(head))
        if n:
            # Long handoff prompts repeat git workflow boilerplate (commit, push, PR);
            # chore words only count where they open the request.
            scores[cls] += n * (0.3 if cls == "chore" else 1.5)
            hits[cls] = n
        lead_n = sum(1 for p in pats if p.search(lead))
        if lead_n:
            scores[cls] += 3 * lead_n
            signals.setdefault("lead_keywords", {})[cls] = lead_n
    if hits:
        signals["keywords"] = hits

    tools = Counter(t for c in task.calls for t in c.tools)
    bash = Counter(b for c in task.calls for b in c.bash_cmds if b)
    n_tools = sum(tools.values())
    edits = sum(tools[t] for t in _EDIT_TOOLS)
    reads = sum(tools[t] for t in _READ_TOOLS)
    web = sum(v for k, v in tools.items() if "web_search" in k.lower() or "web_fetch" in k.lower()
              or k in ("WebSearch", "WebFetch"))
    chore_bash = sum(v for k, v in bash.items() if k in _CHORE_BASH)
    git_bash = bash.get("git", 0) + bash.get("gh", 0)
    signals["tools"] = {"total": n_tools, "edits": edits, "reads": reads, "web": web,
                        "bash": sum(bash.values()), "git_gh": git_bash}

    if edits >= 3:
        scores["implementation"] += 2 + min(edits, 20) / 5
    elif edits:
        scores["implementation"] += 1
    if n_tools and reads / n_tools > 0.6 and not edits:
        scores["exploration"] += 2
    if web >= 2:
        scores["research"] += 2 + min(web, 10) / 5
    thinking_work = bool(hits.get("analysis") or hits.get("architecture"))
    if thinking_work:
        # "review the uncommitted changes" names git words but is review work.
        scores["analysis"] += 2 * hits.get("analysis", 0)
        scores["architecture"] += 2 * hits.get("architecture", 0)
    if git_bash and git_bash >= 0.5 * max(n_tools, 1) and not thinking_work:
        scores["chore"] += 3
    elif chore_bash and chore_bash >= 0.6 * max(n_tools, 1) and not edits:
        scores["chore"] += 1.5

    out = sum(c.usage.output for c in task.calls)
    if len(task.calls) <= 2 and n_tools == 0:
        scores["conversation"] += 2 if out < 1500 else 0.5
    # Long unattended reasoning with few edits reads as analysis.
    if len(task.calls) >= 15 and edits <= 2 and reads >= 10:
        scores["analysis"] += 1.5

    if not scores:
        return "conversation", 0.2, signals
    ranked = scores.most_common()
    best, top = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0
    conf = round(min(1.0, (top - second) / max(top, 1) + min(top, 6) / 12), 2)
    return best, conf, signals


_CONTINUE = {"yes", "y", "yep", "yeah", "ok", "okay", "sure", "continue", "go", "go ahead", "proceed",
             "do it", "do that", "try again", "retry", "both", "resume", "next", "start", "please", "thanks",
             "sounds good", "agreed", "approved", "lgtm", "keep going", "carry on", "go on", "done", "same",
             "do the same", "all", "all of them", "go both", "implement them", "fix them"}


_CONNECT = {"and", "but", "then", "so", "also", "please", "pls", "now", "first", "just", "ok", "okay"}
_FILLER = {"it", "that", "this", "them", "both", "all", "please", "thanks", "thank", "you", "now", "then",
           "again", "ahead", "on"}
# Words that only say "keep doing what you were doing"; every other continuation phrase is an
# acceptance ("yes", "do it", "go ahead"), whose meaning depends on what was offered.
_PURE_CONTINUE = {"continue", "keep going", "carry on", "go on", "resume", "next"}


def _continuation_rest(words: list[str]) -> list[str] | None:
    """Words left after a leading continuation phrase, or None if it doesn't open with one."""
    for n in range(min(len(words), 3), 0, -1):
        if " ".join(words[:n]) in _CONTINUE:
            return words[n:]
    return None


def _continuation_words(prompt: str) -> list[str] | None:
    """The continuation phrases of a plain continuation ("ok, go ahead", "yes please"), else None.

    Plain means: at most 8 words, opening with a continuation phrase, and nothing after it but
    more continuation phrases, connectors and filler. "yes, deploy it", "yes, add it" and "resume,
    why did you restart the app?" carry an instruction or question of their own.
    """
    raw = _STRIP.sub(" ", prompt)
    words = re.sub(r"[^\w\s]", " ", raw).lower().split()
    if not words or len(words) > 8:
        return None
    phrases, rest = [], words
    while rest:
        more = _continuation_rest(rest)
        if more is not None:
            phrases.append(" ".join(rest[:len(rest) - len(more)]))
            rest = more
        elif rest[0] in _CONNECT or rest[0] in _FILLER:
            rest = rest[1:]
        else:
            return None
    return phrases or None


_OFFER = re.compile(r"\b(want me to|should i|shall i|do you want me to|would you like me to|would you like|"
                    r"i (?:can|could)(?!['’]t\b|\s+not\b(?!\s+only\b))|happy to|ready to|let me know if you want|"
                    r"if you want,? i|say the word|"
                    r"ok(ay)? to|want to)\b", re.I)
# What an offer proposes is read from the words right after the offer phrase. A continuation
# phrase counts only there, and only when nothing after it names a new action: "want me to
# continue?" continues; "want me to fix the remaining tests?", "ready to go on top of main" and
# "should I add the resume rule?" propose something new.
_OFFER_CONTINUE = re.compile(
    r"^(?:just |go ahead and )?(?P<verb>(?:(?:move|go) on to|(?:continue|proceed) (?:to|with)) "
    r"the next (?:one|file|step|part|section|item|batch)|continue|keep going|carry on|go on|resume|proceed|"
    r"finish(?: up)?|do the rest|do the remaining|handle the rest)\b(?P<rest>.*)$", re.I | re.S)
# Check each word once; whitespace and these punctuation marks delimit the tail.
_TAIL_TOKEN = re.compile(r"[^\s,.?!;:()-]+")
_CONTINUE_WORD = re.compile(
    r"with|from|where|through|until|on|to|the|rest|remaining|it|that|this|them|"
    r"there|here|same|way|end|left|off|i|we|you|was|were|now|then|files?|ones?|parts?|"
    r"steps?|sections?|items?|batch(?:es)?|of|all|review|analysis|pass", re.I)
_OFFER_ACTION = re.compile(r"\b(implement|fix|apply|write|add|create|open|push|commit|merge|deploy|run|delete|"
                           r"remove|update|change|rename|build|install|release|publish|file|draft|send|start|"
                           r"refactor|migrate|revert|rebase|squash|tag|ship|set up|configure|rewrite|edit|patch|"
                           r"generate|scaffold|test|review|audit|investigate|check|design|plan|document)\w*\b", re.I)
_ALTERNATIVE = re.compile(r"\b(or|either|alternatively|instead)\b(?!\s+(?:not|no)\b)", re.I)
_DECLINED = re.compile(r"^(?:(?:i|we)\s+)?(?:cannot|(?:can|couldn|won|wouldn|don)['’]t|"
                       r"(?:(?:can|could|will|would|do)\s+)?not(?!\s+only\b))\b", re.I)
_SUBJECT_QUESTION = re.compile(r"^answer\s+(?:(?:any|some|the)\s+)?([a-z][\w-]*)\s+questions?\b", re.I)
_GENERIC_QUESTION_WORDS = {"a", "all", "another", "any", "few", "general", "more", "other", "some", "several",
                           "additional", "further", "many", "remaining", "unanswered", "no", "zero"}
_SIGNOFF = re.compile(r"^(let me know|happy to help|hope (this|that) helps|thanks|thank you|cheers|good luck|"
                      r"enjoy|have a)", re.I)
SIGNOFF_MAX_WORDS = 15


_OFFER_FILLER = {"now", "then", "also", "just", "for", "you", "please", "right", "away", "too", "quickly", "go",
                 "ahead", "and"}
_ASKED = re.compile(r"(want me to|should i|shall i|do you want me to|would you like me to|would you like|"
                    r"ok(ay)? to|want to)$", re.I)  # offers put as a question: what follows is a proposal
_LEAD_FILLER = re.compile(r"^(?:(?:also|already|just|now|then|please|still)\s+)+", re.I)


def _mask_code(text: str) -> str:
    """Code spans as placeholders: an offer quoted in code is not made, yet `alpha` and `beta` differ."""
    names = {}
    parts = []
    previous = 0
    for start, body, close, end in code_ranges(text):
        if close == end and body - start < 3:  # an unmatched inline delimiter is literal
            continue
        parts.append(text[previous:start])
        name = names.setdefault(text[start:end], len(names) + 1)
        parts.append(f" code{name} ")
        previous = end
    parts.append(text[previous:])
    return "".join(parts)


def _offer_object(after: str) -> str:
    return _LEAD_FILLER.sub("", after.strip(" ,:"))


def _is_signoff(para: str) -> bool:
    """A short closing paragraph in which every sentence is a pleasantry that asks for no work."""
    if len(para.split()) > SIGNOFF_MAX_WORDS or para.rstrip().endswith("?"):
        return False
    sentences = [x for x in re.split(r"(?<=[.!])\s+", para.strip()) if x]
    return all(_SIGNOFF.match(x) and all(_proposal(_offer_object(x[m.end():])) == "unclear"
                                        for m in _OFFER.finditer(x)) for x in sentences)


def _offer_paragraph(text: str) -> tuple[str, bool]:
    """The reply's last paragraph, after dropping short sign-offs, and whether one was dropped.

    Only a paragraph that is all sign-off ("Let me know if you need anything.", "Thanks!") is
    dropped. "Thanks! Please approve the budget first." asks for something, so it stays, and
    so does "Let me know if you want me to deploy it."
    """
    paras = [p.strip() for p in text.strip().split("\n\n") if p.strip()]
    skipped = False
    while len(paras) > 1 and _is_signoff(paras[-1]):
        paras.pop()
        skipped = True
    return (paras[-1] if paras else ""), skipped


def _proposal(after: str) -> str:
    """What the words after one offer phrase propose: "continue" | "action" | "choice" | "unclear"."""
    if re.match(r"see\s+(?:the|a|an|this|that|your)\b", after, re.I):
        # "The failed test" is what the speaker saw. Only subsequent, affirmative
        # clauses offer work ("and fix it", but not "but cannot fix it and deploy").
        clauses = re.split(r"\b(?:and|then|but)\b", after, maxsplit=1, flags=re.I)
        if len(clauses) == 1:
            return "unclear"
        contrasts = re.split(r"\bbut\b", clauses[1], flags=re.I)
        after = " ".join(c.strip() for c in contrasts if not _DECLINED.match(c.strip()))
    if _ALTERNATIVE.search(after):
        return "choice"
    m = _OFFER_CONTINUE.match(after)
    if m and all(_CONTINUE_WORD.fullmatch(word) for word in _TAIL_TOKEN.findall(m.group("rest"))):
        return "continue"
    if re.match(r"answer\s+(?:(?:your|the|this|that|these|those|why|how|what|when|where|which|who|whether)\b"
                r"|(?:a\s+)?questions?\s+(?:about|on|regarding)\s+\w)", after, re.I):
        return "action"
    topic = _SUBJECT_QUESTION.match(after)
    if topic and topic.group(1).lower() not in _GENERIC_QUESTION_WORDS:
        return "action"
    return "action" if _OFFER_ACTION.search(after) else "unclear"


# A statement offer whose object starts with one of these proposes no work: "I can see the bug",
# "happy to help", "ready to go", "let me know if you want anything else".
_NOT_WORK = {"see", "tell", "imagine", "understand", "confirm", "say", "assure", "guarantee", "think", "help",
             "go", "answer", "anything", "something", "more", "else", "other", "chat", "talk"}
# What "say the word and I'll ..." can add without adding work: it starts the offered action.
_STARTERS = {"", "start", "begin", "proceed", "go", "get started", "get going", "go ahead", "do it", "do that",
             "do so", "jump in", "kick off", "kick it off", "take care of it", "take care of that", "handle it",
             "handle that", "sort it out", "get it done", "get that done", "make it happen", "make the change",
             "make that change", "get on it", "take it from here"}
_CUE_LEAD = re.compile(r"^(?:(?:and|then|so|i|ll|will|we|can|d|would|shall)\s+)*")


def read_offer_detail(text: str) -> tuple[str, str, bool]:
    """(kind, clause, a sign-off followed the offer). Kinds as in ``read_offer``.

    Every offer phrase in the paragraph is read with the words up to the next offer phrase
    or the end of its sentence. One proposal is accepted or continued; two or more distinct
    proposals, or an alternative inside one, are a choice. Code spans are quoted text, not
    offers, but different spans keep different objects apart. An offer counts as a proposal
    when it names work; a question offer with an object this reader cannot name still does,
    and so does a statement offer, unless its object opens with a word that names no work.
    "Say the word" invites a yes to an offer already made: it is a proposal of its own only
    when it adds work ("say the word and I'll deploy it too").
    """
    para, signoff = _offer_paragraph(_mask_code(text))
    tail = para[-600:]
    sentences = [x.strip() for x in re.split(r"(?<=[.?!])\s+", tail) if x.strip()]
    found = []  # (kind, proposal text, sentence, asked as a question, "say the word", raw words)
    for sent in sentences:
        ms = list(_OFFER.finditer(sent))
        for i, m in enumerate(ms):
            after = sent[m.end():ms[i + 1].start()] if i + 1 < len(ms) else sent[m.end():]
            after = _offer_object(after)
            raw = re.sub(r"[^\w\s]", " ", after).lower().split()
            phrase = m.group(0).lower()
            found.append((_proposal(after), " ".join(w for w in raw if w not in _OFFER_FILLER), sent,
                          bool(_ASKED.match(phrase)), phrase == "say the word", raw))
    if not found:
        return "none", "", signoff

    def cue_rest(f) -> str:  # "say the word and I'll deploy it" -> "deploy it"
        return _CUE_LEAD.sub("", " ".join(f[5])).strip()

    def proposes(f) -> bool:
        if f[0] != "unclear":
            return True
        if f[3]:  # "shall I <unrecognised words>?" proposes something this reader cannot name
            return bool(f[1])
        rest = cue_rest(f).split() if f[4] else f[5]
        return bool(rest) and rest[0] not in _NOT_WORK

    real = [f for f in found if proposes(f)]
    named = {f[1] for f in real if not f[4]}
    if named:  # beside another offer, a cue counts only when it adds work
        real = [f for f in real if not f[4] or f[0] == "choice"
                or not (cue_rest(f) in _STARTERS or f[1] in named
                        or _CUE_LEAD.sub("", f[1]).strip() in named)]
    if any(f[0] == "choice" for f in real):
        return "choice", " ".join(dict.fromkeys(f[2] for f in found)), signoff
    if len({f[1] for f in real}) > 1:
        return "choice", " ".join(dict.fromkeys(f[2] for f in real)), signoff
    kind, _, clause, *_ = real[0] if real else found[-1]
    return kind, clause, signoff


def read_offer(text: str) -> tuple[str, str]:
    """What the assistant's last reply offered: ("none" | "continue" | "action" | "choice" | "unclear", clause).

    Only the reply's last paragraph is read, after dropping a short trailing sign-off; an
    offer earlier in a long reply is not the one a bare "yes" answers. The proposal is the
    text after the offer phrase: a continuation only when it opens with a continuation verb
    and names nothing new; any alternative ("fix it or leave it") is a choice.
    """
    kind, clause, _ = read_offer_detail(text)
    return kind, clause


@dataclass
class Route:
    kind: str  # "direct" | "inherit" | "accept" | "uncertain"
    reason: str
    offer: str = ""  # the offered-action clause an "accept" refers to (local only)


def route_task(prompt: str, signals: dict, parent_ok: bool, antecedent: str) -> Route:
    """One routing decision, shared by the classifier's selection and the report.

    direct: a request of its own. inherit: a plain continuation of eligible earlier work.
    accept: a bare acceptance of a single new action the assistant offered (implement the fix,
    open the PR); classified as that action, not as the previous task. uncertain: an acceptance
    whose proposal is missing, unclear or a choice, or a continuation with no eligible earlier
    task; never given a confident inherited verdict.
    """
    words = _continuation_words(prompt) if "slash_command" not in signals else None
    if words is None:
        return Route("direct", "a request of its own")
    offer, clause, signoff = read_offer_detail(antecedent)
    if offer == "action":
        return Route("accept", "accepts the single action the assistant offered", clause)
    if offer == "choice":
        return Route("uncertain", "replies to a choice between actions")
    if not parent_ok:
        return Route("uncertain", "no eligible earlier task in this session")
    if offer == "continue" and signoff:
        return Route("uncertain", "an offer to continue, followed by a sign-off")
    if offer == "continue":
        return Route("inherit", "continues work the assistant offered to continue")
    if offer == "none" and any(w in _PURE_CONTINUE for w in words):
        return Route("inherit", "plain continuation")
    return Route("uncertain", "acceptance without a visible proposal" if offer == "none"
                 else "acceptance of an unclear proposal")


def task_tokens(calls: list[Call]) -> int:
    return sum(c.usage.context + c.usage.output for c in calls)


def _dominant(task: Task) -> tuple[str, str | None, dict]:
    """Main-thread (model, effort) pair with the most tokens, plus each pair's token share.

    Model and effort are voted on as a pair, so the result is a configuration that
    was actually used. Calls without effort vote as effort None.
    """
    pw: Counter = Counter()
    for c in task.calls:
        if not c.is_subagent:
            pw[(c.model.canonical, c.effort)] += c.usage.context + c.usage.output
    if not pw:
        c = task.calls[0]
        return c.model.canonical, c.effort, {}
    total = sum(pw.values()) or 1
    (model, effort), _ = pw.most_common(1)[0]
    mix = {f"{m} / {e or 'unset'}": round(v / total, 3) for (m, e), v in pw.most_common()}
    return model, effort, mix


def task_id(t: Task) -> str:
    return t.tid or f"{t.session_id}@{t.ts}"


def _review_key(t: Task) -> str:
    """A report ID can gain a suffix on later scans. Never match feedback by row or text."""
    if t.session_id and t.uuid:
        identity = ["record", t.session_id, t.uuid]
    else:
        # Prefer losing a match to reusing a decision for a different UUID-less task.
        identity = ["fallback", task_id(t), t.calls[0].key]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def clean_prompt(prompt: str | None) -> str:
    return re.sub(r"\s+", " ", _STRIP.sub(" ", prompt or "")).strip()


def footprint_size(task: Task) -> str:
    """Size from what happened. Circular with effort; used only without a Haiku scope."""
    main = sum(1 for c in task.calls if not c.is_subagent)
    subs = len(task.calls) - main
    edits = sum(1 for c in task.calls for x in c.tools if x in ("Edit", "Write", "MultiEdit", "NotebookEdit"))
    if main <= SMALL_MAX_CALLS and edits <= SMALL_MAX_EDITS and subs == 0:
        return "small"
    if main >= LARGE_MIN_CALLS or edits >= LARGE_MIN_EDITS or subs >= LARGE_MIN_SUBAGENT_CALLS:
        return "large"
    return "medium"


def _lo(order, a, b):
    return a if order.index(a) <= order.index(b) else b


def _hi(order, a, b):
    if a is None or b is None:
        return None  # no ceiling wins
    return a if order.index(a) >= order.index(b) else b


def policy_for(cls: str, size: str, relax_only: bool = False) -> tuple:
    """(min_tier, min_effort, max_tier, max_effort). relax_only: never stricter than medium."""
    p = POLICY[cls][size if size in SIZES else "medium"]
    if not relax_only:
        return p
    m = POLICY[cls]["medium"]
    return (_lo(TIERS, p[0], m[0]), _lo(EFFORTS, p[1], m[1]), _hi(TIERS, p[2], m[2]), _hi(EFFORTS, p[3], m[3]))


def verdict(cls: str, model: str, effort: str | None, size: str = "medium",
            relax_only: bool = False) -> tuple[str, list[str]]:
    mn_t, mn_e, mx_t, mx_e = policy_for(cls, size, relax_only)
    if relax_only:
        size = f"{size} (by footprint)"
    t = tier_of(model)
    reasons = []
    under = over = False
    if t:
        if TIERS.index(t) < TIERS.index(mn_t):
            under = True
            reasons.append(f"{model} is below the {mn_t} tier a {size} {cls} task needs")
        if mx_t and TIERS.index(t) > TIERS.index(mx_t):
            over = True
            reasons.append(f"{model} is above the {mx_t} tier a {size} {cls} task needs")
    e = _rank(EFFORTS, effort)
    if e is not None:
        if e < EFFORTS.index(mn_e):
            under = True
            reasons.append(f"effort {effort} is below {mn_e} for a {size} {cls} task")
        if mx_e and e > EFFORTS.index(mx_e):
            over = True
            reasons.append(f"effort {effort} is above {mx_e} for a {size} {cls} task")
    if under and over:
        return "mismatched", reasons
    if under:
        return "under-provisioned", reasons
    if over:
        return "over-provisioned", reasons
    if t is None and e is None:
        return "unassessed", ["model tier and effort both unknown"]
    if t is None:
        return "right-sized (model unknown)", [f"model {model} has no known tier; judged on effort only"]
    if e is None:
        return "right-sized (effort unknown)", ["effort not recorded; judged on model tier only"]
    return "right-sized", reasons


UNKNOWN_SCOPE = "unknown"


def verdict_for_size(cls: str, model: str, effort: str | None, size: str,
                     relax_only: bool = False) -> tuple[str, list[str]]:
    """verdict(), but an unknown scope gives a verdict only if every plausible size agrees."""
    if size in SIZES:
        return verdict(cls, model, effort, size, relax_only)
    per = {sz: verdict(cls, model, effort, sz) for sz in SIZES}
    kinds = {v for v, _ in per.values()}
    if len(kinds) == 1:
        v, reasons = per["medium"]
        return v, [*reasons, f"scope unknown; the policy gives '{v}' for small, medium and large alike"]
    return "undetermined (scope unknown)", [f"{sz}: {v}" for sz, (v, _) in per.items()]


def _scope_of(o: dict) -> tuple[str, str]:
    """Haiku's scope answer -> (size, size_source). Unknown, missing and invalid stay visible."""
    sc = o.get("scope")
    if sc in SIZES:
        return sc, "request"
    if sc == UNKNOWN_SCOPE:
        return UNKNOWN_SCOPE, "request (unknown)"
    return UNKNOWN_SCOPE, "request (missing)" if sc is None else "request (invalid)"


UNKNOWN_CLASS = "unknown"
CONTEXT_BOUNDS = ("project change", "compaction", "interrupt", "broken link", "conflicting parents")
UNCERTAIN_CONF = 0.3  # cap for a label carried over an uncertain acceptance: below any sensible cutoff


@dataclass
class TaskPlan:
    """Per-task decisions shared by the classifier's selection and the report."""
    task: Task
    eligible: bool  # the prompt text is undisputed and passes --project
    route: Route
    parent: "TaskPlan | None"  # the previous task in the session
    previous_prompt: str  # excerpt sources that fail --project are left out
    antecedent: str
    omitted: list  # which excerpts were left out, and why
    selected: list  # the calls a filter charges to this task


def _parent_first(tasks: list) -> list:
    """Tasks by time, each after the linked prompt it follows (equal times can sit in any file order)."""
    by = {(t.session_id, t.uuid): t for t in tasks if t.uuid}
    out, done = [], set()
    for t in sorted(tasks, key=lambda t: t.ts):
        stack = []
        while t is not None and id(t) not in done and t not in stack:
            stack.append(t)
            t = by.get((t.session_id, t.previous_uuid)) if t.previous_uuid else None
        for x in reversed(stack):
            done.add(id(x))
            out.append(x)
    return out


def plan_tasks(ds: Dataset) -> tuple[list[TaskPlan], "Attribution", set | None]:
    """Build tasks from unfiltered data, then apply the filter's project and window rules.

    Every task is planned, billed or not: the previous prompt a follow-up refers to may have
    received no call. Every excerpt (prompt, previous prompt, each fragment of the preceding
    reply) must itself pass --project.
    """
    src = ds.full if ds.full is not None else ds
    att = attribute(src)
    keep = {c.key for c in ds.calls} if ds.full is not None else None
    project = ds.project
    plans: list[TaskPlan] = []
    by_uuid: dict[tuple, TaskPlan] = {}
    last: dict[str, TaskPlan] = {}
    bounds: dict[str, list] = defaultdict(list)  # main-thread compactions and interrupts, for prompts without links
    for e in src.events:
        if e.kind in ("compact", "interrupt") and e.chain.startswith("session:"):
            bounds[e.session_id].append((e.ts, "compaction" if e.kind == "compact" else "interrupt"))
    for t in _parent_first(att.all_tasks):
        in_project = project_matches(project, t.cwd)
        eligible = in_project and t.prompt is not None
        stop = t.context_stop
        if t.uuid:  # linked records: the nearest human prompt above, within the context bounds
            prev = by_uuid.get((t.session_id, t.previous_uuid)) if t.previous_uuid else None
        else:  # records without links (old transcripts): the previous prompt by time, within the same bounds
            prev = last.get(t.session_id)
            if prev is not None:
                lo, hi = datetime.fromisoformat(prev.task.ts), datetime.fromisoformat(t.ts)
                crossed = sorted(why for x, why in bounds.get(t.session_id, ()) if lo <= x <= hi)
                if crossed:
                    prev, stop = None, crossed[0]
                elif not related_dirs(t.cwd, prev.task.cwd):
                    prev, stop = None, "project change"
        omitted = []
        prev_text = clean_prompt(prev.task.prompt) if prev and prev.eligible else ""
        if prev and not prev.eligible:
            omitted.append("previous_prompt: " + prev.route.reason.removeprefix("prompt "))
        if stop in CONTEXT_BOUNDS:  # an earlier prompt exists or may exist, beyond the bound
            omitted.append(f"previous_prompt: context stops at {stop}")
        parts = t.antecedent_parts or []
        ctx = [(x, c) for x, c in parts if related_dirs(t.cwd, c)]  # the reply's fragments in this project
        kept = [x for x, c in ctx if project_matches(project, c)]
        ante = clip_tail("\n".join(kept), ANTECEDENT_KEEP) if parts else (t.antecedent if project is None else "")
        if len(ctx) < len(parts):
            omitted.append("assistant_before: " + ("part " if ctx else "") + "from another directory")
        if len(kept) < len(ctx):
            omitted.append("assistant_before: " + ("part " if kept else "") + "outside --project or cwd unknown")
        if eligible:
            _, _, sig = classify(t)
            route = route_task(t.prompt, sig, bool(prev and prev.eligible), ante)
        else:
            reason = "conflicting prompt text" if in_project else "prompt outside --project or cwd unknown"
            route = Route("omitted", reason)
        selected = t.calls if keep is None else [c for c in t.calls if c.key in keep]
        pl = TaskPlan(t, eligible, route, prev, prev_text, ante, omitted, selected)
        plans.append(pl)
        if t.uuid:
            by_uuid[(t.session_id, t.uuid)] = pl
        last[t.session_id] = pl
    return plans, att, keep


def _mix(calls) -> dict:
    pw: Counter = Counter()
    for c in calls:
        if not c.is_subagent:
            pw[(c.model.canonical, c.effort)] += c.usage.context + c.usage.output
    total = sum(pw.values()) or 1
    return {f"{m} / {e or 'unset'}": round(v / total, 3) for (m, e), v in pw.most_common()}


def _token_fields(win: list) -> dict:
    main = [c for c in win if not c.is_subagent]
    return {
        "tokens": task_tokens(win),
        "uncached_tokens": sum(c.usage.input + c.usage.cache_write + c.usage.output for c in win),
        "output_tokens": sum(c.usage.output for c in win),
        "subagent_tokens": task_tokens([c for c in win if c.is_subagent]),
        "main_cache_write_tokens": sum(c.usage.cache_write for c in main),
        "token_categories": categories(win),
        # what consumed the charged tokens; config_mix / model / effort describe the whole task
        "selected_config_mix": _selected_mix(win),
        "selected_config_basis": ("context + output tokens of the selected calls, main thread and workers "
                                  "('worker:' entries); shares sum to 1 over both"),
    }


def _selected_mix(calls) -> dict:
    pw: Counter = Counter()
    for c in calls:
        pw[("worker: " if c.is_subagent else "", c.model.canonical, c.effort)] += c.usage.context + c.usage.output
    total = sum(pw.values()) or 1
    return {f"{w}{m} / {e or 'unset'}": round(v / total, 3) for (w, m, e), v in pw.most_common()}


def _label_status(row: dict, label_status: dict | None) -> str:
    """How the row's class/scope was obtained, in one phrase."""
    src = row["source"]
    if src == "omitted":
        return "omitted: " + row["route_reason"].removesuffix(" or cwd unknown")
    if src.startswith("inherited") and row["verdict"] == "awaiting classification":
        return "pending: inherits from a task awaiting classification"
    if src == "awaiting classification":
        why = (label_status or {}).get(row["id"], "no answer")
        return "pending: " + (why.removeprefix("not sent: ") if why != "no answer" else "not classified yet")
    if src.startswith("inherited"):
        return "inherited (uncertain)" if "uncertain" in src else "inherited"
    if "classifier failed" in src:
        return "heuristic fallback: classifier failed"
    if src.startswith("heuristic"):
        return "heuristic: no classifier"
    if src.endswith("(cached)"):
        return "classifier answer, cached (" + row.get("signals", {}).get("cache_match", "exact") + " match)"
    return "classifier answer"


def _unknowns(row: dict) -> list:
    """Which inputs to the verdict are unknown: a model counts as unknown when it has no policy tier."""
    return [k for k, bad in (("class", row["class"] == UNKNOWN_CLASS), ("scope", row["size"] == UNKNOWN_SCOPE),
                             ("model", tier_of(row["model"]) is None), ("effort", row["effort"] in ("unset", "", None)))
            if bad]


def inherited_confidence(confidence: float) -> float:
    return round(confidence * 0.9, 2)


def fit_report(ds: Dataset, min_confidence: float = 0.5, overrides: dict | None = None,
               *, call_owners: dict | None = None, label_status: dict | None = None) -> dict:
    """Classify every task and judge its model/effort.

    ``overrides`` maps task_id -> {"class", "scope", "confidence", "reason", "source"} from a
    classifier (Haiku). Passing it (even empty) means a classifier ran: a task the router sent
    for direct classification that has no answer is reported "awaiting classification" rather
    than guessed. Without it, the local heuristic labels everything.
    """
    classifier_mode = overrides is not None
    overrides = overrides or {}
    plans, att, keep = plan_tasks(ds)
    rows = []
    info: dict[int, dict] = {}  # id(plan) -> label it ended with, for children
    for pl in plans:
        t, r = pl.task, pl.route
        tid = task_id(t)
        win = pl.selected
        if call_owners is not None:
            call_owners.update((call.key, tid) for call in win)
        model, effort, mix = _dominant(t) if t.calls else ("", None, {})
        if not pl.eligible:
            info[id(pl)] = None
            if win:
                short_reason = r.reason.removesuffix(" or cwd unknown")
                rows.append({
                    "id": tid, "ts": t.ts, "session": t.session_id, "review_key": _review_key(t),
                    "project": next((c.project for c in win), ""), "prompt": "",
                    "class": UNKNOWN_CLASS, "size": UNKNOWN_SCOPE, "size_source": "omitted", "confidence": 0.0,
                    "source": "omitted", "route": r.kind, "route_reason": r.reason, "inherited_from": None,
                    "context_omitted": ["prompt: " + r.reason.removeprefix("prompt ")],
                    "model": model, "effort": effort or "unset",
                    "verdict": f"unassessed ({short_reason})",
                    "reasons": [r.reason],
                    "calls": len(win), "task_calls": len(t.calls), "config_mix": mix,
                    **_token_fields(win), "signals": {},
                })
            continue
        base_cls, base_conf, sig = classify(t)
        o = overrides.get(tid)
        o = o if o and (o.get("class") in POLICY or o.get("class") == UNKNOWN_CLASS) else None
        parent = info.get(id(pl.parent)) if pl.parent else None
        inherited_from = None
        cls, conf, source = base_cls, base_conf, "heuristic"
        size, size_source = footprint_size(t), "footprint"
        verdict_override = None

        def take_parent(cap: float | None):
            nonlocal cls, conf, source, size, size_source, inherited_from, verdict_override
            cls = parent["class"]
            conf = inherited_confidence(parent["confidence"])
            if cap is not None:
                conf = min(conf, cap)
            source = "inherited" if cap is None else "inherited (uncertain)"
            inherited_from = {"task": parent["id"], "source": parent["source"],
                              "size_source": parent["size_source"]}
            if parent["size_source"].startswith("request"):  # a request scope, known or not
                base = parent["size_source"].replace(" (inherited)", "")
                size, size_source = parent["size"], f"{base} (inherited)"
            # a parent's footprint is not a request scope: the child keeps its own footprint
            if parent.get("pending"):
                verdict_override = parent["pending"]

        if r.kind == "inherit" and parent:
            take_parent(None)
            sig = {**sig, "inherited_from_previous_task": True}
        elif o:
            cls, conf, source = o["class"], float(o.get("confidence", 0.0)), o.get("source", "override")
            sig = {**sig, "classifier_reason": o.get("reason", ""),
                   **({"cache_match": o["cache_match"]} if o.get("cache_match") else {})}
            size, size_source = _scope_of(o)
        elif classifier_mode and (label_status or {}).get(tid) != "failed":
            # not sent (--classifier-limit, a cache miss) or no answer yet: pending, never a guess
            cls, conf, source = UNKNOWN_CLASS, 0.0, "awaiting classification"
            size, size_source = UNKNOWN_SCOPE, "awaiting classification"
            verdict_override = "awaiting classification"
            sig = {**sig, "classifier_answer": (label_status or {}).get(tid, "none")}
        elif r.kind == "accept":
            # heuristic: label the offered action, not the bare "yes"
            cls, conf, _ = classify(Task(t.session_id, t.project, t.ts, r.offer, t.calls))
            source = "heuristic (offered action)"
        elif r.kind == "uncertain":
            if parent and parent["class"] != UNKNOWN_CLASS:
                take_parent(UNCERTAIN_CONF)
            else:
                cls, conf, source = UNKNOWN_CLASS, 0.0, "heuristic (action unknown)"
                size, size_source = UNKNOWN_SCOPE, "unknown"
        if classifier_mode and (label_status or {}).get(tid) == "failed" and not o:
            # the request was made and failed or returned no usable answer: the heuristic, labelled as such
            sig = {**sig, "classifier_answer": "failed"}
            if source == "heuristic":
                source = "heuristic (classifier failed)"
            elif source.startswith("heuristic (") or source.startswith("inherited ("):
                source = source[:-1] + "; classifier failed)"
        if cls == UNKNOWN_CLASS and not verdict_override:
            verdict_override = "unassessed (action unknown)"
        info[id(pl)] = {"id": tid, "class": cls, "confidence": conf, "size": size, "size_source": size_source,
                        "source": source, "pending": verdict_override if cls == UNKNOWN_CLASS else None}
        if not win:
            continue
        if verdict_override:
            v, reasons = verdict_override, [r.reason]
        else:
            v, reasons = verdict_for_size(cls, model, effort, size, relax_only=size_source == "footprint")
        rows.append({
            "id": tid, "ts": t.ts, "session": t.session_id, "review_key": _review_key(t),
            "project": t.project if ds.project is None else next((c.project for c in win), t.project),
            "prompt": clean_prompt(t.prompt)[:160],
            "accepted_offer": r.offer[:160] if r.kind == "accept" else "",
            "class": cls, "size": size, "size_source": size_source, "confidence": conf, "source": source,
            "route": r.kind, "route_reason": r.reason, "inherited_from": inherited_from,
            "context_omitted": pl.omitted,
            "model": model, "effort": effort or "unset",
            "verdict": v if conf >= min_confidence or verdict_override else f"{v} (low confidence)",
            "reasons": reasons, "calls": len(win), "task_calls": len(t.calls),
            "config_mix": mix,  # whole-task main-thread token share per model/effort; the verdict uses the largest
            "config_mix_basis": "context + output tokens of the whole task's main-thread calls",
            **_token_fields(win),
            "signals": sig,
        })
    unatt = [(c, why) for c, why in att.unattributed if keep is None or c.key in keep]
    by_reason: dict = defaultdict(list)
    for c, why in unatt:
        by_reason[why].append(c)
    sel_chains = {c.chain for c in ds.calls}  # ds.calls is already the filtered selection
    attribution = {
        "unattributed_calls": len(unatt),
        "unattributed_tokens": categories([c for c, _ in unatt]),
        "unattributed_by_reason": {k: {"calls": len(v), **categories(v)} for k, v in by_reason.items()},
        "agent_runs_by_method": dict(Counter(how.split(" (")[0] for ch, (_, how) in att.owners.items()
                                             if ch in sel_chains)),
        "agent_runs_by_method_whole_corpus": dict(Counter(how.split(" (")[0] for _, how in att.owners.values())),
        "main_calls_by_method_whole_corpus": att.main_methods,
        "note": ("A main-thread call belongs to the human prompt its parentUuid chain leads to (else the latest "
                 "prompt before it). A subagent or workflow run belongs as a whole to the prompt whose turn "
                 "launched it, through any agents that launched it. Unlinked runs stay unattributed. "
                 "agent_runs_by_method counts runs with at least one selected call."),
    }

    for r in rows:
        r["label_status"] = _label_status(r, label_status)
        r["unknown"] = _unknowns(r)  # which of class, scope, model and effort are unknown
    confident = [r for r in rows if r["confidence"] >= min_confidence]
    by_cs: dict = defaultdict(Counter)
    tok_by: dict = defaultdict(int)
    for r in confident:
        k = (r["class"], r["size"], r["size_source"].split()[0])
        by_cs[k][r["verdict"]] += 1
        tok_by[(*k, r["verdict"])] += r["uncached_tokens"]
    summary = []
    for cls in [*POLICY, UNKNOWN_CLASS]:  # a confident "unknown" answer is counted too, never dropped
        for size in [*SIZES, UNKNOWN_SCOPE]:
            for src in sorted({k[2] for k in by_cs if k[:2] == (cls, size)}):
                cnt = by_cs.get((cls, size, src))
                if not cnt:
                    continue
                if cls == UNKNOWN_CLASS:
                    applied = "none: class unknown, so model fit is unassessed"
                elif size in SIZES:
                    applied = dict(zip(("min_tier", "min_effort", "max_tier", "max_effort"),
                                       policy_for(cls, size, relax_only=src == "footprint")))
                else:
                    applied = "policy for every size; verdict kept only where they agree"
                summary.append({
                    "class": cls, "size": size, "size_source": src,
                    "policy_applied": applied,
                    "tasks": sum(cnt.values()),
                    "verdicts": dict(cnt),
                    "uncached_tokens_by_verdict": {v: tok_by[(cls, size, src, v)] for v in cnt},
                })
    size_sources = Counter(r["size_source"].split()[0] for r in rows)
    over = [r for r in confident if r["verdict"] == "over-provisioned"]
    under = [r for r in confident if r["verdict"] in ("under-provisioned", "mismatched")]
    right = [r for r in confident if r["verdict"] == "right-sized"]
    partial = [r for r in confident if r["verdict"].startswith(("right-sized (", "unassessed", "undetermined",
                                                                   "awaiting"))]
    hi_value = [r for r in confident if r["class"] in ("architecture", "analysis", "debugging")]
    sources = Counter(r["source"] for r in rows)

    def share(rs: list[dict]) -> str:
        # Two views: all tokens (cache reads dominate) and tokens excluding cache reads.
        a, b = sum(r["tokens"] for r in rs), sum(r["tokens"] for r in rows) or 1
        c, d = sum(r["uncached_tokens"] for r in rs), sum(r["uncached_tokens"] for r in rows) or 1
        return f"{a / b:.0%} of task tokens, {c / d:.0%} excluding cache reads"

    return {
        "id": "task_fit",
        "title": "Model and effort fit by task type",
        "finding": (f"{len(rows)} tasks ({dict(sources)}), {len(confident)} with confidence >= {min_confidence}. "
                    f"Size from request scope for {size_sources.get('request', 0)}, from footprint for "
                    f"{size_sources.get('footprint', 0)}. "
                    f"Right-sized: {len(right)} tasks ({share(right)}). Right-sized on partial evidence or "
                    f"undetermined (effort, model or scope unknown): {len(partial)} tasks ({share(partial)}). Over-provisioned: {len(over)} tasks "
                    f"({share(over)}). Under-provisioned: {len(under)} tasks ({share(under)}). "
                    f"Architecture/analysis/debugging: {share(hi_value)}, expected to be the heavy part."),
        "recommendation": ("Over-provisioned chores and lookups are the target, not the analysis work. A model or "
                           "top-level effort switch mid-session can invalidate the cached prefix, so prefer a "
                           "separate short session for chores on a cheaper model/effort, or a subagent with `model:` "
                           "set. For under-provisioned analysis or architecture tasks, the cheaper setting may be "
                           "costing quality; check those. Verdicts encode the floors and ceilings in POLICY; transcripts "
                           "cannot show whether a cheaper setting would have produced the same result."),
        "metric_tokens": sum(r["uncached_tokens"] for r in over),
        "evidence": {
            "policy_note": "Edit POLICY in ccmonitor/classify.py to change floors/ceilings per class and size.",
            "size_note": ("size_source 'request' = scope Haiku judged from the prompt; 'footprint' = calls/edits, "
                          "which depend on effort in both directions, so a footprint size only loosens the "
                          "medium policy and never adds a flag."),
            "by_class_and_size": summary,
            "by_class_and_size_accounting": {
                "confident_rows": len(confident), "rows_in_groups": sum(g["tasks"] for g in summary),
                "confident_unknown_class": sum(1 for r in confident if r["class"] == UNKNOWN_CLASS),
                "label_status": dict(Counter(r["label_status"].split(":")[0] for r in rows)),
                "note": "every confident row is in exactly one group; unknown-class rows form their own groups"},
            "over_provisioned_top": sorted(over, key=lambda r: -r["uncached_tokens"])[:20],
            "under_provisioned": sorted(under, key=lambda r: -r["uncached_tokens"])[:20],
            "partial_evidence_count": len(partial),
            "attribution": attribution,
        },
        "tasks": rows,
    }


def _p(a: int, b: int) -> str:
    return f"{a:,} tokens ({a / b:.0%})" if b else f"{a:,} tokens"
