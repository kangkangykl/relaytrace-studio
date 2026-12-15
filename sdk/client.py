"""Minimal synchronous client. Only the local AgentScope Studio listener is supported."""
from __future__ import annotations

from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
import re
from threading import RLock
from uuid import uuid4


class StudioError(RuntimeError):
    """Failure message deliberately omits submitted data and transport payloads."""


class StudioClient:
    """Send explicit event dictionaries; no credentials, file monitoring, or auto-discovery.

    Use send(the_same_event) for a retry: the ID and timestamp must stay the same.
    emit() creates a new event and can be used for normal one-shot activity messages.
    """

    def __init__(self, base_url: str, project: str):
        match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/?", base_url or "")
        if not match or int(match[1]) > 65535:
            raise ValueError("仅支持 http://127.0.0.1:实际端口，不允许远程地址或子路径。")
        if not isinstance(project, str) or not re.fullmatch(r"[a-zA-Z0-9_-][A-Za-z0-9_.-]{0,95}", project):
            raise ValueError("请指定有效项目标识。")
        self.port = int(match[1])
        self.project = project
        self._lock = RLock()
        self.sent = 0

    def event(self, agent: str, kind: str, **fields) -> dict:
        if fields.keys() & {"project", "agent", "kind"}:
            raise ValueError("项目和事件头由 SDK 设置。")
        stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return {"project": self.project, "agent": agent, "kind": kind,
                "id": fields.pop("id", uuid4().hex), "ts": fields.pop("ts", stamp), **fields}

    def assignment(self, agent: str, assignee: str, task: str, *, depends=None, title=None, **fields) -> dict:
        """Build an explicit assignment, initially pending; send this exact dict on retry."""
        data = {**fields, "task": task, "to": assignee}
        if depends is not None:
            data["depends"] = list(depends)
        if title is not None:
            data["title"] = title
        return self.event(agent, "assign", **data)

    def handoff(self, owner: str, assignee: str, task: str, **fields) -> dict:
        """Change ownership of the task, not just its reviewer."""
        return self.event(owner, "handoff", task=task, to=assignee, **fields)

    def request_review(self, sender: str, reviewer: str, artifact: str, version: str, *, task=None, **fields) -> dict:
        """Build a review request, with no status, ownership or approval change."""
        data = {**fields, "to": reviewer, "artifact": artifact, "version": version}
        if task is not None:
            data["task"] = task
        return self.event(sender, "review_request", **data)

    def send(self, event: dict | list[dict]) -> dict:
        rows = event if isinstance(event, list) else [event]
        if not rows or len(rows) > 5000 or not all(
                isinstance(row, dict) and row.get("project") == self.project for row in rows):
            raise ValueError("请提供同一项目的 1–5000 条事件。")
        raw = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("单次提交请控制在 8 MiB 以内。")
        with self._lock:
            # Deliberately avoid system proxies, URL joins and redirect-following clients.
            conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
            try:
                conn.request("POST", "/api/events", body=raw, headers={
                    "Content-Type": "application/json", "X-Lab": "AgentScope",
                })
                reply = conn.getresponse()
                if reply.status not in (200, 201):
                    raise StudioError(f"上报被拒绝（HTTP {reply.status}），请核对事件结构和端口。")
                body = json.loads(reply.read(65537))
                if (not isinstance(body, dict) or body.get("project") != self.project
                        or any(type(body.get(key)) is not int or body[key] < 0 for key in ("inserted", "duplicates"))
                        or body["inserted"] + body["duplicates"] != len(rows)):
                    raise StudioError("接入端未返回有效事件回执。")
                self.sent += len(rows)
                return body
            except (OSError, HTTPException, ValueError) as exc:
                raise StudioError("无法确认本机上报结果，请检查 Studio 窗口打印的地址及端口。") from exc
            finally:
                conn.close()

    def emit(self, agent: str, kind: str, **fields) -> dict:
        with self._lock:
            return self.send(self.event(agent, kind, **fields))
