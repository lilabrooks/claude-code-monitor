import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ccmonitor.__main__ import main
from ccmonitor.monthly import monthly_reviews

DEMO = Path(__file__).resolve().parents[1] / "examples/demo/projects"


def task(category, daily, flagged=False, unowned=False):
    return dict(c=category, flag=flagged, unattributed=unowned,
                days={day: [1, 10, 20, 30, 40, 50] for day in daily}, pricesByDay=daily)


def report(as_of, since=None, until=None):
    return dict(generated_at=as_of, source=dict(filters=dict(since=since, until=until)))


class MonthComparisonTests(unittest.TestCase):
    def test_mtd_leap_day_ownership_and_whole_task_trial(self):
        data = [task("chore", {"2024-01-29": [10, 4, 8], "2024-01-30": [100, 10, 12],
                               "2024-02-01": [20, 16, 12], "2024-02-29": [20, 10, 18]}, True),
                task("unattributed", {"2024-02-05": [9]}, unowned=True)]
        review = monthly_reviews(data, report("2024-02-29T15:00:00Z"))["2024-02"]
        current, previous = review["current"], review["previous"]
        self.assertEqual((previous["end"], previous["totals"]["calls"]), ("2024-01-29", 1))
        self.assertEqual((current["end"], current["coverage"]), ("2024-02-29", "observed"))
        totals = current["totals"]
        self.assertEqual((totals["tasks"], totals["calls"], totals["flagged"]), (1, 3, 1))
        self.assertEqual((totals["cost"], totals["savings"]), (49 / 1e9, 10 / 1e9))
        self.assertEqual([totals[k] for k in ("input", "cache_write_5m", "cache_write_1h",
                                              "cache_read", "output")], [30, 60, 90, 120, 150])
        self.assertEqual(current["types"]["unattributed"]["tasks"], 0)

    def test_partial_scan_and_unknown_costs(self):
        data = [task("analysis", {"2025-01-25": [None]}),
                task("chore", {"2025-02-01": [12, None]}, True)]
        item = monthly_reviews(data, report("2025-04-05T00:00:00Z", "2025-01-10T06:00:00Z",
                                            "2025-03-01T00:00:00Z"))["2025-02"]
        self.assertEqual(item["previous"]["coverage"], "partial")
        self.assertIsNone(item["previous"]["totals"]["cost"])
        self.assertEqual(item["previous"]["totals"]["unpriced"], 1)
        self.assertEqual(item["current"]["coverage"], "observed")
        self.assertIsNone(item["current"]["totals"]["savings"])
        self.assertEqual(item["current"]["totals"]["unpriced_trials"], 1)
        self.assertEqual(item["current"]["totals"]["cost"], 12 / 1e9)
        january = monthly_reviews(data, {})["2025-01"]
        self.assertEqual(january["current"]["coverage"], "partial")
        self.assertEqual(january["previous"]["coverage"], "empty")
        self.assertIsNone(january["previous"]["totals"]["cost"])

    def test_quiet_current_month_and_private_category(self):
        data = [task("private/arbitrary-name", {"2025-01-12": [0]})]
        reviews = monthly_reviews(data, report("2025-02-15T00:00:00Z"))
        self.assertEqual(reviews["2025-02"]["current"]["coverage"], "empty")
        self.assertEqual(list(reviews["2025-01"]["current"]["types"]), ["unknown"])
        self.assertNotIn("private", json.dumps(reviews))

    def test_partial_trials_never_mix_calls_or_choose_scope_day_by_day(self):
        mixed = task("chore", {"2025-01-01": [None, None, None],
                               "2025-01-02": [100, None, None],
                               "2025-01-03": [50, 20, 40],
                               "2025-01-04": [80, 45, 10]}, flagged=True)
        totals = monthly_reviews([mixed], {})["2025-01"]["current"]["totals"]
        self.assertEqual((totals["unpriced"], totals["unpriced_trials"]), (1, 2))
        self.assertEqual(totals["cost"], 230 / 1e9)
        self.assertEqual(totals["savings"], (130 - max(20 + 45, 40 + 10)) / 1e9)

    def test_no_comparable_flagged_calls_is_distinct_from_zero_savings(self):
        unpriced = task("chore", {"2025-01-01": [80, None]}, flagged=True)
        unchanged = task("analysis", {"2025-01-02": [20]})
        totals = monthly_reviews([unpriced, unchanged], {})["2025-01"]["current"]["totals"]
        self.assertEqual(totals["cost"], 100 / 1e9)
        self.assertIsNone(totals["savings"])
        free = task("chore", {"2025-01-03": [0, 0]}, flagged=True)
        with_free = monthly_reviews([unpriced, unchanged, free], {})["2025-01"]["current"]["totals"]
        self.assertEqual(with_free["savings"], 0)


class MonthNarrativeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(DEMO), "--cost", "--out", tmp.name]), 0)
        self.dashboard = self.out / "dashboard.html"
        self.stub = self.enterContext(patch("ccmonitor.monthly_narrative.bedrock_client"))
        self.messages = self.stub.return_value.messages
        self.messages.create.return_value = SimpleNamespace(stop_reason="end_turn", content=[
            SimpleNamespace(type="text", text="Try the reviewed model. </script> __TASKS_JSON__")])

    def command(self, *args):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            status = main(["dashboard", "--no-config", "--from", str(self.out), *args])
        return status, output.getvalue()

    def test_default_and_preview_offline_then_send_only_preview_and_cache(self):
        self.assertEqual(self.command()[0], 0)
        status, preview = self.command("--preview-month", "2026-02")
        self.assertEqual(status, 0)
        self.stub.assert_not_called()
        evidence = json.loads(preview)
        self.assertEqual(set(evidence), {"as_of", "current", "previous"})
        self.assertEqual(set(evidence["current"]), {"start", "end", "coverage", "totals", "types"})
        self.assertGreater(evidence["current"]["totals"]["calls"], 0)
        self.assertNotIn("orchard", preview)
        args = ("--summarize-month", "2026-02", "--summary-model", "approved-model", "--aws-region", "test")
        self.assertEqual(self.command(*args)[0], 0)
        self.stub.assert_called_once_with("test")
        sent = self.messages.create.call_args.kwargs
        self.assertEqual(json.loads(sent["messages"][0]["content"]), evidence)
        self.assertEqual(sent["model"], "approved-model")
        self.assertEqual(self.command(*args)[0], 0)
        self.assertEqual(self.command()[0], 0)
        self.messages.create.assert_called_once()
        html = self.dashboard.read_text()
        self.assertIn("Try the reviewed model.", html)
        self.assertNotIn("model. </script>", html)
        self.assertIn("__TASKS_JSON__", html)
        self.assertEqual(self.command(*args[:-3], "second-model")[0], 0)
        self.assertEqual(self.messages.create.call_count, 2)

    def test_changed_evidence_and_failed_response_preserve_good_files(self):
        args = ("--summarize-month", "2026-02", "--summary-model", "approved-model")
        self.assertEqual(self.command(*args)[0], 0)
        cache = self.out / "monthly-review-2026-02.json"
        prior = self.dashboard.read_bytes(), cache.read_bytes()
        self.messages.create.return_value = SimpleNamespace(stop_reason="max_tokens", content=[])
        self.assertEqual(self.command(*args[:-1], "other")[0], 1)
        self.assertEqual((self.dashboard.read_bytes(), cache.read_bytes()), prior)
        # A scan filter changes coverage for the previous period and invalidates this explanation.
        path = self.out / "usage.json"
        report_data = json.loads(path.read_text())
        report_data["source"]["filters"]["since"] = "2026-01-05T00:00:00Z"
        path.write_text(json.dumps(report_data))
        self.assertEqual(self.command()[0], 0)
        self.assertNotIn("Try the reviewed model.", self.dashboard.read_text())
        self.assertEqual(self.messages.create.call_count, 2)

    def test_invalid_month_or_destination_makes_no_call(self):
        args = ("--summarize-month", "2026-02", "--summary-model", "approved-model")
        self.assertEqual(self.command(*args, "--output", str(self.out / "tasks.json"))[0], 1)
        self.assertEqual(self.command("--summarize-month", "../private", "--summary-model", "model")[0], 1)
        self.stub.assert_not_called()
