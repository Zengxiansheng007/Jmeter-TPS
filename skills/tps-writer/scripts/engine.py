"""JMeter CLI invocation. Keep sampler data, URLs and server text out of result files."""

from pathlib import Path
import shutil
import subprocess
import time

from environment import resolve_java


def jmeter_bin(jmeter):
    launcher = shutil.which(str(jmeter))
    return Path(launcher).resolve().parent if launcher else None


def report_templates(jmeter):
    folder = jmeter_bin(jmeter)
    return folder / "report-template" if folder else None


def launcher_args(jmeter):
    folder = jmeter_bin(jmeter)
    java = resolve_java()
    if not folder or not java:
        raise FileNotFoundError("未找到 JMeter 或 Java")
    jar = folder / "ApacheJMeter.jar"
    return [java, "-Dfile.encoding=UTF-8", "-Djava.awt.headless=true", "-jar", str(jar)]


def run(plan, threads, jmeter, selection="ALL", timeout=120, hashes=None, out=None):
    out = out or plan.parent
    try:
        launcher = launcher_args(jmeter)
    except FileNotFoundError:
        return 127
    command = launcher + [
        "-n",
        "-t",
        str(plan.resolve()),
        "-l",
        "result/full.jtl",
        "-j",
        "result/full.private.log",
        "-e",
        "-o",
        "report",
        "-Jtarget=" + selection,
        "-Jtps.track=true",
        f"-Jaccounts={threads}",
        "-Jjmeterengine.nongui.port=0",
        "-Jjmeter.exit.check.pause=0",
        "-Jhttpclient4.retrycount=0",
        "-Jsample_variables=account_no,intended_account_no,wire_method,wire_ctoken,redirect_codes,timeout_state",
        "-Jjmeter.save.saveservice.output_format=csv",
        "-Jjmeter.save.saveservice.print_field_names=true",
        "-Jjmeter.save.saveservice.timestamp_format=ms",
        "-Jjmeter.save.saveservice.default_delimiter=,",
        "-Jjmeter.save.saveservice.autoflush=true",
    ]
    for name, digest in (hashes or {}).items():
        command.append(f"-Jtps.{name}.sha256={digest}")
    for key in (
        "url",
        "response_data",
        "response_data.on_error",
        "samplerData",
        "requestHeaders",
        "responseHeaders",
        "filename",
        "hostname",
        "subresults",
    ):
        command.append("-Jjmeter.save.saveservice." + key + "=false")
    with (out / "result/console.private.log").open("xb") as stream:
        try:
            process = subprocess.Popen(command, cwd=out, stdout=stream, stderr=subprocess.STDOUT)
        except OSError:
            return 127
        # Short waits let Python handle console interrupts on Windows while Java is blocked.
        with process:
            deadline = time.monotonic() + timeout
            try:
                while time.monotonic() < deadline:
                    try:
                        return process.wait(timeout=0.25)
                    except subprocess.TimeoutExpired:
                        pass
                code = 124
            except KeyboardInterrupt:
                code = 130
            process.kill()
            process.wait()
            return code
