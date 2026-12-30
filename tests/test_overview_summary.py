"""Exercise report generation, both provider contracts, and offline rebuilds."""
import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ccmonitor import dashboard, overview_summary as summary
from ccmonitor.__main__ import main
from tests.test_monthly import DEMO, task

REPLY = dict(usage="Most tokens went to [exploration] and [chore].")


def generate_briefs(root):
    """Build offline browser cases from the public demo, including a task split across projects."""
    command = ["report", "--no-config", "--out", str(root), "--projects-dir", str(DEMO), "--cost"]

    def render(name, report):
        dashboard.render(root, root / (name + ".html"), dashboard.PriceBook(), report=report,
                         mode="subscription", ai_summary="claude-cli", summary_period="2026-02")

    with redirect_stdout(io.StringIO()), patch.object(summary, "_generate", return_value=REPLY) as provider:
        if main(command):
            raise RuntimeError("Demo scan failed")
        report = json.loads((root / "usage.json").read_text())
        tasks = json.loads((root / "tasks.json").read_text())
        numbers = {task["id"]: i for i, task in enumerate(tasks, 1)}
        calls = root / "calls.csv"
        with calls.open(newline="") as source:
            rows = list(csv.DictReader(source))
        for split in (False, True):
            # Keep token volume and model usage constant. Distributing the largest
            # saving across three groups moves the token leader outside the preview.
            index = 0
            with calls.open("w", newline="") as target:
                writer = csv.DictWriter(target, fieldnames=list(rows[0]))
                writer.writeheader()
                for row in rows:
                    n = numbers[row["task_id"]]
                    group = "harvest" if n < 13 or n == 17 else "orchard"
                    if n == 16:
                        group = ("cider", "press", "harvest")[index // 16] if split else "cider"
                        index += 1
                    writer.writerow(dict(row, project="/example/" + group))
            render("split" if split else "leaders", report)
        provider.assert_called_once()  # Project assignments stay out of the request and cache key.

        if main(command + ["--until", "2026-02-16T00:00:00Z"]):
            raise RuntimeError("Partial month scan failed")
        report = json.loads((root / "usage.json").read_text())
        report["generated_at"] = "2026-02-15T23:59:59Z"
        provider.return_value = dict(usage="[exploration] led token usage.")
        render("midmonth", report)


class OverviewSummaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.html = self.out / "dashboard.html"
        self.cache = self.out / "overview-summary.json"
        self.scan = ["report", "--no-config", "--out", tmp.name, "--projects-dir", str(DEMO), "--cost"]
        self.build = ["dashboard", "--no-config", "--from", tmp.name]
        self.runner = Mock(return_value=SimpleNamespace(
            returncode=0, stdout=json.dumps({"structured_output": REPLY})))
        self.enterContext(patch.object(summary, "ClaudeCLIBackend",
                                       partial(summary.ClaudeCLIBackend, runner=self.runner)))
        self.bedrock = self.enterContext(patch.object(summary, "bedrock_client"))
        self.create = self.bedrock.return_value.messages.create
        self.create.return_value = SimpleNamespace(stop_reason="end_turn", content=[
            SimpleNamespace(type="text", text=json.dumps(REPLY))])
        self.command(self.scan)

    def command(self, argv, status=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = main(argv)
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, status, stderr.getvalue())
        self.errors = stderr.getvalue()
        return stdout.getvalue()

    def inspection(self):
        tag = '<script id="inspection-data" type="application/json">'
        return json.loads(self.html.read_text(encoding="utf-8").split(tag)[1].split("</script>")[0])

    def test_preview_is_offline_and_contains_only_approved_aggregates(self):
        self.command(self.build)
        self.assertNotIn("overviewSummary", self.inspection())
        original = self.html.read_bytes()
        data = json.loads(self.command(self.build + ["--include-requests", "--preview-summary"]))
        self.assertEqual(original, self.html.read_bytes())
        self.assertEqual(set(data), {"active_tasks", "calls", "tokens", "period", "token_share_percent"})
        self.assertEqual((data["active_tasks"], data["calls"], data["tokens"]), (17, 316, 44_232_069))
        self.assertEqual(data["token_share_percent"]["by_task_type"]["exploration"], 49)
        self.assertEqual(summary.digest(data), self.inspection()["reporting"]["summaryDigest"])
        for word in ("orchard", "frost", "Sonnet", "cost", "price", "session", "request", "id", "review"):
            self.assertNotIn(word, json.dumps(data))
        self.assertFalse(self.cache.exists())
        self.runner.assert_not_called()
        self.bedrock.assert_not_called()

    def test_cli_report_and_dashboard_use_same_guarded_payload_and_cache(self):
        flags = ["--ai-summary", "claude-cli", "--summary-period", "2026-02"]
        data = json.loads(self.command(self.build + ["--summary-period", "2026-02", "--preview-summary"]))
        self.command(self.scan + flags + ["--include-requests"])
        args, kwargs = self.runner.call_args
        cmd, = args
        self.assertEqual(json.loads(kwargs["input"]), data)
        self.assertEqual(data["active_tasks"], 13)
        self.assertEqual(cmd[cmd.index("--system-prompt")+1], summary.INSTRUCTIONS)
        self.assertEqual(json.loads(cmd[cmd.index("--json-schema")+1]), summary.SCHEMA)
        self.assertEqual(cmd[cmd.index("--model")+1], "haiku")
        self.assertEqual(cmd[cmd.index("--tools")+1], "")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertIn("--no-session-persistence", cmd)
        self.assertFalse(Path(kwargs["cwd"]).exists())
        item = self.inspection()["overviewSummary"]
        self.assertEqual(item["period"], "2026-02")
        self.assertEqual(item["lines"], dict(REPLY, shares={"exploration": 49, "chore": 28}))
        self.assertNotIn("comparison", data)
        self.assertNotIn("trend", summary.SCHEMA["properties"])
        self.command(self.build + flags + ["--expect-summary", summary.digest(data)])
        self.runner.assert_called_once()
        self.command(self.build)
        self.assertNotIn("overviewSummary", self.inspection())
        self.command(self.build + flags + ["--summary-model", "other"])
        self.assertEqual(self.runner.call_count, 2)
        self.command(self.build + ["--ai-summary", "claude-cli", "--summary-model", "other"])
        self.assertEqual(self.runner.call_count, 3)
        with patch.object(summary, "INSTRUCTIONS", "Changed instructions"):
            self.command(self.build + ["--ai-summary", "claude-cli", "--summary-model", "other"])
            self.assertEqual(self.runner.call_count, 4)
        self.bedrock.assert_not_called()

    def test_bedrock_preview_and_cache_are_bound_to_provider_model_and_region(self):
        preview = json.loads(self.command(self.build + ["--preview-summary"]))
        self.command(self.build + ["--ai-summary", "claude-cli", "--summary-model", "example"])
        flags = ["--ai-summary", "bedrock", "--summary-model", "example", "--aws-region", "region-a"]
        self.command(self.build + flags)
        self.bedrock.assert_called_once_with("region-a")
        sent = self.create.call_args.kwargs
        self.assertEqual(json.loads(sent["messages"][0]["content"]), preview)
        self.assertEqual(sent["model"], "example")
        self.assertEqual(sent["system"], summary.INSTRUCTIONS)
        self.assertEqual(sent["output_config"]["format"]["schema"], summary.SCHEMA)
        self.assertEqual(self.inspection()["overviewSummary"]["provider"], "bedrock")
        self.command(self.build + flags)
        self.create.assert_called_once()
        self.command(self.build + flags[:-1] + ["region-b"])
        self.assertEqual(self.create.call_count, 2)
        self.runner.assert_called_once()

    def test_errors_stay_on_selected_provider_and_preserve_valid_cache(self):
        self.command(self.build + ["--ai-summary", "claude-cli"])
        before = self.cache.read_bytes()
        self.create.return_value.stop_reason = "max_tokens"
        self.command(self.build + ["--ai-summary", "bedrock", "--summary-model", "example"])
        self.assertIn("Showing the local summary", self.errors)
        self.assertTrue(self.inspection()["overviewSummary"]["unavailable"])
        self.runner.assert_called_once()
        self.runner.side_effect = RuntimeError("sensitive provider details")
        self.command(self.build + ["--ai-summary", "claude-cli", "--summary-model", "other"])
        self.assertNotIn("sensitive", self.errors)
        self.assertTrue(self.inspection()["overviewSummary"]["unavailable"])
        self.assertEqual(before, self.cache.read_bytes())
        self.create.assert_called_once()

    def test_bad_reply_or_cache_never_injects_markup_or_unverified_figures(self):
        flags = ["--ai-summary", "claude-cli"]
        self.cache.write_text("invalid JSON")
        for bad in [dict(REPLY, trial="Try a different model."), dict(usage="[exploration] saves $750."),
                    dict(usage="[exploration]</script><script>attack()</script>"), dict(usage=""),
                    dict(usage="[exploration] was 93%."), dict(usage="[made_up] led."),
                    dict(usage="[exploration]" + "x" * 200), dict(usage="missing references")]:
            self.runner.return_value.stdout = json.dumps({"structured_output": bad})
            self.command(self.build + flags)
            self.assertTrue(self.inspection()["overviewSummary"]["unavailable"])
            self.assertNotIn("attack()", self.html.read_text(encoding="utf-8"))

    def test_reversed_model_trend_cannot_reach_the_dashboard_or_cache(self):
        # February's total token count actually rose 13%.
        flags = ["--ai-summary", "claude-cli", "--summary-period", "2026-02"]
        self.command(self.build + flags)
        saved = json.loads(self.cache.read_text())
        saved["reply"]["trend"] = "Tokens fell 13%."
        self.cache.write_text(json.dumps(saved))
        self.runner.return_value.stdout = json.dumps({"structured_output": saved["reply"]})
        self.command(self.build + flags)
        self.assertTrue(self.inspection()["overviewSummary"]["unavailable"])
        self.assertNotIn("Tokens fell 13%", self.html.read_text())
        self.assertEqual(self.runner.call_count, 2)
        self.runner.return_value.stdout = json.dumps({"structured_output": REPLY})
        self.command(self.build + flags)
        self.assertNotIn("trend", json.loads(self.cache.read_text())["reply"])

    def test_focus_must_exist_and_local_figure_tracks_selection(self):
        rows = [dict(c="analysis", days={"2026-01-01": [1, 3, 0, 0, 0, 0], "2026-02-04": [1, 2, 0, 0, 0, 0]}),
                dict(c="exploration", days={"2026-02-03": [1, 0, 0, 0, 5, 0]})]
        reply = dict(usage="[exploration] led token usage.")
        self.assertEqual(summary._validate(reply, summary.evidence(rows))["shares"], {"exploration": 50})
        self.assertEqual(summary._validate(reply, summary.evidence(rows, "2026-02"))["shares"], {"exploration": 71})
        with self.assertRaises(ValueError):
            summary._validate(reply, summary.evidence(rows, "2026-01"))
        lookup = dict(usage="All tokens went to [analysis].")
        self.assertEqual(summary._validate(lookup, summary.evidence(rows, "2026-01"))["shares"], {"analysis": 100})

    def test_usage_references_cannot_supply_destinations_or_unavailable_categories(self):
        data = json.loads(self.command(self.build + ["--summary-period", "2026-02", "--preview-summary"]))
        for usage in ("[exploration] https://example.invalid/", "[exploration] www.example.invalid",
                      "[analysis] had zero share.", "[exploration] and [exploration].",
                      "[chore] and [research] and [implementation]", "[exploration] and [malformed-key]"):
            with self.subTest(usage=usage), self.assertRaises(ValueError):
                summary._validate(dict(usage=usage), data)

    def test_zero_tokens_never_contact_providers(self):
        with redirect_stderr(io.StringIO()):
            for backend in ("claude-cli", "bedrock"):
                result = summary.generate(self.out, {"period": "all", "tokens": 0}, backend, "example", None)
                self.assertTrue(result["unavailable"])
        self.runner.assert_not_called()
        self.bedrock.assert_not_called()
        self.assertFalse(self.cache.exists())

    def test_validation_and_integrity_fail_before_contacting_providers(self):
        flags = ["--ai-summary", "claude-cli"]
        for argv in [self.scan + flags + ["--aggregate-only"], self.scan + flags + ["--dry-run"],
                     self.scan + flags + ["--summary-period", ""], self.build + flags + ["--summary-period", "2026-13"],
                     self.build + ["--ai-summary", "bedrock"], self.build + ["--summary-model", "x"],
                     self.build + flags + ["--summary-model", " "], self.build + flags + ["--preview-summary"],
                     self.build + flags + ["--summarize-month", "2026-01", "--summary-model", "x"]]:
            self.command(argv, 2)
        original = self.html.read_bytes()
        for options in [["--summary-period", "2027-01"], ["--expect-summary", "different"],
                        ["--output", str(self.out / "usage.json")], ["--expect-pricing", "different"]]:
            self.command(self.build + flags + options, 1)
        path = self.out / "tasks.json"
        path.write_bytes(path.read_bytes() + b" ")
        self.command(self.build + flags, 1)
        self.assertEqual(self.html.read_bytes(), original)
        self.runner.assert_not_called()
        self.bedrock.assert_not_called()

    def test_unknown_type_has_no_user_labels(self):
        data = [task("private-project", {"2026-01-18": [1], "2026-02-18": [2]})]
        outbound = summary.evidence(data)
        self.assertNotIn("comparison", outbound)
        self.assertEqual(outbound["active_tasks"], 1)
        self.assertEqual(outbound["token_share_percent"]["by_task_type"], {"unknown": 100})
        self.assertNotIn("private-project", json.dumps(outbound))
