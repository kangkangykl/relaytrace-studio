"""Common event ordering; no datetime or I/O side effects while replaying."""
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))


def dt(stamp):
    try:
        value = datetime.fromisoformat(stamp)
        if value.tzinfo is None:
            raise ValueError
        return value.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("事件时间需要带时区的 ISO 8601 字符串") from exc


def utc(stamp):
    return dt(stamp).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def local_day(stamp):
    return dt(stamp).astimezone(BEIJING).date().isoformat()


def elapsed(start, end):
    delta = dt(end) - dt(start)
    return delta // timedelta(milliseconds=1)


def ordered(events, limit=None):
    """Stable across a single stored history, including equal timestamps.

    The store normally removes duplicate event IDs. Suppress exact retransmits here
    too, so a standalone projection over the same log twice remains idempotent.
    """
    seen, rows = {}, []
    for event in events:
        ts = utc(event["ts"])
        if limit is not None and ts > limit:
            continue
        key = (event["project"], event["id"])
        row = dict(event, ts=ts)
        if key in seen:
            if seen[key] != row:
                raise ValueError("同一项目中的事件 ID 冲突，不能选择性覆盖")
            continue
        rows.append(row)
        seen[key] = row
    rows.sort(key=lambda r: r["ts"])
    return rows

