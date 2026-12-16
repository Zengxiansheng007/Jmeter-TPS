"""JMeter 5.6.3 execution evidence. Only native.assess supplies performance readings."""

import csv
from decimal import Decimal
import re
import time

from native import assess


def _completion(directory, stage, ramp):
    """A zero exit and dashboard can coexist with a failed or prematurely stopped worker."""
    log = (directory / "jmeter.log").read_text(encoding="utf-8")
    engine, _, dashboard = log.partition("o.a.j.JMeter: Generating Dashboard")
    error = re.compile(r"^(?:[0-9T:,.-]+ )?(?:ERROR|FATAL) (.*)$", re.MULTILINE)
    if error.search(engine) or any(not line.startswith(("o.a.j.r.", "o.a.j.JMeter: Error generating the report:"))
                                   for line in error.findall(dashboard)):
        stage.update(reason="JMeter 引擎报错，无法确认本档执行完整")
        return False

    threads = stage["threads"]
    group = f"o.a.j.t.ThreadGroup: Starting thread group... number=1 threads={threads} ramp-up={ramp} "
    worker = "o.a.j.t.JMeterThread: "
    if (group not in engine or engine.count(worker + "Thread started: ") != threads
            or engine.count(worker + "Thread finished: ") != threads
            or "o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test" not in engine):
        stage.update(reason="线程数、升压或结束记录不符，无法确认执行完整")
        return False

    if stage["phase"] == "trial":
        if engine.count(worker + "Thread is done: ") != 1:
            stage.update(reason="无法确认试跑按计划完成")
            return False
    else:
        # With a ConstantTimer the next delay may not fit. This is also a scheduler exit.
        expired = engine.count(worker + "Stopping because end time detected by thread: ")
        expired += engine.count(worker + "The delay would be longer than the scheduled period, so stop thread now.")
        if expired != threads:
            stage.update(status="invalid", reason="线程提前结束，未按计划完成正式档")
            return False
    return True


def _trial_row(directory, label, stage):
    with (directory / "result.jtl").open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source, strict=True)
        row = next(rows, None)
        if not row:
            stage.update(status="failed", reason="试跑零样本")
        elif row["label"] != label:
            stage.update(status="failed", reason="试跑样本与目标接口不符")
        elif next(rows, None):
            stage.update(status="failed", reason="试跑出现多样本，须恰有一次调用")
        else:
            return row


def evaluate(directory, label, stage, *, ramp, thresholds, home, deadline):
    """Verify the JVM's own end-of-run evidence before permitting offline recovery."""
    trial = stage["phase"] == "trial"
    if (directory / "report/index.html").is_file():
        stage["report"] = "report/index.html"
    if not (directory / "result.jtl").is_file():
        stage.update(reason="缺少本档 JTL，无法确认执行完整")
        return
    try:
        if trial:
            row = _trial_row(directory, label, stage)
            if row is None:
                return
        if not _completion(directory, stage, 0 if trial else ramp):
            return
    except (OSError, csv.Error, KeyError, UnicodeError):
        stage.update(reason="诊断日志或采样记录不完整，暂停核对")
        return

    result = assess(directory, label, complete=True, jmeter_home=home, timeout=deadline - time.monotonic(),
                    **({} if trial else thresholds))
    if not trial:
        stage.update(result, scope="target")
        return
    # Trials use request + assertion success, independent of formal latency and sample thresholds.
    stage.update(report=result["report"], samples=result["samples"])
    if result["status"] not in ("compliant", "over") or result["samples"] != 1:
        stage.update(reason="试跑证据无法核实。" + result["reason"])
    elif not re.fullmatch(r"2[0-9]{2}", row["responseCode"]):
        stage.update(status="failed", reason="试跑请求未成功，请核对 HTTP 响应和目标环境")
    elif row["success"] != "true" or row.get("failureMessage") or Decimal(result["error_pct"]):
        stage.update(status="failed", reason="请求成功，但业务断言失败", scope="target")
    else:
        stage.update(status="passed", reason="唯一目标样本的请求和业务断言均通过", scope="target")
