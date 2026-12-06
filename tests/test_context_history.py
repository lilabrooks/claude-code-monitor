import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from ccmonitor.__main__ import main
from tests.test_ccmonitor import Fixture, _asst, _ids, _launch, _user


def ts(minute):
    return f"2026-02-01T00:{minute:02}:00Z"


def compact(minute, trigger, before=None, after=None, cwd="/work/repo"):
    return {"sessionId": "s1", "cwd": cwd, "type": "system", "subtype": "compact_boundary",
            "timestamp": ts(minute), "compactMetadata": {
                "trigger": trigger, "preTokens": before, "postTokens": after,
                "freeText": "private marker detail"}}


class ContextHistoryTests(unittest.TestCase):
    def setUp(self):
        model = "claude-sonnet-5-5"
        first = _ids(_asst(ts(2), "one", model, inp=10, cw5=4, cw1=6, cr=20, out=99,
                           content=_launch("launch")), "a1", "u1")
        second = _ids(_asst(ts(7), "two", model, inp=11), "a2", "u2")
        marker = dict(compact(3, "manual", 40, 12), uuid="fixture-compaction")
        main_rows = [_ids(_user(ts(1), "Find the config"), "u1"), first, marker,
                     compact(4, "auto", 100, 10, "/other"), _ids(_user(ts(6), "Commit the change"), "u2"), second]
        worker_call = _asst(ts(8), "worker", model, inp=2, cw5=9, cr=30)
        del worker_call["message"]["usage"]["cache_creation"]
        fx = Fixture(main_rows, [compact(5, "auto", 38), worker_call], sub_meta={"toolUseId": "launch"}, extra_main=[marker],
                     more_subs={"second": ([_asst(ts(9), "worker2", model, inp=123)], {})})
        self.addCleanup(fx.tmp.cleanup)
        self.root = fx.root
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.scan_args = ["--no-config", "--classifier", "heuristic", "--projects-dir", str(self.root),
                          "--out", tmp.name]

    def run_cli(self, args, expected=0):
        output = io.StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            self.assertEqual(main(args), expected, output.getvalue())
        return output.getvalue()

    def dashboard(self):
        self.run_cli(["dashboard", "--no-config", "--from", str(self.out)])
        html = (self.out / "dashboard.html").read_text()
        return json.loads(html.split('<script id="context-history-data" type="application/json">', 1)[1]
                          .split("</script>", 1)[0])

    def test_observed_calls_owners_compactions_and_window_boundaries(self):
        self.run_cli(self.scan_args + ["--project", "/work", "--since", ts(2), "--until", ts(10)])
        history = self.dashboard()
        self.assertIs(history["available"], True)
        self.assertEqual(len(history["threads"]), 3)
        main_thread, worker1, worker2 = history["threads"]
        self.assertEqual([t["label"] for t in history["threads"]],
                         ["Session 1 · Main", "Session 1 · Worker 1", "Session 1 · Worker 2"])
        first, marker, second = main_thread["events"]
        self.assertEqual((first["kind"], first["context"], first["cache_read"], first["cache_write_5m"],
                          first["cache_write_1h"]), ("call", 40, 20, 4, 6))
        self.assertEqual((marker["trigger"], marker["before"], marker["after"]), ("manual", 40, 12))
        auto, worker_call = worker1["events"]
        self.assertEqual((auto["trigger"], auto["before"], auto["after"]), ("auto", 38, None))
        self.assertEqual((worker_call["context"], worker_call["write_ttl_known"]), (41, False))
        self.assertEqual(first["task"], worker_call["task"])
        self.assertNotEqual(first["task"], second["task"])
        self.assertEqual(worker2["events"][0]["context"], 123)
        self.assertNotIn("private marker", json.dumps(history))
        self.assertNotIn(str(self.root), json.dumps(history))
        self.run_cli(self.scan_args + ["--since", ts(7), "--until", ts(9), "--project", "/work"])
        filtered = [e for t in self.dashboard()["threads"] for e in t["events"]]
        self.assertEqual([e["context"] for e in filtered], [11, 41])

    def test_legacy_reports_keep_the_dashboard_usable(self):
        self.run_cli(self.scan_args)
        path = self.out / "usage.json"
        report = json.loads(path.read_text())
        del report["context_threads"]
        path.write_text(json.dumps(report))
        path = self.out / "calls.csv"
        with path.open(newline="") as f:
            reader = csv.DictReader(f)
            fields = [k for k in reader.fieldnames if k not in ("context_thread", "cache_write_ttl_known")]
            rows = list(reader)
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        self.assertEqual(self.dashboard(), {"available": False, "threads": []})

    def test_mixed_reports_cannot_load_another_scans_compactions(self):
        self.run_cli(self.scan_args)
        self.dashboard()
        original = (self.out / "dashboard.html").read_bytes()
        report = (self.out / "usage.json").read_bytes()
        self.run_cli(self.scan_args)
        (self.out / "usage.json").write_bytes(report)
        message = self.run_cli(["dashboard", "--no-config", "--from", str(self.out)], 1)
        self.assertIn("different scans", message)
        self.assertEqual((self.out / "dashboard.html").read_bytes(), original)
