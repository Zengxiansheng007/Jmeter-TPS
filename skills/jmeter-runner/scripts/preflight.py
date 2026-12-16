"""Offline entry points for inspecting hand-written JMX and preparing a review."""

from pathlib import Path
import xml.etree.ElementTree as ET

from jmx_check import Scan
from runner_plan import REQUIRED, build_plan, integer


def inspect_jmx(source):
    return Scan(source).public()


def make_plan(source, options):
    return build_plan(Scan(source), options)


def prepare(source=None, options=None, *, intent="inspect"):
    """Never executes a JMX, even with complete inputs."""
    if intent == "write":
        return {"status": "write", "message": "请先准备手写 JMX，Runner 只检查和运行现有脚本。"}
    try:
        scan = Scan(source)
        inspection = scan.public()
    except ValueError as exc:
        return {"status": "blocked", "message": str(exc)}
    if intent == "inspect":
        return {"status": "checked", "inspection": inspection, "message": "离线检查结束，未发出请求。"}
    missing = [key for key in REQUIRED if key not in (options or {})]
    if not missing:
        try:
            plan = build_plan(scan, options)
        except ValueError as exc:
            return {"status": "blocked", "inspection": inspection, "message": str(exc)}
        return {"status": "review", "plan": plan, "inspection": inspection,
                "message": "请核对计划，明确批准前不会发出请求。"}
    return {"status": "missing", "inspection": inspection, "missing": missing,
            "message": "请补齐环境、所选接口、明确的可重复调用许可和并发范围。"}


def _set(xml, name, value, kind):
    prop = xml.find(f"*[@name='{name}']")
    if prop is None:
        prop = ET.SubElement(xml, kind, name=name)
    prop.tag = kind
    prop.text = str(value).lower()


def write_copy(source, target_id, destination, *, threads, duration, ramp, trial=False, plan=None):
    """Emit a GUI-readable private copy. Return the private native label for JTL matching."""
    scan = Scan(source)
    scan.require([target_id])
    if not trial:
        integer(threads)
        if integer(ramp, 0) >= integer(duration):
            raise ValueError("正式档的升压时间须短于总时长。")
    if plan is not None:
        if not isinstance(plan, dict) or build_plan(scan, plan.get("options")) != plan:
            raise ValueError("脚本、依赖或计划已变更，请重新确认。")
        if target_id not in plan["options"]["selected"] or (
                not trial and (not plan["tiers"][0] <= threads <= plan["tiers"][-1]
                               or duration != plan["duration"] or ramp != plan["ramp"])):
            raise ValueError("本次接口或负载超出计划，请重新确认。")
    request, ancestors = scan.items[target_id]
    group = next(n.xml for n in ancestors if n.xml.tag == "ThreadGroup")
    for node in scan.xml.iter("ThreadGroup"):
        if node is not group:
            node.set("enabled", "false")
    for node in scan.xml.iter("HTTPSamplerProxy"):
        if node is not request.xml:
            node.set("enabled", "false")

    for name, value, kind in [
        ("num_threads", 1 if trial else threads, "intProp"),
        ("ramp_time", 0 if trial else ramp, "intProp"),
        ("scheduler", not trial, "boolProp"),
        ("duration", 0 if trial else duration, "longProp"),
        ("delay", 0, "longProp"),
    ]:
        _set(group, f"ThreadGroup.{name}", value, kind)
    loop = group.find("*[@name='ThreadGroup.main_controller']")
    _set(loop, "LoopController.loops", 1 if trial else -1, "stringProp")
    _set(loop, "LoopController.continue_forever", False, "boolProp")
    for config, (filename, _, _) in scan.files_for([target_id]).items():
        config.xml.find("*[@name='filename']").text = str(filename)
    try:
        path = Path(destination)
        if str(path).startswith(("\\\\", "//")):
            raise ValueError
        path.parent.mkdir(parents=True, exist_ok=True)
        ET.indent(scan.xml)
        with path.open("xb") as handle:
            ET.ElementTree(scan.xml).write(handle, encoding="utf-8", xml_declaration=True)
    except (OSError, TypeError, ValueError):
        raise ValueError("无法创建运行副本，请使用本机未占用的新文件名。") from None
    return request.xml.get("testname")
