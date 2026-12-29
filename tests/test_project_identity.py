"""Synthetic, multi-directory scan used by Python and offline browser tests."""
import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ccmonitor.__main__ import main
from tests.test_ccmonitor import _asst, _tool_result, _user
from tests.test_context_history import compact, ts


FIRST, SECOND, WORKER, EVENT_ONLY = "/private/one/api", "/private/two/api", "/private/ui", "/private/elsewhere"


def scan(out, projects=(FIRST, SECOND, WORKER, None), *, hidden=False, legacy=False):
    transcript = out / "projects" / "-private-encoded-folder" / "s1.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    rows = [dict(_user(ts(0), "Find the matching files"), cwd=FIRST)]
    for i, cwd in enumerate(projects, 1):
        size = {FIRST: 100_000, SECOND: 200_000, WORKER: 300_000, None: 400_000}[cwd]
        call = _asst(ts(i), str(i), "claude-opus-5-6", inp=size, out=0)
        rows.append(dict(call, cwd=cwd))
    for i, cwd in enumerate((FIRST, SECOND, EVENT_ONLY, None)):
        minute = 6 + 3 * i
        rows.append(dict(_tool_result(ts(minute), f"tool{i}", "x" * 48_000), cwd=cwd))
        rows.append(dict(type="system", subtype="api_error", sessionId="s1", timestamp=ts(minute + 1), cwd=cwd))
        rows.append(compact(minute + 2, "manual", before=100 + i, cwd=cwd))
    transcript.write_text("\n".join(map(json.dumps, rows)) + "\n")
    with redirect_stdout(io.StringIO()):
        if main(["--no-config", "--projects-dir", str(out / "projects"), "--out", str(out), "--cost"]):
            raise AssertionError("scan failed")
        if legacy:
            report = json.loads((out / "usage.json").read_text())
            for thread in report["context_threads"].values():
                for marker in thread["compactions"]:
                    marker.pop("projectId")
                del thread["error_projects"], thread["result_projects"]
            (out / "usage.json").write_text(json.dumps(report))
            with (out / "calls.csv").open(newline="") as stream:
                reader = csv.DictReader(stream)
                fields = [key for key in reader.fieldnames if key != "project_cwd_known"]
                calls = list(reader)
            with (out / "calls.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fields, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(calls)
        args = ["--hide-project-names"] if hidden else []
        if main(["dashboard", "--no-config", "--from", str(out), *args]):
            raise AssertionError("dashboard failed")
    return (out / "dashboard.html").read_text()


def data(html, name):
    return json.loads(html.split(f'<script id="{name}" type="application/json">', 1)[1].split("</script>", 1)[0])


class ProjectIdentityTests(unittest.TestCase):
    def test_scoped_ids_follow_directories_across_order_and_hidden_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            html = scan(out)
            projects = data(html, "inspection-data")["projects"]
            self.assertEqual(list(projects), ["api (Project 1)", "api (Project 2)", "ui", "Project 4"])
            first, second, ui, unknown = [view["id"] for view in projects.values()]
            self.assertEqual(len({first, second, ui, unknown}), 4)
            self.assertNotIn("private-encoded-folder", html)
            self.assertNotIn("/private/", html)
            thread, = data(html, "context-history-data")["threads"]
            markers = [e["projectId"] for e in thread["events"] if e["kind"] == "compaction"]
            self.assertEqual(markers, thread["errorProjects"])
            self.assertEqual(markers, thread["resultProjects"])
            self.assertEqual(markers[:2], [first, second])
            self.assertNotIn(markers[2], [first, second, ui, unknown, None])
            self.assertIsNone(markers[3])
            hidden = scan(out, (SECOND, None, FIRST), hidden=True)
            views = data(hidden, "inspection-data")["projects"]
            self.assertEqual({k: v["id"] for k, v in views.items()},
                             {"Project 1": second, "Project 2": unknown, "Project 3": first})
        with tempfile.TemporaryDirectory() as tmp:
            other = data(scan(Path(tmp)), "inspection-data")["projects"]
            self.assertNotEqual(other["api (Project 1)"]["id"], first)

    def test_legacy_reports_hide_unverified_folders_and_retain_unattributed_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            html = scan(Path(tmp), legacy=True)
            self.assertNotIn("private-encoded-folder", html)
            self.assertEqual(list(data(html, "inspection-data")["projects"]),
                             ["api (Project 1)", "api (Project 2)", "ui", "Project 4"])
            thread, = data(html, "context-history-data")["threads"]
            self.assertIsNone(thread["resultProjects"])
            self.assertIsNone(thread["errorProjects"])
            self.assertEqual(len(thread["errors"]), 4)
            self.assertEqual(len(thread["results"]), 4)
