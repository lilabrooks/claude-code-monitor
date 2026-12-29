"""Generated inputs for first-run, paging and long-name dashboard checks."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from ccmonitor.__main__ import main
from tests.test_ccmonitor import _asst, _ids, _user


def generate(root, count):
    """One session per request. Long names differ in the middle or at the end."""
    transcripts = root / "transcripts"
    project = transcripts / "test-project"
    project.mkdir(parents=True)
    for i in range(1, count + 1):
        name = "example"
        if count == 6:
            region = ("jp", "uk", "au", "ap", "eu", "us")[i - 1]
            name = f"payments-{region}-prod-reconciliation-service"
        elif count == 11:
            name = "regional-irrigation-" + "weekly-summary-" * 5 + ("north", "east", "south", "west")[i % 4]
        cwd = str(root / name)
        day = f"2026-02-{i:02d}"
        sid = f"session-{i:02d}"
        request = "Find the matching files for report"
        prompt = _user(day + "T14:00:00Z", request if count == 6 else f"{request} {i}", sid)
        if count == 1:
            call = _asst(day + "T14:01:00Z", f"a{i}", "claude-haiku-4-5-20251001", sid=sid,
                         effort="low", inp=200, out=11)
        else:
            call = _asst(day + "T14:01:00Z", f"a{i}", "claude-opus-5-6", sid=sid,
                         effort="max", inp=i * (10000 if count in (6, 11) else 3000), out=0)
        rows = [_ids(dict(prompt, cwd=cwd), f"u{i}", None, f"p{i}"),
                _ids(dict(call, cwd=cwd), f"a{i}", f"u{i}")]
        (project / f"{sid}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    with redirect_stdout(io.StringIO()):
        return main(["report", "--no-config", "--classifier", "heuristic", "--cost",
                     "--mode", "subscription", "--projects-dir", str(transcripts), "--out", str(root)])


class DashboardDatasets(unittest.TestCase):
    def test_empty_scan_has_no_dashboard(self):
        with tempfile.TemporaryDirectory() as directory, redirect_stderr(io.StringIO()) as error:
            root = Path(directory)
            self.assertEqual(generate(root, 0), 1)
            self.assertIn("No API calls matched", error.getvalue())
            self.assertFalse((root / "dashboard.html").exists())

    def test_generated_review_counts(self):
        for size, flagged, projects in [(1, 0, 1), (6, 6, 6), (11, 11, 4), (20, 20, 1)]:
            with self.subTest(size=size), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.assertEqual(generate(root, size), 0)
                tasks = json.loads((root / "tasks.json").read_text())
                self.assertEqual(len(tasks), size)
                self.assertEqual(len({t["project"] for t in tasks}), projects)
                self.assertEqual(sum(t["verdict"] == "over-provisioned" for t in tasks), flagged)
                self.assertTrue((root / "dashboard.html").is_file())
