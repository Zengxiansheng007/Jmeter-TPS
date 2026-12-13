"""Build one shared native ForEach/Switch pair around editable, sibling HTTP targets."""

from pathlib import Path
import xml.etree.ElementTree as ET

from jmx import element, setprop


def route(targets):
    # Only Writer-generated IDs are constants. User-edited labels are read at run time.
    # The native ForEach GUI is a single-line editor. Keep explicit Groovy separators.
    script = Path(__file__).with_name("selector.groovy").read_text(encoding="utf8")
    code = " ".join(line.strip() for line in script.splitlines())
    code = code.replace("ALLOWED", " ".join(t.id for t in targets))
    code = code.replace("TOKEN_IDS", " ".join(t.id for t in targets if t.ctoken))
    code = code.replace("GUESTS", " ".join(t.id for t in targets if t.identity == "guest"))
    return "${__groovy(" + code.replace(",", r"\,") + ")}"


def add_selector(plan, group, targets):
    args = plan.find("elementProp/collectionProp")
    field = ET.SubElement(args, "elementProp", name="target", elementType="Argument")
    setprop(field, "Argument.name", "target")
    setprop(field, "Argument.value", "${__P(target,)}")
    setprop(field, "Argument.metadata", "=")
    choices = "、".join(t.id for t in targets[:3]) + (" 等" if len(targets) > 3 else "")
    setprop(
        plan,
        "TestPlan.comments",
        f"先关闭“运行前自动保存”。下方 target 填 ALL 或单个编号（{choices}）。留空不发送。",
    )

    loop = element("ForeachController", "ForeachControlPanel", "遍历本次选择")
    setprop(loop, "ForeachController.inputVal", route(targets))
    setprop(loop, "ForeachController.returnVal", "tps_label")
    setprop(loop, "ForeachController.useSeparator", "true", "boolProp")
    switch = element("SwitchController", "SwitchControllerGui", "按请求名执行")
    setprop(switch, "SwitchController.value", "${tps_label}")
    branches = ET.Element("hashTree")
    subtree = ET.Element("hashTree")
    subtree.extend([switch, branches])
    group.extend([loop, subtree])
    return branches
