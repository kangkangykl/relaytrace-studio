"""Executable accounting examples. Inputs are fictional; no external services required."""
import copy
from datetime import datetime, timedelta, timezone
import json
import random
import unittest

from metrics import snapshot, usage

ORIGIN = datetime(2026, 12, 13, 15, 59, 55, tzinfo=timezone.utc)


def tick(n):
    stamp = ORIGIN + timedelta(seconds=n)
    return stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def event(n, kind="usage", agent="A", project="p", **fields):
    return dict(id=f"e{n}", project=project, agent=agent, ts=tick(n), kind=kind, **fields)


def request(n, request_id, **fields):
    return event(n, mode="request", request_id=request_id, **fields)


def cumulative(n, stream_id="jobs", **fields):
    return event(n, mode="snapshot", stream_id=stream_id, **fields)


def by(records, field="id"):
    return {r[field]:r for r in records}


class Accounting(unittest.TestCase):
    def test_acceptance_350_one_unknown(self):
        logs = [
            request(1, "r1", input=80, output=20, cached=50),
            request(2, "r2", agent="B", input=200, output=50, cached=80),
            request(3, "r2", agent="parent", total=250),
            event(4, agent="parent", mode="summary", total=350),
            request(5, "r3"),
        ]
        before = copy.deepcopy(logs)
        random.Random(42).shuffle(logs)
        shuffled = copy.deepcopy(logs)
        # Same event id reimport, different event id re-observation, and summary
        # are three distinct mechanisms. None may change the two known charges.
        result = usage(logs + [logs[0]])
        self.assertEqual(logs, shuffled)
        self.assertEqual(result, usage(before))
        self.assertEqual([result[k] for k in ("known","input","output","cached","unknown",
                                              "requests","duplicates","summaries")],
                         [350,280,70,130,1,3,1,1])
        totals = by(result["by_agent"], "agent")
        self.assertEqual([totals[k]["known"] for k in ("A","B","parent")], [100,250,0])
        self.assertEqual([d["date"] for d in result["daily"]], ["2026-12-13","2026-12-14"])
        self.assertEqual([d["unknown"] for d in result["daily"]], [0,1])
        self.assertEqual(snapshot(logs)["tokens"], result)

    def test_offsets_subsecond_and_midnight(self):
        before = dict(request(0, "a", total=33), ts="2026-02-28T10:59:59.999-05:00")
        midnight = dict(request(1, "b", total=11), ts="2026-03-01T00:00:00.000+08:00")
        repeated = dict(request(2, "a", total=33), ts="2026-02-28T16:01:00Z")
        events = [repeated,midnight,before]
        result = usage(events)
        self.assertEqual([(d["date"],d["known"]) for d in result["daily"]],
                         [("2026-02-28",33),("2026-03-01",11)])
        self.assertEqual(snapshot(events,before["ts"])["tokens"]["known"],33)
        self.assertEqual(snapshot(events,midnight["ts"])["tokens"]["known"],44)
        self.assertEqual(snapshot(events,midnight["ts"])["tokens"]["duplicates"],0)

    def test_unknown_enrichment_conflict_and_missing_breakdown(self):
        logs = [request(1,"r",input=80), request(6,"r",output=20),
                request(7,"r",total=90), request(8,"r",cached=10)]
        early = snapshot(logs, tick(5))["tokens"]
        self.assertEqual((early["unknown"],early["known"],early["input"],early["output"]),
                         (1,0,80,None))
        result = usage(logs)
        self.assertEqual([result[k] for k in ("unknown","known","duplicates","conflicts","cached")],
                         [0,100,3,1,10])
        self.assertEqual([d["known"] for d in result["daily"]], [100,0])
        self.assertEqual(usage([request(1,"zero",total=0)])["unknown"],0)
        partial = usage([request(2,"z",total=321)])
        self.assertEqual((partial["known"],partial["partial"],partial["input"]), (321,1,None))

    def test_cumulative_high_water_and_reset(self):
        amounts = (100, 100, 60, 95, 120, 130)
        logs = [cumulative(i,total=v) for i,v in enumerate(amounts)]
        result = usage(reversed(logs))
        self.assertEqual((result["known"],result["snapshots"],result["rollbacks"]), (130,6,2))
        self.assertEqual([d["known"] for d in result["daily"]], [120,10])
        # New stream on reset, same stream name in another agent and another project.
        logs += [cumulative(7,"fresh",total=3),cumulative(8,agent="B",total=5),
                 cumulative(9,project="other",total=7)]
        self.assertEqual(usage(logs)["known"],145)

    def test_total_only_observation_does_not_erase_component_watermark(self):
        rows = [cumulative(0,input=90,output=10,cached=5),
                cumulative(1,total=110),
                cumulative(2,input=89,output=31,cached=5),  # prior input was higher
                cumulative(3,input=100,output=30,cached=4), # prior cache was higher
                cumulative(4,input=110,output=30,cached=9)]
        check = usage(rows)
        self.assertEqual((check["rollbacks"],check["known"]),(2,140))
        self.assertEqual((check["input"],check["output"],check["cached"]),(90,10,5))

    def test_component_rollbacks_and_missing_snapshot(self):
        logs = [cumulative(0,input=60,output=40,cached=10),
                cumulative(1,input=50,output=65,cached=20),
                cumulative(2), cumulative(5,input=70,output=50,cached=18)]
        result = usage(logs)
        self.assertEqual((result["known"],result["input"],result["output"],result["cached"]),
                         (120,70,50,18))
        self.assertEqual((result["rollbacks"],result["unknown_snapshots"],result["unknown"]),
                         (1,1,0))
        self.assertEqual([d["cached"] for d in result["daily"]], [10,8])

    def test_correct_namespace_for_request_agent_and_project(self):
        logs = [request(1,"repeat",total=20),request(1,"repeat",project="b",total=80),
                request(2,"repeat",agent="B",total=20)]
        result = usage(logs)
        self.assertEqual((result["known"],result["requests"],result["duplicates"]), (100,2,1))
        self.assertEqual(len(result["by_project"]),2)
        self.assertEqual(len(result["by_agent"]),3)
        with self.assertRaises(ValueError):
            snapshot(logs)

    def test_invalid_counters_and_event_id_conflict(self):
        for bad in (dict(total=True), dict(input=-1), dict(output=0.1),
                    dict(input=99,cached=100), dict(total=10,input=9,output=2),
                    dict(total=10,output=9,cached=2)):
            with self.subTest(**bad), self.assertRaises(ValueError):
                usage([request(0,"r",**bad)])
        with self.assertRaises(ValueError):
            usage([request(1,"r",total=1),request(1,"r",total=2)])
        with self.assertRaises(ValueError):
            snapshot([], "2026-01-01T00:00:00")

    def test_large_shuffled_reference(self):
        # Independent mathematical oracle: each stream contributes its maximum,
        # plus one known amount per request; duplicate observation order is random.
        rng = random.Random(101)
        rows = []
        for i in range(1000):
            rows.append(request(i,str(i),total=i))
            rows.append(request(1000+i,str(i),total=i))
            rows.append(cumulative(2000+i, str(i%10), total=rng.randrange(10**6)))
        expected = sum(range(1000)) + sum(
            max(r["total"] for r in rows if r.get("stream_id")==str(stream))
            for stream in range(10))
        rng.shuffle(rows)
        stats = usage(rows)
        self.assertEqual((stats["known"],stats["duplicates"]),(expected,1000))
        self.assertEqual(sum(v["known"] for v in stats["daily"]),expected)


