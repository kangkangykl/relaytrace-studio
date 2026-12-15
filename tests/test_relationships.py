"""Independent, private-data-free relationship workflow regression."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlencode

from events import EventError, normalize, export, parse
from metrics import snapshot
from metrics.freshness import observed_snapshot
from sdk import Client
from test_http import Entry, ROOT


def moment(n):
    return f"2025-01-01T00:00:{n:02d}.000Z"


def row(n, agent, kind, **fields):
    return normalize(dict(id=f"e-{n}", project="weave", ts=moment(n), agent=agent, kind=kind, **fields))


def example():
    return [
        row(0,"lead","agent",name="Lead",role="Coordination"),
        row(1,"a","agent",name="A",role="Build",parent="lead"),
        row(2,"b","agent",name="B",role="Review",parent="lead"),
        row(3,"c","agent",name="C",role="Build",parent="lead"),
        row(4,"lead","assign",task="build",to="a",title="Wire the board"),
        row(5,"lead","assign",task="check",to="b",depends=["build"]),
        row(6,"a","status",task="build",status="running"),
        row(7,"b","status",task="build",status="completed"),  # not the owner
        row(8,"a","review_request",task="build",to="b",artifact="patch",version="v1"),  # no publication yet
        row(9,"a","artifact",task="build",artifact="patch",path="patch",version="v1"),
        row(10,"a","review_request",task="build",to="b",artifact="patch",version="v0"),  # wrong version
        row(11,"a","review_request",task="build",to="unknown",artifact="patch",version="v1"),
        row(12,"a","review_request",task="build",to="b",artifact="patch",version="v1"),
        row(13,"b","review",task="build",artifact="patch",version="v1",result="pass"),
        row(14,"lead","assign",task="build",to="a",title="Wire the board"),  # no phase reset
        row(15,"a","handoff",task="build",to="c"),
        row(16,"a","status",task="build",status="running"),  # old owner cannot reclaim it
        row(17,"c","status",task="build",status="running"),
        row(18,"c","status",task="build",status="completed"),
    ]


class Relationships(unittest.TestCase):
    def test_semantic_prefixes_and_freshness(self):
        logs=example()
        def view(n):
            return {t["id"]:t for t in snapshot(logs,moment(n))["tasks"]}
        self.assertEqual(snapshot(logs,moment(3))["relations"],[])
        self.assertEqual((view(4)["build"]["agent"],view(4)["build"]["status"]),("a","pending"))
        self.assertEqual(view(5)["check"]["depends"],["build"])
        self.assertEqual(view(7)["build"]["report_id"],"e-6")
        self.assertEqual(len(snapshot(logs,moment(11))["relations"]),2)
        self.assertNotIn("unknown",{m["id"] for m in snapshot(logs,moment(11))["agents"]})
        self.assertEqual(snapshot(logs,moment(12))["relations"][-1]["type"],"review_request")
        self.assertEqual((view(14)["build"]["agent"],view(14)["build"]["status"]),("a","running"))
        self.assertEqual((view(16)["build"]["agent"],view(16)["build"]["status"]),("c","pending"))
        self.assertEqual(view(18)["build"]["status"],"completed")
        x=observed_snapshot(logs,now=moment(14))["tasks"][0]
        self.assertEqual((x["status"],x["report_at"]),("running",moment(6)))
        self.assertEqual(snapshot(logs)["reviews"][0]["independent"],True)

    def test_review_preconditions_and_non_existent_dispatch_target(self):
        logs=example()
        with self.assertRaises(EventError):
            row(21,"lead","assign",task="new",to="lead")
        with self.assertRaises(EventError):
            row(22,"lead","review_request",to="lead",artifact="patch",version="v1")
        more=[row(21,"x","review_request",to="b",artifact="patch",version="v1")]
        self.assertNotIn("x",{r["id"] for r in snapshot(logs+more)["agents"]})
        teammate=row(22,"lead","assign",task="new",to="future")
        info=snapshot(logs+more+[teammate])
        self.assertEqual(info["relations"][-1]["receiver"],"future")
        self.assertEqual(next(t for t in info["tasks"] if t["id"]=="new")["status"],"pending")

    def test_api_export_and_same_id_retry(self):
        with tempfile.TemporaryDirectory(prefix="关系复核 ") as td:
            entry=Entry(Path(td)/"relation.sqlite3")
            try:
                logs=example()
                c=Client(f"http://127.0.0.1:{entry.port}","weave")
                self.assertEqual(c.send(logs)["inserted"],len(logs))
                self.assertEqual(c.send(logs)["duplicates"],len(logs))
                status,_,raw=entry.req("/api/state?"+urlencode({"project":"weave","at":moment(12)}))
                self.assertEqual(status,200)
                parsed=json.loads(raw)
                self.assertEqual([r["type"] for r in parsed["snapshot"]["relations"]],
                                 ["assign","assign","review_request"])
                self.assertEqual(len(parsed["events"]),len(logs))
                status,_,raw=entry.req("/api/export?project=weave&format=csv")
                self.assertEqual(status,200)
                self.assertEqual(parse(raw,"weave.csv",large=True),logs)
                for ext in ("json","jsonl","csv"):
                    self.assertEqual(parse(export(logs,ext),"tmp."+ext,large=True),logs)
            finally:
                entry.close()

    def test_disconnected_journal_keeps_explicit_relationships(self):
        with tempfile.TemporaryDirectory(prefix="登记复核 ") as td:
            db=Path(td)/"kz.sqlite3"
            cmd=[sys.executable,"-I","-B","-X","utf8",str(ROOT/"kang.py"),"sample-journal","--db",str(db)]
            actions=[
                ["lead","lead","lead-notes","note","Coordinator"],
                ["a","a","build","note","Builder","--parent","lead"],
                ["b","b","check","note","Reviewer"],  # intentionally no parent
                ["as1","lead","build","assign","Build","--to","a"],
                ["as2","lead","check","assign","Check","--to","b","--depends","build"],
                ["art","a","build","artifact","Published","--artifact","patch","--version","v1"],
                ["rq","a","build","review-request","Please review","--to","b","--artifact","patch","--version","v1"],
                ["move","a","build","handoff","Transfer","--to","other"],
            ]
            for action in actions:
                p=subprocess.run(cmd+["--offline"]+action,capture_output=True,encoding="utf-8")
                self.assertEqual(p.returncode,0,p.stderr)
            p=subprocess.run(cmd+["--sync"],capture_output=True,encoding="utf-8")
            self.assertEqual(p.returncode,0,p.stderr)
            logs=parse((db.with_name(db.name+".milestones")/"kz-sample-journal.jsonl").read_bytes(),"journal.jsonl")
            view=snapshot(logs)
            self.assertEqual([x["type"] for x in view["relations"]],["assign","assign","review_request","handoff"])
            agents={a["id"]:a for a in view["agents"]}
            self.assertEqual(agents["a"]["parent"],"lead")
            self.assertIsNone(agents["b"]["parent"])


if __name__=="__main__":
    unittest.main()
