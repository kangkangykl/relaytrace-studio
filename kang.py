"""Explicit local milestone receipts. No background process or telemetry reader."""
from __future__ import annotations
import argparse, contextlib, hashlib, json, os, re, sqlite3, stat, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app import active, own_database, DEFAULT_DB
from event_store import Store, APP_ID, VERSION
from events import STATUSES, MAX_BYTES, MAX_EVENTS, normalize, parse, timestamp, EventError
from events.schema import encoded
from metrics import snapshot
from sdk import Client, StudioError

AGENTS = {"lead": ("协调员", "协调"), "build": ("接入开发", "实现"), "qa": ("独立验收", "复核")}
EXTRA = ("note", "artifact", "test-pass", "test-fail", "review-pass", "review-fail",
         "assign", "handoff", "review-request")
PRIVATE = re.compile(r"(?i)(https?://|[a-z]:[\\/]|\\\\|@|(?<![0-9])1[3-9]\d{9}(?![0-9])|\d{12,}|"
                     r"(?:access[_-]?token|password|secret|api[_-]?key)\s*[:=]|sk-[A-Za-z0-9]{8,})")


class Refused(ValueError):
    pass


def check(ok, why):
    if not ok:
        raise Refused(why)


def safe(s, limit=240):
    check(isinstance(s, str) and s.strip() and len(s) <= limit and "\n" not in s
          and "\r" not in s and not PRIVATE.search(s),
          "只接受脱敏短句；请去掉链接、邮箱、绝对路径、长号码及凭据。")
    return s.strip()


def key(s):
    check(isinstance(s, str) and re.fullmatch(r"[0-9A-Za-z][A-Za-z0-9_.-]{0,63}", s)
          and not PRIVATE.search(s), "标识应为 1–64 位英文、数字、点、横线、下划线，以英文或数字开始。")
    return s


def plain(p):
    for target in reversed((p, *p.parents)):
        try:
            st = target.lstat()
        except FileNotFoundError:
            continue
        check(not stat.S_ISLNK(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400,
              "请使用真实本机目录，不使用链接或重定向。")
        if target == p and stat.S_ISREG(st.st_mode):
            check(st.st_nlink == 1, "不写入链接文件。")


@contextlib.contextmanager
def locked(journal):
    plain(journal)
    plain(journal.with_name(journal.name + ".lock"))
    for _ in range(100):
        with own_database(journal) as held:
            if held:
                yield
                return
        time.sleep(.06)
    raise Refused("另一次登记仍在写入，请用同一事件编号重试。")


def build(a, project, rows):
    eid = "event." + key(a.event)
    who, task = key(a.agent), key(a.task)
    existing = next((r for r in rows if r["id"] == eid), None)
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    ts = timestamp(a.at or (existing["ts"] if existing else now))
    check(ts <= timestamp(now), "时间不得晚于本机当前时间。")
    item = dict(project=project, id=eid, agent=who, task=task, ts=ts, text=safe(a.text))
    action = a.action
    check(not a.to or action in ("assign", "handoff", "review-request"), "只有派活、转交、送审可以指定 --to。")
    if action in STATUSES or action == "assign":
        check(not (a.artifact or a.version), "任务进展和产物是不同的事件。")
        if action == "assign":
            item.update(kind="assign", to=key(a.to))
        else:
            item.update(kind="task", status=action)
        if a.title:
            item["title"] = safe(a.title, 80)
        if a.depends:
            item["depends"] = [key(x) for x in a.depends.split(",")]
    else:
        check(action in EXTRA and not (a.title or a.depends), "请选择有效动作，任务标题和依赖只用于任务状态。")
        if action == "handoff":
            check(not (a.artifact or a.version), "任务转交不同于产物送审。")
            item.update(kind="handoff", to=key(a.to))
        elif action == "review-request":
            check(a.artifact and a.version, "请同时给出 --artifact 与 --version。")
            item.update(kind="review_request", to=key(a.to), artifact=key(a.artifact), version=key(a.version))
        elif action == "note":
            check(not (a.artifact or a.version), "简记无需产物字段。")
            item["kind"] = "note"
        else:
            check(a.artifact and a.version, "请同时给出 --artifact 与 --version。")
            item.update(artifact=key(a.artifact), version=key(a.version))
            if action == "artifact":
                item.update(kind=action, path=a.artifact)
            else:
                kind, result = action.split("-")
                item.update(kind=kind, result=result)
    item = normalize(item)
    member = next((r for r in rows if r["kind"] == "agent" and r["agent"] == who), None)
    if member:
        check((not a.name or a.name == member["name"]) and (not a.role or a.role == member["role"])
              and (not a.parent or key(a.parent) == member.get("parent")), "成员编号已有不同显示名、职责或上级。")
    if existing:
        check(existing == item, "同一事件编号的内容不同，现有记录未覆盖。")
        return False
    if action in ("assign","handoff","review-request"):
        view = snapshot(rows, at=ts)
        jobs = {t["id"]:t for t in view["tasks"]}
        if action == "assign":
            check(task not in jobs or jobs[task]["agent"] == item["to"], "该任务已有另一经手人，请由实际经手人登记转交。")
        elif action == "handoff":
            check(task in jobs and jobs[task]["agent"] == who and who != item["to"], "必须由当前任务经手人向另一成员登记真实转交。")
        else:
            check(item["to"] in {m["id"] for m in view["agents"]}, "请先登记审查人。")
            check(any(f["id"] == item["artifact"] and f["published"] and f["version"] == item["version"]
                      for f in view["artifacts"]), "请先登记要送审的产物及当前版本。")
    if not member:
        label, role = AGENTS.get(who, (who, "协作成员"))
        agent = dict(id="agent."+who, project=project, agent=who, kind="agent", ts=ts,
                     name=safe(a.name or label, 40), role=safe(a.role or role, 40),
                     text="协作里程碑 · 仅显式记录；时间为登记时刻或注明的发生时刻。不含完整对话或 Token 消耗。")
        if a.parent:
            parent = key(a.parent)
            check(any(r["kind"] == "agent" and r["agent"] == parent and r["ts"] <= ts for r in rows),
                  "请先登记所填写的真实上级；留空表示未登记组织关系。")
            agent["parent"] = parent
        rows.append(normalize(agent))
    rows.append(item)
    return True


def save(journal, rows):
    raw = ("\n".join(encoded(row) for row in rows) + "\n").encode("utf8")
    check(len(rows) <= MAX_EVENTS and len(raw) < MAX_BYTES - 64,
          "单个里程碑项目已达限制，请使用新项目编号。")
    check(parse(raw, "milestones.jsonl") == rows, "日志回读校验失败。")
    with tempfile.NamedTemporaryFile(dir=journal.parent, delete=False, suffix=".new") as f:
        tmp = Path(f.name)
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    try:
        plain(journal)
        tmp.replace(journal)
    finally:
        tmp.unlink(missing_ok=True)


def publish(db, project, rows):
    # Reject an existing unrelated project rather than attaching to it by name.
    by_id = {r["id"]: encoded(r) for r in rows}
    if db.is_file() and db.stat().st_size:
        with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True, timeout=4)) as con:
            con.execute("PRAGMA trusted_schema=OFF")
            check(con.execute("PRAGMA application_id").fetchone() == (APP_ID,)
                  and con.execute("PRAGMA user_version").fetchone() == (VERSION,), "不是当前 04 事件库。")
            for uid, body in con.execute("SELECT eid,body FROM events WHERE project=?", (project,)):
                check(by_id.get(uid) == body, "项目已有本记录簿之外的内容，请另用一个项目编号。")
    info = active(db)
    if info:
        reply = Client("http://127.0.0.1:"+str(info["port"]), project).send(rows)
        return "sdk", reply
    # No listener required: the same append-only store and normalization contract.
    with own_database(db) as held:
        check(held, "服务正在启停，稍后可用 --sync 补报。")
        return "manual", Store(db).ingest(rows, "manual")


