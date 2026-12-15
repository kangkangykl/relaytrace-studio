"""Validation for user-selected, local AgentScope Studio logs. No file access."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re

MAX_BYTES = 8 * 1024 * 1024
MAX_EVENTS = 5000
MAX_EVENT_BYTES = 32 * 1024
MAX_FILE_EVENTS = 20000
MAX_FILE_BYTES = 32 * 1024 * 1024
SAFE_ID = re.compile(r"[A-Za-z0-9._-]{1,96}")
ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?"
                 r"(?:Z|[+-](?:0[0-9]|1[0-3]):[0-5][0-9]|[+-]14:00)")
BAD_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\u202a-\u202e\u2066-\u2069]")


class EventError(ValueError):
    """Safe to show to the user: no exception may echo private field values."""
    def __init__(self, reason, status=400):
        super().__init__(reason)
        self.reason = reason
        self.status = status


def require(ok, reason, status=400):
    if not ok:
        raise EventError(reason, status)


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def identifier(value, field="id"):
    require(type(value) is str and SAFE_ID.fullmatch(value)
            and value not in {".", "..", "__proto__", "constructor", "prototype"},
            f"{field} 需为 1–96 位英文、数字、点、横线或下划线组成的有效标识。")
    return value


def timestamp(value):
    require(type(value) is str and ISO.fullmatch(value),
            "ts 请使用带时区的 ISO 时间，例如 2026-01-01T15:55:00.000+08:00。")
    try:
        utc = datetime.fromisoformat(value).astimezone(timezone.utc)
        # Daily rollups use UTC+8. Reject values outside the representable range.
        utc + timedelta(hours=8)
    except (ValueError, OverflowError):
        raise EventError("ts 日期、时间或时区无效。") from None
    return utc.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def text(value, field, limit, required=False):
    require(type(value) is str and len(value) <= limit and not BAD_CHARS.search(value),
            f"{field} 应为不超过 {limit} 字的文本，且不能含非法控制字符。")
    require(not required or value.strip(), f"{field} 请勿留空。")
    return value.replace("\r\n", "\n").replace("\r", "\n")

COMMON = ("id", "project", "ts", "kind", "agent", "text")
INTEGER_FIELDS = ("input", "output", "cached", "total")
ARRAY_FIELDS = ("depends",)
ID_FIELDS = ("id", "project", "agent", "parent", "task", "request_id", "stream_id", "artifact", "to")
TEXT_LIMITS = {"name": 120, "role": 120, "model": 180, "title": 300, "path": 1024, "version": 128, "text": 8000}
STATUSES = ("pending", "running", "waiting", "blocked", "completed", "failed", "cancelled")
KINDS = {
    "agent": ("name", "role", "model", "parent"),
    "task": ("task", "title", "status", "depends"),
    "assign": ("task", "to", "title", "depends"),
    "review_request": ("task", "to", "artifact", "version"),
    "status": ("task", "status"),
    "handoff": ("task", "to"),
    "usage": ("task", "mode", "request_id", "stream_id", *INTEGER_FIELDS),
    "artifact": ("task", "artifact", "version", "path"),
    "test": ("task", "artifact", "version", "result"),
    "review": ("task", "artifact", "version", "result"),
    "fix": ("task", "artifact", "version"),
    "activity": ("task",),
    "note": ("task",),
}
REQUIRED = {
    "agent": ("name", "role"),
    "task": ("task", "status"),
    "assign": ("task", "to"),
    "review_request": ("to", "artifact", "version"),
    "status": ("task", "status"),
    "handoff": ("task", "to"),
    "usage": ("mode",),
    "artifact": ("artifact", "version", "path"),
    "test": ("artifact", "version", "result"),
    "review": ("artifact", "version", "result"),
    "fix": ("artifact", "version", "text"),
    "activity": ("text",),
    "note": ("text",),
}
FIELDS = tuple(dict.fromkeys(COMMON + tuple(k for keys in KINDS.values() for k in keys)))


def _usage(d):
    mode = d["mode"]
    require(mode in ("request", "snapshot", "summary"), "mode 仅支持 request、snapshot 或 summary。")
    if mode == "request":
        require("request_id" in d and "stream_id" not in d, "请求计数必须提供 request_id，不能混入 stream_id。")
    if mode == "snapshot":
        require("stream_id" in d and "request_id" not in d, "累计快照必须提供 stream_id，不能混入 request_id。")
    i, o, c, total = (d.get(k) for k in INTEGER_FIELDS)
    require(c is None or i is None or c <= i, "cached 是 input 的子集，不能大于 input。")
    if total is not None:
        require(total >= (i if i is not None else c or 0) + (o or 0), "total 不能小于已记录的输入与输出之和。")
        require(i is None or o is None or i + o == total, "同时提供三项时，total 应等于 input + output。")


def normalize(row):
    """Validate a single untrusted event and normalize representational differences.

    Unknown optional keys remain unknown: an absent token counter is not zero,
    and a missing dependency list is not an explicit request to clear one.
    """
    require(type(row) is dict, "事件应为 JSON 对象。")
    kind = row.get("kind")
    require(type(kind) is str and kind in KINDS, "未提供支持的 kind 事件类型。")
    allowed = set(COMMON).union(KINDS[kind])
    require(row.keys() <= allowed, "该事件含未知或不适用于当前 kind 的字段。")
    required = {"id", "project", "ts", "kind", "agent", *REQUIRED[kind]}
    out = {"kind": kind, "ts": timestamp(row.get("ts"))}
    for key in FIELDS:
        if key not in allowed or key in ("kind", "ts"):
            continue
        value = row.get(key)
        if value is None or (type(value) is str and not value):
            require(key not in required, f"缺少必要字段 {key}。")
            continue
        if key in ID_FIELDS:
            out[key] = identifier(value, key)
        elif key in TEXT_LIMITS:
            if key == "version" and type(value) is int and 0 <= value <= 1_000_000_000:
                value = str(value)
            value = text(value, key, TEXT_LIMITS[key], key in required)
            require(key == "text" or not re.search(r"[\n\t]", value), f"{key} 请使用单行文本。")
            out[key] = value
        elif key in INTEGER_FIELDS:
            require(type(value) is int and 0 <= value <= 1_000_000_000,
                    f"{key} 请填写 0 到 10 亿的整数，未知请填 null。")
            out[key] = value
        elif key == "depends":
            require(type(value) is list and len(value) <= 64, "depends 应为最多 64 项的任务编号数组。")
            deps = [identifier(v, "depends") for v in value]
            require(len(set(deps)) == len(deps) and row.get("task") not in deps,
                    "任务依赖不能重复或包含任务自身。")
            out[key] = deps
        elif key in ("mode", "status", "result"):
            require(type(value) is str, f"{key} 必须为字符串。")
            out[key] = value
        else:
            raise EventError("不支持的事件字段。")
    if kind in ("assign", "review_request"):
        require(out["agent"] != out["to"], "派活及送审的双方必须是不同成员。")
    if "parent" in out:
        require(out["parent"] != out["agent"], "Agent 的上级不能是自己。")
    if "status" in out:
        require(out["status"] in STATUSES, "任务状态无效。")
    if "result" in out:
        require(out["result"] in ("pass", "fail"), "result 请填写 pass 或 fail。")
    if kind == "usage":
        _usage(out)
    require(len(encoded(out).encode("utf-8")) <= MAX_EVENT_BYTES, "单条规范化事件不得超过 32 KiB。", 413)
    return out

