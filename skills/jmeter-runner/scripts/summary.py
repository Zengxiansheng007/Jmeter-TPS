"""Publish the latest complete Runner snapshot as one self-contained Chinese report."""

from contextlib import suppress
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from html import escape
from pathlib import Path
import re
import uuid

from jmx_tree import display_name
from metrics import REPEAT_MIN_PCT, dashboard_display, reproduced
from report_time import valid_stamp
from summary_plot import analysis, charts


_BATCH = {"running": "进行中", "completed": "已完成", "paused": "已暂停",
          "partial": "部分暂停", "stopped": "已中止"}
_STATUS = {"pending": "未执行", "skipped": "未执行", "running": "进行中", "paused": "暂停",
           "passed": "复验通过", "failed": "复验失败", "no_candidate": "无合规档",
           "unverified": "未复验", "stopped": "中止", "unknown": "不可判定"}
_PHASE = {"trial": "试跑", "coarse": "粗测", "fine": "细测", "repeat": "复验"}
_VERDICT = {"passed": "试跑通过", "failed": "试跑失败", "compliant": "合规",
            "over": "超标", "invalid": "无效", "unknown": "不可判定",
            "stopped": "中止", "paused": "暂停"}
_UNITS = {"tps": "", "p95_ms": " ms", "error_pct": "%"}


_TERMS = {
    "TPS", "ms", "P", "JMX", "JTL", "JMeter", "JSON", "HTTP", "HTTPS", "CSV", "GUI", "JVM",
    "statistics", "json", "throughput", "sampleCount", "errorPct", "UTC", "T", "Z", "E", "JDK", "JAVA", "HOME",
}
_COUNT = r"[0-9]{1,10}/[0-9]{1,10}"
_QUOTA = re.compile(rf"本接口正式执行 {_COUNT} 次。粗测 {_COUNT}，细测 {_COUNT}，复验 {_COUNT}。")
# Match complete diagnostic words only. A status prefix does not make trailing
# free text public. Unknown vocabulary stays in the local batch record.
_DIAGNOSTICS = re.compile("|".join(sorted("""
    合规 超标 未通过 通过 失败 无效 不可判定 普通 唯一 其他 混入 排除 本档 同档 测量 零样本
    目标 标签 接口 请求 响应 断言 业务 成功 样本数 样本 低于 超过 错误率 百分位 读数 判据
    原生 统计表 统计行 报告 首页 序号 原材料 材料 诊断 日志 采样 记录 字段 格式 损坏 重复
    匹配 读取 保留 核对 核实 生成 离线 完整性 完整 确认 证据 引擎 报错 配置 缺少 缺失 不符
    有效 未设 下限 留意 风险 小样本 等待 准备 试跑 调用 启动 线程数 线程 升压 提前 结束
    计划 正式 档位 执行 完成 权限 环境 安装 工作目录 运行 异常 退出 保护 中止 条件 连续
    区间 摘要 收到 停止 用户 要求 暂停 整批 批次 本批 时间 上限 影响 范围 不明 实际
    原因 此前 处理 查阅 结果 剩余 预算 首档 复验 额度 耗尽 部分 输入 授权 重新 预检 完毕
    最后 使用 已达 本机 长时间 并发 可测 实测 未测 之间 整数 中点 批准 阶梯 粗测 达到
    增长 尚未 探明 性能 峰值 补测 细测 递补 首次 排名 优先 后续 测试 探索 选档 规则
    次数 最低 找到 已用尽 已用完 预留 一次 候选 顺序 一致 两次 所有 尝试 安排 并列
    依赖 变更 失效 汇总 更新 恢复 编号 脚本 原批次 负载 需要 下的 私有 指定 三个 恰好一列
    出现 恰有 不足以 不足 无法 仍在 取 与 或 请 该 均 不 有 以 的 用 为 和 已 未
    可 能 按 须 但 多 次 本 并 且 在 第 时 秒 列 原 档 少 零 无 高 总
""".split(), key=len, reverse=True)))


def _reason(text):
    """Only accept public Runner diagnostics. Never copy arbitrary engine messages."""
    if not text:
        return ""
    if _QUOTA.fullmatch(text):
        return text
    words = set(re.findall(r"[^\W\d_]+", _DIAGNOSTICS.sub(" ", text)))
    if (words - _TERMS
            or re.search(r"[/\\@<>&]|(?:[0-9]+\.){3}[0-9]+", text)):
        return "详情已隐藏，请在本机核对记录"
    return escape(text)


