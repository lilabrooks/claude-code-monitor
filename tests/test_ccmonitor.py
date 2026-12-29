import csv
import json
import os
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ccmonitor import llm_classify
from ccmonitor.analyze import Analyzer, filter_dataset
from ccmonitor.classify import CATEGORIES, attribute, categories, fit_report, policy_for, task_id, verdict
from ccmonitor.parse import load
from ccmonitor.pricing import ModelId, PriceBook, Usage, normalize_model

PRICES = PriceBook()


def _asst(ts, mid, model, *, inp=1, cw5=0, cw1=0, cr=0, out=10, content=None, effort="high", sid="s1"):
    return {
        "type": "assistant", "timestamp": ts, "sessionId": sid, "cwd": "/work/repo", "requestId": "r-" + mid,
        "effort": effort, "entrypoint": "cli",
        "message": {"id": mid, "model": model, "stop_reason": "end_turn", "content": content or [],
                    "usage": {"input_tokens": inp, "cache_creation_input_tokens": cw5 + cw1,
                              "cache_read_input_tokens": cr, "output_tokens": out,
                              "cache_creation": {"ephemeral_5m_input_tokens": cw5, "ephemeral_1h_input_tokens": cw1}}},
    }


def _user(ts, text, sid="s1"):
    return {"type": "user", "timestamp": ts, "sessionId": sid, "cwd": "/work/repo",
            "message": {"role": "user", "content": text}}


def _tool_result(ts, tool_id, body, sid="s1"):
    return {"type": "user", "timestamp": ts, "sessionId": sid, "cwd": "/work/repo", "toolUseResult": {},
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": body}]}}


def _ids(rec, uuid, parent=None, pid=None):
    """Add the record links Claude Code writes: uuid, parentUuid, promptId."""
    return {**rec, "uuid": uuid, "parentUuid": parent, **({"promptId": pid} if pid else {})}


def _launch(tool_id, name="Agent"):
    return [{"type": "tool_use", "id": tool_id, "name": name, "input": {"prompt": "x"}}]


_KEEP = []  # hold TemporaryDirectory objects until the process exits


class Fixture:
    def __init__(self, main_lines, sub_lines=None, workflow_lines=None, extra_main=None, sub_meta=None,
                 more_subs=None):
        self.tmp = tempfile.TemporaryDirectory()
        _KEEP.append(self.tmp)
        root = Path(self.tmp.name)
        proj = root / "-work-repo"
        proj.mkdir()
        (proj / "s1.jsonl").write_text("\n".join(json.dumps(x) for x in main_lines) + "\n")
        if sub_lines:
            sd = proj / "s1" / "subagents"
            sd.mkdir(parents=True)
            (sd / "agent-a1.jsonl").write_text("\n".join(json.dumps(x) for x in sub_lines) + "\n")
            (sd / "agent-a1.meta.json").write_text(json.dumps({"agentType": "Explore", **(sub_meta or {})}))
        for name, (lines, meta) in (more_subs or {}).items():
            sd = proj / "s1" / "subagents"
            sd.mkdir(parents=True, exist_ok=True)
            (sd / f"agent-{name}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
            (sd / f"agent-{name}.meta.json").write_text(json.dumps({"agentType": "Explore", **meta}))
        if workflow_lines:
            wd = proj / "s1" / "subagents" / "workflows" / "wf1"
            wd.mkdir(parents=True)
            (wd / "agent-w1.jsonl").write_text("\n".join(json.dumps(x) for x in workflow_lines) + "\n")
            (wd / "agent-w1.meta.json").write_text(json.dumps({"agentType": "workflow-subagent"}))
        if extra_main:
            (proj / "s1-part2.jsonl").write_text("\n".join(json.dumps(x) for x in extra_main) + "\n")
        self.root = root


class PricingTests(unittest.TestCase):
    def test_sonnet_56_ids_and_all_standard_rates(self):
        model = "claude-sonnet-5-6"
        costs = {"input": 2, "output": 10, "cache_write_5m": 2.5, "cache_write_1h": 4, "cache_read": .1}
        usage = Usage(**{k: 1_000_000 for k in costs})
        for raw, endpoint in [
                (model, "none"), (model + "-20261215", "none"), (model + "[1m]", "none"),
                (model + "@20261215", "none"), ("global.anthropic." + model, "global"),
                ("us.anthropic." + model + "-20261215-v1:0", "regional"),
                ("arn:aws:bedrock:us-east-1:123:inference-profile/eu.anthropic." + model, "regional")]:
            with self.subTest(raw=raw):
                mid = normalize_model(raw)
                self.assertEqual((mid.canonical, mid.endpoint), (model, endpoint))
                parts = PRICES.cost(mid, usage)
                for category, expected in costs.items():
                    self.assertAlmostEqual(parts[category], expected * (1.1 if endpoint == "regional" else 1))
        self.assertAlmostEqual(PRICES.cost(normalize_model(model), Usage(input=125_000))["total"], .25)

    def test_bedrock_premium_is_conditional_and_saved_or_negotiated_rates_win(self):
        usage = Usage(input=1_000_000)
        bundled = PriceBook(PRICES.table())
        self.assertAlmostEqual(bundled.cost(ModelId("", "claude-opus-4-5", "regional"), usage)["total"], 5.5)
        self.assertAlmostEqual(bundled.cost(normalize_model("global.anthropic.claude-opus-4-1"), usage)["total"], 15)
        for raw, reason in [
                ("us.anthropic.claude-opus-4-1", "regional"),
                ("us-gov.anthropic.claude-opus-5-6", "GovCloud"),
                ("arn:aws-us-gov:bedrock:us-gov-west-1::foundation-model/anthropic.claude-opus-5-6", "GovCloud"),
                ("arn:aws-us-gov:bedrock:us-gov-west-1:123:inference-profile/us.anthropic.claude-opus-5-6", "GovCloud")]:
            with self.subTest(raw=raw):
                mid = normalize_model(raw)
                self.assertIsNone(bundled.cost(mid, usage))
                self.assertIn(reason, bundled.unpriced_label(mid))
                for endpoint_rates in ({"regional": 1.1}, {**bundled.endpoint_mult, "regional": .75}):
                    rates = PriceBook({**bundled.table(), "endpoint_multiplier": endpoint_rates})
                    self.assertAlmostEqual(rates.cost(mid, usage)["total"],
                                           rates.models[mid.canonical]["input"] * endpoint_rates["regional"])

    def test_bedrock_ids_normalise(self):
        cases = {
            "us.anthropic.claude-sonnet-4-5-20250929-v1:0": ("claude-sonnet-4-5", "regional"),
            "global.anthropic.claude-fable-5-2": ("claude-fable-5-2", "global"),
            "anthropic.claude-opus-5-5": ("claude-opus-5-5", "none"),
            "claude-opus-5-5[1m]": ("claude-opus-5-5", "none"),
            "claude-opus-4-5@20251101": ("claude-opus-4-5", "none"),
            "arn:aws:bedrock:us-east-1:123:inference-profile/eu.anthropic.claude-haiku-4-5-20251001-v1:0":
                ("claude-haiku-4-5", "regional"),
        }
        for raw, (canon, ep) in cases.items():
            m = normalize_model(raw)
            self.assertEqual((m.canonical, m.endpoint), (canon, ep), raw)

    def test_cost_uses_per_model_cache_read_and_ttl_multipliers(self):
        usage = Usage(input=1_000_000, cache_write_5m=1_000_000, cache_write_1h=1_000_000,
                      cache_read=1_000_000, output=1_000_000)
        for model in ("claude-opus-5-5", "claude-opus-5-6"):
            with self.subTest(model=model):
                c = PRICES.cost(normalize_model(model), usage)
                self.assertIsNotNone(c)
                self.assertAlmostEqual(c["input"], 4.0)
                self.assertAlmostEqual(c["cache_write_5m"], 5.0)   # 1.25x
                self.assertAlmostEqual(c["cache_write_1h"], 8.0)   # 2x
                self.assertAlmostEqual(c["cache_read"], 0.20)      # model-specific, not 0.1x
                self.assertAlmostEqual(c["output"], 20.0)
                self.assertAlmostEqual(c["total"], 37.20)

    def test_haiku_long_context_tier(self):
        small = PRICES.cost(normalize_model("claude-haiku-5-5"), Usage(input=50_000))
        big = PRICES.cost(normalize_model("claude-haiku-5-5"), Usage(input=150_000))
        self.assertAlmostEqual(small["input"], 50_000 * 0.10 / 1e6)
        self.assertAlmostEqual(big["input"], 150_000 * 0.50 / 1e6)

    def test_unknown_model_is_unpriced(self):
        self.assertIsNone(PRICES.cost(normalize_model("some-other-model"), Usage(input=10)))


class ParseTests(unittest.TestCase):
    def test_explicit_fast_speed_survives_split_responses_and_is_unpriced(self):
        model = "claude-opus-5-6"
        lines = [_asst("2026-12-01T10:00:01Z", "a", model, out=1),
                 _asst("2026-12-01T10:00:01Z", "a", model, out=20),
                 _asst("2026-12-01T10:00:02Z", "b", model, inp=125_000, out=0),
                 _asst("2026-12-01T10:00:03Z", "c", model, inp=125_000, out=0)]
        lines[0]["message"]["usage"]["speed"] = "fast"
        lines[2]["message"]["usage"]["speed"] = "standard"
        ds = load(Fixture(lines).root)
        self.assertEqual([c.speed for c in ds.calls], ["fast", "standard", ""])
        report = Analyzer(ds, PRICES).aggregates()
        self.assertEqual(report["totals"]["usd"]["total"], 1)
        self.assertEqual(report["totals"]["tokens"]["output"], 20)
        self.assertEqual(report["unpriced_models"], {"claude-opus-5-6 (fast rate unavailable)": 1})

    def test_split_response_counted_once_and_tools_merged(self):
        lines = [
            _user("2026-12-01T10:00:00Z", "implement the parser"),
            _asst("2026-12-01T10:00:05Z", "m1", "claude-opus-5-5", cw1=30_000, out=500,
                  content=[{"type": "thinking", "thinking": ""}]),
            _asst("2026-12-01T10:00:05Z", "m1", "claude-opus-5-5", cw1=30_000, out=500,
                  content=[{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "FOO=1 git status"}}]),
            _asst("2026-12-01T10:00:05Z", "m1", "claude-opus-5-5", cw1=30_000, out=500,
                  content=[{"type": "tool_use", "id": "t2", "name": "Read", "input": {}}]),
            _tool_result("2026-12-01T10:00:06Z", "t2", "x" * 80_000),
            _asst("2026-12-01T10:00:09Z", "m2", "<synthetic>", out=0),
        ]
        ds = load(Fixture(lines).root)
        self.assertEqual(len(ds.calls), 1)
        self.assertEqual(sorted(ds.calls[0].tools), ["Bash", "Read"])
        self.assertEqual(ds.calls[0].bash_cmds, ["git"])
        self.assertEqual(ds.tool_results[0].tool, "Read")
        self.assertEqual(ds.tool_results[0].chars, 80_000)

    def test_subagent_files_are_read_with_agent_type(self):
        sub = [_asst("2026-12-01T10:01:00Z", "s1", "claude-opus-5-5", cw5=5_000)]
        ds = load(Fixture([_user("2026-12-01T10:00:00Z", "hi")], sub).root)
        self.assertEqual(len(ds.calls), 1)
        self.assertTrue(ds.calls[0].is_subagent)
        self.assertEqual(ds.calls[0].agent_type, "Explore")


class AnalyzeTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(time, "tzset"), "host timezone cannot be set")
    def test_utc_day_series_preserves_local_day_boundary(self):
        ds = load(Fixture([_asst("2026-01-31T23:59:59Z", "a", "claude-opus-5-5"),
                           _asst("2026-02-01T00:00:00Z", "b", "claude-opus-5-5")]).root)
        self.addCleanup(time.tzset)
        for zone, local_counts in (("UTC0", [1, 1]), ("PST8", [2])):
            with patch.dict(os.environ, TZ=zone):
                time.tzset()
                report = Analyzer(ds, PRICES).aggregates()
                self.assertEqual([r["calls"] for r in report["by_day"]], local_counts)
                self.assertEqual([(r["key"], r["calls"]) for r in report["by_day_utc"]],
                                 [("2026-01-31", 1), ("2026-02-01", 1)])

    def test_baseline_is_a_proxy_even_with_no_cache_reads(self):
        fixture = Fixture([_user("2026-01-01T00:00:00Z", "start"),
                           _asst("2026-01-01T00:00:10Z", "one", "claude-opus-5-5", inp=500),
                           _asst("2026-01-01T00:00:20Z", "two", "claude-opus-5-5", inp=600)])
        self.addCleanup(fixture.tmp.cleanup)
        baseline = Analyzer(load(fixture.root)).startup_overhead()
        self.assertEqual(baseline["metric_tokens"], 1000)
        self.assertIn("cannot identify repeated content", baseline["finding"])
        self.assertNotIn("served as cache reads", baseline["finding"])

    def test_rebuild_causes(self):
        lines = [
            _user("2026-12-01T10:00:00Z", "start"),
            _asst("2026-12-01T10:00:01Z", "a", "claude-opus-5-5", cw5=60_000),
            # 10 min later on the 5m TTL: everything rewritten
            _asst("2026-12-01T10:10:01Z", "b", "claude-opus-5-5", cw5=61_000),
            # healthy turn: reads prefix, writes delta
            _asst("2026-12-01T10:11:01Z", "c", "claude-opus-5-5", cr=61_000, cw5=1_000),
            # model switch rebuilds
            _asst("2026-12-01T10:12:01Z", "d", "claude-sonnet-5-5", cw5=62_000),
            # effort change rebuilds
            _asst("2026-12-01T10:13:01Z", "e", "claude-sonnet-5-5", cw5=62_000, effort="low"),
        ]
        an = Analyzer(load(Fixture(lines).root))
        by = an.cache_rebuilds()["evidence"]["by_cause"]
        self.assertEqual(by["5–60 min gap after a 5m-only write"]["count"], 1)
        self.assertEqual(by["model switch"]["count"], 1)
        self.assertEqual(by["effort change (coincident)"]["count"], 1)
        self.assertEqual(sum(v["count"] for v in by.values()), 3)
        # bound = min(this write, what the previous call had in cache: read + write)
        self.assertEqual(by["5–60 min gap after a 5m-only write"]["possibly_reusable_tokens"], 60_000)
        self.assertEqual(by["5–60 min gap after a 5m-only write"]["cache_write_tokens"], 61_000)

    def test_unknown_cache_duration_is_a_price_assumption_only(self):
        model = "claude-opus-5-5"
        lines = [_asst("2026-12-01T10:00:00Z", "a", model, cw5=30_000),
                 _asst("2026-12-01T10:10:00Z", "b", model, cw5=40_000),
                 _asst("2026-12-01T10:20:00Z", "c", model, cr=25_000),
                 _asst("2026-12-01T10:30:00Z", "d", model, cw1=35_000),
                 _asst("2026-12-01T10:40:00Z", "e", model, cw1=25_000, cw5=5_000),
                 _asst("2026-12-01T10:50:00Z", "f", model, cr=30_000)]
        del lines[0]["message"]["usage"]["cache_creation"]
        lines[1]["message"]["usage"]["cache_creation"] = {}
        an = Analyzer(load(Fixture(lines).root), PRICES)
        totals = an.aggregates()["totals"]
        self.assertEqual(totals["tokens"]["cache_write"], 135_000)
        self.assertEqual(totals["usd"]["cache_write_5m"], .375)
        rb = an.cache_rebuilds()
        self.assertNotIn("cache expired", json.dumps(rb))
        self.assertEqual([row["cause"] for row in rb["evidence"]["largest"]],
                         ["5–60 min gap after a write of unknown duration",
                          "5–60 min gap after a write including 1h tokens",
                          "5–60 min gap after no write"])
        ttl = an.cache_ttl(rb)
        self.assertIn("5m rate", ttl["finding"])
        self.assertEqual(ttl["evidence"], {
            "cache_write_5m_tokens": 5_000, "cache_write_1h_tokens": 60_000, "cache_write_unknown_tokens": 70_000,
            "reads_after_5_60min_gap_following_1h_write": {"calls": 1, "cache_read_tokens": 30_000}})

    def test_partial_cache_duration_split_preserves_only_known_durations(self):
        model = "claude-opus-5-5"
        lines = [_asst("2026-12-01T10:00:00Z", "a", model, cw5=35_000, out=1),
                 _asst("2026-12-01T10:00:00Z", "a", model, cw5=5_000, cw1=20_000),
                 _asst("2026-12-01T10:10:00Z", "b", model, cw5=30_000)]
        lines[1]["message"]["usage"]["cache_creation_input_tokens"] = 35_000
        ds = load(Fixture(lines).root)
        before = ds.calls[0]
        self.assertFalse(before.ttl_known)
        self.assertEqual((before.usage.cache_write_5m, before.usage.cache_write_1h, before.unknown_write_tokens),
                         (15_000, 20_000, 10_000))
        an = Analyzer(ds, PRICES)
        totals = an.aggregates()["totals"]
        self.assertEqual(totals["tokens"]["cache_write"], 65_000)
        self.assertEqual((totals["usd"]["cache_write_5m"], totals["usd"]["cache_write_1h"]), (.225, .16))
        rb = an.cache_rebuilds()
        example, = rb["evidence"]["largest"]
        self.assertEqual(example["cause"], "5–60 min gap after a write with partly known durations")
        self.assertEqual(example["possibly_reusable_tokens"], 30_000)
        e = an.cache_ttl(rb)["evidence"]
        self.assertEqual((e["cache_write_5m_tokens"], e["cache_write_1h_tokens"], e["cache_write_unknown_tokens"]),
                         (35_000, 20_000, 10_000))

    def test_no_usd_unless_priced(self):
        lines = [_user("2026-12-01T10:00:00Z", "hi"), _asst("2026-12-01T10:00:01Z", "a", "claude-opus-5-5", cw5=100)]
        ds = load(Fixture(lines).root)
        self.assertNotIn("usd", Analyzer(ds).aggregates()["totals"])
        self.assertIn("usd", Analyzer(ds, PRICES).aggregates()["totals"])


class ClassifyTests(unittest.TestCase):
    def _fit(self, lines):
        return fit_report(load(Fixture(lines).root), 0.0)["tasks"]

    def test_review_with_git_boilerplate_is_analysis_and_followup_inherits(self):
        review = ("Perform an independent review of the uncommitted changes. Do not commit, push, "
                  "open a PR, merge, or delete the branch.")
        git = [{"type": "tool_use", "id": f"g{i}", "name": "Bash", "input": {"command": "git diff"}} for i in range(4)]
        lines = [
            _user("2026-12-01T10:00:00Z", review),
            _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", cw1=40_000, content=git, effort="xhigh"),
            _user("2026-12-01T10:05:00Z", "continue"),
            _asst("2026-12-01T10:05:05Z", "b", "claude-opus-5-5", cr=40_000, effort="xhigh"),
            _user("2026-12-01T10:09:00Z", "commit and push"),
            _asst("2026-12-01T10:09:05Z", "c", "claude-opus-5-5", cr=40_000, effort="max",
                  content=[{"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": "git commit -m x"}}]),
        ]
        tasks = self._fit(lines)
        self.assertEqual([t["class"] for t in tasks], ["analysis", "analysis", "chore"])
        self.assertEqual(tasks[0]["verdict"], "right-sized")
        self.assertTrue(tasks[1]["signals"].get("inherited_from_previous_task"))
        self.assertEqual(tasks[2]["verdict"], "over-provisioned")

    def test_verdict_policy(self):
        self.assertEqual(verdict("architecture", "claude-opus-5-5", "max")[0], "right-sized")
        self.assertEqual(verdict("architecture", "claude-sonnet-5-5", "high")[0], "under-provisioned")
        self.assertEqual(verdict("chore", "claude-haiku-5-5", "low")[0], "right-sized")
        self.assertEqual(verdict("chore", "claude-opus-5-5", "low")[0], "over-provisioned")
        self.assertEqual(verdict("implementation", "claude-sonnet-5-5", "xhigh")[0], "over-provisioned")
        self.assertEqual(verdict("debugging", "claude-haiku-5-5", "max")[0], "under-provisioned")


class SizeTests(unittest.TestCase):
    def _report(self, lines, overrides=None):
        return fit_report(load(Fixture(lines).root), 0.0, overrides)["tasks"]

    def _calls(self, n, start_min=0, effort="high", edits=0):
        out = []
        for i in range(n):
            content = ([{"type": "tool_use", "id": f"e{start_min}-{i}", "name": "Edit", "input": {}}]
                       if i < edits else None)
            out.append(_asst(f"2026-12-01T10:{start_min + i // 60:02d}:{i % 60:02d}Z", f"m{start_min}-{i}",
                             "claude-opus-5-5", cr=1000, effort=effort, content=content))
        return out

    def test_footprint_thresholds(self):
        lines = ([_user("2026-12-01T09:59:59Z", "Rename the config key")] + self._calls(3, 0, edits=1)
                 + [_user("2026-12-01T10:04:59Z", "Rename the config key again")] + self._calls(4, 5)
                 + [_user("2026-12-01T10:09:59Z", "Rename every config key")] + self._calls(33, 10)
                 + [_user("2026-12-01T10:19:59Z", "Rename some config keys")] + self._calls(12, 20, edits=10))
        tasks = self._report(lines)
        self.assertEqual([t["size"] for t in tasks], ["small", "medium", "large", "large"])
        self.assertTrue(all(t["size_source"] == "footprint" for t in tasks))

    def test_footprint_only_loosens_medium_policy(self):
        self.assertEqual(policy_for("analysis", "small"), ("mid", "medium", "top", "high"))
        self.assertEqual(policy_for("analysis", "small", relax_only=True), ("mid", "medium", None, None))
        self.assertEqual(policy_for("implementation", "large", relax_only=True), ("mid", "medium", "top", "xhigh"))
        self.assertEqual(policy_for("chore", "large", relax_only=True), ("small", "low", "mid", "high"))
        # A fast review at max effort is not evidence of a small request.
        self.assertEqual(verdict("analysis", "claude-opus-5-5", "max", "small", relax_only=True)[0], "right-sized")
        # Many calls at low effort is not evidence of a large request either.
        self.assertEqual(verdict("implementation", "claude-sonnet-5-5", "medium", "large", relax_only=True)[0],
                         "right-sized")

    def test_request_scope_sets_floor_and_ceiling(self):
        self.assertEqual(verdict("analysis", "claude-sonnet-5-5", "medium", "small")[0], "right-sized")
        self.assertEqual(verdict("analysis", "claude-sonnet-5-5", "medium", "medium")[0], "under-provisioned")
        self.assertEqual(verdict("analysis", "claude-opus-5-5", "max", "small")[0], "over-provisioned")
        self.assertEqual(verdict("analysis", "claude-opus-5-5", "max", "large")[0], "right-sized")
        self.assertEqual(verdict("implementation", "claude-sonnet-5-5", "medium", "large")[0], "under-provisioned")
        v, reasons = verdict("debugging", "claude-opus-5-5", "xhigh", "small")
        self.assertEqual(v, "over-provisioned")
        self.assertIn("small debugging", reasons[0])

    def test_scope_override_and_inheritance(self):
        lines = ([_user("2026-12-01T09:59:59Z", "Why does the import fail on the second run?")]
                 + self._calls(1, 0, effort="xhigh")
                 + [_user("2026-12-01T10:04:59Z", "continue")] + self._calls(1, 5, effort="xhigh")
                 + [_user("2026-12-01T10:09:59Z", "Is the retry logic sound?")] + self._calls(1, 10, effort="xhigh")
                 + [_user("2026-12-01T10:14:59Z", "go on")] + self._calls(1, 15, effort="xhigh"))
        ov = {"s1@2026-12-01T09:59:59+00:00": {"class": "debugging", "scope": "small", "confidence": 0.9, "source": "t"},
              "s1@2026-12-01T10:09:59+00:00": {"class": "analysis", "scope": "huge", "confidence": 0.9, "source": "t"}}
        tasks = self._report(lines, ov)
        self.assertEqual([(t["size"], t["size_source"]) for t in tasks],
                         [("small", "request"), ("small", "request (inherited)"),
                          ("unknown", "request (invalid)"), ("unknown", "request (invalid) (inherited)")])
        # Request-scoped small debugging at xhigh is flagged; the inherited follow-up too.
        self.assertEqual([t["verdict"] for t in tasks[:2]], ["over-provisioned", "over-provisioned"])
        # An invalid scope is unknown: Opus/xhigh analysis is over for small, fine for medium and
        # large, so no size-dependent verdict is given.
        self.assertEqual([t["verdict"] for t in tasks[2:]], ["undetermined (scope unknown)"] * 2)


