import io
import json
import unittest
from contextlib import redirect_stdout

from scripts import reconcile
from tests.test_ccmonitor import Fixture, _asst, _user


class OfflineComparisonTests(unittest.TestCase):
    timestamp = "2026-12-01T10:00:05Z"

    def compare(self, native_writes, export_writes, extra_entries=()):
        records = [_user("2026-12-01T10:00:00Z", "Review the parser")]
        records.extend(_asst(self.timestamp, str(i), "claude-opus-5-5", inp=0, out=0, cw5=w)
                       for i, w in enumerate(native_writes))
        fx = Fixture(records)
        self.addCleanup(fx.tmp.cleanup)
        export = fx.root / "ccusage.json"
        entries = [{"timestamp": self.timestamp, "inputTokens": 0, "outputTokens": 0,
                    "cacheReadTokens": 0, "cacheCreationTokens": w} for w in export_writes]
        export.write_text(json.dumps(entries + list(extra_entries)))
        output = io.StringIO()
        with redirect_stdout(output):
            result = reconcile.main(["s1", "--projects-dir", str(fx.root), "--ccusage", str(export)])
        return result, output.getvalue()

    def test_cache_writes_disambiguate_responses_with_the_same_timestamp(self):
        for order in ([100, 200], [200, 100]):
            with self.subTest(order=order):
                code, report = self.compare([100, 200], order)
                self.assertEqual(code, 0, report)
                self.assertIn("2 of 2 (ambiguous 0, unmatched 0", report)

    def test_genuine_tie_cannot_be_certified(self):
        code, report = self.compare([100, 100], [100, 100])
        self.assertEqual(code, 1, report)
        self.assertIn("ambiguous 2", report)

    def test_extra_zero_token_export_row_fails_even_when_token_totals_agree(self):
        code, report = self.compare([100], [100], [{"timestamp": "2026-12-01T11:30:00Z"}])
        self.assertEqual(code, 1, report)
        self.assertIn("unmatched 1", report)

    def test_each_token_category_alone_breaks_a_timestamp_tie(self):
        fields = {"input": ("inp", "inputTokens"), "cache_write": ("cw5", "cacheCreationTokens"),
                  "cache_read": ("cr", "cacheReadTokens"), "output": ("out", "outputTokens")}
        for name, (kw, field) in fields.items():
            for order in ((100, 200), (200, 100)):
                with self.subTest(category=name, order=order):
                    base = dict(inp=0, cw5=0, cr=0, out=0)
                    records = [_user("2026-12-01T10:00:00Z", "Review the parser")]
                    records += [_asst(self.timestamp, str(v), "claude-opus-5-5", **{**base, kw: v}) for v in (100, 200)]
                    fx = Fixture(records)
                    self.addCleanup(fx.tmp.cleanup)
                    zero = {"inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0, "cacheCreationTokens": 0}
                    export = fx.root / "ccusage.json"
                    export.write_text(json.dumps([{"timestamp": self.timestamp, **zero, field: v} for v in order]))
                    output = io.StringIO()
                    with redirect_stdout(output):
                        code = reconcile.main(["s1", "--projects-dir", str(fx.root), "--ccusage", str(export)])
                    self.assertEqual(code, 0, output.getvalue())
                    self.assertIn("2 of 2 (ambiguous 0, unmatched 0", output.getvalue())
