"""Aggregates and spend-pattern detection over parsed transcripts, in tokens.

Every finding states the token counts it rests on. Dollar figures are a later
phase: pass a PriceBook to also get ``usd`` fields, otherwise none are emitted.

Token types are reported separately because they are not equivalent: cache
reads are billed at a small fraction of input, cache writes at 1.25x (5m TTL)
or 2x (1h TTL) input, output at several times input. ``total`` adds them all
and so is a volume measure, not a cost measure.
"""

from __future__ import annotations

import bisect
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .parse import Call, Dataset, project_matches
from .pricing import PriceBook

CHARS_PER_TOKEN = 4  # estimate for tool-result text; transcripts don't store their token count
REBUILD_MIN_TOKENS = 20_000  # cache write this large with little read = prefix rebuilt
BIG_RESULT_TOKENS = 10_000
CONTEXT_BUCKETS = [(0, 50_000), (50_000, 100_000), (100_000, 200_000), (200_000, 500_000), (500_000, None)]
TTL_5M = timedelta(minutes=5)
TTL_1H = timedelta(hours=1)
GAP_AFTER_5M = "5–60 min gap after a 5m-only write"
TOP_TIER = ("opus", "fable", "mythos")


def _pct(a: float, b: float) -> str:
    return f"{a / b:.0%}" if b else "n/a"


def _bucket_label(lo: int, hi: int | None) -> str:
    return f"{lo // 1000}k+" if hi is None else f"{lo // 1000}-{hi // 1000}k"


def _mcp_server(tool: str) -> str | None:
    if tool.startswith("mcp__"):
        parts = tool.split("__")
        return parts[1] if len(parts) > 2 else None
    return None


def tokens_of(c: Call) -> dict:
    u = c.usage
    return {"input": u.input, "cache_write_5m": u.cache_write_5m, "cache_write_1h": u.cache_write_1h,
            "cache_read": u.cache_read, "output": u.output, "thinking": c.thinking_tokens}


def rebuild_bound(prev: Call | None, call: Call) -> int | None:
    """Maximum possible overlap on a large write. None means no comparable candidate."""
    writes = call.usage.cache_write
    if prev is None or writes < REBUILD_MIN_TOKENS or call.usage.cache_read >= writes:
        return None
    return min(writes, prev.usage.cache_read + prev.usage.cache_write)


