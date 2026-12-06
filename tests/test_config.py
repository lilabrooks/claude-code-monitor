import io
import json
import os
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ccmonitor.__main__ import main
from ccmonitor.config import user_config_path
from ccmonitor.llm_classify import BedrockBackend, ClaudeCLIBackend
from ccmonitor.pricing import DEFAULT_PRICING


DEMO = Path(__file__).resolve().parents[1] / "examples/demo/projects"


class ConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.out = self.root / "out"
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=tmp, APPDATA=tmp))
        self.config = user_config_path()
        self.assertEqual(self.config, self.root / "ccmonitor" / "config.toml")
        self.config.parent.mkdir()
        self.rates = self.config.parent / "private rates.json"
        self.bedrock = self.enterContext(patch.object(BedrockBackend, "run", autospec=True))
        self.cli = self.enterContext(patch.object(ClaudeCLIBackend, "run", autospec=True))
        self.addCleanup(self.bedrock.assert_not_called)
        self.addCleanup(self.cli.assert_not_called)

    def command(self, *args, status=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(list(map(str, args)))
        self.assertEqual(code, status, stderr.getvalue())
        return stdout.getvalue() if code == 0 else stderr.getvalue()

    def scan(self, *args, status=0):
        return self.command("--projects-dir", DEMO, "--out", self.out, *args, status=status)

    def write_rates(self, multiplier):
        table = json.loads(DEFAULT_PRICING.read_text())
        table["endpoint_multiplier"] = {k: v * multiplier for k, v in table["endpoint_multiplier"].items()
                                        if not k.startswith("_")}
        table["_comment"] = "private billing notes"
        self.rates.write_text(json.dumps(table))

    def report(self):
        return json.loads((self.out / "usage.json").read_text())

    def dashboard_costs(self, *args):
        self.command("dashboard", "--from", self.out, *args)
        html = (self.out / "dashboard.html").read_text()
        data = html.split('<script id="snapshot" type="application/json">')[1].split("</script>")[0]
        tasks = json.loads(data)
        return [sum(d[0] for t in tasks for d in t["pricesByDay"].values()) / 1e9,
                sum(d[0] - max(d[1:]) for t in tasks if t["flag"] for d in t["pricesByDay"].values()) / 1e9]

    def test_fresh_clone_and_no_config(self):
        self.scan()
        self.assertFalse(self.config.exists())
        report = self.report()
        self.assertEqual(report["findings"][0]["classifier"]["classifier"], "heuristic")
        self.assertNotIn("pricing_table", report["source"])
        self.assertNotIn("usd", report["totals"])
        self.config.write_text("broken toml = [")
        self.scan("--no-config", "--cost")
        self.assertEqual(self.report()["source"]["cost"], str(DEFAULT_PRICING))
        actual, savings = self.dashboard_costs("--no-config")
        self.assertAlmostEqual(actual, 495.14, places=2)
        self.assertAlmostEqual(savings, 385.05, places=2)

    def test_backend_and_model_precedence_is_local_in_dry_run(self):
        self.config.write_text('classifier = "bedrock"\nclassifier_model = "my-bedrock-profile"')
        cases = [
            ([], "bedrock (my-bedrock-profile)"),
            (["--classifier-model", "explicit-profile"], "bedrock (explicit-profile)"),
            (["--classifier", "claude-cli"], "claude-cli (haiku)"),
            (["--classifier", "claude-cli", "--classifier-model", "sonnet"], "claude-cli (sonnet)"),
            (["--no-config", "--classifier", "bedrock"], "bedrock (anthropic.claude-haiku-5-5)"),
        ]
        for args, selected in cases:
            with self.subTest(args=args):
                preview = self.scan("--dry-run", *args)
                self.assertIn(selected, preview)
                self.assertIn("payload tokens", preview)
                self.assertIn("Actual usage: no requests sent.", preview)
                basis = "Pro CLI reference" if selected == "claude-cli (haiku)" else "Uncalibrated fallback"
                self.assertIn(basis, preview)
        self.assertFalse(self.out.exists())
        self.scan("--classifier", "heuristic")
        self.assertEqual(self.report()["findings"][0]["classifier"]["classifier"], "heuristic")

    def test_configured_backend_classifies_then_reuses_cached_answers(self):
        self.config.write_text('classifier = "bedrock"\nclassifier_model = "my-bedrock-profile"')
        submissions = []

        def submit(backend, message):
            rows = json.loads(message.split("\n\n", 1)[1])
            submissions.append((backend.model, len(rows)))
            labels = [{"id": row["id"], "class": "research", "scope": "medium",
                       "confidence": 0.95, "reason": "Synthetic test label"} for row in rows]
            return {"tasks": labels}, {"models": [backend.model]}

        with patch.object(BedrockBackend, "run", new=submit):
            self.scan()
            first = self.report()["findings"][0]["classifier"]
            selected = "bedrock:my-bedrock-profile"
            self.assertEqual(first["classifier"], selected)
            self.assertEqual(first["requests"], 1)
            self.assertGreater(first["tasks_returned"], 0)
            self.assertEqual(submissions, [("my-bedrock-profile", first["tasks_returned"])])
            rows = json.loads((self.out / "tasks.json").read_text())
            labels = {r["id"]: (r["class"], r["size"]) for r in rows if r["source"] == selected}
            self.assertEqual(len(labels), first["tasks_returned"])
            self.assertEqual(set(labels.values()), {("research", "medium")})
            self.scan()
        repeated = self.report()["findings"][0]["classifier"]
        self.assertEqual((repeated["requests"], repeated["tasks_cached"]), (0, len(labels)))
        self.assertEqual(len(submissions), 1)
        rows = json.loads((self.out / "tasks.json").read_text())
        cached = {r["id"]: (r["class"], r["size"]) for r in rows if r["source"] == selected + " (cached)"}
        self.assertEqual(cached, labels)

    def test_working_directory_cannot_enable_a_backend(self):
        (self.root / "config.toml").write_text('classifier = "bedrock"')
        with chdir(self.root):
            self.scan()
        self.assertEqual(self.report()["findings"][0]["classifier"]["classifier"], "heuristic")

    def test_explicit_file_with_relative_rates_and_cli_override(self):
        self.config.write_text("malformed = [")
        chosen = self.rates.parent / "work.toml"
        chosen.write_text('pricing = "private rates.json"\nclassifier = "bedrock"')
        self.write_rates(2)
        self.scan("--config", chosen, "--classifier", "heuristic", "--cost")
        self.assertEqual(self.report()["source"]["cost"], str(self.rates))
        actual, savings = self.dashboard_costs("--config", chosen)
        self.assertAlmostEqual(actual / 2, 495.14, places=2)
        self.assertAlmostEqual(savings / 2, 385.05, places=2)
        self.scan("--config", chosen, "--classifier", "heuristic", "--cost", "--pricing", DEFAULT_PRICING)
        self.assertEqual(self.report()["source"]["cost"], str(DEFAULT_PRICING))
        self.assertAlmostEqual(self.dashboard_costs("--config", chosen)[0], 495.14, places=2)

    def test_saved_rates_survive_changed_config_and_deleted_table(self):
        self.config.write_text('pricing = "private rates.json"')
        self.write_rates(2)
        self.scan("--cost")
        report = self.report()
        self.assertNotIn("private billing notes", json.dumps(report["source"]["pricing_table"]))
        self.rates.unlink()
        actual, savings = self.dashboard_costs()
        self.assertAlmostEqual(report["totals"]["usd"]["total"], actual, places=4)
        self.assertAlmostEqual(savings / 2, 385.05, places=2)
        self.write_rates(3)
        self.assertEqual(self.dashboard_costs(), [actual, savings])
        repriced = self.dashboard_costs("--pricing", self.rates)
        for before, after in zip([actual, savings], repriced):
            self.assertAlmostEqual(before * 1.5, after, places=6)
        self.assertEqual(self.report(), report)

    def test_unpriced_or_legacy_exports_use_config_then_bundled_prices(self):
        self.config.write_text('pricing = "private rates.json"')
        self.scan()
        self.assertNotIn("pricing_table", self.report()["source"])
        self.write_rates(3)
        self.assertAlmostEqual(self.dashboard_costs()[0] / 3, 495.14, places=2)
        usage = self.out / "usage.json"
        usage.write_text(json.dumps({"source": {"cost": "/moved/old-prices.json"}}))
        self.assertAlmostEqual(self.dashboard_costs()[0] / 3, 495.14, places=2)
        usage.unlink()
        self.assertAlmostEqual(self.dashboard_costs("--no-config")[0], 495.14, places=2)

    def test_invalid_config_fails_before_reading_transcripts(self):
        missing = self.root / "missing.toml"
        with patch("ccmonitor.__main__.load") as transcripts:
            self.assertIn(str(missing), self.scan("--config", missing, status=2))
            for content, error in [
                ("broken =", "Cannot read config"),
                ('classifier = "typo"', "classifier must be"),
                ('classifier_model = "model"', "classifier_model requires"),
                ('credentials = "do not print this"', "unknown config key"),
                ('pricing = ["rates.json"]', "nonempty string"),
                ('pricing = "  "', "nonempty string"),
            ]:
                with self.subTest(content=content):
                    self.config.write_text(content)
                    message = self.scan(status=2)
                    self.assertIn(error, message)
                    self.assertIn(str(self.config), message)
                    self.assertNotIn("do not print this", message)
            transcripts.assert_not_called()
        self.assertIn(str(missing), self.command("dashboard", "--config", missing, status=1))
        self.assertFalse(self.out.exists())

    def test_invalid_rate_file_or_saved_table(self):
        self.config.write_text('classifier = "bedrock"\npricing = "private rates.json"')
        self.assertIn(str(self.rates), self.scan("--cost", status=2))
        self.write_rates(1)
        table = json.loads(self.rates.read_text())
        table["models"]["claude-opus-5-5"]["input"] = -1
        self.rates.write_text(json.dumps(table))
        message = self.scan("--cost", status=2)
        self.assertIn("models.claude-opus-5-5.input", message)
        self.assertFalse(self.out.exists())
        self.scan("--classifier", "heuristic")
        usage = self.out / "usage.json"
        for broken in ("/untrusted/path", {}, {"models": []}):
            with self.subTest(broken=broken):
                usage.write_text(json.dumps({"source": {"pricing_table": broken}}))
                self.assertIn("Invalid", self.command("dashboard", "--from", self.out, status=1))
                self.assertFalse((self.out / "dashboard.html").exists())
        self.assertAlmostEqual(self.dashboard_costs("--pricing", DEFAULT_PRICING)[0], 495.14, places=2)
