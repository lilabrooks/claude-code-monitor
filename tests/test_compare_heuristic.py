"""Offline tests for `compare.py heuristic` on a synthetic frozen packet. No transcripts, no inference."""
import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ccmonitor.classify import POLICY, SIZES, fit_report, verdict_for_size
from ccmonitor.parse import load
from tests.test_ccmonitor import Fixture, _asst, _ids, _t, _user

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "experiments/classifier-comparison/compare.py"
sys.path.insert(0, str(SCRIPT.parent))
import compare  # noqa: E402

MODEL, EFFORT = "claude-opus-5-5", "max"


def policy_table(model=MODEL, effort=EFFORT):
    table = {c: {s: verdict_for_size(c, model, effort, s)[0] for s in [*SIZES, "unknown"]} for c in POLICY}
    table["unknown"] = dict.fromkeys([*SIZES, "unknown"], "unassessed (action unknown)")
    return table


def row(tid, cls, size, verdict, source="heuristic", confidence=1.0, parent=None, size_source="footprint"):
    return {"id": tid, "class": cls, "size": size, "size_source": size_source, "confidence": confidence,
            "source": source, "inherited_from": parent, "verdict": verdict}


def link(parent_row):
    return {"task": parent_row["id"], "source": parent_row["source"], "size_source": parent_row["size_source"]}


# Gold: (alias, task id, reviewer class, reviewer scope)
GOLD = [("A1", "s@1", "architecture", "small"),    # frozen over-provisioned
        ("A2", "s@2", "exploration", "medium"),   # frozen right-sized
        ("A3", "s@3", "chore", "small"),           # frozen over-provisioned
        ("A4", "s@4", "unknown", "unknown")]       # abstention
PARENT = row("s@0", "chore", "medium", "over-provisioned")


def good_rows():
    return [
        PARENT,
        # The frozen policy flags a small architecture task under Opus/max; the exported verdict relaxes a
        # footprint size to the medium bound and does not (the B04 shape).
        row("s@1", "architecture", "small", "right-sized"),
        # The same exploration task used Haiku/medium in the archive and Opus/max in the current export.
        {**row("s@2", "exploration", "medium", "over-provisioned"), "model": MODEL, "effort": EFFORT},
        # fit_report marks a verdict below the 0.5 threshold; the queue must not list it.
        row("s@3", "chore", "small", "over-provisioned (low confidence)", source="inherited (uncertain)",
            confidence=0.3, parent=link(PARENT)),
        row("s@4", "unknown", "unknown", "unassessed (action unknown)", source="heuristic (action unknown)",
            confidence=0.0, size_source="unknown"),
    ]


