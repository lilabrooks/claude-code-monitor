import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ccmonitor.__main__ import main
from ccmonitor.dashboard import snapshot
from ccmonitor.llm_classify import select_items
from ccmonitor.parse import load
from ccmonitor.pricing import PriceBook
from tests.test_ccmonitor import Fixture, _asst, _ids, _launch, _user


class TaskReportTests(unittest.TestCase):
    def test_prompts_with_identical_timestamps_keep_distinct_owners_and_labels(self):
        ts = "2026-01-31T23:59:00Z"
        first, second = "Review the parser", "Rename the config key"
        records = [
            _ids(_user(ts, first), "u1"),
            _ids(_user(ts, second), "u2"),
            _ids(_asst("2026-01-31T23:59:01Z", "one", "claude-opus-5-5", inp=10,
                       content=_launch("launch")), "a1", "u1"),
            _ids(_asst("2026-01-31T23:59:02Z", "two", "claude-opus-5-5", inp=20), "a2", "u2"),
        ]
        worker = [_asst("2026-02-01T00:01:00Z", "child", "claude-opus-5-5", inp=40)]
        fx = Fixture(records, worker, sub_meta={"toolUseId": "launch"})
        self.addCleanup(fx.tmp.cleanup)
        with tempfile.TemporaryDirectory() as reports, redirect_stdout(io.StringIO()):
            args = ["--no-config", "--projects-dir", str(fx.root), "--out", reports]
            self.assertEqual(main(args), 0)
            out = Path(reports)
            rows = json.loads((out / "tasks.json").read_text())
            owners = {r["prompt"]: r["id"] for r in rows}
            self.assertEqual(len(set(owners.values())), 2)
            items, _ = select_items(load(fx.root), "test")
            self.assertEqual({i.task_id for i in items}, set(owners.values()))
            with (out / "calls.csv").open() as f:
                exported = {int(r["input"]): r["task_id"] for r in csv.DictReader(f)}
            self.assertEqual(exported, {10: owners[first], 20: owners[second], 40: owners[first]})
            self.assertEqual(len(snapshot(out, PriceBook())), 2)

            self.assertEqual(main([*args, "--since", "2026-02-01T00:00:00Z"]), 0)
            filtered = json.loads((out / "tasks.json").read_text())
            self.assertEqual([(r["id"], r["calls"]) for r in filtered], [(owners[first], 1)])

    def test_trial_only_reprices_main_calls_above_the_ceiling(self):
        prompt = _ids(_user("2026-01-31T23:58:00Z", "Rename the config key"), "u")
        opus = "claude-opus-5-5"
        records = [
            prompt,
            _ids(_asst("2026-01-31T23:59:00Z", "one", opus, inp=1000, cw5=100, cw1=100,
                       cr=100, out=10, content=_launch("launch")), "a1", "u"),
            _ids(_asst("2026-01-31T23:59:15Z", "two", "claude-haiku-5-5", inp=1000, out=0), "a2", "a1"),
        ]
        # On the local calendar the worker ran in January, but its UTC call date is February 1.
        worker = [_asst("2026-01-31T19:01:00-05:00", "child", opus, inp=1000, out=0)]
        fx = Fixture(records, worker, sub_meta={"toolUseId": "launch"})
        self.addCleanup(fx.tmp.cleanup)
        with tempfile.TemporaryDirectory() as reports, redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(fx.root), "--out", reports]), 0)
            task, = snapshot(Path(reports), PriceBook())
        self.assertTrue(task["flag"])
        self.assertEqual(task["days"]["2026-01-31"], [2, 2000, 100, 100, 100, 10])
        self.assertEqual(task["days"]["2026-02-01"], [1, 1000, 0, 0, 0, 0])
        # Nanodollars using the bundled table. The Haiku call costs 100,000 in both cases.
        self.assertEqual(task["pricesByDay"]["2026-01-31"], [5_620_000, 2_860_000])
        self.assertEqual(task["pricesByDay"]["2026-02-01"], [4_000_000, 4_000_000])

    def test_linked_continuation_at_same_instant_follows_transcript_order(self):
        ts = "2026-01-31T23:59:00Z"
        prompt = "Research how rainfall units are defined"
        lines = [
            _ids(_user(ts, prompt), "z-parent"),
            _ids(_asst(ts, "research", "claude-opus-5-5"), "reply", "z-parent"),
            _ids(_user(ts, "continue"), "a-child", "reply"),
            _ids(_asst(ts, "followup", "claude-opus-5-5"), "last", "a-child"),
        ]
        fx = Fixture(lines)
        self.addCleanup(fx.tmp.cleanup)
        with tempfile.TemporaryDirectory() as reports, redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(fx.root), "--out", reports]), 0)
            tasks = {t["prompt"]: t for t in json.loads((Path(reports) / "tasks.json").read_text())}
        self.assertEqual(tasks["continue"]["route"], "inherit")
        self.assertEqual(tasks["continue"]["inherited_from"]["task"], tasks[prompt]["id"])

    def test_cost_export_distinguishes_an_unpriced_model_from_a_zero_rate(self):
        records = [
            _user("2026-01-01T00:00:00Z", "Review the schema"),
            _asst("2026-01-01T00:01:00Z", "one", "new-model", inp=50),
            _asst("2026-01-01T00:02:00Z", "two", "free-model", inp=50),
        ]
        fx = Fixture(records)
        self.addCleanup(fx.tmp.cleanup)
        with tempfile.TemporaryDirectory() as reports, redirect_stdout(io.StringIO()):
            out = Path(reports)
            rates = out / "pricing.json"
            rates.write_text(json.dumps({
                "defaults": {"cache_read_multiplier": 1, "cache_write_1h_multiplier": 1,
                             "cache_write_5m_multiplier": 1},
                "models": {"free-model": {"input": 0, "output": 0}},
            }))
            self.assertEqual(main(["--no-config", "--projects-dir", str(fx.root), "--out", reports,
                                   "--cost", "--pricing", str(rates)]), 0)
            with (out / "calls.csv").open() as f:
                amounts = {r["model"]: r["usd"] for r in csv.DictReader(f)}
            self.assertEqual(amounts["new-model"], "")
            self.assertEqual(float(amounts["free-model"]), 0)
            self.assertEqual(json.loads((out / "usage.json").read_text())["unpriced_models"], {"new-model": 1})
