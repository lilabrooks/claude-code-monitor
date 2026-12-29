import io
import json
import tempfile
import unittest
import webbrowser
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from ccmonitor.__main__ import main
from ccmonitor.pricing import PriceBook
from ccmonitor.reporting import windows
from tests.test_ccmonitor import Fixture, _asst, _user
from tests.test_dashboard import DEMO


class ReportingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.root / "local reports"
        self.projects = DEMO
        # Even a configured model classifier must never run for a quick summary or counts export.
        classify = self.enterContext(patch("ccmonitor.llm_classify.run"))
        self.addCleanup(classify.assert_not_called)
        self.config = self.root / "config.toml"
        self.config.write_text('classifier = "bedrock"\n')

    def command(self, name, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = main([name, "--projects-dir", str(self.projects), *map(str, args)])
        self.assertEqual(result, status, err.getvalue())
        return out.getvalue(), err.getvalue()

    def single_dashboard_row(self, *args):
        self.command("report", *args, "--out", self.out, "--cost")
        html = (self.out / "dashboard.html").read_text(encoding="utf-8")
        row, = json.loads(html.split('id="snapshot" type="application/json">')[1].split("</script>")[0])
        return row

    def test_single_command_opens_only_rendered_html(self):
        def open_report(uri):
            path = self.out / "dashboard.html"
            self.assertEqual(uri, path.resolve().as_uri())
            html = path.read_text(encoding="utf-8")
            self.assertNotIn("__TRENDS_JS__", html)
            self.assertIn("function renderTrends()", html)
            settings = json.loads(html.split('id="inspection-data" type="application/json">')[1].split("</script>")[0])
            self.assertEqual(settings["reporting"]["mode"], "subscription")
            self.assertTrue(settings["requests"] and settings["projectNames"])
            return True

        with patch("webbrowser.open", side_effect=open_report) as opener:
            output, errors = self.command("report", "--no-config", "--out", self.out, "--mode", "subscription",
                                          "--cost", "--open", "--include-requests", "--available-model", "my-model")
            path = (self.out / "dashboard.html").resolve()
            self.assertIn(f"Dashboard saved to {path}", output)
            self.assertIn("If your browser", output)
            self.assertNotIn(f"Open {path} in your browser.", output)
            self.assertEqual(errors, "")
            self.assertEqual(opener.call_count, 1)
            self.assertEqual({p.name for p in self.out.iterdir()},
                             {"tasks.json", "usage.json", "calls.csv", "dashboard.html"})
            self.command("report", "--no-config", "--out", self.out, "--since", "2050-01-01", "--open", status=1)
            self.assertEqual(opener.call_count, 1)  # no stale file on an empty new scan
            _, warning = self.command("report", "--no-config", "--out", self.out,
                                      "--available-model", " ", "--open", status=1)
            self.assertIn("nonempty model ID", warning)
            self.assertEqual(opener.call_count, 1)

    def test_manual_report_and_browser_failure_keep_a_usable_path(self):
        path = (self.out / "dashboard.html").resolve()
        with patch("webbrowser.open") as opener:
            output, errors = self.command("report", "--no-config", "--out", self.out)
            opener.assert_not_called()
            self.assertIn(f"Open {path} in your browser.", output)
            self.assertEqual(errors, "")
        for failure in (False, OSError("unavailable"), webbrowser.Error("no browser")):
            with self.subTest(failure=failure), patch("webbrowser.open", side_effect=[failure]) as opener:
                output, errors = self.command("report", "--no-config", "--out", self.out, "--open")
                opener.assert_called_once_with(path.as_uri())
                self.assertTrue(path.is_file())
                self.assertIn("Could not launch a browser", errors)
                self.assertIn(str(path), errors)
                self.assertNotIn("If your browser", output)

    def test_empty_date_window_gives_a_working_retry_and_preserves_existing_report(self):
        args = ["--no-config", "--out", self.out, "--mode", "subscription", "--cost"]
        self.out.mkdir()
        dashboard = self.out / "dashboard.html"
        dashboard.write_text("previous report")
        with patch("webbrowser.open") as opener, patch("ccmonitor.__main__.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 5, 1, tzinfo=timezone.utc)
            output, error = self.command("report", *args, "--since", "30d", "--open", status=1)
            self.assertEqual(output, "")
            self.assertIn("No dashboard was written", error)
            self.assertIn("remove --since 30d", error)
            self.assertIn("--projects-dir", error)
            self.assertEqual(dashboard.read_text(), "previous report")
            self.assertEqual(list(self.out.iterdir()), [dashboard])
            opener.assert_not_called()
        self.command("report", *args)
        self.assertIn('id="snapshot"', dashboard.read_text(encoding="utf-8"))

    def test_no_transcripts_points_to_the_actual_directory_without_promising_older_data(self):
        self.projects = self.root / "empty folder"
        self.projects.mkdir()
        with patch("webbrowser.open") as opener:
            _, error = self.command("report", "--no-config", "--out", self.out, "--since=30d", "--open", status=1)
            opener.assert_not_called()
        self.assertIn(str(self.projects), error)
        self.assertIn("--projects-dir", error)
        self.assertIn("--since 30d", error)
        self.assertNotIn("older sessions", error.lower())
        self.assertNotIn("remove --since", error)
        self.assertFalse(self.out.exists())

    def test_empty_report_names_only_active_filters(self):
        for options in (["--until", "2025-12-01"], ["--project", "absent"], ["--entrypoint", "absent"],
                        ["--since", "2026-01-01", "--until", "2026-02-01", "--entrypoint", "absent"]):
            with self.subTest(options=options):
                _, error = self.command("report", "--no-config", "--out", self.out, *options, status=1)
                for flag in ("--since", "--until", "--project ", "--entrypoint"):
                    self.assertEqual(flag in error, flag.strip() in options)
                for value in options[1::2]:
                    self.assertIn(value, error)
                self.assertFalse(self.out.exists())

    def test_aggregate_only_exports_counts_without_pricing_or_provider(self):
        with self.assertRaises(SystemExit):
            self.command("report", "--out", self.out, "--aggregate-only", "--include-project-names")
        self.command("report", "--out", self.out, "--aggregate-only", "--config", self.config, "--cost",
                     "--pricing", self.root / "does-not-exist.json")
        self.assertEqual([p.name for p in self.out.iterdir()], ["aggregate.json"])
        result = json.loads((self.out / "aggregate.json").read_text())
        self.assertEqual(set(result), {"version", "totals", "months_utc"})
        self.assertEqual(set(result["months_utc"]), {"2026-01", "2026-02"})
        for row in [result["totals"], *result["months_utc"].values()]:
            self.assertEqual(set(row), {"calls", "active_tasks", "tokens", "total_tokens",
                                        "attributed_tokens", "unattributed_calls"})
            self.assertEqual(set(row["tokens"]), {"input", "cache_write_5m", "cache_write_1h", "cache_read", "output"})
            self.assertTrue(all(type(v) is int for k, v in row.items() if k != "tokens"))
            self.assertTrue(all(type(v) is int for v in row["tokens"].values()))
            self.assertEqual(sum(row["tokens"].values()), row["total_tokens"])
        self.assertEqual(result["totals"]["total_tokens"], 44_232_069)
        self.assertEqual(result["totals"]["calls"], 316)
        self.assertEqual(result["totals"]["active_tasks"], 17)
        # Task 5 spans two months. It contributes to both monthly counts.
        self.assertEqual(sum(r["active_tasks"] for r in result["months_utc"].values()), 18)

    def test_calendar_windows_use_matching_utc_cutoffs(self):
        now = datetime(2026, 3, 2, 13, 24, tzinfo=timezone.utc)
        current, previous = windows(None, 7, now)
        self.assertEqual(current, (datetime(2026, 2, 24, tzinfo=timezone.utc), now))
        self.assertEqual(previous, (datetime(2026, 2, 17, tzinfo=timezone.utc),
                                    datetime(2026, 2, 23, 13, 24, tzinfo=timezone.utc)))
        current, previous = windows(date(2024, 2, 29), 30, now)
        self.assertEqual(previous[1], current[0])
        self.assertEqual(current[1].date(), date(2024, 3, 1))

    def test_quick_commands_honor_filters_and_reconcile(self):
        options = ["--config", self.config, "--project", "/example/orchard"]
        text, _ = self.command("today", *options, "--date", "2026-01-08")
        self.assertIn("72 calls · 1 active task · 10,272,628 tokens", text)
        self.assertIn("$179.23", text)
        text, _ = self.command("top", *options, "--limit", "1", "--by", "tokens")
        self.assertIn("44,068,550 tokens", text)
        self.assertNotIn("Session 2", text)
        text, _ = self.command("compare", *options, "--date", "2026-02-15", "--days", "7")
        self.assertIn("15,209,590 tokens", text)
        self.assertIn("82,719 tokens", text)
        self.assertIn("tokens/task +", text)
        text, _ = self.command("compare", *options, "--date", "2026-01-08")
        self.assertIn("Change unavailable", text)
        self.assertNotIn("+100%", text)
        text, _ = self.command("today", *options, "--date", "2026-01-07")
        self.assertIn("No recorded calls", text)
        self.assertEqual(list(self.root.iterdir()), [self.config])

    def test_unpriced_and_unattributed_are_never_treated_as_zero_cost_or_an_extra_task(self):
        model = "claude-opus-5-5"
        fx = Fixture([_asst("2026-01-31T22:00:00Z", "x", model, inp=999),
                      _user("2026-01-31T23:10:00Z", "private prompt"),
                      _asst("2026-01-31T23:11:00Z", "y", "unknown-private-model", inp=20)])
        self.addCleanup(fx.tmp.cleanup)
        self.projects = fx.root
        text, _ = self.command("today", "--no-config", "--date", "2026-01-31")
        self.assertIn("30 attributed tokens/task · est. <$0.01 partial", text)
        self.assertIn("1 of 2 calls excluded from cost · unknown-private-model (1 call)", text)
        self.command("report", "--no-config", "--aggregate-only", "--out", self.out)
        row = json.loads((self.out / "aggregate.json").read_text())["totals"]
        self.assertEqual((row["active_tasks"], row["unattributed_calls"]), (1, 1))
        self.assertEqual(row["total_tokens"], 1039)
        self.assertEqual(row["attributed_tokens"], 30)

    def test_partial_quick_commands_preserve_known_cost_and_suppress_incomplete_changes(self):
        opus, sonnet = "claude-opus-5-6", "claude-sonnet-5-6"
        lines = [_asst("2026-01-30T23:59:59Z", "previous", opus, inp=250_000, out=0)]
        lines.extend(_asst("2026-01-31T00:00:00Z", str(n), opus, inp=169_000, out=0) for n in range(4))
        lines.append(_asst("2026-01-31T23:59:59Z", "sonnet", sonnet, inp=125_000, out=0))
        lines.append(_asst("2026-02-01T00:00:00Z", "next", opus, inp=250_000, out=0))
        fx = Fixture(lines)
        self.addCleanup(fx.tmp.cleanup)
        self.projects = fx.root
        prices = self.root / "rates.json"
        rates = PriceBook().table()
        del rates["models"][sonnet]
        prices.write_text(json.dumps(rates))
        opts = ["--no-config", "--pricing", prices]
        day = ["--date", "2026-01-31"]
        interval = ["--since", "2026-01-31T00:00:00Z", "--until", "2026-02-01T00:00:00Z"]
        text, _ = self.command("today", "--no-config", *day)
        self.assertIn("est. $2.95", text)
        self.assertNotIn("partial", text)
        for price_opts, expected in [([], 2_954_000_000), (["--pricing", prices], 2_704_000_000)]:
            row = self.single_dashboard_row("--no-config", *price_opts, *interval)
            self.assertEqual(row["days"]["2026-01-31"][:2], [5, 801_000])
            self.assertEqual(row["pricesByDay"]["2026-01-31"], [expected])
            if price_opts:
                self.assertEqual(row["gaps"]["2026-01-31"]["recorded"], {sonnet: 1})
        for command, args in (("today", day), ("compare", day + ["--days", 1]),
                              ("compare", ["--date", "2026-02-01", "--days", 1]),
                              ("top", interval)):
            with self.subTest(command=command, args=args):
                text, _ = self.command(command, *opts, *args)
                self.assertIn("801,000 tokens", text)
                self.assertIn("$2.70 partial · 1 of 5 calls excluded from cost · claude-sonnet-5-6 (1 call)", text)
                if command == "compare":
                    self.assertIn("est. cost unavailable", text)
                    self.assertIn("%", text)
                if command == "top":
                    self.assertIn("Partial ranking by known cost", text)

    def test_zero_and_missing_costs_and_fast_exclusions(self):
        model = "claude-opus-5-6"
        lines = [_asst("2026-01-30T00:00:00Z", "known", model),
                 _asst("2026-01-31T00:00:00Z", "fast", model, inp=10_000, sid="session2"),
                 _asst("2026-01-31T00:00:01Z", "missing", "unknown", sid="session2")]
        lines[1]["message"]["usage"]["speed"] = "fast"
        fx = Fixture(lines)
        self.addCleanup(fx.tmp.cleanup)
        self.projects = fx.root
        rates = PriceBook().table()
        rates["models"][model] = {"input": 0, "output": 0}
        prices = self.root / "rates.json"
        prices.write_text(json.dumps(rates))
        opts = ["--no-config", "--pricing", prices]
        for command, args in (("today", ["--date", "2026-01-31"]),
                              ("compare", ["--date", "2026-01-31", "--days", 1]), ("top", [])):
            with self.subTest(command=command):
                text, _ = self.command(command, *opts, *args)
                self.assertIn("est. unavailable · 2 of 2 calls excluded", text)
                self.assertIn("claude-opus-5-6 (fast rate unavailable) (1 call)", text)
                self.assertIn("unknown (1 call)", text)
                if command != "today":
                    self.assertIn("est. $0.00", text)
        text, _ = self.command("top", *opts, "--limit", 1)
        self.assertIn("est. $0.00", text)
        self.assertIn("Across all sessions · 2 of 3 calls excluded", text)
        text, _ = self.command("top", *opts, "--limit", 1, "--by", "tokens")
        self.assertIn("est. unavailable", text)
        self.assertNotIn("Partial ranking", text)
        text, _ = self.command("top", *opts, "--since", "2026-01-31T00:00:00Z")
        self.assertIn("Cost ranking unavailable", text)
        self.assertNotIn("Partial ranking", text)
        text, _ = self.command("today", *opts, "--date", "2026-01-30")
        self.assertIn("est. $0.00", text)
        self.assertNotIn("partial", text)
        row = self.single_dashboard_row(*opts)
        self.assertEqual(row["pricesByDay"], {"2026-01-30": [0], "2026-01-31": [None]})
        self.assertEqual(row["gaps"]["2026-01-31"]["recorded"],
                         {"claude-opus-5-6 (fast rate unavailable)": 1, "unknown": 1})
