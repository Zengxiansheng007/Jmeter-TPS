"""Explain failures using response structure only. Never echo arbitrary server text."""

import json
import re

from preflight import RULES


def combination(target, user):
    return f"{target} · " + ("访客" if user == "guest" else f"账号 {user}")


def observed(sample):
    if sample["timeout_state"] == "server_unknown":
        return "客户端超时，已尝试 1 次，服务端结果未知。核实重发风险后重新确认"
    status = sample["responseCode"]
    if status == "NO_HTTP":
        return "无有效 HTTP 响应。请核对本地引擎日志，重发前确认服务端结果"
    if status == "REDIRECT_BLOCKED":
        return "已阻止跳转。请核对原始请求的同源跳转约定"
    message = sample["failureMessage"]
    shape = re.search(
        r"实测 (字符串|缺失|null|对象|布尔值 (?:true|false)|无效 JSON|非零数值|数值|空数组|含非字符串的数组|存在登录失效提示)$",
        message or "",
    )
    detail = f"HTTP {status}"
    if shape:
        detail += "，" + shape[0]
    if "登录失效" in detail:
        return detail + "。请核对身份与会话有效性"
    return detail + "。请核对服务实现与接口约定，判据变更须先确认"


def failure_lines(out, record):
    if record["passed"]:
        return []
    try:
        manifest = json.loads((out / "preflight.json").read_text(encoding="utf8"))
        rules = {t["id"]: RULES[t["rule"]] for t in manifest["targets"]}
    except (OSError, ValueError, KeyError, TypeError):
        rules = {}
    lines = ["", "## 失败与恢复", ""]
    for sample in record["samples"]:
        if not sample["success"]:
            pair = combination(sample["target"], sample["account_no"])
            rule = rules.get(sample["target"], "请核对原始清单")
            lines.append(f"- {pair} · 原判据为 {rule}。实测 {observed(sample)}。")
    lines.append("按编号对照原始 cURL、JMX、实收特征、同轮 JTL 和本地引擎日志。修复后另存新轮整批复验。")
    return lines
