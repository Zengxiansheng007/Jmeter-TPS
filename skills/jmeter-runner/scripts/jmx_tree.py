"""Read JMeter's alternating test element/hashTree structure without starting Java."""

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import xml.etree.ElementTree as ET


@dataclass(eq=False)
class Node:
    xml: ET.Element
    position: str
    children: list["Node"]

    def get(self, key, default=""):
        return self.xml.findtext(f"*[@name='{key}']", default)


def _children(tree, prefix=""):
    if tree.tag != "hashTree" or len(tree) % 2:
        raise ValueError
    nodes = []
    for i in range(0, len(tree), 2):
        item = tree[i]
        position = f"{prefix}/{i // 2 + 1}"
        enabled = item.get("enabled", "true")
        if item.tag == "hashTree" or enabled not in ("true", "false"):
            raise ValueError
        children = _children(tree[i + 1], position)
        if enabled == "true":
            nodes.append(Node(item, position, children))
    return nodes


def read_tree(source):
    try:
        path = Path(source)
        if str(path).startswith(("//", "\\\\")) or not path.is_file():
            raise ValueError
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig")
        if "<!DOCTYPE" in text or "\0" in text:
            raise ValueError
        root = ET.fromstring(text)
        if (root.tag != "jmeterTestPlan" or len(root) != 1 or len(root[0]) != 2
                or root[0][0].tag != "TestPlan"):
            raise ValueError
        return path.resolve(), root, _children(root[0]), hashlib.sha256(raw).hexdigest()
    except (TypeError, OSError, ET.ParseError, ValueError, RecursionError):
        raise ValueError("请提供本机可读取、测试树完整的 UTF-8 JMX 原件。") from None


def walk(nodes, ancestors=()):
    for node in nodes:
        yield node, ancestors
        yield from walk(node.children, ancestors + (node,))


_GENERIC_NAME = re.compile(
    r"(?:查询|搜索|检索|列表|详情|分类|分页|筛选|排序|统计|汇总|读取|获取|查看|校验|检查|刷新|"
    r"订单|商品|库存|图书|文章|主题|事项|通知|公告|首页|栏目|目录|菜单|内容|状态|记录|信息|"
    r"接口|请求|服务|数据|脚本|本机|回环|模拟|示例|测试|压测|性能|批量|单|双|多|"
    r"(?:PC|Web|App|H5|移动|桌面|客户)端)+"
)


def display_name(label, target_id):
    # A single unfamiliar fragment can be a person's name. Never publish a substring.
    if len(label) <= 24 and _GENERIC_NAME.fullmatch(label):
        return label
    return f"接口 {target_id}" if target_id else "脚本"


# JMeter deserializes disabled nodes too. Only this GUI component vocabulary and
# plain properties may travel to Java. Do not "clean" unsupported components.
_COMPONENTS = {
    "TestPlan", "ThreadGroup", "GenericController", "HTTPSamplerProxy",
    "HeaderManager", "ConfigTestElement", "CSVDataSet", "Arguments",
    "JSONPathAssertion", "ResponseAssertion", "ResultCollector", "ConstantTimer",
}
_GUI = {
    "TestPlanGui", "ThreadGroupGui", "LogicControllerGui", "HttpTestSampleGui",
    "HeaderPanel", "HttpDefaultsGui", "TestBeanGUI", "JSONPathAssertionGui",
    "AssertionGui", "ViewResultsFullVisualizer", "SummaryReport", "StatVisualizer",
    "TableVisualizer", "SimpleDataWriter", "ArgumentsPanel", "HTTPArgumentsPanel",
    "LoopControlPanel", "ConstantTimerGui", "GraphVisualizer", "StatGraphVisualizer",
}
_ELEMENT = {"Arguments", "Argument", "Header", "HTTPArgument", "LoopController"}
_SCALAR = {"stringProp", "boolProp", "intProp", "longProp"}
_ATTRS = {"testclass", "guiclass", "testname", "enabled"}


def _gui(node, klass):
    return (("guiclass" not in node.attrib or node.get("guiclass") in _GUI)
            and node.get("testclass", klass) == klass)


def _save_config(obj):
    return (not obj.attrib and len(obj) == 2 and obj[0].tag == "name" and not obj[0].attrib
            and not len(obj[0]) and obj[0].text == "saveConfig" and obj[1].tag == "value"
            and obj[1].attrib == {"class": "SampleSaveConfiguration"}
            and all(not e.attrib and not len(e) and e.text in ("true", "false", "0", "1", "2")
                    for e in obj[1]))


def _properties(item):
    seen = set()
    for prop in item:
        if item.tag == "ResultCollector" and prop.tag == "objProp" and _save_config(prop):
            continue
        name = prop.get("name")
        if (name is None or name.startswith("TestElement.")
                or (item.tag != "collectionProp" and name in seen)):
            return False
        seen.add(name)
        if prop.tag == "elementProp":
            kind = prop.get("elementType")
            if (kind not in _ELEMENT or not _gui(prop, kind)
                    or prop.attrib.keys() - _ATTRS - {"elementType", "name"}):
                return False
        elif prop.tag not in _SCALAR | {"collectionProp"} or prop.attrib.keys() - {"name"}:
            return False
        if (prop.tag in _SCALAR and len(prop)) or not _properties(prop):
            return False
    return True


def unsupported(root):
    """Yield tree positions only, never raw component details in public errors."""
    def walk(tree, prefix="", active=True):
        if tree.attrib:
            yield prefix or "/"
        for i in range(0, len(tree), 2):
            node = tree[i]
            position = f"{prefix}/{i // 2 + 1}"
            enabled = active and node.get("enabled", "true") == "true"
            if (node.tag not in _COMPONENTS or node.attrib.keys() - _ATTRS
                    or not _gui(node, node.tag) or not _properties(node)):
                yield position
            if enabled and (
                (node.tag == "ResultCollector" and node.findtext("*[@name='filename']"))
                or node.findtext("*[@name='TestPlan.user_define_classpath']")
                or any(re.search(r"\$\{(?![A-Za-z_\u4e00-\u9fff][\w.-]*\})|\$\{__", value)
                       for value in (*node.itertext(), *node.attrib.values()))
            ):
                yield position
            yield from walk(tree[i + 1], position, enabled)

    if root.attrib.keys() - {"version", "properties", "jmeter"}:
        yield "/"
    yield from walk(root[0])
