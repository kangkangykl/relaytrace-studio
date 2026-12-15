"""The entire browser boundary: loopback, explicit routes, no external clients."""
from __future__ import annotations

import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import urlsplit, parse_qs

from datetime import datetime, timezone
import events
from events.schema import identifier
import metrics
from metrics.freshness import observed_snapshot
import sdk

class RequestError(ValueError):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def encode(body):
    return json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",",":"))


def check_keys(data, names):
    if set(data) != set(names.split()):
        raise RequestError(400, "请求字段有误，请刷新后再试。")


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")


def query(target, allowed=(), required=()):
    try:
        raw = parse_qs(target.query, keep_blank_values=True, strict_parsing=True,
                       max_num_fields=4, errors="strict")
    except (ValueError, UnicodeError):
        raise RequestError(400, "请求参数格式无效。") from None
    if not set(required).issubset(raw) or not set(raw).issubset(allowed) or \
            any(len(v) != 1 or not v[0] for v in raw.values()):
        raise RequestError(400, "请确认参数完整且没有重复。")
    args = {k: v[0] for k,v in raw.items()}
    if "project" in args:
        identifier(args["project"],"project")
    if "at" in args:
        args["at"] = events.timestamp(args["at"])
    if "format" in args and args["format"] not in FORMATS:
        raise RequestError(400,"支持 JSON、JSONL 或 CSV。")
    return args


FORMATS = {"json":"application/json; charset=utf-8", "jsonl":"application/x-ndjson; charset=utf-8",
           "csv":"text/csv; charset=utf-8"}


def state(server, project=None, at=None):
    lab = server.lab
    with server.gate:
        projects = lab.projects()
        if not project:
            project = projects[0]["project"] if projects else None
        records = lab.events(project) if project else []
        if project and not records:
            raise RequestError(404, "找不到该项目，可能已在另一窗口重置，请刷新。")
        now = stamp()
        counted = lab.usage_events(at if at is not None else now)
        receipt = lab.last_receipt(project) if project and at is None else None
        demo = dict(server.demo)
    snap = (observed_snapshot(records, now=now, at=at, last_sync_at=receipt)
            if project else None)
    return dict(project=project, projects=projects, events=records, at=at, now=now,
                sdk=demo, snapshot=snap, usage=metrics.usage(counted))


def ingest(server, items, source):
    if source != "import" and len({r["project"] for r in items}) != 1:
        raise RequestError(400, "一次上报只允许包含一个项目。")
    with server.gate:
        result = server.lab.ingest(items, source, large=source=="import")
        if source == "sdk" and server.demo["project"] in result["projects"]:
            server.first.set()
        return {**result, "project":result["projects"][0]}


def demo_run(server, project):
    error = None
    try:
        sdk.run_demo(server.url.rstrip("/"), project, output_root=server.lab.path.parent)
    except Exception as exc:
        print("SDK 示例中止：",type(exc).__name__,flush=True)
        error = "示例未完成；已接收的事件仍可查看。请确认目录可写、空间和本机服务正常。"
    finally:
        with server.gate:
            server.demo.update(running=False, error=error)
            server.first.set()


def start_demo(server):
    with server.gate:
        if server.demo["running"]:
            raise RequestError(409, "本机示例正在运行，请等本轮完成再试。")
        project = datetime.now().strftime("demo-%Y%m%d-%H%M%S-") + secrets.token_hex(4)
        server.first = threading.Event()
        first = server.first
        server.demo = {"project":project, "running":True, "error":None}
        threading.Thread(target=demo_run, args=(server,project), daemon=True).start()
    # Hold no data locks while the independent SDK posts its first event.
    if not first.wait(8) or not server.lab.events(project):
        raise RequestError(503,"示例尚未成功写入，检查数据库、磁盘空间和本机服务后刷新。")
    return {"project":project}


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
ASSET_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
    ".webp": "image/webp", ".woff2": "font/woff2", ".ico": "image/x-icon"
}
ASSET = re.compile(r"/static/[a-zA-Z0-9_-]+(?:[./][a-zA-Z0-9_-]+)*")
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; base-uri 'none'; object-src 'none'; "
       "form-action 'none'; frame-ancestors 'none'")
MAX_BYTES = events.MAX_BYTES
MAX_FILE = events.MAX_FILE_BYTES


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


def _check_json(value, depth=0):
    if depth > 12 or (type(value) is float and not math.isfinite(value)):
        raise ValueError("out of bounds")
    if isinstance(value, str):
        value.encode("utf-8")
    if isinstance(value, dict):
        for k, v in value.items():
            k.encode("utf-8")
            _check_json(v, depth+1)
    if isinstance(value, list):
        for v in value:
            _check_json(v, depth+1)


