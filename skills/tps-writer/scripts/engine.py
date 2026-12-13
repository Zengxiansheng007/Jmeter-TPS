"""JMeter CLI invocation. Keep sampler data, URLs and server text out of result files."""

from pathlib import Path
import shutil
import subprocess

from environment import resolve_java


def launcher_args(jmeter):
    launcher = shutil.which(str(jmeter))
    java = resolve_java()
    if not launcher or not java:
        raise FileNotFoundError("未找到 JMeter 或 Java")
    jar = Path(launcher).resolve().parent / "ApacheJMeter.jar"
    return [java, "-Dfile.encoding=UTF-8", "-Djava.awt.headless=true", "-jar", str(jar)]


def run(plan, threads, jmeter, selection="ALL", timeout=120, hashes=None):
    out = plan.parent
    try:
        launcher = launcher_args(jmeter)
    except FileNotFoundError:
        return 127
    command = launcher + [
        "-n",
        "-t",
        str(plan),
        "-l",
        "result/full.jtl",
        "-j",
        "result/full.private.log",
        "-e",
        "-o",
        "report",
        "-Jtarget=" + selection,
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
            return subprocess.run(
                command, cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout
            ).returncode
        except subprocess.TimeoutExpired:
            return 124
        except KeyboardInterrupt:
            return 130
        except OSError:
            return 127
