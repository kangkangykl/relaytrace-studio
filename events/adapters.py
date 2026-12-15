"""Bounded in-memory file adapters. Nothing in a log is a path to open."""
from __future__ import annotations

import csv
import io
import json
import re

from .schema import (EventError, MAX_BYTES, MAX_EVENTS, MAX_EVENT_BYTES, MAX_FILE_BYTES,
                     MAX_FILE_EVENTS, FIELDS, INTEGER_FIELDS,
                     ARRAY_FIELDS, encoded, normalize, require)

FORMULA = re.compile(r"^[\s'\u200b\ufeff]*[=+@\-＝＋＠－]")


def _object(pairs):
    result = {}
    for k, v in pairs:
        require(k not in result, "JSON 对象包含重复键。")
        result[k] = v
    return result


def _constant(_):
    raise EventError("JSON 中不接受非有限数字。")


def _load(value):
    try:
        return json.loads(value, object_pairs_hook=_object, parse_constant=_constant)
    except EventError:
        raise
    except json.JSONDecodeError as exc:
        raise EventError(f"JSON 格式有误（第 {exc.lineno} 行，第 {exc.colno} 列）。") from None
    except (ValueError, RecursionError, OverflowError):
        raise EventError("JSON 嵌套过深或数值超出范围。") from None


def _lines(value):
    # splitlines() also treats legal U+2028/U+2029 string data as separators.
    for n, raw in enumerate(io.StringIO(value, newline=None), 1):
        if raw.strip():
            require(len(raw) <= MAX_EVENT_BYTES * 6, f"第 {n} 行过长。", 413)
            try:
                obj = _load(raw)
            except EventError as exc:
                raise EventError(f"JSONL 第 {n} 行：{exc.reason}", exc.status) from None
            yield n, obj


def _csv_value(k, v):
    if k in INTEGER_FIELDS:
        require(re.fullmatch(r"[0-9]{1,16}", v), f"{k} 列须为非负整数或留空。")
        return int(v)
    if k in ARRAY_FIELDS:
        return _load(v)
    if v.startswith("'") and FORMULA.match(v[1:]):
        return v[1:]
    return v


def _csv_rows(value):
    reader = csv.reader(io.StringIO(value, newline=""), strict=True)
    header = None
    try:
        for line in reader:
            if not line or not any(x.strip() for x in line):
                continue
            if header is None:
                header = [v.strip() for v in line]
                require(len(set(header)) == len(header) and set(header) <= set(FIELDS),
                        "CSV 表头重复或包含未知列，请使用事件模板。")
                require({"id", "project", "ts", "kind", "agent"} <= set(header),
                        "CSV 至少需要 id、project、ts、kind、agent 五列。")
                continue
            require(len(line) == len(header), f"CSV 第 {reader.line_num} 行未与表头对齐。")
            try:
                row = {key: _csv_value(key, val) for key, val in zip(header, line) if val != ""}
            except EventError as exc:
                raise EventError(f"CSV 第 {reader.line_num} 行：{exc.reason}", exc.status) from None
            yield reader.line_num, row
    except csv.Error:
        raise EventError(f"CSV 第 {reader.line_num} 行的引号、分隔符或字段长度有误。") from None


def parse(raw, filename, large=False):
    """Read one JSON object / array / envelope, JSON Lines or a headered CSV."""
    require(type(raw) is bytes and raw, "请选择非空日志。")
    byte_limit, row_limit = (MAX_FILE_BYTES, MAX_FILE_EVENTS) if large else (MAX_BYTES, MAX_EVENTS)
    require(len(raw) <= byte_limit, f"单次导入不得超过 {byte_limit // 1048576} MiB。", 413)
    require(type(filename) is str and "." in filename, "请选择带扩展名的日志。")
    ext = filename.rsplit(".", 1)[1].lower()
    require(ext in ("json", "jsonl", "csv"), "仅支持 JSON、JSONL 或 CSV 格式。")
    try:
        value = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise EventError("日志请使用 UTF-8 或 UTF-8 BOM 编码。") from None
    if ext == "json":
        data = _load(value)
        if type(data) is dict:
            data = data["events"] if set(data) == {"events"} else [data]
        require(type(data) is list, "JSON 应为单个事件、事件数组或仅含 events 数组的对象。")
        pairs = enumerate(data, 1)
    elif ext == "jsonl":
        pairs = _lines(value)
    else:
        pairs = _csv_rows(value)
    output = []
    for n, row in pairs:
        require(len(output) < row_limit, f"每批最多 {row_limit} 条事件。", 413)
        try:
            output.append(normalize(row))
        except EventError as exc:
            raise EventError(f"第 {n} {'项' if ext=='json' else '行'}：{exc.reason}", exc.status) from None
    require(output, "没有发现可用事件。")
    return output


def _literal(value):
    if value is None:
        return ""
    data = value if isinstance(value, str) else encoded(value)
    return "'" + data if FORMULA.match(data) else data


def export(records, ext):
    """Do not export first-receipt metadata as proof of origin."""
    payload = [{k: row[k] for k in FIELDS if k in row} for row in records]
    if ext == "json":
        return encoded(payload).encode("utf-8")
    if ext == "jsonl":
        return "".join(encoded(row) + "\n" for row in payload).encode("utf-8")
    require(ext == "csv", "不支持的导出格式。")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(FIELDS)
    for row in payload:
        writer.writerow([_literal(row.get(k)) for k in FIELDS])
    return buf.getvalue().encode("utf-8-sig")

