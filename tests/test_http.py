"""Integration tests use the same script as 一键启动.bat and disposable private data."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import http.client
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

COMMAND = [sys.executable, "-I", "-B", "-S", "-X", "utf8", str(ROOT / "app.py")]


class Entry:
    def __init__(self, db):
        self.args = COMMAND + ["--no-browser", "--port", "0", "--db", str(db)]
        self.process = subprocess.Popen(self.args, cwd=ROOT, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        while line := self.process.stdout.readline():
            if match := re.search(r"http://127\.0\.0\.1:(\d+)/", line):
                self.port = int(match.group(1))
                return
        raise AssertionError("未获取本机地址")

    def close(self):
        try:
            subprocess.run(self.args + ["--stop"], capture_output=True, check=True, timeout=75)
            self.process.wait(5)
        finally:
            if self.process.poll() is None:
                self.process.terminate()
                self.process.wait(5)
            self.process.stdout.close()

    def req(self, path, obj=None, *, extra=None):
        headers = {"Content-Type": "application/json", "X-Lab": "AgentScope"}
        headers.update(extra or {})
        if obj is not None and not isinstance(obj, bytes):
            obj = json.dumps(obj, ensure_ascii=False).encode()
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=75)) as conn:
            conn.request("GET" if obj is None else "POST", path, body=obj, headers=headers)
            reply = conn.getresponse()
            return reply.status, reply.headers, reply.read()


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix="协作 真实入口 ")
        cls.dir=Path(cls.temp.name)
        cls.app=Entry(cls.dir/"协作 用户1.sqlite3")

    @classmethod
    def tearDownClass(cls):
        cls.app.close()
        cls.temp.cleanup()

    def call(self, path, data=None, status=200, **kwargs):
        code, _, raw=self.app.req("/api/"+path,data,**kwargs)
        self.assertEqual(code,status,raw[:160])
        return json.loads(raw)

    def test_01_entry(self):
        s=self.call("state")
        self.assertIsNone(s["snapshot"])
        self.assertEqual(s["projects"],[])
        self.assertFalse(s["sdk"]["running"])
        self.assertEqual(self.call("health")["app"],"AgentScope")
        code,head,body=self.app.req("/")
        self.assertEqual(code,200)
        self.assertIn("connect-src 'self'", head["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin",head)
        for asset in re.findall('(?:href|src)="(/static/[^"]+)"',body.decode()):
            self.assertEqual(self.app.req(asset)[0],200,asset)

    def test_02_settings(self):
        self.call("shutdown",{},403)
        self.call("sample",{},403,extra={"Origin":"null"})
        self.call("sample",{},403,extra={"X-Lab":""})
        self.call("sample",{},415,extra={"Content-Type":"text/plain"})
        self.call("sample",{"typo":True},400)
        self.call("state?at=2026-04-05",status=400)
        self.call("state?at=&at=",status=400)
        self.assertEqual(self.call("state")["events"],[])

    def test_03_replay_vs_global(self):
        self.assertEqual(self.call("sample",{})["inserted"],66)
        self.assertEqual(self.call("sample",{})["duplicates"],66)
        live=self.call("state?project=racing-lab")
        self.assertEqual(live["usage"]["known"],0)
        self.assertEqual(live["snapshot"]["tokens"]["known"],350)
        at=quote("2026-08-18T23:59:59.999+08:00")
        prior=self.call("state?project=racing-lab&at="+at)
        self.assertEqual(prior["events"],live["events"])  # full scrub rail
        self.assertEqual(prior["snapshot"]["tokens"]["known"],100)
        self.assertLess(prior["snapshot"]["event_count"],66)
        self.assertEqual(self.call("state")["events"],live["events"])

    def row(self,p="direct",n=0):
        return dict(id="e"+str(n),project=p,agent="node",ts="2026-05-11T00:00:%02dZ"%n,
                    kind="usage",mode="request",request_id="r"+str(n),total=100+n)

    def test_04_atomic(self):
        self.call("events",[self.row(),self.row("other")],400)
        self.call("manual",self.row("racing-lab"),409)
        self.call("state?project=direct",status=404)
        self.call("events",dict(self.row(),source="sample"),400)
        self.call("import?format=csv",b"not,a,log",400)
        self.call("events",self.row())
        self.call("import?format=json",[self.row("other"),dict(self.row(),total=33)],409)
        self.call("state?project=other",status=404)

    def test_05_cross_project(self):
        self.call("import?format=json",[self.row("alpha",1),self.row("beta",1),self.row("beta",2)])
        now=self.call("state?project=alpha")
        before=self.call("state?project=alpha&at=2026-05-11T00:00:01Z")
        self.assertEqual(now["snapshot"]["tokens"]["known"],101)
        self.assertEqual(now["usage"]["known"]-before["usage"]["known"],102)
        self.assertEqual({r["project"] for r in now["usage"]["by_project"]},
                         {"direct","alpha","beta"})
        self.assertEqual(before["usage"]["known"],302)
        self.assertEqual(self.call("reset-sample",{})["removed"],66)
        self.assertEqual(self.call("state")["usage"],now["usage"])

    def test_06_format_roundtrip(self):
        self.call("manual",dict(self.row("round"),text="逗号, 换行\n第二行"))
        for ext in ("json","jsonl","csv"):
            code,h,b=self.app.req("/api/export?project=round&format="+ext)
            self.assertEqual(code,200)
            self.assertIn("attachment;",h["Content-Disposition"])
            resp=self.call("import?format="+ext,b)
            self.assertEqual((resp["inserted"],resp["duplicates"]),(0,1))
        self.assertEqual(self.call("state?project=round")["events"][0]["source"],"manual")

    def test_07_simultaneous(self):
        def attempt(i):
            return self.call("events", self.row("parallel",i//4))["inserted"]
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(attempt,range(48))),12)
        s=self.call("state?project=parallel")
        self.assertEqual(len(s["events"]),12)
        self.assertEqual(s["snapshot"]["tokens"]["known"],sum(range(100,112)))

    def test_08_file_identifier_is_only_text(self):
        key=self.dir/"原文不读取.txt"
        key.write_text("不会出现在响应里的内容",encoding="utf8")
        item=dict(id="only-path",project="reference",agent="a",ts="2026-05-11T00:00:11Z",
                  kind="artifact",artifact="guide",version="1",path=str(key))
        self.call("manual",item)
        s=self.call("state?project=reference")
        self.assertEqual(s["snapshot"]["artifacts"][0]["path"],str(key))
        self.assertNotIn(key.read_text(encoding="utf8"),str(s))

if __name__=="__main__":
    unittest.main()

