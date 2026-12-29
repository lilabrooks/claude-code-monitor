import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from textwrap import dedent

from ccmonitor import __version__


ROOT = Path(__file__).resolve().parents[1]


class OfflineWorkflowTests(unittest.TestCase):
    def test_version_exits_before_reading_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.toml"
            result = subprocess.run(
                [sys.executable, "-B", "-S", "-m", "ccmonitor", "--config", str(missing), "--version"],
                cwd=ROOT, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), f"ccmonitor {__version__}")
            self.assertEqual(result.stderr, "")

    def test_demo_dashboard_and_previews_open_no_sockets_or_child_processes(self):
        # A fresh interpreter also checks what happens while importing the CLI.
        # Keep the audit hook in that process: Python audit hooks cannot be removed.
        harness = dedent("""
            import sys
            from pathlib import Path

            attempts = []
            def block(event, args):
                if event.startswith("socket.") or event in {
                    "subprocess.Popen", "os.posix_spawn", "os.spawn", "os.system"
                }:
                    attempts.append(event)
                    raise AssertionError(event)
            sys.addaudithook(block)
            sys.path.insert(0, sys.argv[1])
            from ccmonitor.__main__ import main

            root, out = map(Path, sys.argv[1:])
            scan = ["--projects-dir", str(root / "examples/demo/projects"), "--out", str(out)]
            config = out / "profile.toml"
            config.write_text('classifier = "bedrock"')
            commands = [
                [*scan, "--no-config", "--cost"],
                ["dashboard", "--from", str(out), "--config", str(config)],
                [*scan, "--config", str(config), "--dry-run"],
                [*scan, "--no-config", "--classifier", "claude-cli", "--dry-run"],
            ]
            for command in commands:
                assert main(command) == 0, command
            assert not attempts, attempts
        """)
        with tempfile.TemporaryDirectory() as tmp:
            check = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", harness, str(ROOT), tmp],
                                   cwd=tmp, capture_output=True, text=True, timeout=30)
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertTrue((Path(tmp) / "dashboard.html").is_file())
