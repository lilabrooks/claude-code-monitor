import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from ccmonitor.__main__ import main
from ccmonitor.dashboard import snapshot
from ccmonitor.pricing import PriceBook


DEMO = Path(__file__).resolve().parents[1] / "examples/demo/projects"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(DEMO), "--out", str(self.out), "--cost"]), 0)

    def test_demo_costs_dates_and_late_worker(self):
        tasks = snapshot(self.out, PriceBook())
        self.assertEqual({task["c"] for task in tasks}, {
            "analysis", "chore", "architecture", "implementation",
            "debugging", "exploration", "research", "conversation",
        })
        original = {t["c"]: t for t in tasks if t["id"].startswith("demo@")}
        analysis, chore = original["analysis"], original["chore"]
        self.assertEqual(analysis["days"]["2026-02-01"], [1, 200, 1000, 0, 3100, 150])
        self.assertFalse(analysis["flag"])
        self.assertEqual(chore["days"]["2026-02-01"], [1, 3800, 6000, 9000, 42000, 1200])
        self.assertTrue(chore["flag"])
        self.assertEqual(chore["src"], "Heuristic")
        self.assertEqual(chore["trials"], [["", "Sonnet 5.5", "medium"]])
        self.assertEqual(chore["pricesByDay"]["2026-02-01"], [149600000, 74800000])

    def test_archive_spend_and_trial(self):
        tasks = snapshot(self.out, PriceBook())
        actual = savings = 0
        for task in tasks:
            for day_prices in task["pricesByDay"].values():
                actual += day_prices[0]
                if task["flag"]:
                    savings += day_prices[0] - max(day_prices[1:])
        self.assertAlmostEqual(actual / 1e9, 495.14, places=2)
        self.assertAlmostEqual(savings / 1e9, 385.05, places=2)
        frost = next(t for t in tasks if t.get("request", "").startswith("Locate the frost alarm"))
        day = "2026-01-08"
        self.assertEqual(frost["c"], "exploration")
        self.assertEqual(frost["days"][day][0], 72)
        self.assertEqual(sum(frost["days"][day][1:]), 10272628)
        self.assertEqual(frost["pricesByDay"][day], [179231634750, 23570170900])

    def test_generated_standalone_html_keeps_prompt_as_data(self):
        tasks = self.out / "tasks.json"
        rows = json.loads(tasks.read_text())
        row = next(r for r in rows if r["verdict"] == "over-provisioned")
        row["prompt"] = "Review </script><script>untrusted()</script>"
        tasks.write_text(json.dumps(rows))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["dashboard", "--no-config", "--from", str(self.out)]), 0)
        html = (self.out / "dashboard.html").read_text()
        self.assertNotIn("<script>untrusted()", html)
        data = html.split('<script id="snapshot" type="application/json">')[1].split("</script>")[0]
        rendered = next(r for r in json.loads(data) if r["id"] == row["id"])
        self.assertEqual(rendered["request"], row["prompt"])

    def test_unowned_call_included_and_missing_rate_stays_unknown(self):
        calls = self.out / "calls.csv"
        with calls.open() as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames
            extra = dict(next(reader), task_id="", model="unpriced")
        with calls.open("a", newline="") as f:
            csv.DictWriter(f, fields).writerow(extra)
        unatt = snapshot(self.out, PriceBook())[-1]
        self.assertTrue(unatt["unattributed"])
        self.assertEqual(unatt["pricesByDay"][extra["ts"][:10]], [None])

    def test_old_export_has_actionable_error(self):
        (self.out / "calls.csv").write_text("ts,session,input\n")
        message = io.StringIO()
        with redirect_stderr(message):
            self.assertEqual(main(["dashboard", "--no-config", "--from", str(self.out)]), 1)
        self.assertIn("Regenerate", message.getvalue())
        self.assertFalse((self.out / "dashboard.html").exists())

    def test_invalid_report_pairs_preserve_previous_dashboard(self):
        task_file = self.out / "tasks.json"
        rows = json.loads(task_file.read_text())
        destination = self.out / "dashboard.html"
        destination.write_text("last good report")
        files = set(self.out.iterdir())
        cases = [
            ([*rows, rows[0]], "Duplicate task ID"),
            (rows[1:], "missing task"),
            ([dict(rows[0], calls=rows[0]["calls"] + 1), *rows[1:]], "Task totals differ"),
        ]
        for invalid, problem in cases:
            with self.subTest(problem=problem):
                task_file.write_text(json.dumps(invalid))
                errors = io.StringIO()
                with redirect_stderr(errors):
                    self.assertEqual(main(["dashboard", "--no-config", "--from", str(self.out)]), 1)
                self.assertIn(problem, errors.getvalue())
                self.assertEqual(destination.read_text(), "last good report")
                self.assertEqual(set(self.out.iterdir()), files)