class Server(ThreadingHTTPServer):
    # No hostname resolution: never consult DNS when launching this local app.
    server_bind = TCPServer.server_bind
    request_queue_size = 32
    allow_reuse_address = os.name != "nt"

    def __init__(self, lab, port: int):
        self.lab = lab
        self.gate = threading.RLock()
        self.demo = {"project":None,"running":False,"error":None}
        self.instance = secrets.token_hex(12)
        self.secret = secrets.token_hex(32)
        super().__init__(("127.0.0.1", port), Handler)
        self.port = self.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/"

    def get_request(self):
        sock, remote = super().get_request()
        sock.settimeout(8)
        return sock, remote


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version = "AgentScope/1"
    sys_version = ""

    def log_message(self, *args):
        # Do not log task inputs, paths or local control credentials.
        pass

    def respond(self, body, mime=None, status=200, filename=None):
        if mime is None:
            mime = "application/json; charset=utf-8"
            body = encode(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Connection", "close")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def read_body(self, upload=False, log=False):
        if not upload and self.headers.get_content_type() != "application/json":
            raise RequestError(415, "请以 JSON 格式提交。")
        if self.headers.get("X-Lab") != "AgentScope":
            raise RequestError(403, "仅允许AgentScope 工作台内的操作。")
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
            raise RequestError(400, "请求长度无效。")
        raw_length = self.headers["Content-Length"]
        if not re.fullmatch(r"[0-9]{1,9}", raw_length):
            raise RequestError(400, "请求长度无效。")
        count = int(raw_length)
        if upload and count > MAX_FILE:
            raise RequestError(413,"单份日志不得超过 32 MiB。")
        if not upload and count > MAX_BYTES:
            raise RequestError(413, "事件总量超过 8 MiB，请拆分。")
        try:
            raw = self.rfile.read(count)
            if len(raw) != count:
                raise ValueError("truncated")
            if upload or log:
                return raw
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
            if type(data) is not dict:
                raise ValueError("dict required")
            _check_json(data)
            return data
        except TimeoutError as exc:
            raise RequestError(408, "请求等待超时，请重试。") from exc
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise RequestError(400, "输入不是合法 JSON 对象，请检查参数格式和数值。") from exc

    def dispatch(self):
        host = self.headers.get("Host")
        allowed_hosts = {f"127.0.0.1:{self.server.port}", f"localhost:{self.server.port}"}
        if self.server.port == 80:
            allowed_hosts.update({"127.0.0.1", "localhost"})
        if len(self.headers.get_all("Host", [])) != 1 or host not in allowed_hosts:
            raise RequestError(403, "仅提供本机访问。")
        origin = self.headers.get("Origin")
        if (origin is not None and origin != "http://" + host) or \
                self.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin"):
            raise RequestError(403, "请在本机AgentScope 工作台内完成此操作。")
        try:
            target = urlsplit(self.path)
        except ValueError as exc:
            raise RequestError(400, "地址格式无效。") from exc
        if target.netloc or target.scheme or not target.path.startswith("/"):
            raise RequestError(400, "地址格式无效。")
        path = target.path
        lab = self.server.lab
        if self.command in ("GET", "HEAD"):
            if path == "/":
                path = "/static/index.html"
            if path == "/favicon.ico" and not (STATIC / "favicon.ico").is_file():
                return self.respond(b"", "image/x-icon", 204)
            if path == "/favicon.ico":
                path = "/static/favicon.ico"
            if ASSET.fullmatch(path):
                candidate = (STATIC / path[8:]).resolve()
                mime = ASSET_TYPES.get(candidate.suffix)
                if mime and candidate.is_relative_to(STATIC) and candidate.is_file():
                    return self.respond(candidate.read_bytes(), mime)
            if path == "/api/health":
                return self.respond({"app": "AgentScope", "instance": self.server.instance, "ok": True})
            if path == "/api/state":
                return self.respond(state(self.server, **query(target, ("project","at"))))
            if path == "/api/export":
                args = query(target, ("project","format"), ("project","format"))
                items = lab.events(args["project"])
                if not items:
                    raise RequestError(404, "尚无可导出的事件。")
                ext = args["format"]
                return self.respond(events.export(items, ext), FORMATS[ext],
                                    filename="AgentScope-events." + ext)
        elif self.command == "POST":
            if path == "/api/import":
                args = query(target, ("format",), ("format",))
                items = events.parse(self.read_body(upload=True), "events."+args["format"], large=True)
                return self.respond(ingest(self.server, items, "import"))
            query(target)
            if path in ("/api/manual", "/api/events"):
                items = events.parse(self.read_body(log=True), "events.json")
                return self.respond(ingest(self.server, items, "sdk" if path == "/api/events" else "manual"))
            body = self.read_body()
            check_keys(body, "")
            if path == "/api/sample":
                raw = (ROOT/"samples"/"racing-lab.jsonl").read_bytes()
                return self.respond(ingest(self.server, events.parse(raw, "sample.jsonl"), "sample"))
            if path == "/api/reset-sample":
                with self.server.gate:
                    removed = lab.remove_sample()
                return self.respond({"project":None,"removed":removed})
            if path == "/api/demo":
                return self.respond(start_demo(self.server))
            if path == "/api/shutdown":
                secret = self.headers.get("X-Control", "")
                if not secret.isascii() or not hmac.compare_digest(secret, self.server.secret):
                    raise RequestError(403, "请用本项目的停止服务脚本。")
                self.respond({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
        else:
            raise RequestError(405, "不支持该方法。")
        raise RequestError(404, "未找到页面或记录。")

    def handle_app(self):
        try:
            try:
                self.dispatch()
            except ValueError as exc:
                self.respond({"error": str(exc)}, status=getattr(exc, "status",400))
            except sqlite3.Error:
                self.respond({"error": "无法访问事件库，请检查磁盘空间和项目目录写入权限。"}, status=503)
            except (ConnectionError, TimeoutError):
                return
            except Exception as exc:
                print("本机服务异常：", type(exc).__name__, flush=True)
                self.respond({"error": "请求未完成，请检查事件库和输入后重试。"}, status=500)
        except (ConnectionError, TimeoutError):
            pass

    do_GET = do_HEAD = do_POST = do_OPTIONS = do_PUT = do_DELETE = do_PATCH = handle_app
