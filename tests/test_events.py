"""Synthetic data only; no real telemetry or files outside a fresh temporary DB."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import csv
import io
import json
import sqlite3

import events
from event_store import Store
from events import EventError
from metrics import snapshot, usage


STAMP = "2026-12-14T00:00:00.113+08:00"
BASE = {"project":"local-fixture","agent":"driver","ts":STAMP}


def event(uid, kind="activity", **fields):
    return {**BASE, "id":uid, "kind":kind, **fields}


def sample_rows():
    return [
        event("register", "agent", name="测试者", role="测试", model="自制模型标签"),
        event("task", "task", task="t2", title="车辆参数", status="running", depends=["t0","t1"]),
        event("asset", "artifact", task="t2", artifact="chassis", path="fixtures/car,body.txt", version="v1"),
        event("test", "test", artifact="chassis", version="v1", result="fail", text='边界值，"小转角"\n未通过。'),
        event("check", "review", artifact="chassis", version="v1", result="fail", text="独立复核", agent="audit"),
        event("fix", "fix", artifact="chassis", task="t2", version="v2", text="重新检查端点"),
        event("request", "usage", mode="request", request_id="r1", input=60, output=40, cached=30, total=100),
        event("unknown", "usage", mode="request", request_id="r2", total=None),
        event("stream", "usage", mode="snapshot", stream_id="s1", total=22),
        event("group", "usage", mode="summary", total=122),
        event("activity", text="离线演练"),
    ]


class Adapters(TestCase):
    def test_all_formats_roundtrip_including_non_ascii_and_multiline(self):
        rows = sample_rows()
        expected = [events.normalize(r) for r in rows]
        for ext in ("json", "jsonl", "csv"):
            with self.subTest(ext=ext):
                content = events.export(rows, ext)
                self.assertEqual(expected,events.parse(content, "演练."+ext.upper()))
        self.assertNotIn("total",expected[7])
        self.assertEqual("2026-12-13T16:00:00.113Z",expected[0]["ts"])

    def test_json_shapes_and_byte_order_mark(self):
        first = sample_rows()[0]
        for shape in (first, [first], {"events":[first]}):
            raw = json.dumps(shape, ensure_ascii=False).encode("utf-8-sig")
            self.assertEqual([events.normalize(first)],events.parse(raw, "input.json"))
        line = json.dumps(first, ensure_ascii=False).encode("utf-8")
        self.assertEqual([events.normalize(first)],events.parse(b"\n  " + line + b"\n\n","input.jsonl"))

    def test_csv_text_is_quoted_and_inert(self):
        forms = ["=示例", "+示例", "-示例", "@示例", "'=示例", " \t=示例", "＝示例", "正常,文本"]
        rows = [event(f"e{i}", text=v) for i,v in enumerate(forms)]
        data = events.export(rows,"csv")
        raw = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"),newline="")))
        self.assertEqual(["'"+s for s in forms[:-1]]+[forms[-1]], [r["text"] for r in raw])
        self.assertEqual(forms,[r["text"] for r in events.parse(data,"input.csv")])

    def test_timestamp_strict_and_canonical(self):
        self.assertEqual("2026-12-13T16:00:00.113Z",events.timestamp(STAMP))
        self.assertEqual("2026-12-13T16:00:00.113Z",events.timestamp("2026-12-13T11:00:00.113123-05:00"))
        for raw in ("2025-02-29T00:00:00Z", "2026-01-01", "2026-01-01T08:00:00",
                    "2026-01-01T00:00:15+10:60", "2026-01-01T00:00:61Z", "9999-12-31T19:00:00Z", 0, None):
            with self.subTest(raw=raw), self.assertRaises(EventError):
                events.timestamp(raw)

    def test_parse_rejects_invalid_or_ambiguous_inputs(self):
        raw = events.export([sample_rows()[0]],"json")
        bad = [("json", b""), ("json",b"[]"), ("xml",raw), ("jsonl", b"\xff\xaa"),
               ("json",b'{"id":"a","id":"b"}'),("json",b'{"id":NaN}'),
               ("json",b'{"events":[],"extra":0}'), ("jsonl",b"[]\n"), ("json",b"true"),
               ("csv",b"id,id,project,agent,kind,ts\nx,x,p,a,activity,t\n"),
               ("csv",b"id,project,agent,kind,ts\nx,p,a,agent\n"),
               ("csv",b"id,project,agent,kind,ts,name,role\nx,p,a,agent,t,a,\"r")]
        for ext, data in bad:
            with self.subTest(ext=ext), self.assertRaises(EventError):
                events.parse(data,"test."+ext)
        with patch.object(events.adapters, "MAX_BYTES", len(raw)-1), self.assertRaises(EventError) as failure:
            events.parse(raw, "test.json")
        self.assertEqual(413,failure.exception.status)

    def test_schema_does_not_echo_private_content(self):
        accepted = event("ok", text="已完成")
        for fields in ({"source":"sdk"}, {"project":"不合法 空格"}, {"id":"x"*97}, {"agent":True},
                       {"text":"\x00"}, {"text":"\ud800"}, {"text":"x"*8001}, {"text":None},
                       {"extra":"private-data"}, {"kind":"unknown"}, {"kind":[]}, {"project":"__proto__"}):
            with self.subTest(keys=list(fields)), self.assertRaises(EventError) as failure:
                events.normalize({**accepted, **fields})
            self.assertNotIn("private-data",str(failure.exception))

    def test_agent_task_review_and_usage_invariants(self):
        for row in (
            event("a","agent", name="x", role="test", parent="driver"),
            event("a","task",task="t",status="running",depends=["t"]),
            event("a","task",task="t",status="running",depends="t0"),
            event("a","task",task="t",status="running",depends=["t0","t0"]),
            event("a","review",artifact="f",result="pass"),
            event("a","test",artifact="f",version="v1",result="unrecognized"),
            event("a","usage",mode="snapshot",total=3),
            event("a","usage",mode="snapshot",request_id="r",stream_id="x",total=3),
            event("a","usage",mode="request",request_id="r",stream_id="x",total=3),
            event("a","usage",mode="request",request_id="r",input=1,cached=2),
            event("a","usage",mode="request",request_id="r",input=1,output=2,total=4),
            event("a","usage",mode="request",request_id="r",total=-1),
            event("a","usage",mode="request",request_id="r",total=2.5),
            event("a","usage",mode="request",request_id="r",total=True),
        ):
            with self.subTest(kind=row["kind"]), self.assertRaises(EventError):
                events.normalize(row)
        report = events.normalize(event("a","usage",mode="request",request_id="r",total=0,cached=None))
        self.assertEqual(0,report["total"])
        self.assertNotIn("cached",report)


class LogTransactions(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="as-test-")
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name)/"示例 工作台"/"private.db"
        self.db = Store(self.file)

    def fetch(self):
        return self.db.events(BASE["project"])

    def test_out_of_order_and_equal_time_replay_stays_stable_after_restart(self):
        later = event("a",text="最后",ts="2026-12-15T05:00:00Z")
        earlier = event("z",text="最前",ts="2026-12-12T03:00:00Z")
        self.db.ingest([later,event("x",text="一")],"sdk")
        self.db.ingest([event("b",text="二"),earlier],"import")
        self.assertEqual(["z","x","b","a"], [e["id"] for e in self.fetch()])
        self.assertEqual(self.fetch(),Store(self.file).events(BASE["project"]))
        self.assertEqual(["import","sdk"],self.db.projects()[0]["sources"])
        self.assertEqual(4,self.db.projects()[0]["count"])

    def test_resubmission_same_id_normalized_time_is_not_a_new_observation(self):
        row = event("one",text="hello")
        result = self.db.ingest([row,row],"sdk")
        self.assertEqual((1,1),(result["inserted"],result["duplicates"]))
        equivalent = dict(row,ts="2026-12-13T16:00:00.113Z")
        self.assertEqual(1,self.db.ingest([equivalent],"manual")["duplicates"])
        self.assertEqual("sdk",self.fetch()[0]["source"])
        for ext in ("json","csv","jsonl"):
            raw = events.export(self.fetch(),ext)
            self.assertNotIn(b"source",raw)
            self.assertEqual(1,self.db.ingest(events.parse(raw,"a."+ext),"import")["duplicates"])
        self.assertEqual(1,len(self.fetch()))

    def test_conflicting_ids_rollback_whole_batch(self):
        original = event("one",text="initial")
        self.db.ingest([original],"manual")
        saved = self.fetch()
        new = event("two",text="other")
        for items in ([new,dict(original,text="differ")], [new,dict(new,text="conflict")],
                      [new,dict(new,ts="invalid")]):
            with self.assertRaises(EventError):
                self.db.ingest(items,"import")
            self.assertEqual(saved,self.fetch())

    def test_sample_and_source_guard_prevent_relabelling(self):
        item = event("one",text="example")
        demo = dict(item,project="racing-lab")
        for rows, via in (([item],"sample"),([demo],"manual"),([demo],"sdk"),([item],"other"),
                          ([dict(item,source="sample")],"sdk")):
            with self.assertRaises(EventError):
                self.db.ingest(rows,via)
        self.assertFalse(self.db.projects())
        self.db.ingest([demo],"sample")
        self.db.ingest([item],"sdk")
        self.assertEqual(1,self.db.remove_sample())
        self.assertEqual(0,self.db.remove_sample())
        self.assertEqual([],self.db.events("racing-lab"))
        self.assertEqual("one",self.fetch()[0]["id"])

    def test_unknown_and_rollup_count_350_exactly_once_across_midnight(self):
        r1 = event("one","usage",mode="request",request_id="r1",input=60,output=40,cached=20,
                   ts="2026-12-13T23:59:59+08:00")
        r2 = event("two","usage",mode="request",request_id="r2",input=200,output=50,cached=0)
        group = event("group","usage",mode="summary",agent="lead",total=350)
        unknown = event("unknown","usage",mode="request",request_id="r3",total=None)
        payload = [r2, group, unknown, r1, dict(r1,id="repeat-call")]
        self.db.ingest(payload,"import")
        self.assertEqual(1,self.db.ingest([r1],"import")["duplicates"])
        info = usage(self.fetch())
        self.assertEqual((350,1,1,1,20),tuple(info[k] for k in ("known","unknown","summaries","duplicates","cached")))
        self.assertEqual([("2026-12-13",100),("2026-12-14",250)],
                         [(r["date"],r["known"]) for r in info["daily"]])

    def test_saved_revision_evidence_replays_without_future_knowledge(self):
        def row(n, kind, **fields):
            return event(f"e{n}",kind,ts=f"2026-12-13T16:00:{n:02d}.000Z",**fields)
        asset = dict(task="body",artifact="body-code",version="v1")
        review = dict(agent="audit",result="pass")
        rows = [row(0,"agent",name="旁听",role="观察",agent="observer"),
                row(1,"task",task="body",status="running",title="车身设计"),
                row(2,"artifact",path="assets/example.txt",**asset),
                row(3,"task",task="body",status="completed"),
                row(4,"review",result="pass",**asset),
                row(5,"review",**review,**asset),
                row(6,"fix",text="调整车身比例",**asset),
                row(7,"test",result="pass",**asset),
                row(8,"review",**review,**asset)]
        self.db.ingest(list(reversed(rows)),"import")
        records = Store(self.file).events(BASE["project"])
        for n in (4,5,6,7,8):
            view = snapshot(records, rows[n]["ts"])
            self.assertEqual(n+1,view["event_count"])
            self.assertEqual(1 if n in (5,8) else 0,view["progress"]["verified"])
            self.assertEqual(n in (5,8), view["artifacts"][0]["approved"])
            idle = next(a for a in view["agents"] if a["id"] == "observer")
            self.assertEqual("idle",idle["status"])
            self.assertIsNone(idle["last_active"])
        self.assertFalse(view["reviews"][0]["independent"])
        self.assertFalse(view["reviews"][1]["current"])
        self.assertTrue(view["reviews"][-1]["valid"])

    def test_global_meter_orders_boundary_excludes_sample_and_omits_text(self):
        first = event("one","usage",mode="request",request_id="r1",total=12,text="仅本项目保留")
        other = dict(first,id="two",project="second",total=22)
        later = dict(other,id="three",request_id="r3",ts="2026-12-13T16:00:00.114Z",total=5)
        self.db.ingest([dict(first,project="racing-lab",total=31)],"sample")
        self.db.ingest([later,first,event("note",text="不是计数")],"sdk")
        self.db.ingest([other],"manual")
        middle = self.db.usage_events(STAMP)
        self.assertEqual([("one","sdk"),("two","manual")],[(e["id"],e["source"]) for e in middle])
        self.assertTrue(all("text" not in x and x["kind"]=="usage" for x in middle))
        self.assertEqual("仅本项目保留",self.fetch()[0]["text"])
        self.assertEqual(34,usage(middle)["known"])
        self.assertEqual(39,usage(self.db.usage_events())["known"])
        self.assertEqual([],self.db.usage_events("2026-12-13T16:00:00.112Z"))
        with self.assertRaises(EventError):
            self.db.usage_events("2026-12-13")

    def test_paths_are_literal_strings_and_never_opened(self):
        row = event("asset","artifact",artifact="demo",path="invented-dir/no-file.txt",version="v1")
        with patch.object(Path,"read_bytes",side_effect=AssertionError),patch.object(Path,"read_text",side_effect=AssertionError):
            self.db.ingest([row],"sdk")
            self.assertEqual(row["path"], self.fetch()[0]["path"])

    def test_project_limits_and_rollback(self):
        item = event("one",text="small")
        self.db.ingest([item],"import")
        for key, value, extra in (("MAX_PROJECT_EVENTS",1,dict(item,id="extra")),
                                  ("MAX_PROJECT_BYTES",50,dict(item,id="extra")),
                                  ("MAX_PROJECTS",1,dict(item,project="other"))):
            with patch("event_store."+key,value), self.assertRaises(EventError) as failure:
                self.db.ingest([extra],"import")
            self.assertEqual(413,failure.exception.status)
            self.assertEqual(1,len(self.fetch()))
            self.assertEqual(1,len(self.db.projects()))
        with self.assertRaises(EventError):
            self.db.ingest([item]*(events.MAX_EVENTS + 1),"import")

    def test_explicit_file_limit_only_not_sdk_and_full_reimport(self):
        rows = [event(f"r{i}",text="校准") for i in range(events.MAX_EVENTS + 1)]
        raw = events.export(rows,"jsonl")
        with self.assertRaises(EventError):
            events.parse(raw,"input.jsonl")
        items = events.parse(raw,"input.jsonl",large=True)
        with self.assertRaises(EventError):
            self.db.ingest(items,"sdk",large=True)
        with self.assertRaises(EventError):
            self.db.ingest(items,"sdk")
        self.assertEqual([],self.fetch())
        self.assertEqual(len(rows),self.db.ingest(items,"import",large=True)["inserted"])
        raw = events.export(self.fetch(),"json")
        parsed = events.parse(raw,"copy.json",large=True)
        self.assertEqual(len(rows),self.db.ingest(parsed,"import",large=True)["duplicates"])
        self.assertEqual(len(rows),len(self.fetch()))

    def test_parallel_retries_are_atomic_and_project_scoped(self):
        row = event("a",text="offline illustration")
        with ThreadPoolExecutor(max_workers=4) as pool:
            result = list(pool.map(lambda _:self.db.ingest([row],"sdk"),range(4)))
        self.assertEqual(1,sum(x["inserted"] for x in result))
        self.assertEqual(3,sum(x["duplicates"] for x in result))
        self.db.ingest([dict(row,project="another")],"sdk")
        self.assertEqual(2,len(self.db.projects()))

    def test_different_application_database_is_left_untouched(self):
        other = self.file.parent/"other.db"
        with closing(sqlite3.connect(other)) as conn:
            conn.execute("CREATE TABLE demo(v TEXT)")
            conn.commit()
        before = other.read_bytes()
        with self.assertRaises(EventError):
            Store(other)
        self.assertEqual(before,other.read_bytes())


if __name__ == "__main__":
    main()
