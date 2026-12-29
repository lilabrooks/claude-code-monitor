"""Exercise real local checkouts, including a nested repository and linked worktree."""
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ccmonitor.__main__ import main
from ccmonitor.context_history import project_id
from ccmonitor.repositories import discover, display_info
from tests.test_ccmonitor import _user, _asst, _ids
from tests.test_context_history import compact, ts
from tests.test_project_identity import data


def fixture(out):
    repo, linked, old = out / "atlas", out / "wip", out / "Python CLI"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def git(*args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                        "-c", "core.hooksPath=" + str(out / "no-hooks"), *args], cwd=out,
                       env=env, check=True, capture_output=True)

    git("init", "-q", str(repo))
    git("-C", str(repo), "commit", "--allow-empty", "-qm", "fixture")
    git("-C", str(repo), "worktree", "add", "--detach", str(linked))
    git("init", "-q", str(repo / "plugin"))
    for path in (repo / "envs/dev", repo / "one/api", repo / "two/api", linked / "test"):
        path.mkdir(parents=True)
    paths = [repo, repo / "envs/dev", repo / "one/api", repo / "two/api", linked, linked / "test",
             repo / "plugin", old, old / "docs", repo / "gone"]
    rows = [_ids(dict(_user(ts(0), "Find the matching files"), cwd=str(repo)), "u", None, "p")]
    prev = "u"
    for n, path in enumerate(paths, 1):
        message = _asst(ts(n), str(n), "claude-opus-5-6", inp=100_000, out=0)
        rows.append(_ids(dict(message, cwd=str(path)), str(n), prev))
        prev = str(n)
    rows.append(compact(12, "manual", before=100, cwd=str(linked)))
    rows.append(compact(13, "manual", before=200, cwd=str(repo / "plugin")))
    transcript = out / "logs" / "session" / "s1.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("\n".join(map(json.dumps, rows)) + "\n")
    with redirect_stdout(io.StringIO()):
        if main(["report", "--no-config", "--projects-dir", str(out / "logs"), "--out", str(out), "--cost"]):
            raise AssertionError("scan failed")
        if main(["dashboard", "--no-config", "--from", str(out), "--hide-project-names",
                 "--output", str(out / "numbered.html")]):
            raise AssertionError("rebuild failed")


class RepositoryTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("git"), "requires local Git")
    def test_identity_privacy_and_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(os.environ, {"GIT_DIR": str(root / "other")}):
                fixture(root)
            html = (root / "dashboard.html").read_text()
            views = data(html, "inspection-data")["projects"]
            info = {label: view["info"] for label, view in views.items()}
            self.assertEqual(info["dev"]["repo"], "atlas")
            self.assertEqual(info["dev"]["suffix"], "dev")
            self.assertEqual({i.get("suffix") for n, i in info.items() if n.startswith("api ")},
                             {"one › api", "two › api"})
            self.assertEqual(info["atlas"]["repoId"], info["wip"]["repoId"])
            self.assertNotEqual(info["atlas"]["treeId"], info["wip"]["treeId"])
            self.assertEqual(info["test"]["treeId"], info["wip"]["treeId"])
            self.assertNotEqual(info["atlas"]["repoId"], info["plugin"]["repoId"])
            self.assertEqual(info["docs"]["parent"], views["Python CLI"]["id"])
            self.assertEqual(info["gone"]["status"], "historical")
            self.assertNotIn("repoId", info["gone"])
            self.assertNotIn(str(root), html)
            hidden = (root / "numbered.html").read_text()
            private = data(hidden, "inspection-data")["projects"]
            self.assertEqual([v["id"] for v in private.values()], [v["id"] for v in views.values()])
            self.assertEqual(private["Project 1"]["info"]["repoId"], info["atlas"]["repoId"])
            for label in ("Python CLI", "atlas", "plugin", "wip", "envs"):
                self.assertNotIn(label, json.dumps(private))
            # Moved source directories and lost Git access must not reclassify a saved report.
            (root / "atlas").rename(root / "moved")
            with patch("ccmonitor.repositories._checkout", side_effect=AssertionError), redirect_stdout(io.StringIO()):
                self.assertEqual(main(["dashboard", "--no-config", "--from", str(root)]), 0)
            self.assertEqual(data((root / "dashboard.html").read_text(), "inspection-data")["projects"], views)

    def test_no_git_or_cwd_and_per_directory_probes(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = [SimpleNamespace(cwd=v) for v in [tmp, tmp, None, "relative", str(Path(tmp) / "gone")]]
            with patch("ccmonitor.repositories.shutil.which", return_value=None):
                rows = discover(calls, "scope")
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[project_id("scope", tmp)], {"status": "unverified"})
            with patch("ccmonitor.repositories.shutil.which", return_value="git"), patch(
                    "ccmonitor.repositories._checkout", return_value=None) as probe:
                self.assertEqual(discover(calls, "scope"), rows)
                probe.assert_called_once()

    def test_report_only_exposes_allowlisted_context(self):
        info = dict(status="git", repoId="a"*64, treeId="b"*64, repo="/private/path", tree="x\\secret",
                    suffix=["/private/path", "dev"], remote="secret")
        self.assertEqual(display_info(info, True)["suffix"], "dev")
        self.assertNotIn("secret", json.dumps(display_info(info, True)))
        self.assertNotIn("private", json.dumps(display_info(info, True)))
        self.assertNotIn("dev", json.dumps(display_info(info, False)))
