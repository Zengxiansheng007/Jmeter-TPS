"""JMeter 5.6.3 command arguments shared by isolated runs and offline reports."""

from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import BadZipFile, ZipFile


RESOURCES = Path(__file__).resolve().parent


def report_title(stage, label):
    """Bind the native dashboard to a batch, target, sequence and private sampler."""
    identity = "\0".join((*Path(stage).resolve().parts[-3:], label))
    return "Runner-" + sha256(identity.encode("utf-8")).hexdigest()


def _jmeter_jar(home):
    home = home or os.environ.get("JMETER_HOME")
    if not home:
        command = shutil.which("jmeter")
        if not command:
            raise FileNotFoundError
        home = Path(command).resolve().parents[1]
    jar = Path(home).resolve() / "bin/ApacheJMeter.jar"
    with ZipFile(jar) as archive:
        manifest = archive.read("META-INF/MANIFEST.MF").splitlines()
    if b"Implementation-Version: 5.6.3" not in manifest:
        raise ValueError("需要 JMeter 5.6.3")
    return jar


def launcher(stage, label, *, jmeter_home=None, percentiles=(90, 95, 99), timeout=30, scratch=None):
    """Prepare a fresh private JVM. Caller selects report generation or approved execution."""
    config = tuple(percentiles)
    if len(config) != 3 or config.count(95) != 1 or any(type(p) is not int or not 0 < p < 100 for p in config):
        raise ValueError("请指定三个百分位，且恰好一列为 P95")
    if timeout <= 0:
        raise ValueError("已达本档时间上限")
    try:
        jar = _jmeter_jar(jmeter_home)
        jdk = Path(os.environ["JAVA_HOME"]).resolve() / "bin"
        suffix = ".exe" if os.name == "nt" else ""
        java, javac = jdk / ("java" + suffix), jdk / ("javac" + suffix)
        logging = RESOURCES / "runner-log4j2.xml"
        private = Path(scratch or Path(stage) / ".runner-jvm").absolute()
        if not java.is_file() or not logging.is_file() or os.pathsep in str(private):
            raise FileNotFoundError
        private.mkdir()
        subprocess.run(
            [str(javac), "-proc:none", "-encoding", "UTF-8", "-d", str(private),
             str(RESOURCES / "RunnerPreferences.java")],
            cwd=private, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=True, timeout=timeout,
        )
    except (KeyError, OSError, BadZipFile, subprocess.SubprocessError):
        raise ValueError("无法准备 JMeter，请核对 5.6.3 安装、JAVA_HOME 下的 JDK 与私有工作目录") from None
    command = [
        str(java), "-Dfile.encoding=UTF-8", "-Djava.awt.headless=true",
        "-Djava.util.prefs.PreferencesFactory=RunnerPreferences", "-Djmeter.home=" + str(jar.parents[1]),
        "-cp", os.pathsep.join((str(jar), str(private))), "org.apache.jmeter.NewDriver",
        "-i", str(logging), "-Jjmeterengine.nongui.port=0", "-Jjmeter.exit.check.pause=0",
        "-Jhttpclient4.retrycount=0", "-Jsampleresult.timestamp.start=true",
        "-Jjmeter.save.saveservice.output_format=csv", "-Jjmeter.save.saveservice.print_field_names=true",
        "-Jjmeter.save.saveservice.autoflush=true",
        "-Jjmeter.save.saveservice.timestamp_format=yyyy-MM-dd HH:mm:ss.SSS",
        "-Jjmeter.save.saveservice.thread_counts=true",
        "-Jjmeter.save.saveservice.default_delimiter=,",
        "-Jjmeter.reportgenerator.report_title=" + report_title(stage, label),
        "-Jjmeter.reportgenerator.start_date=", "-Jjmeter.reportgenerator.end_date=",
        "-Jjmeter.reportgenerator.sample_filter=", "-Jjmeter.reportgenerator.exporter.html.series_filter=",
    ]
    command.extend(f"-Jaggregate_rpt_pct{i}={p}" for i, p in enumerate(config, 1))
    for field in ("url", "response_data", "response_data.on_error", "samplerData", "requestHeaders",
                  "responseHeaders", "filename", "hostname", "subresults"):
        command.append(f"-Jjmeter.save.saveservice.{field}=false")
    return command
