"""Offline SDK tests with a temporary loopback receiver and a real event store."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from event_store import Store
from metrics import snapshot
from sdk import StudioClient, StudioError, run_demo
from sdk.demo import _check_files


class SDKExercise(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory(prefix="协作示例 04 ")
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.store = Store(self.root / "隔离测试.sqlite3")
        store = self.store

        class LocalReceiver(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                if (self.path != "/api/events"
                        or self.headers.get("X-Lab") != "AgentScope"):
                    self.send_error(400)
                    return
                batch = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not isinstance(batch, list):
                    batch = [batch]
                if batch[0]["kind"] == "redirection":
                    self.send_response(307)
                    self.send_header("Location", "/not-followed")
                    self.end_headers()
                    return
                try:
                    state = store.ingest(batch, "sdk")
                except ValueError:
                    self.send_error(409)
                    return
                project = state["projects"][0]
                data = {"project":project,"inserted":state["inserted"],"duplicates":state["duplicates"],
                        "projects":[project]}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

        server = HTTPServer(("127.0.0.1", 0), LocalReceiver)
        self.addCleanup(server.server_close)
        self.url = f"http://127.0.0.1:{server.server_port}"
        t = Thread(target=lambda: server.serve_forever(poll_interval=.02), daemon=True)
        t.start()
        self.addCleanup(t.join, 2)
        self.addCleanup(server.shutdown)

    def test_loopback_only(self):
        for bad in ("http://localhost:8020", self.url+"/path", self.url+"?extra=1",
                    "http://127.0.0.1:0", "http://127.0.0.1:65536", "https://example.invalid"):
            with self.assertRaises(ValueError):
                StudioClient(bad,"example")
        client = StudioClient(self.url, "example")
        with self.assertRaises(StudioError):
            client.emit("lead", "redirection")
        with self.assertRaises(ValueError):
            client.send({"project":"other","kind":"note"})
        with self.assertRaises(ValueError):
            run_demo(self.url, "../bad", self.root, delay=0)

    def test_retry_same_event(self):
        client = StudioClient(self.url+"/", "demo-retry")
        row = client.event("worker", "activity", text="测试首条")
        duplicate = client.event("worker", "activity", text="测试第二条")
        self.assertEqual(client.send([row,duplicate])["inserted"], 2)
        self.assertEqual(client.send(duplicate)["duplicates"], 1)
        with self.assertRaises(StudioError):
            client.send({**row,"text":"不得覆盖旧记录"})
        self.assertEqual(len(self.store.events("demo-retry")), 2)

    def test_files_and_projection(self):
        project = "demo-local"
        result = run_demo(self.url, project, self.root, delay=0)
        history = self.store.events(project)
        snap = snapshot(history)
        self.assertEqual(result["events"], len(history))
        self.assertEqual({e["source"] for e in history},{"sdk"})
        self.assertFalse(any(e["kind"]=="usage" for e in history))
        self.assertEqual(len(snap["agents"]),6)
        self.assertEqual(snap["progress"]["completed"],6)
        self.assertEqual(snap["progress"]["verified"],6)
        self.assertEqual(len(snap["reviews"]),6)
        self.assertTrue(all(r["valid"] and r["independent"] for r in snap["reviews"]))
        output = self.root / project
        self.assertTrue(all(_check_files(output).values()))
        report = self.root / result["report"]
        text = report.read_text(encoding="utf-8")
        self.assertIn("10/12，即 83.33%",text)
        with self.assertRaises(FileExistsError):
            run_demo(self.url, project, self.root, delay=0)
        self.assertEqual(report.read_text(encoding="utf-8"),text)
        report.write_text(text.replace("83.33%", "3%"), encoding="utf-8")
        self.assertFalse(_check_files(output)["editor"])


if __name__ == "__main__":
    unittest.main()