class Packet:
    def __init__(self, test, rows, usage=None, gold=GOLD):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "packet"
        for sub in ("review", "sealed"):
            (self.root / sub).mkdir(parents=True)
        meta = {}
        for alias, task, _, _ in gold:
            model, effort = ("claude-haiku-5-5", "medium") if task == "s@2" else (MODEL, EFFORT)
            meta[alias] = {"source": task, "key": f"k{alias}", "route": "direct", "model": model, "effort": effort,
                           "policy": policy_table(model, effort)}
        (self.root / "sealed/metadata.json").write_text(json.dumps(meta))
        with (self.root / "review/labels.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "class", "scope"])
            w.writerows((a, c, s) for a, _, c, s in gold)
        labels = (self.root / "review/labels.csv").read_bytes()
        (self.root / "sealed/labels.sha256").write_text(hashlib.sha256(labels).hexdigest())
        manifest = {"tasks": len(gold), "batches": [{"file": "batch-01.txt", "ids": [a for a, *_ in gold]}],
                    "sha256": {"sealed/metadata.json": hashlib.sha256(
                        (self.root / "sealed/metadata.json").read_bytes()).hexdigest()}}
        (self.root / "manifest.json").write_text(json.dumps(manifest))
        self.scan = Path(tmp.name) / "scan"
        self.scan.mkdir()
        self.tasks = self.scan / "tasks.json"
        self.tasks.write_text(json.dumps(rows))
        if usage is not None:
            (self.scan / "usage.json").write_text(json.dumps(usage))

    def report(self, exclude=()):
        _, meta, labels = compare.packet(self.root)
        return compare.heuristic_report(self.tasks, meta, labels, exclude)


def usage_for(backend):
    return {"findings": [{"id": "task_fit", "classifier": {"classifier": backend}}]}


class HeuristicScoreTests(unittest.TestCase):
    def test_policy_preconditions(self):
        table = policy_table()
        self.assertEqual(table["architecture"]["small"], "over-provisioned")
        self.assertEqual(table["architecture"]["medium"], "right-sized")
        self.assertEqual(table["chore"]["small"], "over-provisioned")
        self.assertEqual(verdict_for_size("architecture", MODEL, EFFORT, "small", relax_only=True)[0],
                         "right-sized")

    def test_a2_verdicts_match_the_heuristic_producer(self):
        rows = good_rows()
        packet = Packet(self, rows)
        _, meta, labels = compare.packet(packet.root)
        archived = meta["A2"]
        current = next(r for r in rows if r["id"] == archived["source"])
        frozen = archived["policy"][labels["A2"]["class"]][labels["A2"]["scope"]]
        self.assertEqual((frozen, current["verdict"]), ("right-sized", "over-provisioned"))

        for config, expected in [(archived, frozen), (current, current["verdict"])]:
            with self.subTest(model=config["model"], effort=config["effort"]):
                # Four linked calls give this read-only task a medium footprint in both runs.
                lines = [_ids(_user(_t(0), "Find and list the orchard parser files"), "prompt")]
                parent = "prompt"
                for n in range(1, 5):
                    msg = f"call{n}"
                    lines.append(_ids(_asst(_t(n), msg, config["model"], effort=config["effort"]), msg, parent))
                    parent = msg
                actual, = fit_report(load(Fixture(lines).root))["tasks"]
                self.assertEqual((actual["model"], actual["effort"]), (config["model"], config["effort"]))
                self.assertEqual((actual["class"], actual["size"], actual["size_source"], actual["verdict"]),
                                 (current["class"], current["size"], current["size_source"], expected))

    def test_frozen_policy_and_dashboard_flags_are_scored_separately(self):
        report = Packet(self, good_rows()).report()
        frozen, dash = report["frozen_policy"], report["dashboard_flags"]
        # Frozen: A1 flagged (correct). A2 is right-sized in the table. A3's confidence is below 0.5.
        self.assertEqual((frozen["over_queue_true_positive"], frozen["over_queue_false_positive"],
                          frozen["over_queue_false_negative"]), (1, 0, 1))
        # Dashboard: A1 not flagged, A2 flagged (exactly "over-provisioned"), A3 not flagged (low confidence).
        self.assertEqual((dash["true_positive"], dash["false_positive"], dash["false_negative"]), (0, 1, 2))
        self.assertEqual(frozen["verdict_match"], 4)
        self.assertEqual(frozen["verdict_abstained"], 1)
        p = Packet(self, good_rows())
        _, meta, _ = compare.packet(p.root)
        _, flags, _, _ = compare.heuristic_answers(p.tasks, meta)
        self.assertEqual(flags, {"A1": False, "A2": True, "A3": False, "A4": False})

    def test_inherited_row_and_unknown_abstention_are_scored(self):
        report = Packet(self, good_rows()).report()
        self.assertEqual(report["label_sources"], {"heuristic": 2, "inherited (uncertain)": 1,
                                                   "heuristic (action unknown)": 1})
        self.assertEqual(report["size_sources"], {"footprint": 3, "unknown": 1})
        self.assertEqual(report["frozen_policy"]["answered"], 4)
        self.assertEqual(report["frozen_policy"]["class_match"], 4)

    def test_exclude_scores_the_remaining_aliases_only(self):
        report = Packet(self, good_rows()).report(exclude=["A2"])
        self.assertEqual(report["frozen_policy"]["tasks"], 3)
        self.assertEqual(report["dashboard_flags"]["false_positive"], 0)
        self.assertEqual(report["label_sources"], {"heuristic": 1, "inherited (uncertain)": 1,
                                                   "heuristic (action unknown)": 1})
        with self.assertRaisesRegex(ValueError, "Unknown alias"):
            Packet(self, good_rows()).report(exclude=["Z9"])

    def test_cli_normalizes_exclusions_before_scoring(self):
        packet = Packet(self, good_rows())
        command = [sys.executable, "-B", str(SCRIPT), str(packet.root), "heuristic", str(packet.tasks)]

        def report(*args):
            result = subprocess.run([*command, *args], capture_output=True, text=True, cwd=ROOT)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        expected = report("--exclude", "A2,A4")
        self.assertEqual(expected["excluded"], ["A2", "A4"])
        self.assertEqual(expected["frozen_policy"]["tasks"], 2)
        self.assertEqual(expected["frozen_policy"]["over_queue_true_positive"], 1)
        self.assertEqual(expected["dashboard_flags"]["false_positive"], 0)
        self.assertEqual(expected["dashboard_flags"]["false_negative"], 2)
        for aliases in ("A2, A4", "A4,A2,A2", ", A4 , ,A2,,"):
            with self.subTest(aliases=aliases):
                self.assertEqual(report("--exclude", aliases), expected)
        self.assertEqual(report("--exclude", ",  ,,"), report())

        bad = subprocess.run([*command, "--exclude", "A2, Z9, Z9"], capture_output=True, text=True, cwd=ROOT)
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(bad.stdout, "")
        self.assertEqual(bad.stderr.splitlines()[-1], "ValueError: Unknown alias to exclude: Z9")

    def test_duplicate_task_ids_fail_in_either_order(self):
        a = row("s@1", "architecture", "small", "right-sized")
        b = row("s@1", "chore", "small", "over-provisioned")
        for order in ([a, b], [b, a]):
            with self.subTest(first=order[0]["class"]):
                rows = [r for r in good_rows() if r["id"] != "s@1"] + order
                with self.assertRaisesRegex(ValueError, "Duplicate task ID"):
                    Packet(self, rows).report()

    def test_non_heuristic_sources_are_refused(self):
        not_heuristic, bad_link = r"Not a heuristic label", r"Invalid inherited link"
        bad = {
            "direct model": (lambda rs: rs[1].update(source="bedrock:model"), not_heuristic),
            "omitted": (lambda rs: rs[1].update(source="omitted"), not_heuristic),
            "failed fallback": (lambda rs: rs[1].update(source="heuristic (classifier failed)"), not_heuristic),
            "failed offered action": (
                lambda rs: rs[1].update(source="heuristic (offered action; classifier failed)"), not_heuristic),
            "arbitrary heuristic prefix": (lambda rs: rs[1].update(source="heuristic v2"), not_heuristic),
            "inherited model root": (lambda rs: (rs[0].update(source="claude-cli:model"),
                                                 rs[3]["inherited_from"].update(source="claude-cli:model")),
                                     not_heuristic),
            "inherited failed fallback": (
                lambda rs: rs[3].update(source="inherited (uncertain; classifier failed)"), bad_link),
            "link source mismatch": (
                lambda rs: rs[3]["inherited_from"].update(source="heuristic (offered action)"), bad_link),
            "heuristic row with a parent": (lambda rs: rs[1].update(inherited_from=link(rs[0])), bad_link),
        }
        for name, (mutate, error) in bad.items():
            with self.subTest(name):
                rows = json.loads(json.dumps(good_rows()))
                mutate(rows)
                with self.assertRaisesRegex(ValueError, error):
                    Packet(self, rows).report()

    def test_cycles_fail_whatever_the_sources_say(self):
        rows = good_rows()
        loop_a = row("s@8", "chore", "small", "over-provisioned", source="inherited")
        loop_b = row("s@9", "chore", "small", "over-provisioned", source="inherited", parent=link(loop_a))
        loop_a["inherited_from"] = link(loop_b)
        rows[3] = {**rows[3], "inherited_from": link(loop_a)}
        inherited_cycle = rows + [loop_a, loop_b]

        # A malformed cycle through a heuristic-tagged row.
        rows = good_rows()
        tagged = row("s@8", "chore", "small", "over-provisioned")
        rows[3] = {**rows[3], "inherited_from": link(tagged)}
        tagged["inherited_from"] = link(rows[3])
        for label, cyclic_rows in [("inherited", inherited_cycle), ("heuristic-tagged", rows + [tagged])]:
            with self.subTest(cycle=label):
                packet = Packet(self, cyclic_rows)
                cmd = [sys.executable, "-B", str(SCRIPT), str(packet.root), "heuristic", str(packet.tasks)]
                try:
                    result = subprocess.run(cmd, capture_output=True, text=True, timeout=3, cwd=ROOT)
                except subprocess.TimeoutExpired:
                    self.fail("Scorer did not reject the provenance cycle within 3 seconds")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr.splitlines()[-1], "ValueError: Cycle in inherited_from links: A3")

    def test_missing_rows_fail(self):
        with self.assertRaisesRegex(ValueError, "Task missing"):
            Packet(self, [r for r in good_rows() if r["id"] != "s@2"]).report()
        # A date-filtered export keeps the child and drops the parent.
        with self.assertRaisesRegex(ValueError, "Parent missing"):
            Packet(self, [r for r in good_rows() if r["id"] != "s@0"]).report()

    def test_usage_json_backend_is_checked_when_present(self):
        self.assertIn("not checked", Packet(self, good_rows()).report()["classifier_backend"])
        self.assertEqual(Packet(self, good_rows(), usage_for("heuristic")).report()["classifier_backend"],
                         "heuristic")
        # A model-configured scan whose selected rows look like plain heuristic answers.
        with self.assertRaisesRegex(ValueError, "other than the heuristic"):
            Packet(self, good_rows(), usage_for("bedrock:model")).report()

    def test_malformed_usage_json_is_refused_not_treated_as_absent(self):
        no_backend = "no classifier backend"
        cases = {
            "empty classifier record": ({"findings": [{"id": "task_fit", "classifier": {}}]}, no_backend),
            "null backend": (usage_for(None), no_backend),
            "non-string backend": (usage_for(["heuristic"]), no_backend),
            "classifier not an object": ({"findings": [{"id": "task_fit", "classifier": "heuristic"}]}, no_backend),
            "no task_fit finding": ({"findings": []}, "exactly one task_fit"),
            "two task_fit findings": ({"findings": [usage_for("heuristic")["findings"][0]] * 2},
                                      "exactly one task_fit"),
            "findings not a list": ({"findings": {"id": "task_fit"}}, "exactly one task_fit"),
            "top level not an object": (["heuristic"], "exactly one task_fit"),
        }
        for name, (usage, error) in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, error):
                    Packet(self, good_rows(), usage).report()
        p = Packet(self, good_rows())
        (p.scan / "usage.json").write_text('{"findings": [SECRET-TEXT')
        with self.assertRaisesRegex(ValueError, "not valid JSON") as caught:
            p.report()
        self.assertNotIn("SECRET-TEXT", str(caught.exception))

    def test_digest_and_counts_come_from_one_read(self):
        p = Packet(self, good_rows())
        first = p.tasks.read_bytes()
        second = [r if r["id"] != "s@2" else {**r, "verdict": "right-sized"} for r in good_rows()]

        class Snapshot:
            """A tasks.json whose second read returns different bytes, deterministically."""
            parent, reads = p.scan, 0

            def _next(self):
                self.reads += 1
                return first if self.reads == 1 else json.dumps(second).encode()

            def read_bytes(self):
                return self._next()

            def read_text(self, *args, **kwargs):
                return self._next().decode()

            def __str__(self):
                return str(p.tasks)

        _, meta, labels = compare.packet(p.root)
        snapshot = Snapshot()
        report = compare.heuristic_report(snapshot, meta, labels)
        self.assertEqual(snapshot.reads, 1)
        self.assertEqual(report["tasks_sha256"], hashlib.sha256(first).hexdigest())
        self.assertEqual(report["dashboard_flags"]["false_positive"], 1)  # A2 as flagged in the first read

    def test_cli_reports_both_scores(self):
        p = Packet(self, good_rows(), usage_for("heuristic"))
        out = subprocess.run([sys.executable, "-B", str(SCRIPT), str(p.root), "heuristic", str(p.tasks),
                              "--exclude", "A4"], capture_output=True, text=True, check=True, cwd=ROOT)
        report = json.loads(out.stdout)
        self.assertEqual(report["classifier_backend"], "heuristic")
        self.assertEqual(report["excluded"], ["A4"])
        self.assertEqual(report["tasks_sha256"], hashlib.sha256(p.tasks.read_bytes()).hexdigest())
        self.assertEqual(report["frozen_policy"]["tasks"], 3)
        self.assertEqual(report["frozen_policy"]["over_queue_true_positive"], 1)
        self.assertEqual(report["dashboard_flags"]["false_positive"], 1)
        self.assertEqual(report["dashboard_flags"]["true_positive"], 0)
        (p.scan / "usage.json").write_text(json.dumps({"findings": [{"id": "task_fit", "classifier": {}}]}))
        malformed = subprocess.run([sys.executable, "-B", str(SCRIPT), str(p.root), "heuristic", str(p.tasks)],
                                   capture_output=True, text=True, cwd=ROOT)
        self.assertNotEqual(malformed.returncode, 0)
        self.assertIn("no classifier backend", malformed.stderr)
        self.assertEqual(malformed.stdout, "")
        (p.scan / "usage.json").write_text(json.dumps(usage_for("heuristic")))
        bad = subprocess.run([sys.executable, "-B", str(SCRIPT), str(p.root), "heuristic", str(p.tasks),
                              "--exclude", "Z9"], capture_output=True, text=True, cwd=ROOT)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("Unknown alias", bad.stderr)


if __name__ == "__main__":
    unittest.main()
