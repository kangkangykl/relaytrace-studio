"""Time-bounded *display* of status reports, distinct from immutable history.

The wall clock is injected by the HTTP layer. SQLite receipt times are never
activity signals; neither are notes, usage observations or peer reviews.
"""
from __future__ import annotations

from .clock import elapsed, utc
from .state import snapshot

WINDOW_MS = 5 * 60 * 1000
_HISTORY = frozenset(("sample", "import"))


def observed_snapshot(records, *, now, at=None, last_sync_at=None):
    """Project an ordered local event stream without rewriting its evidence.

    On live reads stop the underlying elapsed-time projection at the newest
    eligible *event*, not at wall time. This avoids inventing days of runtime
    after a silent worker. History keeps the original inclusive replay clock.
    Input from Store.events() is canonical UTC, stable by (ts, insertion seq).
    """
    replay = at is not None
    instant = utc(at if replay else now)
    rows = [e for e in records if e["ts"] <= instant]
    view = snapshot(rows, at=instant if replay else None)
    reports = {e["id"]: e for e in rows}
    view["freshness"] = dict(
        mode="replay" if replay else "live", as_of=instant, window_ms=WINDOW_MS,
        last_report_at=max((t["updated"] for t in view["tasks"]), default=None),
        last_sync_at=None if replay else last_sync_at,
    )

    by_task, by_owner = {}, {}
    for task in view["tasks"]:
        report = reports[task["report_id"]]
        ts, source = report["ts"], report.get("source")
        if not replay and source in _HISTORY:
            freshness = "history"
        elif elapsed(ts, instant) > WINDOW_MS:
            freshness = "stale"
        else:
            freshness = "fresh"
        status = task["status"]
        display = "unknown" if status == "running" and freshness != "fresh" else status
        task.update(report_at=ts, report_source=source, freshness=freshness,
                    display_status=display)
        by_task[task["id"]] = task
        by_owner.setdefault(task["agent"], []).append(task)

    for agent in view["agents"]:
        jobs = by_owner.get(agent["id"], ())
        current = by_task.get(agent["current_task_id"])
        if current is None:
            # Terminal tasks have no current task id. Match the same status
            # selected by the immutable projection, not an unrelated activity.
            current = max((j for j in jobs if j["status"] == agent["status"]),
                          key=lambda j: j["updated"], default=None)
        elif current["display_status"] == "unknown":
            # A historical file can arrive beside a real live task. Give the
            # fresh, running task its own label without changing current_task.
            current = max((j for j in jobs if j["display_status"] == "running"),
                          key=lambda j: j["updated"], default=current)
        if current is None:
            agent.update(report_at=None, report_source=None, freshness="none",
                         display_status=agent["status"], display_task_id=None, display_task=None)
        else:
            for k in ("report_at", "report_source", "freshness", "display_status"):
                agent[k] = current[k]
            assigned = agent["current_task_id"] is not None
            agent["display_task_id"] = current["id"] if assigned else None
            agent["display_task"] = current["title"] if assigned else None
    return view

