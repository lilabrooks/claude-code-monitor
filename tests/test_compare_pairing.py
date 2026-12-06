"""Check scorer provenance using two exports from the real CLI and local synthetic records."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.test_ccmonitor import Fixture, _h, _m
from tests.test_compare_heuristic import ROOT, SCRIPT, Packet, good_rows, usage_for


class ScanPairingTests(unittest.TestCase):
    def cli(self, packet, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), str(packet.root), *map(str, args)],
                              text=True, capture_output=True, cwd=ROOT)

    def export(self, prompt):
        project = Fixture([_h(0, prompt, "question"), _m(1, "response", "question")])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name)
        subprocess.run([sys.executable, "-B", "-m", "ccmonitor", "--no-config", "--classifier", "heuristic",
                        "--projects-dir", str(project.root), "--out", str(out)],
                       capture_output=True, text=True, cwd=ROOT, check=True)
        path = out / "tasks.json"
        rows = json.loads(path.read_bytes())
        self.assertEqual(len(rows), 1)
        gold = [("A1", rows[0]["id"], "chore", "small")]
        return Packet(self, rows, gold=gold), path

    def test_exact_bytes_across_all_scorer_entry_points(self):
        packet, tasks = self.export("Review the orchard parser")
        _, other = self.export("Explain the orchard schedule")
        usage = tasks.with_name("usage.json")
        original = usage.read_bytes()
        task_bytes = tasks.read_bytes()
        expected = hashlib.sha256(task_bytes).hexdigest()
        self.assertEqual(json.loads(original)["tasks_sha256"], expected)
        self.assertNotEqual(other.read_bytes(), task_bytes)
        for path in (tasks, other):
            report = json.loads(self.cli(packet, "heuristic", path).stdout)
            self.assertEqual((report["usage_pairing"], report["classifier_backend"]), ("verified", "heuristic"))
        commands = [
            ("heuristic", tasks),
            ("agreement", "--left-heuristic", other, "--right-heuristic", tasks),
            ("diagnostics", "--heuristic", tasks),
        ]
        infos = [None, "right", "source"]
        for cmd, key in zip(commands, infos):
            result = self.cli(packet, *cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            info = report[key] if key else report
            self.assertEqual((info["tasks_sha256"], info["usage_pairing"]), (expected, "verified"))
        baseline = json.loads(self.cli(packet, "heuristic", tasks).stdout)

        shutil.copyfile(other.with_name("usage.json"), usage)
        for cmd in commands:
            result = self.cli(packet, *cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertEqual(result.stderr.splitlines()[-1],
                             "ValueError: Companion tasks_sha256 does not match the scored task bytes")
        usage.write_bytes(original)
        tasks.write_bytes(task_bytes + b"\n")  # same parsed rows, different bytes
        self.assertNotEqual(self.cli(packet, "heuristic", tasks).returncode, 0)
        tasks.write_bytes(task_bytes)

        historical = json.loads(original)
        del historical["tasks_sha256"]
        usage.write_text(json.dumps(historical))
        for status in ("legacy_unbound", "absent"):
            report = json.loads(self.cli(packet, "heuristic", tasks).stdout)
            self.assertEqual(report["usage_pairing"], status)
            self.assertEqual(report["classifier_backend"] == "heuristic", status == "legacy_unbound")
            for field in ("tasks_sha256", "frozen_policy", "dashboard_flags"):
                self.assertEqual(report[field], baseline[field])
            usage.unlink(missing_ok=True)

    def test_readable_symlink_checks_the_target_digest(self):
        packet, tasks = self.export("Review the orchard parser")
        _, other = self.export("Explain the orchard schedule")
        usage = tasks.with_name("usage.json")
        target = usage.rename(usage.with_name("original-usage.json"))
        try:
            usage.symlink_to(target)
        except (OSError, NotImplementedError):
            if sys.platform.startswith("linux"):
                raise
            self.skipTest("symlink unavailable")
        self.assertEqual(json.loads(self.cli(packet, "heuristic", tasks).stdout)["usage_pairing"], "verified")
        usage.unlink()
        usage.symlink_to(other.with_name("usage.json"))
        result = self.cli(packet, "heuristic", tasks)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match", result.stderr)

    def test_damaged_or_ambiguous_digests_are_never_legacy(self):
        packet = Packet(self, good_rows())
        usage = packet.tasks.with_name("usage.json")
        expected = hashlib.sha256(packet.tasks.read_bytes()).hexdigest()
        for declaration in (None, [], 1, "SYNTHETIC-PRIVATE-MARKER", expected.upper()):
            with self.subTest(declaration=type(declaration).__name__):
                usage.write_text(json.dumps({**usage_for("heuristic"), "tasks_sha256": declaration}))
                result = self.cli(packet, "heuristic", packet.tasks)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("does not match", result.stderr)
                self.assertNotIn("SYNTHETIC-PRIVATE-MARKER", result.stderr)
        duplicate = json.dumps({**usage_for("heuristic"), "tasks_sha256": expected})
        usage.write_text('{"tasks_sha256":null,' + duplicate[1:])
        self.assertNotEqual(self.cli(packet, "heuristic", packet.tasks).returncode, 0)
