"""Import browser requests using JMeter 5.6.3. The draft cannot run by accident."""

from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from assertions import add_assertions, add_response_parser
from environment import resolve_java
from jmx import element, setprop


def command(target):
    def quoted(value):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    args = ["curl", "-X", target.method, quoted(target.url)]
    for key, value in target.headers:
        args.extend(["-H", quoted(key + ": " + value)])
    if target.body is not None:
        args.extend(["--data-raw", quoted(target.body)])
    return " ".join(args)


def native_samplers(targets, directory, jmeter):
    launcher = shutil.which(str(jmeter))
    java = resolve_java()
    if not launcher or not java:
        raise ValueError("缺少 Java 或 JMeter 5.6.3，请指定 --jmeter 和 Java 环境")
    home = Path(launcher).resolve().parents[1]
    cp = os.pathsep.join(str(home / d / "*") for d in ("bin", "lib", "lib/ext"))
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        imported = Path(tmp) / "import.jmx"
        config = Path(tmp) / "silent.xml"
        config.write_text(
            '<Configuration status="OFF"><Loggers><Root level="off"/></Loggers></Configuration>'
        )
        script = Path(__file__).with_name("import_curl.groovy")
        invocation = [
            java,
            "-Dfile.encoding=UTF-8",
            "-Djava.awt.headless=true",
            "-Dlog4j.configurationFile=" + config.as_uri(),
            "-cp",
            cp,
            "groovy.ui.GroovyMain",
            str(script),
            str(home),
            str(imported),
        ]
        run = subprocess.run(
            invocation,
            input=json.dumps([command(t) for t in targets]).encode(),
            cwd=tmp,
            timeout=60,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if run.returncode or not imported.exists():
            raise ValueError("JMeter 5.6.3 原生导入失败，请核对安装与 Java 运行环境")
        samplers = ET.parse(imported).findall("./hashTree/HTTPSamplerProxy")
    if len(samplers) != len(targets):
        raise ValueError("原生导入数量与目标数不一致，请核对请求内容")
    return samplers


def origin(target):
    parts = urlsplit(target.url)
    return parts.scheme, parts.hostname, str(parts.port or "")


def generate(targets, path, jmeter):
    """Write an inert draft even when installation checks fail. Errors block authorization."""
    try:
        samplers = native_samplers(targets, path.parent, jmeter)
    except (ValueError, OSError, subprocess.TimeoutExpired, ET.ParseError) as exc:
        samplers = [element("HTTPSamplerProxy", "HttpTestSampleGui", t.id) for t in targets]
        write_draft(targets, samplers, path)
        if isinstance(exc, ValueError):
            raise
        raise ValueError("原生导入未完成，请核对 JMeter 5.6.3 和 Java 环境") from None
    write_draft(targets, samplers, path)


def add_arguments(node, name="HTTPsampler.Arguments"):
    # JMeter's GUI editors need this property even for empty parameter lists.
    args = ET.SubElement(node, "elementProp", name=name, elementType="Arguments")
    return ET.SubElement(args, "collectionProp", name="Arguments.arguments")


def write_draft(targets, samplers, path):
    root = ET.Element("jmeterTestPlan", version="1.2", properties="5.0", jmeter="5.6.3")
    tree = ET.SubElement(root, "hashTree")
    test_plan = element("TestPlan", "TestPlanGui", "接口试跑草稿")
    add_arguments(test_plan, "TestPlan.user_defined_variables")
    tree.append(test_plan)
    plan = ET.SubElement(tree, "hashTree")
    threads = element("ThreadGroup", "ThreadGroupGui", "整批未执行")
    threads.set("enabled", "false")
    plan.append(threads)
    setprop(threads, "ThreadGroup.on_sample_error", "continue")
    loop = ET.SubElement(
        threads,
        "elementProp",
        name="ThreadGroup.main_controller",
        elementType="LoopController",
        guiclass="LoopControlPanel",
        testclass="LoopController",
        testname="一次",
        enabled="true",
    )
    setprop(loop, "LoopController.loops", "1")
    setprop(loop, "LoopController.continue_forever", "false", "boolProp")
    setprop(threads, "ThreadGroup.num_threads", "1")
    setprop(threads, "ThreadGroup.scheduler", "false", "boolProp")
    group = ET.SubElement(plan, "hashTree")
    defaults = element("ConfigTestElement", "HttpDefaultsGui", "HTTP 请求默认值")
    add_arguments(defaults)
    group.extend([defaults, ET.Element("hashTree")])
    if any(target.rule for target in targets):
        add_response_parser(group)
    common = Counter(map(origin, targets)).most_common(1)[0][0]
    fields = ("protocol", "domain", "port")
    for key, value in zip(fields, common):
        setprop(defaults, "HTTPSampler." + key, value)
    for target, sampler in zip(targets, samplers):
        sampler.set("testname", f"{target.titles[0]} [{target.id}]")
        identity = {"guest": "访客", "login": "登录用户"}.get(target.identity, "身份待确认")
        note = {
            "quotes": "至少返回一条语录，且每条都是字符串。",
            "ratings": "评分记录必须是数组。没有评分历史时允许空数组。",
        }.get(target.rule, "")
        setprop(sampler, "TestPlan.comments", f"{identity} · {'、'.join(target.titles)}。{note}")
        scheme, host, port = origin(target)
        # An empty sampler port would inherit an unrelated custom default.
        if not port and common[2]:
            port = "443" if scheme == "https" else "80"
        for key, value, default in zip(fields, (scheme, host, port), common):
            setprop(sampler, "HTTPSampler." + key, value if value != default else "")
        parts = urlsplit(target.url)
        resource = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        setprop(sampler, "HTTPSampler.path", resource)
        setprop(sampler, "HTTPSampler.method", target.method)
        setprop(sampler, "HTTPSampler.contentEncoding", target.encoding)
        for key in ("follow_redirects", "auto_redirects", "image_parser"):
            setprop(sampler, "HTTPSampler." + key, "false", "boolProp")
        # The native importer may split or decode the query. Keep its bytes in the path.
        for item in list(sampler):
            if item.get("name") in ("HTTPsampler.Arguments", "HTTPSampler.header_manager"):
                sampler.remove(item)
        arguments = add_arguments(sampler)
        setprop(sampler, "HTTPSampler.postBodyRaw", str(target.body is not None).lower(), "boolProp")
        if target.body is not None:
            body = ET.SubElement(arguments, "elementProp", name="", elementType="HTTPArgument")
            setprop(body, "HTTPArgument.always_encode", "false", "boolProp")
            setprop(body, "Argument.value", target.body)
            setprop(body, "Argument.metadata", "=")
        group.append(sampler)
        children = ET.SubElement(group, "hashTree")
        manager = element("HeaderManager", "HeaderPanel", f"请求头 · {identity}")
        if target.identity == "guest":
            setprop(manager, "TestPlan.comments", "访客请求不带账号 Cookie。")
        elif target.identity == "login":
            setprop(manager, "TestPlan.comments", "执行时按本轮账号数据行绑定会话。")
        headers = ET.SubElement(manager, "collectionProp", name="HeaderManager.headers")
        for key, value in target.headers:
            header = ET.SubElement(headers, "elementProp", name="", elementType="Header")
            setprop(header, "Header.name", key)
            setprop(header, "Header.value", value)
        children.extend([manager, ET.Element("hashTree")])
        if target.rule:
            add_assertions(children, target)
    ET.indent(root)
    path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True).replace(b"\r", b"&#13;"))
