"""Explain failures using response structure only. Never echo arbitrary server text."""

import json
import re

import quickpizza
from batch_run import reconcile, run_plan, sha256
from preflight import RULES, diagnostic_history, digest, resend_risk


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
    if record.get("exit_code"):
        lines.append("本轮启动失败或执行中断。缺失样本不能证明未发送，重发前请核实服务端结果。")
    if record["missing"]:
        for title, pairs in [
            ("已有结果", [(s["target"], s["account_no"]) for s in record["samples"]]),
            ("明确未开始", record["not_started"]),
            ("状态未知", record["unknown"]),
        ]:
            lines.append(f"- {title}　" + ("、".join(combination(*pair) for pair in pairs) or "无"))
    for sample in record["samples"]:
        if not sample["success"]:
            pair = combination(sample["target"], sample["account_no"])
            rule = rules.get(sample["target"], "请核对原始清单")
            lines.append(f"- {pair} · 原判据为 {rule}。{observed(sample)}。")
    lines.append("按编号对照原始 cURL、JMX、实收特征、同轮 JTL 和本地引擎日志。修复后另存新轮整批复验。")
    return lines


STOP = "已对照原轮与单选结果，同一症状重复，停止重发。待补服务端记录、脱敏响应样例或修复依据。"


def symptom(record, target):
    failures = [
        (s["account_no"], observed(s))
        for s in record["samples"]
        if s["target"] == target and not s["success"]
    ]
    failures.extend((who, "缺失") for name, who in record["missing"] if name == target)
    return digest(sorted(failures)) if failures else None


def diagnostic_scope(args):
    """Bind this selection to one authorized run and its unchanged local material."""
    source = args.from_run
    if not re.fullmatch(r"T[0-9]+", args.diagnose):
        raise ValueError
    original = source / "result/execution.json"
    record = json.loads(original.read_bytes())
    approval = source / "preflight.json"
    manifest = json.loads(approval.read_bytes())
    scope = {k: v for k, v in manifest.items() if k not in ("scope_sha256", "authorized", "errors")}
    files = record["files_sha256"]
    jtl = source / "result/full.jtl"
    actual = reconcile(scope["expected"], jtl)
    if not (
        record["selection"] == "ALL"
        and manifest["authorized"] is True
        and not manifest["errors"]
        and digest(scope) == manifest["scope_sha256"]
        and record["preflight_sha256"] == sha256(approval)
        and record["expected"] == manifest["expected"]
        and all(record[k] == actual[k] for k in ("samples", "missing", "binding_errors"))
        and record.get("redacted", True) is True
        and record["sha256_before"]
        and record["sha256_before"] == record["sha256_after"] == sha256(source / "plan.jmx")
        and record["jtl_sha256"] == sha256(jtl)
        and record["accounts_unchanged"] is True
        and files.keys() <= {"accounts", "ctokens"}
        and all(sha256(source / ".private" / f"{name}.csv") == h for name, h in files.items())
    ):
        raise ValueError
    (target,) = [t for t in scope["targets"] if t["id"] == args.diagnose]
    expected = [pair for pair in scope["expected"] if pair[0] == target["id"]]
    if not expected or (
        scope["quickpizza"]
        and target["identity"] == "login"
        and not quickpizza.verify_bindings(source, record)
    ):
        raise ValueError
    state, attempt = diagnostic_history(source, target["id"])
    state.setdefault("last", symptom(record, target["id"]))
    evidence = sha256(args.new_evidence) if args.new_evidence else None
    if args.new_evidence and (not evidence or not args.new_evidence.stat().st_size):
        raise ValueError
    risk = (
        args.resend_uncertain
        or scope["resend_uncertain"]
        or state.get("risk")
        or resend_risk(record, [target])
    )
    state["stop"] = state.get("repeat") and (not evidence or evidence in state.get("seen", []))
    state["attempt"] = attempt
    state["original"] = [s for s in record["samples"] if s["target"] == target["id"] and not s["success"]]
    return (
        dict(
            selection=target["id"],
            targets=[target],
            expected=expected,
            resend_uncertain=risk,
            original_sha256=sha256(original),
            plan_sha256=record["sha256_before"],
            diagnostic_no=int(attempt.stem),
            evidence_sha256=evidence,
        ),
        files,
        state,
    )


