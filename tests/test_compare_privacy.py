"""Privacy and fail-closed regressions for `compare.py heuristic`. Synthetic packets only; no inference.

The three named regressions run the public command and capture both streams, so the same module can be
run against an earlier commit to show what it printed.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_compare_heuristic import ROOT, SCRIPT, Packet, compare, good_rows, usage_for

MARKER = "SYNTHETIC-MARKER-7f3a"


def run_cli(packet, *extra):
    return subprocess.run([sys.executable, "-B", str(SCRIPT), str(packet.root), "heuristic", str(packet.tasks),
                           *extra], capture_output=True, text=True, cwd=ROOT)


class PrivacyRegressionTests(unittest.TestCase):
    def test_rejected_source_stays_out_of_cli_output(self):
        cases = {
            # A model run writes "backend:model" into source.
            "direct row": (lambda rs: rs[1].update(source=f"bedrock:{MARKER}"), "A1", "Not a heuristic label"),
            "inherited link": (lambda rs: rs[3].update(source=f"inherited ({MARKER})"), "A3",
                               "Invalid inherited link"),
        }
        for name, (mutate, alias, diagnostic) in cases.items():
            with self.subTest(name):
                rows = json.loads(json.dumps(good_rows()))
                mutate(rows)
                result = run_cli(Packet(self, rows))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn(diagnostic, result.stderr)
                self.assertIn(alias, result.stderr)
                self.assertNotIn(MARKER, result.stderr)
        valid = run_cli(Packet(self, good_rows()))
        self.assertEqual(valid.returncode, 0, valid.stderr)
        report = json.loads(valid.stdout)
        self.assertEqual(report["label_sources"]["inherited (uncertain)"], 1)
        self.assertEqual(report["frozen_policy"]["answered"], 4)

    def test_unrecognized_size_source_stays_out_of_cli_output(self):
        rows = json.loads(json.dumps(good_rows()))
        rows[1]["size_source"] = MARKER
        result = run_cli(Packet(self, rows, usage_for("heuristic")))
        self.assertNotEqual(result.returncode, 0, f"stdout: {result.stdout}")
        self.assertEqual(result.stdout, "")
        self.assertNotIn(MARKER, result.stderr)
        self.assertIn("Size source not written by the heuristic", result.stderr)
        self.assertIn("A1", result.stderr)
        valid = run_cli(Packet(self, good_rows(), usage_for("heuristic")))
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertEqual(json.loads(valid.stdout)["size_sources"], {"footprint": 3, "unknown": 1})

    def test_dangling_usage_companion_is_refused(self):
        p = Packet(self, good_rows())
        try:
            os.symlink(p.scan / "missing-target.json", p.scan / "usage.json")
        except (OSError, NotImplementedError) as error:
            if sys.platform.startswith("linux"):
                raise
            self.skipTest(f"cannot create a symlink here: {type(error).__name__}")
        result = run_cli(p)
        self.assertNotEqual(result.returncode, 0, f"stdout: {result.stdout}")
        self.assertEqual(result.stdout, "")
        self.assertIn("usage.json exists but could not be read (FileNotFoundError)", result.stderr)


class CompanionControlTests(unittest.TestCase):
    """Runs on every platform: absent and valid companions still score, inaccessible ones stop scoring."""

    def report(self, packet):
        _, meta, labels = compare.packet(packet.root)
        return compare.heuristic_report(packet.tasks, meta, labels)

    def test_absent_and_valid_companions_still_score(self):
        absent = run_cli(Packet(self, good_rows()))
        self.assertEqual(absent.returncode, 0, absent.stderr)
        self.assertIn("not checked", json.loads(absent.stdout)["classifier_backend"])
        valid = run_cli(Packet(self, good_rows(), usage_for("heuristic")))
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertEqual(json.loads(valid.stdout)["classifier_backend"], "heuristic")

    def test_inaccessible_companion_lookup_is_refused(self):
        p = Packet(self, good_rows(), usage_for("heuristic"))
        lstat = Path.lstat

        def denied(path, *args, **kwargs):
            if path.name == "usage.json":
                raise PermissionError(13, "Permission denied", str(path))
            return lstat(path, *args, **kwargs)

        with mock.patch.object(Path, "lstat", autospec=True, side_effect=denied):
            with self.assertRaisesRegex(ValueError, r"usage\.json could not be checked \(PermissionError\)"):
                self.report(p)

    def test_unreadable_companion_is_refused(self):
        p = Packet(self, good_rows(), usage_for("heuristic"))
        read_bytes = Path.read_bytes

        def denied(path):
            if path.name == "usage.json":
                raise PermissionError(13, "Permission denied", str(path))
            return read_bytes(path)

        with mock.patch.object(Path, "read_bytes", autospec=True, side_effect=denied):
            with self.assertRaisesRegex(ValueError, r"usage\.json exists but could not be read \(PermissionError\)"):
                self.report(p)

    def test_accepted_size_sources_match_a_heuristic_scan_of_the_demo(self):
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([sys.executable, "-B", "-m", "ccmonitor", "--no-config", "--classifier", "heuristic",
                            "--projects-dir", str(ROOT / "examples/demo/projects"), "--out", out],
                           capture_output=True, text=True, cwd=ROOT, check=True)
            rows = json.loads((Path(out) / "tasks.json").read_text())
        self.assertTrue(rows)
        self.assertLessEqual({r["size_source"] for r in rows}, compare.HEURISTIC_SIZE_SOURCES)


if __name__ == "__main__":
    unittest.main()
