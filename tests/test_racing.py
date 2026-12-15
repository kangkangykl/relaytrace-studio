"""Reproduce the synthetic Dusk Bay demo. Run: python -B -X utf8 tests/test_racing.py"""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from event_store import Store
from metrics import snapshot


def frame(rows, clock):
    date = "2026-08-18" if clock.startswith("23") else "2026-08-19"
    return snapshot(rows, f"{date}T{clock}+08:00")


def gate(state):
    return next(item for item in state["artifacts"] if item["id"] == "finish-gate")


def line_count(distances, passed_lighthouse, include_zero):
    """Independent toy arithmetic, not a claim to have run a racing game."""
    for before, now in zip(distances, distances[1:]):
        if passed_lighthouse and before < 0 and (now >= 0 if include_zero else now > 0):
            return 1  # consumes the checkpoint permit
    return 0


class RacingDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = (ROOT / "samples" / "racing-lab.jsonl").read_text(encoding="utf-8")
        cls.records = [json.loads(line) for line in raw.splitlines()]
        with tempfile.TemporaryDirectory(prefix="暮湾独立验收-") as directory:
            store = Store(Path(directory) / "exercise.sqlite3")
            cls.first = store.ingest(cls.records, "sample")
            cls.repeat = store.ingest(cls.records, "sample")
            cls.rows = store.events("racing-lab")
        cls.final = snapshot(cls.rows)

    def test_log_contract_and_two_dedup_layers(self):
        self.assertEqual(len(self.records), 66)
        self.assertTrue(all(not {"seq","source"}.intersection(r) for r in self.records))
        self.assertEqual(self.first["inserted"], 66)
        self.assertEqual((self.repeat["inserted"],self.repeat["duplicates"]), (0,66))
        self.assertEqual({r["source"] for r in self.rows},{"sample"})
        self.assertEqual({r["project"] for r in self.rows},{"racing-lab"})
        self.assertEqual(self.final, snapshot(reversed(self.rows)))
        t = self.final["tokens"]
        self.assertEqual([t[k] for k in ("known","unknown","input","output","cached",
                                       "requests","duplicates","summaries")],[350,1,280,70,130,3,1,1])
        self.assertEqual([(d["date"],d["known"],d["unknown"]) for d in t["daily"]],
                         [("2026-08-18",100,0),("2026-08-19",250,1)])
        self.assertEqual(frame(self.rows,"23:59:59.999")["tokens"]["known"],100)
        self.assertEqual(frame(self.rows,"00:00:00")["tokens"]["known"],350)
        self.assertEqual(frame(self.rows,"00:01:09")["tokens"]["unknown"],0)

    def test_rework_cannot_count_as_reapproval(self):
        checkpoints = [
            # time, version, approved, current test, awaiting retest
            ("23:58:00","v1",False,None,False),
            ("23:59:00","v1",True,"pass",False),
            ("00:00:10","v1",False,"fail",True),
            ("00:01:40","v2",False,None,True),
            ("00:02:00","v2",False,None,True),
            ("00:02:30","v2",False,"pass",False),
            ("00:03:00","v2",True,"pass",False),
        ]
        for clock, version, approved, result, waiting in checkpoints:
            with self.subTest(clock=clock):
                observed = gate(frame(self.rows,clock))
                self.assertEqual((observed["version"],observed["approved"],observed["test_result"],
                                  observed["retest_needed"]), (version,approved,result,waiting))
        working = frame(self.rows,"00:00:45")
        members = {a["id"]:a["status"] for a in working["agents"]}
        self.assertEqual((members["physics"],members["rival"],members["qa"]),
                         ("running","blocked","waiting"))
        self.assertEqual(working["progress"]["completed"],3)
        reviews = {r["id"]:r for r in self.final["reviews"]}
        self.assertFalse(reviews["bay-032"]["current"])
        self.assertFalse(reviews["bay-051"]["independent"])
        self.assertTrue(reviews["bay-053"]["valid"])

    def test_six_verified_outputs_and_real_dependencies(self):
        state = self.final
        self.assertEqual([len(state[k]) for k in ("agents","tasks","artifacts")],[6,6,6])
        self.assertEqual({a["id"] for a in state["agents"]},
                         {"lead","physics","track","rival","hud","qa"})
        self.assertEqual(state["progress"],dict(total=6, completed=6, verified=6,
                                                percent=100,verified_percent=100))
        self.assertTrue(all(f["approved"] and f["reviewer"] not in f["authors"] and
                            f["test_result"] == "pass" for f in state["artifacts"]))
        tasks = {t["id"]: t for t in state["tasks"]}
        for task in tasks.values():
            self.assertTrue(all(tasks[d]["end"] < task["end"] for d in task["depends"]))
        self.assertTrue(all(a["elapsed_ms"] > 0 for a in state["agents"]))

    def test_independent_geometry_example(self):
        cases = [([-0.40,+0.30],True,1),([-0.20,0,+0.20],True,1),
                 ([-0.20,0,0,+0.20],True,1),([+0.20,-0.20],True,0),
                 ([-0.20,+0.20],False,0)]
        self.assertEqual(line_count(cases[1][0],True,False),0)  # reproduces v1
        for distances, permit, expected in cases:
            self.assertEqual(line_count(distances,permit,True),expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)

