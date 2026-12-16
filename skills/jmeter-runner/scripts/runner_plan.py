"""Reviewable load, decision criteria and allowances. All costs in seconds."""

import copy
import ctypes
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path

from jmx_http import origin
from metrics import REPEAT_MIN_PCT

REQUIRED = ("origin", "selected", "repeatable", "start", "end")


def integer(value, minimum=1):
    if type(value) is not int or not minimum <= value <= 2_147_483_647:
        raise ValueError(f"并发、时长、步长和次数须为不小于 {minimum} 的有效整数。")
    return value


def _mapping(value, allowed):
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError("计划字段无效，请核对名称、层次和取值类型。")
    return value


def _budget(options, duration, count):
    overhead = {"trial": 30, "prepare": 10, "wait": 5, "report": 15}
    overhead.update(_mapping(options.get("overhead", {}), overhead.keys()))
    extra = sum(integer(overhead[k], 0) for k in ("prepare", "wait", "report"))
    trial = integer(overhead["trial"], 0) + extra
    stage = duration + extra
    supplied = _mapping(options.get("limits", {}), {
        "coarse", "fine", "repeat", "target_runs", "batch_runs", "target_seconds", "batch_seconds",
    })
    limits = {"coarse": 5, "fine": 3, "repeat": 2, **supplied}
    integer(limits["coarse"])
    integer(limits["fine"], 0)
    if integer(limits["repeat"], 0) < 1:
        raise ValueError("每个接口至少预留一次复验。")
    runs = sum(limits[k] for k in ("coarse", "fine", "repeat"))
    seconds = trial + runs * stage
    warnings = []
    for scope, factor in (("target", 1), ("batch", count)):
        cap = integer(limits.setdefault(scope + "_runs", factor * runs), 0)
        time = integer(limits.setdefault(scope + "_seconds", factor * seconds), 0)
        if cap < 2 * factor or time < (trial + 2 * stage) * factor:
            name = "单接口" if scope == "target" else "整批"
            raise ValueError(name + "预算不足以保留试跑、准备、等待、报告、首档和一次复验。")
        if cap < factor * runs or time < factor * seconds:
            warnings.append("预算短于全额估算，达到次数或时间上限前须缩减探索并保留复验。")
    estimate = {"trial_runs": count, "formal_seconds": duration * runs * count,
                "target_seconds": seconds, "batch_seconds": seconds * count,
                "trial_cost": trial, "stage_cost": stage}
    return limits, overhead, estimate, warnings


def _ladder(options, coarse):
    start, end = integer(options["start"]), integer(options["end"])
    step = integer(options.get("step", 50))
    if end < start or (coarse == 1 and end != start):
        raise ValueError("粗测范围或次数无法同时保留起点和上限。")
    if end > start:
        covered = step * (coarse - 1)
        step *= (end - start + covered - 1) // covered
    return step, [*range(start, end, step), end]


def _output(directory):
    if directory is None:
        desktop = Path.home() / "Desktop"
        if os.name == "nt":
            # CSIDL_DESKTOPDIRECTORY, ask for the configured path without creating it.
            buffer = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x4010, None, 0, buffer):
                raise ValueError("无法获取当前用户桌面，请指定本机输出目录。")
            desktop = Path(buffer.value)
        directory = str(desktop / "jmeter" / "runner")
    try:
        if not isinstance(directory, str) or not directory.strip() or directory.startswith(("\\\\", "//")):
            raise ValueError
        path = Path(directory).resolve()
        if path.drive.startswith("\\\\") or (path.exists() and not path.is_dir()):
            raise ValueError
        return str(path)
    except (OSError, ValueError, RuntimeError):
        raise ValueError("请指定本机可用的输出目录。") from None


def _criteria(custom, defaults=None):
    defaults = defaults or {"p95_ms": "2500", "error_pct": "0.5", "min_samples": None}
    values = {**defaults, **_mapping(custom, defaults.keys())}
    if values["min_samples"] is not None:
        integer(values["min_samples"])
    for key in ("p95_ms", "error_pct"):
        try:
            number = Decimal(str(values[key]))
            if not number.is_finite() or number < 0 or (key == "error_pct" and number > 100):
                raise ValueError
            values[key] = str(number)
        except (InvalidOperation, ValueError):
            raise ValueError("P95 需为非负毫秒数，错误率上限应在 0 至 100 之间。") from None
    return values


def build_plan(scan, options):
    _mapping(options, {*REQUIRED, "step", "duration", "ramp", "output", "thresholds", "overrides",
                       "limits", "overhead"})
    if not all(key in options for key in REQUIRED):
        raise ValueError("请补齐环境、接口、可重复调用许可及并发范围。")
    for key in ("selected", "repeatable"):
        values = options[key]
        if (not isinstance(values, list) or not values
                or not all(isinstance(k, str) and k in scan.items for k in values)
                or len(values) != len(set(values))):
            raise ValueError("请按启用项编号列出所选接口和可重复调用的接口。")
    selected = set(options["selected"])
    if not selected.issubset(options["repeatable"]):
        raise ValueError("所选接口尚未全部明确允许重复调用。")
    scan.require(selected)
    approved = origin(options["origin"])
    if any(scan.origins[k] != approved for k in selected):
        raise ValueError("所选接口的生效环境与指定目标环境不一致。")
    defaults = _criteria(options.get("thresholds", {}))
    overrides = _mapping(options.get("overrides", {}), selected)
    targets = [
        {**t, "thresholds": _criteria(overrides.get(t["id"], {}), defaults)}
        for t in scan.targets if t["id"] in options["selected"]
    ]
    duration = integer(options.get("duration", 180))
    ramp = integer(options.get("ramp", 10), 0)
    if ramp >= duration:
        raise ValueError("升压时间必须短于每个正式档总时长。")
    limits, overhead, estimate, warnings = _budget(options, duration, len(targets))
    step, tiers = _ladder(options, limits["coarse"])
    plan = {
        "source": str(scan.path), "sha256": scan.sha256, "options": copy.deepcopy(options),
        "targets": targets, "repeatable": list(options["repeatable"]), "origin": approved,
        "output": _output(options.get("output")), "step": step, "tiers": tiers,
        "duration": duration, "ramp": ramp, "limits": limits, "overhead": overhead,
        "trial": {"threads": 1, "loops": 1}, "repeat_min_pct": REPEAT_MIN_PCT,
        "protection": {"interval": 10, "error_pct": 10, "consecutive": 2, "silence": 120},
        "estimate": estimate, "warnings": sorted(set(warnings)),
    }
    plan["files"] = {node.position: sha for node, (_, sha, _) in scan.files_for(selected).items()}
    plan["target_digests"] = {key: scan.target_digest(key) for key in selected}
    try:
        payload = json.dumps(plan, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        raise ValueError("计划选项须为有效 JSON。") from None
    plan["digest"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return plan