class OwnershipTests(unittest.TestCase):
    """Subagent runs belong to the turn that launched them, not to whichever prompt came last."""

    def _cats(self, rep):
        return {r["id"].split("@")[1][11:19]: r["token_categories"] for r in rep["tasks"]}

    def _check_totals(self, ds, rep):
        un = rep["evidence"]["attribution"]["unattributed_tokens"]
        total = categories(ds.calls)
        for k in CATEGORIES:  # assigned + unattributed == session total, per category
            self.assertEqual(sum(r["token_categories"][k] for r in rep["tasks"]) + un[k], total[k], k)

    def test_agent_finishing_after_next_prompt_stays_with_launching_task(self):
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic", ), "uA", None, "pA"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA", "claude-opus-5-5", inp=10, cw5=100, cr=1000, out=20,
                       content=_launch("tu1")), "aA", "uA"),
            _ids(_user("2026-12-01T10:01:00Z", "Now rename the config key"), "uB", "aA", "pB"),
            _ids(_asst("2026-12-01T10:01:05Z", "mB", "claude-opus-5-5", inp=3, cw5=50, cr=500, out=7), "aB", "uB"),
        ]
        sub = [
            _ids(_user("2026-12-01T10:00:06Z", "child prompt"), "c0", None, "pA"),
            _ids(_asst("2026-12-01T10:00:30Z", "s1", "claude-opus-5-5", inp=1, cw5=200, cr=2000, out=30), "c1", "c0"),
            _ids(_asst("2026-12-01T10:02:00Z", "s2", "claude-opus-5-5", inp=2, cw5=300, cr=3000, out=40), "c2", "c1"),
        ]
        ds = load(Fixture(main, sub, sub_meta={"toolUseId": "tu1"}).root)
        rep = fit_report(ds, 0.0)
        cats = self._cats(rep)
        self.assertEqual(cats["10:00:00"], {"input": 13, "cache_write": 600, "cache_read": 6000, "output": 90})
        self.assertEqual(cats["10:01:00"], {"input": 3, "cache_write": 50, "cache_read": 500, "output": 7})
        att = attribute(ds)
        owner = {c.key[0]: t.ts[11:19] for t in att.tasks for c in t.calls}
        self.assertEqual(owner, {"mA": "10:00:00", "s1": "10:00:00", "s2": "10:00:00", "mB": "10:01:00"})
        self.assertEqual(list(att.owners.values())[0][1], "launch ancestry")
        self.assertEqual(rep["evidence"]["attribution"]["unattributed_calls"], 0)
        self._check_totals(ds, rep)

    def test_worker_with_launches_owned_by_different_prompts_stays_unattributed(self):
        main = [_h(0, "Review the parser", "A"), _m(1, "launch-a", "A", content=_launch("shared")),
                _h(2, "Review the cache", "B", "launch-a"), _m(3, "launch-b", "B", content=_launch("shared"))]
        worker = [_h(4, "Inspect the fixture", "W"),
                  _m(5, "worker-call", "W", inp=13, cw5=4, cw1=6, cr=40, out=7)]
        ds = load(Fixture(main, worker, sub_meta={"toolUseId": "shared"}).root)

        att = attribute(ds)
        self.assertEqual({t.uuid: [c.key[0] for c in t.calls] for t in att.tasks},
                         {"A": ["launch-a"], "B": ["launch-b"]})
        self.assertEqual([(c.key[0], why) for c, why in att.unattributed],
                         [("worker-call", "unattributed: launch ancestry reaches 2 prompts")])
        report = fit_report(ds)
        attribution = report["evidence"]["attribution"]
        self.assertEqual(attribution["unattributed_calls"], 1)
        self.assertEqual(attribution["unattributed_tokens"],
                         {"input": 13, "cache_write": 10, "cache_read": 40, "output": 7})
        self._check_totals(ds, report)

    def test_ambiguous_link_stays_unattributed_and_counts_once(self):
        # The launch record's parent is missing, and the nearest promptId on its chain is
        # carried by two human prompts.
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic"), "uA", None, "pX"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA", "claude-opus-5-5", inp=10, cw5=100, cr=1000, out=20), "aA", "uA"),
            _ids(_user("2026-12-01T10:01:00Z", "Audit it again"), "uB", "aA", "pX"),
            _ids(_tool_result("2026-12-01T10:01:02Z", "tq", "ok"), "r1", "gone", "pX"),
            _ids(_asst("2026-12-01T10:01:05Z", "mB", "claude-opus-5-5", inp=3, cw5=50, cr=500, out=7,
                       content=_launch("tu1")), "aB", "r1"),
        ]
        sub = [_ids(_user("2026-12-01T10:01:06Z", "child"), "c0", None, "pX"),
               _ids(_asst("2026-12-01T10:01:30Z", "s1", "claude-opus-5-5", inp=1, cw5=200, cr=2000, out=30), "c1", "c0")]
        ds = load(Fixture(main, sub, sub_meta={"toolUseId": "tu1"}).root)
        rep = fit_report(ds, 0.0)
        a = rep["evidence"]["attribution"]
        self.assertEqual(a["unattributed_calls"], 1)
        self.assertEqual(a["unattributed_tokens"], {"input": 1, "cache_write": 200, "cache_read": 2000, "output": 30})
        self.assertIn("ambiguous prompt id (2 prompts)", list(a["unattributed_by_reason"])[0])
        self._check_totals(ds, rep)

    def test_child_prompt_id_alone_is_not_ownership_evidence(self):
        # No launch link at all; the child's spawn-time promptId names the later prompt B.
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic"), "uA", None, "pA"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA", "claude-opus-5-5", out=5), "aA", "uA"),
            _ids(_user("2026-12-01T10:01:00Z", "Rename the key"), "uB", "aA", "pB"),
            _ids(_asst("2026-12-01T10:01:05Z", "mB", "claude-opus-5-5", out=5), "aB", "uB"),
        ]
        wf = [_ids(_user("2026-12-01T10:01:10Z", "child"), "w0", None, "pB"),
              _ids(_asst("2026-12-01T10:01:30Z", "w1", "claude-opus-5-5", cr=9000), "w1", "w0")]
        ds = load(Fixture(main, workflow_lines=wf).root)
        att = attribute(ds)
        self.assertEqual(list(att.owners.values())[0], (None, "unattributed: no launch link"))
        self.assertNotIn("w1", {c.key[0] for t in att.tasks for c in t.calls})
        self.assertEqual([c.key[0] for c, _ in att.unattributed], ["w1"])

    def test_shared_prompt_id_resolved_by_launch_ancestry(self):
        # As in the reference session: a meta record and the next human prompt share a promptId;
        # the launch call's parentUuid chain identifies the owning turn.
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "How is network access configured?"), "uA", None, "pA"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA", "claude-opus-5-5", out=5), "aA", "uA"),
            _ids(dict(_user("2026-12-01T10:00:50Z", "<meta>"), isMeta=True), "m1", "aA", "pB"),
            _ids(_user("2026-12-01T10:01:00Z", "resume, why did you restart the app?"), "uB", "m1", "pB"),
            _ids(_asst("2026-12-01T10:01:05Z", "mB", "claude-opus-5-5", out=5), "aB", "uB"),
            _ids(_tool_result("2026-12-01T10:01:10Z", "tx", "ok"), "r1", "aB", "pB"),
            _ids(_asst("2026-12-01T10:01:20Z", "mL", "claude-opus-5-5", out=5, content=_launch("tu9")), "aL", "r1"),
        ]
        sub = [_ids(_user("2026-12-01T10:01:21Z", "child"), "c0", None, "pB"),
               _ids(_asst("2026-12-01T10:01:40Z", "s1", "claude-opus-5-5", inp=1517, out=4772), "c1", "c0")]
        ds = load(Fixture(main, sub, sub_meta={"toolUseId": "tu9"}).root)
        att = attribute(ds)
        self.assertEqual([v for v in att.owners.values()][0][1], "launch ancestry")
        t2 = [t for t in att.tasks if t.ts.endswith("10:01:00+00:00")][0]
        self.assertIn("s1", {c.key[0] for c in t2.calls})

    def test_workflow_run_owned_by_launching_turn(self):
        result = dict(_tool_result("2026-12-01T10:00:06Z", "tw", "launched"), toolUseResult={"runId": "wf1"})
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Review the whole repository"), "uA", None, "pA"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA", "claude-opus-5-5", content=_launch("tw", "Workflow")), "aA", "uA"),
            _ids(result, "rA", "aA", "pA"),
            _ids(_user("2026-12-01T10:05:00Z", "Meanwhile, rename the config key"), "uB", "rA", "pB"),
            _ids(_asst("2026-12-01T10:05:05Z", "mB", "claude-opus-5-5"), "aB", "uB"),
        ]
        # Workflow agents spawned later carry the later turn's promptId; the launch still decides.
        wf = [_ids(_user("2026-12-01T10:05:10Z", "child"), "w0", None, "pB"),
              _ids(_asst("2026-12-01T10:06:00Z", "w1", "claude-opus-5-5", cr=9000), "w1", "w0")]
        ds = load(Fixture(main, workflow_lines=wf).root)
        att = attribute(ds)
        owner = {c.key[0]: t.ts[11:19] for t in att.tasks for c in t.calls}
        self.assertEqual(owner["w1"], "10:00:00")
        self.assertEqual(list(att.owners.values())[0][1], "launch ancestry")


    def _queued(self, links=True):
        """A launches a worker; B is queued while A's turn runs; the worker launches a grandchild after B."""
        o = "claude-opus-5-5"
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic"), "uA", None, "pA"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA", o, out=5, content=_launch("tuW")), "aA", "uA"),
            _ids(_user("2026-12-01T10:01:00Z", "Also check the docs"), "uB", "aA", "pB"),
            _ids(_asst("2026-12-01T10:01:05Z", "mB", o, inp=2, out=7), "aB", "uB"),
        ]
        worker = [
            _ids(_user("2026-12-01T10:00:06Z", "worker task"), "w0", None, "pA"),
            _ids(_asst("2026-12-01T10:00:30Z", "w1", o, cr=1_000, out=10), "w1", "w0", "pA"),
            # after B arrived: the grandchild's records carry B's promptId
            _ids(_asst("2026-12-01T10:02:00Z", "w2", o, cr=2_000, out=20,
                       content=_launch("tuG") if links else None), "w2", "w1", "pB"),
        ]
        grandchild = [_ids(_user("2026-12-01T10:02:01Z", "grandchild task"), "g0", None, "pB"),
                      _ids(_asst("2026-12-01T10:02:30Z", "g1", o, cr=4_000, out=40), "g1", "g0", "pB")]
        ds = load(Fixture(main, worker, sub_meta={"toolUseId": "tuW"} if links else {},
                          more_subs={"g": (grandchild, {"toolUseId": "tuG"} if links else {})}).root)
        att = attribute(ds)
        return ds, att, {c.key[0]: t.ts[11:19] for t in att.tasks for c in t.calls}

    def test_queued_prompt_and_nested_grandchild_belong_to_the_launching_turn(self):
        ds, att, owner = self._queued()
        self.assertEqual(owner, {"mA": "10:00:00", "w1": "10:00:00", "w2": "10:00:00", "g1": "10:00:00",
                                 "mB": "10:01:00"})
        self.assertEqual(sorted(how for _, how in att.owners.values()),
                         ["launch ancestry", "launch ancestry (nested)"])
        rep = fit_report(ds, 0.0)
        self.assertEqual(rep["evidence"]["attribution"]["agent_runs_by_method"], {"launch ancestry": 2})
        self._check_totals(ds, rep)

    def test_without_launch_evidence_nothing_moves_to_the_queued_prompt(self):
        ds, att, owner = self._queued(links=False)
        self.assertEqual(owner, {"mA": "10:00:00", "mB": "10:01:00"})  # no unsupported assignment to B
        self.assertEqual(sorted(c.key[0] for c, _ in att.unattributed), ["g1", "w1", "w2"])
        self.assertEqual({why for _, why in att.unattributed}, {"unattributed: no launch link"})
        self._check_totals(ds, fit_report(ds, 0.0))

    def test_launch_cycle_stays_unattributed(self):
        o = "claude-opus-5-5"
        main = [_ids(_user("2026-12-01T10:00:00Z", "Audit"), "uA", None, "pA"),
                _ids(_asst("2026-12-01T10:00:05Z", "mA", o, out=5), "aA", "uA")]
        # each run is still open when the other's launch is recorded, so neither launch is ruled out by time
        a = [_ids(_asst("2026-12-01T10:00:10Z", "x1", o, out=3, content=_launch("tuY")), "x1", None),
             _ids(_tool_result("2026-12-01T10:00:25Z", "tuY", "done"), "x2", "x1")]
        b = [_ids(_asst("2026-12-01T10:00:20Z", "y1", o, out=4, content=_launch("tuX")), "y1", None)]
        ds = load(Fixture(main, a, sub_meta={"toolUseId": "tuX"}, more_subs={"b": (b, {"toolUseId": "tuY"})}).root)
        att = attribute(ds)
        self.assertEqual(sorted(c.key[0] for c, _ in att.unattributed), ["x1", "y1"])
        self.assertTrue(all("cycle" in why for _, why in att.unattributed))
        self._check_totals(ds, fit_report(ds, 0.0))

    def test_workflow_launched_in_a_task_notification_turn_belongs_to_the_last_human_prompt(self):
        result = dict(_tool_result("2026-12-01T10:03:06Z", "tw", "launched"), toolUseResult={"runId": "wf1"})
        note = dict(_user("2026-12-01T10:03:00Z", "<task-notification>agent finished</task-notification>"),
                    origin={"kind": "task-notification"})
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Review the whole repository"), "uA", None, "pA"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA", "claude-opus-5-5"), "aA", "uA"),
            _ids(note, "n1", "aA", "pN"),
            _ids(_asst("2026-12-01T10:03:05Z", "mN", "claude-opus-5-5", content=_launch("tw", "Workflow")), "aN", "n1"),
            _ids(result, "rN", "aN", "pN"),
            _ids(_user("2026-12-01T10:05:00Z", "Meanwhile, rename the config key"), "uB", "rN", "pB"),
            _ids(_asst("2026-12-01T10:05:05Z", "mB", "claude-opus-5-5"), "aB", "uB"),
        ]
        wf = [_ids(_user("2026-12-01T10:05:10Z", "child"), "w0", None, "pB"),
              _ids(_asst("2026-12-01T10:06:00Z", "w1", "claude-opus-5-5", cr=9000), "w1", "w0")]
        att = attribute(load(Fixture(main, workflow_lines=wf).root))
        owner = {c.key[0]: t.ts[11:19] for t in att.tasks for c in t.calls}
        self.assertEqual((owner["mN"], owner["w1"], owner["mB"]), ("10:00:00", "10:00:00", "10:05:00"))
        self.assertEqual(len(att.tasks), 2)  # the notification starts no task


def _noreq(rec):
    return {k: v for k, v in rec.items() if k != "requestId"}


class FollowUpTests(unittest.TestCase):
    def _ds(self, second):
        return load(Fixture([
            _user("2026-12-01T10:00:00Z", "Should we split the worker into two services? Weigh the trade-offs."),
            _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", cw1=40_000, effort="xhigh"),
            _user("2026-12-01T10:05:00Z", second),
            _asst("2026-12-01T10:05:05Z", "b", "claude-opus-5-5", cr=40_000, effort="xhigh"),
        ]).root)

    def test_pure_continuation_inherits_class_and_request_scope(self):
        ds = self._ds("continue")
        items, skipped = llm_classify.select_items(ds, "x")
        self.assertEqual((len(items), skipped), (1, 1))
        ov = {items[0].task_id: {"class": "architecture", "scope": "large", "confidence": 0.9, "source": "t"}}
        t = fit_report(ds, 0.0, ov)["tasks"][1]
        self.assertEqual((t["source"], t["class"], t["size"], t["size_source"]),
                         ("inherited", "architecture", "large", "request (inherited)"))

    def test_continuation_word_with_new_request_is_classified_on_its_own(self):
        for second, cls in (("resume, why did you restart the app?", "analysis"),
                            ("yes, but first review the failed check", "analysis")):
            ds = self._ds(second)
            items, skipped = llm_classify.select_items(ds, "x")
            self.assertEqual((len(items), skipped), (2, 0), second)
            self.assertEqual(items[1].payload["prompt"], second)
            t = fit_report(ds, 0.0)["tasks"][1]
            self.assertEqual((t["source"], t["class"]), ("heuristic", cls), second)
            self.assertNotIn("inherited_from_previous_task", t["signals"])

    def test_follow_up_after_footprint_sized_parent_keeps_its_own_footprint(self):
        tasks = fit_report(self._ds("continue"), 0.0)["tasks"]
        self.assertEqual(tasks[1]["source"], "inherited")
        self.assertEqual(tasks[1]["size_source"], "footprint")
        self.assertEqual(tasks[1]["inherited_from"]["size_source"], "footprint")

    def test_acceptance_without_visible_proposal_is_not_a_confident_inheritance(self):
        tasks = fit_report(self._ds("ok, go ahead"), 0.0)["tasks"]
        self.assertEqual((tasks[1]["route"], tasks[1]["source"]), ("uncertain", "inherited (uncertain)"))
        self.assertLessEqual(tasks[1]["confidence"], 0.3)
        self.assertTrue(fit_report(self._ds("ok, go ahead"), 0.5)["tasks"][1]["verdict"].endswith("(low confidence)"))


