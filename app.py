"""Launch, reopen or stop your own local AgentScope instance."""
from __future__ import annotations

import argparse
import contextlib
import errno
import http.client
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import webbrowser
from contextlib import contextmanager
from threading import Timer

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scope_web import Server
from event_store import Store

DEFAULT_DB = ROOT / "runtime" / "agentscope.sqlite3"


def file_for(db, purpose):
    return db.with_name(db.name + "." + purpose)


@contextmanager
def own_database(db):
    """Cross-platform non-blocking process lock. Released automatically on crash."""
    db.parent.mkdir(parents=True, exist_ok=True)
    with file_for(db, "lock").open("a+b") as fh:
        if fh.tell() == 0:
            fh.write(b"0")
            fh.flush()
        fh.seek(0)
        acquired = False
        if sys.platform == "win32":
            import msvcrt
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                acquired = True
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
        else:
            import fcntl
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except BlockingIOError:
                pass
        yield acquired


def local_request(port, secret=None):
    # Do not use proxy settings or follow redirects; the host is never configurable.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        if secret is None:
            conn.request("GET", "/api/health")
        else:
            conn.request("POST", "/api/shutdown", b"{}", {
                "X-Control": secret, "X-Lab": "AgentScope", "Content-Type": "application/json"
            })
        response = conn.getresponse()
        if response.status != 200:
            return {}
        data = json.loads(response.read(4096))
        return data if isinstance(data, dict) else {}
    finally:
        conn.close()


def active(db):
    try:
        record = json.loads(file_for(db, "service.json").read_text(encoding="utf-8"))
        if not (type(record["port"]) is int and 1 <= record["port"] <= 65535
                and len(record["secret"]) == 64 and len(record["instance"]) == 24):
            return None
        info = local_request(record["port"])
        if info.get("app") == "AgentScope" and info.get("instance") == record["instance"]:
            return record
    except (KeyError, ValueError, TypeError, http.client.HTTPException, OSError):
        pass
    return None


def open_page(url):
    try:
        if sys.platform == "win32":
            os.startfile(url)
        elif not webbrowser.open_new_tab(url):
            raise OSError
    except (OSError, webbrowser.Error):
        print("浏览器未自动打开，请复制上方本机地址。", flush=True)


def announce(port, no_browser, existing=False):
    url = f"http://127.0.0.1:{port}/"
    action = "已在运行" if existing else "已就绪"
    print(f"\nRelayTrace Studio · 多智能体协作工作台 {action}\n{url}\n", flush=True)
    if not no_browser:
        timer = Timer(.25, open_page, (url,))
        timer.daemon = not existing
        timer.start()


def start(db, port, no_browser):
    with own_database(db) as acquired:
        if not acquired:
            for _ in range(25):
                if info := active(db):
                    announce(info["port"], no_browser, existing=True)
                    return 0
                time.sleep(.08)
            raise RuntimeError("该事件库已被占用，请稍候重试或选择另一份事件库。")
        try:
            with contextlib.closing(sqlite3.connect(":memory:")) as probe:
                probe.execute("SELECT json_remove('{}', '$.unused'), json_extract('{}', '$.unused')").fetchone()
        except sqlite3.Error as exc:
            raise RuntimeError("当前 Python 的 SQLite 未启用 JSON 函数；请使用带此功能的 Python 3.11+。") from exc
        lab = Store(db)
        try:
            httpd = Server(lab, port)
        except OSError as exc:
            if not port or exc.errno not in (errno.EADDRINUSE, errno.EACCES) and \
                    getattr(exc, "winerror", None) not in (10048, 10013):
                raise
            print(f"端口 {port} 不可用，已改选其他空闲端口。", flush=True)
            httpd = Server(lab, 0)
        with httpd:
            control = file_for(db, "service.json")
            staging = file_for(db, httpd.instance + ".new")
            info = {"port": httpd.port, "secret": httpd.secret, "instance": httpd.instance}
            with staging.open("x", encoding="utf-8") as fd:
                if os.name != "nt":
                    os.chmod(staging, 0o600)
                json.dump(info, fd)
            staging.replace(control)
            try:
                announce(httpd.port, no_browser)
                print("请保留此窗口。按 Ctrl+C 或双击“停止服务.bat”退出。", flush=True)
                httpd.serve_forever(poll_interval=.12)
            except KeyboardInterrupt:
                pass
            finally:
                control.unlink(missing_ok=True)
                print("AgentScope 已停止。", flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description="AgentScope · 本机启动器")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="独立事件库路径")
    parser.add_argument("--port", type=int, default=18744, help="本机端口，0 表示自动选择")
    parser.add_argument("--no-browser", action="store_true", help="仅启动本机服务")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true", help="检查此事件库实例")
    group.add_argument("--stop", action="store_true", help="停止此事件库实例")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("端口范围为 0 到 65535。")
    db = args.db.resolve()
    if args.stop or args.status:
        info = active(db)
        if info is None:
            print("本事件库当前没有可识别的运行实例。")
            return 0 if args.stop else 1
        if args.status:
            announce(info["port"], True, existing=True)
            return 0
        if not local_request(info["port"], info["secret"]).get("ok"):
            raise RuntimeError("停止请求未成功。请在启动窗口按 Ctrl+C。")
        # Wait for the foreground process to release its lock before a quick restart.
        for _ in range(60):
            time.sleep(.05)
            with own_database(db) as acquired:
                if acquired:
                    print("AgentScope 已停止。历史数据仍保存在本机。")
                    return 0
        raise RuntimeError("未能确认停止，请检查原启动窗口。")
    return start(db, args.port, args.no_browser)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (sqlite3.Error, OSError, RuntimeError, http.client.HTTPException, ValueError) as error:
        print("启动或控制失败：", error, file=sys.stderr)
        print("请确认本项目位于本机可写目录，事件库未被其他程序占用。", file=sys.stderr)
        raise SystemExit(1)
