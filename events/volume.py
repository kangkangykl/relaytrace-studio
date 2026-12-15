"""Offline volume and late replay check, using a temporary database only."""
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
import platform
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from event_store import Store
import events
import metrics


def timed(label, fn, *args, **kwargs):
    start = time.perf_counter_ns()
    out = fn(*args, **kwargs)
    print(f"{label}: {(time.perf_counter_ns()-start)/1_000_000:.2f} ms")
    return out


def main():
    n = events.MAX_FILE_EVENTS
    start = datetime(2026,6,30,15,59,50,tzinfo=timezone.utc)
    print(platform.system(), platform.machine(), platform.python_version(), sqlite3.sqlite_version)
    rows = [dict(agent=f"a{i%6}", project="generated", kind="usage", id=f"e{i}", mode="request",
                 request_id=f"r{i}", input=70, output=30, cached=20,
                 ts=(start+timedelta(milliseconds=i)).isoformat(timespec="milliseconds")) for i in reversed(range(n))]
    with TemporaryDirectory(prefix="scope-log-volume-") as base:
        path = Path(base) / "isolated.sqlite3"
        store = Store(path)
        payload = events.export(rows, "jsonl")
        records = timed("parse JSONL",events.parse,payload,"generated.jsonl",large=True)
        result = timed("ingest",store.ingest,records,"import",large=True)
        if result["inserted"] != n:
            raise RuntimeError("initial import mismatch")
        saved = timed("reopen and order",lambda: Store(path).events("generated"))
        print(n, "rows", len(payload), "input bytes", path.stat().st_size, "SQLite bytes")
        if [r["id"] for r in saved] != [f"e{i}" for i in range(n)]:
            raise RuntimeError("ordering mismatch")
        at = saved[n//2-1]["ts"]
        prefix = timed("replay first half",metrics.snapshot,saved,at)
        view = timed("replay all",metrics.snapshot,saved)
        if (prefix["tokens"]["known"], view["tokens"]["known"], view["tokens"]["cached"]) != (n*50,n*100,n*20):
            raise RuntimeError("totals do not match")
        print("Beijing:",[(p["date"],p["known"]) for p in view["tokens"]["daily"]])
        for fmt in ("json","jsonl","csv"):
            data = timed(fmt+" export",events.export,saved,fmt)
            original = timed(fmt+" read",events.parse,data,"roundtrip."+fmt,large=True)
            check = timed(fmt+" reimport",store.ingest,original,"import",large=True)
            if check["duplicates"] != n or check["inserted"]:
                raise RuntimeError("round trip mismatch")
            print(fmt,"bytes",len(data))
        try:
            store.ingest([dict(rows[0],id="additional")],"sdk")
        except events.EventError as exc:
            if exc.status != 413 or Store(path).events("generated") != saved:
                raise RuntimeError("project limit rollback mismatch")
        else:
            raise RuntimeError("project limit not applied")
    print("PASS: reverse chronology, exact half-project, all three formats, rollback")


if __name__ == "__main__":
    main()