class ScopeTests(unittest.TestCase):
    PROMPTS = {"Audit the retry logic in the worker": "large", "Review the cache module": "unknown",
               "Assess whether the queue is needed": None, "Evaluate the index layout": "huge"}

    def _run(self, effort="xhigh", cls="analysis"):
        lines = []
        for i, prompt in enumerate(self.PROMPTS):
            lines += [_user(f"2026-12-01T10:0{i}:00Z", prompt),
                      _asst(f"2026-12-01T10:0{i}:05Z", f"m{i}", "claude-opus-5-5", cr=1000, effort=effort)]
        ds = load(Fixture(lines).root)

        def ans(r):
            sc = self.PROMPTS[r["prompt"]]
            return {"class": cls, "confidence": 0.9, **({} if sc is None else {"scope": sc})}
        runner = LLMClassifyTests._runner(self, ans)
        self.calls = []
        res = llm_classify.run(ds, llm_classify.ClaudeCLIBackend("haiku", runner=runner),
                               Path(tempfile.mkdtemp()) / "c.jsonl")
        return {t["prompt"]: t for t in fit_report(ds, 0.0, res.overrides)["tasks"]}

    def test_known_unknown_missing_invalid_scope(self):
        t = self._run()
        got = {p: (t[p]["size"], t[p]["size_source"], t[p]["verdict"]) for p in self.PROMPTS}
        self.assertEqual(got, {
            "Audit the retry logic in the worker": ("large", "request", "right-sized"),
            "Review the cache module": ("unknown", "request (unknown)", "undetermined (scope unknown)"),
            "Assess whether the queue is needed": ("unknown", "request (missing)", "undetermined (scope unknown)"),
            "Evaluate the index layout": ("unknown", "request (invalid)", "undetermined (scope unknown)"),
        })
        self.assertIn("small: over-provisioned", t["Review the cache module"]["reasons"])

    def test_unknown_scope_keeps_a_verdict_every_size_agrees_on(self):
        t = self._run(effort="max", cls="chore")["Review the cache module"]
        self.assertEqual(t["verdict"], "over-provisioned")  # chore on Opus at max: over for any size
        self.assertIn("small, medium and large alike", t["reasons"][-1])

    def test_payload_is_request_and_antecedent_only(self):
        doc = "Background. " + "lorem ipsum " * 400 + "Please review only section 4."
        proposal = {"type": "text", "text": "<system-reminder>hidden</system-reminder>Option A: split it. "
                                            "Option B: cache it. Want both?"}
        ds = load(Fixture([
            _ids(_user("2026-12-01T10:00:00Z", doc), "u1"),
            _ids(_asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", content=[proposal]), "a1", "u1"),
            _ids(_user("2026-12-01T10:01:00Z", "do both"), "u2", "a1"),
            _ids(_asst("2026-12-01T10:01:05Z", "b", "claude-opus-5-5"), "a2", "u2"),
        ]).root)
        items, _ = llm_classify.select_items(ds, "x")
        long_p, short_p = items[0].payload, items[1].payload
        self.assertLessEqual(len(long_p["prompt"]), llm_classify.PROMPT_CHARS)
        self.assertTrue(long_p["prompt"].endswith("Please review only section 4."))
        self.assertEqual(long_p["assistant_before"], "")
        self.assertTrue(short_p["assistant_before"].endswith("Want both?"))
        self.assertNotIn("hidden", short_p["assistant_before"])
        self.assertEqual(set(short_p), {"prompt", "previous_prompt", "assistant_before", "omitted"})
        self.assertEqual(short_p["omitted"], [])

    def test_older_cached_answers_are_not_reused(self):
        ds = load(Fixture(_three_task_lines()).root)
        path = Path(tempfile.mkdtemp()) / "c.jsonl"
        be = llm_classify.ClaudeCLIBackend("haiku", runner=LLMClassifyTests._runner(
            self, lambda r: {"class": "analysis", "scope": "small", "confidence": 0.9}))
        self.calls = []
        items, _ = llm_classify.select_items(ds, llm_classify.identity(be))
        # A v2-era row under the current key, and one under the v2 key: neither may be used.
        old_v = llm_classify.PROMPT_VERSION
        try:
            llm_classify.PROMPT_VERSION = "v2"
            v2_items, _ = llm_classify.select_items(ds, llm_classify.identity(be))
        finally:
            llm_classify.PROMPT_VERSION = old_v
        rows = [{"key": items[0].key, "task_id": items[0].task_id, "class": "chore", "scope": "large",
                 "confidence": 1, "v": "v2"},
                {"key": v2_items[1].key, "task_id": v2_items[1].task_id, "class": "chore", "scope": "large",
                 "confidence": 1}]
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        res = llm_classify.run(ds, be, path)
        self.assertEqual(res.cached, 0)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(all(o["class"] == "analysis" for o in res.overrides.values()))


class WindowTests(unittest.TestCase):
    def test_window_keeps_task_identity_and_charges_only_selected_calls(self):
        lines = [_user("2026-12-01T09:59:00Z", "Earlier question about logging"),
                 _asst("2026-12-01T09:59:05Z", "e", "claude-opus-5-5", out=3),
                 {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-01T09:59:30Z",
                  "sessionId": "s1", "compactMetadata": {"trigger": "auto"}},
                 _user("2026-12-01T10:00:00Z", "Refactor the storage layer across the services")]
        for i in range(40):
            lines.append(_asst(f"2026-12-01T10:{1 + i // 60:02d}:{i % 60:02d}Z", f"m{i}", "claude-opus-5-5",
                               inp=1 + i, cw5=10, cr=100, out=5,
                               content=[{"type": "tool_use", "id": f"e{i}", "name": "Edit", "input": {}}]))
        full = load(Fixture(lines).root)
        whole = {t["id"]: t for t in fit_report(full, 0.0)["tasks"]}
        last = full.calls[-1].ts
        ds = filter_dataset(full, last, last + timedelta(seconds=1), None, None)
        rows = fit_report(ds, 0.0)["tasks"]
        self.assertEqual(len(rows), 1)
        r, w = rows[0], whole[rows[0]["id"]]
        self.assertEqual((r["class"], r["size"]), (w["class"], w["size"]))
        self.assertEqual(r["size"], "large")
        self.assertEqual((r["calls"], r["task_calls"]), (1, 40))
        self.assertEqual(r["token_categories"], {"input": 40, "cache_write": 10, "cache_read": 100, "output": 5})
        self.assertEqual([e.kind for e in ds.events], [])  # out-of-window prompts and compactions not counted
        self.assertEqual([e.kind for e in ds.context_events], ["compact"])
        agg = Analyzer(ds).aggregates()
        self.assertEqual(agg["top_sessions"][0]["human_prompts"], 0)


class RequestIdTests(unittest.TestCase):
    def test_missing_request_id_does_not_merge_sessions(self):
        a = _noreq(_asst("2026-12-01T10:00:00Z", "msg_same", "claude-opus-5-5", inp=100, out=1))
        b = dict(_noreq(_asst("2026-12-01T10:00:01Z", "msg_same", "claude-opus-5-5", inp=200, out=1)), sessionId="s2")
        ds = load(Fixture([a], extra_main=[b]).root)
        self.assertEqual(sorted(c.usage.input for c in ds.calls), [100, 200])

    def test_missing_request_id_split_response_counts_once(self):
        tool = lambda i: [{"type": "tool_use", "id": i, "name": "Read", "input": {}}]
        lines = [_noreq(_asst("2026-12-01T10:00:00Z", "m1", "claude-opus-5-5", inp=7, out=1, content=tool("t1"))),
                 _noreq(_asst("2026-12-01T10:00:00Z", "m1", "claude-opus-5-5", inp=7, out=50, content=tool("t2"))),
                 _noreq(_asst("2026-12-01T10:00:00Z", "m1", "claude-opus-5-5", inp=7, out=50, content=tool("t2")))]
        ds = load(Fixture(lines).root)
        self.assertEqual(len(ds.calls), 1)
        self.assertEqual((ds.calls[0].usage.input, ds.calls[0].usage.output), (7, 50))
        self.assertEqual(ds.calls[0].tools, ["Read", "Read"])

    def test_both_ids_present_still_dedupe_across_files(self):
        a = _asst("2026-12-01T10:00:00Z", "m1", "claude-opus-5-5", inp=100, out=10)
        ds = load(Fixture([a], extra_main=[a]).root)
        self.assertEqual(len(ds.calls), 1)


def _three_task_lines():
    return [
        _user("2026-12-01T10:00:00Z", "Should we split the worker into two services? Weigh the trade-offs."),
        _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", cw1=40_000, effort="xhigh"),
        _user("2026-12-01T10:05:00Z", "continue"),
        _asst("2026-12-01T10:05:05Z", "b", "claude-opus-5-5", cr=40_000, effort="xhigh"),
        _user("2026-12-01T10:09:00Z", "pr merged, clean up the local branch"),
        _asst("2026-12-01T10:09:05Z", "c", "claude-opus-5-5", cr=40_000, effort="max"),
    ]


class FakeProc:
    def __init__(self, stdout, returncode=0, stderr=""):
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


class LLMClassifyTests(unittest.TestCase):
    def setUp(self):
        self.ds = load(Fixture(_three_task_lines()).root)
        self.cache = Path(tempfile.mkdtemp()) / "cache.jsonl"
        self.calls = []

    def _runner(self, answer_for):
        def run(cmd, input, **kw):
            self.calls.append((cmd, input))
            rows = json.loads(input.split("\n\n", 1)[1])
            out = {"type": "result", "is_error": False, "result": "",
                   "structured_output": {"tasks": [{"id": r["id"], "reason": "x", **answer_for(r)} for r in rows]},
                   "usage": {"input_tokens": 900, "output_tokens": 60},
                   "modelUsage": {"claude-haiku-5-5": {}}}
            return FakeProc(json.dumps(out))
        return run

    def test_cli_command_is_toolless_and_unsaved(self):
        cmd = llm_classify.ClaudeCLIBackend("haiku").command()
        for flag in ("-p", "--json-schema", "--strict-mcp-config", "--no-session-persistence", "--system-prompt"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(cmd[cmd.index("--model") + 1], "haiku")

    def test_followups_not_sent_overrides_applied_and_cached(self):
        def ans(r):
            return {"class": "architecture", "scope": "medium", "confidence": 0.9} if "trade-offs" in r["prompt"] \
                else {"class": "chore", "scope": "small", "confidence": 0.95}
        be = llm_classify.ClaudeCLIBackend("haiku", runner=self._runner(ans))
        res = llm_classify.run(self.ds, be, self.cache, batch_size=25)
        self.assertEqual((res.sent, res.skipped_follow_ups, res.requests, len(self.calls)), (2, 1, 1, 1))
        self.assertNotIn("continue", [json.loads(self.calls[0][1].split("\n\n", 1)[1])[i]["prompt"] for i in range(2)])
        self.assertEqual(res.classifier_usage["input_tokens"], 900)
        self.assertEqual(dict(res.models_used), {"claude-haiku-5-5": 1})
        tasks = fit_report(self.ds, 0.5, res.overrides)["tasks"]
        self.assertEqual([t["class"] for t in tasks], ["architecture", "architecture", "chore"])
        self.assertEqual([t["source"].split(":")[0] for t in tasks], ["claude-cli", "inherited", "claude-cli"])
        self.assertEqual([(t["size"], t["size_source"]) for t in tasks],
                         [("medium", "request"), ("medium", "request (inherited)"), ("small", "request")])
        self.assertEqual(tasks[0]["verdict"], "right-sized")
        self.assertEqual(tasks[2]["verdict"], "over-provisioned")
        # second run: everything from cache, no new calls
        res2 = llm_classify.run(self.ds, be, self.cache)
        self.assertEqual((res2.cached, res2.requests, len(self.calls)), (2, 0, 1))
        preview = llm_classify.run(self.ds, be, self.cache, dry_run=True)
        self.assertEqual((preview.sent, preview.cached, preview.classifier_usage["estimated_output_tokens"]), (0, 2, 0))
        self.assertEqual(len(self.calls), 1)

    def test_failed_batch_falls_back_to_heuristic(self):
        be = llm_classify.ClaudeCLIBackend("haiku", runner=lambda *a, **k: FakeProc("", 1, "AccessDenied"))
        res = llm_classify.run(self.ds, be, self.cache)
        self.assertEqual((res.failed, len(res.overrides)), (2, 0))
        self.assertIn("AccessDenied", res.errors[0])
        self.assertEqual(set(res.status.values()), {"failed"})
        tasks = fit_report(self.ds, 0.0, res.overrides, label_status=res.status)["tasks"]
        self.assertEqual(tasks[0]["source"], "heuristic (classifier failed)")
        self.assertEqual(tasks[0]["signals"]["classifier_answer"], "failed")
        # the same missing answers without the failure record are pending, not guessed
        tasks = fit_report(self.ds, 0.0, res.overrides)["tasks"]
        self.assertEqual((tasks[0]["source"], tasks[0]["verdict"]), ("awaiting classification",) * 2)

    def test_invalid_class_is_dropped(self):
        be = llm_classify.ClaudeCLIBackend("haiku", runner=self._runner(lambda r: {"class": "poetry", "confidence": 1}))
        res = llm_classify.run(self.ds, be, self.cache)
        self.assertEqual((res.failed, len(res.overrides)), (2, 0))

    def test_dry_run_makes_no_calls(self):
        be = llm_classify.ClaudeCLIBackend("haiku", runner=self._runner(lambda r: {}))
        res = llm_classify.run(self.ds, be, self.cache, dry_run=True)
        self.assertEqual((res.sent, res.requests, len(self.calls)), (2, 1, 0))
        self.assertGreater(res.classifier_usage["estimated_input_tokens"], 0)

    def test_dry_run_groups_only_selected_uncached_tasks(self):
        be = llm_classify.ClaudeCLIBackend("haiku", runner=self._runner(lambda r: {}))
        for limit, batch_size, tasks, requests in [(0, 25, 0, 0), (1, 25, 1, 1),
                                                   (None, 2, 2, 1), (None, 1, 2, 2)]:
            with self.subTest(limit=limit, batch_size=batch_size):
                res = llm_classify.run(self.ds, be, self.cache, batch_size=batch_size, limit=limit, dry_run=True)
                usage = res.classifier_usage
                self.assertEqual((res.sent, res.requests), (tasks, requests))
                self.assertEqual(usage["estimated_output_tokens"], 96 * tasks + 184 * requests)
                self.assertEqual(usage["estimated_cli_input_tokens"], 7000 * requests)
                self.assertEqual(usage["estimated_input_tokens"],
                                 usage["estimated_payload_input_tokens"] + usage["estimated_cli_input_tokens"])
        self.assertFalse(self.calls)

    def test_output_estimate_discloses_reference_and_fallback(self):
        item = llm_classify.Item("synthetic", "key", {})
        for be, count, expected, description in [
            (llm_classify.ClaudeCLIBackend("claude-haiku-5-5"), 16, 1720, "Pro CLI reference"),
            (llm_classify.ClaudeCLIBackend("haiku"), 17, 1816, "Uncalibrated extrapolation"),
            (llm_classify.BedrockBackend(), 25, 2100, "Uncalibrated fallback"),
            (llm_classify.ClaudeCLIBackend("sonnet"), 2, 168, "Uncalibrated fallback"),
            (llm_classify.ClaudeCLIBackend("haiku", effort="high"), 2, 168, "Uncalibrated fallback"),
            (llm_classify.ClaudeCLIBackend("haiku", bare=True), 1, 84, "Uncalibrated fallback"),
        ]:
            with self.subTest(backend=be.name, model=be.model, tasks=count):
                tokens, basis = llm_classify.estimate_output_tokens(be, [[item] * count])
                self.assertEqual(tokens, expected)
                self.assertIn(description, basis)

    def test_bedrock_backend_request_shape(self):
        seen = {}

        class Msgs:
            def create(self, **kw):
                seen.update(kw)
                rows = json.loads(kw["messages"][0]["content"].split("\n\n", 1)[1])
                body = json.dumps({"tasks": [{"id": r["id"], "class": "analysis", "confidence": 0.8, "reason": "r"}
                                             for r in rows]})
                usage = type("U", (), {"input_tokens": 10, "output_tokens": 5})()
                block = type("B", (), {"type": "text", "text": body})()
                return type("R", (), {"stop_reason": "end_turn", "content": [block], "usage": usage})()

        client = type("C", (), {"messages": Msgs()})()
        be = llm_classify.BedrockBackend(client=client)
        res = llm_classify.run(self.ds, be, self.cache)
        self.assertEqual(seen["model"], "anthropic.claude-haiku-5-5")
        self.assertEqual(seen["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("temperature", seen)
        self.assertEqual(len(res.overrides), 2)

    def test_bedrock_refusal_and_truncation_never_become_labels(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        for reason in ("refusal", "max_tokens"):
            with self.subTest(reason=reason):
                client = Mock()
                client.messages.create.return_value = SimpleNamespace(stop_reason=reason)
                backend = llm_classify.BedrockBackend(client=client)
                result = llm_classify.run(self.ds, backend, self.cache)
                self.assertEqual((result.failed, result.attempted, result.cached), (2, 2, 0))
                self.assertFalse(result.overrides)
                self.assertFalse(llm_classify.Cache(self.cache).data)
                self.assertEqual(len(result.errors), 1)
                client.messages.create.assert_called_once()


class ReviewRegressionTests(unittest.TestCase):
    """One test per finding from the 2026-12-05 Codex review that reproduced."""

    def test_workflow_subagents_are_read(self):  # finding 1
        wf = [_asst("2026-12-01T10:01:00Z", "w", "claude-opus-5-5", cw1=5_000)]
        ds = load(Fixture([_user("2026-12-01T10:00:00Z", "hi")], workflow_lines=wf).root)
        self.assertEqual([(c.is_subagent, c.agent_type) for c in ds.calls], [(True, "workflow-subagent")])

    def test_final_usage_kept_and_tools_counted_once(self):  # finding 2
        tool = [{"type": "tool_use", "id": "t1", "name": "Read", "input": {}}]
        first = _asst("2026-12-01T10:00:01Z", "m", "claude-opus-5-5", out=1, content=tool)
        first["message"]["stop_reason"] = None
        final = _asst("2026-12-01T10:00:02Z", "m", "claude-opus-5-5", out=377, content=tool)
        final["message"]["stop_reason"] = "tool_use"
        ds = load(Fixture([_user("2026-12-01T10:00:00Z", "go"), first, final], extra_main=[final]).root)
        c = ds.calls[0]
        self.assertEqual((len(ds.calls), c.usage.output, c.stop_reason, c.tools), (1, 377, "tool_use", ["Read"]))

    def test_since_window_keeps_task_owner_and_edge_comparison(self):  # finding 3
        lines = [_user("2026-12-01T10:00:00Z", "implement the importer"),
                 _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", cw1=60_000),
                 _asst("2026-12-01T10:01:00Z", "b", "claude-opus-5-5", cr=60_000, cw1=500),
                 _asst("2026-12-01T10:02:00Z", "c", "claude-sonnet-5-5", cw1=61_000)]
        full = load(Fixture(lines).root)
        since = datetime(2026, 12, 1, 10, 0, 30, tzinfo=timezone.utc)
        ds = filter_dataset(full, since, None, None, None)
        tasks = fit_report(ds, 0.0)["tasks"]
        self.assertEqual((len(ds.calls), len(tasks), tasks[0]["calls"]), (2, 1, 2))
        an = Analyzer(ds)
        self.assertEqual(an.cache_rebuilds()["evidence"]["by_cause"]["model switch"]["count"], 1)
        self.assertEqual(an.startup_overhead()["evidence"]["by_project"], [])  # session began before window

    def test_project_filter_keeps_parent_prompt_of_subagent(self):  # finding 3
        sub = [dict(_asst("2026-12-01T10:01:00Z", "s", "claude-opus-5-5", cw5=5_000), cwd="/elsewhere/tool")]
        main = [_ids(_user("2026-12-01T10:00:00Z", "explore the tool"), "u1"),
                _ids(_asst("2026-12-01T10:00:05Z", "l", "claude-opus-5-5", content=_launch("tu1")), "a1", "u1")]
        full = load(Fixture(main, sub, sub_meta={"toolUseId": "tu1"}).root)
        ds = filter_dataset(full, None, None, "elsewhere", None)
        self.assertEqual(len(fit_report(ds, 0.0)["tasks"]), 1)

    def test_classifier_limit_zero_sends_nothing(self):  # finding 4
        ds = load(Fixture(_three_task_lines()).root)
        be = llm_classify.ClaudeCLIBackend("haiku", runner=lambda *a, **k: self.fail("no call expected"))
        res = llm_classify.run(ds, be, Path(tempfile.mkdtemp()) / "c.jsonl", limit=0)
        self.assertEqual((res.attempted, res.requests), (0, 0))

    def test_automated_prompts_and_short_new_requests(self):  # finding 5
        summary = dict(_user("2026-12-01T10:00:00Z", "This session is being continued..."), isCompactSummary=True)
        lines = [summary,
                 _user("2026-12-01T10:00:01Z", "[Request interrupted by user]"),
                 _user("2026-12-01T10:00:02Z", "Design the retry architecture and its trade-offs"),
                 _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", cw1=40_000),
                 _user("2026-12-01T10:01:00Z", "Rotate credentials"),
                 _asst("2026-12-01T10:01:05Z", "b", "claude-opus-5-5", cr=40_000),
                 _user("2026-12-01T10:02:00Z", "yes, do it"),
                 _asst("2026-12-01T10:02:05Z", "c", "claude-opus-5-5", cr=40_000)]
        tasks = fit_report(load(Fixture(lines).root), 0.0)["tasks"]
        self.assertEqual(len(tasks), 3)
        self.assertNotEqual(tasks[1]["source"], "inherited")
        # "yes, do it" with no proposal shown: carried over at capped confidence, not inherited outright
        self.assertEqual((tasks[2]["route"], tasks[2]["source"]), ("uncertain", "inherited (uncertain)"))

    def test_unclosed_reminder_stripped_and_cd_skipped(self):  # finding 6
        text = "fix the build <system-reminder>secret context " + "x" * 5000
        cmd = [{"type": "tool_use", "id": "b", "name": "Bash", "input": {"command": "cd /private/project && git status"}}]
        lines = [_user("2026-12-01T10:00:00Z", text),
                 _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", cw1=40_000, content=cmd)]
        ds = load(Fixture(lines).root)
        self.assertEqual(ds.events[0].detail["text"], "fix the build")
        self.assertEqual(ds.calls[0].bash_cmds, ["git"])
        items, _ = llm_classify.select_items(ds, "x")
        self.assertNotIn("system-reminder", json.dumps(items[0].payload))
        self.assertNotIn("/private/project", json.dumps(items[0].payload))  # v3 sends no activity line
        self.assertNotIn("activity", items[0].payload)

    def test_rebuild_bound_excludes_uncached_input(self):  # finding 8
        lines = [_user("2026-12-01T10:00:00Z", "go"),
                 _asst("2026-12-01T10:00:01Z", "a", "claude-opus-5-5", inp=50_000),
                 _asst("2026-12-01T10:00:30Z", "b", "claude-opus-5-5", cw5=50_000)]
        by = Analyzer(load(Fixture(lines).root)).cache_rebuilds()["evidence"]["by_cause"]
        self.assertEqual(by["other"]["possibly_reusable_tokens"], 0)

    def test_unknown_effort_is_not_plain_right_sized(self):  # finding 9
        self.assertEqual(verdict("architecture", "claude-opus-5-5", None)[0], "right-sized (effort unknown)")
        self.assertEqual(verdict("architecture", "unknown", None)[0], "unassessed")

    def test_model_and_effort_voted_as_a_pair(self):  # finding 9
        lines = [_user("2026-12-01T10:00:00Z", "implement the importer"),
                 _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", cw1=50_000, effort="low"),
                 _asst("2026-12-01T10:01:00Z", "b", "claude-sonnet-5-5", cw1=30_000, effort="max"),
                 _asst("2026-12-01T10:02:00Z", "c", "claude-sonnet-5-5", cw1=30_000, effort="max")]
        t = fit_report(load(Fixture(lines).root), 0.0)["tasks"][0]
        self.assertEqual((t["model"], t["effort"]), ("claude-sonnet-5-5", "max"))  # a pair that was used
        self.assertEqual(len(t["config_mix"]), 2)

    def test_duplicate_ids_first_wins_and_cache_key_tracks_effort(self):  # finding 12
        ds = load(Fixture(_three_task_lines()).root)

        def runner(cmd, input, **kw):
            out = {"is_error": False, "structured_output": {"tasks": [
                {"id": "t0", "class": "analysis", "confidence": 0.9, "reason": "a"},
                {"id": "t0", "class": "chore", "confidence": 0.9, "reason": "injected"},
                {"id": "t1", "class": "chore", "confidence": 0.9, "reason": "b"}]}}
            return FakeProc(json.dumps(out))
        cache = Path(tempfile.mkdtemp()) / "c.jsonl"
        res = llm_classify.run(ds, llm_classify.ClaudeCLIBackend("haiku", "low", runner=runner), cache)
        self.assertEqual(sorted(o["class"] for o in res.overrides.values()), ["analysis", "chore"])
        res2 = llm_classify.run(ds, llm_classify.ClaudeCLIBackend("haiku", "medium", runner=runner), cache)
        self.assertEqual(res2.cached, 0)  # different effort is a different classifier

    def test_null_line_and_output_only_usage(self):  # finding 13
        root = Fixture([_user("2026-12-01T10:00:00Z", "hi")]).root
        f = next(root.glob("*/s1.jsonl"))
        out_only = {"type": "assistant", "timestamp": "2026-12-01T10:00:01Z", "sessionId": "s1", "requestId": "r",
                    "message": {"id": "m", "model": "claude-opus-5-5", "content": [], "usage": {"output_tokens": 5}}}
        f.write_text(f.read_text() + "null\n" + json.dumps(out_only) + "\n")
        ds = load(root)
        self.assertEqual((ds.bad_lines, len(ds.calls)), (1, 1))
        from ccmonitor.__main__ import main
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(main(["--no-config", "--projects-dir", str(root), "--out", tempfile.mkdtemp()]), 0)
        self.assertIn("cache hit n/a", buf.getvalue())

    def test_failed_request_counts_attempts(self):  # finding 13
        ds = load(Fixture(_three_task_lines()).root)
        be = llm_classify.ClaudeCLIBackend("haiku", runner=lambda *a, **k: FakeProc("", 1, "boom"))
        res = llm_classify.run(ds, be, Path(tempfile.mkdtemp()) / "c.jsonl")
        self.assertEqual((res.attempted, res.sent, res.failed), (2, 0, 2))




# ---------------- round 3: --project boundary (fix 1) ----------------

PERSONAL, WORK = "/personal/diary", "/work/repo"


def _at(rec, cwd):
    """Put a record in a working directory; cwd=None removes the field."""
    rec = dict(rec)
    if cwd is None:
        rec.pop("cwd", None)
    else:
        rec["cwd"] = cwd
    return rec


def _say(text):
    return [{"type": "text", "text": text}]


def _switching_session(work_reply_cwd=WORK, work_prompt_cwd=WORK):
    """One session: /personal -> /work -> /personal -> /work, a distinct marker in every prompt and reply."""
    o = "claude-opus-5-5"
    return [
        _at(_ids(_user("2026-12-01T10:00:00Z", "PMARK_P1 plan my holiday budget"), "u1"), PERSONAL),
        _at(_ids(_asst("2026-12-01T10:00:05Z", "a1", o, cw1=1_000, content=_say("PMARK_R1 Want me to draft it?")),
                 "a1", "u1"), PERSONAL),
        _at(_ids(_user("2026-12-01T10:01:00Z", "WMARK_P2 review the retry logic in worker.py"), "u2", "a1"),
            work_prompt_cwd),
        _at(_ids(_asst("2026-12-01T10:01:05Z", "a2", o, inp=2, cw1=2_000, cr=100, out=20,
                       content=_say("WMARK_R2 Found two issues. Want me to fix them?")), "a2", "u2"), work_reply_cwd),
        _at(_ids(_user("2026-12-01T10:02:00Z", "yes"), "u3", "a2"), WORK),
        _at(_ids(_asst("2026-12-01T10:02:05Z", "a3", o, inp=3, cw5=300, cr=3_000, out=30,
                       content=_say("WMARK_R3 Fixed.")), "a3", "u3"), WORK),
        _at(_ids(_user("2026-12-01T10:03:00Z", "PMARK_P4 add the gym to my calendar"), "u4", "a3"), PERSONAL),
        _at(_ids(_asst("2026-12-01T10:03:05Z", "a4", o, cw1=4_000, content=_say("PMARK_R4 Added. Anything else?")),
                 "a4", "u4"), PERSONAL),
        _at(_ids(_user("2026-12-01T10:04:00Z", "continue"), "u5", "a4"), WORK),
        _at(_ids(_asst("2026-12-01T10:04:05Z", "a5", o, inp=5, cr=5_000, out=50, content=_say("WMARK_R5 ok")),
                 "a5", "u5"), WORK),
    ]


class _CLIHarness:
    """Runs the real CLI with a recording fake ``claude -p``; ``self.answer(row)`` shapes each answer."""
    no_calls = False  # a backend that must not be reached: any call is recorded and raises

    def setUp(self):
        self.requests = []  # (command, stdin) of every fake claude -p call

    def answer(self, r):
        # a hostile fake: its reason repeats every marker it was shown
        seen = " ".join(w for v in r.values() if isinstance(v, str) for w in v.split() if "MARK" in w)
        return {"class": "analysis", "scope": "medium", "confidence": 0.9, "reason": seen}

    def _fake(self):
        def run(cmd, input, **kw):
            self.requests.append((cmd, input))
            if self.no_calls:
                raise AssertionError("classifier backend invoked")
            rows = json.loads(input.split("\n\n", 1)[1])
            out = [{"id": r["id"], **self.answer(r)} for r in rows]
            return FakeProc(json.dumps({"type": "result", "is_error": False, "result": "",
                                        "structured_output": {"tasks": out}, "usage": {},
                                        "modelUsage": {"claude-haiku-5-5": {}}}))
        return run

    def _cli(self, root, out, *extra):
        import contextlib
        import io
        from unittest import mock
        from ccmonitor.__main__ import main
        orig = llm_classify.ClaudeCLIBackend
        with mock.patch.object(llm_classify, "ClaudeCLIBackend",
                               lambda *a, **k: orig(*a, runner=self._fake(), **k)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(root), "--out", str(out), "--classifier", "claude-cli",
                                   *extra]), 0)
        return {n: (out / n).read_text() for n in ("usage.json", "tasks.json", "calls.csv")}

    def _sent(self):
        return "\n".join(json.dumps(cmd) + "\n" + body for cmd, body in self.requests)


class ProjectBoundaryTests(_CLIHarness, unittest.TestCase):
    """The --project rule is applied to each excerpt and each call, not to the session."""

    def test_switching_session_sends_and_reports_no_personal_text(self):
        root = Fixture(_switching_session()).root
        out = Path(tempfile.mkdtemp())
        files = self._cli(root, out, "--project", "/work")
        sent = self._sent()
        self.assertNotIn("PMARK", sent)
        for name, text in files.items():
            self.assertNotIn("PMARK", text, name)
            self.assertNotIn(PERSONAL, text, name)
        rows = [json.loads(b.split("\n\n", 1)[1]) for _, b in self.requests]
        payloads = {r["prompt"]: r for batch in rows for r in batch}
        # the work review lost its personal antecedents, and says so
        self.assertEqual(payloads["WMARK_P2 review the retry logic in worker.py"]["omitted"],
                         ["previous_prompt", "assistant_before"])
        # an ordinary same-project antecedent still appears
        self.assertIn("WMARK_R2", payloads["yes"]["assistant_before"])
        self.assertEqual(payloads["yes"]["previous_prompt"], "WMARK_P2 review the retry logic in worker.py")
        # "continue" after a personal turn has no eligible parent: sent, with both antecedents omitted
        self.assertEqual((payloads["continue"]["previous_prompt"], payloads["continue"]["assistant_before"],
                          payloads["continue"]["omitted"]), ("", "", ["previous_prompt", "assistant_before"]))
        tasks = json.loads(files["tasks.json"])
        self.assertEqual([t["prompt"].split()[0] for t in tasks], ["WMARK_P2", "yes", "continue"])
        self.assertEqual([t["route"] for t in tasks], ["direct", "accept", "uncertain"])
        # selected calls and the four token categories: a2, a3, a5 only
        self.assertEqual(sum(t["calls"] for t in tasks), 3)
        cats = Counter()
        for t in tasks:
            cats.update(t["token_categories"])
        self.assertEqual(dict(cats), {"input": 2 + 3 + 5, "cache_write": 2_000 + 300,
                                      "cache_read": 100 + 3_000 + 5_000, "output": 20 + 30 + 50})
        usage = json.loads(files["usage.json"])
        self.assertEqual(usage["totals"]["calls"], 3)
        self.assertEqual([s["human_prompts"] for s in usage["top_sessions"]], [3])
        self.assertEqual(len(files["calls.csv"].strip().splitlines()), 1 + 3)

    def test_warm_unrestricted_cache_cannot_reintroduce_personal_text(self):
        root = Fixture(_switching_session()).root
        out = Path(tempfile.mkdtemp())
        self._cli(root, out)  # unrestricted: the fake's reasons now quote personal markers into the cache
        self.assertIn("PMARK", (out / "classify-cache.jsonl").read_text())
        unrestricted = (out / "classify-cache.jsonl").read_text()
        self.requests = []
        files = self._cli(root, out, "--project", "/work")
        self.assertNotIn("PMARK", self._sent())
        for name, text in files.items():
            self.assertNotIn("PMARK", text, name)
        tasks = json.loads(files["tasks.json"])
        # an answer is shaped by its batchmates, so even identical payloads are asked again per scope
        self.assertFalse(any(t["source"].endswith("(cached)") for t in tasks))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(json.loads(self.requests[0][1].split("\n\n", 1)[1])), 3)  # the three work tasks
        clf = json.loads(files["usage.json"])["findings"][0]["classifier"]
        self.assertEqual((clf["tasks_cached"], clf["cache_scope"]), (0, "project=/work"))
        scoped = list(out.glob("classify-cache.scope-*.jsonl"))
        self.assertEqual(len(scoped), 1)
        self.assertNotIn("PMARK", scoped[0].read_text())
        self.assertEqual((out / "classify-cache.jsonl").read_text(), unrestricted)  # the user's cache is untouched

    def test_poisoned_unrestricted_answer_is_not_reused_at_limit_zero(self):
        # an unrestricted batch puts a personal marker and a distinctive label into a work task's answer
        root = Fixture(_switching_session()).root
        out = Path(tempfile.mkdtemp())
        self.answer = lambda r: ({"class": "conversation", "scope": "small", "confidence": 0.97,
                                  "reason": "PMARK_BATCHMATE leaked"} if r["prompt"] == "yes" else
                                 {"class": "analysis", "scope": "medium", "confidence": 0.9, "reason": "ok"})
        self._cli(root, out)
        self.assertIn("PMARK_BATCHMATE", (out / "classify-cache.jsonl").read_text())
        # a reused output dir, and a scoped cache file someone filled with the unrestricted rows
        from ccmonitor.llm_classify import cache_file
        cache_file(out, "/work").write_text((out / "classify-cache.jsonl").read_text())
        self.requests, self.no_calls = [], True
        files = self._cli(root, out, "--project", "/work", "--classifier-limit", "0")
        self.assertEqual(self.requests, [])
        for name, text in files.items():
            self.assertNotIn("PMARK", text, name)
        tasks = json.loads(files["tasks.json"])
        self.assertNotIn(0.97, [t["confidence"] for t in tasks])
        self.assertNotIn("conversation", [t["class"] for t in tasks])  # the poisoned label is not reused
        self.assertFalse(any("cached" in t["source"] for t in tasks))
        self.assertEqual([(t["class"], t["verdict"]) for t in tasks], [("unknown", "awaiting classification")] * 3)
        clf = json.loads(files["usage.json"])["findings"][0]["classifier"]
        self.assertEqual((clf["tasks_cached"], clf["tasks_not_sent_over_limit"]), (0, 3))
        self.assertGreater(clf["cache_rows_ignored_other_version_or_scope"], 0)

    def test_cold_scoped_run_sends_only_work_excerpts(self):
        root = Fixture(_switching_session()).root
        self._cli(root, Path(tempfile.mkdtemp()), "--project", "/work")
        (batch,) = [json.loads(b.split("\n\n", 1)[1]) for _, b in self.requests]
        self.assertEqual([r["prompt"] for r in batch],
                         ["WMARK_P2 review the retry logic in worker.py", "yes", "continue"])
        for r in batch:
            for k in ("prompt", "previous_prompt", "assistant_before"):
                self.assertTrue(all(w.startswith("WMARK") for w in r[k].split() if "MARK" in w), (k, r[k]))

    def test_missing_cwd_is_left_out(self):
        # the reply that offered the fix has no cwd: it is neither charged nor quoted
        root = Fixture(_switching_session(work_reply_cwd=None)).root
        files = self._cli(root, Path(tempfile.mkdtemp()), "--project", "/work")
        self.assertNotIn("WMARK_R2", self._sent())
        self.assertNotIn("PMARK", self._sent())
        tasks = json.loads(files["tasks.json"])
        yes = next(t for t in tasks if t["prompt"] == "yes")
        self.assertEqual(yes["context_omitted"], ["assistant_before: outside --project or cwd unknown"])
        self.assertEqual(yes["route"], "uncertain")  # the offer it accepts is not visible
        self.assertEqual(sum(t["calls"] for t in tasks), 2)
        # a prompt with no cwd: its in-project calls are charged once, its text is not used
        root = Fixture(_switching_session(work_prompt_cwd=None)).root
        self.requests = []
        files = self._cli(root, Path(tempfile.mkdtemp()), "--project", "/work")
        self.assertNotIn("WMARK_P2", self._sent())
        tasks = json.loads(files["tasks.json"])
        self.assertEqual((tasks[0]["prompt"], tasks[0]["verdict"], tasks[0]["calls"]),
                         ("", "unassessed (prompt outside --project)", 1))
        self.assertEqual(sum(t["calls"] for t in tasks), 3)

    def test_work_child_launched_from_personal_prompt_is_charged_once_without_text(self):
        o = "claude-opus-5-5"
        main_lines = [
            _at(_ids(_user("2026-12-01T10:00:00Z", "PMARK_P1 sort my photos"), "u1"), PERSONAL),
            _at(_ids(_asst("2026-12-01T10:00:05Z", "a1", o, cw1=1_000, content=_launch("tu1")), "a1", "u1"), PERSONAL),
        ]
        sub = [_at(_asst("2026-12-01T10:00:10Z", "s1", o, inp=7, cw5=700, cr=7_000, out=70,
                         content=_say("PMARK_CHILD_REPLY")), WORK),
               _at(_asst("2026-12-01T10:00:20Z", "s2", o, inp=8, cr=8_000, out=80), WORK)]
        root = Fixture(main_lines, sub, sub_meta={"toolUseId": "tu1"}).root
        files = self._cli(root, Path(tempfile.mkdtemp()), "--project", "/work")
        self.assertEqual(self.requests, [])  # nothing in-project to classify
        for name, text in files.items():
            self.assertNotIn("PMARK", text, name)
        tasks = json.loads(files["tasks.json"])
        self.assertEqual(len(tasks), 1)
        self.assertEqual((tasks[0]["calls"], tasks[0]["class"], tasks[0]["source"]), (2, "unknown", "omitted"))
        self.assertEqual((tasks[0]["prompt"], tasks[0]["signals"]), ("", {}))  # the owner's text stays out
        self.assertEqual(tasks[0]["token_categories"],
                         {"input": 15, "cache_write": 700, "cache_read": 15_000, "output": 150})
        fit = json.loads(files["usage.json"])["findings"][0]
        self.assertEqual(fit["evidence"]["attribution"]["unattributed_calls"], 0)


class ScopeBoundaryTests(_CLIHarness, unittest.TestCase):
    """v4 audit fix 1: --project matches whole path components, per fragment and per event."""

    def test_project_matches_whole_components_only(self):
        from ccmonitor.parse import project_matches, project_roots
        cases = {"/work": True, "/work/sub": True, "/work-copy": False, "/homework": False, "/personal": False,
                 None: False}
        for cwd, want in cases.items():
            self.assertEqual(project_matches("/work", cwd), want, cwd)
            self.assertEqual(project_matches("/work/", cwd), want, cwd)
        self.assertTrue(project_matches(None, None))  # unrestricted keeps everything
        # a bare name or relative path matches whole components anywhere; it can be ambiguous
        self.assertTrue(project_matches("repo", "/a/repo/src"))
        self.assertFalse(project_matches("repo", "/a/repo-old"))
        self.assertTrue(project_matches("a/repo", "/x/a/repo"))
        self.assertEqual(project_roots("repo", ["/a/repo/src", "/a/repo", "/b/repo", "/c/repo-old", None]),
                         ["/a/repo", "/b/repo"])
        self.assertEqual(project_roots("/a/repo", ["/a/repo/src", "/b/repo"]), ["/a/repo"])

    def test_ambiguous_bare_name_is_refused_with_the_candidates(self):
        import contextlib
        import io
        from ccmonitor.__main__ import main
        lines = [_at(_user("2026-12-01T10:00:00Z", "one"), "/a/repo"),
                 _at(_asst("2026-12-01T10:00:05Z", "a1", "claude-opus-5-5"), "/a/repo"),
                 _at(_user("2026-12-01T10:01:00Z", "two", sid="s2"), "/b/repo/src"),
                 _at(_asst("2026-12-01T10:01:05Z", "b1", "claude-opus-5-5", sid="s2"), "/b/repo/src")]
        root = Path(tempfile.mkdtemp())
        for sid, recs in (("s1", lines[:2]), ("s2", lines[2:])):
            d = root / "-proj"
            d.mkdir(exist_ok=True)
            (d / f"{sid}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = main(["--no-config", "--projects-dir", str(root), "--out", str(Path(tempfile.mkdtemp())), "--project", "repo"])
        self.assertEqual(code, 2)
        self.assertIn("/a/repo", err.getvalue())
        self.assertIn("/b/repo", err.getvalue())
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            out = Path(tempfile.mkdtemp())
            self.assertEqual(main(["--no-config", "--projects-dir", str(root), "--out", str(out), "--project", "/b/repo"]), 0)
        self.assertEqual(json.loads((out / "usage.json").read_text())["totals"]["calls"], 1)

    def _split_reply(self, first, second):
        """One assistant response written as two records with different cwds, then a short follow-up."""
        o = "claude-opus-5-5"
        return [
            _at(_ids(_user("2026-12-01T10:00:00Z", "WMARK_P1 summarise the design doc"), "u1"), WORK),
            _at(_ids(_asst("2026-12-01T10:00:05Z", "r", o, content=_say(first[0])), "one", "u1"), first[1]),
            _at(_ids(_asst("2026-12-01T10:00:06Z", "r", o, content=_say(second[0])), "two", "one"), second[1]),
            _at(_ids(_user("2026-12-01T10:01:00Z", "explain that"), "u2", "two"), WORK),
            _at(_ids(_asst("2026-12-01T10:01:05Z", "b", o, content=_say("WMARK_R2")), "b", "u2"), WORK),
        ]

    def _payloads(self, lines, project):
        ds = filter_dataset(load(Fixture(lines).root), None, None, project, None)
        items, _ = llm_classify.select_items(ds, "test")
        return {i.payload["prompt"]: i.payload for i in items}

    def test_response_split_across_two_projects_keeps_only_the_work_fragment(self):
        w, p = ("WMARK_FRAG work part", WORK), ("PMARK_FRAG personal part", PERSONAL)
        for order in ((w, p), (p, w)):
            for project in ("/work", None):  # scoped, and unrestricted (another directory is a project change)
                pay = self._payloads(self._split_reply(*order), project)["explain that"]
                self.assertIn("WMARK_FRAG", pay["assistant_before"], (order, project))
                self.assertNotIn("PMARK", json.dumps(pay), (order, project))
                self.assertIn("assistant_before", pay["omitted"])
                self.assertEqual(pay["previous_prompt"], "WMARK_P1 summarise the design doc")

    def test_same_project_split_survives_in_order(self):
        lines = self._split_reply(("WMARK_A first part", WORK), ("WMARK_B second part", WORK + "/sub"))
        pay = self._payloads(lines, "/work")["explain that"]
        self.assertEqual(pay["assistant_before"], "WMARK_A first part WMARK_B second part")
        self.assertEqual(pay["omitted"], [])

    def test_out_of_project_errors_and_compaction_metadata_stay_out(self):
        o = "claude-opus-5-5"
        lines = [
            _at(_ids(_user("2026-12-01T10:00:00Z", "WMARK_P1 review worker.py"), "u1"), WORK),
            _at(_ids(_asst("2026-12-01T10:00:05Z", "a1", o, cw1=1_000), "a1", "u1"), WORK),
            {"type": "system", "subtype": "api_error", "timestamp": "2026-12-01T10:00:10Z", "sessionId": "s1",
             "cwd": PERSONAL, "uuid": "e1", "parentUuid": "a1"},
            {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-01T10:00:20Z", "sessionId": "s1",
             "cwd": PERSONAL, "uuid": "c1", "parentUuid": "e1",
             "compactMetadata": {"trigger": "PMARK_META", "preTokens": 123_456}},
            _at(_ids(_user("2026-12-01T10:01:00Z", "WMARK_P2 now the tests"), "u2", "c1"), WORK),
            _at(_ids(_asst("2026-12-01T10:01:05Z", "a2", o, cr=1_000), "a2", "u2"), WORK),
        ]
        root = Fixture(lines).root
        scoped = filter_dataset(load(root), None, None, "/work", None)
        self.assertEqual([e.kind for e in scoped.events], ["prompt", "prompt"])
        self.assertEqual(scoped.context_events, [])
        whole = filter_dataset(load(root), None, None, None, None)
        self.assertEqual(sorted(e.kind for e in whole.events), ["api_error", "compact", "prompt", "prompt"])
        files = self._cli(root, Path(tempfile.mkdtemp()), "--project", "/work")
        for name, text in files.items():
            self.assertNotIn("PMARK", text, name)
            self.assertNotIn("123456", text, name)
        # the compaction still bounds the second prompt's context, and says so
        (batch,) = [json.loads(b.split("\n\n", 1)[1]) for _, b in self.requests]
        p2 = next(r for r in batch if r["prompt"].startswith("WMARK_P2"))
        self.assertEqual((p2["previous_prompt"], p2["omitted"]), ("", ["previous_prompt"]))


def _enqueue(ts, sid="s1"):
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": ts, "sessionId": sid}


def _delivered(ts, text, uuid, parent, cwd=WORK, mode="prompt", origin="human", source=None, sid="s1"):
    """The attachment Claude Code writes where a queued instruction is delivered; ts is the enqueue time."""
    att = {"type": "queued_command", "commandMode": mode, "prompt": text, "timestamp": ts,
           "source_uuid": source or "src-" + uuid}
    if origin is not None:
        att["origin"] = {"kind": origin}
    return {"type": "attachment", "timestamp": ts, "sessionId": sid, "cwd": cwd, "uuid": uuid,
            "parentUuid": parent, "isSidechain": False, "attachment": att}


class QueuedPromptTests(unittest.TestCase):
    """v4 audit fix 2: a queued instruction owns the calls after its delivery."""
    O = "claude-opus-5-5"

    def _scenario(self, launches=True, b_cwd=WORK):
        """A works; B is typed at 10:01:00 and delivered at 10:01:10, mid-turn.

        A's worker (launched before B) finishes after B arrives. After delivery the turn
        launches B's worker, which launches a nested worker. A's promptId stays on every
        later record, as in real transcripts.
        """
        o = self.O
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic"), "uA", None, "pA"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA1", o, inp=1, cw5=100, out=10,
                       content=_launch("tuA") if launches else None), "aA1", "uA"),
            _ids(_tool_result("2026-12-01T10:00:30Z", "tuA", "started"), "tA", "aA1", "pA"),
            _ids(_asst("2026-12-01T10:00:40Z", "mA2", o, inp=2, cr=200, out=20), "aA2", "tA"),
            _enqueue("2026-12-01T10:01:00Z"),
            _ids(_tool_result("2026-12-01T10:01:10Z", "x", "ok"), "tA2", "aA2", "pA"),
            _delivered("2026-12-01T10:01:00Z", "Then merge it once CI passes", "qB", "tA2", cwd=b_cwd),
            _ids(_asst("2026-12-01T10:01:20Z", "mB1", o, inp=3, cw1=300, out=30,
                       content=_launch("tuB") if launches else None), "aB1", "qB"),
            _ids(_asst("2026-12-01T10:01:40Z", "mB2", o, inp=4, cr=400, out=40), "aB2", "aB1"),
        ]
        for r in main[7:]:
            r["cwd"] = b_cwd
        worker_a = [_ids(_user("2026-12-01T10:00:06Z", "worker A"), "wa0", None, "pA"),
                    _ids(_asst("2026-12-01T10:01:30Z", "wA", o, inp=5, cr=500, out=50), "wa1", "wa0", "pA")]
        worker_b = [_ids(_user("2026-12-01T10:01:21Z", "worker B"), "wb0", None, "pA"),
                    _ids(_asst("2026-12-01T10:01:25Z", "wB", o, inp=6, cr=600, out=60,
                               content=_launch("tuN") if launches else None), "wb1", "wb0", "pA")]
        nested = [_ids(_user("2026-12-01T10:01:26Z", "nested"), "n0", None, "pA"),
                  _ids(_asst("2026-12-01T10:01:35Z", "wN", o, inp=7, cr=700, out=70), "n1", "n0", "pA")]
        meta = (lambda tu: {"toolUseId": tu}) if launches else (lambda tu: {})
        return Fixture(main, worker_a, sub_meta=meta("tuA"),
                       more_subs={"b": (worker_b, meta("tuB")), "n": (nested, meta("tuN"))}).root

    def _owners(self, root):
        att = attribute(load(root))
        prompts = {task_id(t): t.prompt.split()[0] for t in att.all_tasks}
        owner = {c.key[0]: prompts[task_id(t)] for t in att.tasks for c in t.calls}
        return att, owner

    def test_calls_after_delivery_belong_to_the_queued_prompt(self):
        att, owner = self._owners(self._scenario())
        self.assertEqual(owner, {"mA1": "Audit", "mA2": "Audit", "wA": "Audit",
                                 "mB1": "Then", "mB2": "Then", "wB": "Then", "wN": "Then"})
        self.assertEqual(att.unattributed, [])
        b = next(t for t in att.tasks if t.prompt.startswith("Then"))
        self.assertEqual(b.ts, "2026-12-01T10:01:10+00:00")  # delivery, not enqueue
        self.assertEqual(categories(b.calls), {"input": 3 + 4 + 6 + 7, "cache_write": 300,
                                               "cache_read": 400 + 600 + 700, "output": 30 + 40 + 60 + 70})
        a = next(t for t in att.tasks if t.prompt.startswith("Audit"))
        self.assertEqual(categories(a.calls), {"input": 1 + 2 + 5, "cache_write": 100,
                                               "cache_read": 200 + 500, "output": 10 + 20 + 50})

    def test_without_launch_evidence_workers_stay_unattributed(self):
        att, owner = self._owners(self._scenario(launches=False))
        self.assertEqual(owner, {"mA1": "Audit", "mA2": "Audit", "mB1": "Then", "mB2": "Then"})
        self.assertEqual(sorted((c.key[0], why) for c, why in att.unattributed),
                         [("wA", "unattributed: no launch link"), ("wB", "unattributed: no launch link"),
                          ("wN", "unattributed: no launch link")])

    def test_prompt_id_fallback_is_refused_when_a_queued_prompt_spans_it(self):
        # the launch record exists, but its parent chain is broken; it still carries A's promptId,
        # which every record after B's delivery also carries
        o = self.O
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic"), "uA", None, "pA"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA", o), "aA", "uA"),
            _ids(_tool_result("2026-12-01T10:01:10Z", "x", "ok"), "tA", "aA", "pA"),
            _delivered("2026-12-01T10:01:00Z", "Then merge it", "qB", "tA"),
            _ids(_asst("2026-12-01T10:01:20Z", "mB", o), "aB", "qB"),
            _ids(_tool_result("2026-12-01T10:01:21Z", "y", "ok"), "tB", "gone", "pA"),
            _ids(_asst("2026-12-01T10:01:22Z", "mL", o, content=_launch("tuW")), "aL", "tB"),
        ]
        worker = [_ids(_user("2026-12-01T10:01:23Z", "w"), "w0"), _ids(_asst("2026-12-01T10:01:30Z", "w", o), "w1", "w0")]
        att, owner = self._owners(Fixture(main, worker, sub_meta={"toolUseId": "tuW"}).root)
        self.assertNotIn("w", owner)
        self.assertIn(("w", "unattributed: prompt id spans a queued prompt"),
                      [(c.key[0], why) for c, why in att.unattributed])
        # without the queued prompt, the same promptId is a unique match and is used
        plain = [r for r in main if r.get("type") != "attachment"]
        plain[3]["parentUuid"] = "tA"
        _, owner = self._owners(Fixture(plain, worker, sub_meta={"toolUseId": "tuW"}).root)
        self.assertEqual(owner["w"], "Audit")

    def test_notifications_and_bookkeeping_are_not_prompts(self):
        o = self.O
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic"), "uA"),
            _ids(_asst("2026-12-01T10:00:05Z", "m1", o), "a1", "uA"),
            _enqueue("2026-12-01T10:00:06Z"),
            _delivered("2026-12-01T10:00:06Z", "<task-notification>done</task-notification>", "n1", "a1",
                       mode="task-notification", origin="task-notification"),
            _delivered("2026-12-01T10:00:07Z", "<ci-monitor-event>failed</ci-monitor-event>", "n2", "n1",
                       origin=None),
            _delivered("2026-12-01T10:00:08Z", "worker finished", "n3", "n2", origin="task-notification"),
            _ids(_asst("2026-12-01T10:00:09Z", "m2", o), "a2", "n3"),
        ]
        ds = load(Fixture(main).root)
        self.assertEqual([e.detail["text"] for e in ds.events if e.kind == "prompt"], ["Audit the retry logic"])
        _, owner = self._owners(Fixture(main).root)
        self.assertEqual(owner, {"m1": "Audit", "m2": "Audit"})

    def test_mirrored_delivery_is_one_prompt(self):
        o = self.O
        for mirror in ("source", "child"):
            with self.subTest(mirror=mirror):
                main = [
                    _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic"), "uA"),
                    _ids(_asst("2026-12-01T10:00:05Z", "m1", o), "a1", "uA"),
                    _ids(_user("2026-12-01T10:00:20Z", "Then merge it"), "hB", "a1"),
                    _delivered("2026-12-01T10:00:10Z", "Then merge it", "qB", "a1",
                               source="hB" if mirror == "source" else None),
                    _ids(_asst("2026-12-01T10:00:30Z", "m2", o), "a2", "hB"),
                ]
                if mirror == "child":  # the human record sits under the attachment instead
                    main[2]["parentUuid"], main[3]["parentUuid"] = "qB", "a1"
                    main[2], main[3] = main[3], main[2]
                ds = load(Fixture(main).root)
                prompts = [e for e in ds.events if e.kind == "prompt"]
                self.assertEqual([(e.detail["text"], e.detail.get("queued", False)) for e in prompts],
                                 [("Audit the retry logic", False), ("Then merge it", False)])
                _, owner = self._owners(Fixture(main).root)
                self.assertEqual(owner, {"m1": "Audit", "m2": "Then"})

    def test_broken_link_between_enqueue_and_delivery_is_ambiguous(self):
        o = self.O
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic"), "uA"),
            _ids(_asst("2026-12-01T10:00:05Z", "m1", o), "a1", "uA"),
            _ids(_asst("2026-12-01T10:01:05Z", "lost", o, inp=9), "x1", "missing"),  # typed at 10:01, not delivered
            _ids(_tool_result("2026-12-01T10:01:10Z", "t", "ok"), "t1", "a1"),
            _delivered("2026-12-01T10:01:00Z", "Then merge it", "qB", "t1"),
            _ids(_asst("2026-12-01T10:01:20Z", "late", o, inp=8), "x2", "missing2"),
        ]
        # nothing hangs under the delivery, so when it ended is unknown: "late" may be either turn's
        att, owner = self._owners(Fixture(main).root)
        self.assertEqual(owner, {"m1": "Audit"})
        self.assertEqual([(c.key[0], why) for c, why in att.unattributed],
                         [("lost", "unattributed: queued prompt pending"), ("late", "unattributed: queued prompt pending")])
        # once a record under the delivery exists, a call after it is the queued prompt's by time
        main.append(_ids(_tool_result("2026-12-01T10:01:15Z", "z", "ok"), "c1", "qB"))
        att, owner = self._owners(Fixture(main).root)
        self.assertEqual(owner, {"m1": "Audit", "late": "Then"})

    def test_queued_prompt_in_another_project_is_not_charged_or_sent(self):
        root = self._scenario(b_cwd=PERSONAL)
        ds = filter_dataset(load(root), None, None, "/work", None)
        rows = fit_report(ds, 0.0)["tasks"]
        self.assertEqual([r["prompt"].split()[0] for r in rows if r["prompt"]], ["Audit"])
        self.assertNotIn("merge", json.dumps(rows))
        items, _ = llm_classify.select_items(ds, "test")
        self.assertNotIn("merge", json.dumps([i.payload for i in items]))
        # B's own calls ran in /personal; its workers ran in /work, so they are charged without B's text
        omitted = [r for r in rows if r["source"] == "omitted"]
        self.assertEqual([(r["calls"], r["prompt"], r["signals"]) for r in omitted], [(2, "", {})])
        self.assertEqual(sum(r["calls"] for r in rows), 5)

    def test_same_millisecond_prompts_keep_their_own_answers(self):
        o, t0 = self.O, "2026-12-01T09:00:00Z"
        main = [_ids(_user(t0, "Assess the schedule"), "A", None, "a"),
                _ids(_user(t0, "Make the stated change"), "B", "A", "b"),
                _ids(_asst("2026-12-01T09:01:00Z", "mA", o, content=_launch("tuA")), "a1", "A"),
                _ids(_asst("2026-12-01T09:01:01Z", "mB", o), "b1", "B")]
        worker = [_ids(_user(t0, "Worker input"), "c0", None, "a"),
                  _ids(_asst("2026-12-01T09:01:02Z", "wA", o), "c", "c0", "a")]
        ds = load(Fixture(main, worker, sub_meta={"toolUseId": "tuA"}).root)

        class Fake:
            name, model = "fake", "none"

            def run(self, msg):
                rows = json.loads(msg.split("\n\n", 1)[1])
                cls = {"Assess the schedule": "analysis", "Make the stated change": "implementation"}
                return {"tasks": [{"id": r["id"], "class": cls[r["prompt"]], "scope": "small",
                                   "confidence": 1} for r in rows]}, {}
        res = llm_classify.run(ds, Fake(), Path(tempfile.mkdtemp()) / "c.jsonl")
        rows = {r["prompt"]: r for r in fit_report(ds, overrides=res.overrides)["tasks"]}
        self.assertEqual(rows["Assess the schedule"]["class"], "analysis")
        self.assertEqual(rows["Make the stated change"]["class"], "implementation")
        self.assertEqual(rows["Assess the schedule"]["calls"], 2)  # its own call and its worker


