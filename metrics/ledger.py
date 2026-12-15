"""Token accounting. A request, a cumulative observation and a roll-up are different facts."""
from collections import defaultdict
from .clock import local_day, ordered

_COMPONENTS = ("input", "output", "cached")
_COUNTERS = ("known", "unknown", "requests", "duplicates", "summaries", "snapshots",
             "rollbacks", "conflicts", "partial", "unknown_snapshots")


def empty():
    return {**dict.fromkeys(_COUNTERS, 0), **dict.fromkeys(_COMPONENTS)}


def _amount(event):
    result = {k:event.get(k) for k in ("total", *_COMPONENTS)}
    for k, v in result.items():
        if v is not None and (type(v) is not int or v < 0):
            raise ValueError(f"Token 字段 {k} 必须为非负整数或留空")
    total, inp, out, cached = result.values()
    if inp is not None and out is not None:
        if total not in (None, inp + out):
            raise ValueError("总量与输入加输出不一致")
        result["total"] = total = inp + out
    if cached is not None and inp is not None and cached > inp:
        raise ValueError("缓存命中量不能多于输入量")
    if total is not None and (max(inp or 0, cached or 0) + (out or 0)) > total:
        raise ValueError("分项用量大于总量")
    return result


def _plus(target, record):
    for k, value in record.items():
        if value is not None:
            target[k] = (target[k] or 0) + value


def _charge(amount, *, request):
    extra = {"requests": 1} if request else {}
    if amount["total"] is None:
        extra["unknown" if request else "unknown_snapshots"] = 1
    else:
        extra["known"] = amount["total"]
        extra["partial"] = int(any(amount[k] is None for k in _COMPONENTS))
    return {**extra, **{k:amount[k] for k in _COMPONENTS}}


def _merge(previous, incoming):
    """Enrich missing fields, but never overwrite reported facts."""
    if any(previous[k] is not None and v is not None and previous[k] != v
           for k, v in incoming.items()):
        return None
    try:
        return _amount({**previous, **{k:v for k, v in incoming.items() if v is not None}})
    except ValueError:
        return None


def _delta(previous, current, anchors):
    """Value at the start of a fresh stream is zero; a reset needs a NEW stream."""
    if previous is None:
        return current
    # A total-only sample must not erase the last observed component baseline.
    # Nor may a component grow more than the total since it was last observed.
    for k, (base, prior_total) in anchors.items():
        value = current[k]
        if value is not None and not 0 <= value - base <= current["total"] - prior_total:
            return None
    change = {k:(None if v is None or previous[k] is None else v - previous[k])
              for k, v in current.items()}
    try:
        return _amount(change)
    except ValueError:
        return None


def usage(events):
    """Aggregate one or more projects. Duplicate event IDs are not duplicate calls."""
    return _ledger(ordered(e for e in events if e["kind"] == "usage"))


def _ledger(events):
    totals = empty()
    dates, agents, projects = (defaultdict(empty) for _ in range(3))
    requests, high = {}, {}
    anchors = defaultdict(dict)

    def add(e, **record):
        project = e["project"]
        for target in (totals, dates[local_day(e["ts"])], agents[project,e["agent"]],
                       projects[project]):
            _plus(target, record)

    for e in events:
        if e["kind"] != "usage":
            continue
        mode = e.get("mode", "request")
        if mode == "summary":
            add(e, summaries=1)
            continue
        amount = _amount(e)
        if mode == "snapshot":
            key = (e["project"], e["agent"], e["stream_id"])
            if amount["total"] is None:
                add(e, snapshots=1, unknown_snapshots=1)
                continue
            delta = _delta(high.get(key), amount, anchors[key])
            if delta is None:
                add(e, snapshots=1, rollbacks=1)
                continue
            high[key] = amount
            anchors[key].update({k:(v, amount["total"]) for k,v in amount.items() if v is not None})
            add(e, snapshots=1, **_charge(delta, request=False))
            continue
        if mode != "request":
            raise ValueError("不支持的 Token 口径")
        key = (e["project"], e.get("request_id") or e["id"])
        if key not in requests:
            requests[key] = (e, amount)
        else:
            first, old = requests[key]
            merged = _merge(old, amount)
            add(e, duplicates=1, conflicts=int(merged is None))
            if merged is not None:
                requests[key] = (first, merged)

    for original, amount in requests.values():
        add(original, **_charge(amount, request=True))
    totals.update(daily=[dict(date=day, **dates[day]) for day in sorted(dates)],
                  by_agent=[dict(project=p, agent=a, **r) for (p,a),r in agents.items()],
                  by_project=[dict(project=p, **r) for p,r in projects.items()])
    return totals

