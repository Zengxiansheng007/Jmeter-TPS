"""Assess a single JMeter 5.6.3 stage without recalculating any reported metric."""

import csv
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import struct
import subprocess
from sys import float_info
import time

from jmeter_cli import launcher, report_title
from metrics import dashboard_display
from protection import confirms_jtl
from report_time import check_timestamp, recovery_input, sample_period


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _exclude(status, reason, report=None, samples=None, *, scope="target"):
    return {"status": status, "reason": reason, "scope": scope, "report": report, "samples": samples,
            "tps": None, "p95_ms": None, "error_pct": None, "display": {}}


def _check_jtl(path, label):
    """Check the CSV evidence for the execution, without deriving performance data."""
    try:
        with path.open("rb") as source:
            source.seek(-1, 2)
            if source.read(1) != b"\n":
                raise ValueError
        with path.open(encoding="utf-8-sig", newline="") as source:
            rows = csv.reader(source, strict=True)
            fields = next(rows, [])
            required = {"timeStamp", "elapsed", "label", "responseCode", "success"}
            if not required.issubset(fields) or len(set(fields)) != len(fields):
                raise ValueError
            count = 0
            active = set() if "grpThreads" in fields else None
            for count, row in enumerate(rows, 1):
                sample = dict(zip(fields, row, strict=True))
                if sample["label"] != label:
                    return _exclude("invalid", "JTL 混入其他目标，暂停整批", scope="batch")
                if sample["success"] not in ("true", "false") or not sample["elapsed"].isdecimal():
                    raise ValueError
                check_timestamp(sample["timeStamp"])
                if active is not None:
                    raw = sample["grpThreads"]
                    if re.fullmatch(r"[0-9]{1,10}", raw):
                        active.add(int(raw))
                    else:
                        active = None
            if not count:
                return _exclude("invalid", "JTL 零样本，排除本档")
            return count, sorted(active) if active else None
    except (OSError, ValueError, OverflowError, csv.Error):
        return _exclude("unknown", "同档 JTL 缺失、不完整或格式不符，暂停该接口")


class _TargetMismatch(ValueError):
    """The evidence is not isolated to the expected sampler."""


def _dashboard(report, index, label, percentiles):
    """Decode only the table JSON literal. Never execute the supplied dashboard script."""
    if 'id="statisticsTable"' not in index or 'src="content/js/dashboard.js"' not in index:
        raise ValueError
    script = (report / "content/js/dashboard.js").read_text(encoding="utf-8")
    starts = list(re.finditer(r'^\s*createTable\(\$\("#statisticsTable"\),\s*', script, re.MULTILINE))
    if len(starts) != 1:
        raise ValueError
    decoder = json.JSONDecoder(parse_float=Decimal, object_pairs_hook=_unique)
    table, _ = decoder.raw_decode(script, starts[0].end())
    titles = table["titles"]
    config = tuple(percentiles)
    if (len(config) != 3 or config.count(95) != 1
            or titles[7:12] != ["Median", *(f"{n}th pct" for n in config), "Transactions/s"]):
        raise ValueError
    rows = table["items"]
    if len(rows) != 1 or rows[0]["data"][0] != label:
        raise _TargetMismatch
    data = rows[0]["data"]
    if len(data) != len(titles):
        raise ValueError
    return config.index(95) + 1, data


def _generate(stage, label, output, config, home, timeout):
    # Work in a fresh directory. Never load properties, classes or scripts beside a supplied JTL.
    scratch = stage / ".recovery"
    deadline = time.monotonic() + timeout
    command = launcher(stage, label, jmeter_home=home, percentiles=config,
                       timeout=min(timeout, 30), scratch=scratch)
    generated = scratch / "dashboard"
    with recovery_input(stage / "result.jtl", scratch, deadline) as source:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        with (scratch / "console.log").open("xb") as console:
            subprocess.run(
                command + ["-g", str(source), "-o", str(generated), "-j", "jmeter.log"],
                cwd=scratch, stdout=console, stderr=subprocess.STDOUT, check=True, timeout=remaining,
            )
        generated.rename(output)


def assess(stage, label, *, complete, p95_ms=2500, error_pct=0.5, min_samples=None,
           percentiles=(90, 95, 99), jmeter_home=None, timeout=120, source_title=None,
           require_summary=False):
    """Read one stage. Only a confirmed complete execution may trigger offline recovery.

    Runner sets require_summary for every stage. External callers without
    engine logs must independently verify provenance and the entire JTL before
    asserting complete=True. A syntactically valid prefix is insufficient.
    For a non-Runner report, supply source_title only after verifying its provenance.
    The returned decimals are strings. Use display only for presentation.
    """
    try:
        p95_ms, error_pct = Decimal(str(p95_ms)), Decimal(str(error_pct))
        if (not p95_ms.is_finite() or p95_ms < 0 or not error_pct.is_finite() or not 0 <= error_pct <= 100
                or min_samples is not None and (type(min_samples) is not int or min_samples < 1)):
            raise ValueError
    except (InvalidOperation, ValueError):
        return _exclude("unknown", "合规判据无效，暂停该接口")
    try:
        return _read(Path(stage).resolve(), label, complete, (p95_ms, error_pct, min_samples),
                     percentiles, jmeter_home, timeout, source_title, require_summary)
    except (OSError, ValueError, InvalidOperation, RecursionError):
        return _exclude("unknown", "原生报告或本档材料无法读取，暂停该接口")