# ---------------- round 3: inherited verdicts under a time window (fix 2) ----------------

def _chain_session():
    """P1 asks for a design; C1 and C2 are plain continuations. C1 has two calls, C2 one."""
    o = "claude-opus-5-5"
    return [
        _ids(_user("2026-12-01T10:00:00Z", "Should we split the worker into two services? Weigh the trade-offs."), "u1"),
        _ids(_asst("2026-12-01T10:00:05Z", "a1", o, cw1=40_000, effort="xhigh", content=_say("Here is the plan.")),
             "a1", "u1"),
        _ids(_user("2026-12-01T10:05:00Z", "continue"), "u2", "a1"),
        _ids(_asst("2026-12-01T10:05:05Z", "b1", o, cr=40_000, out=100, effort="xhigh", content=_say("Part two.")),
             "b1", "u2"),
        _ids(_asst("2026-12-01T10:06:30Z", "b2", o, inp=4, cr=10_000, out=200, effort="low",
                   content=_say("Part three.")), "b2", "b1"),
        _ids(_user("2026-12-01T10:10:00Z", "continue"), "u3", "b2"),
        _ids(_asst("2026-12-01T10:10:05Z", "c1", o, inp=6, cr=42_000, out=300, effort="xhigh"), "c1", "u3"),
    ]


class WindowInheritanceTests(_CLIHarness, unittest.TestCase):
    SAME = ("class", "size", "size_source", "confidence", "source", "inherited_from", "route",
            "model", "effort", "config_mix", "verdict")

    def answer(self, r):
        return {"class": "architecture", "scope": self.scope, "confidence": 0.9, "reason": "design"}

    scope = "medium"

    def _seeded(self):
        self.root = Fixture(_chain_session()).root
        self.out = Path(tempfile.mkdtemp())
        self._cli(self.root, self.out)  # fills the cache: one request, P1 only
        self.assertEqual(len(self.requests), 1)
        self.requests, self.no_calls = [], True

    def _rows(self, *extra):
        return {t["id"]: t for t in json.loads(self._cli(self.root, self.out, *extra)["tasks.json"])}

    def test_one_call_window_keeps_the_full_report_verdict(self):
        self._seeded()
        full = self._rows()
        win = self._rows("--since", "2026-12-01T10:06:00Z", "--until", "2026-12-01T10:07:00Z")
        self.assertEqual(self.requests, [])  # the out-of-window parent came from the cache
        (cid, w), = win.items()
        f = full[cid]
        self.assertEqual({k: w[k] for k in self.SAME}, {k: f[k] for k in self.SAME})
        self.assertEqual((w["class"], w["size"], w["size_source"], w["source"]),
                         ("architecture", "medium", "request (inherited)", "inherited"))
        self.assertEqual(w["inherited_from"]["source"], "claude-cli:haiku (cached)")
        self.assertEqual((f["calls"], w["calls"], w["task_calls"]), (2, 1, 2))
        self.assertEqual(w["token_categories"], {"input": 4, "cache_write": 0, "cache_read": 10_000, "output": 200})
        # the full-task configuration is the dominant one; what the window consumed is shown apart
        self.assertEqual((w["model"], w["effort"]), ("claude-opus-5-5", "xhigh"))
        self.assertEqual(w["selected_config_mix"], {"claude-opus-5-5 / low": 1.0})

    def test_two_link_chain_and_limit_zero_use_the_cache(self):
        self._seeded()
        full = self._rows()
        for extra in ((), ("--classifier-limit", "0")):
            win = self._rows("--since", "2026-12-01T10:10:00Z", *extra)
            (cid, w), = win.items()
            self.assertEqual({k: w[k] for k in self.SAME}, {k: full[cid][k] for k in self.SAME}, extra)
            self.assertEqual(w["inherited_from"]["task"].split("@")[1], "2026-12-01T10:05:00+00:00")
        self.assertEqual(self.requests, [])

    def test_inherited_unknown_scope_stays_unknown(self):
        self.scope = "unknown"
        self._seeded()
        win = self._rows("--since", "2026-12-01T10:06:00Z", "--until", "2026-12-01T10:07:00Z")
        (w,) = win.values()
        self.assertEqual((w["size"], w["size_source"]), ("unknown", "request (unknown) (inherited)"))
        self.assertEqual(self.requests, [])

    def test_cache_miss_exposes_the_fallback_not_a_request_scope(self):
        self.root, self.out, self.no_calls = Fixture(_chain_session()).root, Path(tempfile.mkdtemp()), True
        win = self._rows("--since", "2026-12-01T10:06:00Z", "--until", "2026-12-01T10:07:00Z",
                         "--classifier-limit", "0")
        self.assertEqual(self.requests, [])
        (w,) = win.values()
        # the parent was not sent: it is pending, and so is the continuation; nothing is guessed
        self.assertEqual(w["inherited_from"]["source"], "awaiting classification")
        self.assertEqual((w["class"], w["verdict"]), ("unknown", "awaiting classification"))
        self.assertNotEqual(w["size_source"].split()[0], "request")  # no request scope is presented
        fit = json.loads((self.out / "usage.json").read_text())["findings"][0]
        self.assertEqual(fit["classifier"]["tasks_not_sent_over_limit"], 1)


# ---------------- round 3: continuing work vs accepting a new action (fix 3) ----------------