def diagnose(args):
    out = args.out

    def finish(lines, code):
        summary = "\n".join(lines) + "\n"
        (out / "summary.md").write_text(summary, encoding="utf8")
        print(summary, end="")
        return code

    try:
        scope, files, state = diagnostic_scope(args)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        (out / "preflight.status").write_text("blocked\n", encoding="utf8")
        return finish(
            ["诊断未执行，暂不可交接。请核对目标编号、原轮授权、JMX、身份、新证据和记录完整性。"], 2
        )
    target = scope["targets"][0]
    token = digest(scope)
    risk = scope["resend_uncertain"]
    authorized = args.authorize == token or (
        not risk
        and args.approval is not None
        and args.approval.resolve() == (args.from_run / "preflight.json").resolve()
    )
    lines = [
        "# 单选诊断",
        "",
        "仅供定位，暂不可交接。修复后请另开新轮整批复验。",
        f"范围为 {target['method']} {target['environment']}{target['path']}。沿用原轮 plan.jmx，无新增登录。",
        f"原判据为 {RULES[target['rule']]}。",
        *[f"- {combination(*p)} · 预期 1 次" for p in scope["expected"]],
    ]
    for sample in state["original"]:
        lines.append(f"- 原轮 {combination(sample['target'], sample['account_no'])} · {observed(sample)}。")
    if state["stop"]:
        (out / "preflight.status").write_text("blocked\n", encoding="utf8")
        return finish([*lines, STOP], 2)
    if risk:
        lines.append("重发安全性不明。请先核实影响并重新确认本次重发。")
    blocked = not authorized and (args.execute or args.approval is not None or args.authorize is not None)
    status = "approved" if authorized else "blocked" if blocked else "pending"
    (out / "preflight.status").write_text(status + "\n", encoding="utf8")
    (out / "preflight.json").write_text(
        json.dumps(dict(scope, scope_sha256=token, authorized=authorized), ensure_ascii=False, indent=2),
        encoding="utf8",
    )
    if not authorized:
        lines.append(f"未执行。获得本次诊断授权后追加 --authorize {token} --execute。")
        return finish(lines, 2 if blocked else 0)
    if not args.execute:
        return finish([*lines, "诊断范围已确认，未执行。"], 0)
    # Reserve one attempt before launching. Concurrent runs cannot consume the same approval.
    attempt = state["attempt"]
    try:
        attempt.parent.mkdir(parents=True, exist_ok=True)
        with attempt.open("x", encoding="utf8") as f:
            json.dump({"risk": True, "repeat": True}, f)
    except OSError:
        return finish([*lines, "未执行。请核对原轮下的本地诊断记录。"], 2)
    record = run_plan(args, args.from_run / "plan.jmx", files, scope["expected"], scope["selection"])
    last = symptom(record, args.diagnose)
    repeated = bool(last and last == state.get("last"))
    seen = state.get("seen", []) + ([scope["evidence_sha256"]] if args.new_evidence else [])
    attempt.write_text(
        json.dumps(
            dict(
                last=last,
                repeat=repeated,
                seen=seen,
                risk=resend_risk(record, [target]),
            )
        ),
        encoding="utf8",
    )
    for sample in record["samples"]:
        result = "通过" if sample["success"] else "失败"
        lines.append(
            f"- {combination(sample['target'], sample['account_no'])} · HTTP {sample['responseCode']} · {result}"
        )
    lines.extend(failure_lines(out, record))
    if repeated:
        lines.append(STOP)
    return finish(lines, 0 if record["passed"] else 1)
