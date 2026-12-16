"""Effective JMeter dependencies and diagnostics, kept apart from private XML."""

import csv
import hashlib
from io import StringIO
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from jmx_http import ConflictingDefaults, endpoint
from jmx_tree import display_name, read_tree, unsupported, walk


def _dependency(node):
    info = {"kind": node.xml.tag, "position": node.position}
    if node.xml.tag == "ConstantTimer":
        delay = node.get("ConstantTimer.delay")
        if re.fullmatch(r"[0-9]{1,19}", delay) and int(delay) < 2**63:
            info["delay_ms"] = int(delay)
    return info


def _business_check(assertion):
    if assertion.xml.tag == "ResponseAssertion":
        strings = assertion.xml.findall("*[@name='Asserion.test_strings']/stringProp")
        return (assertion.get("Assertion.test_field") == "Assertion.response_data"
                and assertion.get("Assertion.test_type") in {"1", "2", "8", "16"}
                and bool(strings) and all(s.text and s.text.strip() not in ("", ".*") for s in strings))
    return (assertion.get("JSON_PATH").startswith("$.")
            and assertion.get("INVERT", "false") == "false"
            and assertion.get("JSONVALIDATION") == "true"
            and bool(assertion.get("EXPECTED_VALUE")))


def _csv_input(base, config):
    """Resolve local data only. Never follow network paths supplied by a JMX."""
    filename = config.get("filename")
    path = Path(filename)
    if (not filename or "${" in filename or filename.startswith(("\\\\", "//"))
            or ":" in filename[len(path.drive):] or ".." in path.parts):
        raise ValueError
    path = (base / path).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError
    raw = path.read_bytes()
    encoding = config.get("fileEncoding") or "utf-8"
    delimiter = config.get("delimiter") or ","
    if delimiter == r"\t":
        delimiter = "\t"
    quoted = config.get("quotedData", "false")
    ignore = config.get("ignoreFirstLine", "false")
    if len(delimiter) != 1 or {quoted, ignore} - {"true", "false"}:
        raise ValueError
    lines = StringIO(raw.decode(encoding), newline="")
    names = config.get("variableNames")
    # JMeter always parses an inferred header as CSV. Only data quoting is optional.
    if names:
        columns = names.split(",")
        if ignore == "true":
            next(lines)
    else:
        columns = next(csv.reader([next(lines)], delimiter=delimiter, strict=True))
    columns = [name.strip() for name in columns]
    if not columns or not all(columns) or len(set(columns)) != len(columns):
        raise ValueError
    quoting = csv.QUOTE_MINIMAL if quoted == "true" else csv.QUOTE_NONE
    records = csv.reader(lines, delimiter=delimiter, quoting=quoting, strict=True)
    if len(next(records)) != len(columns) or any(len(row) != len(columns) for row in records):
        raise ValueError
    return path, hashlib.sha256(raw).hexdigest(), columns