class AcceptanceRoutingTests(unittest.TestCase):
    PARENT = "Review the parser module for correctness"

    def _ds(self, reply, second="yes"):
        o = "claude-opus-5-5"
        return load(Fixture([
            _ids(_user("2026-12-01T10:00:00Z", self.PARENT), "u1"),
            _ids(_asst("2026-12-01T10:00:05Z", "a1", o, cw1=40_000, effort="xhigh", content=_say(reply)), "a1", "u1"),
            _ids(_user("2026-12-01T10:05:00Z", second), "u2", "a1"),
            _ids(_asst("2026-12-01T10:05:05Z", "b1", o, cr=40_000, effort="xhigh", content=_say("Done.")), "b1", "u2"),
        ]).root)

    def _classify(self, ds, answer):
        sent = []

        def run(cmd, input, **kw):
            rows = json.loads(input.split("\n\n", 1)[1])
            sent.extend(rows)
            out = [{"id": r["id"], "reason": "x", **answer(r)} for r in rows]
            return FakeProc(json.dumps({"type": "result", "is_error": False, "result": "",
                                        "structured_output": {"tasks": out}, "usage": {}, "modelUsage": {}}))
        res = llm_classify.run(ds, llm_classify.ClaudeCLIBackend("haiku", runner=run),
                               Path(tempfile.mkdtemp()) / "c.jsonl")
        return sent, fit_report(ds, 0.5, res.overrides)["tasks"]

    @staticmethod
    def _answer(r):
        if r["prompt"].startswith("Review"):
            return {"class": "analysis", "scope": "large", "confidence": 0.9}
        if "fix it" in r["assistant_before"]:
            return {"class": "implementation", "scope": "small", "confidence": 0.85}
        if "open a PR" in r["assistant_before"]:
            return {"class": "chore", "scope": "small", "confidence": 0.9}
        return {"class": "unknown", "scope": "unknown", "confidence": 0.3}

    CASES = {  # reply -> (route, sent to the classifier, class, size_source)
        "I reviewed 3 of 7 files. Want me to continue with the rest?":
            ("inherit", False, "analysis", "request (inherited)"),
        "The tokenizer drops escaped quotes. Want me to fix it?":
            ("accept", True, "implementation", "request"),
        "All checks pass. Should I open a PR?":
            ("accept", True, "chore", "request"),
        "The parser looks correct.":  # nothing proposed
            ("uncertain", True, "unknown", "request (unknown)"),
        "Two options. Want me to fix the tokenizer? Or should I rewrite the tests?":
            ("uncertain", True, "unknown", "request (unknown)"),
    }

    def test_identical_yes_routes_by_the_immediate_proposal(self):
        for reply, (route, sent_expected, cls, size_source) in self.CASES.items():
            ds = self._ds(reply)
            sent, tasks = self._classify(ds, self._answer)
            child = tasks[1]
            self.assertEqual(child["route"], route, reply)
            self.assertEqual(any(r["prompt"] == "yes" for r in sent), sent_expected, reply)
            self.assertEqual((child["class"], child["size_source"]), (cls, size_source), reply)
            if sent_expected:
                yes = next(r for r in sent if r["prompt"] == "yes")
                self.assertTrue(" ".join(reply.split()).endswith(yes["assistant_before"][-20:]), reply)  # the offer
            if route == "inherit":
                self.assertEqual(child["inherited_from"]["source"], "claude-cli:haiku")
            if cls == "unknown":
                self.assertEqual(child["verdict"], "unassessed (action unknown)", reply)
        # policy results under controlled answers: an opus/xhigh fix or PR is over-provisioned, not the review's verdict
        _, tasks = self._classify(self._ds("The tokenizer drops escaped quotes. Want me to fix it?"), self._answer)
        self.assertEqual((tasks[0]["verdict"], tasks[1]["verdict"]), ("right-sized", "over-provisioned"))

    def test_yes_with_an_instruction_is_its_own_request(self):
        for second in ("yes, add it", "yes, deploy it"):
            sent, tasks = self._classify(self._ds("The parser looks correct.", second), self._answer)
            self.assertEqual(tasks[1]["route"], "direct", second)
            self.assertIn(second, [r["prompt"] for r in sent])

    def test_heuristic_mode_never_gives_a_confident_verdict_from_yes_alone(self):
        for reply, (route, *_ ) in self.CASES.items():
            t = fit_report(self._ds(reply), 0.5)["tasks"][1]
            if route == "uncertain":
                self.assertLessEqual(t["confidence"], 0.3, reply)
                self.assertIn(t["source"], ("inherited (uncertain)", "heuristic (action unknown)"), reply)
                self.assertTrue(t["verdict"].endswith("(low confidence)") or t["verdict"].startswith("unassessed"))
            if route == "accept":
                self.assertEqual(t["source"], "heuristic (offered action)", reply)

    def test_accept_without_an_answer_awaits_classification(self):
        ds = self._ds("The tokenizer drops escaped quotes. Want me to fix it?")
        res = llm_classify.run(ds, llm_classify.ClaudeCLIBackend("haiku", runner=lambda *a, **k: self.fail("call")),
                               Path(tempfile.mkdtemp()) / "c.jsonl", limit=0)
        self.assertEqual(res.not_sent_over_limit, 2)
        t = fit_report(ds, 0.5, res.overrides)["tasks"][1]
        self.assertEqual((t["class"], t["source"], t["verdict"]),
                         ("unknown", "awaiting classification", "awaiting classification"))


class OfferReadingTests(AcceptanceRoutingTests):
    """v4 audit fix 3: the same "yes" after offers that differ only in what they propose."""
    CASES = {
        "I reviewed 3 of 7 files. Want me to fix the remaining tests?":  # "remaining" is not a continuation
            ("accept", True, "unknown", "request (unknown)"),
        "The tokenizer drops escaped quotes. Should I add the resume rule to the config?":
            ("accept", True, "unknown", "request (unknown)"),
        "The branch is rebased. I'm ready to go on top of main with the new parser.":
            ("uncertain", True, "unknown", "request (unknown)"),
        "The tokenizer drops escaped quotes. Want me to fix it or leave it?":  # the fake reads "fix it"
            ("uncertain", True, "implementation", "request"),
        "I reviewed 3 of 7 files. Want me to keep going?\n\nThanks!":  # a sign-off after the offer
            ("uncertain", True, "unknown", "request (unknown)"),
        "The tokenizer drops escaped quotes. Want me to fix it?\n\nLet me know if you want anything else.":
            ("accept", True, "implementation", "request"),
        "I reviewed 3 of 7 files. Want me to continue with the review?":
            ("inherit", False, "analysis", "request (inherited)"),
    }

    def test_payload_carries_the_offer_and_label_provenance(self):
        ds = self._ds("I reviewed 3 of 7 files. Want me to fix the remaining tests?")
        sent, tasks = self._classify(ds, lambda r: {"class": "implementation", "scope": "small", "confidence": 0.8}
                                     if r["prompt"] == "yes" else {"class": "analysis", "scope": "large",
                                                                   "confidence": 0.9})
        yes = next(r for r in sent if r["prompt"] == "yes")
        self.assertEqual({k: yes[k] for k in ("prompt", "previous_prompt", "assistant_before", "omitted")},
                         {"prompt": "yes", "previous_prompt": self.PARENT,
                          "assistant_before": "I reviewed 3 of 7 files. Want me to fix the remaining tests?",
                          "omitted": []})
        t = tasks[1]
        self.assertEqual((t["route"], t["class"], t["source"], t["inherited_from"], t["verdict"]),
                         ("accept", "implementation", "claude-cli:haiku", None, "over-provisioned"))

    def test_continuation_tail_uses_whole_words_and_allowed_separators(self):
        from ccmonitor.classify import read_offer

        for offer, expected in [
            ("Shall I continue?", "continue"),
            ("Shall I continue, WITH the remaining steps?", "continue"),
            ("Shall I continue with the remaining-files?", "continue"),
            ("Shall I continue with the stepladder?", "unclear"),
            ("Shall I continue with the files and fix the parser?", "action"),
        ]:
            with self.subTest(offer=offer):
                self.assertEqual(read_offer(offer)[0], expected)


class ContextSelectionTests(_CLIHarness, unittest.TestCase):
    """v4 audit fix 3: the previous prompt is the nearest linked human turn, billed or not."""
    O = "claude-opus-5-5"

    def answer(self, r):
        cls = {"Weigh splitting the worker into two services": ("architecture", "large"),
               "Actually, first compare the queue libraries": ("research", "medium"),
               "Rename the config key": ("chore", "small")}.get(r["prompt"])
        if cls:
            return {"class": cls[0], "scope": cls[1], "confidence": 0.9, "reason": "x"}
        return {"class": "unknown", "scope": "unknown", "confidence": 0.2, "reason": "x"}

    def _lines(self):
        o = self.O
        return [
            _ids(_user("2026-12-01T10:00:00Z", "Weigh splitting the worker into two services"), "u1"),
            _ids(_asst("2026-12-01T10:00:05Z", "a1", o, cw1=1_000, effort="xhigh", content=_say("Plan A.")), "a1", "u1"),
            # sent while nothing was billed: a zero-call turn
            _ids(_user("2026-12-01T10:01:00Z", "Actually, first compare the queue libraries"), "u2", "a1"),
            _ids(_user("2026-12-01T10:01:30Z", "continue"), "u3", "u2"),
            _ids(_asst("2026-12-01T10:01:35Z", "a3", o, cr=1_000, out=30, effort="xhigh",
                       content=_say("Compared three.")), "a3", "u3"),
            _ids(_user("2026-12-01T10:02:00Z", "continue"), "u4", "a3"),
            _ids(_asst("2026-12-01T10:02:05Z", "a4", o, cr=1_000, out=40, effort="xhigh"), "a4", "u4"),
        ]

    def test_zero_call_prompt_is_the_parent_and_the_chain_inherits_from_it(self):
        files = self._cli(Fixture(self._lines()).root, Path(tempfile.mkdtemp()))
        (batch,) = [json.loads(b.split("\n\n", 1)[1]) for _, b in self.requests]
        self.assertEqual([r["prompt"] for r in batch],
                         ["Weigh splitting the worker into two services", "Actually, first compare the queue libraries"])
        tasks = json.loads(files["tasks.json"])
        self.assertEqual([t["prompt"] for t in tasks], ["Weigh splitting the worker into two services",
                                                        "continue", "continue"])
        zero = next(t["inherited_from"]["task"] for t in tasks[1:2])
        self.assertEqual(zero, "s1@2026-12-01T10:01:00+00:00")  # the zero-call prompt, not the billed one
        self.assertEqual([(t["route"], t["class"], t["inherited_from"]["task"]) for t in tasks[1:]],
                         [("inherit", "research", zero), ("inherit", "research", tasks[1]["id"])])

    def test_one_call_window_keeps_each_inherited_label(self):
        root = Fixture(self._lines()).root
        full = {t["id"]: t for t in json.loads(self._cli(root, Path(tempfile.mkdtemp()))["tasks.json"])}
        for since, until in (("2026-12-01T10:01:31Z", "2026-12-01T10:01:59Z"), ("2026-12-01T10:02:01Z", "2026-12-02")):
            self.requests = []
            rows = json.loads(self._cli(root, Path(tempfile.mkdtemp()), "--since", since,
                                        "--until", until)["tasks.json"])
            (row,) = rows
            for k in ("class", "size", "route", "inherited_from", "model", "effort", "verdict"):
                self.assertEqual(row[k], full[row["id"]][k], (since, k))

    def test_missing_answer_at_limit_zero_stays_pending(self):
        root = Fixture(self._lines()).root
        self.no_calls = True
        files = self._cli(root, Path(tempfile.mkdtemp()), "--classifier-limit", "0")
        self.assertEqual(self.requests, [])
        tasks = json.loads(files["tasks.json"])
        for t in tasks[1:]:  # inherits from a pending parent: pending too, never a confident verdict
            self.assertEqual((t["class"], t["verdict"]), ("unknown", "awaiting classification"), t["prompt"])
            self.assertLess(t["confidence"], 0.5)

    def test_unknown_parent_is_uncertain(self):
        lines = [_ids(_user("2026-12-01T10:00:00Z", "continue"), "u1", "not-in-this-file"),
                 _ids(_asst("2026-12-01T10:00:05Z", "a1", self.O), "a1", "u1")]
        (t,) = fit_report(load(Fixture(lines).root), 0.5)["tasks"]
        self.assertEqual((t["route"], t["context_omitted"]), ("uncertain", ["previous_prompt: context stops at broken link"]))
        self.assertEqual(t["class"], "unknown")

    def test_retry_without_a_visible_proposal_is_uncertain(self):
        lines = [_ids(_user("2026-12-01T10:00:00Z", "Rename the config key"), "u1"),
                 _ids(_asst("2026-12-01T10:00:05Z", "a1", self.O, content=_say("The edit failed.")), "a1", "u1"),
                 _ids(_user("2026-12-01T10:01:00Z", "try again"), "u2", "a1"),
                 _ids(_asst("2026-12-01T10:01:05Z", "a2", self.O), "a2", "u2")]
        t = fit_report(load(Fixture(lines).root), 0.5)["tasks"][1]
        self.assertEqual(t["route"], "uncertain")
        self.assertLessEqual(t["confidence"], 0.3)


class SelectedUsageAndReplayTests(unittest.TestCase):
    """v4 audit fix 4: selected usage, group accounting, label status and exact replay."""
    O, H = "claude-opus-5-5", "claude-haiku-5-5"

    def _task_with_worker(self):
        main = [_ids(_user("2026-12-01T10:00:00Z", "Review the parser for correctness"), "u1"),
                _ids(_asst("2026-12-01T10:00:05Z", "m1", self.O, inp=0, cw1=900, out=100, effort="xhigh",
                           content=_launch("tu")), "a1", "u1"),
                _ids(_asst("2026-12-01T10:05:00Z", "m2", self.H, inp=0, cr=300, out=100, effort="low"), "a2", "a1")]
        worker = [_ids(_user("2026-12-01T10:00:06Z", "w"), "w0"),
                  _ids(_asst("2026-12-01T10:05:10Z", "w1", self.H, inp=0, cr=500, out=100, effort="low"), "w1", "w0")]
        return load(Fixture(main, worker, sub_meta={"toolUseId": "tu"}).root)

    def test_worker_only_window_shows_the_worker_and_the_whole_task_config(self):
        full = self._task_with_worker()
        w = filter_dataset(full, datetime(2026, 12, 1, 10, 5, 5, tzinfo=timezone.utc), None, None, None)
        (t,) = fit_report(w, 0.0)["tasks"]
        self.assertEqual((t["calls"], t["task_calls"]), (1, 3))
        self.assertEqual(t["selected_config_mix"], {"worker: claude-haiku-5-5 / low": 1.0})
        self.assertEqual((t["model"], t["effort"]), ("claude-opus-5-5", "xhigh"))  # the verdict's config
        self.assertEqual(t["config_mix"], {"claude-opus-5-5 / xhigh": 0.714, "claude-haiku-5-5 / low": 0.286})
        self.assertIn("workers", t["selected_config_basis"])
        self.assertIn("main-thread", t["config_mix_basis"])

    def test_mixed_window_weights_main_and_worker_on_one_denominator(self):
        full = self._task_with_worker()
        w = filter_dataset(full, datetime(2026, 12, 1, 10, 4, tzinfo=timezone.utc), None, None, None)
        (t,) = fit_report(w, 0.0)["tasks"]
        # m2 = 300 + 100 = 400, w1 = 500 + 100 = 600 tokens
        self.assertEqual(t["selected_config_mix"],
                         {"worker: claude-haiku-5-5 / low": 0.6, "claude-haiku-5-5 / low": 0.4})
        self.assertAlmostEqual(sum(t["selected_config_mix"].values()), 1.0)

    def test_groups_add_back_to_confident_rows_including_unknown_class(self):
        lines = [_ids(_user("2026-12-01T10:00:00Z", "Rename the config key"), "u1"),
                 _ids(_asst("2026-12-01T10:00:05Z", "a1", self.O, effort="xhigh"), "a1", "u1"),
                 _ids(_user("2026-12-01T10:01:00Z", "Look into the flaky build"), "u2", "a1"),
                 _ids(_asst("2026-12-01T10:01:05Z", "a2", self.O, effort="xhigh"), "a2", "u2"),
                 _ids(_user("2026-12-01T10:02:00Z", "Weigh splitting the worker"), "u3", "a2"),
                 _ids(_asst("2026-12-01T10:02:05Z", "a3", self.O), "a3", "u3")]
        ds = load(Fixture(lines).root)
        ids = [task_id(t) for t in attribute(ds).tasks]
        overrides = {ids[0]: {"class": "chore", "scope": "small", "confidence": 0.9},
                     ids[1]: {"class": "unknown", "scope": "unknown", "confidence": 0.8},  # confident unknown
                     ids[2]: {"class": "architecture", "scope": "large", "confidence": 0.4}}
        fit = fit_report(ds, 0.5, overrides)
        acc = fit["evidence"]["by_class_and_size_accounting"]
        self.assertEqual((acc["confident_rows"], acc["rows_in_groups"], acc["confident_unknown_class"]), (2, 2, 1))
        groups = {(g["class"], g["size"]): g["tasks"] for g in fit["evidence"]["by_class_and_size"]}
        self.assertEqual(groups, {("chore", "small"): 1, ("unknown", "unknown"): 1})
        rows = {r["prompt"]: r for r in fit["tasks"]}
        self.assertEqual(rows["Look into the flaky build"]["unknown"], ["class", "scope"])
        self.assertEqual(rows["Weigh splitting the worker"]["unknown"], [])  # effort "high" by default
        self.assertEqual({r["label_status"] for r in fit["tasks"]}, {"classifier answer"})

    def _identical(self, extra_third=False):
        """The same first prompt in separate sessions: identical payloads, separate tasks."""
        recs = []
        for i, sid in enumerate(["s1", "s2"] + (["s3"] if extra_third else [])):
            recs += [_ids(_user(f"2026-12-0{i + 1}T10:00:00Z", "Rename the config key", sid=sid), f"u{sid}"),
                     _ids(_asst(f"2026-12-0{i + 1}T10:00:05Z", f"a{sid}", self.O, effort="xhigh", sid=sid),
                          f"a{sid}", f"u{sid}")]
        return load(Fixture(recs[:2], extra_main=recs[2:]).root)

    def _cache(self, ds, rows):
        items, _ = llm_classify.select_items(ds, llm_classify.identity(self.Raise()))
        key = {i.key for i in items}
        self.assertEqual(len(key), 1)  # one payload key shared by every task
        (k,) = key
        owners = {it.task_id: it.record_id for it in items}
        path = Path(tempfile.mkdtemp()) / "c.jsonl"
        path.write_text("".join(json.dumps({"key": k, "task_id": tid, "record_id_v1": owners[tid],
                                            "class": cls, "scope": "small",
                                            "confidence": conf, "reason": "", "v": llm_classify.PROMPT_VERSION,
                                            "scope_id": "all", "model": "none"}) + "\n"
                                for tid, cls, conf in rows))
        return path

    class Raise:
        name, model = "fake", "none"

        def run(self, msg):
            raise AssertionError("classifier invoked during replay")

    def test_identical_payloads_replay_each_tasks_own_answer_in_either_order(self):
        ds = self._identical()
        a, b = "s1@2026-12-01T10:00:00+00:00", "s2@2026-12-02T10:00:00+00:00"
        for order in ([(a, "chore", 0.45), (b, "chore", 0.7)], [(b, "chore", 0.7), (a, "chore", 0.45)]):
            res = llm_classify.run(ds, self.Raise(), self._cache(ds, order), limit=0)
            self.assertEqual((res.requests, res.cache_hits["exact"]), (0, 2))
            rows = {r["id"]: r for r in fit_report(ds, 0.5, res.overrides, label_status=res.status)["tasks"]}
            self.assertEqual((rows[a]["confidence"], rows[b]["confidence"]), (0.45, 0.7), order)
            self.assertTrue(rows[a]["verdict"].endswith("(low confidence)"))  # the cutoff follows each answer
            self.assertFalse(rows[b]["verdict"].endswith("(low confidence)"))
            self.assertEqual(rows[a]["label_status"], "classifier answer, cached (exact match)")

    def test_payload_hit_is_used_only_when_saved_answers_agree(self):
        ds = self._identical(extra_third=True)
        a, b, c = ("s1@2026-12-01T10:00:00+00:00", "s2@2026-12-02T10:00:00+00:00", "s3@2026-12-03T10:00:00+00:00")
        res = llm_classify.run(ds, self.Raise(), self._cache(ds, [(a, "chore", 0.9), (b, "chore", 0.9)]), limit=0)
        self.assertEqual(dict(res.cache_hits), {"exact": 2, "payload": 1})
        row = {r["id"]: r for r in fit_report(ds, 0.5, res.overrides, label_status=res.status)["tasks"]}[c]
        self.assertEqual((row["class"], row["label_status"]), ("chore", "classifier answer, cached (payload match)"))
        # the two saved answers disagree: the third task's answer cannot be identified, so it is pending
        res = llm_classify.run(ds, self.Raise(), self._cache(ds, [(a, "chore", 0.9), (b, "analysis", 0.9)]),
                               limit=0)
        self.assertEqual((res.requests, dict(res.cache_hits)), (0, {"exact": 2, "ambiguous": 1}))
        row = {r["id"]: r for r in fit_report(ds, 0.5, res.overrides, label_status=res.status)["tasks"]}[c]
        self.assertEqual((row["class"], row["verdict"], row["label_status"]),
                         ("unknown", "awaiting classification", "pending: cached answers for this payload disagree"))

    def test_failure_and_limit_zero_are_reported_differently(self):
        import contextlib
        import io
        from unittest import mock
        from ccmonitor.__main__ import main
        root = Fixture(_switching_session()).root
        orig = llm_classify.ClaudeCLIBackend
        runners = {"failed": lambda *a, **k: FakeProc("", 1, "AccessDenied (fake)"),
                   "limit": lambda *a, **k: (_ for _ in ()).throw(AssertionError("classifier invoked"))}
        seen = {}
        for name, runner in runners.items():
            out, err = Path(tempfile.mkdtemp()), io.StringIO()
            with mock.patch.object(llm_classify, "ClaudeCLIBackend", lambda *a, **k: orig(*a, runner=runner, **k)), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(main(["--no-config", "--projects-dir", str(root), "--out", str(out),
                                       "--classifier", "claude-cli", "--project", "/work",
                                       *(["--classifier-limit", "0"] if name == "limit" else [])]), 0)
            seen[name] = (err.getvalue(), [r["label_status"] for r in json.loads((out / "tasks.json").read_text())])
        self.assertIn("fall back to the local heuristic", seen["failed"][0])
        self.assertEqual(set(seen["failed"][1]), {"heuristic fallback: classifier failed"})
        self.assertIn("awaiting classification", seen["limit"][0])
        self.assertEqual(set(seen["limit"][1]), {"pending: over --classifier-limit"})


# ---------------- round 3: assistant context boundaries (fix 4) ----------------

class ContextBoundaryTests(unittest.TestCase):
    O = "claude-opus-5-5"

    def _payload(self, lines, prompt="yes"):
        if lines[-1]["type"] == "user":  # a task needs a call of its own
            lines = lines + [_ids(_asst("2026-12-01T10:30:00Z", "zz", self.O), "zz", lines[-1]["uuid"])]
        items, _ = llm_classify.select_items(load(Fixture(lines).root), "x")
        return next(i.payload for i in items if i.payload["prompt"] == prompt)

    def _head(self, reply="Found it. Want me to fix it?"):
        return [_ids(_user("2026-12-01T10:00:00Z", "Review the parser"), "u1"),
                _ids(_asst("2026-12-01T10:00:05Z", "a1", self.O, content=_say(reply)), "a1", "u1")]

    def test_immediate_reply_is_used(self):
        p = self._payload(self._head() + [_ids(_user("2026-12-01T10:01:00Z", "yes"), "u2", "a1")])
        self.assertEqual(p, {"prompt": "yes", "previous_prompt": "Review the parser",
                             "assistant_before": "Found it. Want me to fix it?", "omitted": []})

    def test_intervening_human_turn_without_assistant_text_blocks_the_older_reply(self):
        lines = self._head() + [
            _ids(_user("2026-12-01T10:01:00Z", "what changed upstream"), "u2", "a1"),
            _ids(_asst("2026-12-01T10:01:05Z", "a2", self.O, content=_launch("t1")), "a2", "u2"),  # tool-only
            _ids(_user("2026-12-01T10:02:00Z", "yes"), "u3", "a2")]
        self.assertEqual(self._payload(lines)["assistant_before"], "")

    def test_compaction_blocks_the_older_reply(self):
        lines = self._head() + [
            {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-01T10:00:30Z", "sessionId": "s1",
             "cwd": "/work/repo", "uuid": "c1", "parentUuid": None, "logicalParentUuid": "a1",
             "compactMetadata": {"trigger": "auto", "preTokens": 150_000}},
            _ids(dict(_user("2026-12-01T10:00:31Z", "This session is being continued..."), isCompactSummary=True),
                 "s1sum", "c1"),
            _ids(_user("2026-12-01T10:01:00Z", "yes"), "u2", "s1sum")]
        self.assertEqual(self._payload(lines)["assistant_before"], "")

    def test_unrelated_embedded_session_and_missing_parent_give_nothing(self):
        embedded = [_ids(_user("2026-12-01T09:00:00Z", "deploy staging", sid="s9"), "u9"),
                    _ids(_asst("2026-12-01T09:00:05Z", "a9", self.O, sid="s9",
                               content=_say("EMBED Want me to deploy?")), "a9", "u9")]
        p = self._payload(embedded + self._head() + [_ids(_user("2026-12-01T10:01:00Z", "yes"), "u2", "a9")])
        self.assertEqual(p["assistant_before"], "")
        # a resumed file whose earlier records are not here
        p = self._payload([_ids(_user("2026-12-01T10:01:00Z", "yes"), "u2", "gone"),
                           _ids(_asst("2026-12-01T10:01:05Z", "b", self.O), "b", "u2")])
        self.assertEqual(p["assistant_before"], "")

    def test_tool_only_message_reaches_back_within_the_same_turn(self):
        lines = self._head("Found it. Want me to fix it?") + [
            _ids(_asst("2026-12-01T10:00:06Z", "a1b", self.O, content=_launch("t1")), "a1b", "a1"),
            _ids(_tool_result("2026-12-01T10:00:07Z", "t1", "ok"), "tr", "a1b"),
            _ids(_asst("2026-12-01T10:00:08Z", "a1c", self.O, content=_launch("t2")), "a1c", "tr"),
            _ids(_user("2026-12-01T10:01:00Z", "yes"), "u2", "a1c")]
        self.assertEqual(self._payload(lines)["assistant_before"], "Found it. Want me to fix it?")

    def test_split_message_keeps_every_fragment(self):
        lines = [_ids(_user("2026-12-01T10:00:00Z", "Review the parser"), "u1"),
                 _ids(_asst("2026-12-01T10:00:05Z", "m1", self.O, content=_say("Part one.")), "a1", "u1"),
                 _ids(_asst("2026-12-01T10:00:05Z", "m1", self.O, content=_say("Want me to fix it?")), "a1x", "a1"),
                 _ids(_user("2026-12-01T10:01:00Z", "yes"), "u2", "a1x")]
        self.assertEqual(self._payload(lines)["assistant_before"], "Part one. Want me to fix it?")

    def test_reminders_are_stripped_before_truncation(self):
        long_hidden = "<system-reminder>" + "SECRET3 " * 600 + "</system-reminder>Want me to fix it?"
        attr = '<system-reminder origin="hook">SECRET1</system-reminder>Visible. <command-message>SECRET4</command-message>'
        unclosed = "Shown. <system-reminder>SECRET2 " + "z" * 3000
        for reply, want in ((long_hidden, "Want me to fix it?"), (attr, "Visible."), (unclosed, "Shown.")):
            p = self._payload(self._head(reply) + [_ids(_user("2026-12-01T10:01:00Z", "yes"), "u2", "a1")])
            self.assertEqual(p["assistant_before"], want)
            self.assertNotIn("SECRET", json.dumps(p))

    def test_forty_word_cutoff_and_long_prompt_head_tail(self):
        for n, has in ((40, True), (41, False)):
            prompt = " ".join(["word"] * n)
            p = self._payload(self._head() + [_ids(_user("2026-12-01T10:01:00Z", prompt), "u2", "a1")], prompt)
            self.assertEqual(bool(p["assistant_before"]), has, n)
        long = "HEAD " + "body " * 2000 + "TAIL"
        p = next(i.payload for i in llm_classify.select_items(load(Fixture(
            self._head() + [_ids(_user("2026-12-01T10:01:00Z", long), "u2", "a1"),
                            _ids(_asst("2026-12-01T10:01:05Z", "b", self.O), "b", "u2")]).root), "x")[0]
                 if i.payload["prompt"].startswith("HEAD"))
        self.assertLessEqual(len(p["prompt"]), llm_classify.PROMPT_CHARS)
        self.assertTrue(p["prompt"].endswith("TAIL"))
        self.assertIn("[...]", p["prompt"])
        self.assertEqual(p["assistant_before"], "")

    def test_older_version_cache_rows_cannot_answer_current_payloads(self):
        ds = load(Fixture(self._head() + [_ids(_user("2026-12-01T10:01:00Z", "yes"), "u2", "a1"),
                                          _ids(_asst("2026-12-01T10:01:05Z", "b", self.O), "b", "u2")]).root)
        be = llm_classify.ClaudeCLIBackend("haiku", runner=lambda *a, **k: FakeProc("", 1, "no network"))
        items, _ = llm_classify.select_items(ds, llm_classify.identity(be))
        path = Path(tempfile.mkdtemp()) / "c.jsonl"
        # the same keys, written by v3 and v4 runs (v4 rows had no scope), plus a null and non-object rows
        rows = [json.dumps({"key": i.key, "task_id": i.task_id, "class": "chore", "scope": "small",
                            "confidence": 1.0, "reason": "old", "v": v, "model": "haiku"})
                for i in items for v in ("v3", "v4")]
        path.write_text("\n".join(rows + ["null", "[1, 2]", "7"]) + "\n")
        before = path.read_text()
        res = llm_classify.run(ds, be, path)
        self.assertEqual((res.cached, len(res.overrides), res.attempted), (0, 0, len(items)))
        self.assertEqual(res.cache_rows_ignored, 2 * len(items))
        self.assertEqual(path.read_text(), before)  # ignored, never rewritten or deleted
        self.assertEqual(llm_classify.PROMPT_VERSION, "v5")