def job(n, status, key="t", **kw):
    return event(n,"task",task=key,status=status,**kw)


def publish(n, v="v1", **kw):
    return event(n,"artifact",artifact="code",task="t",path="toy/track.py",version=v,**kw)


def review(n, v="v1", agent="B", result="pass"):
    return event(n,"review",agent,artifact="code",version=v,result=result)


class Replay(unittest.TestCase):
    def test_no_events_or_registration_only(self):
        self.assertEqual(snapshot([])["progress"]["percent"], 0)
        row = event(1,"agent",name="阿栗",role="测试")
        agent = snapshot([row])["agents"][0]
        self.assertEqual((agent["status"],agent["last_active"],agent["elapsed_ms"]),
                         ("idle",None,0))
        self.assertEqual(snapshot([row], tick(0))["agents"], [])

    def test_out_of_order_prefix_no_future_name_or_credit(self):
        logs = [job(1,"running"),publish(2),review(3),job(4,"completed"),
                event(5,"agent",name="晚登记",role="程序员"),request(6,"r",total=99)]
        self.assertEqual(snapshot(logs),snapshot(reversed(logs)))
        for n in range(len(logs)+1):
            self.assertEqual(snapshot(reversed(logs),tick(n)),snapshot(logs[:n],tick(n)))
        t = snapshot(logs,tick(3))
        self.assertEqual(t["agents"][0]["name"],"A")
        self.assertEqual((t["progress"]["verified"],t["tokens"]["known"]),(0,0))
        self.assertEqual(snapshot(logs)["progress"]["verified"],1)
        json.dumps(t, ensure_ascii=False, allow_nan=False)

    def test_overlap_waiting_and_handoff(self):
        logs = [job(0,"running"),job(1,"running","parallel"),
                job(3,"completed","parallel"),event(4,"status",task="t",status="waiting"),
                event(7,"handoff",task="t",to="B"),job(8,"running",agent="B"),
                job(10,"completed",agent="B")]
        snap = snapshot(logs)
        agents = by(snap["agents"])
        self.assertEqual(agents["A"]["elapsed_ms"],4000)
        self.assertEqual(agents["B"]["elapsed_ms"],2000)
        self.assertEqual(by(snap["tasks"])["t"]["elapsed_ms"],6000)
        self.assertEqual((snap["progress"]["completed"],snap["progress"]["verified"]), (2,0))
        self.assertEqual(by(snapshot(logs,tick(7))["agents"])["B"]["status"],"pending")
        self.assertEqual(by(snapshot(logs,tick(2))["agents"])["A"]["elapsed_ms"],2000)

    def test_last_completed_is_chronological(self):
        jobs = [job(1,"running","slow",title="较早分配"),
                job(2,"running","fast",title="后分配"),
                job(3,"completed","fast"), job(4,"completed","slow")]
        self.assertEqual(snapshot(jobs)["agents"][0]["completed"],["后分配","较早分配"])

    def test_same_millisecond_requires_insertion_order(self):
        pub = publish(1)
        check = dict(review(2),ts=tick(1))
        self.assertTrue(snapshot([pub,check])["artifacts"][0]["approved"])
        self.assertFalse(snapshot([check,pub])["artifacts"][0]["approved"])

    def test_self_check_mutation_reused_version_and_reapproval(self):
        logs = [job(0,"completed"),publish(1),review(2,agent="A"),review(3),
                event(4,"fix",artifact="code",version="v1",text="同版本修正"),review(5),
                publish(6,"v2"),review(7,"v1"),publish(8,"v1"),review(9,"v1")]
        expected = [0,0,0,1,0,1,0,0,0,1]
        for i,value in enumerate(expected):
            self.assertEqual(snapshot(logs,tick(i))["progress"]["verified"],value)
        out = snapshot(logs)
        self.assertFalse(out["reviews"][0]["independent"])
        self.assertEqual(sum(r["valid"] for r in out["reviews"]),1)
        self.assertEqual(len(out["artifacts"][0]["fixes"]),1)
        self.assertEqual(len(out["artifacts"][0]["history"]),3)

    def test_fail_retest_and_new_review(self):
        logs = [publish(0),review(1),review(2,result="fail"),review(3),
                event(4,"test","C",artifact="code",version="v1",result="fail"),
                review(5),event(6,"test","C",artifact="code",version="v1",result="pass"),
                review(7)]
        self.assertEqual([snapshot(logs,tick(n))["artifacts"][0]["approved"] for n in range(8)],
                         [False,True,False,True,False,False,False,True])
        self.assertEqual(len(snapshot(logs)["artifacts"][0]["tests"]),2)

    def test_all_outputs_must_be_verified(self):
        logs = [job(0,"completed"),publish(1),review(2),
                dict(publish(3),artifact="other",path="render.py"),job(4,"pending","t2",depends=["t"])]
        partial = snapshot(logs)
        self.assertEqual((partial["progress"]["percent"],partial["progress"]["verified_percent"]),(50,0))
        logs.append(dict(review(5),artifact="other"))
        self.assertEqual(snapshot(logs)["progress"]["verified_percent"],50)

    def test_prior_failure_survives_fix_new_version_and_old_version_retest(self):
        logs = [job(0,"completed"),publish(1),review(2),
                event(3,"test","C",artifact="code",version="v1",result="fail"),
                event(4,"fix","D",artifact="code",version="v2",text="换用新实现"),
                review(5,"v2","D"),review(6,"v2","B"),
                event(7,"test","C",artifact="code",version="v1",result="pass"),
                event(8,"test","C",artifact="code",version="v2",result="pass"),
                review(9,"v2","A"),review(10,"v2","B")]
        before = snapshot(logs,tick(7))
        self.assertEqual([(r["independent"],r["current"],r["valid"]) for r in before["reviews"]],
                         [(True,False,False),(False,True,False),(True,True,False)])
        self.assertTrue(before["artifacts"][0]["retest_needed"])
        self.assertFalse(before["artifacts"][0]["approved"])
        retested = snapshot(logs,tick(9))
        self.assertFalse(retested["artifacts"][0]["retest_needed"])
        self.assertFalse(retested["reviews"][-1]["independent"])  # original author
        self.assertEqual(retested["progress"]["verified"],0)
        self.assertEqual(snapshot(logs)["progress"]["verified"],1)

