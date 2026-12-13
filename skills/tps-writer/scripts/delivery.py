"""Verify the files that actually belong to this authorized round."""

import csv
import json
from pathlib import Path
import subprocess
import tempfile

import engine

from accounts import read_column
from batch_run import reconcile, sha256
from dashboard import checked_hash
from diagnostics import combination
from preflight import digest
from privacy import clean_material, cookie_values
import quickpizza


REDACTION = "清单变化、缺失或脱敏检查未通过。请隔离本轮材料，核对清单和凭据后重新预检和整批复验。"
DAMAGED = "本轮记录不完整，请恢复同轮原始证据或另开一轮整批复验。"
REPORT = "原生报告损坏或逐目标统计不符。仅报告损坏时可用 --rebuild-report 原轮目录 离线重建。"
INVALID = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, csv.Error, RecursionError)


def accounts_match(out, record, scope):
    private = out / ".private"
    expected = {n for _, n in scope["expected"] if n != "guest"}
    files = {"accounts": "cookie"} if expected else {}
    if any(t["ctoken"] for t in scope["targets"]):
        files["ctokens"] = "ctoken"
    actual = {name: sha256(private / (name + ".csv")) for name in files}
    if record["accounts_unchanged"] is not True or actual != record["files_sha256"]:
        return False
    if scope["quickpizza"] and expected:
        return record.get("bindings_verified") is True and quickpizza.verify_bindings(out, record)
    rows = {key: read_column(private / (key + ".csv"), header) for key, header in files.items()}
    return digest([rows.get("accounts", []), rows.get("ctokens", [])]) == scope["accounts_sha256"]


def engine_starts(out):
    log = out / "result/full.private.log"
    try:
        return log.read_bytes().count(b"Running the test!")
    except OSError:
        return 0


def evidence_issues(out, record):
    preflight = out / "preflight.json"
    if sha256(preflight) != record["preflight_sha256"]:
        return ["预检记录已变化，请核对授权范围并另开一轮整批复验。"]
    scope = json.loads(preflight.read_bytes())
    authorized = {k: v for k, v in scope.items() if k not in ("scope_sha256", "authorized", "errors")}
    if (
        scope["authorized"] is not True
        or scope["errors"] != []
        or digest(authorized) != scope["scope_sha256"]
        or scope["expected"] != list(map(list, record["expected"]))
    ):
        return ["预检授权或预期组合不符，请重新确认并整批复验。"]
    errors = []
    if record["engine_starts"] != 1 or engine_starts(out) != 1:
        errors.append("JMeter 启动次数无法核实为一次，请核对本机引擎日志，恢复原始证据或整批复验。")
    threads = max(1, len({user for _, user in scope["expected"] if user != "guest"}))
    if (
        record["threads"] != threads
        or record["selection"] != "ALL"
        or record["passed"] is not True
        or record["exit_code"] != 0
        or not record["started_at"] < record["ended_at"]
    ):
        errors.append("整批核对未通过，请核对授权和逐项差异，修复后另开一轮整批复验。")
    if not (
        sha256(out / "plan.jmx")
        == record["sha256_before"]
        == record["sha256_after"]
        == record["sha256_delivery"]
        and record["sha256_delivery"]
    ):
        errors.append("JMX 版本变化，旧记录只证明原版本，请用新版本整批复验。")
    if not accounts_match(out, record, scope):
        errors.append("账号材料或身份绑定不符，请核对准备记录与账号行，重新确认后整批复验。")
    return errors + sample_issues(out / "result/full.jtl", scope, record)


def sample_issues(jtl, scope, record):
    errors = []
    check = reconcile(scope["expected"], jtl)
    if (
        not check["passed"]
        or not record["jtl_sha256"]
        or sha256(jtl) != record["jtl_sha256"]
        or any(check[k] != record[k] for k in check if k != "passed")
    ):
        errors.append("JTL 缺失、变化或业务样本未通过。请核对原始证据，修复后另开一轮整批复验。")
        for key, reason in (("missing", "缺失"), ("duplicate", "重复"), ("unexpected", "意外")):
            for target, user in check[key]:
                errors.append(f"{combination(target, user)} · {reason}。")
    else:
        targets = {item["id"]: item for item in scope["targets"]}
        for sample in check["samples"]:
            item = targets[sample["target"]]
            if (
                sample["account_no"] != sample["intended_account_no"]
                or sample["label"] != f"{item['titles'][0]} [{item['id']}]"
                or sample["wire_method"] != item["method"]
                or sample["wire_ctoken"] != str(item["ctoken"]).lower()
                or sample["timeout_state"]
                or sample["failureMessage"]
                or (item["rule"] in ("quotes", "ratings") and sample["responseCode"] != "200")
            ):
                errors.append("JTL 标签、身份或请求特征与预检不符，请核对原始材料并整批复验。")
                break
    return errors