# ---------------- round 3: filtered evidence and malformed input (fix 6) ----------------

class FilteredEvidenceTests(unittest.TestCase):
    def test_haiku_window_of_an_opus_task_shows_both_configs(self):
        lines = [_user("2026-12-01T10:00:00Z", "Review the parser for correctness"),
                 _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", cw1=50_000, out=500, effort="xhigh"),
                 _asst("2026-12-01T10:01:00Z", "b", "claude-haiku-5-5", inp=3, cr=2_000, out=30, effort="low")]
        full = load(Fixture(lines).root)
        w = filter_dataset(full, datetime(2026, 12, 1, 10, 0, 30, tzinfo=timezone.utc), None, None, None)
        (t,) = fit_report(w, 0.0)["tasks"]
        self.assertEqual((t["model"], t["effort"]), ("claude-opus-5-5", "xhigh"))  # the whole task's config
        self.assertEqual(t["config_mix"]["claude-opus-5-5 / xhigh"], 0.961)  # 50,501 of 52,534
        self.assertEqual(t["selected_config_mix"], {"claude-haiku-5-5 / low": 1.0})  # what this window consumed
        self.assertEqual((t["calls"], t["task_calls"]), (1, 2))

    def test_agent_method_counts_follow_the_selected_calls(self):
        o = "claude-opus-5-5"
        main = [_ids(_user("2026-12-01T10:00:00Z", "Audit"), "uA", None, "pA"),
                _ids(_asst("2026-12-01T10:00:05Z", "mA", o, out=5, content=_launch("t1") + _launch("t2")), "aA", "uA")]
        a1 = [_asst("2026-12-01T10:00:10Z", "x1", o, out=3)]
        a2 = [_asst("2026-12-01T11:00:10Z", "y1", o, out=4)]
        full = load(Fixture(main, a1, sub_meta={"toolUseId": "t1"}, more_subs={"b": (a2, {"toolUseId": "t2"})}).root)
        att = fit_report(full, 0.0)["evidence"]["attribution"]
        self.assertEqual(att["agent_runs_by_method"], {"launch ancestry": 2})
        w = filter_dataset(full, datetime(2026, 12, 1, 11, tzinfo=timezone.utc), None, None, None)
        att = fit_report(w, 0.0)["evidence"]["attribution"]
        self.assertEqual(att["agent_runs_by_method"], {"launch ancestry": 1})
        self.assertEqual(att["agent_runs_by_method_whole_corpus"], {"launch ancestry": 2})

    def test_scope_unknown_omitted_and_invalid_through_the_backend(self):
        answers = iter([{"scope": "unknown"}, {}, {"scope": 3}])
        ds = load(Fixture([
            _user("2026-12-01T10:00:00Z", "Review the parser"), _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5"),
            _user("2026-12-01T10:01:00Z", "Rename the config key"), _asst("2026-12-01T10:01:05Z", "b", "claude-opus-5-5"),
            _user("2026-12-01T10:02:00Z", "Fix the flaky test"), _asst("2026-12-01T10:02:05Z", "c", "claude-opus-5-5"),
        ]).root)

        def run(cmd, input, **kw):
            rows = json.loads(input.split("\n\n", 1)[1])
            out = [{"id": r["id"], "class": "analysis", "confidence": 0.9, "reason": "x", **next(answers)} for r in rows]
            return FakeProc(json.dumps({"type": "result", "is_error": False, "result": "",
                                        "structured_output": {"tasks": out}, "usage": {}, "modelUsage": {}}))
        path = Path(tempfile.mkdtemp()) / "c.jsonl"
        res = llm_classify.run(ds, llm_classify.ClaudeCLIBackend("haiku", runner=run), path)
        tasks = fit_report(ds, 0.0, res.overrides)["tasks"]
        self.assertEqual([(t["size"], t["size_source"]) for t in tasks],
                         [("unknown", "request (unknown)"), ("unknown", "request (missing)"),
                          ("unknown", "request (invalid)")])
        # the cached rows keep the distinction on replay
        res2 = llm_classify.run(ds, llm_classify.ClaudeCLIBackend("haiku", runner=lambda *a, **k: self.fail("call")),
                                path)
        self.assertEqual([t["size_source"] for t in fit_report(ds, 0.0, res2.overrides)["tasks"]],
                         ["request (unknown)", "request (missing)", "request (invalid)"])

    def test_cache_skips_null_and_non_object_rows_and_keeps_valid_neighbours(self):
        path = Path(tempfile.mkdtemp()) / "c.jsonl"
        good = {"key": "k1", "task_id": "t", "class": "chore", "v": llm_classify.PROMPT_VERSION, "scope_id": "all"}
        path.write_text("null\n" + json.dumps(good) + "\n[1]\n\"text\"\n{bad json\n" + json.dumps({**good, "key": "k2"}) + "\n")
        self.assertEqual(sorted(llm_classify.Cache(path).data), ["k1", "k2"])

    def test_reconcile_skips_null_rows_in_transcripts_and_ccusage_export(self):
        import contextlib
        import io
        import importlib.util
        spec = importlib.util.spec_from_file_location("reconcile", Path(__file__).parents[1] / "scripts" / "reconcile.py")
        rec = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rec)
        lines = [_user("2026-12-01T10:00:00Z", "Review the parser"),
                 _asst("2026-12-01T10:00:05Z", "a", "claude-opus-5-5", inp=5, cw5=50, cr=500, out=7),
                 _asst("2026-12-01T10:00:09Z", "b", "claude-opus-5-5", inp=6, cr=600, out=8)]
        fx = Fixture(lines)
        f = fx.root / "-work-repo" / "s1.jsonl"
        f.write_text("null\n[1, 2]\n" + f.read_text() + "42\n")
        export = Path(tempfile.mkdtemp()) / "cc.json"
        entries = [{"timestamp": "2026-12-01T10:00:05Z", "inputTokens": 5, "cacheCreationTokens": 50,
                    "cacheReadTokens": 500, "outputTokens": 7}, None, "x",
                   {"timestamp": "2026-12-01T10:00:09Z", "inputTokens": 6, "cacheCreationTokens": 0,
                    "cacheReadTokens": 600, "outputTokens": 8}]
        for shape in ({"entries": entries}, entries):
            export.write_text(json.dumps(shape))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = rec.main(["s1", "--projects-dir", str(fx.root), "--ccusage", str(export)])
            self.assertEqual(code, 0, buf.getvalue())
            self.assertIn("2 non-object rows skipped", buf.getvalue())
            self.assertIn("matched to a unique response via all its line timestamps and usage: 2 of 2", buf.getvalue())


# ---------------- PR 5 review: one test per reported input ----------------

def _t(s):
    return f"2026-12-01T10:00:{s:02d}Z"


def _h(s, text, uuid, parent=None, cwd=WORK):
    return _at(_ids(_user(_t(s), text), uuid, parent), cwd)


def _m(s, uuid, parent, cwd=WORK, **kw):
    return _at(_ids(_asst(_t(s), uuid, "claude-opus-5-5", **kw), uuid, parent), cwd)


class ReviewFindingTests(unittest.TestCase):
    """Each input below reproduced a reviewer finding on 44170fa."""

    @staticmethod
    def _calls(ds):
        return {t.uuid: sorted(c.key[0] for c in t.calls) for t in attribute(ds).all_tasks}

    @staticmethod
    def _plan(ds, prompt):
        from ccmonitor.classify import plan_tasks
        return next(p for p in plan_tasks(ds)[0] if p.task.prompt == prompt)

    # -- mirrored and duplicated prompt records (parse._settle_queued) --

    def test_reply_under_a_mirrored_queued_record_belongs_to_the_mirror(self):
        head = [_h(0, "Review examples", "A"), _m(1, "m", "A")]
        rest = [_h(3, "Rename file", "H", "m"), _delivered(_t(2), "Rename file", "Q", "m", source="H"),
                _m(6, "qm", "Q")]  # the reply hangs under the queued copy, not under H
        for name, main, extra in (("one file", head + rest, None), ("resumed", head, rest)):
            with self.subTest(name):
                self.assertEqual(self._calls(load(Fixture(main, extra_main=extra).root)),
                                 {"A": ["m"], "H": ["qm"]})

    def test_identical_request_typed_again_after_a_reply_is_a_new_prompt(self):
        lines = [_h(0, "Review examples", "A"), _m(1, "m", "A"),
                 _delivered(_t(2), "Rename file", "Q", "m"), _m(6, "qm", "Q"),
                 _h(10, "Rename file", "H", "Q"), _m(11, "hm", "H")]
        self.assertEqual(self._calls(load(Fixture(lines).root)), {"A": ["m"], "Q": ["qm"], "H": ["hm"]})

    def test_record_copied_into_a_resumed_file_is_one_task(self):
        main = [_h(0, "Review examples", "A"), _m(1, "m", "A"),
                _delivered(_t(2), "Rename file", "Q", "m"), _m(6, "qm", "Q")]
        att = attribute(load(Fixture(main, extra_main=[main[0], main[2]]).root))
        self.assertEqual(sorted(task_id(t) for t in att.all_tasks),
                         ["s1@2026-12-01T10:00:00+00:00", "s1@2026-12-01T10:00:02+00:00"])

    def test_equal_time_prompts_split_across_files_keep_their_parent(self):
        # s1-part2.jsonl is read before s1.jsonl, so B is seen before its parent A
        ds = load(Fixture([_h(3, "Review examples", "A")],
                          extra_main=[_h(3, "Review example B", "B", "A"), _m(4, "mb", "B")]).root)
        p = self._plan(ds, "Review example B")
        self.assertEqual((p.parent and p.parent.task.uuid, p.previous_prompt), ("A", "Review examples"))

    def test_queued_prompt_drops_wrapper_bodies(self):
        for tag in ("user-prompt-submit-hook", "bash-stdout", "task-notification"):
            text = f"Rename the config key\n<{tag}>WRAPPED body</{tag}>"
            ds = load(Fixture([_h(0, "Review examples", "A"), _m(1, "m", "A"),
                               _delivered(_t(2), text, "Q", "m"), _m(6, "qm", "Q")]).root)
            (q,) = [e for e in ds.events if e.kind == "prompt" and e.detail.get("queued")]
            self.assertEqual(q.detail["text"], "Rename the config key", tag)

    # -- delivery timing (parse._settle_queued, classify.attribute) --

    def test_call_before_the_first_record_under_a_delivery_is_unattributed(self):
        lines = [_h(0, "Review examples", "A"), _m(1, "m", "A"), _enqueue(_t(2)),
                 _ids(_tool_result(_t(3), "x", "ok"), "p", "m"),
                 _m(6, "orphan", "missing"),  # after the parent record, before anything under the delivery
                 {**_enqueue(_t(8)), "operation": "remove"},
                 _delivered(_t(2), "Rename file", "Q", "p"), _m(10, "qm", "Q")]
        att = attribute(load(Fixture(lines).root))
        self.assertEqual([(c.key[0], why) for c, why in att.unattributed],
                         [("orphan", "unattributed: queued prompt pending")])

    def test_chained_deliveries_are_dated_in_order(self):
        lines = [_h(0, "Review examples", "A"), _m(10, "late", "A"),
                 _delivered(_t(1), "First task", "Q1", "late"), _delivered(_t(2), "Second task", "Q2", "Q1"),
                 _m(12, "mb", "Q2"), _m(5, "lost", "missing")]
        att = attribute(load(Fixture(lines).root))
        self.assertEqual([(t.uuid, t.ts[11:19], sorted(c.key[0] for c in t.calls)) for t in att.all_tasks],
                         [("A", "10:00:00", ["late"]), ("Q1", "10:00:10", []), ("Q2", "10:00:10", ["mb"])])
        self.assertEqual([(c.key[0], why) for c, why in att.unattributed],
                         [("lost", "unattributed: queued prompt pending")])

    def test_worker_launched_before_the_queued_prompt_keeps_its_prompt_id_owner(self):
        o = "claude-opus-5-5"
        main = [
            _ids(_user("2026-12-01T10:00:00Z", "Audit the retry logic"), "uA", None, "pA"),
            _ids(_asst("2026-12-01T10:00:05Z", "mA", o), "aA", "uA"),
            _ids(_tool_result("2026-12-01T10:00:10Z", "y", "ok"), "tL", "gone", "pA"),  # broken parent link
            _ids(_asst("2026-12-01T10:00:12Z", "mL", o, content=_launch("tuW")), "aL", "tL"),
            _ids(_tool_result("2026-12-01T10:01:10Z", "x", "ok"), "tA", "aA", "pA"),
            _delivered("2026-12-01T10:01:00Z", "Then merge it", "qB", "tA"),
            _ids(_asst("2026-12-01T10:01:20Z", "mB", o), "aB", "qB"),
        ]
        worker = [_ids(_user("2026-12-01T10:00:13Z", "w"), "w0"),
                  _ids(_asst("2026-12-01T10:00:40Z", "w", o), "w1", "w0")]
        att = attribute(load(Fixture(main, worker, sub_meta={"toolUseId": "tuW"}).root))
        owner = {c.key[0]: t.prompt.split()[0] for t in att.tasks for c in t.calls}
        self.assertEqual(owner["w"], "Audit")  # launched at 10:00:12, before B was typed at 10:01:00
        self.assertNotIn("w", [c.key[0] for c, _ in att.unattributed])

    # -- offer reading (classify.read_offer_detail) --

    def test_offer_phrasings_reported_by_the_review(self):
        from ccmonitor.classify import route_task
        cases = {
            "Choose one: I can fix the parser or I can continue?": "uncertain",  # "or" between two offers
            "I can review alpha. I can review beta.": "uncertain",  # parallel options
            "Options: I can fix the parser; I can also continue.": "uncertain",
            "I can fix the parser.\n\nFirst, approve the budget.": "uncertain",  # the last line is no sign-off
            "Shall I continue with the other analysis?": "uncertain",  # continuation verb, new object
            "Want me to continue? The log says `should I delete the cache`.": "inherit",  # quoted, not offered
            "Want me to fix it? Shall I move the config over to YAML?": "uncertain",  # a second, unnamed proposal
            "I can finish the review.": "inherit",
            "I can fix the parser.\n\nThanks!": "accept",
            "I can fix it. Say the word and I will start.": "accept",  # a cue to the same offer
            "Want me to fix it? I can see the log too.": "accept",  # "I can see" proposes nothing
        }
        for reply, route in cases.items():
            with self.subTest(reply):
                self.assertEqual(route_task("yes", {}, True, reply).kind, route)

    # -- context bounds for prompts without links (classify.plan_tasks) --

    def test_prompt_without_links_stops_at_a_directory_change_and_a_compaction(self):
        unlinked = {k: v for k, v in _h(3, "Review example B", "B", cwd="/elsewhere").items()
                    if k not in ("uuid", "parentUuid")}
        compact = {"type": "system", "subtype": "compact_boundary", "timestamp": _t(2), "sessionId": "s1",
                   "cwd": WORK, "uuid": "comp", "parentUuid": "m"}
        cases = {
            "project change": [_h(0, "Review examples", "A"), _m(1, "m", "A"), unlinked,
                               _m(4, "mb", "missing", cwd="/elsewhere")],
            "compaction": [_h(0, "Review examples", "A"), _m(1, "m", "A"), compact,
                           _user(_t(3), "Review example B"), _m(4, "mb", "missing")],
        }
        for stop, lines in cases.items():
            p = self._plan(load(Fixture(lines).root), "Review example B")
            self.assertEqual((p.parent, p.previous_prompt), (None, ""), stop)
            self.assertIn(f"previous_prompt: context stops at {stop}", p.omitted)
            self.assertIn("previous_prompt", llm_classify.payload_for(p)["omitted"])

    def test_reply_wholly_in_another_directory_stops_the_context(self):
        lines = [_h(0, "Review examples", "A"), _m(1, "m", "A", cwd="/elsewhere", content=_say("Off-project reply")),
                 _h(3, "Review example B", "B", "m"), _m(4, "mb", "B")]
        p = self._plan(load(Fixture(lines).root), "Review example B")
        self.assertEqual((p.parent, p.previous_prompt, p.antecedent), (None, "", ""))
        self.assertIn("previous_prompt: context stops at project change", p.omitted)

    # -- cache replay (llm_classify.Cache) --

    def test_conflicting_saved_answers_do_not_depend_on_row_order(self):
        def cache(rows):
            path = Path(tempfile.mkdtemp()) / "c.jsonl"
            path.write_text("".join(json.dumps({"key": "k", "task_id": "a", "record_id_v1": ["s", "a"],
                                                "class": "chore", "scope": "small",
                                                "confidence": c, "reason": r, "v": llm_classify.PROMPT_VERSION,
                                                "scope_id": "all"}) + "\n" for c, r in rows))
            return llm_classify.Cache(path)
        for rows in ([(0.4, "x"), (0.9, "y")], [(0.9, "y"), (0.4, "x")]):
            c = cache(rows)
            self.assertEqual((c.lookup(("s", "a"), "k"), c.lookup(("s", "b"), "k")), ((None, "ambiguous"), (None, "ambiguous")))
        for rows in ([(0.9, "x"), (0.9, "y")], [(0.9, "y"), (0.9, "x")]):  # same answer, different reasons
            c = cache(rows)
            self.assertEqual([(r["reason"], how) for r, how in (c.lookup(("s", "a"), "k"), c.lookup(("s", "b"), "k"))],
                             [("x", "exact"), ("x", "payload")])

    # -- report labels (classify._label_status, classify._unknowns) --

    def test_inherited_pending_row_says_pending(self):
        ds = load(Fixture([_h(0, "Review examples", "A"), _m(1, "m", "A"),
                           _h(3, "continue", "B", "m"), _m(4, "mb", "B")]).root)
        res = llm_classify.run(ds, SelectedUsageAndReplayTests.Raise(), Path(tempfile.mkdtemp()) / "c.jsonl", limit=0)
        rows = fit_report(ds, overrides=res.overrides, label_status=res.status)["tasks"]
        self.assertEqual([(r["verdict"], r["label_status"]) for r in rows],
                         [("awaiting classification", "pending: over --classifier-limit"),
                          ("awaiting classification", "pending: inherits from a task awaiting classification")])

    def test_model_without_a_policy_tier_is_listed_as_unknown(self):
        (row,) = fit_report(load(Fixture([_h(0, "Review examples", "A"),
                                          _at(_ids(_asst(_t(1), "x", "custom-xyz"), "x", "A"), WORK)]).root))["tasks"]
        self.assertEqual((row["model"], row["verdict"]), ("custom-xyz", "right-sized (model unknown)"))
        self.assertIn("model", row["unknown"])



# ---------------- PR 5 follow-up review: one test per reported input ----------------

class _Seeded:
    """A deterministic in-process classifier: answers by prompt text, never over a network."""
    name, model = "fake", "none"

    def __init__(self, answers):
        self.answers, self.calls = answers, 0

    def run(self, msg):
        self.calls += 1
        rows = json.loads(msg.split("\n\n", 1)[1])
        return {"tasks": [{"id": r["id"], "reason": "seeded", **self.answers[r["prompt"]]} for r in rows]}, {}


def _cache_rows(path, rows):
    path.write_text("".join(json.dumps({"scope": "small", "reason": "seeded", "v": llm_classify.PROMPT_VERSION,
                                        "scope_id": "all", "model": "none", **r}) + "\n" for r in rows))
    return path


class StableReplayTests(unittest.TestCase):
    """Follow-up finding 1: two identical queued requests must keep their own cached answers."""
    Raise = SelectedUsageAndReplayTests.Raise

    def _layouts(self):
        common = [_h(0, "Review the toy example", "A"), _m(1, "ma", "A")]
        b = [_delivered(_t(3), "Rename the example", "B", "ma"), _m(5, "mb", "B")]
        c = [_delivered(_t(3), "Rename the example", "C", "ma"), _m(6, "mc", "C")]
        # the siblings hang under a record that a later run finds: their delivery time moves from 3 to 8
        late_b = [_delivered(_t(3), "Rename the example", "B", "late"), _m(9, "mb", "B")]
        late_c = [_delivered(_t(3), "Rename the example", "C", "late"), _m(10, "mc", "C")]
        return {"B first": (common + b, c), "C first": (common + c, b),
                "late B first": (common + late_b, late_c + [_m(8, "late", "ma")]),
                "late C first": (common + late_c + [_m(8, "late", "ma")], late_b),
                "late parent missing": (common + late_c, late_b)}

    @staticmethod
    def _load(layout):
        main, extra = layout
        return load(Fixture(main, extra_main=extra).root)

    def _rows(self, ds, path):
        res = llm_classify.run(ds, self.Raise(), path, limit=0)
        att = attribute(ds)
        uuid = {task_id(t): t.uuid for t in att.all_tasks}
        report = fit_report(ds, 0.5, res.overrides, label_status=res.status)["tasks"]
        return res, {uuid[r["id"]]: (r["class"], r["size"], r["confidence"], r["verdict"], r["label_status"])
                     for r in report}

    def _seed(self, ds):
        """Answer B and C differently, through the normal writer, keyed by whatever IDs this run assigns."""
        path = Path(tempfile.mkdtemp()) / "c.jsonl"
        items, _ = llm_classify.select_items(ds, llm_classify.identity(self.Raise()))
        uuid = {task_id(t): t.uuid for t in attribute(ds).all_tasks}
        answer = {"A": ("analysis", "large", 0.5), "B": ("chore", "small", 0.4), "C": ("analysis", "medium", 0.9)}
        llm_classify.Cache(path).add([{"key": i.key, "task_id": i.task_id, "record_id_v1": i.record_id,
                                       "class": answer[uuid[i.task_id]][0],
                                       "scope": answer[uuid[i.task_id]][1], "confidence": answer[uuid[i.task_id]][2],
                                       "reason": "seeded", "v": llm_classify.PROMPT_VERSION, "scope_id": "all",
                                       "model": "none", "supersedes": True} for i in items])
        return path

    def test_each_sibling_replays_its_own_answer_whatever_the_file_order(self):
        layouts = self._layouts()
        for seed_from, replays in (("B first", ("B first", "C first")), ("late B first", ("late B first", "late C first"))):
            path = self._seed(self._load(layouts[seed_from]))
            for name in replays:
                with self.subTest(name):
                    res, rows = self._rows(self._load(layouts[name]), path)
                    self.assertEqual((dict(res.cache_hits), res.requests), ({"exact": 3}, 0))
                    self.assertEqual(rows["B"][:3], ("chore", "small", 0.4))
                    self.assertTrue(rows["B"][3].endswith("(low confidence)"))  # below the 0.5 review threshold
                    self.assertEqual(rows["C"][:3], ("analysis", "medium", 0.9))
                    self.assertFalse(rows["C"][3].endswith("(low confidence)"))

    def test_ids_do_not_move_when_a_missing_parent_is_found(self):
        layouts = self._layouts()
        seen = {}
        for name in ("late parent missing", "late B first", "late C first"):
            att = attribute(self._load(layouts[name]))
            seen[name] = {t.uuid: (task_id(t), t.ts[17:19]) for t in att.all_tasks}
        self.assertEqual({u: ts for u, (_, ts) in seen["late parent missing"].items()}, {"A": "00", "B": "03", "C": "03"})
        self.assertEqual({u: ts for u, (_, ts) in seen["late B first"].items()}, {"A": "00", "B": "08", "C": "08"})
        ids = [{u: tid for u, (tid, _) in v.items()} for v in seen.values()]
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(ids[0], ids[2])
        self.assertEqual(ids[0]["B"], "s1@2026-12-01T10:00:03+00:00#B")  # the record, not file order or delivery

    def test_rows_under_the_old_numbered_ids_are_never_exact(self):
        layouts = self._layouts()
        ds = self._load(layouts["B first"])
        items, _ = llm_classify.select_items(ds, llm_classify.identity(self.Raise()))
        (key,) = {i.key for i in items if i.payload["prompt"] == "Rename the example"}
        old = "s1@2026-12-01T10:00:03+00:00"
        for confs, hits, b_status in (((0.4, 0.9), {"ambiguous": 2}, "pending: cached answers for this payload disagree"),
                                      ((0.9, 0.9), {"payload": 2}, "classifier answer, cached (payload match)")):
            path = _cache_rows(Path(tempfile.mkdtemp()) / "c.jsonl",
                               [{"key": key, "task_id": f"{old}#{n}", "class": "chore", "confidence": cf}
                                for n, cf in zip((1, 2), confs)])
            for name in ("B first", "C first"):
                with self.subTest(confs=confs, order=name):
                    res, rows = self._rows(self._load(layouts[name]), path)
                    self.assertEqual(dict(res.cache_hits), hits)  # no exact claim for an unprovable owner
                    self.assertEqual(rows["B"][4], b_status)
                    self.assertEqual(rows["B"], rows["C"])

    def test_call_without_a_link_after_a_timestamp_tie_is_unattributed(self):
        common = [_h(0, "Review the toy example", "A"), _m(1, "ma", "A")]
        b = [_delivered(_t(3), "Rename the example", "B", "ma"), _m(5, "mb", "B")]
        c = [_delivered(_t(3), "Rename the example", "C", "ma"), _m(6, "mc", "C")]
        for left, right in ((b, c), (c, b)):
            att = attribute(load(Fixture(common + left + [_m(7, "lost", "nothing")], extra_main=right).root))
            self.assertEqual([(c.key[0], why) for c, why in att.unattributed],
                             [("lost", "unattributed: prompts share a timestamp")])
            self.assertEqual({t.uuid: [c.key[0] for c in t.calls] for t in att.tasks},
                             {"A": ["ma"], "B": ["mb"], "C": ["mc"]})