class Scan:
    """Own the exact parsed document used for preview, planning or copying."""

    def __init__(self, source):
        self.path, self.xml, nodes, self.sha256 = read_tree(source)
        self.issues = []
        self.files = {}
        self.origins = {}
        active = list(walk(nodes))
        samplers = [pair for pair in active if pair[0].xml.tag == "HTTPSamplerProxy"]
        self.items = {f"T{i:02d}": pair for i, pair in enumerate(samplers, 1)}
        self.groups = [n for n, _ in active if n.xml.tag == "ThreadGroup"]
        self.csv_inputs = [(n, parents) for n, parents in active if n.xml.tag == "CSVDataSet"]
        self.csv_by_target = {}
        self.inputs = {}
        self.disabled = {
            "http": len(self.xml.findall(".//HTTPSamplerProxy")) - len(samplers),
            "csv": len(self.xml.findall(".//CSVDataSet")) - len(self.csv_inputs),
        }
        if not self.items:
            self.issues.append({"scope": "batch", "targets": [], "position": "/",
                                "reason": "没有已启用的 HTTP 请求。",
                                "action": "请核对测试计划、线程组和请求的启用开关后重检。"})
        for position in unsupported(self.xml):
            self.issues.append({"scope": "batch", "targets": list(self.items), "position": position,
                                "reason": "存在无法隔离的组件、属性或额外文件读写。",
                                "action": "请核对该位置，使用标准 HTTP 测试树且关闭额外写入后重检。"})
        self.targets = [self._check(key, *pair) for key, pair in self.items.items()]
        for target in self.targets:
            target["eligible"] = not any(
                i["scope"] == "batch" or target["id"] in i["targets"] for i in self.issues
            )

    def public(self):
        def count(text):
            return int(text) if re.fullmatch(r"-?\d{1,10}", text) else None

        groups = [{"position": n.position, "threads": count(n.get("ThreadGroup.num_threads")),
                   "loops": count(n.xml.findtext(".//*[@name='LoopController.loops']", ""))}
                  for n in self.groups]
        return {"sha256": self.sha256, "targets": self.targets, "issues": self.issues,
                "groups": groups, "disabled": self.disabled}

    def require(self, selected):
        if any(k not in self.items for k in selected):
            raise ValueError("接口不在已启用请求中，请重新预检。")
        for issue in self.issues:
            if issue["scope"] == "batch" or set(selected).intersection(issue["targets"]):
                raise ValueError(issue["position"] + " " + issue["reason"] + issue["action"])

    def files_for(self, selected):
        return {node: self.files[node] for key in selected for node in self.csv_by_target[key]}

    def target_digest(self, key):
        """Bind a resume decision to this request's XML, inherited settings and CSV content."""
        digest = hashlib.sha256()
        for node in self.inputs[key]:
            digest.update(ET.tostring(node.xml, encoding="utf-8").strip())
            if node in self.files:
                digest.update(self.files[node][1].encode("ascii"))
        return digest.hexdigest()

    def _issue(self, key, node, reason, action, scope="target"):
        for issue in self.issues:
            if issue["position"] == node.position and issue["reason"] == reason:
                if key not in issue["targets"]:
                    issue["targets"].append(key)
                    if scope != "review" and len(issue["targets"]) == len(self.items):
                        issue["scope"] = "batch"
                return
        self.issues.append({"scope": scope, "targets": [key], "position": node.position,
                            "reason": reason, "action": action})

    def _csv_dependencies(self, key, request, ancestors):
        # CSVDataSet listens for thread iterations, even in sibling controllers.
        # Only other samplers and thread groups are switched off in the copy.
        for node, parents in self.csv_inputs:
            if any(p not in ancestors and p is not request for p in parents
                   if p.xml.tag in ("ThreadGroup", "HTTPSamplerProxy")):
                continue
            if (parents == ancestors[:1] or parents == (*ancestors, request)
                    or (parents[:2] == ancestors[:2]
                        and all(p.xml.tag == "GenericController" for p in parents[2:]))):
                yield node
            else:
                self._issue(key, node, "无法确定 CSV 的执行范围。",
                            "请核对 CSV 在测试计划、线程组或控制器中的位置后重检。", "batch")

    def _variables(self, key, request, ancestors, applicable):
        available = set()
        for node in applicable:
            if node.xml.tag in ("Arguments", "TestPlan"):
                for arg in node.xml.iterfind(".//elementProp[@elementType='Argument']"):
                    name = arg.findtext("*[@name='Argument.name']")
                    if name:
                        available.add(name)
        for node in self.csv_by_target[key]:
            try:
                if node not in self.files:
                    self.files[node] = _csv_input(self.path.parent, node)
                # A sibling controller may load its CSV after the HTTP request.
                if any(node in parent.children for parent in (*ancestors, request)):
                    available.update(self.files[node][2])
            except (OSError, ValueError, csv.Error, LookupError, StopIteration):
                self._issue(key, node, "CSV 文件缺失、不可读或数据行与列定义不符。",
                            "请核对脚本目录内的文件、编码、分隔符、引号设置和每行列数后重检。")
                return
        overrides = {p.get("name") for p in request.xml
                     if p.text and p.get("name", "").startswith("HTTPSampler.")}
        for node in [request, *applicable]:
            for prop in node.xml:
                if node.xml.tag == "ConfigTestElement" and prop.get("name") in overrides:
                    continue
                references = re.findall(r"\$\{([^{}]+)\}", "".join(prop.itertext()))
                if set(references) - available:
                    self._issue(key, node, "变量缺少有效来源或依赖其他请求。",
                                "核对变量名及启用的本地数据来源后重检。")

    def _headers(self, key, applicable):
        for header in (n for n in applicable if n.xml.tag == "HeaderManager"):
            for row in header.xml.iterfind(".//elementProp[@elementType='Header']"):
                name = row.findtext("*[@name='Header.name']", "")
                value = row.findtext("*[@name='Header.value']", "")
                if (not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_|~-]+", name)
                        or name.lower() == "host" or re.search(r"[\r\n]", value)):
                    self._issue(key, header, "请求头可能改变路由或结构。",
                                "核对请求头名称、值和 Host 覆盖后重检。")

    def _assertions(self, key, request, applicable):
        checks = [n for n in applicable if n.xml.tag in ("JSONPathAssertion", "ResponseAssertion")]
        if any(n.get("Assertion.assume_success") == "true" for n in checks):
            self._issue(key, request, "断言可能覆盖请求失败。", "核对忽略状态设置后重检。")
        if not checks:
            self._issue(key, request, "缺少有效业务断言。", "补齐判断业务成功的断言后重检。")
        elif not any(_business_check(n) for n in checks):
            self._issue(key, checks[0], "无法确定断言是否覆盖业务成功条件。",
                        "请工程师核实断言路径、预期值及含义。", "review")

    def _check(self, key, request, ancestors):
        if (len(ancestors) < 2 or ancestors[1].xml.tag != "ThreadGroup"
                or any(n.xml.tag != "GenericController" for n in ancestors[2:])
                or ancestors[1].xml.find("elementProp[@name='ThreadGroup.main_controller']"
                                         "[@elementType='LoopController']") is None):
            self._issue(key, request, "无法确认线程组、循环控制器及执行范围。",
                        "核对标准线程组和循环控制器后重检。", "batch")
        # At each level, configs, timers and assertions apply to all sibling samplers.
        applicable = [child for parent in (*ancestors, request) for child in parent.children
                      if child.xml.tag in ("HeaderManager", "ConfigTestElement", "JSONPathAssertion",
                                           "Arguments", "ResponseAssertion", "ConstantTimer")]
        self.csv_by_target[key] = list(self._csv_dependencies(key, request, ancestors))
        applicable.extend(self.csv_by_target[key])
        applicable += [n for n in ancestors if n.xml.tag == "TestPlan"
                       and n.xml.find("*[@name='TestPlan.user_defined_variables']") is not None]
        self.inputs[key] = (*ancestors, request, *applicable)
        label = request.xml.get("testname", "")
        if not label.strip() or label.strip().lower() == "total" or re.search(r"[\r\n]|\$\{", label):
            self._issue(key, request, "无法唯一匹配原生报告标签。", "请核对请求名，避开空值和 Total 后重检。")
        self._headers(key, applicable)
        self._variables(key, request, ancestors, applicable)
        configs = [n for n in applicable if n.xml.tag == "ConfigTestElement"]
        try:
            method, self.origins[key] = endpoint(request, configs)
        except ConflictingDefaults:
            method = "待核实"
            self._issue(key, request, "生效的 HTTP 请求默认值存在冲突。",
                        "请统一默认值或在请求中明确填写冲突字段后重检。")
        except ValueError:
            method = "待核实"
            self._issue(key, request, "无法确定独立 HTTP(S) 请求的方法或目标环境。",
                        "核对请求、默认值、重定向、嵌入资源、代理和附加文件后重检。")
        self._assertions(key, request, applicable)
        return {
            "id": key,
            "name": display_name(request.xml.get("testname", ""), key),
            "method": method,
            "position": request.position,
            "dependencies": [_dependency(n) for n in applicable],
        }
