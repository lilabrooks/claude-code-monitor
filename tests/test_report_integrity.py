"""Rebuilds must keep scan evidence, project identity and rates consistent."""
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from ccmonitor.__main__ import main
from ccmonitor.pricing import PriceBook
from tests.test_ccmonitor import Fixture, _asst, _ids, _launch, _user


def crossing_fixture():
    """One request in alpha with a worker in beta after midnight, plus one orphan."""
    first = "2026-01-31T23:58:00Z"
    worker = _asst("2026-02-01T00:01:00Z", "worker", "claude-sonnet-5-6",
                   inp=20, cw5=5, cw1=11, cr=30, out=4)
    # Only 13 of the 16 writes have a reported duration.
    worker["message"]["usage"]["cache_creation"]["ephemeral_5m_input_tokens"] = 2
    return Fixture([
        dict(_asst("2026-01-31T23:57:00Z", "orphan", "unpriced", inp=13, out=0), cwd="/w/gamma"),
        _ids(dict(_user(first, "Find the private setting"), cwd="/w/alpha"), "u", None, "p"),
        _ids(dict(_asst("2026-01-31T23:59:00Z", "base", "claude-opus-5-6", inp=100_000, out=0,
                        content=_launch("launch")), cwd="/w/alpha"), "a", "u"),
    ], [
        _ids(dict(worker, cwd="/w/beta"), "w", "a"),
    ], sub_meta={"toolUseId": "launch"})


def generate(directory):
    """Real transcript-to-HTML fixture shared with tests/dashboard-scope.cjs."""
    fixture = crossing_fixture()
    with fixture.tmp, redirect_stdout(io.StringIO()):
        args = ["report", "--projects-dir", str(fixture.root), "--no-config", "--out", str(directory)]
        if main([*args, "--cost"]) or main([*args, "--aggregate-only"]):
            raise RuntimeError("Could not generate scope fixture")


class ReportIntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.fixture = crossing_fixture()
        self.addCleanup(self.fixture.tmp.cleanup)
        self.scan = ["report", "--no-config", "--projects-dir", str(self.fixture.root), "--out", str(self.out)]
        self.build = ["dashboard", "--no-config", "--from", str(self.out)]
        self.html = self.out / "dashboard.html"
        self.usage = self.out / "usage.json"

    def invoke(self, argv, status=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(argv)
        self.assertEqual(code, status, stderr.getvalue())
        return stderr.getvalue() if status else stdout.getvalue()

    def read(self, name):
        start = f'<script id="{name}" type="application/json">'
        return json.loads(self.html.read_text().split(start, 1)[1].split("</script>", 1)[0])

    def test_exact_digest_required_before_writes_preview_or_provider(self):
        self.invoke(self.scan)
        tasks = self.out / "tasks.json"
        tasks.write_bytes(tasks.read_bytes() + b"\n")
        before = {file.name: file.read_bytes() for file in self.out.iterdir()}
        with patch("ccmonitor.monthly_narrative.bedrock_client") as provider:
            for extra in [[], ["--preview-month", "2026-01"],
                          ["--summarize-month", "2026-01", "--summary-model", "example"]]:
                self.assertIn("tasks_sha256", self.invoke(self.build + extra, 1))
                self.assertEqual(before, {file.name: file.read_bytes() for file in self.out.iterdir()})
            provider.assert_not_called()
        data = json.loads(self.usage.read_text())
        del data["tasks_sha256"]
        self.usage.write_text(json.dumps(data))
        self.invoke(self.build)
        self.assertFalse(self.read("inspection-data")["reporting"]["verified"])

    def test_price_identity_and_privacy_survive_rebuild_without_saving_private_rates(self):
        table = PriceBook().table()
        table["models"]["claude-opus-5-6"]["input"] = 8.123456
        custom = self.out / "private-prices.json"
        custom.write_text(json.dumps(table))
        pricing = ["--pricing", str(custom)]
        self.invoke(self.scan + pricing + ["--hide-project-names"])
        original = self.html.read_text()
        self.assertNotIn("8.123456", self.usage.read_text())
        self.assertNotIn(str(custom), original)
        self.assertNotIn("pricing_table", json.loads(self.usage.read_text())["source"])
        settings = self.read("inspection-data")["reporting"]
        self.assertTrue(settings["needsPricing"])
        self.assertEqual(settings["priceOrigin"], "explicit")
        self.assertIn("Rates differ", self.invoke(self.build, 1))
        self.assertEqual(original, self.html.read_text())
        guard = ["--expect-pricing", settings["ratesDigest"]]
        preview = json.loads(self.invoke(self.build + pricing + guard + ["--preview-month", "2026-01"]))
        self.assertEqual(preview, self.read("monthly-reviews")["2026-01"])
        self.assertEqual(preview["current"]["totals"]["cost"], .8123456)
        self.invoke(self.build + pricing)
        self.assertFalse(self.read("inspection-data")["projectNames"])
        self.invoke(self.build + pricing + ["--include-project-names"])
        self.assertTrue(self.read("inspection-data")["projectNames"])
        self.invoke(self.scan + pricing + ["--cost"])
        custom.write_text(json.dumps(PriceBook().table()))
        self.invoke(self.build + guard)
        self.assertTrue(self.read("inspection-data")["reporting"]["ratesSaved"])
        with patch("ccmonitor.monthly_narrative.bedrock_client") as provider:
            self.assertIn("Rates differ", self.invoke(self.build + pricing + guard +
                          ["--summarize-month", "2026-01", "--summary-model", "example"], 1))
            provider.assert_not_called()

    def test_changed_monthly_evidence_cannot_be_sent_using_old_commands(self):
        self.invoke(self.scan)
        reporting = self.read("inspection-data")["reporting"]
        guard = ["--expect-pricing", reporting["ratesDigest"],
                 "--expect-month", reporting["monthDigests"]["2026-01"]]
        self.invoke(self.build + guard + ["--preview-month", "2026-01"])
        self.invoke(self.scan + ["--project", "alpha"])
        with patch("ccmonitor.monthly_narrative.bedrock_client") as provider:
            for options in [["--preview-month", "2026-01"],
                            ["--summarize-month", "2026-01", "--summary-model", "example"]]:
                self.assertIn("Monthly figures differ", self.invoke(self.build + guard + options, 1))
            provider.assert_not_called()

    def test_resolved_project_aliases_and_legacy_scope_candidates(self):
        def scan(*args):
            self.invoke(self.scan + list(args))
            return self.read("review-settings")

        all_projects = scan()
        short = scan("--project", "alpha")
        for alias in ["w/alpha", "/w/alpha", "/w/alpha/"]:
            self.assertEqual(scan("--project", alias)["scope"], short["scope"])
        self.assertNotEqual(short["scope"], all_projects["scope"])
        self.assertNotEqual(short["scope"], scan("--project", "alpha", "--entrypoint", "cli")["scope"])
        key = [str(self.fixture.root.resolve()), "alpha", None]
        legacy = hashlib.sha256(json.dumps(key).encode()).hexdigest()
        self.assertIn(legacy, short["legacyScopes"])
        self.assertNotIn(short["scope"], short["legacyScopes"])
        self.assertNotIn(all_projects["scope"], short["legacyScopes"])
        self.assertNotIn("/w/alpha", self.html.read_text())
        # Retaining only a different checkout must never reuse the canonical
        # storage key, even though both scans can offer the same legacy preview.
        transcript = self.fixture.root / "-work-repo/s1.jsonl"
        rows = transcript.read_text()
        moved = rows.replace("/w/alpha", "/other/alpha")
        transcript.write_text(moved)
        other = scan("--project", "alpha")
        self.assertNotEqual(other["scope"], short["scope"])
        self.assertIn(legacy, other["legacyScopes"])
        transcript.write_text(rows + moved.replace('"id": "base"', '"id": "other"'))
        self.assertIn("different directories", self.invoke(self.scan + ["--project", "alpha"], 2))
        self.assertNotIn(legacy, scan("--project", "/w/alpha")["legacyScopes"])

    def test_worker_only_month_counts_cost_and_usage_without_a_trial(self):
        generate(self.out)
        totals = json.loads((self.out / "aggregate.json").read_text())["totals"]
        self.assertEqual((totals["calls"], totals["active_tasks"], totals["unattributed_calls"]), (3, 1, 1))
        self.assertEqual((totals["total_tokens"], totals["attributed_tokens"]), (100083, 100070))
        reviews = self.read("monthly-reviews")
        self.assertEqual(reviews["2026-01"]["current"]["totals"]["flagged"], 1)
        feb = reviews["2026-02"]["current"]["totals"]
        self.assertEqual((feb["flagged"], feb["tasks"], feb["calls"], feb["savings"]), (0, 1, 1, 0))
        self.assertGreater(feb["cost"], 0)
