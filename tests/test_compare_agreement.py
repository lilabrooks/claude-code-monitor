"""Synthetic agreement and diagnostic checks for the offline comparison CLI."""
import json
import subprocess
import sys
import unittest

from tests.test_compare_heuristic import Packet, SCRIPT, compare, good_rows, usage_for


class ComparisonReportTests(unittest.TestCase):
    def setUp(self):
        self.packet = Packet(self, good_rows(), usage_for("heuristic"))
        self.root = self.packet.root

    def cli(self, *args, check=True):
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.root), *map(str, args)],
                                text=True, capture_output=True, check=check)
        return json.loads(result.stdout) if check else result

    def arm(self):
        # A successful batch and a failed batch use the real request identity and t0-to-packet mapping.
        manifest = compare.read(self.root / "manifest.json")
        manifest["arms"] = ["v4-haiku", "candidate-haiku", "candidate-sonnet"]
        manifest["batches"] = [{"file": "batch-01.txt", "ids": ["A1", "A2"]},
                               {"file": "batch-02.txt", "ids": ["A3", "A4"]}]
        inputs = self.root / "inputs"
        inputs.mkdir()
        for filename in ("candidate.txt", "schema.json", "batch-01.txt", "batch-02.txt"):
            (inputs / filename).write_text("{}")
        (self.root / "manifest.json").write_text(json.dumps(manifest))
        models = self.root / "models.json"
        models.write_text(json.dumps(dict(zip(manifest["arms"], ["h", "h", "s"]))))
        results = self.root / "results"
        arm = "candidate-sonnet"
        (results / arm).mkdir(parents=True)
        for batch in manifest["batches"]:
            _, key = compare.spec(self.root, manifest, arm, batch, "s")
            first = batch["ids"][0] == "A1"
            tasks = [{"id": "t1", "class": "unknown", "scope": "unknown", "confidence": 0.7},
                     {"id": "t0", "class": "chore", "scope": "small", "confidence": 0.5}] if first else []
            receipt = {"model": "s", "request_sha256": key, "status": "ok" if first else "failed",
                       "tasks": tasks, "usage": dict.fromkeys(("input_tokens", "output_tokens",
                                                "cache_read_tokens", "cache_write_tokens"), 0), "usd": None}
            (results / arm / batch["file"].replace(".txt", ".json")).write_text(json.dumps(receipt))
        return arm, models, results

    def test_receipt_coverage_and_optional_disagreement_aliases_without_labels(self):
        arm = self.arm()
        (self.root / "review/labels.csv").unlink()
        (self.root / "sealed/labels.sha256").unlink()
        args = ("agreement", "--left-heuristic", self.packet.tasks, "--right-arm", *arm)
        report = self.cli(*args)
        summary = report["overall"]
        self.assertEqual((summary["tasks"], summary["paired"], summary["left_only"],
                          summary["right_only"], summary["neither"]), (4, 2, 2, 0, 0))
        self.assertEqual((summary["class_match"], summary["scope_match"], summary["frozen_verdict_match"]),
                         (0, 1, 1))  # different classes on A1 still give the same exact verdict
        self.assertIsNone(summary["dashboard_flags"])
        self.assertNotIn("frozen_verdict_disagreement_aliases", report)
        self.assertEqual(self.cli(*args, "--disagreement-aliases")["frozen_verdict_disagreement_aliases"], ["A2"])
        self.assertEqual(self.cli("agreement", "--left-arm", *arm, "--right-heuristic",
                                  self.packet.tasks)["overall"]["right_only"], 2)
        # When both sides miss a batch the absent rows do not become agreement.
        self.assertEqual(self.cli("agreement", "--left-arm", *arm, "--right-arm", *arm)["overall"]["neither"], 2)
        path = arm[2] / arm[0] / "batch-01.json"
        receipt = compare.read(path)
        receipt["request_sha256"] = "wrong"
        path.write_text(json.dumps(receipt))
        self.assertIn("Request identity mismatch", self.cli(*args, check=False).stderr)

    def test_routes_and_exported_entries_and_exits(self):
        meta_path = self.root / "sealed/metadata.json"
        meta = compare.read(meta_path)
        meta["A3"]["route"] = "uncertain"
        meta_path.write_text(json.dumps(meta))
        manifest = compare.read(self.root / "manifest.json")
        manifest["sha256"]["sealed/metadata.json"] = compare.digest(meta_path.read_bytes())
        (self.root / "manifest.json").write_text(json.dumps(manifest))
        right = self.packet.scan / "second.json"
        rows = good_rows()
        rows[2]["verdict"] = "right-sized"
        rows[3]["verdict"] = "over-provisioned"
        right.write_text(json.dumps(rows))
        report = self.cli("agreement", "--left-heuristic", self.packet.tasks, "--right-heuristic", right)
        self.assertEqual(report["overall"]["frozen_flags"], {"paired": 4, "entered": 0, "left": 0})
        self.assertEqual(report["overall"]["dashboard_flags"], {"paired": 4, "entered": 1, "left": 1})
        self.assertEqual(report["by_route"]["uncertain"]["dashboard_flags"], {"paired": 1, "entered": 1, "left": 0})
        self.assertEqual(report["by_route"]["direct"]["dashboard_flags"], {"paired": 3, "entered": 0, "left": 1})
        self.assertNotEqual(report["left"]["tasks_sha256"], report["right"]["tasks_sha256"])

    def test_substitutions_confidence_boundaries_unknowns_and_missing(self):
        report = self.cli("diagnostics", "--arm", *self.arm())
        self.assertEqual((report["tasks"], report["answered"], report["missing"]), (4, 2, 2))
        self.assertEqual((report["blind_unknown_scope"], report["predicted_unknown_scope"]), (1, 1))
        self.assertEqual(report["class_by_confidence"],
                         {"below_0.5": {"answered": 0, "class_match": 0},
                          "0.5_to_below_0.7": {"answered": 1, "class_match": 0},
                          "0.7_and_up": {"answered": 1, "class_match": 0}})
        self.assertEqual(report["frozen_verdict_matches"],
                         {"original": 1, "with_blind_class": 2, "with_blind_scope": 1})
        cells = report["equivalent_pair_distribution"]
        self.assertEqual([(c["equivalent_pairs"], c["tasks"]) for c in cells], [(4, 1), (14, 1), (23, 2)])
        self.assertEqual(report["median_equivalent_pairs"], 18.5)
        self.assertTrue(all(c["total_pairs"] == 36 for c in cells))
        # A class substitution and a scope substitution can change different decisions.
        rows = good_rows()
        rows[1].update(size="medium", confidence=0.49)
        self.packet.tasks.write_text(json.dumps(rows))
        d = self.cli("diagnostics", "--heuristic", self.packet.tasks)
        self.assertEqual(d["frozen_verdict_matches"], {"original": 3, "with_blind_class": 3, "with_blind_scope": 4})
        self.assertEqual(d["class_by_confidence"]["below_0.5"], {"answered": 3, "class_match": 3})
        rows = good_rows()
        rows[2]["class"] = "architecture"  # under-provisioned on the archived Haiku configuration
        self.packet.tasks.write_text(json.dumps(rows))
        d = self.cli("diagnostics", "--heuristic", self.packet.tasks)
        self.assertEqual(d["frozen_verdict_matches"], {"original": 3, "with_blind_class": 4, "with_blind_scope": 3})


if __name__ == "__main__":
    unittest.main()
