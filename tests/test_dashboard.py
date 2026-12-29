import csv
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from ccmonitor.__main__ import main
from ccmonitor.dashboard import snapshot
from ccmonitor.pricing import PriceBook
from tests.test_ccmonitor import Fixture, _asst, _ids, _launch, _tool_result, _user


DEMO = Path(__file__).resolve().parents[1] / "examples/demo/projects"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(DEMO), "--out", str(self.out), "--cost"]), 0)

    def replace_tasks(self, rows):
        path = self.out / "tasks.json"
        path.write_text(json.dumps(rows))
        usage = self.out / "usage.json"
        report = json.loads(usage.read_text())
        report["tasks_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        usage.write_text(json.dumps(report))

    def build(self, *args):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["dashboard", "--no-config", "--from", str(self.out), *args]), 0)
        return (self.out / "dashboard.html").read_text(encoding="utf-8")

    @staticmethod
    def data(html, name):
        return json.loads(html.split(f'<script id="{name}" type="application/json">', 1)[1].split("</script>", 1)[0])

    def test_settings_show_the_scan_threshold_and_original_policy_without_local_paths(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(DEMO), "--out", str(self.out),
                                   "--min-confidence", "0.92"]), 0)
        html = self.build("--available-model", "claude-opus-5-5")
        reporting = self.data(html, "inspection-data")["reporting"]
        self.assertEqual(reporting["confidence"], 0.92)
        self.assertTrue(reporting["limitedModels"])
        self.assertEqual(self.data(html, "review-settings")["policy"]["exploration"]["large"][2:], ["mid", "high"])
        self.assertNotIn(str(self.out), html)
        self.assertNotIn(str(DEMO), html)
        self.assertNotIn("__NAVIGATION_JS__", html)
        self.assertNotIn("__SETTINGS_JS__", html)
        report_path = self.out / "usage.json"
        report = json.loads(report_path.read_text())
        del report["source"]["min_confidence"]
        report_path.write_text(json.dumps(report))
        legacy = self.data(self.build(), "inspection-data")["reporting"]
        self.assertIsNone(legacy["confidence"])
        self.assertFalse(legacy["limitedModels"])

    def test_comparison_prices_by_day_preserve_policy_and_exclude_workers(self):
        default = self.build()
        html = self.build("--available-model", "claude-opus-5-5", "--available-model", "unpriced",
                          "--available-model", "claude-sonnet-5-5", "--available-model", "claude-opus-5-5")
        models = self.data(html, "review-settings")["models"]
        self.assertEqual([m["id"] for m in models], ["claude-opus-5-5", "unpriced", "claude-sonnet-5-5"])
        tasks = self.data(html, "snapshot")
        self.assertEqual(tasks[0]["alternatives"], {"2026-01-08": [47_140_341_800, None, 23_570_170_900]})
        self.assertEqual(tasks[0]["pricesByDay"]["2026-01-08"], [179_231_634_750, 23_570_170_900])
        self.assertEqual(tasks[4]["alternatives"]["2026-01-31"][0], 33_560_000)
        self.assertNotIn("2026-02-01", tasks[4]["alternatives"])
        self.assertEqual(tasks[4]["pricesByDay"]["2026-02-01"], [251_000])
        months = self.data(html, "monthly-reviews")
        self.assertEqual(months, self.data(default, "monthly-reviews"))
        self.assertNotIn(tasks[0]["reviewKey"], json.dumps(months))
        self.assertNotIn("alternatives", json.dumps(months))

    def test_comparison_applies_custom_rates_per_call_and_endpoint(self):
        model = "us.anthropic.claude-opus-5-5"
        fixture = Fixture([_user("2026-01-01T00:00:00Z", "Find a setting"),
                           _asst("2026-01-01T00:01:00Z", "a", model, inp=50, cw5=50, out=10),
                           _asst("2026-01-01T00:02:00Z", "b", model, inp=50, cw1=50, cr=1, out=10)])
        self.addCleanup(fixture.tmp.cleanup)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(fixture.root), "--out", str(self.out)]), 0)
        rates = PriceBook().table()
        rates["endpoint_multiplier"]["regional"] = 2
        custom = "private</script><script>__REVIEWS_JS__"
        rates["models"][custom] = dict(input=1, output=2, cache_write_5m=3, cache_write_1h=4, cache_read=5,
                                       long_context=dict(threshold_tokens=100, input=6, output=7))
        price_file = self.out / "prices.json"
        price_file.write_text(json.dumps(rates))
        html = self.build("--pricing", str(price_file), "--available-model", custom)
        self.assertNotIn(custom, html)
        self.assertEqual(self.data(html, "review-settings")["models"][0]["id"], custom)
        events = self.data(html, "context-history-data")["threads"][0]["events"]
        self.assertEqual([e["endpoint"] for e in events], ["regional", "regional"])
        task, = self.data(html, "snapshot")
        # The first call is exactly at threshold. Only the second uses long-context prices.
        expected = ((50+150+20) + (300+200+5+70)) * 2000
        self.assertEqual(task["alternatives"], {"2026-01-01": [expected]})
        self.assertNotIn("threshold_tokens", html)

    def test_review_identity_survives_task_id_changes_and_has_collection_scope(self):
        ts = "2026-01-01T00:00:00Z"
        rows = [_ids(_user(ts, "Find the setting"), "u1"),
                _ids(_asst("2026-01-01T00:01:00Z", "a", "claude-opus-5-5"), "a1", "u1")]
        fixture = Fixture(rows)
        self.addCleanup(fixture.tmp.cleanup)

        def scan(*extra):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["--no-config", "--projects-dir", str(fixture.root),
                                       "--out", str(self.out), *extra]), 0)
            html = self.build()
            return self.data(html, "snapshot"), self.data(html, "review-settings")["scope"]

        (first,), scope = scan()
        rows.insert(1, _ids(_user(ts, "Find the setting"), "u2"))
        rows.append(_ids(_asst("2026-01-01T00:02:00Z", "b", "claude-opus-5-5"), "a2", "u2"))
        (fixture.root / "-work-repo/s1.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
        pair, next_scope = scan("--since", ts)
        self.assertEqual(scope, next_scope)
        self.assertEqual(len({t["reviewKey"] for t in pair}), 2)
        updated = next(t for t in pair if t["id"].endswith("#u1"))
        self.assertNotEqual(first["id"], updated["id"])
        self.assertEqual(first["reviewKey"], updated["reviewKey"])
        self.assertNotEqual(scan("--project", "/work/repo")[1], scope)
        self.assertNotEqual(scan("--entrypoint", "cli")[1], scope)

    def test_project_names_default_on_independently_of_request_excerpts(self):
        def first_project(html):
            return self.data(html, "context-history-data")["threads"][0]["events"][0]["project"]

        task_file = self.out / "tasks.json"
        rows = json.loads(task_file.read_text())
        row = next(t for t in rows if t["verdict"] == "right-sized")
        row["prompt"] = "private </script><script>injected()</script> __INSPECTION_JS__"
        row["accepted_offer"] = "private offer"
        self.replace_tasks(rows)
        default = self.build()
        self.assertNotIn("private offer", default)
        self.assertNotIn("injected()", default)
        self.assertNotIn("/example/orchard", default)
        self.assertEqual(first_project(default), "orchard")
        self.assertTrue(self.data(default, "inspection-data")["projectNames"])
        named = self.build("--include-project-names")
        self.assertEqual(first_project(named), "orchard")
        self.assertNotIn("/example/orchard", named)
        self.assertNotIn("injected()", named)
        opt_in = self.build("--include-requests", "--hide-project-names")
        self.assertNotIn("<script>injected()", opt_in)
        rendered = next(t for t in self.data(opt_in, "snapshot") if t["id"] == row["id"])
        self.assertEqual(rendered["request"], row["prompt"])
        self.assertEqual(rendered["offer"], row["accepted_offer"])
        self.assertEqual(first_project(opt_in), "Project 1")
        self.assertFalse(self.data(opt_in, "inspection-data")["projectNames"])

    def test_duplicate_project_labels_are_distinct_and_stable_across_calls(self):
        path = self.out / "calls.csv"
        with path.open() as f:
            reader = csv.DictReader(f)
            fields, calls = reader.fieldnames, list(reader)
        paths = ["/client-a/api", "/client-a/repoq/", "/client-a/api", r"C:\client-b\api",
                 "", "/client-b/api (Project 1)", "/client-b/<b>&app"]
        for call, project in zip(calls, paths):
            call["project"] = project
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fields)
            writer.writeheader()
            writer.writerows(calls)

        def labels(html):
            events = self.data(html, "inspection-data")["legacy"]
            if not events:
                events = [e for t in self.data(html, "context-history-data")["threads"]
                          for e in t["events"] if e["kind"] == "call"]
            return [e["project"] for e in sorted(events, key=lambda e: e["ts"])[:len(paths)]]

        html = self.build()
        names = labels(html)
        self.assertEqual(len(set(names)), 6)
        self.assertEqual(names[0], names[2])
        self.assertEqual(names[0], "api [Project 1]")
        self.assertEqual(names[1], "repoq")
        self.assertEqual(names[3:], ["api (Project 3)", "Project 4", "api (Project 1)", "<b>&app"])
        self.assertNotIn("/client-a", html)
        self.assertNotIn("client-b", html)
        self.assertNotIn("<b>&app", html)
        hidden = self.build("--hide-project-names")
        self.assertNotIn("repoq", hidden)
        self.assertEqual(labels(hidden), [f"Project {i}" for i in (1, 2, 1, 3, 4, 5, 6)])
        # Reports without thread metadata use the same labels in the legacy event list.
        report = self.out / "usage.json"
        data = json.loads(report.read_text())
        del data["context_threads"]
        report.write_text(json.dumps(data))
        self.assertEqual(labels(self.build()), names)

    def test_call_components_reconcile_with_tasks_and_pricing_override(self):
        rates = PriceBook().table()
        del rates["models"]["claude-opus-4-1"]
        rates["models"]["claude-opus-5-5"] = {"input": 0, "output": 0}
        custom = self.out / "custom.json"
        custom.write_text(json.dumps(rates))
        for args in ([], ["--pricing", str(custom)]):
            html = self.build(*args)
            history = self.data(html, "context-history-data")
            calls = [e for thread in history["threads"] for e in thread["events"] if e["kind"] == "call"]
            self.assertEqual(len(calls), 316)
            for e in calls:
                self.assertEqual(e["cost"], None if e["parts"] is None else sum(e["parts"]))
            for task in self.data(html, "snapshot"):
                for day, prices in task["pricesByDay"].items():
                    costs = [e["cost"] for e in calls if e["task"] == task["n"] and e["ts"].startswith(day)]
                    known = [cost for cost in costs if cost is not None]
                    self.assertEqual(sum(known) if known else None, prices[0])
            if args:
                self.assertIsNone(calls[0]["parts"])
                self.assertIn([0]*5, [e["parts"] for e in calls])
            else:
                first = [e for e in calls if e["task"] == 1]
                self.assertEqual(sum(e["parts"][1]+e["parts"][2] for e in first), 159_018_228_750)
                self.assertEqual(sum(e.get("overlap", 0) for e in calls), 27_924_625)

    def test_project_slices_keep_same_day_trials_workers_and_price_gaps_separate(self):
        day = "2026-01-08"

        def call(i, folder, model="claude-opus-5-6"):
            msg = _asst(f"{day}T01:00:0{i}Z", f"p{i}", model, inp=100_000, out=0,
                        content=_launch("launch") if i == 1 else None)
            return _ids(dict(msg, cwd="/local/" + folder), f"m{i}", f"m{i-1}")

        fixture = Fixture([_ids(_user(f"{day}T01:00:00Z", "find the matching files"), "m0", None, "p"),
                           call(1, "alpha"), call(2, "beta"), call(3, "beta", "unpriced")],
                          [call(4, "worker")], sub_meta={"toolUseId": "launch"})
        self.addCleanup(fixture.tmp.cleanup)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(fixture.root),
                                   "--out", str(self.out), "--cost"]), 0)
        html = self.build("--available-model", "claude-sonnet-5-5")
        task, = self.data(html, "snapshot")
        self.assertEqual(task["pricesByDay"][day], [1_200_000_000, 800_000_000])
        self.assertEqual(task["modelTrials"], {"unpriced": ["unpriced"]})
        views = self.data(html, "inspection-data")["projects"]
        self.assertEqual(set(views), {"alpha", "beta", "worker"})
        for name, view in views.items():
            part = view["parts"]["1"]
            worker = name == "worker"
            self.assertFalse(part["whole"])
            self.assertEqual(part["flag"], not worker)
            self.assertEqual(part["days"][day][0], 2 if name == "beta" else 1)
            self.assertEqual(part["alternatives"], {} if worker else {day: [200_000_000]})
            self.assertEqual(part["pricesByDay"][day], [400_000_000, 400_000_000 if worker else 200_000_000])
            self.assertEqual(part["mainByDay"], {} if worker else {day: part["days"][day][0]})
            self.assertEqual(bool(part["gaps"]), name == "beta")
        self.assertEqual(views["beta"]["parts"]["1"]["gaps"][day]["recorded"], {"unpriced": 1})
        hidden = self.data(self.build("--hide-project-names", "--available-model", "claude-sonnet-5-5"),
                           "inspection-data")["projects"]
        self.assertEqual(set(hidden), {"Project 1", "Project 2", "Project 3"})
        self.assertEqual(hidden["Project 2"], views["beta"])
        self.assertNotIn("alpha", json.dumps(self.data(html, "monthly-reviews")))

    def test_partial_rates_keep_matched_calls_within_one_flagged_task(self):
        day = "2026-01-08"
        unknown = "claude-opus-unlisted</script>"

        def call(i, model):
            return _ids(_asst(f"{day}T01:00:0{i}Z", f"p{i}", model, inp=100_000, out=0,
                              content=_launch("tu1") if i == 1 else None), f"m{i}", f"m{i-1}")

        fixture = Fixture([_ids(_user(f"{day}T01:00:00Z", "find the matching files"), "m0", None, "p"),
                           call(1, "claude-opus-5-6"), call(2, unknown), call(3, unknown),
                           call(4, "claude-sonnet-4-6")],
                          [call(5, "worker-no-rate"), call(6, "claude-opus-5-6")], sub_meta={"toolUseId": "tu1"})
        self.addCleanup(fixture.tmp.cleanup)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(fixture.root),
                                   "--out", str(self.out), "--cost"]), 0)
        rates = PriceBook().table()
        custom = self.out / "partial.json"

        def check(cost, trial, saving, excluded):
            custom.write_text(json.dumps(rates))
            html = self.build("--pricing", str(custom), "--available-model", "claude-opus-5-6")
            t, = self.data(html, "snapshot")
            self.assertTrue(t["flag"])
            # Lower-tier calls keep their recorded model. Worker models have no trial.
            self.assertEqual(t["modelTrials"], {"claude-opus-5-6": ["claude-sonnet-5-5"],
                                                "claude-sonnet-4-6": ["claude-sonnet-4-6"]})
            gap = t["gaps"][day]
            self.assertEqual(gap["recorded"], {unknown: 2, "worker-no-rate": 1})
            self.assertEqual(gap["excludedMain"], 2 + excluded)
            self.assertEqual(gap["unmatched"], excluded)
            self.assertEqual(gap["policy"], {"claude-sonnet-5-5": 1} if excluded else {})
            self.assertEqual(gap["excludedCost"], excluded * 400_000_000)
            self.assertEqual(t["pricesByDay"][day], [cost, trial])
            self.assertEqual(t["alternatives"][day], [800_000_000])
            self.assertNotIn(unknown, html)
            months = self.data(html, "monthly-reviews")
            self.assertNotIn(unknown, json.dumps(months))
            totals = months["2026-01"]["current"]["totals"]
            self.assertEqual((totals["calls"], totals["unpriced"], totals["unpriced_trials"]),
                             (6, 3, 2 + excluded))
            self.assertEqual((totals["cost"], totals["savings"]), (cost / 1e9, saving))

        check(1_100_000_000, 900_000_000, 0.2, 0)
        del rates["models"]["claude-sonnet-5-5"]
        check(1_100_000_000, 700_000_000, 0, 1)
        rates["models"]["claude-sonnet-4-6"] = {"input": 0, "output": 0}
        check(800_000_000, 400_000_000, 0, 1)

    def test_no_flags_and_no_session_starts(self):
        log = io.StringIO()
        with redirect_stdout(log):
            self.assertEqual(main(["--no-config", "--projects-dir", str(DEMO), "--out", str(self.out),
                                   "--since", "2026-01-20T00:00:00Z", "--until", "2026-01-26T00:00:00Z"]), 0)
        self.assertIn("Baseline unavailable", log.getvalue())
        html = self.build()
        tasks = self.data(html, "snapshot")
        self.assertEqual(len(tasks), 2)
        self.assertTrue(all(not t["flag"] and "request" not in t for t in tasks))
        calls = self.data(html, "context-history-data")["threads"][0]["events"]
        self.assertEqual(len(calls), 24)
        self.assertNotIn("session_start", calls[0])
        self.assertIn("overlap", calls[0])  # previous call outside the selected window
        self.assertAlmostEqual(sum(c["parts"][1]+c["parts"][2] for c in calls)/1e9, 15.39, places=2)

    def test_diagnostic_events_do_not_embed_tool_contents_or_guess_owners(self):
        model = "claude-opus-5-5"
        times = [f"2026-01-01T00:0{i}:00Z" for i in range(6)]
        last = _asst(times[5], "b", "claude-sonnet-5-5", cw5=40_000)
        last["message"]["stop_reason"] = "max_tokens"
        rows = [_user(times[0], "Find the setting"), _asst(times[1], "a", model, cw5=30_000),
                _tool_result(times[2], "tool", "private-result"*4000),
                {"type": "system", "subtype": "api_error", "sessionId": "s1", "timestamp": times[3],
                 "cwd": "/work/repo", "error": "private-error"},
                dict(_tool_result(times[4], "other", "x"*40000), isSidechain=True), last]
        fixture = Fixture(rows)
        self.addCleanup(fixture.tmp.cleanup)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--no-config", "--projects-dir", str(fixture.root), "--out", str(self.out)]), 0)
        html = self.build()
        self.assertNotIn("private-result", html)
        self.assertNotIn("private-error", html)
        thread, unlinked = self.data(html, "context-history-data")["threads"]
        self.assertEqual(thread["results"], [["2026-01-01T00:02:00.000000+00:00", 14000]])
        self.assertEqual(thread["errors"], ["2026-01-01T00:03:00.000000+00:00"])
        self.assertEqual(unlinked["events"], [])
        self.assertEqual(unlinked["results"][0][1], 10000)
        first, second = thread["events"]
        self.assertTrue(first["session_start"])
        self.assertTrue(second["model_switch"])
        self.assertTrue(second["max_tokens_stop"])
        self.assertEqual(second["overlap"], 30_000)

    def test_unlinked_worker_cannot_supply_main_cache_or_model_evidence(self):
        model = "claude-opus-5-5"
        rows = [_user("2026-01-01T00:00:00Z", "Find the setting"),
                _asst("2026-01-01T00:01:00Z", "a", model, cw5=2000),
                dict(_asst("2026-01-01T00:02:00Z", "b", "claude-sonnet-5-5", cw5=40000), isSidechain=True),
                _asst("2026-01-01T00:03:00Z", "c", model, cw5=30000)]
        fixture = Fixture(rows)
        self.addCleanup(fixture.tmp.cleanup)
        for extra in ([], ["--since", "2026-01-01T00:03:00Z"]):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["--no-config", "--projects-dir", str(fixture.root),
                                       "--out", str(self.out), *extra]), 0)
            threads = self.data(self.build(), "context-history-data")["threads"]
            self.assertEqual([e.get("overlap") for t in threads for e in t["events"] if "overlap" in e], [2000])
            self.assertFalse(any(e.get("model_switch") for t in threads for e in t["events"]))
            report = json.loads((self.out / "usage.json").read_text())
            rebuild = next(f for f in report["findings"] if f["id"] == "cache_rebuilds")
            self.assertEqual(rebuild["metric_tokens"], 2000)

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
        self.replace_tasks(rows)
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
                self.replace_tasks(invalid)
                errors = io.StringIO()
                with redirect_stderr(errors):
                    self.assertEqual(main(["dashboard", "--no-config", "--from", str(self.out)]), 1)
                self.assertIn(problem, errors.getvalue())
                self.assertEqual(destination.read_text(), "last good report")
                self.assertEqual(set(self.out.iterdir()), files)
