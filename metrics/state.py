"""Deterministic, prefix-only view over a single project."""
from collections import defaultdict

from .clock import elapsed, ordered, utc
from .evidence import evidence
from .ledger import _ledger, empty

_TERMINAL = ("completed", "failed", "cancelled")
_PRIORITY = ("running", "blocked", "waiting", "pending", "failed", "completed", "cancelled")


def _agent(key):
    return dict(id=key, name=key, role="", parent=None, model="", status="idle",
                current_task=None, current_task_id=None, completed=[], last_active=None,
                elapsed_ms=0, artifacts=[], reviewed=0, registered=False)


def _task(key, actor, ts):
    return dict(id=key, title=key, agent=actor, status="pending", depends=[], start=ts,
                end=None, elapsed_ms=0, verified=False, artifacts=[], updated=ts)


def _busy(intervals):
    """Take the union of running intervals, not the sum of parallel wall times."""
    covered = 0
    cursor = None
    for start, end in sorted(intervals):
        if cursor is None or cursor < start:
            cursor = start
        if end > cursor:
            covered += elapsed(cursor, end)
            cursor = end
    return covered


def _timeline(events, at):
    agents, tasks, open_since, bars = {}, {}, {}, []
    relations, assigned_explicitly, published = [], set(), {}

    def close(task, end):
        start = open_since.pop(task["id"], None)
        if start is None:
            return
        bars.append(dict(agent=task["agent"], task=task["id"], status=task["status"],
                         start=start, end=end))
        if task["status"] == "running":
            task["elapsed_ms"] += elapsed(start, end)

    for e in events:
        kind, actor, now = e["kind"], e["agent"], e["ts"]
        if kind == "review_request":
            if actor in agents and e["to"] in agents and published.get(e["artifact"]) == e["version"]:
                relations.append(dict(type=kind, id=e["id"], sender=actor, receiver=e["to"],
                                      task=e.get("task"), artifact=e["artifact"], version=e["version"], ts=now))
            continue
        if actor not in agents:
            agents[actor] = _agent(actor)
        agent = agents[actor]
        if kind == "agent":
            for k in ("name", "role", "model", "parent"):
                if k in e:
                    agent[k] = e[k]
            agent["registered"] = True
            continue
        agent["last_active"] = now
        if kind == "artifact" or (kind == "fix" and e["artifact"] in published):
            published[e["artifact"]] = e["version"]
        if kind not in ("task", "status", "handoff", "assign"):
            continue
        key, transfer = e["task"], kind in ("assign", "handoff")
        task = tasks.get(key)
        if task is not None:
            if kind == "assign" and task["agent"] != e["to"]:
                # Assign creates an owner; use an actual handoff to replace one.
                continue
            if kind == "handoff" and key in assigned_explicitly and task["agent"] != actor:
                continue
            if not transfer and key in assigned_explicitly and task["agent"] != actor:
                # A report by some other member is not a handoff or a heartbeat for the owner.
                continue
        fresh_task = task is None
        if fresh_task:
            tasks[key] = task = _task(key, actor, now)
        owner = e["to"] if transfer else actor
        if transfer:
            relations.append(dict(type=kind, id=e["id"], sender=actor, receiver=owner, task=key, ts=now))
            if kind == "assign":
                assigned_explicitly.add(key)
        # A repeat assignment may update metadata but cannot make work pending again.
        repeated_assignment = kind == "assign" and not fresh_task
        if "title" in e:
            task["title"] = e["title"]
        if "depends" in e:
            task["depends"] = list(e["depends"])
        if repeated_assignment:
            continue
        status = "pending" if transfer else e["status"]
        if owner not in agents:
            agents[owner] = _agent(owner)
        if (task["agent"], task["status"]) != (owner, status):
            close(task, now)
        task.update(agent=owner, status=status, updated=now, report_id=e["id"],
                    report_source=e.get("source"), end=now if status in _TERMINAL else None)
        if status not in _TERMINAL:
            open_since.setdefault(key, now)

    for task in tasks.values():
        close(task, at)
    bars.sort(key=lambda b: b["start"])
    intervals = defaultdict(list)
    for bar in bars:
        if bar["status"] == "running":
            intervals[bar["agent"]].append((bar["start"], bar["end"]))
    assigned = defaultdict(list)
    for task in tasks.values():
        assigned[task["agent"]].append(task)
    for key, agent in agents.items():
        agent["elapsed_ms"] = _busy(intervals[key])
        jobs = assigned[key]
        agent["completed"] = [j["title"] for j in sorted(jobs, key=lambda t: t["updated"])
                              if j["status"] == "completed"]
        if jobs:
            # Prefer active work. A completed side task should not hide open work.
            jobs.sort(key=lambda j: j["updated"], reverse=True)
            current = min(jobs, key=lambda j: _PRIORITY.index(j["status"]))
            agent["status"] = current["status"]
            if current["status"] not in _TERMINAL:
                agent.update(current_task=current["title"], current_task_id=current["id"])
    return agents, tasks, bars, relations


def snapshot(events, at=None):
    """Project immutable event history as of a UTC instant, inclusive."""
    at = utc(at) if at is not None else None
    rows = ordered(events, at)
    project = rows[0]["project"] if rows else None
    if any(row["project"] != project for row in rows):
        raise ValueError("一次快照只接受一个项目，跨项目请使用 metrics.usage")
    start, end = (rows[0]["ts"], rows[-1]["ts"]) if rows else (None, None)
    at = at or end
    agents, tasks, bars, relations = _timeline(rows, at)
    files, reviews = evidence(rows)
    tokens = _ledger(rows)
    individual = {r["agent"]:{k:v for k,v in r.items() if k not in ("agent","project")}
                  for r in tokens["by_agent"]}
    for agent in agents.values():
        agent["tokens"] = individual.get(agent["id"], empty())
    approved = set()
    for item in files:
        key = item["id"]
        owner = agents[item["agent"]]
        owner["artifacts"].append(key)
        if item["approved"]:
            approved.add(key)
            owner["reviewed"] += 1
        if item["task"] in tasks:
            tasks[item["task"]]["artifacts"].append(key)
    for task in tasks.values():
        task["verified"] = (task["status"] == "completed" and bool(task["artifacts"])
                            and all(k in approved for k in task["artifacts"]))
    total = len(tasks)
    completed = sum(t["status"] == "completed" for t in tasks.values())
    verified = sum(t["verified"] for t in tasks.values())
    progress = dict(total=total, completed=completed, verified=verified,
                    percent=round(completed*100/total, 2) if total else 0,
                    verified_percent=round(verified*100/total, 2) if total else 0)
    return dict(project=project, at=at, start=start, end=end, event_count=len(rows),
                agents=list(agents.values()), tasks=list(tasks.values()), gantt=bars,
                artifacts=files, reviews=reviews, relations=relations, progress=progress, tokens=tokens)