def source_issues(out, record, initial=False):
    try:
        errors = evidence_issues(out, record)
        if not initial and record["redacted"] is not True:
            errors.append(REDACTION)
        if not initial and (
            not record["summary_sha256"] or sha256(out / "summary.md") != record["summary_sha256"]
        ):
            errors.append("摘要已变化，请恢复同轮原始材料。")
        return errors
    except INVALID:
        return [DAMAGED]


def audit_initial(out, record):
    record["engine_starts"] = engine_starts(out)
    record["sha256_delivery"] = sha256(out / "plan.jmx")
    errors = source_issues(out, record, initial=True)
    record["report_sha256"] = checked_hash(out / "report", out / "result/full.jtl")
    if not errors and not record["report_sha256"]:
        errors.append(REPORT)
    return errors


def rebuilt_summary(out, fingerprint):
    text = (out / "summary.md").read_text(encoding="utf8")
    body, _, _ = text.rpartition("\n## 交接结论\n")
    return (
        body + "\n## 离线重建\n\n"
        "本次仅重建原生报告，未重发。使用此目录的 report/index.html 和上级目录的 "
        "../plan.jmx、../result/full.jtl。旧报告仍需隔离。\n"
        f"本次原生报告目录 SHA-256 为 {fingerprint}。\n\n## 交接结论\n\n可交接。\n"
    )


def rebuild(out, jmeter, record):
    # The report generator takes only the recorded JTL. It has no plan or identity preparation.
    try:
        launcher = engine.launcher_args(jmeter)
        destination = Path(tempfile.mkdtemp(prefix="rebuild-", dir=out))
        jtl = out / "result/full.jtl"
        with (destination / "console.private.log").open("xb") as stream:
            subprocess.run(
                launcher
                + [
                    "-g",
                    str(jtl),
                    "-o",
                    "report",
                    "-j",
                    "report.private.log",
                    "-Jjmeter.save.saveservice.default_delimiter=,",
                ],
                cwd=destination,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=120,
                check=True,
            )
        fingerprint = checked_hash(destination / "report", jtl)
        if not fingerprint:
            return [REPORT]
        if record != json.loads((out / "result/execution.json").read_bytes()) or source_issues(out, record):
            return [DAMAGED]
        summary = rebuilt_summary(out, fingerprint)
        values = set()
        if "accounts" in record["files_sha256"]:
            for row in read_column(out / ".private/accounts.csv", "cookie"):
                values.update(cookie_values(row))
        if "ctokens" in record["files_sha256"]:
            values.update(read_column(out / ".private/ctokens.csv", "ctoken"))
        if not clean_material(out, destination / "report", summary, values):
            return [REDACTION]
        (destination / "summary.md").write_text(summary, encoding="utf8")
        print(destination)
        return []
    except (OSError, subprocess.SubprocessError, KeyboardInterrupt):
        return ["报告重建失败，请检查 JMeter 5.6.3、Java、本机日志和目录权限后再离线重建。"]


def verify(directory, *, rebuild_with=None):
    try:
        destination = directory.resolve()
        rebuilt = destination.name.startswith("rebuild-") and not (destination / "result").exists()
        out = destination.parent if rebuilt else destination
        record = json.loads((out / "result/execution.json").read_bytes())
        errors = source_issues(out, record)
        if not errors:
            fingerprint = checked_hash(destination / "report", out / "result/full.jtl")
            if rebuild_with is not None:
                if rebuilt or (fingerprint and fingerprint == record["report_sha256"]):
                    errors = ["请仅对报告受损的原轮目录使用离线重建。"]
                else:
                    errors = rebuild(out, rebuild_with, record)
            elif not fingerprint:
                errors = [REPORT]
            elif rebuilt:
                expected = rebuilt_summary(out, fingerprint)
                if (destination / "summary.md").read_text(encoding="utf8") != expected:
                    errors = ["重建报告或摘要变化，请从原轮重新离线重建。"]
            elif fingerprint != record["report_sha256"] or record["handoff"] is not True:
                errors = [REPORT]
    except INVALID:
        errors = [DAMAGED]
    print("暂不可交接。" + "".join(errors) if errors else "同轮证据核对通过，可交接。")
    return int(bool(errors))
