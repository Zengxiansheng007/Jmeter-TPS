"""JMeter 5.6.3 execution evidence. Only native.assess supplies performance readings."""

import csv
from decimal import Decimal
import re
import time

from native import assess


_TIMER = "The delay would be longer than the scheduled period, so stop thread now."
_DEADLINE = "Stopping because end time detected by thread"
_WORKER = re.compile(
    r"^(?:[0-9T:,.-]+ )?(INFO|DEBUG|WARN) (?:\[tid=([1-9]\d*)\] )?o\.a\.j\.t\.JMeterThread: (.*)$", re.MULTILINE,
)


def _worker_events(engine):
    """Associate the anonymous ConstantTimer message with the JVM worker that emitted it."""
    events, names = {}, {}
    for level, tid, message in _WORKER.findall(engine):
        if not tid:
            return {}
        if level == "DEBUG" and message != _TIMER:
            continue
        event, _, name = message.partition(": ")
        if event in {"Thread started", "Thread finished", "Thread is done", _DEADLINE}:
            if not name or names.setdefault(tid, name) != name:
                return {}
        events.setdefault(tid, []).append(event)
    return events


def _completion(directory, stage, ramp):
    """A zero exit and dashboard can coexist with a failed or prematurely stopped worker."""
    log = (directory / "jmeter.log").read_text(encoding="utf-8")
    engine, _, dashboard = log.partition("o.a.j.JMeter: Generating Dashboard")
    error = re.compile(r"^(?:[0-9T:,.-]+ )?(?:ERROR|FATAL) (?:\[tid=\d+\] )?(.*)$", re.MULTILINE)
    if error.search(engine) or any(not line.startswith(("o.a.j.r.", "o.a.j.JMeter: Error generating the report:"))
                                   for line in error.findall(dashboard)):
        stage.update(reason="JMeter 引擎报错，无法确认本档执行完整")
        return False

    threads = stage["threads"]
    group = f"o.a.j.t.ThreadGroup: Starting thread group... number=1 threads={threads} ramp-up={ramp} "
    worker = "o.a.j.t.JMeterThread: "
    workers = _worker_events(engine)
    if (group not in engine or engine.count(worker + "Thread started: ") != threads
            or engine.count(worker + "Thread finished: ") != threads
            or len(workers) != threads
            or any(w[0] != "Thread started" or w[-1] != "Thread finished" for w in workers.values())
            or "o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test" not in engine):
        stage.update(reason="线程数、升压或结束记录不符，无法确认执行完整")
        return False

    if stage["phase"] == "trial":
        if any(w[1:-1] != ["Thread is done"] for w in workers.values()):
            stage.update(reason="无法确认试跑按计划完成")
            return False
    else:
        # JMeter checks the deadline again after rejecting a delay that no longer fits.
        # Both signals on one worker are normal and cannot cover another worker's exit.
        exits = {(_DEADLINE,), (_TIMER,), (_TIMER, _DEADLINE)}
        if any(tuple(w[1:-1]) not in exits for w in workers.values()):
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

    result = assess(directory, label, complete=True, require_summary=True,
                    jmeter_home=home, timeout=deadline - time.monotonic(),
                    **({} if trial else thresholds))
    if not trial:
        stage.update(result)
        return
    # Trials use request + assertion success, independent of formal latency and sample thresholds.
    stage.update(report=result["report"], samples=result["samples"])
    for field in ("sample_start", "sample_end", "active_threads"):
        stage[field] = result.get(field)
    if result["status"] not in ("compliant", "over") or result["samples"] != 1:
        stage.update(reason="试跑证据无法核实。" + result["reason"])
    elif not re.fullmatch(r"2[0-9]{2}", row["responseCode"]):
        stage.update(status="failed", reason="试跑请求未成功，请核对 HTTP 响应和目标环境")
    elif row["success"] != "true" or row.get("failureMessage") or Decimal(result["error_pct"]):
        stage.update(status="failed", reason="请求成功，但业务断言失败", scope="target")
    else:
        stage.update(status="passed", reason="唯一目标样本的请求和业务断言均通过", scope="target")