class Args(argparse.ArgumentParser):
    def error(self, message):
        raise Refused("参数有误，请运行 kang.py -h 核对用法。")


def main(argv=None):
    parser = Args(description="康仔协作项目｜只登记明确选择的脱敏里程碑，不采集对话、不猜用量。")
    parser.add_argument("project", help="项目短名，自动加 kz- 前缀")
    for name in ("event", "agent", "task", "action", "text"):
        parser.add_argument(name, nargs="?", help=" / ".join((*STATUSES,*EXTRA)) if name=="action" else None)
    for name in ("title", "name", "role", "parent", "to", "depends", "artifact", "version", "at"):
        parser.add_argument("--"+name)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="指定本机隔离库，默认当前看板")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--offline", action="store_true", help="仅写 JSONL；本次不打开看板库")
    group.add_argument("--sync", action="store_true", help="同步指定项目已登记的事件")
    a = parser.parse_intermixed_args(argv)
    slug = key(a.project.removeprefix("kz-"))
    project = "kz-" + slug
    db = a.db.absolute()
    check(not str(db).startswith(("\\\\","//")) and ".." not in db.parts, "请使用本机数据库绝对路径。")
    plain(db)
    folder = db.with_name(db.name+".milestones")
    journal = folder/(project+".jsonl")
    with locked(journal):
        if journal.exists():
            check(journal.stat().st_size < MAX_BYTES, "日志过大，未改写。")
            rows = parse(journal.read_bytes(), "milestones.jsonl")
            check(all(row["project"] == project and row["kind"] in ("agent","task","artifact","review","test","note","assign","handoff","review_request")
                      for row in rows) and len({r["id"] for r in rows}) == len(rows), "日志格式不符，未改写。")
        else:
            rows = []
        if a.sync:
            check(rows and not any((a.event,a.agent,a.task,a.action,a.text,a.title,a.name,a.role,
                                    a.depends,a.artifact,a.version,a.at,a.parent,a.to)), "仅指定已有项目和 --sync。")
        elif build(a, project, rows):
            save(journal,rows)
        if a.offline:
            print(project, "已离线登记，尚未尝试同步；请运行 kang.py", slug, "--sync")
            return 0
        try:
            source, result = publish(db, project, rows)
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as e:
            msg = str(e) if isinstance(e, (Refused, StudioError, EventError)) else "暂不能确认本机写入。"
            print(project, "已保存日志，待同步。", msg, "请检查后使用 --sync。",file=sys.stderr)
            return 2
        print(project, "已同步", source, "新增", result["inserted"], "已存在", result["duplicates"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Refused, EventError) as error:
        print("未登记：", error, file=sys.stderr)
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        print("登记未确认，请检查本机目录权限后用相同事件编号重试。", file=sys.stderr)
    sys.exit(1)