def _read(stage, label, complete, thresholds, percentiles, jmeter_home, timeout, source_title, require_summary):
    report = stage / "report"
    if not report.exists() or (report.is_dir() and not any(report.iterdir())):
        report = stage / "report-recovered"
        source_title = None
    entry = f"{report.name}/index.html" if (report / "index.html").is_file() else None
    if complete is False:
        return _exclude("invalid", "执行提前结束，排除本档", entry)
    if complete is not True:
        return _exclude("unknown", "无法确认本档执行完整，暂停该接口", entry)
    jtl = stage / "result.jtl"
    existing = report.exists()
    rows, active = None, None
    if require_summary or jtl.exists() or not existing:
        checked = _check_jtl(jtl, label)
        if isinstance(checked, dict):
            rows = checked
        else:
            rows, active = checked
        # A local CSV fault must not conceal a foreign batch or mixed dashboard.
        if isinstance(rows, dict) and (rows["scope"] == "batch" or not existing):
            return rows
    if not existing:
        if not confirms_jtl(stage, rows, required=require_summary):
            return _exclude("unknown", "无法用结束摘要核实 JTL 完整性，保留本档材料并暂停该接口")
        try:
            _generate(stage, label, report, percentiles, jmeter_home, timeout)
        except (OSError, ValueError, OverflowError, csv.Error, subprocess.SubprocessError):
            return _exclude("unknown", "JMeter 离线生成失败，请核对引擎与完整 JTL。保留原材料并暂停该接口")
        if (report / "index.html").is_file():
            entry = f"{report.name}/index.html"
    if entry is None:
        return _exclude("unknown", "缺少原生报告首页，暂停该接口")
    title = source_title or report_title(stage, label)
    try:
        index = (report / "index.html").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return _exclude("unknown", "原生报告首页无法读取，暂停该接口")
    if ((source_title and source_title.startswith("Runner-"))
            or re.findall(r"<title>([^<]*)</title>", index) != [title]):
        return _exclude("unknown", "报告与本批次、接口、执行序号或目标标签不符，暂停整批", scope="batch")
    try:
        column, data = _dashboard(report, index, label, percentiles)
    except _TargetMismatch:
        return _exclude("unknown", "原生统计表未能唯一匹配目标接口，暂停整批", scope="batch")
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return _exclude("unknown", "原生统计表、目标或 P95 列与实际百分位配置无法核对", entry)
    try:
        stats = json.loads((report / "statistics.json").read_text(encoding="utf-8"),
                           parse_float=Decimal, object_pairs_hook=_unique)
    except (OSError, ValueError):
        return _exclude("unknown", "statistics.json 缺失、损坏或字段重复", entry)
    if (not isinstance(stats, dict) or label == "Total" or not isinstance(stats.get(label), dict)
            or stats[label].get("transaction") != label):
        return _exclude("unknown", "缺少唯一匹配的目标统计行，暂停整批", scope="batch")
    if stats.keys() - {label, "Total"}:
        return _exclude("invalid", "混入其他目标，暂停整批", scope="batch")
    if isinstance(rows, dict):
        return rows
    samples = stats[label].get("sampleCount")
    if rows is not None and type(samples) is int and samples != rows:
        return _exclude("unknown", "JTL 与原生样本数不符，无法确认本档完整性，暂停整批", scope="batch")
    # A dashboard generated from a truncated JTL will agree with its truncated input.
    if existing and rows is not None and not confirms_jtl(stage, rows, required=require_summary):
        return _exclude("unknown", "无法用结束摘要核实 JTL 完整性，保留本档材料并暂停该接口", entry)
    result = _judge(stats[label], data, column, entry, *thresholds)
    # A complete nonempty stage can be excluded solely by the ranking sample floor.
    # Keep its native observations when both report rows agree on the sample count.
    if result["samples"] and result["samples"] == data[1]:
        start, end = sample_period(index)
        result.update(sample_start=start, sample_end=end, active_threads=active)
    return result


def _judge(row, data, column, entry, p95_ms, error_pct, min_samples):
    samples = row.get("sampleCount")
    if type(samples) is not int or samples < 0:
        return _exclude("unknown", "原生 sampleCount 缺失或无效", entry)
    if samples == 0:
        return _exclude("invalid", "零样本，排除本档", entry, samples)
    if min_samples is not None and samples < min_samples:
        return _exclude("invalid", f"样本数低于已确认下限 {min_samples}", entry, samples)
    values = {}
    for key, metric in (("tps", "throughput"), ("error_pct", "errorPct"), ("p95_ms", f"pct{column}ResTime")):
        value = row.get(metric)
        maximum = 100 if key == "error_pct" else Decimal.from_float(float_info.max)
        if type(value) not in (int, Decimal) or not 0 <= value <= maximum:
            name = "P95" if key == "p95_ms" else metric
            return _exclude("unknown", f"原生 {name} 缺失或无效，暂停该接口", entry, samples)
        values[key] = value
    # JSON errorPct is binary32 in 5.6.3 while the HTML literal can have more digits.
    if (type(data[3]) not in (Decimal, int) or not 0 <= data[3] <= 100
            or struct.pack("!f", data[3]) != struct.pack("!f", values["error_pct"])
            or (data[1], data[7 + column], data[11]) != (samples, values["p95_ms"], values["tps"])):
        return _exclude("unknown", "原生统计表与 statistics.json 读数不符，暂停整批", scope="batch")
    failures = []
    if values["p95_ms"] > p95_ms:
        failures.append(f"P95 {values['p95_ms']} ms 超过 {p95_ms} ms")
    if values["error_pct"] > error_pct:
        failures.append(f"错误率 {values['error_pct']}% 超过 {error_pct}%")
    reason = "、".join(failures) or "合规"
    if min_samples is None:
        reason += "。未设样本下限，请留意少样本风险"
    return {
        "status": "over" if failures else "compliant", "reason": reason, "samples": samples, "scope": "target",
        "report": entry, "display": {k: dashboard_display(v) for k, v in values.items()},
        **{k: str(v) for k, v in values.items()},
    }
