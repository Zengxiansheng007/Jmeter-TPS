"""Execute a single authorized plan and compare its JTL to preflight expectations."""

from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
import re

import quickpizza


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def sample(row):
    label = re.search(r"\[(T[0-9]+)\]$", row.get("label") or "")

    def account(field):
        value = row.get(field) or ""
        return value if re.fullmatch("guest|[1-9][0-9]*", value) else "unknown"

    status = row.get("responseCode") or ""
    elapsed = row.get("elapsed") or ""
    valid_time = re.fullmatch("[0-9]{1,16}", elapsed)
    return dict(
        label=row.get("label"),
        target=label[1] if label else "unknown",
        account_no=account("account_no"),
        intended_account_no=account("intended_account_no") if "intended_account_no" in row else None,
        responseCode=status if re.fullmatch("[0-9]{3}|REDIRECT_BLOCKED", status) else "NO_HTTP",
        elapsed=int(elapsed) if valid_time else None,
        success=bool(row.get("success") == "true" and re.fullmatch("2[0-9]{2}", status) and valid_time),
        wire_method=row.get("wire_method", ""),
        wire_ctoken=row.get("wire_ctoken", ""),
        failureMessage=row.get("failureMessage", ""),
        redirect_codes=row.get("redirect_codes", ""),
        timeout_state=row.get("timeout_state", ""),
    )


def reconcile(expected, jtl_path):
    """Offline comparison. Never infer a missing combination from a different sample."""
    samples = []
    complete = True
    try:
        with jtl_path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream, strict=True):
                if None in row or None in row.values():
                    complete = False
                samples.append(sample(row))
    except (OSError, UnicodeError, csv.Error):
        complete = False
    required = dict.fromkeys(map(tuple, expected))
    counts = Counter((s["target"], s["account_no"]) for s in samples)
    missing = [list(key) for key in required if key not in counts]
    duplicate = [list(key) for key in counts if counts[key] > 1]
    unexpected = [list(key) for key in counts if key not in required]
    binding_errors = [
        [item["target"], item["intended_account_no"], item["account_no"]]
        for item in samples
        if item["intended_account_no"] not in (None, item["account_no"])
    ]
    passed = (
        bool(required)
        and complete
        and not (missing or duplicate or unexpected or binding_errors)
        and all(s["success"] for s in samples)
    )
    return dict(
        samples=samples,
        missing=missing,
        duplicate=duplicate,
        unexpected=unexpected,
        binding_errors=binding_errors,
        passed=passed,
    )


def coverage_lines(record):
    from diagnostics import combination

    lines = ["", "## 整批验证", "", f"选择 ALL，记录 {len(record['samples'])} 条业务样本。"]
    if record.get("bindings_verified") is False:
        lines.append("T02 身份绑定无法核实。请核对登录准备、账号行和实际请求，重新确认后另开一轮。")
    for target, intended, actual in record.get("binding_errors", []):
        lines.append(f"- {target} · 身份绑定不符，指定 {intended}，实际 {actual}。")
    if not record["accounts_unchanged"]:
        lines.append("本轮账号材料变化，请核对数据行后重新确认。")
    counts = Counter((s["target"], s["account_no"]) for s in record["samples"])
    expected = dict.fromkeys(map(tuple, record["expected"]), 1)
    for target, user in sorted(expected.keys() | counts.keys()):
        count = counts[target, user]
        n = expected.get((target, user), 0)
        note = "（意外）" if not n else "（重复）" if count > 1 else ""
        observed = f"实际 {count} 次{note}" if count else "JTL 记录 0 条（缺失，发送情况见下文）"
        lines.append(f"- {combination(target, user)} · 预期 {n} 次，{observed}")
    for item in record["samples"]:
        label = "通过" if item["success"] else "失败"
        lines.append(
            f"- {combination(item['target'], item['account_no'])} · HTTP {item['responseCode']} · {item['elapsed']} ms · {label}"
        )
    return lines


def rerun_guide(record):
    lines = [
        "",
        "## 版本与材料",
        "",
        "- 原轮目录提供 plan.jmx 与 result/full.jtl。打开本摘要同目录下的 report/index.html。",
        f"- 本机 result/execution.json 记录本轮执行，引擎日志显示启动 {record['engine_starts']} 次。",
        f"- JTL SHA-256 为 {record['jtl_sha256']}",
        f"- JMX SHA-256 执行前 {record['sha256_before']}",
        f"- 执行后 {record['sha256_after']}",
        f"- 交付时 {record['sha256_delivery']}",
        "",
        "## 授权后复跑",
        "",
        "GUI 打开 plan.jmx，关闭运行前自动保存，设根节点 target 为 ALL 或单个编号如 T01。"
        f"设线程数为 {record['threads']}，循环一次。关闭时不保存。",
        f"命令行在脚本目录用 jmeter.bat -n -t plan.jmx -Jtarget=ALL -Jaccounts={record['threads']} "
        "-j 新文件.private.log，单选用 -Jtarget=T01。未选、为空或无效编号均不发送。",
    ]
    if "accounts" in record["files_sha256"]:
        lines.append(
            "本机 .private/accounts.csv 使用 UTF-8，首行 cookie，后续按账号编号逐行提供。"
            "混合计划单选访客也须保留文件。"
        )
    if "ctokens" in record["files_sha256"]:
        lines.append("同目录 .private/ctokens.csv 首行 ctoken，查询值与账号逐行对应。")
    lines.append("调试单独留证。修改脚本后，按新版本重新确认范围并用 Writer 另开一轮整批复验。")
    return lines


