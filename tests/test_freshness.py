"""Deterministic status-clock tests and a full, isolated kang.py round trip."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import scope_web
from event_store import Store
from test_http import Entry

OLD = "2026-10-23T07:00:00.000Z"
NOW = "2026-12-14T01:00:00.000Z"


def shift(ms, start=NOW):
    value = datetime.fromisoformat(start) + timedelta(milliseconds=ms)
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def task(uid="one", actor="dev", ts=OLD, job="work", status="running"):
    return dict(project="clock", kind="task", id=uid, task=job, agent=actor, ts=ts, status=status)


def row(snap, key, ident):
    return next(v for v in snap[key] if v["id"] == ident)


class Freshness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="scope-clock-")
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "isolated.sqlite"
        self.lab = Store(self.file)
        self.server = scope_web.Server(self.lab, 0)
        self.addCleanup(self.server.server_close)

    def state(self, at=None, now=NOW, key="clock"):
        with mock.patch.object(scope_web, "stamp", return_value=now):
            return scope_web.state(self.server, project=key, at=at)

    def snap(self, at=None, now=NOW):
        return self.state(at, now)["snapshot"]

    def test_old_running_is_not_presence_or_a_live_timer(self):
        self.lab.ingest([task()], "manual")
        before = self.lab.events("clock")
        s = self.snap()
        self.assertEqual(s["freshness"]["as_of"], NOW)
        self.assertEqual(s["freshness"]["window_ms"], 300000)
        self.assertEqual(s["freshness"]["mode"], "live")
        self.assertEqual(s["freshness"]["last_report_at"], OLD)
        for x in (s["agents"][0], s["tasks"][0]):
            self.assertEqual((x["status"], x["display_status"], x["freshness"], x["report_at"]),
                             ("running", "unknown", "stale", OLD))
            self.assertEqual(x["elapsed_ms"], 0)
        self.assertEqual(before, self.lab.events("clock"))

    def test_boundary_replay_and_return_to_wall_clock(self):
        self.lab.ingest([task()], "sdk")
        for ms, view in [(0, "running"), (300000, "running"), (300001, "unknown")]:
            at = shift(ms, OLD)
            replay = self.snap(at)
            self.assertEqual(replay["tasks"][0]["display_status"], view)
            self.assertEqual(replay["freshness"]["mode"], "replay")
            self.assertEqual(replay["freshness"]["as_of"], at)
            self.assertIsNone(replay["freshness"]["last_sync_at"])
            self.assertEqual(self.snap(now=at)["agents"][0]["display_status"], view)
        self.assertFalse(self.snap(shift(-1, OLD))["tasks"])
        self.assertEqual(self.snap()["agents"][0]["display_status"], "unknown")

    def test_unrelated_receipts_never_refresh_an_old_job(self):
        self.lab.ingest([task(),
            dict(project="clock", id="comment", ts=NOW, agent="dev", task="work",
                 kind="note", text="just a note"),
            dict(project="clock", id="meter", ts=NOW, agent="dev", task="work",
                 kind="usage", mode="request", request_id="r1", total=20),
            task("finished", "qa", NOW, "other", "completed")], "sdk")
        s = self.snap()
        a = row(s, "agents", "dev")
        self.assertEqual((a["last_active"], a["report_at"], a["display_status"]),
                         (NOW, OLD, "unknown"))
        self.assertEqual(row(s, "agents", "qa")["display_status"], "completed")
        self.lab.ingest([dict(task("resume", ts=NOW), kind="status")], "sdk")
        self.assertEqual(row(self.snap(), "agents", "dev")["display_status"], "running")
        self.assertEqual(row(self.snap(shift(-1)), "agents", "dev")["display_status"], "unknown")

    def test_reimported_live_looking_rows_are_history_only(self):
        self.lab.ingest([task(ts=NOW)], "import")
        self.assertEqual(self.lab.ingest([task(ts=NOW)], "sdk")["duplicates"], 1)
        s = self.snap()
        self.assertEqual(s["tasks"][0]["freshness"], "history")
        self.assertEqual(s["agents"][0]["display_status"], "unknown")
        self.assertEqual(self.snap(NOW)["agents"][0]["display_status"], "running")
        self.assertEqual(self.snap(shift(300001))["agents"][0]["display_status"], "unknown")

    def test_present_worker_does_not_revive_their_other_task(self):
        self.lab.ingest([task(), task("two", ts=NOW, job="urgent")], "manual")
        s = self.snap()
        self.assertEqual(row(s, "tasks", "work")["display_status"], "unknown")
        self.assertEqual(row(s, "tasks", "urgent")["display_status"], "running")
        self.assertEqual(s["agents"][0]["display_status"], "running")

    def test_clock_skew_and_handoff_do_not_fake_activity(self):
        self.lab.ingest([task(),
            dict(project="clock", id="assign", kind="handoff", task="work",
                 agent="dev", to="qa", ts=shift(-1)),
            task("later", "qa", shift(10))], "sdk")
        s = self.snap()
        self.assertEqual(row(s, "agents", "dev")["display_status"], "idle")
        self.assertEqual(row(s, "agents", "qa")["display_status"], "pending")
        self.assertEqual(s["event_count"], 2)
        self.assertEqual(self.snap(shift(10))["tasks"][0]["display_status"], "running")

    def test_receipt_follows_commit_not_reads_retries_or_rejected_batches(self):
        data = [task(), dict(project="clock", id="meter", ts=OLD, agent="dev", task="work",
                             kind="usage", mode="request", request_id="meter", total=21)]
        self.lab.ingest(data, "sdk")
        s = self.state()
        receipt = s["snapshot"]["freshness"]["last_sync_at"]
        self.assertIsNotNone(receipt)
        self.assertEqual(self.lab.ingest(data, "manual")["duplicates"], 2)
        with self.assertRaises(ValueError):
            self.lab.ingest([task("batch", ts=NOW), task(status="completed")], "sdk")
        self.lab = self.server.lab = Store(self.file)
        s = self.state(now=shift(100000))
        self.assertEqual(s["usage"]["known"], 21)
        self.assertEqual(s["snapshot"]["event_count"], 2)
        self.assertEqual(s["snapshot"]["freshness"]["last_sync_at"], receipt)
        self.assertEqual(s["snapshot"]["freshness"]["last_report_at"], OLD)


    def test_legacy_database_never_invents_a_receipt_on_open_or_retry(self):
        from event_store import APP_ID, VERSION
        from events.schema import encoded

        legacy = Path(self.tmp.name) / "old-v1.sqlite"
        con = sqlite3.connect(legacy)
        try:
            con.execute(f"PRAGMA application_id={APP_ID}")
            con.execute(f"PRAGMA user_version={VERSION}")
            con.execute("""CREATE TABLE events(
              seq INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL,
              eid TEXT NOT NULL, ts TEXT NOT NULL, source TEXT NOT NULL,
              bytes INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(project,eid))""")
            raw = encoded(task())
            con.execute("INSERT INTO events(project,eid,ts,source,bytes,body) VALUES(?,?,?,?,?,?)",
                        ("clock", "one", OLD, "manual", len(raw.encode()), raw))
            con.commit()
        finally:
            con.close()
        self.lab = self.server.lab = Store(legacy)
        self.assertIsNone(self.snap()["freshness"]["last_sync_at"])
        self.assertEqual(self.lab.ingest([task()], "sdk")["duplicates"], 1)
        self.assertIsNone(self.snap()["freshness"]["last_sync_at"])
        self.lab.ingest([task("genuine", ts=NOW)], "manual")
        self.assertIsNotNone(self.snap()["freshness"]["last_sync_at"])
        self.assertEqual(self.lab.events("clock")[0], dict(task(), source="manual"))

    def test_identity_and_model_only_come_from_registration(self):
        self.lab.ingest([dict(project="clock", id="member", kind="agent", agent="dev",
                              name="开发", role="开发", model="fixture", ts=OLD),
                         dict(project="clock", id="note", kind="note", agent="qa",
                              text="model=not-evidence", ts=NOW)], "manual")
        s = self.snap()
        self.assertIsNone(s["freshness"]["last_report_at"])
        self.assertEqual(row(s, "agents", "dev")["model"], "fixture")
        self.assertEqual(row(s, "agents", "qa")["model"], "")
        for a in s["agents"]:
            self.assertEqual((a["freshness"], a["display_status"], a["report_at"]),
                             ("none", "idle", None))

    def test_latest_effective_status_and_fresh_parallel_task(self):
        self.lab.ingest([task("fresh", ts=shift(-99), job="live")], "manual")
        self.lab.ingest([task("imported", ts=NOW, job="file")], "import")
        s = self.snap()
        a = s["agents"][0]
        self.assertEqual((a["current_task_id"], a["display_task_id"], a["report_source"]),
                         ("file", "live", "manual"))
        self.assertEqual((a["display_status"], a["freshness"]), ("running", "fresh"))
        self.lab.ingest([task("changed", ts=NOW, job="file", status="completed")], "sdk")
        # Equal timestamp: later committed status has priority. Earlier data
        # arriving afterwards cannot reactivate the job or change its receipt.
        self.lab.ingest([task("older", ts=OLD, job="file")], "manual")
        t = row(self.snap(), "tasks", "file")
        self.assertEqual((t["status"], t["report_at"], t["report_source"]),
                         ("completed", NOW, "sdk"))

    def test_receipt_provenance_is_project_specific_and_not_observation_time(self):
        with mock.patch("event_store.datetime") as clock:
            clock.now.return_value = datetime.fromisoformat(shift(-61000))
            self.lab.ingest([task()], "manual")
            clock.now.return_value = datetime.fromisoformat(shift(-9000))
            self.lab.ingest([task(), dict(task(), project="another")], "manual")
            self.lab.ingest([task("import", ts=NOW, job="aside")], "import")
        self.assertEqual(self.snap()["freshness"]["last_sync_at"], shift(-61000))
        self.assertEqual(self.state(key="another")["snapshot"]["freshness"]["last_sync_at"], shift(-9000))
        self.assertEqual(row(self.snap(), "tasks", "work")["report_at"], OLD)


class LiveEntry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="scope-roundtrip-")
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "fixture.sqlite"
        self.app = Entry(self.file)
        self.addCleanup(self.app.close)

    def call(self, path, payload=None):
        code, _, raw = self.app.req("/api/" + path, payload)
        self.assertEqual(code, 200, raw[:140])
        return json.loads(raw)

    def test_real_http_and_sdk_round_trip_and_replay(self):
        from sdk import Client
        client = Client(f"http://127.0.0.1:{self.app.port}", "clock")
        self.assertEqual(client.send(task())["inserted"], 1)
        before = self.call("state?project=clock")
        self.assertEqual(before["snapshot"]["agents"][0]["display_status"], "unknown")
        self.assertEqual(before["snapshot"]["freshness"]["last_report_at"], OLD)
        self.assertIsNotNone(before["snapshot"]["freshness"]["last_sync_at"])
        update = client.event("dev", "status", id="new", task="work", status="running")
        self.assertEqual(client.send(update)["inserted"], 1)
        after = self.call("state?project=clock")["snapshot"]
        self.assertEqual((after["agents"][0]["display_status"], after["tasks"][0]["report_at"]),
                         ("running", update["ts"]))
        self.assertEqual(client.send(update)["duplicates"], 1)
        self.assertEqual(after["freshness"]["last_sync_at"],
                         self.call("state?project=clock")["snapshot"]["freshness"]["last_sync_at"])
        past = self.call("state?project=clock&at="+quote(shift(300001, OLD)))["snapshot"]
        self.assertEqual((past["tasks"][0]["display_status"], past["tasks"][0]["report_at"]),
                         ("unknown", OLD))
        self.assertIsNone(past["freshness"]["last_sync_at"])
        self.assertEqual(after["tokens"]["requests"], 0)
        self.assertFalse(any("received_at" in r for r in self.call("export?project=clock&format=json")))
        self.call("sample", {})
        sample = self.call("state?project=racing-lab")["snapshot"]
        self.assertEqual(sample["tokens"]["known"], 350)
        self.assertIsNone(sample["freshness"]["last_sync_at"])
        self.assertTrue(all(t["freshness"] == "history" for t in sample["tasks"]))

    @unittest.skipUnless((ROOT / "kang.py").is_file(), "Windows 本地桥接脚本 kang.py 不在源包内，部署前须在隔离库复验")
    def test_real_kang_offline_sync_duplicate_and_resume(self):
        # The installed bridge's actual entry point. Every call must identify
        # the private test database (and therefore a separate private journal).
        def kang(*args):
            cmd = [sys.executable, "-IBS", "-X", "utf8", str(ROOT / "kang.py"),
                   "freshness-fixture", *args, "--db", str(self.file)]
            p = subprocess.run(cmd, cwd=self.tmp.name, capture_output=True, text=True,
                               encoding="utf-8", timeout=45)
            self.assertEqual(p.returncode, 0, p.stderr)
        path = "state?project=kz-freshness-fixture"
        kang("old", "build", "fix", "running", "历史记录", "--at", OLD, "--offline")
        self.assertEqual(self.app.req("/api/"+path)[0], 404)
        kang("--sync")
        old = self.call(path)["snapshot"]
        self.assertEqual((old["agents"][0]["status"], old["agents"][0]["display_status"]),
                         ("running", "unknown"))
        self.assertEqual(old["freshness"]["last_report_at"], OLD)
        kang("--sync")
        again = self.call(path)["snapshot"]
        self.assertEqual(old["freshness"]["last_sync_at"], again["freshness"]["last_sync_at"])
        self.assertEqual(old["event_count"], again["event_count"])
        kang("next", "build", "fix", "running", "已恢复数据接收")
        latest = self.call(path)["snapshot"]
        self.assertEqual(latest["agents"][0]["display_status"], "running")
        self.assertEqual(latest["event_count"], old["event_count"]+1)
        self.assertEqual(latest["tokens"]["requests"], 0)
        self.assertIsNone(self.call(path+"&at="+quote(OLD))["snapshot"]["freshness"]["last_sync_at"])


if __name__ == "__main__":
    unittest.main()

