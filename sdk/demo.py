"""A real local, six-role exercise; original illustrative input, no LLM or network calls beyond loopback."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import csv
import hashlib
import json
from pathlib import Path
import re
from statistics import mean, median
from time import sleep

from .client import StudioClient

# These are made-up teaching observations, NOT a benchmark of this computer or any service.
SAMPLES = (12, 18, 21, 23, 25, 27, 30, 32, 34, 38, 42, 46)
LIMIT = 40
ROLES = {
    "lead": ("统筹", "协调脚本", "plan", "确定样例与阈值", [], "plan.json"),
    "reader": ("采集", "数据整理脚本", "collect", "生成教学数据表", ["plan"], "observations.csv"),
    "latency": ("时延", "描述统计脚本", "timing", "计算均值与中位数", ["collect"], "latency.json"),
    "quality": ("达标率", "阈值统计脚本", "quality", "统计达标样本", ["collect"], "quality.json"),
    "editor": ("写作", "报告组装脚本", "compose", "合成可读报告", ["timing", "quality"], "report.md"),
    "checker": ("复核", "独立复算脚本", "verify", "逐文件核对数值", ["compose"], "audit.json"),
}


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
        f.write("\n")


def _check_files(folder: Path) -> dict[str, bool]:
    """Re-read each artifact. Independent arithmetic, not a replay of worker return values."""
    checks = {"lead": _read(folder/"plan.json") == {"count": len(SAMPLES), "limit_ms": LIMIT}}
    with (folder/"observations.csv").open(encoding="utf-8", newline="") as f:
        header, *rows = csv.reader(f)
    checks["reader"] = (header == ["index", "delay_ms"] and
                        rows == [[str(i), str(n)] for i, n in enumerate(SAMPLES, 1)])
    values = sorted(SAMPLES)
    n = len(values)
    average = str((Decimal(sum(values)) / n).quantize(Decimal("0.01")))
    mid = str((Decimal(values[(n-1)//2] + values[n//2])/2).quantize(Decimal("0.01")))
    passed = n - sum(1 for value in values if value > LIMIT)
    rate = str((Decimal(100 * passed) / n).quantize(Decimal("0.01")))
    checks["latency"] = _read(folder/"latency.json") == {"mean_ms": average, "median_ms": mid}
    checks["quality"] = _read(folder/"quality.json") == {"passed": passed, "rate_pct": rate}
    report = (folder/"report.md").read_text(encoding="utf-8").splitlines()
    checks["editor"] = report[-4:] == [
        f"- 样本数：{n}", f"- 平均时延：{average} ms", f"- 中位时延：{mid} ms",
        f"- 达标（≤ {LIMIT} ms）：{passed}/{n}，即 {rate}%"
    ]
    return checks


def run_demo(base_url: str, project: str, output_root=None, *, delay: float = 0.75):
    """Run once in a fresh directory. Never open user-selected paths or names from incoming events."""
    client = StudioClient(base_url, project)
    if not re.fullmatch(r"demo-[A-Za-z0-9_-]{1,75}", project):
        raise ValueError("演示项目名须以 demo- 开头，并只用英文、数字、横线或下划线。")
    if not 0 <= delay <= 1:
        raise ValueError("演示停顿超出范围。")
    base = Path(output_root) if output_root is not None else Path(__file__).resolve().parents[1]/"runtime"
    folder = base / project
    folder.mkdir(parents=True, exist_ok=False)
    files = {agent: folder / role[-1] for agent, role in ROLES.items()}
    versions = {}

    def log(agent, kind, **fields):
        client.emit(agent, kind, task=ROLES[agent][2], **fields)

    def published(agent, text):
        path = files[agent]
        digest = _digest(path)
        versions[agent] = digest
        log(agent, "artifact", artifact=agent+"-file", path=project+"/"+path.name,
            version=digest, text=text)
        log(agent, "status", status="completed", text="已写入并计算文件 SHA-256")

    def review(reviewer, author, valid, text):
        for kind in ("test", "review"):
            client.emit(reviewer, kind, artifact=author+"-file", task=ROLES[author][2],
                        version=versions[author], result="pass" if valid else "fail", text=text)

    def metric(agent):
        try:
            log(agent, "status", status="running", text="并行读取刚写出的 CSV")
            with files["reader"].open(encoding="utf-8", newline="") as f:
                values = [int(r["delay_ms"]) for r in csv.DictReader(f)]
            sleep(delay)  # Deliberate teaching pauses, not inference or benchmark duration.
            if agent == "quality":
                count = sum(x <= _read(files["lead"])["limit_ms"] for x in values)
                pct = format(100 * count / len(values), ".2f")
                _write(files[agent], {"passed": count, "rate_pct": pct})
                published(agent, f"{count}/{len(values)} 条达到阈值")
            else:
                value, mid = format(mean(values), ".2f"), format(median(values), ".2f")
                _write(files[agent], {"mean_ms": value, "median_ms": mid})
                published(agent, f"均值 {value} ms，中位数 {mid} ms")
        except Exception:
            log(agent, "status", status="failed", text="统计未完成，未写通过结论。")
            raise

    for agent, (name, role, *_rest) in ROLES.items():
        parent = {"parent": "lead"} if agent != "lead" else {}
        client.emit(agent, "agent", name=name, role=role, model="Python · 无模型", **parent)
    active = "lead"
    try:
        for agent, (_, _, _, title, deps, _) in ROLES.items():
            log(agent, "task", title=title, status="running" if agent=="lead" else "waiting", depends=deps)
        log("lead", "activity", text="本机脚本实际运行；数据为教学样本，过程包含展示停顿，不消耗模型 Token。")
        sleep(delay)
        _write(files["lead"], {"count": len(SAMPLES), "limit_ms": LIMIT})
        published("lead", "已固定样本数和达标阈值")
        active = "reader"
        log(active, "status", status="running")
        with files[active].open("x", encoding="utf-8", newline="") as f:
            out = csv.writer(f)
            out.writerow(["index","delay_ms"])
            out.writerows(enumerate(SAMPLES, 1))
        sleep(delay)
        published(active, f"写入 {len(SAMPLES)} 个内置教学样本，非真实设备测量")
        active = ""
        with ThreadPoolExecutor(2, thread_name_prefix="studio-metric") as pool:
            list(pool.map(metric, ["latency", "quality"]))
        active = "editor"
        log(active, "status", status="running")
        plan, timing, quality = (_read(files[x]) for x in ("lead","latency","quality"))
        text = ("# 本机统计 · 时延样例\n\n"
                "使用内置虚构观测值练习并行计算。下列数字不是实测设备性能。\n\n"
                f"- 样本数：{plan['count']}\n"
                f"- 平均时延：{timing['mean_ms']} ms\n"
                f"- 中位时延：{timing['median_ms']} ms\n"
                f"- 达标（≤ {plan['limit_ms']} ms）：{quality['passed']}/{plan['count']}，即 {quality['rate_pct']}%\n")
        sleep(delay)
        with files[active].open("x", encoding="utf-8", newline="\n") as f:
            f.write(text)
        published(active, "报告已生成，数值待另一角色复算")
        active = "checker"
        log(active, "status", status="running")
        checks = _check_files(folder)
        for author, match in checks.items():
            sleep(delay / 3)
            match = match and versions[author] == _digest(files[author])
            checks[author] = match
            review("checker", author, match, "文件摘要和独立复算一致" if match else "复核不一致，请检查文件。")
        if not all(checks.values()):
            raise ValueError("复算不一致。")
        _write(files[active], {"results":checks, "sha256":dict(versions)})
        published(active, "逐项核对完成，保存文件摘要及判定")
        active = ""
        sleep(delay/2)
        evidence = _read(files["checker"])
        valid = (evidence["results"] == {k:True for k in ROLES if k != "checker"}
                 and evidence["sha256"] == {k:_digest(p) for k,p in files.items() if k != "checker"}
                 and versions["checker"] == _digest(files["checker"]))
        review("lead", "checker", valid, "重新核对审计清单和原文件摘要" if valid else "审计清单不一致")
        if not valid:
            raise ValueError("审计确认失败。")
        log("lead","activity",text="本机统计与复算结束。软件角色交叉核验，不代表人工审查。")
    except Exception:
        if active:
            log(active, "status", status="failed", text="任务中止，输出未通过完整校验。")
        raise
    return {"project":project,"events":client.sent,"report":project+"/report.md","verified":True}