def _integer(value, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError
    return value


def _number(value):
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError
    return number


def _local_file(path):
    try:
        return path.is_file() and path.resolve() == path
    except (OSError, RuntimeError):
        return False


def _evidence(batch, target, stage):
    """Only link the confirmed local entry, including native offline recovery."""
    key, name = target["id"], target["name"].replace(" ", "")
    directory = stage.get("directory") or ""
    if not re.fullmatch(rf"(?:[0-9]+_)?{key}(?:_{name})?/[0-9]+_{stage['phase']}_{stage['threads']}", directory):
        return dict(href=None, materials="未能确认本档目录，缺少可核对的原生报告")
    report = stage.get("report")
    path = batch / directory
    href = None
    have, missing = [], []
    if report in ("report/index.html", "report-recovered/index.html") and _local_file(path / report):
        href = f"{directory}/{report}"
        have.append("报告首页")
        for filename in ("statistics.json", "content/js/dashboard.js"):
            if not _local_file((path / report).parent / filename):
                missing.append(Path(filename).name)
        if not missing and not stage.get("missing"):
            return dict(href=href, materials="")
    else:
        missing.append("可核对的原生报告")
    for filename in ("plan.jmx", "result.jtl", "jmeter.log", "console.log"):
        (have if _local_file(path / filename) else missing).append(filename)
    materials = ("已保留 " + "、".join(have) + "。") if have else ""
    if missing:
        materials += "缺少 " + "、".join(missing)
    return dict(href=href, materials=materials)


def _record(batch, target, stage):
    _PHASE[stage["phase"]]
    _VERDICT[stage["status"]]
    _integer(stage["threads"])
    if stage.get("samples") is not None:
        _integer(stage["samples"], 0)
    values, display = {}, {}
    for metric in _UNITS:
        if stage.get(metric) is not None:
            values[metric] = _number(stage[metric])
            text = stage.get("display", {}).get(metric)
            if not isinstance(text, str) or not re.fullmatch(r"[0-9]+\.[0-9]{2}", text):
                text = dashboard_display(values[metric])
            display[metric] = text
    entry = dict(stage, **values, **_evidence(batch, target, stage),
                 display=display, reason=_reason(stage.get("reason")))
    incomplete = values.keys() != _UNITS.keys() or not stage.get("samples")
    if stage["status"] in ("compliant", "over") and incomplete:
        entry.update(status="unknown", reason="缺少本档完整读数或有效样本")
    return entry


def _pair(target):
    """Never promote a candidate. Reject a claimed winner without both valid readings."""
    if target["status"] != "passed":
        return None
    pair = [s for s in target["stages"] if s["threads"] == target["winner"] and s["phase"] != "trial"]
    if (len(pair) == 2 and pair[0]["phase"] in ("coarse", "fine") and pair[1]["phase"] == "repeat"
            and all(s["status"] == "compliant" for s in pair) and reproduced(pair[0]["tps"], pair[1]["tps"])):
        return pair
    target.update(winner=None, status="unknown", reason="缺少可核对的同档通过记录")


def _prepare(batch, item, tiers):
    if not re.fullmatch(r"T[0-9]{2,}", item["id"]):
        raise ValueError
    thresholds = item["thresholds"]
    minimum = thresholds.get("min_samples")
    target = dict(item, name=display_name(item["name"], item["id"]), tiers=tiers)
    target["thresholds"] = {"p95_ms": _number(thresholds["p95_ms"]),
                            "error_pct": _number(thresholds["error_pct"]),
                            "min_samples": _integer(minimum) if minimum is not None else None}
    target["stages"] = [_record(batch, target, s) for s in item["stages"]]
    target["winner"] = _integer(item["winner"]) if item["status"] == "passed" and item.get("winner") else None
    target["pair"] = _pair(target)
    return target


def _name(target):
    key, label = target["id"], target["name"]
    return f'<span class="id">{key}</span> ' + (label if label != f"接口 {key}" else "接口")


def _badge(state, text):
    return f'<strong class="state {state}">{text}</strong>'


def _reading(stage, metric, *, link=False):
    if stage.get(metric) is None:
        return "—"
    text = stage["display"][metric] + _UNITS[metric]
    if link and stage["href"]:
        phase = "复验" if stage["phase"] == "repeat" else "首次"
        title = f'{phase}原值 {stage[metric]}{_UNITS[metric]} · 打开本档原生报告'
        return f'<a href="{stage["href"]}" title="{title}">{text}</a>'
    return text


def _row(target):
    key, state, stages = target["id"], target["status"], target["stages"]
    status, reason = _STATUS[state], _reason(target.get("reason"))
    if state == "failed" and any(s["phase"] == "trial" and s["status"] == "failed" for s in stages):
        status = "试跑失败"
    cells = "<td>—</td>" * 5
    if target["pair"]:
        first, repeat = target["pair"]
        earlier = [str(s["threads"]) for s in stages if s["phase"] == "repeat" and s != repeat]
        if earlier:
            status = "递补通过"
            reason = f"{'、'.join(earlier)} 并发复验未通过"
        else:
            reason = "两次合规，达到复验要求"
        cells = (f'<td>{target["winner"]}</td><td>{_reading(first, "tps", link=True)}</td>'
                 + "".join(f'<td>{_reading(repeat, k, link=True)}</td>' for k in _UNITS))
    return (f'<tr><th scope="row"><a href="#{key}">{_name(target)}</a></th>{cells}'
            f'<td class="reason">{_badge(state, status)} {reason}</td></tr>')


def _verdict(stage, target):
    phase, state = stage["phase"], stage["status"]
    verdict = _VERDICT[state]
    reason = stage["reason"].split("。未设样本下限")[0]
    if phase == "repeat" and state == "compliant":
        first = next((s for s in target["stages"] if s["phase"] in ("coarse", "fine")
                      and s["threads"] == stage["threads"]), None)
        if first and first.get("tps") is not None and not reproduced(first["tps"], stage["tps"]):
            return _badge("failed", "复验失败"), f"总 TPS 低于首次的 {REPEAT_MIN_PCT}%"
        if stage["threads"] == target["winner"]:
            return _badge("passed", "复验通过"), ""
    if phase == "repeat" and state == "over":
        verdict = "复验失败"
    return _badge(state, verdict), "" if reason == verdict else reason


def _observations(stage):
    """A setting is not a measurement. Preserve native per-sample counts and timestamps."""
    active = stage.get("active_threads")
    observed = "—"
    if isinstance(active, list) and active and all(type(n) is int and 0 <= n <= 2**31 - 1 for n in active):
        observed = "、".join(map(str, active)) if len(active) <= 4 else f"{active[0]} … {active[-1]}"
    seconds = stage.get("planned_duration")
    duration = f"{seconds} 秒" if type(seconds) is int and seconds > 0 else "—"
    if stage["phase"] == "trial":
        duration = "单次"
    start, end = stage.get("sample_start"), stage.get("sample_end")
    if not (valid_stamp(start) and valid_stamp(end) and start <= end):
        start = end = "—"
    return (f'<td>{observed}</td><td>{duration}</td>'
            f'<td class="stamp">{start}</td><td class="stamp">{end}</td>')


def _stage_row(seq, stage, target):
    phase, href = _PHASE[stage["phase"]], stage["href"]
    if href:
        label = "离线恢复" if "report-recovered/" in href else "原生报告"
        description = f'{target["id"]} 第 {seq} 次执行 · {phase} {stage["threads"]} 并发 · {label}'
        entry = f'<a href="{href}" aria-label="{description}">{label}</a>'
    else:
        entry = "无报告"
    samples = stage.get("samples")
    metrics = "".join(f'<td>{_reading(stage, k)}</td>' for k in _UNITS)
    info = f'<small>{stage["materials"]}</small>' if stage["materials"] else ""
    verdict, reason = _verdict(stage, target)
    chosen = ' class="chosen"' if target["pair"] and stage in target["pair"] else ""
    return (f'<tr{chosen}><th scope="row"><span>{seq:02}</span> {phase}</th>'
            f'<td class="configured">{stage["threads"]}</td>{_observations(stage)}'
            f'{metrics}<td>{samples if samples is not None else "—"}</td>'
            f'<td class="reason">{verdict} {reason}{info}</td><td>{entry}</td></tr>')


def _sources(target):
    notes = "".join(f"<li>{_reason(note)}</li>" for note in target.get("notes", []))
    originals = []
    for i, stage in enumerate(target["stages"], 1):
        metrics = [f"{label} {stage[k]}{_UNITS[k]}" for k, label in zip(_UNITS, ("TPS", "P95", "错误率"))
                   if stage.get(k) is not None]
        if metrics:
            phase = _PHASE[stage["phase"]]
            originals.append(f'<li>{i:02} {phase} · {stage["threads"]} 并发　{"　".join(metrics)}</li>')
    if not notes and not originals:
        return ""
    return (f'<details><summary>判定原值与选档依据</summary><ul>{notes}</ul>'
            f'<ul>{"".join(originals)}</ul></details>')


def _detail(target):
    key, stages = target["id"], target["stages"]
    minimum = target["thresholds"]["min_samples"]
    warning = f"每个正式档至少 {minimum} 个样本" if minimum else "未设样本下限，请留意少样本风险"
    title = f'<div class="bar"><h2>{_name(target)}</h2><a href="#overview">返回汇总 ↑</a></div>'
    intro = ""
    if any(s["phase"] != "trial" and s["status"] in ("compliant", "over") for s in stages):
        intro = """<div class="legend"><span>首次</span><span>复验</span>
<span>上限</span><small>移入图表或按 Tab 键逐档查看</small></div>"""
    body = '<p class="empty">暂未取得执行记录。</p>'
    if stages:
        rows = "".join(_stage_row(i, s, target) for i, s in enumerate(stages, 1))
        body = f"""<div class="bar"><h3>执行记录</h3><small>{warning}</small></div>
<small class="hint">左右滑动查看完整表格</small>
<div class="scroll" role="region" aria-label="{key} 执行记录" tabindex="0">
<table class="runs"><thead><tr><th>执行顺序</th><th class="configured">设置并发数</th>
<th>实际活跃线程数</th><th>计划时长</th><th>采样开始时间</th><th>采样结束时间</th><th>总 TPS</th>
<th>P95</th><th>错误率</th><th>样本数</th><th class="reason">判定与原因</th><th>报告</th></tr></thead>
<tbody>{rows}</tbody></table></div>
<p class="rule">设置并发数取本档线程组配置。实际活跃线程数列出采样时记录的 grpThreads，去重后超过四项仅列最低和最高观测值。
采样起止取原生报告的本地时间，可能短于包含升压的计划时长。缺少记录时显示 —。</p>{_sources(target)}"""
    return (f'<section id="{key}">{title}{intro}{charts(target)}{analysis(target)}'
            f'{body}</section>')


def _page(batch, snapshot):
    state = snapshot["status"]
    tiers = [_integer(n) for n in snapshot.get("tiers", [])]
    targets = [_prepare(batch, item, tiers) for item in snapshot["targets"]]
    incomplete = {"pending", "running", "paused", "stopped", "unknown"}
    if state == "completed" and any(t["status"] in incomplete for t in targets):
        state = "partial"
    status = _BATCH[state]
    passed = sum(t["status"] == "passed" for t in targets)
    executions = sum(len(t["stages"]) for t in targets)
    rows = "".join(_row(item) for item in targets)
    details = "".join(_detail(item) for item in targets)
    plan = ""
    if tiers:
        plan = '<p class="plan">计划并发阶梯 <b>' + " → ".join(map(str, tiers)) + "</b>"
        duration, ramp = snapshot.get("duration"), snapshot.get("ramp")
        if type(duration) is int and type(ramp) is int and 0 <= ramp < duration:
            plan += f"　每档 <b>{duration} 秒</b>（含升压 {ramp} 秒）"
        plan += "</p>"
    reason = _reason(snapshot.get("reason"))
    notice = f'<p class="notice">{reason}</p>' if reason else ""
    batch_id = sha256(batch.name.encode()).hexdigest()[:10].upper()
    updated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    css = Path(__file__).with_suffix(".css").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>接口压测报告 · {status} · {batch_id}</title>
<style>{css}</style></head>
<body><main id="overview">
<header>
<div class="bar"><b class="brand">JMeter Runner</b><small>批次 {batch_id}　·　更新于 {updated}</small></div>
<div class="bar"><h1>接口压测报告 {_badge(state, status)}</h1>
<p class="counts"><b>{len(targets)}</b> 个接口　<b>{passed}</b> 项复验通过　<b>{executions}</b> 次执行</p></div>
{plan}{notice}</header>
<small class="hint">左右滑动查看完整表格</small>
<div class="scroll" role="region" aria-label="接口结论汇总" tabindex="0">
<table class="overview"><thead><tr><th>接口</th><th>入选并发数</th><th>首次总 TPS</th><th>复验总 TPS</th>
<th>复验 P95</th><th>复验错误率</th><th class="reason">状态与原因</th></tr></thead><tbody>{rows}</tbody></table></div>
<p class="rule">入选并发数是通过复验的候选档设置值。最高合规实测 TPS 取入选档的首次总 TPS。两次均合规且复验总 TPS 不低于首次的 {REPEAT_MIN_PCT}% 才通过。</p>
{details}
<footer>仅覆盖本批次已测档位。总 TPS 包含成功与失败请求，试跑不参与排名。
分享汇总前请检查接口名、链接和错误详情，移除敏感信息。原生报告、脚本、采样记录和日志等原始材料仅留本机。</footer>
</main></body></html>
"""


def render(batch_dir, snapshot):
    """Atomically update index.html inside the supplied batch. Never invoke JMeter."""
    entry = Path(batch_dir) / "index.html"
    temp = entry.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        html = _page(entry.parent.resolve(), snapshot)
        temp.write_text(html, encoding="utf-8")
        temp.replace(entry)
    except (KeyError, TypeError, ValueError, OSError, ArithmeticError):
        raise ValueError("无法更新中文汇总，请核对批次记录和保存位置。") from None
    finally:
        with suppress(OSError):
            temp.unlink(missing_ok=True)
    return entry