class CacheIdentityMigrationTests(unittest.TestCase):
    Raise = SelectedUsageAndReplayTests.Raise
    PROMPT = "Rename the example"

    def test_old_delivery_time_can_be_another_queued_tasks_enqueue_time(self):
        ds = load(Fixture([
            _h(0, "Review the toy example", "A"), _m(4, "p1", "A"), _m(6, "p2", "A"),
            _delivered(_t(2), self.PROMPT, "B", "p1"), _delivered(_t(4), self.PROMPT, "C", "p2"),
            _m(9, "b_work", "B"), _m(10, "c_work", "C"),
        ]).root)
        fake = self.Raise()
        items, _ = llm_classify.select_items(ds, llm_classify.identity(fake))
        a, b, c = items
        self.assertEqual(b.key, c.key)
        # The old writer used delivery times (4, 6); the new report uses enqueue times (2, 4).
        legacy = [{"key": i.key, "task_id": "s1@" + _t(s).replace("Z", "+00:00"),
                   "class": "chore", "confidence": confidence}
                  for i, s, confidence in [(a, 0, 0.7), (b, 4, 0.4), (c, 6, 0.9)]]
        self.assertEqual(legacy[1]["task_id"], c.task_id)
        path = _cache_rows(Path(tempfile.mkdtemp()) / "cache.jsonl", legacy)
        replay = llm_classify.run(ds, fake, path, limit=0)
        self.assertEqual((replay.requests, dict(replay.cache_hits)), (0, {"payload": 1, "ambiguous": 2}))
        rows = {r["id"]: r for r in fit_report(ds, 0.5, replay.overrides, label_status=replay.status)["tasks"]}
        self.assertEqual([rows[i.task_id]["verdict"] for i in (b, c)], ["awaiting classification"] * 2)

        # Only C receives a fresh answer. An unresolved legacy conflict must survive that write.
        fresh = _Seeded({self.PROMPT: {"class": "chore", "scope": "small", "confidence": 0.9}})
        self.assertEqual(llm_classify.run(ds, fresh, path, limit=1).sent, 1)
        self.assertEqual(json.loads(path.read_text().splitlines()[-1])["record_id_v1"], ["s1", "C"])
        replay = llm_classify.run(ds, fake, path, limit=0)
        self.assertEqual((replay.requests, dict(replay.cache_hits)),
                         (0, {"payload": 1, "ambiguous": 1, "exact": 1}))
        rows = {r["id"]: r for r in fit_report(ds, 0.5, replay.overrides, label_status=replay.status)["tasks"]}
        self.assertEqual((rows[b.task_id]["verdict"], rows[c.task_id]["verdict"]),
                         ("awaiting classification", "over-provisioned"))

        # Agreeing legacy answers can still avoid all new requests.
        legacy[1]["confidence"] = 0.9
        _cache_rows(path, legacy)
        replay = llm_classify.run(ds, fake, path, limit=0)
        self.assertEqual((replay.requests, dict(replay.cache_hits)), (0, {"payload": 3}))

    def test_growing_snapshot_keeps_exact_identity_without_sending_identifiers(self):
        ds = load(Fixture([_h(0, self.PROMPT, "A"), _m(1, "one", "A")]).root)
        path = Path(tempfile.mkdtemp()) / "cache.jsonl"
        fake = _Seeded({self.PROMPT: {"class": "chore", "scope": "small", "confidence": 0.9}})
        res = llm_classify.run(ds, fake, path)
        old_id, = res.overrides
        expanded = load(Fixture([_h(0, self.PROMPT, "A"), _m(1, "one", "A")],
                                extra_main=[_h(0, self.PROMPT, "B"), _m(2, "two", "B")]).root)
        items, _ = llm_classify.select_items(expanded, llm_classify.identity(fake))
        a = next(i for i in items if i.record_id == ("s1", "A"))
        self.assertNotEqual(a.task_id, old_id)
        self.assertNotIn("record_id", llm_classify.user_message(items))
        replay = llm_classify.run(expanded, self.Raise(), path, limit=0)
        self.assertEqual((replay.requests, replay.overrides[a.task_id]["cache_match"]), (0, "exact"))

    def test_only_explicit_uuid_suffix_proves_legacy_identity(self):
        uuid = "11111111-1234-4321-8765-123456789012"
        path = _cache_rows(Path(tempfile.mkdtemp()) / "cache.jsonl", [
            {"key": "k", "task_id": f"s1@2026-12-01T00:00:00+00:00#{uuid}", "confidence": 0.9},
            {"key": "k", "task_id": "s1@2026-12-01T00:00:00+00:00#1", "confidence": 0.4},
        ])
        cache = llm_classify.Cache(path)
        self.assertEqual(cache.lookup(("s1", uuid), "k")[1], "exact")
        for owner in [("s2", uuid), ("s1", "1"), None]:
            self.assertEqual(cache.lookup(owner, "k"), (None, "ambiguous"))
        self.assertEqual(cache.lookup(("s1", uuid), "changed payload"), (None, "miss"))
        self.assertEqual(llm_classify.Cache(path, "another scope").lookup(("s1", uuid), "k"), (None, "miss"))

    def test_unknown_owner_rows_cannot_supersede_each_other(self):
        ds = load(Fixture([_user(_t(0), self.PROMPT), _m(1, "result", "missing")]).root)
        item, = llm_classify.select_items(ds, llm_classify.identity(self.Raise()))[0]
        self.assertIsNone(item.record_id)
        path = _cache_rows(Path(tempfile.mkdtemp()) / "cache.jsonl", [
            {"key": item.key, "task_id": item.task_id, "class": "chore", "confidence": c, "supersedes": True}
            for c in (0.4, 0.9)])
        fake = _Seeded({self.PROMPT: {"class": "chore", "scope": "small", "confidence": 0.9}})
        for _ in range(2):  # fresh answer on this run, still no provable owner when the cache reopens
            result = llm_classify.run(ds, fake, path)
            self.assertEqual((result.requests, dict(result.cache_hits)), (1, {"ambiguous": 1}))
            row, = fit_report(ds, 0.5, result.overrides, label_status=result.status)["tasks"]
            self.assertEqual(row["verdict"], "over-provisioned")
        self.assertEqual(fake.calls, 2)
        replay = llm_classify.run(ds, self.Raise(), path, limit=0)
        self.assertEqual((replay.requests, dict(replay.cache_hits)), (0, {"ambiguous": 1}))
        row, = fit_report(ds, 0.5, replay.overrides, label_status=replay.status)["tasks"]
        self.assertEqual(row["verdict"], "awaiting classification")


class MirrorTraversalTests(unittest.TestCase):
    """Follow-up finding 2: "belongs to the same request" is not "followed that request"."""

    @staticmethod
    def _graph(ds):
        plans = {p.task.uuid: p for p in __import__("ccmonitor.classify", fromlist=["plan_tasks"]).plan_tasks(ds)[0]}
        return plans, {u: (p.parent.task.uuid if p.parent else None) for u, p in plans.items()}

    @staticmethod
    def _owners(ds):
        att = attribute(ds)
        return {c.key[0]: t.uuid for t in att.all_tasks for c in t.calls}, att.unattributed

    def test_continue_mirrored_by_its_own_retype_inherits_from_the_earlier_request(self):
        lines = [_h(0, "Review examples", "A"), _m(1, "orig", "A", content=_say("Reviewed 3 of 7.")),
                 _delivered(_t(2), "continue", "Q", "orig"), _h(3, "continue", "H", "Q"), _m(4, "result", "H")]
        ds = load(Fixture(lines).root)
        (h,) = [e for e in ds.events if e.kind == "prompt" and e.detail["uuid"] == "H"]
        self.assertEqual(h.detail["previous_uuid"], "A")  # not H itself
        plans, parents = self._graph(ds)
        self.assertEqual(parents, {"A": None, "H": "A"})  # one logical continuation: Q merged into H
        self.assertEqual(plans["H"].route.kind, "inherit")
        rows = {r["prompt"]: r for r in fit_report(ds, 0.0)["tasks"]}
        self.assertTrue(rows["continue"]["source"].startswith("inherited"))
        self.assertEqual(self._owners(ds), ({"orig": "A", "result": "H"}, []))

    def test_a_request_between_the_queued_copy_and_its_named_record_keeps_them_apart(self):
        for retype in ("Inspect example B", "Inspect example B FUTUREMARK"):
            with self.subTest(retype):
                lines = [_h(0, "Inspect the example", "A"),
                         _delivered(_t(1), "Inspect example B", "Q", "A", source="H"),
                         _h(2, "Inspect example C", "B", "Q"), _h(3, retype, "H", "B"), _m(4, "result", "B"),
                         _m(5, "hm", "H")]
                ds = load(Fixture(lines).root)
                plans, parents = self._graph(ds)
                self.assertEqual(parents, {"A": None, "Q": "A", "B": "Q", "H": "B"})  # time order, no cycle
                for u, p in plans.items():
                    self.assertTrue(p.parent is None or p.parent.task.ts <= p.task.ts, u)
                payloads = {i.task_id: i.payload for i in llm_classify.select_items(ds, "x")[0]}
                b = payloads[task_id(plans["B"].task)]
                self.assertEqual(b["previous_prompt"], "Inspect example B")  # Q, the earlier record
                for u in ("A", "Q", "B"):
                    self.assertNotIn("FUTUREMARK", json.dumps(payloads.get(task_id(plans[u].task), {})), u)
                self.assertEqual(self._owners(ds), ({"result": "B", "hm": "H"}, []))

    def test_named_mirror_still_owns_a_response_under_the_queued_copy(self):
        lines = [_h(0, "Review examples", "A"), _m(1, "m", "A"), _h(3, "Rename file", "H", "m"),
                 _delivered(_t(2), "Rename file", "Q", "m", source="H"), _m(6, "qm", "Q")]
        ds = load(Fixture(lines).root)
        self.assertEqual(self._owners(ds), ({"m": "A", "qm": "H"}, []))
        self.assertEqual(self._graph(ds)[1], {"A": None, "H": "A"})

    def test_linked_intervening_prompt_at_either_mirror_timestamp(self):
        for tied in (1, 4):
            with self.subTest(tied=tied):
                lines = [_h(0, "Review examples", "A"),
                         _delivered(_t(1), "Rename example", "Q", "A", source="H"),
                         _h(tied, "Inspect references", "B", "Q"), _m(tied, "result", "B"),
                         _h(4, "Rename example", "H", "result"), _m(5, "next", "H")]
                ds = load(Fixture(lines).root)
                plans, parents = self._graph(ds)
                self.assertEqual(parents, {"A": None, "Q": "A", "B": "Q", "H": "B"})
                payloads = {i.task_id: i.payload for i in llm_classify.select_items(ds, "x")[0]}
                self.assertEqual(payloads[task_id(plans["B"].task)]["previous_prompt"], "Rename example")
                self.assertEqual(payloads[task_id(plans["H"].task)]["previous_prompt"], "Inspect references")
                self.assertEqual(self._owners(ds), ({"result": "B", "next": "H"}, []))

    def test_tied_prompt_on_a_sibling_branch_allows_the_named_mirror(self):
        lines = [_h(0, "Review examples", "A"), _h(1, "Inspect references", "B", "A"),
                 _delivered(_t(1), "Rename example", "Q", "A", source="H"),
                 _m(2, "work", "Q"), _h(4, "Rename example", "H", "work"), _m(5, "next", "H")]
        ds = load(Fixture(lines).root)
        self.assertEqual(self._graph(ds)[1], {"A": None, "B": "A", "H": "A"})
        self.assertEqual(self._owners(ds), ({"work": "H", "next": "H"}, []))

    def test_queued_copy_below_its_named_record_preserves_a_tied_intervening_prompt(self):
        lines = [_h(1, "Rename example", "H"), _h(4, "Inspect references", "B", "H"),
                 _delivered(_t(4), "Rename example", "Q", "B", source="H"), _m(5, "result", "Q")]
        ds = load(Fixture(lines).root)
        plans, parents = self._graph(ds)
        self.assertEqual(parents, {"H": None, "B": "H", "Q": "B"})
        payloads = {i.task_id: i.payload for i in llm_classify.select_items(ds, "x")[0]}
        self.assertEqual(payloads[task_id(plans["Q"].task)]["previous_prompt"], "Inspect references")
        self.assertEqual(self._owners(ds), ({"result": "Q"}, []))

    def test_named_mirror_with_cyclic_ancestry_stays_separate(self):
        lines = [_delivered(_t(1), "Rename example", "Q", "H", source="H"),
                 _h(1, "Inspect references", "B", "Q"), _h(1, "Rename example", "H", "B"),
                 _m(2, "under-q", "Q"), _m(3, "under-h", "H")]
        ds = load(Fixture(lines).root)
        self.assertEqual({e.detail["uuid"] for e in ds.events if e.kind == "prompt"}, {"Q", "B", "H"})
        self.assertEqual(self._owners(ds), ({"under-q": "Q", "under-h": "H"}, []))

    def test_response_through_an_attachment_keeps_the_queued_request_separate(self):
        aux = {"type": "attachment", "attachment": {"type": "misc"}, "timestamp": _t(3), "uuid": "middle",
               "parentUuid": "Q", "sessionId": "s1", "cwd": WORK}
        head = [_h(0, "Review examples", "A"), _m(1, "ma", "A"), _delivered(_t(2), "Rename example", "Q", "ma"),
                aux, _m(4, "qm", "middle")]
        tail = [_h(7, "Rename example", "H", "Q"), _m(8, "hm", "H")]
        for name, main, extra in (("one file", head + tail, None), ("resumed", head, tail)):
            with self.subTest(name):
                ds = load(Fixture(main, extra_main=extra).root)
                self.assertEqual(self._owners(ds), ({"ma": "A", "qm": "Q", "hm": "H"}, []))  # raw call -> owner
                self.assertEqual(self._graph(ds)[1], {"A": None, "Q": "A", "H": "Q"})  # predecessor graph



class ConflictRetryTests(unittest.TestCase):
    """Follow-up finding 3: a fresh answer resolves a conflict for that task, payload, version and scope."""
    Raise = SelectedUsageAndReplayTests.Raise
    PROMPT = "Rename the config key"

    def _ds(self, sessions=("s1",)):
        recs = []
        for i, sid in enumerate(sessions):
            recs += [_ids(_user(f"2026-12-0{i + 1}T10:00:00Z", self.PROMPT, sid=sid), f"u{sid}"),
                     _ids(_asst(f"2026-12-0{i + 1}T10:00:05Z", f"a{sid}", "claude-opus-5-5", sid=sid), f"a{sid}", f"u{sid}")]
        return load(Fixture(recs[:2], extra_main=recs[2:] or None).root)

    def _seed(self, ds, confs, **extra):
        (it, *_) = llm_classify.select_items(ds, llm_classify.identity(self.Raise()))[0]
        path = _cache_rows(Path(tempfile.mkdtemp()) / "c.jsonl",
                           [{"key": it.key, "task_id": it.task_id, "record_id_v1": it.record_id,
                             "class": "chore", "confidence": c, **extra}
                            for c in confs])
        return path, it

    def _replay(self, ds, path, **kw):
        res = llm_classify.run(ds, self.Raise(), path, **{"limit": 0, **kw})
        return res, dict(res.cache_hits)

    def test_float_noise_is_one_answer(self):
        ds = self._ds()
        path, it = self._seed(ds, [0.3, 0.1 + 0.2])
        res, hits = self._replay(ds, path, limit=None, dry_run=True)
        self.assertEqual((hits, res.requests), ({"exact": 1}, 0))
        for confs in ([0.3, 0.6], [0.4999999, 0.5000001]):  # material, or on either side of the threshold
            path, _ = self._seed(ds, confs)
            res, hits = self._replay(ds, path, limit=None, dry_run=True)
            self.assertEqual((hits, res.requests), ({"ambiguous": 1}, 1), confs)

    def test_successful_retry_resolves_the_conflict_for_good(self):
        for confs in ([0.3, 0.6], [0.6, 0.3]):
            with self.subTest(confs):
                ds = self._ds()
                path, it = self._seed(ds, confs)
                res, hits = self._replay(ds, path)
                self.assertEqual(hits, {"ambiguous": 1})
                self.assertEqual(res.status[it.task_id], "not sent: cached answers for this payload disagree")
                fresh = _Seeded({self.PROMPT: {"class": "chore", "scope": "small", "confidence": 0.8}})
                res = llm_classify.run(ds, fresh, path)  # the normal writer appends the answer
                self.assertEqual((fresh.calls, res.sent), (1, 1))
                for kw in ({}, {"limit": None, "dry_run": True}):
                    res, hits = self._replay(ds, path, **kw)  # cache reopened from disk
                    self.assertEqual((hits, res.requests), ({"exact": 1}, 0), kw)
                self.assertEqual(res.overrides[it.task_id]["confidence"], 0.8)

    def test_nearby_confidences_across_the_selected_threshold_stay_pending(self):
        ds = self._ds()
        for threshold in (0.5, 0.75):
            confs = [threshold - 1e-10, threshold + 1e-10]
            for order in (confs, confs[::-1]):
                path, _ = self._seed(ds, order)
                result, hits = self._replay(ds, path, min_confidence=threshold)
                row, = fit_report(ds, threshold, result.overrides, label_status=result.status)["tasks"]
                self.assertEqual((result.requests, hits, row["verdict"]),
                                 (0, {"ambiguous": 1}, "awaiting classification"))

    def test_near_tie_cannot_change_an_inherited_verdict(self):
        ds = load(Fixture([_h(0, self.PROMPT, "A"), _m(1, "work", "A"),
                           _h(2, "keep going", "B", "work"), _m(3, "more", "B")]).root)
        # Both scores exceed 0.5, but their continuations inherit 0.49 and 0.50.
        path, _ = self._seed(ds, [0.55 - 1e-10, 0.55 + 1e-10])
        result, hits = self._replay(ds, path)
        rows = fit_report(ds, 0.5, result.overrides, label_status=result.status)["tasks"]
        self.assertEqual((result.requests, hits), (0, {"ambiguous": 1}))
        self.assertEqual([(r["route"], r["verdict"]) for r in rows],
                         [("direct", "awaiting classification"), ("inherit", "awaiting classification")])

    def test_independent_retries_stay_ambiguous_until_a_retry_observes_both(self):
        ds = self._ds()
        path, it = self._seed(ds, [0.1, 0.2])
        original = path.read_text()
        siblings = []
        for confidence in (0.4, 0.9):
            path.write_text(original)
            fake = _Seeded({self.PROMPT: {"class": "chore", "scope": "small", "confidence": confidence}})
            self.assertEqual(llm_classify.run(ds, fake, path).requests, 1)
            siblings.append(path.read_text().splitlines(keepends=True)[-1])
        for order in (siblings, siblings[::-1]):
            path.write_text(original + "".join(order))
            replay, hits = self._replay(ds, path)
            row, = fit_report(ds, 0.5, replay.overrides, label_status=replay.status)["tasks"]
            self.assertEqual((replay.requests, hits, row["verdict"]),
                             (0, {"ambiguous": 1}, "awaiting classification"))
            self.assertEqual(llm_classify.run(ds, fake, path).requests, 1)
            path.write_text("".join(reversed(path.read_text().splitlines(keepends=True))))
            replay, hits = self._replay(ds, path)
            self.assertEqual((replay.requests, hits, replay.overrides[it.task_id]["confidence"]),
                             (0, {"exact": 1}, 0.9))

    def test_legacy_superseding_flags_cannot_order_independent_answers(self):
        ds = self._ds()
        for confs in ([0.4, 0.9], [0.9, 0.4]):
            path, _ = self._seed(ds, confs, supersedes=True)
            replay, hits = self._replay(ds, path)
            row, = fit_report(ds, 0.5, replay.overrides, label_status=replay.status)["tasks"]
            self.assertEqual((replay.requests, hits, row["verdict"]),
                             (0, {"ambiguous": 1}, "awaiting classification"))

    def test_failed_retry_other_tasks_and_other_scopes_leave_it_pending(self):
        ds = self._ds()
        path, it = self._seed(ds, [0.3, 0.6])
        before = path.read_text()
        res = llm_classify.run(ds, self.Raise(), path)  # the request fails: nothing is written
        self.assertEqual((res.status[it.task_id], path.read_text()), ("failed", before))
        self.assertEqual(self._replay(ds, path)[1], {"ambiguous": 1})
        with path.open("a") as f:  # another scope's fresh answer for this very task
            f.write(json.dumps({"key": it.key, "task_id": it.task_id, "record_id_v1": it.record_id,
                                "class": "chore", "scope": "small",
                                "confidence": 0.8, "v": llm_classify.PROMPT_VERSION, "scope_id": "other",
                                "supersedes": True}) + "\n")
        self.assertEqual(self._replay(ds, path)[1], {"ambiguous": 1})
        two = self._ds(("s1", "s2"))  # an identical payload in another session, freshly answered
        other = next(i for i in llm_classify.select_items(two, llm_classify.identity(self.Raise()))[0]
                     if i.task_id != it.task_id)
        with path.open("a") as f:
            f.write(json.dumps({"key": other.key, "task_id": other.task_id, "record_id_v1": other.record_id,
                                "class": "chore", "scope": "small",
                                "confidence": 0.8, "v": llm_classify.PROMPT_VERSION, "scope_id": "all",
                                "supersedes": True}) + "\n")
        res, hits = self._replay(two, path)
        self.assertEqual(hits, {"ambiguous": 1, "exact": 1})  # the other task replays; this one stays pending
        self.assertEqual(res.status[it.task_id], "not sent: cached answers for this payload disagree")



class OfferStructureTests(unittest.TestCase):
    """Follow-up finding 4: clipping, code, cues and sign-offs must not change what an offer means."""
    FENCE = "`" * 3
    PARENT = AcceptanceRoutingTests.PARENT
    _ds = AcceptanceRoutingTests._ds  # borrowed, not inherited, so the parent's tests run once
    _classify = AcceptanceRoutingTests._classify

    def _loaded_route(self, reply):
        from ccmonitor.classify import plan_tasks
        return next(p for p in plan_tasks(self._ds(reply))[0] if p.task.prompt == "yes").route.kind

    def test_yes_distinguishes_offered_work_observations_and_continuations(self):
        cases = {
            "I can continue. I can answer your question about billing.": "uncertain",
            "I can fix the parser. I can already see the typo.": "accept",
            "Shall I continue to the next step?": "inherit",
            "Shall I continue (with the rest)?": "inherit",
            "Shall I continue?": "inherit",
            "I can answer your question about billing.": "accept",
            "I can answer questions about billing.": "accept",
            "I can answer.": "uncertain",
            "I can already see the typo.": "uncertain",
            "I can fix the parser. I can already see the failed test.": "accept",
            "I can see the typo and fix it.": "accept",
            "Shall I continue to the next step and deploy it?": "accept",
            "Shall I continue (with the rest) or fix it?": "uncertain",
        }
        for offer, route in cases.items():
            with self.subTest(offer=offer):
                ds = self._ds(offer)
                sent, tasks = self._classify(ds, AcceptanceRoutingTests._answer)
                self.assertEqual(tasks[1]["route"], route)
                self.assertEqual(any(row["prompt"] == "yes" for row in sent), route != "inherit")
                self.assertEqual(tasks[1]["inherited_from"] is not None, route == "inherit")

    def test_negated_actions_and_competing_question_offers(self):
        cases = {
            "I can see the failed test but cannot fix it.": "uncertain",
            "I can continue. I can answer billing questions.": "uncertain",
            "I can see the typo and fix it.": "accept",
            "I can continue. I can answer your question about billing.": "uncertain",
            "Shall I continue to the next step?": "inherit",
            "I can see the crash but cannot fix it. I can document the failure.": "accept",
            "I can see the typo but can't fix it. I can continue.": "inherit",
            "I can see the typo but I can’t fix it. I can continue.": "inherit",
            "I can continue. I can answer any more questions.": "inherit",
            "I can answer any billing questions.": "accept",
            "I could not fix the tests. I can continue.": "inherit",
            "I can continue. I can answer no questions.": "inherit",
            "I can see the failure and cannot fix it but can document it.": "accept",
            "I can not only fix the tests but document them too.": "accept",
        }
        def answer(row):
            return ({"class": "analysis", "scope": "large", "confidence": 0.9} if row["prompt"] == self.PARENT
                    else {"class": "chore", "scope": "small", "confidence": 0.9})

        for reply, route in cases.items():
            with self.subTest(reply=reply):
                ds = self._ds(reply)
                sent, (parent, child) = self._classify(ds, answer)
                self.assertEqual(child["route"], route)
                inherited = child["inherited_from"]
                self.assertEqual(inherited and inherited["task"], parent["id"] if route == "inherit" else None)
                self.assertEqual(child["verdict"], "right-sized" if route == "inherit" else "over-provisioned")
                self.assertEqual([r["assistant_before"] for r in sent if r["prompt"] == "yes"],
                                 [] if route == "inherit" else [reply])
                if route == "uncertain":
                    first, second = fit_report(ds)["tasks"]
                    self.assertEqual(second["inherited_from"]["task"], first["id"])
                    self.assertEqual((second["source"], second["verdict"]),
                                     ("inherited (uncertain)", "right-sized (low confidence)"))

    def test_offer_after_a_long_code_block_survives_clipping(self):
        from ccmonitor.classify import route_task
        f = self.FENCE
        block = f + "python\n" + "\n".join(f"line_{i} = {i}" for i in range(220)) + "\n" + f
        cases = {  # the reply is longer than the 2,000 characters kept, so its opening fence is cut off
            block + "\n\nThe tokenizer drops escaped quotes. Want me to fix it?": "accept",
            "Here is the patch.\n\n" + block[:-3] + "# Want me to fix it?\n" + f + "\n\nDone.": "uncertain",
            f + "\n" + "x" * 2200 + "\n" + f + "\n\nWant me to fix it?": "accept",  # one long line
        }
        for reply, route in cases.items():
            with self.subTest(reply[-30:]):
                self.assertGreater(len(reply), 2000)
                self.assertEqual(route_task("yes", {}, True, reply).kind, route)  # the whole reply
                self.assertEqual(self._loaded_route(reply), route)  # through loading and planning

    def test_clipping_reopens_only_a_span_that_is_open(self):
        from ccmonitor.parse import clip_tail
        f = self.FENCE
        prose = " ".join(["word"] * 120) + " Want me to fix it?"
        cases = {  # the classifier payload collapses whitespace to one line before clipping
            f + "sh echo ` " + f + " then " + prose: prose,  # a lone backtick inside a closed fence
            "see `alpha " + prose: "`" + prose,  # an inline span open at the cut
            f + "sh " + prose: f + "\n" + prose,  # a fence open at the cut
        }
        for text, want in cases.items():
            with self.subTest(text[:12]):
                self.assertEqual(clip_tail(text, len(prose)), want)

    def test_clipped_quoted_and_real_offers_reach_the_classifier_intact(self):
        from ccmonitor.classify import read_offer, route_task
        # The first fragment fills the parser's 2,000-char tail. The second crop
        # to 400 in payload_for must still quote the proposal using the right width.
        quote = " Want me to fix the parser?"
        for width in (2, 4, 8):
            mark = "`" * width
            embedded = "`" * (width - 1)
            reply = mark + "x" * 2100 + " " + embedded + "literal" + embedded + quote + mark + " Done."
            with self.subTest(width=width):
                self.assertEqual(route_task("yes", {}, True, reply).kind, "uncertain")
                sent, tasks = self._classify(self._ds(reply), AcceptanceRoutingTests._answer)
                self.assertEqual(tasks[1]["route"], "uncertain")
                excerpt = next(r["assistant_before"] for r in sent if r["prompt"] == "yes")
                self.assertIn(quote, excerpt)
                self.assertTrue(excerpt.startswith(mark))
                self.assertTrue(excerpt.endswith(mark + " Done."))
                self.assertEqual(len(excerpt), 402 if width == 2 else 404)
                self.assertEqual(read_offer(excerpt)[0], "none")

        # The offer sits entirely between the exact cut and the next newline.
        signoff = "\n\nThanks" + " " * 1965 + "again."
        reply = "x" * 2100 + ". Want me to fix it?" + signoff
        self.assertEqual(route_task("yes", {}, True, reply).kind, "accept")
        sent, tasks = self._classify(self._ds(reply), AcceptanceRoutingTests._answer)
        self.assertEqual(tasks[1]["route"], "accept")
        excerpt = next(r["assistant_before"] for r in sent if r["prompt"] == "yes")
        self.assertIn("Want me to fix it?", excerpt)
        self.assertLessEqual(len(excerpt), 404)

    def test_unmatched_inline_delimiters_leave_prose_and_other_code_spans_intact(self):
        for lone, pair in (("`", "``"), ("``", "`")):
            for separator in (" ", "\n"):
                start = "The literal delimiter is " + lone + "." + separator
                with self.subTest(lone=lone, separator=separator):
                    self.assertEqual(self._loaded_route(start + "I can fix the parser."), "accept")
                    self.assertEqual(self._loaded_route(start + pair + "I can fix the parser." + pair), "uncertain")
        self.assertEqual(self._loaded_route("The literal is `.\n````\n` I can deploy?\n````"), "uncertain")
        self.assertEqual(self._loaded_route("An unclosed fence:\n````\nI can fix the parser."), "uncertain")

    def test_backtick_cut_positions_preserve_prose_and_excerpt_bounds(self):
        from ccmonitor.classify import read_offer
        from ccmonitor.parse import clip_tail
        for width in (1, 2, 3, 4, 8):
            mark = "`" * width
            text = mark + "I can deploy changes." + mark + " I can fix the parser."
            close = text.index(mark, width)
            # Cut through either delimiter or the body. Only the unquoted offer
            # can count, including when a long reopening delimiter consumes budget.
            for cut in range(close + width + 1):
                with self.subTest(width=width, cut=cut):
                    limit = len(text) - cut
                    excerpt = clip_tail(text, limit)
                    self.assertLessEqual(len(excerpt), limit + 4)
                    self.assertTrue(excerpt.endswith(" I can fix the parser."))
                    self.assertEqual(read_offer(excerpt)[0], "action")

    def test_cues_sign_offs_code_and_unfamiliar_verbs(self):
        from ccmonitor.classify import route_task
        cases = {
            "I can continue. Say the word and I'll deploy it too.": "uncertain",  # the cue adds work
            "I can fix it.\n\nThanks! Please approve the budget first.": "uncertain",  # not a sign-off
            "I can edit `alpha.py`. I can edit `beta.py`.": "uncertain",  # two objects in code
            "I can fix it. I can translate this into French.": "uncertain",  # a second, unfamiliar action
            "The log contains ``I can fix it?``": "uncertain",  # quoted in double-backtick code
            # controls
            "I reviewed 3 of 7 files. Want me to continue?": "inherit",
            "I can fix it. Say the word.": "accept",
            "I can fix it. Say the word and I'll get started.": "accept",
            "I can edit `alpha.py`. I can edit `alpha.py`.": "accept",
            "Want me to fix it?\n\nLet me know if you want anything else.": "accept",
            "I can fix it.\n\nThanks for your patience!": "accept",
            "Want me to fix it? Ready to go when you are.": "accept",
            "Want me to fix it? I can see the log too.": "accept",
        }
        for reply, route in cases.items():
            with self.subTest(reply):
                self.assertEqual(route_task("yes", {}, True, reply).kind, route)
                self.assertEqual(self._loaded_route(reply), route)

    def test_an_ambiguous_choice_gets_its_own_classification(self):
        ds = self._ds("I can continue. Say the word and I'll deploy it too.")
        sent, tasks = self._classify(ds, lambda r: {"class": "chore", "scope": "small", "confidence": 0.8}
                                     if r["prompt"] == "yes" else {"class": "analysis", "scope": "large",
                                                                   "confidence": 0.9})
        self.assertIn("yes", [r["prompt"] for r in sent])
        self.assertEqual((tasks[1]["route"], tasks[1]["class"], tasks[1]["inherited_from"]), ("uncertain", "chore", None))