def summarize(out, record, batch, checklist, jmeter):
    from engine import report_templates
    from diagnostics import failure_lines
    from delivery import REDACTION, audit_initial
    from privacy import clean_material, private_values

    summary = out / "summary.md"
    text = checklist.replace("# 试跑清单\n\n整批未执行，暂不可交接。", "# 接口试跑结果", 1)
    text = text.replace("本地编辑草稿见 draft.jmx，线程组已禁用。\n", "", 1)
    errors = audit_initial(out, record)
    lines = coverage_lines(record) + failure_lines(out, record) + rerun_guide(record)
    lines.extend(
        [
            "",
            "## 交接结论",
            "",
            *(["暂不可交接。", *errors] if errors else ["可交接。"]),
        ]
    )
    report = text + "\n".join(lines) + "\n"
    try:
        record["redacted"] = summary.read_text(encoding="utf8") == checklist and clean_material(
            out,
            out / "report",
            report,
            private_values(batch, include_profiles=False),
            profiles=batch.profiles,
            templates=report_templates(jmeter) if batch.profiles else None,
        )
    except (OSError, UnicodeError):
        record["redacted"] = False
    if not record["redacted"]:
        errors.append(REDACTION)
        report = "# 整批验证\n\n暂不可交接。" + REDACTION + "\n"
    summary.write_text(report, encoding="utf8")
    record["handoff"] = not errors
    record["summary_sha256"] = sha256(summary)
    return report


def execute(args, batch):
    from final_plan import finalize

    users = {user for _, user in batch.expected if user != "guest"}
    if (
        not batch.authorized
        or batch.errors
        or len(users) != len(set(batch.cookies))
        or len(users) != len(batch.cookies)
    ):
        print("整批未执行，请确认授权和身份材料。")
        return 2
    out = args.out
    try:
        checklist = (out / "summary.md").read_text(encoding="utf8")
        plan, hashes = finalize(out, batch)
    except (ValueError, OSError):
        batch.approval.incomplete()
        print("整批未执行，请核对本轮计划和账号文件。")
        return 2
    record = run_plan(args, plan, hashes, batch.expected, "ALL", prepared=bool(batch.profiles))
    batch.approval.finish(record, [{"id": t.id, "method": t.method} for t in batch.targets])
    record["repeated"] = [label for label, state in batch.approval.targets.items() if state["repeat"]]
    report = summarize(out, record, batch, checklist, args.jmeter)
    save_record(out, record)
    print(report, end="")
    return 0 if record["handoff"] else 1


def save_record(out, record):
    (out / "result/execution.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf8"
    )


def run_plan(args, plan, hashes, expected, selection, *, prepared=False):
    import engine

    out = args.out
    results = out / "result"
    results.mkdir()
    jtl = results / "full.jtl"
    record = dict(
        selection=selection,
        threads=max(1, len({user for _, user in expected if user != "guest"})),
        expected=expected,
        started_at=datetime.now(timezone.utc).isoformat(),
        sha256_before=sha256(plan),
        files_sha256=hashes,
        preflight_sha256=sha256(out / "preflight.json"),
    )

    if selection != "ALL":
        record["handoff"] = False
    if prepared:
        record["preparation_sha256"] = sha256(out / "preparation.json")

    dispatch = results / "dispatch"
    dispatch.mkdir()
    for target, user in record["expected"]:
        (dispatch / f"{target}.{user}").touch(exist_ok=False)
    save_record(out, record)
    code = engine.run(
        plan,
        record["threads"],
        args.jmeter,
        record["selection"],
        timeout=60 + 30 * len({target for target, _ in expected}),
        out=out,
        hashes=hashes,
    )
    record.update(
        ended_at=datetime.now(timezone.utc).isoformat(),
        exit_code=code,
        sha256_after=sha256(plan),
        jtl_sha256=sha256(jtl),
    )
    record.update(reconcile(expected, jtl))
    record.update(unknown=[], not_started=[])
    for target, user in record["missing"]:
        pending = (dispatch / f"{target}.{user}").is_file()
        record["not_started" if pending else "unknown"].append([target, user])
    record["accounts_unchanged"] = all(
        sha256(plan.parent / ".private" / f"{name}.csv") == h for name, h in hashes.items()
    )
    record["passed"] &= (
        record["accounts_unchanged"] and code == 0 and record["sha256_before"] == record["sha256_after"]
    )
    if prepared:
        record["bindings_verified"] = quickpizza.verify_bindings(out, record)
        record["passed"] &= record["bindings_verified"]
    save_record(out, record)
    return record
