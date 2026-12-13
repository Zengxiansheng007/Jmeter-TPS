"""Activate the authorized, natively imported draft. Keep the target subtrees intact."""

import hashlib
from pathlib import Path
import xml.etree.ElementTree as ET

from jmx import element, setprop
from selector import add_selector


def add_accounts(out, batch, group, threads):
    directory = out / ".private"
    directory.mkdir(exist_ok=True)
    hashes = {}
    for name, header, values in [("accounts", "cookie", batch.cookies), ("ctokens", "ctoken", batch.ctokens)]:
        if values:
            data = "\n".join([header, *values, ""]).encode("utf8")
            hashes[name] = hashlib.sha256(data).hexdigest()
            (directory / f"{name}.csv").write_bytes(data)
    setprop(threads, "ThreadGroup.num_threads", "${__P(accounts,1)}")
    csv = element("CSVDataSet", "TestBeanGUI", "CSV 数据文件设置 · 测试账号")
    setprop(csv, "filename", ".private/accounts.csv")
    setprop(csv, "fileEncoding", "UTF-8")
    setprop(csv, "variableNames", "tps_cookie")
    setprop(csv, "delimiter", r"\t")
    setprop(csv, "shareMode", "shareMode.all")
    for key, enabled in (
        ("ignoreFirstLine", True),
        ("recycle", False),
        ("stopThread", True),
        ("quotedData", False),
    ):
        setprop(csv, key, str(enabled).lower(), "boolProp")
    group[2:2] = [csv, ET.Element("hashTree")]
    note = "按线程数选用 .private/accounts.csv 前 N 行账号。混合计划单选访客也要保留此文件。"
    if batch.ctokens:
        note += "查询值取 .private/ctokens.csv 对应行。"
    setprop(threads, "TestPlan.comments", note)
    return hashes


def finalize(out, batch):
    root = ET.parse(out / "draft.jmx")
    plan = root.find("./hashTree/TestPlan")
    threads = root.find(".//ThreadGroup")
    group = root.find("./hashTree/hashTree/hashTree")
    if plan is None or threads is None or group is None:
        raise ValueError("计划结构不完整")
    plan.set("testname", "接口验证 · 默认未选择")
    threads.set("testname", "接口试跑")
    threads.set("enabled", "true")
    loop = threads.find("elementProp[@name='ThreadGroup.main_controller']")
    setprop(loop, "LoopController.continue_forever", "false", "boolProp")
    config = group.find("ConfigTestElement")
    setprop(config, "HTTPSampler.connect_timeout", "10000")
    setprop(config, "HTTPSampler.response_timeout", "15000")
    pairs = list(zip(group[::2], group[1::2]))
    evidence = element("JSR223PostProcessor", "TestBeanGUI", "核对实际请求身份")
    setprop(evidence, "scriptLanguage", "groovy")
    setprop(evidence, "cacheKey", "true")
    scripts = Path(__file__).parent
    script = (scripts / "evidence.groovy").read_text(encoding="utf8")
    follow = [t.id for t in batch.targets if t.follow]
    if follow:
        redirect = (scripts / "redirect.groovy").read_text(encoding="utf8")
        guard = f"if ({follow!r}.any {{ sampler.name.endsWith('['+it+']') }})"
        script = script.replace("// FOLLOW_SAME_ORIGIN", guard + " {\n" + redirect + "\n}")
    setprop(evidence, "script", script)
    group[2:2] = [evidence, ET.Element("hashTree")]
    hashes = add_accounts(out, batch, group, threads) if batch.cookies else {}
    branches = add_selector(plan, group, batch.targets)
    requests = [pair for pair in pairs if pair[0].tag == "HTTPSamplerProxy"]
    for (sampler, children), target in zip(requests, batch.targets, strict=True):
        if target.identity == "login":
            headers = children.find("HeaderManager/collectionProp")
            if headers is None:
                raise ValueError("登录目标缺少请求头配置")
            cookie = ET.SubElement(headers, "elementProp", name="", elementType="Header")
            setprop(cookie, "Header.name", "Cookie")
            setprop(cookie, "Header.value", "${tps_cookie}")
        if target.ctoken:
            path_value = sampler.findtext("*[@name='HTTPSampler.path']")
            if not path_value:
                raise ValueError("登录目标缺少路径")
            suffix = "&" if "?" in path_value else "?"
            setprop(sampler, "HTTPSampler.path", path_value + suffix + "ctoken=${tps_ctoken}")
        group.remove(sampler)
        group.remove(children)
        branches.extend([sampler, children])
    for gui, title in [
        ("ViewResultsFullVisualizer", "查看结果树"),
        ("SummaryReport", "汇总报告"),
        ("StatVisualizer", "聚合报告"),
    ]:
        listener = element("ResultCollector", gui, title)
        listener.set("enabled", "false")
        group.extend([listener, ET.Element("hashTree")])
    ET.indent(root)
    path = out / "plan.jmx"
    path.write_bytes(
        ET.tostring(root.getroot(), encoding="utf-8", xml_declaration=True).replace(b"\r", b"&#13;")
    )
    return path, hashes