class ContextChainTests(unittest.TestCase):
    """Follow-up finding 5: a context boundary anywhere between two prompts ends the context."""
    WINDOW = (datetime(2026, 12, 1, 10, 0, 4, tzinfo=timezone.utc), datetime(2026, 12, 1, 10, 0, 7, tzinfo=timezone.utc))

    def _b(self, lines, project):
        """B's plan, outgoing payload and report row, with the window selecting only B's call."""
        from ccmonitor.classify import plan_tasks
        ds = filter_dataset(load(Fixture(lines).root), *self.WINDOW, project, None)
        plan = next(p for p in plan_tasks(ds)[0] if p.task.prompt.startswith("Inspect example B"))
        items, _ = llm_classify.select_items(ds, "x")
        (row,) = fit_report(ds, 0.0)["tasks"]
        (payload,) = [i.payload for i in items if i.payload["prompt"].startswith("Inspect example B")]
        return plan, payload, row

    def _assert(self, lines, want_prev, want_reply, stop, absent=()):
        for project in (None, "/work"):
            with self.subTest(project=project):
                plan, payload, row = self._b(lines, project)
                self.assertEqual(payload["previous_prompt"], want_prev)
                self.assertEqual(payload["assistant_before"], want_reply(project))
                self.assertEqual(plan.parent is None, not want_prev)
                self.assertEqual(row["route"], plan.route.kind)
                if stop:
                    self.assertIn(f"previous_prompt: context stops at {stop}", row["context_omitted"])
                    self.assertIn("previous_prompt", payload["omitted"])
                self.assertEqual(payload["omitted"], list(dict.fromkeys(x.split(":")[0] for x in row["context_omitted"])))
                for mark in absent:
                    self.assertNotIn(mark, json.dumps(payload), mark)

    def test_interrupt_before_a_prompt_without_links(self):
        lines = [_h(0, "AMARK inspect the example", "A"), _user(_t(2), "[Request interrupted by user]"),
                 _user(_t(3), "Inspect example B"), _m(5, "result", "missing")]
        self._assert(lines, "", lambda _: "", "interrupt", ("AMARK",))

    def test_interrupt_on_the_parent_chain_clears_the_offer_before_yes(self):
        prompt = "Review the parser"
        offer = "I can fix the parser."
        prefix = [_h(0, prompt, "A"), _m(1, "reply", "A", content=_say(offer)),
                  _h(2, "[Request interrupted by user]", "stop", "reply")]
        # The marker is present at the same time in both logs. Only the parent of “yes” changes.
        for parent, route, previous, assistant in (("reply", "accept", prompt, offer),
                                                    ("stop", "uncertain", "", "")):
            with self.subTest(parent=parent):
                lines = prefix + [_h(3, "yes", "B", parent), _m(5, "result", "B")]
                ds = filter_dataset(load(Fixture(lines).root), *self.WINDOW, None, None)
                row, = fit_report(ds)["tasks"]
                self.assertEqual(row["route"], route)
                items, _ = llm_classify.select_items(ds, "test")
                item, = items
                self.assertEqual((item.payload["prompt"], item.payload["previous_prompt"],
                                  item.payload["assistant_before"]), ("yes", previous, assistant))
                if parent == "stop":
                    self.assertIn("previous_prompt: context stops at interrupt", row["context_omitted"])
                    self.assertIn("previous_prompt", item.payload["omitted"])

    def test_compaction_at_either_end_before_a_prompt_without_links(self):
        for at in (0, 3):
            with self.subTest(at=at):
                compact = {"type": "system", "subtype": "compact_boundary", "timestamp": _t(at), "sessionId": "s1",
                           "cwd": WORK, "uuid": "C", "parentUuid": "A"}
                lines = [_h(0, "AMARK inspect the example", "A"), compact,
                         _user(_t(3), "Inspect example B"), _m(5, "result", "missing")]
                self._assert(lines, "", lambda _: "", "compaction", ("AMARK",))

    def test_older_foreign_reply_behind_a_local_reply(self):
        lines = [_h(0, "AMARK inspect the example", "A"),
                 _m(1, "f", "A", cwd="/elsewhere", content=_say("FMARK foreign reply")),
                 _m(2, "l", "f", content=_say("LMARK local reply")),
                 _h(3, "Inspect example B", "B", "l"), _m(5, "result", "B")]
        self._assert(lines, "", lambda _: "LMARK local reply", "project change", ("AMARK", "FMARK"))

    def test_reply_with_unknown_and_foreign_fragments_only(self):
        lines = [_h(0, "AMARK inspect the example", "A")]
        parent = "A"
        for i, (cwd, text) in enumerate(((None, "UMARK unknown part"), ("/elsewhere", "FMARK foreign part")), 1):
            r = _m(i, f"f{i}", parent, cwd=cwd, content=_say(text))
            r["message"]["id"] = r["requestId"] = "one-response"
            lines.append(r)
            parent = r["uuid"]
        lines += [_h(3, "Inspect example B", "B", parent), _m(5, "result", "B")]
        # unknown is not a change, so an unrestricted run keeps that part; a scoped one cannot place it
        self._assert(lines, "", lambda project: "" if project else "UMARK unknown part", "project change",
                     ("AMARK", "FMARK"))

    def test_controls_unbilled_predecessor_and_mixed_reply(self):
        lines = [_h(0, "Inspect the example", "A"), _h(3, "Inspect example B", "B", "A"), _m(5, "result", "B")]
        self._assert(lines, "Inspect the example", lambda _: "", None)
        mixed = [_h(0, "Inspect the example", "A")]
        parent = "A"
        for i, (cwd, text) in enumerate(((WORK, "LMARK local part"), ("/elsewhere", "FMARK foreign part")), 1):
            r = _m(i, f"f{i}", parent, cwd=cwd, content=_say(text))
            r["message"]["id"] = r["requestId"] = "one-response"
            mixed.append(r)
            parent = r["uuid"]
        mixed += [_h(3, "Inspect example B", "B", parent), _m(5, "result", "B")]
        self._assert(mixed, "Inspect the example", lambda _: "LMARK local part", None, ("FMARK",))



class ResumedCopyAndTimingTests(_CLIHarness, unittest.TestCase):
    """Follow-up finding 6: one record's copies and the timing evidence give one answer in any order."""

    def _view(self, main, extra, project):
        ds = filter_dataset(load(Fixture(main, extra_main=extra).root), None, None, project, None)
        att = attribute(ds.full if ds.full is not None else ds)
        rows = fit_report(ds, 0.0)["tasks"]
        items, _ = llm_classify.select_items(ds, "x")
        return ({c.key[0]: t.uuid for t in att.all_tasks for c in t.calls},
                [(r["id"], r["route"], r["prompt"], r["context_omitted"]) for r in rows],
                sorted(json.dumps(i.payload, sort_keys=True) for i in items),
                (ds.full or ds).links["session:s1"]["A"].cwd)

    def test_conflicting_copies_give_the_same_result_in_either_file_order(self):
        one = dict(_h(0, "COPYONE inspect the parser", "A"), promptId="p1")
        two = dict(_h(0, "COPYTWO inspect the parser", "A", cwd="/other"), promptId="p2")
        call = _m(1, "workcall", "A")
        for project in ("/work", None):
            with self.subTest(project=project):
                first = self._view([one, call], [two], project)
                second = self._view([two, call], [one], project)
                self.assertEqual(first, second)
                owners, rows, payloads, link_cwd = first
                self.assertEqual((owners, link_cwd), ({"workcall": "A"}, None))  # the directory is unknown
                self.assertEqual([(r[1], r[2]) for r in rows], [("omitted", "")])
                self.assertEqual(payloads, [])

    def test_disputed_request_text_is_omitted_from_reports_and_model_requests(self):
        left = _h(1, "MARKleft investigate the parser", "T")
        right = _h(1, "MARKright commit the notes", "T")
        rest = [_m(2, "work", "T"), _h(3, "Inspect the fixture", "F", "work"), _m(4, "follow", "F")]
        for first, second in ((left, right), (right, left)):
            root = Fixture([first, *rest], extra_main=[second, first]).root
            for scope in ((), ("--project", "/work")):
                with self.subTest(first=first, scope=scope):
                    self.requests = []
                    files = self._cli(root, Path(tempfile.mkdtemp()), *scope)
                    row, follow = json.loads(files["tasks.json"])
                    self.assertEqual((row["prompt"], row["class"], row["size"], row["verdict"], row["label_status"]),
                                     ("", "unknown", "unknown", "unassessed (conflicting prompt text)",
                                      "omitted: conflicting prompt text"))
                    self.assertEqual((row["calls"], follow["calls"]), (1, 1))
                    sent, = json.loads(self.requests[0][1].split("\n\n", 1)[1])
                    self.assertEqual((sent["prompt"], sent["previous_prompt"], sent["omitted"]),
                                     ("Inspect the fixture", "", ["previous_prompt"]))
                    for marker in ("MARKleft", "MARKright"):
                        self.assertNotIn(marker, self._sent() + files["tasks.json"])

    def _sent_followup(self, root, project, prompt):
        self.requests.clear()
        with tempfile.TemporaryDirectory() as out:
            self._cli(root, Path(out), *(("--project", project) if project else ()))
        sent, = [r for _, body in self.requests for r in json.loads(body.split("\n\n", 1)[1])
                 if r["prompt"] == prompt]
        return sent

    def test_resumed_yes_uses_the_only_recorded_parent(self):
        prompt, offer = "Review the parser", "I can fix the parser."
        prior = [_h(0, prompt, "A"), _m(1, "R", "A", content=_say(offer))]
        call = _m(3, "work", "T", inp=2, cr=7, out=3)
        # The canonical graph uses the logical parent when the physical link is absent.
        for known in ({"parentUuid": "R"}, {"logicalParentUuid": "R"}):
            for incomplete in ({"parentUuid": None}, {}):
                base = _h(2, "yes", "T")
                del base["parentUuid"]
                copies = [dict(base, **known), dict(base, **incomplete)]
                for first, second in (copies, copies[::-1]):
                    root = Fixture([*prior, first, call], extra_main=[second]).root
                    for project in (None, "/work"):
                        with self.subTest(known=known, first=first, second=second, project=project):
                            ds = filter_dataset(load(root), None, None, project, None)
                            tasks = attribute(ds.full or ds)
                            self.assertEqual([(t.uuid, [c.key[0] for c in t.calls]) for t in tasks.tasks],
                                             [("A", ["R"]), ("T", ["work"])])
                            self.assertEqual(tasks.unattributed, [])
                            row, = [r for r in fit_report(ds)["tasks"] if r["prompt"] == "yes"]
                            self.assertEqual((row["route"], row["confidence"], row["verdict"]),
                                             ("accept", 1.0, "over-provisioned"))
                            self.assertEqual((row["tokens"], row["uncached_tokens"], row["output_tokens"]),
                                             (12, 5, 3))
                            sent = self._sent_followup(root, project, "yes")
                            self.assertEqual((sent["previous_prompt"], sent["assistant_before"], sent["omitted"]),
                                             (prompt, offer, []))

    def test_recovered_parent_obeys_compaction_and_session_boundaries(self):
        prior = [_h(0, "Review the parser", "A"), _m(1, "R", "A", content=_say("I can fix the parser.")),
                 {"uuid": "C", "type": "system", "subtype": "compact_boundary", "timestamp": _t(2),
                  "sessionId": "s1", "cwd": WORK, "parentUuid": None, "logicalParentUuid": "R"}]
        for parent, stop in (("C", "compaction"), (None, "start of session")):
            with self.subTest(parent=parent):
                yes = _h(3, "yes", "T")
                root = Fixture([*prior, yes, _m(4, "work", "T")], extra_main=[dict(yes, parentUuid=parent)]).root
                ds = load(root)
                event, = [e for e in ds.events if e.detail.get("uuid") == "T"]
                self.assertEqual((event.detail["previous_uuid"], event.detail["antecedent"], event.detail["context_stop"]),
                                 (None, "", stop))

    def test_disputed_parent_stops_context_and_billing_at_that_edge(self):
        left = [_h(3, "keep going", "T", "ra"), _m(7, "unresolved", "A")]
        right = [_h(3, "keep going", "T", "rb"), _m(7, "unresolved", "B")]
        rest = [_h(0, "MARKalpha inspect the parser", "A"), _h(1, "MARKbeta inspect the cache", "B"),
                _m(2, "ra", "A", content=_say("MARKalpha I can edit the parser.")),
                _m(2, "rb", "B", content=_say("MARKbeta I can edit the cache.")), _m(4, "work", "T")]
        for first, second in ((left, right), (right, left)):
            root = Fixture([*rest, *first], extra_main=[*second, *first]).root
            for project in (None, "/work"):
                with self.subTest(first=first, project=project):
                    ds = filter_dataset(load(root), None, None, project, None)
                    items, _ = llm_classify.select_items(ds, "test")
                    payload, = [i.payload for i in items if i.payload["prompt"] == "keep going"]
                    self.assertEqual((payload["previous_prompt"], payload["assistant_before"], payload["omitted"]),
                                     ("", "", ["previous_prompt"]))
                    att = attribute(ds.full or ds)
                    owners = {c.key[0]: t.uuid for t in att.tasks for c in t.calls}
                    self.assertEqual(owners, {"ra": "A", "rb": "B", "work": "T"})
                    self.assertEqual([(c.key[0], why) for c, why in att.unattributed],
                                     [("unresolved", "unattributed: conflicting parents")])
                    self.assertEqual(len(owners) + len(att.unattributed), len(ds.calls))
                    self.assertEqual(sum(c.usage.context + c.usage.output for c in ds.calls), 44)
                    sent = self._sent_followup(root, project, "keep going")
                    self.assertEqual((sent["previous_prompt"], sent["assistant_before"]), ("", ""))
                    row, = [r for r in fit_report(ds)["tasks"] if r["prompt"] == "keep going"]
                    self.assertEqual((row["route"], row["inherited_from"], row["context_omitted"]),
                                     ("uncertain", None, ["previous_prompt: context stops at conflicting parents"]))

    def test_identical_copies_still_collapse(self):
        one = dict(_h(0, "Inspect the parser", "A"), promptId="p1")
        owners, rows, payloads, link_cwd = self._view([one, _m(1, "workcall", "A")], [dict(one)], "/work")
        self.assertEqual((owners, link_cwd, len(rows), len(payloads)), ({"workcall": "A"}, WORK, 1, 1))
        self.assertEqual(rows[0][1], "direct")

    def _launch_case(self, second_at, worker_end):
        def launch(n, uuid, parent):
            return _ids(_asst(_t(n), uuid, "claude-opus-5-5", content=_launch("t")), uuid, parent, "pA")
        main = [_ids(_user(_t(0), "Review toy"), "A", None, "pA"), _m(1, "ma", "A"),
                launch(3, "m1", "missing"),  # before the queued prompt was typed at 5
                launch(second_at, "m2", "missing2"),
                _m(8, "lower", "A"), _delivered(_t(5), "Rename toy", "Q", "lower"), _m(10, "qchild", "Q")]
        worker = [_h(3, "worker", "ws"), _m(4, "w", "ws")] + ([_m(worker_end, "w2", "w")] if worker_end else [])
        att = attribute(load(Fixture(main, worker, sub_meta={"toolUseId": "t"}).root))
        return ({c.key[0]: t.uuid for t in att.all_tasks for c in t.calls},
                {c.key[0]: why for c, why in att.unattributed})

    def test_worker_launch_candidates_are_judged_by_time(self):
        # the second launch site is recorded after the worker had finished: it cannot have started it
        owners, unattributed = self._launch_case(7, None)
        self.assertEqual(owners.get("w"), "A")
        self.assertNotIn("w", unattributed)
        # both sites precede the worker's end, one on each side of the queued prompt: genuinely ambiguous
        owners, unattributed = self._launch_case(6, 9)
        self.assertNotIn("w", owners)
        self.assertEqual(unattributed["w"], "unattributed: prompt id spans a queued prompt")

    def test_sibling_inside_queue_interval_has_no_timestamp_owner(self):
        usage = {"inp": 2, "cw5": 3, "cw1": 1, "cr": 4, "out": 5}
        queue = [_h(0, "Initial request", "A"), _m(1, "first", "A", **usage),
                 _delivered(_t(2), "Rename fixture", "Q", "first"), _m(6, "child", "Q", **usage)]
        sibling = [_h(3, "Check tests", "H", "first"), _m(8, "orphan", "gap", **usage),
                   _h(9, "Review patch", "J", "H"), _m(10, "latest", "other-gap", **usage)]
        for parent in (None, "Q", "H"):
            bridge = [_ids(_tool_result(_t(7), "x", "ok"), "gap", parent)] if parent else []
            for first, second in ((queue, sibling), (sibling, queue)):
                root = Fixture(first + bridge, extra_main=second).root
                att = attribute(load(root))
                self.assertEqual([(c.key[0], why) for c, why in att.unattributed],
                                 [] if parent else [("orphan", "unattributed: queued delivery order unresolved")])
                by_id = {task_id(t): t.uuid for t in att.all_tasks}
                for project in ((), ("--project", "/work")):
                    with self.subTest(parent=parent, queue_first=first is queue, project=project):
                        with tempfile.TemporaryDirectory() as out:
                            files = self._cli(root, Path(out), "--classifier", "heuristic", *project)
                        rows = list(csv.DictReader(files["calls.csv"].splitlines()))
                        owners = {r["ts"]: by_id[r["task_id"]] if r["task_id"] else None for r in rows}
                        expected = {1: "A", 6: "Q", 8: parent, 10: "J"}
                        self.assertEqual(owners, {_t(s).replace("Z", "+00:00"): u for s, u in expected.items()})
                        totals = tuple(sum(int(r[k]) for r in rows) for k in
                                       ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output"))
                        self.assertEqual(totals, (8, 12, 4, 16, 20))

    def test_queue_upper_bound_equal_to_prompt_time_uses_recorded_order(self):
        base = [_h(0, "Initial request", "A"), _m(1, "first", "A"),
                _delivered(_t(2), "Rename fixture", "Q", "first"), _m(6, "child", "Q"),
                _m(8, "orphan", "missing")]
        # Both queues can cover H. Proving Q precedes H settles only that pair.
        other = [_delivered(_t(4), "Review output", "R", "first"), _m(7, "second-child", "R")]
        for parent, extra, expected in (("first", [], None), ("Q", [], "H"), ("Q", other, None)):
            with self.subTest(parent=parent, overlapping=bool(extra)):
                ds = load(Fixture(base + [_h(6, "Check tests", "H", parent)] + extra).root)
                att = attribute(ds)
                owners = {c.key[0]: t.uuid for t in att.tasks for c in t.calls}
                self.assertEqual(owners.get("orphan"), expected)
                self.assertEqual(att.main_methods.get("timestamp", 0), int(expected is not None))

    def test_later_prompt_cannot_close_a_childless_queue_window(self):
        # Both completions below agree on every original record, including the later
        # response under H. The missing record alone determines who owned 30 calls.
        base = [_h(0, "Review example", "A"), _m(1, "first", "A"),
                _delivered(_t(2), "Rename file", "Q", "first"),
                _h(3, "Check the tests", "H", "first"), _m(4, "later", "H")]
        unresolved = [_m(s, f"orphan-{s}", "gap") for s in range(7, 37)]
        for parent in (None, "Q", "H"):
            with self.subTest(parent=parent):
                bridge = [_ids(_tool_result(_t(6), "x", "ok"), "gap", parent)] if parent else []
                later = [_h(38, "Review the result", "J", "later"), _m(39, "tail", "another-gap")] if parent else []
                att = attribute(load(Fixture(base + unresolved + later, extra_main=bridge).root))
                owners = {c.key[0]: t.uuid for t in att.tasks for c in t.calls}
                missing = {c.key[0]: why for c, why in att.unattributed}
                expected = {"first": "A", "later": "H"}
                if parent:
                    expected.update({f"orphan-{s}": parent for s in range(7, 37)})
                if parent == "Q":  # J was entered after the observed upper bound on Q's delivery
                    expected["tail"] = "J"
                self.assertEqual(owners, expected)
                pending = {r["message"]["id"] for r in unresolved} - expected.keys()
                if parent == "H":
                    pending.add("tail")
                self.assertEqual(missing, dict.fromkeys(pending, "unattributed: queued prompt pending"))
                self.assertEqual(sum(c.usage.context + c.usage.output for t in att.tasks for c in t.calls)
                                 + sum(c.usage.context + c.usage.output for c, _ in att.unattributed), (33 if parent else 32) * 11)

    def test_disputed_source_mirror_keeps_unlinked_calls_unattributed(self):
        head = [_h(0, "Inspect the parser", "A"), _m(1, "first", "A"),
                _delivered(_t(2), "Rename file", "Q", "first", source="H")]
        red = _h(3, "MARKred change the parser", "H", "first")
        blue = _h(3, "MARKblue update the test", "H", "first")
        calls = [_m(4, "second", "H")] + [_m(s, f"orphan-{s}", f"gap-{s}") for s in range(5, 15)]
        for first, second in ((red, blue), (blue, red)):
            root = Fixture([*head, first, *calls], extra_main=[second]).root
            att = attribute(load(root))
            owners = {c.key[0]: t.uuid for t in att.tasks for c in t.calls}
            self.assertEqual(owners, {"first": "A", "second": "H"})
            self.assertEqual({c.key[0]: why for c, why in att.unattributed},
                             {f"orphan-{s}": "unattributed: queued prompt pending" for s in range(5, 15)})
            for scope in ((), ("--project", "/work")):
                with self.subTest(first=first["message"]["content"], scope=scope), tempfile.TemporaryDirectory() as out:
                    self.requests.clear()
                    files = self._cli(root, Path(out), *scope)
                    rows = list(csv.DictReader(files["calls.csv"].splitlines()))
                    by_id = {task_id(t): t.uuid for t in att.tasks}
                    calls_by_time = {r["ts"]: by_id.get(r["task_id"], r["task_id"]) for r in rows}
                    self.assertEqual(calls_by_time, {
                        **{r["timestamp"].replace("Z", "+00:00"): "" for r in calls[1:]},
                        _t(1).replace("Z", "+00:00"): "A", _t(4).replace("Z", "+00:00"): "H"})
                    self.assertEqual(sum(int(r["context"]) + int(r["output"]) for r in rows), 12 * 11)
                    for marker in ("MARKred", "MARKblue"):
                        self.assertNotIn(marker, files["tasks.json"] + self._sent())

    def test_first_child_arriving_later_changes_ownership_not_identity(self):
        base = [_h(0, "Review toy notes", "A"), _m(1, "ma", "A"),
                _delivered(_t(2), "Rename example", "Q", "missing"), _m(5, "orphan", "gone")]
        seen = []
        for lines in (base, base + [_m(10, "child", "Q")]):
            att = attribute(load(Fixture(lines).root))
            seen.append(({t.uuid: task_id(t) for t in att.all_tasks},
                         {c.key[0]: t.uuid for t in att.all_tasks for c in t.calls},
                         {c.key[0]: why for c, why in att.unattributed}))
        (ids0, own0, un0), (ids1, own1, un1) = seen
        self.assertEqual(ids0, ids1)  # the same tasks, by the same IDs
        self.assertEqual(un0, {"orphan": "unattributed: queued prompt pending"})  # not given to Q, then taken back
        self.assertEqual(un1, un0)
        self.assertEqual((own0, own1), ({"ma": "A"}, {"ma": "A", "child": "Q"}))  # new evidence, new owner


if __name__ == "__main__":
    unittest.main()
