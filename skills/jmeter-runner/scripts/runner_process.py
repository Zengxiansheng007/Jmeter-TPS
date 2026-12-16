"""Bounded, interruptible local JMeter process. Console text is private."""

from datetime import datetime, timezone
import math
import os
import subprocess
import time

from jmeter_cli import launcher


_STOP = {
    "user": ("stopped", "batch", "用户已要求停止"),
    "deadline": ("stopped", "batch", "已达执行时间上限"),
    "errors": ("stopped", "target", "连续区间错误率达到中止条件"),
    "silence": ("paused", "target", "长时间未收到有效区间摘要，暂停该接口"),
    "shared": ("paused", "batch", "运行保护异常或影响范围不明，暂停整批"),
}


def now():
    return datetime.now(timezone.utc).isoformat()


def _request(stage, code):
    if not isinstance(code, str) or code not in _STOP:
        code = "shared"
    status, scope, reason = _STOP[code]
    stage.update(stop_requested_at=now(), stop_code=code, status=status, reason=reason, scope=scope)


def _stopping(stage, deadline, stop):
    try:
        code = stop() if stop else None
    except KeyboardInterrupt:
        code = "user"
    except Exception:
        code = "shared"
    if code != "user" and (not math.isfinite(deadline) or time.monotonic() >= deadline):
        code = "deadline"
    if code:
        _request(stage, code)
        return True
    return False


def _watch(process, stage, reader, on_summary, stop, deadline):
    # Tail a regular file, not a blocking pipe. JMeter may be silent for minutes.
    pending = b""
    try:
        # The no-summary window starts with the JVM, not during copy preparation or javac.
        if started := getattr(on_summary, "started", None):
            started()
        while True:
            code = process.poll()
            if on_summary:
                block = reader.read(65536)
                lines = (pending + block).split(b"\n")
                pending = lines.pop()
                for line in lines:
                    on_summary(line.rstrip(b"\r").decode("utf-8", errors="replace"))
            if _stopping(stage, deadline, stop):
                break
            if code is not None:
                if on_summary and block:
                    continue
                return code
            time.sleep(max(0, min(0.05, deadline - time.monotonic())))
    except KeyboardInterrupt:
        _request(stage, "user")
    except Exception:
        _request(stage, "shared")
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except (KeyboardInterrupt, subprocess.TimeoutExpired):
                process.kill()
                process.wait(timeout=3)
        stage["ended_at"] = now()


def execute(directory, label, stage, *, home, interval, deadline, stop, on_summary, check_launch):
    if _stopping(stage, deadline, stop):
        return
    try:
        command = launcher(directory, label, jmeter_home=home, timeout=min(30, deadline - time.monotonic()))
    except KeyboardInterrupt:
        _request(stage, "user")
        return
    except ValueError as error:
        if not _stopping(stage, deadline, stop):
            stage["reason"] += "，" + str(error)
        return
    command += [
        "-n", "-t", "plan.jmx", "-l", "result.jtl", "-j", "jmeter.log", "-e", "-o", "report",
        "-Lorg.apache.jmeter.threads.JMeterThread=DEBUG",
        "-Jjmeter.httpsampler=HttpClient4", "-Jhttpsampler.max_redirects=0",
        "-Jhttpclient4.request_sent_retry_enabled=false", "-Jsummariser.name=summary",
        "-Jsummariser.out=true", "-Jsummariser.log=true", f"-Jsummariser.interval={interval}",
    ]
    if _stopping(stage, deadline, stop):
        return
    check_launch()
    if _stopping(stage, deadline, stop):
        return
    console = directory / "console.log"
    with console.open("xb") as writer, console.open("rb") as reader:
        try:
            process = subprocess.Popen(
                command, cwd=directory, stdin=subprocess.DEVNULL, stdout=writer, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            )
        except KeyboardInterrupt:
            _request(stage, "user")
            return
        except OSError:
            stage.update(reason="JMeter 启动失败，请核对本机 JDK 与执行权限")
            return
        stage["started_at"] = now()
        code = _watch(process, stage, reader, on_summary, stop, deadline)
        if code:
            stage.update(reason="JMeter 异常退出，请核对本档诊断日志")
        return code
