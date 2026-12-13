"""Keep the editable expected values on their own sampler, never in shared state."""

from pathlib import Path
import xml.etree.ElementTree as ET

from jmx import element, setprop


# The shared parser reports shape only. Each local assertion selects one field and its allowed shape.
BUSINESS = {
    "quotes": ("语录列表非空，每项都是字符串", "quotes", "非空字符串数组"),
    "ratings": ("评分必须是数组，允许为空", "ratings", "空数组|非空数组"),
    "success": ("顶层 success 为布尔值 true", "success", "布尔值 true"),
    "code-zero": ("顶层 code 为数值 0", "code", "数值 0"),
}


def add_response_parser(group):
    parser = element("JSR223PostProcessor", "TestBeanGUI", "解析响应 · 业务与登录提示")
    setprop(parser, "TestPlan.comments", "只提取本次响应的类型和提示。请在对应请求下编辑预期。")
    setprop(parser, "scriptLanguage", "groovy")
    setprop(parser, "cacheKey", "true")
    setprop(parser, "script", Path(__file__).with_name("response.groovy").read_text(encoding="utf8"))
    group.extend([parser, ET.Element("hashTree")])


def check(children, title, expected, message, variable=None):
    node = element("ResponseAssertion", "AssertionGui", title)
    patterns = ET.SubElement(node, "collectionProp", name="Asserion.test_strings")
    ET.SubElement(patterns, "stringProp", name="0").text = expected
    if variable:
        setprop(node, "Assertion.scope", "variable")
        setprop(node, "Scope.variable", variable)
        setprop(node, "Assertion.test_field", "Assertion.response_data")
        setprop(node, "TestPlan.comments", f"仅检查本请求。{variable} 应匹配 {expected}。")
    else:
        setprop(node, "Assertion.test_field", "Assertion.response_code")
    setprop(node, "Assertion.test_type", "1", "intProp")  # full regex match
    setprop(node, "Assertion.custom_message", message)
    children.extend([node, ET.Element("hashTree")])


def add_assertions(children, target):
    if target.rule in ("quotes", "ratings"):
        check(children, "HTTP 状态为 200", "200", "未返回 HTTP 200")
    else:
        check(children, "HTTP 状态为 2xx", "2[0-9][0-9]", "未返回 HTTP 2xx")
    title, field, expected = BUSINESS[target.rule]
    variable = "tps_" + field
    check(children, title, expected, f"原判据为顶层 {field} 匹配 {expected}，实测 ${{{variable}}}", variable)
    check(children, "无登录失效提示", "无登录失效提示", "登录检查失败，实测 ${tps_login}", "tps_login")