class Analyzer:
    def __init__(self, ds: Dataset, prices: PriceBook | None = None):
        self.ds = ds
        self.prices = prices
        self.cost: dict[tuple, dict] = {}
        self.unpriced: dict[str, int] = defaultdict(int)
        if prices:
            for c in ds.calls:
                k = prices.cost(c.model, c.usage, speed=c.speed)
                if k is None:
                    self.unpriced[prices.unpriced_label(c.model, speed=c.speed)] += 1
                self.cost[c.key] = k or {}
        self.chains: dict[str, list[Call]] = defaultdict(list)
        self.previous: dict[tuple, Call] = {}
        for c in ds.calls:
            # A sidechain record in a main transcript lacks its own thread identity.
            # Keep its usage, but never compare it to another worker or a main call.
            if c.is_subagent and c.chain not in ds.agents:
                continue
            chain = self.chains[c.chain]
            prev = chain[-1] if chain else ds.prior.get(c.chain)
            if prev is not None:
                self.previous[c.key] = prev
            chain.append(c)
        self.compacts: dict[str, list[datetime]] = defaultdict(list)
        for e in [*ds.events, *ds.context_events]:  # context_events: edge comparisons only
            if e.kind == "compact" and (not e.is_sidechain or e.chain in ds.agents):
                self.compacts[e.chain].append(e.ts)
        for v in self.compacts.values():
            v.sort()

    # ---------- helpers ----------
    def _sum(self, calls: list[Call]) -> dict:
        t = defaultdict(int)
        for c in calls:
            for k, v in tokens_of(c).items():
                t[k] += v
        t["cache_write"] = t["cache_write_5m"] + t["cache_write_1h"]
        prompt = t["input"] + t["cache_write"] + t["cache_read"]
        t["total"] = prompt + t["output"]
        t["uncached"] = t["input"] + t["cache_write"] + t["output"]  # everything except cache reads
        out = {
            "calls": len(calls),
            "tokens": dict(t),
            "cache_hit_rate": round(t["cache_read"] / prompt, 4) if prompt else None,
            "avg_context": prompt // len(calls) if calls else 0,
        }
        if self.prices:
            usd = defaultdict(float)
            for c in calls:
                for k, v in self.cost[c.key].items():
                    usd[k] += v
            out["usd"] = {k: round(v, 4) for k, v in usd.items()}
        return out

    def _group(self, keyfn, calls=None, top: int | None = None) -> list[dict]:
        g: dict = defaultdict(list)
        for c in calls if calls is not None else self.ds.calls:
            g[keyfn(c)].append(c)
        rows = [{"key": k, **self._sum(v)} for k, v in g.items()]
        rows.sort(key=lambda r: -r["tokens"]["uncached"])  # cache reads would dominate any other ordering
        return rows[:top] if top else rows

    # ---------- aggregates ----------
    def aggregates(self) -> dict:
        calls = self.ds.calls
        sessions = self._group(lambda c: c.session_id, top=25)
        meta = {}
        for c in calls:
            m = meta.setdefault(c.session_id, {"project": c.project, "start": c.ts, "end": c.ts, "models": set()})
            m["end"] = max(m["end"], c.ts)
            m["models"].add(c.model.canonical)
        prompts = defaultdict(int)
        for e in self.ds.events:
            if e.kind == "prompt":
                prompts[e.session_id] += 1
        for s in sessions:
            m = meta[s["key"]]
            s.update(project=m["project"], start=m["start"].isoformat(), end=m["end"].isoformat(),
                     models=sorted(m["models"]), human_prompts=prompts.get(s["key"], 0))

        def bucket(c: Call) -> str:
            for lo, hi in CONTEXT_BUCKETS:
                if c.usage.context >= lo and (hi is None or c.usage.context < hi):
                    return _bucket_label(lo, hi)
            return "?"

        order = {_bucket_label(lo, hi): i for i, (lo, hi) in enumerate(CONTEXT_BUCKETS)}
        by_ctx = sorted(self._group(bucket), key=lambda r: order.get(r["key"], 99))

        def daily(tz):
            return sorted(self._group(lambda c: c.ts.astimezone(tz).date().isoformat()), key=lambda r: r["key"])

        out = {
            "totals": self._sum(calls),
            "range": {"first": calls[0].ts.isoformat(), "last": calls[-1].ts.isoformat()} if calls else None,
            "by_day": daily(None),  # Preserve the host-local series for existing readers.
            "by_day_utc": daily(timezone.utc),
            "by_model": self._group(lambda c: c.model.canonical),
            "by_model_endpoint": self._group(lambda c: f"{c.model.canonical} ({c.model.endpoint})"),
            "by_project": self._group(lambda c: c.project),
            "by_effort": self._group(lambda c: c.effort or "unset"),
            "by_thread": self._group(lambda c: f"subagent:{c.agent_type}" if c.is_subagent else "main"),
            "by_context_size": by_ctx,
            "top_sessions": sessions,
        }
        if self.prices:
            out["unpriced_models"] = dict(self.unpriced)
        return out

    # ---------- findings ----------
    def cache_rebuilds(self) -> dict:
        """Large cache writes that could overlap a previous cached prefix."""
        causes: dict[str, dict] = defaultdict(lambda: {"count": 0, "cache_write_tokens": 0, "possibly_reusable_tokens": 0})
        examples = []
        for chain, cs in self.chains.items():
            comp = self.compacts.get(chain, [])
            for c in cs:
                prev = self.previous.get(c.key)
                if prev is None:
                    continue
                cw = c.usage.cache_write
                reusable = rebuild_bound(prev, c)
                if reusable is None:
                    continue
                gap = c.ts - prev.ts
                i = bisect.bisect_right(comp, prev.ts)
                if i < len(comp) and comp[i] <= c.ts:
                    cause = "compaction"
                elif c.model.canonical != prev.model.canonical:
                    cause = "model switch"
                elif c.effort and prev.effort and c.effort != prev.effort:
                    cause = "effort change (coincident)"
                elif gap > TTL_1H:
                    cause = "response gap over 1h"
                elif gap > TTL_5M:
                    if not prev.usage.cache_write:
                        cause = "5–60 min gap after no write"
                    elif prev.unknown_write_tokens == prev.usage.cache_write:
                        cause = "5–60 min gap after a write of unknown duration"
                    elif prev.unknown_write_tokens:
                        cause = "5–60 min gap after a write with partly known durations"
                    elif prev.usage.cache_write_1h:
                        cause = "5–60 min gap after a write including 1h tokens"
                    else:
                        cause = GAP_AFTER_5M
                else:
                    cause = "other"
                d = causes[cause]
                d["count"] += 1
                d["cache_write_tokens"] += cw
                d["possibly_reusable_tokens"] += reusable
                examples.append({"ts": c.ts.isoformat(), "session": c.session_id, "project": c.project,
                                 "cause": cause, "gap_min": round(gap.total_seconds() / 60, 1),
                                 "cache_write_tokens": cw, "possibly_reusable_tokens": reusable,
                                 "model": c.model.canonical, "effort": c.effort, "prev_effort": prev.effort})
        examples.sort(key=lambda e: -e["possibly_reusable_tokens"])
        n = sum(d["count"] for d in causes.values())
        reusable = sum(d["possibly_reusable_tokens"] for d in causes.values())
        all_cw = sum(c.usage.cache_write for c in self.ds.calls)
        return {
            "id": "cache_rebuilds",
            "title": "Possible cache rebuilds",
            "finding": (f"{n} calls wrote >= {REBUILD_MIN_TOKENS:,} cache tokens while reading less than they wrote. "
                        f"Up to {reusable:,} of those written tokens ({_pct(reusable, all_cw)} of all cache-write "
                        f"tokens) may repeat a prefix the previous call already had cached."),
            "recommendation": ("Review the largest writes alongside compactions, model or effort changes and gaps "
                               "between responses. These observations cannot establish why a write occurred, "
                               "whether a prefix expired or how much could be saved."),
            "metric_tokens": reusable,
            "evidence": {"by_cause": dict(sorted(causes.items(), key=lambda kv: -kv[1]["possibly_reusable_tokens"])),
                         "largest": examples[:15],
                         "note": ("Each call gets the first matching observation in order of compaction, model, "
                                  "effort and gap. Response gaps include generation time. The overlap upper bound "
                                  "is the smaller of this write and the previous call's cache reads plus writes. "
                                  "Token counts cannot identify the reused prefix.")},
        }

    def context_growth(self) -> dict:
        calls = self.ds.calls
        total = sum(c.usage.context for c in calls) or 1
        big = [c for c in calls if c.usage.context >= 200_000]
        big_tok = sum(c.usage.context for c in big)
        unc = lambda cs: sum(c.usage.input + c.usage.cache_write for c in cs)
        auto = [e for e in self.ds.events if e.kind == "compact" and e.detail.get("trigger") == "auto"]
        peaks = []
        for chain, cs in self.chains.items():
            if cs and not cs[0].is_subagent:
                p = max(cs, key=lambda c: c.usage.context)
                peaks.append({"session": p.session_id, "project": p.project, "peak_context": p.usage.context,
                              "calls": len(cs), "prompt_tokens": sum(c.usage.context for c in cs)})
        peaks.sort(key=lambda r: -r["peak_context"])
        return {
            "id": "context_growth",
            "title": "Large-context calls",
            "finding": (f"{len(big):,} of {len(calls):,} calls ({_pct(len(big), len(calls))}) ran with >= 200k tokens "
                        f"of context; they carry {_pct(big_tok, total)} of all prompt tokens "
                        f"({_pct(unc(big), unc(calls))} of prompt tokens excluding cache reads). "
                        f"{len(auto)} auto-compactions fired."),
            "recommendation": ("Every call re-sends the whole context, so prompt tokens per call grow with session length. "
                               "Start a new session (/clear) for unrelated tasks, /compact at natural breakpoints "
                               "instead of waiting for auto-compaction, and delegate wide searches to subagents so "
                               "their reading never enters the main context."),
            "metric_tokens": big_tok,
            "evidence": {"auto_compactions": [{"ts": e.ts.isoformat(), "pre_tokens": e.detail.get("preTokens"),
                                               "post_tokens": e.detail.get("postTokens")} for e in auto][:20],
                         "largest_sessions": peaks[:15]},
        }

    def startup_overhead(self) -> dict:
        """Prompt size on the first call of each main session (system prompt, tools, CLAUDE.md, MCP)."""
        by_project: dict[str, list[int]] = defaultdict(list)
        baseline = 0
        for chain, cs in self.chains.items():
            if not cs or cs[0].is_subagent or chain in self.ds.prior:
                continue  # subagent, or session started before a --since window
            base = cs[0].usage.context
            by_project[cs[0].project].append(base)
            baseline += sum(min(base, c.usage.context) for c in cs)
        allv = [v for vs in by_project.values() for v in vs]
        rows = sorted(({"project": p, "sessions": len(v), "median_first_call_tokens": int(statistics.median(v))}
                       for p, v in by_project.items()), key=lambda r: -r["median_first_call_tokens"])
        med = int(statistics.median(allv)) if allv else 0
        total_prompt = sum(c.usage.context for c in self.ds.calls if not c.is_subagent)
        finding = ("No main-thread session starts in this selection. Baseline unavailable." if not allv else
                   f"Median first-call prompt is {med:,} tokens across {len(allv)} sessions. "
                   f"Capping each prompt at its session’s first prompt size gives a baseline estimate of "
                   f"{baseline:,} tokens ({_pct(baseline, total_prompt)} of main-thread prompt tokens). "
                   "Counters cannot identify repeated content or its cache-read share.")
        return {
            "id": "startup_overhead",
            "title": "Per-session baseline context",
            "finding": finding,
            "recommendation": ("Inspect /context in a fresh session to check the contribution of tools, instructions "
                               "and other startup context before changing settings."),
            "metric_tokens": baseline,
            "evidence": {"by_project": rows[:20],
                         "note": ("First-call size includes the initial request. This proxy includes the first call "
                                  "and overlaps context_growth and tool_results. Do not sum these estimates.")},
        }

    def tool_results(self) -> dict:
        """Tool outputs and how many times they were re-sent afterwards."""
        idx = {ch: [c.ts for c in cs] for ch, cs in self.chains.items()}
        per_tool: dict[str, dict] = defaultdict(lambda: {"results": 0, "est_tokens": 0, "carried_tokens": 0, "errors": 0})
        big = []
        for r in self.ds.tool_results:
            toks = r.chars // CHARS_PER_TOKEN
            ts = [] if r.is_sidechain and r.chain not in self.ds.agents else idx.get(r.chain, [])
            i = bisect.bisect_right(ts, r.ts)
            comp = self.compacts.get(r.chain, [])
            j = bisect.bisect_right(comp, r.ts)
            stop = comp[j] if j < len(comp) else None
            later = [t for t in ts[i:] if stop is None or t <= stop]
            carried = toks * len(later)
            d = per_tool[r.tool]
            d["results"] += 1
            d["est_tokens"] += toks
            d["carried_tokens"] += carried
            d["errors"] += r.is_error
            if toks >= BIG_RESULT_TOKENS:
                big.append({"ts": r.ts.isoformat(), "tool": r.tool, "project": r.project, "session": r.session_id,
                            "est_tokens": toks, "later_calls_carrying_it": len(later), "carried_tokens": carried})
        rows = sorted(({"tool": k, **v, "avg_tokens": v["est_tokens"] // max(v["results"], 1)}
                       for k, v in per_tool.items()), key=lambda r: -r["carried_tokens"])
        servers: dict[str, dict] = defaultdict(lambda: {"results": 0, "est_tokens": 0, "carried_tokens": 0})
        for r in rows:
            s = _mcp_server(r["tool"])
            if s:
                for k in ("results", "est_tokens", "carried_tokens"):
                    servers[s][k] += r[k]
        big.sort(key=lambda b: -b["carried_tokens"])
        big_carried = sum(b["carried_tokens"] for b in big)
        top = rows[0] if rows else {"tool": "-", "carried_tokens": 0}
        return {
            "id": "tool_results",
            "title": "Tool output carried in context",
            "finding": (f"{len(big)} tool results were >= {BIG_RESULT_TOKENS:,} tokens (est.). "
                        f"Estimated carry on later calls: {big_carried:,} tokens. Largest carrier overall: {top['tool']} "
                        f"({top['carried_tokens']:,} tokens)."),
            "recommendation": ("Read files with offset/limit or grep first instead of whole-file reads; pipe noisy "
                               "commands through head/tail/grep; ask subagents for summaries; avoid dumping logs, "
                               "lockfiles, or minified/generated files into the session."),
            "metric_tokens": sum(r["carried_tokens"] for r in rows),
            "evidence": {"by_tool": rows[:25],
                         "by_mcp_server": dict(sorted(servers.items(), key=lambda kv: -kv[1]["carried_tokens"])),
                         "largest_results": big[:20],
                         "note": (f"Token counts estimated as characters / {CHARS_PER_TOKEN}; images as ~1.6k tokens. "
                                  "carried_tokens = size x later calls until the next compaction.")},
        }

    def subagent_models(self) -> dict:
        subs = [c for c in self.ds.calls if c.is_subagent]
        rows = self._group(lambda c: f"{c.agent_type} on {c.model.canonical}", subs)
        top = [c for c in subs if any(k in c.model.canonical for k in TOP_TIER)]
        tok = lambda cs: sum(c.usage.context + c.usage.output for c in cs)
        unc = lambda cs: sum(c.usage.input + c.usage.cache_write + c.usage.output for c in cs)
        return {
            "id": "subagent_models",
            "title": "Subagent model choice",
            "finding": (f"Subagents made {len(subs):,} calls ({tok(subs):,} tokens); {_pct(tok(top), tok(subs))} "
                        f"of those tokens ran on a top-tier model ({_pct(unc(top), unc(subs))} excluding cache reads)."),
            "recommendation": ("Search/explore/summarise subagents rarely need the top model. Set `model:` in custom "
                               "agent definitions (.claude/agents/*.md) or CLAUDE_CODE_SUBAGENT_MODEL, and keep the "
                               "strong model for the main thread."),
            "metric_tokens": tok(top),
            "evidence": {"by_agent_and_model": rows},
        }

    def effort(self) -> dict:
        rows = self._group(lambda c: c.effort or "unset")
        for r in rows:
            t = r["tokens"]
            r["avg_output_per_call"] = t["output"] // max(r["calls"], 1)
            r["thinking_share_of_output"] = round(t["thinking"] / t["output"], 3) if t["output"] else None
        hi = [r for r in rows if r["key"] in ("xhigh", "max")]
        hi_out = sum(r["tokens"]["output"] for r in hi)
        all_out = sum(r["tokens"]["output"] for r in rows)
        return {
            "id": "effort",
            "title": "Effort level",
            "finding": (f"xhigh/max effort produced {hi_out:,} output tokens ({_pct(hi_out, all_out)} of all output) "
                        f"over {sum(r['calls'] for r in hi):,} calls."),
            "recommendation": ("Compare avg_output_per_call across similar tasks at each level. See task_fit "
                               "for task types and cache_rebuilds for large writes near effort changes."),
            "metric_tokens": hi_out,
            "evidence": {"by_effort": rows},
        }

    def cache_ttl(self, rebuilds: dict) -> dict:
        unknown = sum(c.unknown_write_tokens for c in self.ds.calls)
        tok1h = sum(c.usage.cache_write_1h for c in self.ds.calls)
        tok5m = sum(c.usage.cache_write_5m for c in self.ds.calls) - unknown
        gap5 = rebuilds["evidence"]["by_cause"].get(GAP_AFTER_5M, {})
        assumption = (" Cost estimates use the 5m rate for tokens without a reported duration." if unknown else "")
        held = held_tok = 0
        for c in self.ds.calls:
            prev = self.previous.get(c.key)
            if (prev and prev.usage.cache_write_1h and TTL_5M < c.ts - prev.ts <= TTL_1H
                    and c.usage.cache_read >= REBUILD_MIN_TOKENS):
                held += 1
                held_tok += c.usage.cache_read
        return {
            "id": "cache_ttl",
            "title": "Cache TTL mix",
            "finding": (f"Cache writes included {tok1h:,} tokens at 1h, {tok5m:,} at 5m and {unknown:,} with "
                        f"unknown duration.{assumption} After 5–60 minute response gaps following a 1h write, "
                        f"{held:,} calls read at least {REBUILD_MIN_TOKENS:,} cached tokens ({held_tok:,} total). "
                        f"For large writes grouped under a similar gap after a 5m-only write, possible overlap "
                        f"was at most {gap5.get('possibly_reusable_tokens', 0):,} tokens."),
            "recommendation": ("Review large reads and writes across gaps before changing cache duration. "
                               "The previous write cannot identify which prefix was read or whether a different "
                               "duration would have changed the cost."),
            "metric_tokens": held_tok,
            "evidence": {"cache_write_1h_tokens": tok1h, "cache_write_5m_tokens": tok5m,
                         "cache_write_unknown_tokens": unknown,
                         "reads_after_5_60min_gap_following_1h_write": {"calls": held, "cache_read_tokens": held_tok}},
        }

    def reliability(self) -> dict:
        errs = sum(1 for e in self.ds.events if e.kind == "api_error")
        trunc = [c for c in self.ds.calls if c.stop_reason == "max_tokens"]
        return {
            "id": "reliability",
            "title": "Errors and truncated responses",
            "finding": f"{errs} API errors logged; {len(trunc)} responses stopped at max_tokens.",
            "recommendation": ("Retries after errors re-send the full context. Repeated throttling on Bedrock points at "
                               "account quotas (tokens/min) rather than anything in the session."),
            "metric_tokens": None,
            "evidence": {"api_errors": errs, "max_tokens_stops": len(trunc)},
        }

    def findings(self) -> list[dict]:
        rb = self.cache_rebuilds()
        return [rb, self.context_growth(), self.tool_results(), self.startup_overhead(),
                self.subagent_models(), self.effort(), self.cache_ttl(rb), self.reliability()]


def filter_dataset(ds: Dataset, since: datetime | None, until: datetime | None,
                   project: str | None, entrypoint: str | None) -> Dataset:
    """Keep calls and events in the window/project.

    Counts (prompts, compactions, errors, tool results) cover the window only. What a
    retained call needs to be interpreted is kept apart, not counted: ``full`` is the
    unfiltered dataset, from which task identity, ownership and full-task footprint are
    built; ``prior`` is the last call before the window in each chain; and
    ``context_events`` are earlier compactions in retained chains, for edge comparisons.
    """
    def keep_ts(ts):
        return (since is None or ts >= since) and (until is None or ts < until)

    def keep_proj(cwd):
        # each record's own cwd: a session can move between directories, and a record with
        # no cwd is uncertain, so it is left out (never charged to, or quoted under, a project)
        return project_matches(project, cwd)

    calls = [c for c in ds.calls if keep_ts(c.ts) and keep_proj(c.cwd)
             and (entrypoint is None or c.entrypoint == entrypoint)]
    chains = {c.chain for c in calls}
    sessions = {c.session_id for c in calls}
    kept = {c.key for c in calls}
    first: dict[str, datetime] = {}
    for c in calls:
        first.setdefault(c.chain, c.ts)
    prior = {}
    for c in ds.calls:  # sorted by time
        if c.is_subagent and c.chain not in ds.agents:
            continue
        if c.chain in first and c.key not in kept and c.ts < first[c.chain] and keep_proj(c.cwd):
            prior[c.chain] = c
    return Dataset(
        calls=calls,
        tool_results=[r for r in ds.tool_results if r.chain in chains and keep_ts(r.ts) and keep_proj(r.cwd)],
        # every event, not only prompts: errors and compaction metadata carry their own cwd
        events=[e for e in ds.events if e.chain in chains and keep_ts(e.ts) and keep_proj(e.cwd)],
        files_read=ds.files_read,
        bad_lines=ds.bad_lines,
        prior=prior,
        agents=ds.agents, links=ds.links, launches=ds.launches, launch_results=ds.launch_results,
        full=ds.full if ds.full is not None else ds, project=project,
        context_events=[e for e in ds.events if e.kind == "compact" and e.chain in chains and not keep_ts(e.ts)
                        and keep_proj(e.cwd)],
    )
