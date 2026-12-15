"""SQLite append-only event log for AgentScope Studio. All arguments are data.

Only an explicitly selected application database is opened here. Artifact paths,
tool messages and log filenames are never used for filesystem or network access.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from events import EventError, MAX_BYTES, MAX_EVENTS, MAX_FILE_BYTES, MAX_FILE_EVENTS, normalize
from events.schema import encoded, identifier, require, timestamp

APP_ID = 0x41534331
VERSION = 1
SAMPLE = "racing-lab"
SOURCES = ("import", "sample", "sdk", "manual")
MAX_PROJECTS = 100
MAX_PROJECT_EVENTS = MAX_FILE_EVENTS
MAX_PROJECT_BYTES = MAX_FILE_BYTES


class Store:
    def __init__(self, db):
        self.path = Path(db)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._tx(True) as con:
            tag = con.execute("PRAGMA application_id").fetchone()[0]
            version = con.execute("PRAGMA user_version").fetchone()[0]
            empty = not con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            require((tag == APP_ID and version == VERSION) or (not tag and not version and empty),
                    "数据文件不是兼容的 AgentScope Studio 库，未写入。请先备份并选择正确文件。", 409)
            con.execute(f"PRAGMA application_id={APP_ID}")
            con.execute(f"PRAGMA user_version={VERSION}")
            con.execute("""CREATE TABLE IF NOT EXISTS events(
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                project TEXT NOT NULL, eid TEXT NOT NULL, ts TEXT NOT NULL,
                source TEXT NOT NULL CHECK(source IN ('sample','sdk','manual','import')),
                bytes INTEGER NOT NULL, body TEXT NOT NULL,
                UNIQUE(project,eid),
                CHECK((project='racing-lab')=(source='sample'))
            )""")
            con.execute("CREATE INDEX IF NOT EXISTS playback ON events(project,ts,seq)")

    @contextmanager
    def _tx(self, write=False):
        with closing(sqlite3.connect(self.path, isolation_level=None, timeout=8)) as con:
            con.execute("PRAGMA trusted_schema=OFF")
            con.execute("PRAGMA secure_delete=ON")
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield con
                con.commit()
            except BaseException:
                con.rollback()
                raise

    def projects(self):
        with self._tx() as con:
            rows = con.execute("""SELECT project, count(*), min(ts), max(ts), group_concat(DISTINCT source)
                                  FROM events GROUP BY project ORDER BY max(seq) DESC""")
            return [{"project": p, "count": count, "first_ts": start, "last_ts": end,
                     "sources": sorted(origins.split(","))} for p, count, start, end, origins in rows]

    def events(self, project):
        identifier(project, "project")
        with self._tx() as con:
            rows = con.execute("SELECT body,source FROM events WHERE project=? ORDER BY ts,seq", (project,))
            return [dict(json.loads(body), source=source) for body, source in rows]

    def last_receipt(self, project):
        """Most recent *new* local report write; no legacy backfill on read."""
        identifier(project, "project")
        with self._tx() as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_receipts'").fetchone():
                return None
            row = con.execute("""SELECT r.received_at FROM local_receipts r
                                 JOIN events e ON e.seq=r.seq AND e.project=r.project
                                 WHERE r.project=? AND e.source IN ('sdk','manual')""",
                              (project,)).fetchone()
            return timestamp(row[0]) if row else None

    def usage_events(self, at=None):
        """All non-sample usage through an inclusive instant, in global replay order.

        Filter before fetching rows and remove free text in SQLite. Do not load
        unrelated artifact, message or reviewer content into the global meter.
        """
        params = () if at is None else (timestamp(at),)
        query = """SELECT json_remove(body,'$.text'),source FROM events
                   WHERE source != 'sample' AND json_extract(body,'$.kind')='usage'"""
        if params:
            query += " AND ts<=?"
        with self._tx() as con:
            rows = con.execute(query + " ORDER BY ts,seq", params)
            return [dict(json.loads(body), source=source) for body, source in rows]

    def ingest(self, events, source, large=False):
        """One transaction. Conflicting IDs or limits never cause partial imports."""
        require(type(source) is str and source in SOURCES, "不支持的事件来源。")
        require(type(events) is list and events, "请选择非空事件列表。")
        require(not large or source == "import", "扩展批次只用于明确选择的文件。")
        byte_limit, row_limit = (MAX_FILE_BYTES, MAX_FILE_EVENTS) if large else (MAX_BYTES, MAX_EVENTS)
        require(len(events) <= row_limit, f"每批最多 {row_limit} 条事件。", 413)
        pending = []
        submitted_bytes = 1  # Compact JSON array: N separators/brackets plus one.
        projects = {}
        for index, raw in enumerate(events, 1):
            try:
                row = normalize(raw)
            except EventError as exc:
                raise EventError(f"第 {index} 项：{exc.reason}", exc.status) from None
            key = row["project"]
            require((key == SAMPLE) == (source == "sample"),
                    "racing-lab 是内置模拟项目；其他记录请使用不同的项目编号。", 409)
            body = encoded(row)
            size = len(body.encode("utf-8"))
            submitted_bytes += size + 1
            require(submitted_bytes <= byte_limit, f"本批转换后的事件超过 {byte_limit // 1048576} MiB，请拆分导入。", 413)
            projects[key] = None
            pending.append((key, row["id"], row["ts"], size, body))

        added = duplicates = 0
        receipts = {}
        with self._tx(True) as con:
            for index, (key, uid, ts, size, body) in enumerate(pending, 1):
                prior = con.execute("SELECT body FROM events WHERE project=? AND eid=?", (key, uid)).fetchone()
                if prior:
                    require(prior[0] == body,
                            f"第 {index} 项与同一项目已有事件 id 冲突，整批未写入。请核对或另设事件 id。", 409)
                    duplicates += 1
                    continue
                cursor = con.execute("INSERT INTO events(project,eid,ts,source,bytes,body) VALUES (?,?,?,?,?,?)",
                                     (key, uid, ts, source, size, body))
                if source in ("sdk", "manual"):
                    receipts[key] = cursor.lastrowid
                added += 1
            require(con.execute("SELECT COUNT(DISTINCT project) FROM events").fetchone()[0] <= MAX_PROJECTS,
                    f"本地库最多保留 {MAX_PROJECTS} 个项目，整批未写入。", 413)
            for key in projects:
                count, size = con.execute("SELECT count(*),sum(bytes) FROM events WHERE project=?", (key,)).fetchone()
                require(count <= MAX_PROJECT_EVENTS and size + count + 1 <= MAX_PROJECT_BYTES,
                        f"单项目最多 {MAX_PROJECT_EVENTS} 条、32 MiB 规范化事件，整批未写入。", 413)
            if receipts:
                # Optional v1 companion index, at most one row per project.
                # Same transaction as events: no clock advance on retry, failed
                # batch, sample/import, migration, HTTP poll or replay.
                con.execute("""CREATE TABLE IF NOT EXISTS local_receipts(
                    project TEXT PRIMARY KEY, seq INTEGER NOT NULL, received_at TEXT NOT NULL
                ) WITHOUT ROWID""")
                received = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")
                con.executemany("""INSERT INTO local_receipts(project,seq,received_at) VALUES (?,?,?)
                                   ON CONFLICT(project) DO UPDATE SET
                                   seq=excluded.seq, received_at=excluded.received_at""",
                                [(k, seq, received) for k, seq in receipts.items()])
        return {"inserted": added, "duplicates": duplicates, "projects": list(projects)}

    def remove_sample(self):
        with self._tx(True) as con:
            return con.execute("DELETE FROM events WHERE project=? AND source='sample'", (SAMPLE,)).rowcount

