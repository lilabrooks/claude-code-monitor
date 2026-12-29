"""Historical estimates belong to policy trials, never to recorded usage."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ccmonitor.__main__ import main
from ccmonitor.effort import effort_history
from tests.test_ccmonitor import Fixture, _asst, _ids, _launch, _user


def generate(directory):
    """An effort-only trial with two projects, two UTC months and a worker."""
    model = "claude-opus-5-5"
    prompt = "Implement a function to create a report and add tests"
    lines = [_ids(dict(_user("2026-01-31T23:57:00Z", prompt), cwd="/w/alpha"), "u", None, "p")]
    for i, ts in enumerate(["2026-01-31T23:58:00Z", "2026-01-31T23:59:00Z",
                            "2026-02-01T00:00:00Z", "2026-02-01T00:01:00Z"]):
        call = _asst(ts, f"a{i}", model, effort="max", out=10000,
                     content=_launch("launch") if i == 0 else None)
        lines.append(_ids(dict(call, cwd="/w/alpha" if i < 2 else "/w/beta"),
                          f"a{i}", f"a{i-1}" if i else "u"))
    worker = _asst("2026-01-31T23:58:30Z", "worker", model, out=20000)
    fixture = Fixture(lines, [_ids(dict(worker, cwd="/w/worker"), "w", "a0")],
                      sub_meta={"toolUseId": "launch"})
    with fixture.tmp, redirect_stdout(io.StringIO()):
        for i in range(10):
            sid = f"other-{i}"
            other = [_user("2026-01-01T00:00:00Z", prompt, sid)]
            for j in range(4):
                other.append(_asst(f"2026-01-01T00:00:0{j+1}Z", f"{sid}-{j}", model, sid=sid,
                                   effort="max" if i < 5 else "high", out=10000 if i < 5 else 2000))
            (fixture.root / "-work-repo" / f"{sid}.jsonl").write_text("\n".join(map(json.dumps, other)))
        if main(["report", "--projects-dir", str(fixture.root), "--no-config", "--out", str(directory),
                 "--cost", "--mode", "subscription"]):
            raise RuntimeError("Could not generate effort fixture")


class EffortTests(unittest.TestCase):
    def setUp(self):
        self.rows, self.tasks, self.calls = [], {}, {}

    def add(self, session, effort, output, model="target", date="2026-01-01", trial=False, **fields):
        n = len(self.rows) + 1
        self.rows.append(dict(id=n, session=session))
        task = dict(n=n, m=model, e=effort, whole=True, c="implementation", s="medium",
                    days={date: []}, requested=date)
        if trial:
            task.update(suggested="target", trials=[["", "Target", "high"]])
        self.tasks[n] = {**task, **fields}
        self.calls[n] = [(dict(output=output, model=model, effort=effort, ts=date, project="A"),
                          output * 1000)]
        return n

    def history(self, high, low):
        for level, values in [("max", high), ("high", low)]:
            for i, value in enumerate(values):
                self.add(f"{level}-{i}", level, value)

    def estimate(self, output=1000, **fields):
        n = self.add("mine", "max", output, date="2026-02-01", trial=True, **fields)
        return effort_history(self.tasks, self.rows, self.calls)["tasks"][n]

    def test_only_earlier_complete_distinct_sessions_for_same_settings_count(self):
        self.history([900] * 4, [200] * 5)
        for _ in range(10):
            self.add("max-1", "max", 900)
        self.add("mine", "max", 900)
        self.add("today", "max", 900, date="2026-02-01")
        self.add("future", "max", 900, date="2026-02-02")
        self.add("unfinished", "max", 900, whole=False)
        self.add("other", "max", 900, model="other")
        self.add("other-size", "max", 900, s="small")
        self.add("other-type", "max", 900, c="analysis")
        self.add("", "max", 900)
        mixed = self.add("mixed", "max", 900)
        self.calls[mixed][0][0]["effort"] = "unset"
        self.assertEqual(self.estimate(), {"sessions": [4, 5], "status": "sparse"})
        self.assertEqual(self.estimate(gaps={"2026-02-01": {}})["status"], "incomplete")
        self.assertEqual(self.estimate(whole=False)["status"], "incomplete")

    def test_do_not_credit_fragile_reversed_or_already_low_differences(self):
        self.history([100, 100, 500, 500, 500], [350] * 5)
        self.assertEqual(self.estimate()["status"], "unclear")
        self.history([1000] * 8, [350] * 8)
        self.assertEqual(self.estimate(200)["status"], "alreadyLow")

    def test_model_switch_uses_suggested_rates_and_caps_the_reduction(self):
        self.history([800] * 5, [300] * 5)
        self.assertEqual(self.estimate(1000, model="original")["slices"], [["A", "2026-02-01", 500000, 500]])
        self.assertEqual(self.estimate(400, model="original")["slices"], [["A", "2026-02-01", 100000, 100]])

    def test_generated_report_excludes_workers_and_scopes_prices_by_project_and_day(self):
        with tempfile.TemporaryDirectory() as directory:
            generate(directory)
            html = (Path(directory) / "dashboard.html").read_text()
        data = json.loads(html.split('<script id="inspection-data" type="application/json">')[1]
                          .split("</script>", 1)[0])
        history = data["effortHistory"]
        self.assertNotIn("other-", json.dumps(history))
        estimates = [h for h in history["tasks"].values() if h["status"] == "estimated"]
        self.assertEqual(len(estimates), 1)
        self.assertEqual(estimates[0]["sessions"], [5, 5])
        self.assertEqual(estimates[0]["slices"], [["alpha", "2026-01-31", 320000000, 16000],
                                                 ["beta", "2026-02-01", 320000000, 16000]])
