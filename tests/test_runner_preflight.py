"""Public, offline Runner operations against a hand-written synthetic JMX."""

import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
import uuid
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/jmeter-runner/scripts"))
import preflight


ASSERTION = """
<JSONPathAssertion guiclass="JSONPathAssertionGui" testclass="JSONPathAssertion" testname="业务成功">
  <stringProp name="JSON_PATH">$.success</stringProp>
  <boolProp name="JSONVALIDATION">true</boolProp>
  <stringProp name="EXPECTED_VALUE">true</stringProp>
</JSONPathAssertion><hashTree/>"""
HEADERS = """
<HeaderManager guiclass="HeaderPanel" testclass="HeaderManager" testname="请求头">
  <collectionProp name="HeaderManager.headers">
    <elementProp name="" elementType="Header">
      <stringProp name="Header.name">X-Example</stringProp>
      <stringProp name="Header.value">private-fixture</stringProp>
    </elementProp>
  </collectionProp>
</HeaderManager><hashTree/>"""


def csv_data(enabled=True, names="item"):
    return f"""
    <CSVDataSet testclass="CSVDataSet" guiclass="TestBeanGUI" testname="数据" enabled="{str(enabled).lower()}">
      <stringProp name="filename">input.csv</stringProp>
      <stringProp name="variableNames">{names}</stringProp>
      <stringProp name="delimiter">,</stringProp>
      <boolProp name="recycle">true</boolProp>
    </CSVDataSet><hashTree/>"""


def http_defaults(field, value, enabled=True):
    return (f'<ConfigTestElement guiclass="HttpDefaultsGui" testclass="ConfigTestElement" '
            f'enabled="{str(enabled).lower()}">'
            f'<stringProp name="HTTPSampler.{field}">{value}</stringProp>'
            '</ConfigTestElement><hashTree/>')


def sampler(method="GET", label="事项查询", enabled=True, assertions=ASSERTION, extra=""):
    return f"""
    <HTTPSamplerProxy guiclass="HttpTestSampleGui" testclass="HTTPSamplerProxy"
        testname="{label}" enabled="{str(enabled).lower()}">
      <stringProp name="HTTPSampler.method">{method}</stringProp>
      <stringProp name="HTTPSampler.path">/local</stringProp>
      <boolProp name="HTTPSampler.follow_redirects">true</boolProp>
      {extra}
    </HTTPSamplerProxy><hashTree>{HEADERS}{assertions}</hashTree>"""


class OfflineRunner(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / f"runner-{uuid.uuid4().hex}"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.source = self.root / "输入.jmx"
        self.received = []

        class Receiver(BaseHTTPRequestHandler):
            def handle(handler):
                self.received.append(handler.client_address)

        server = HTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.port = server.server_port

    def tearDown(self):
        self.assertEqual(self.received, [], "检查、出计划和导出副本均不得连接业务目标")

    def script(self, requests, shared=""):
        self.source.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<jmeterTestPlan version="1.2" properties="5.0" jmeter="5.6.3"><hashTree>
  <TestPlan guiclass="TestPlanGui" testclass="TestPlan" testname="测试计划"/><hashTree>
    <ThreadGroup guiclass="ThreadGroupGui" testclass="ThreadGroup" testname="线程组">
      <intProp name="ThreadGroup.num_threads">5</intProp>
      <elementProp name="ThreadGroup.main_controller" elementType="LoopController">
        <stringProp name="LoopController.loops">1</stringProp>
      </elementProp>
    </ThreadGroup><hashTree>
      <ConfigTestElement guiclass="HttpDefaultsGui" testclass="ConfigTestElement" testname="默认值">
        <stringProp name="HTTPSampler.domain">127.0.0.1</stringProp>
        <stringProp name="HTTPSampler.protocol">http</stringProp>
        <stringProp name="HTTPSampler.port">{self.port}</stringProp>
      </ConfigTestElement><hashTree/>
      {shared}
      {requests}
    </hashTree>
  </hashTree>
</hashTree></jmeterTestPlan>""", encoding="utf-8")

    def options(self, *selected, **changes):
        ids = list(selected) or ["T01"]
        return {"selected": ids, "repeatable": ids, "origin": f"http://127.0.0.1:{self.port}",
                "start": 50, "end": 450, "output": str(self.root / "runs"), **changes}

    def test_offline_intents_show_enabled_targets_in_tree_order_without_requests(self):
        self.script(sampler("POST") + sampler(enabled=False) + sampler())
        inspected = preflight.prepare(self.source, intent="inspect")
        self.assertEqual(inspected["status"], "checked")
        targets = inspected["inspection"]["targets"]
        self.assertEqual([(t["id"], t["method"], t["name"]) for t in targets],
                         [("T01", "POST", "事项查询"), ("T02", "GET", "事项查询")])
        self.assertNotEqual(targets[0]["position"], targets[1]["position"])
        self.assertNotIn("missing", inspected)
        pending = preflight.prepare(self.source, intent="plan")
        self.assertEqual(pending["inspection"], inspected["inspection"])
        self.assertEqual(set(pending["missing"]), {"origin", "selected", "repeatable", "start", "end"})
        self.assertEqual(preflight.prepare(intent="write")["status"], "write")
        self.assertIn("JMX", preflight.prepare(self.root / "缺少.jmx")["message"])

    def test_redacts_private_labels_and_rejects_broken_trees_before_a_partial_inventory(self):
        self.script(sampler(label="事项查询 private-fixture") + sampler(label="分类查询"))
        result = preflight.inspect_jmx(self.source)
        self.assertEqual(result["sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        public = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("private-fixture", public)
        self.assertNotIn(str(self.root), public)
        self.assertNotIn("127.0.0.1", public)
        self.assertEqual(result["targets"][1]["name"], "分类查询")
        for bad in ("<jmeterTestPlan><hashTree><TestPlan/></hashTree></jmeterTestPlan>",
                    "<other><hashTree/></other>", "<xml>", "<!DOCTYPE bad><bad/>"):
            self.source.write_text(bad, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "JMX"):
                preflight.inspect_jmx(self.source)

    def test_effective_assertions_and_scope_are_visible_without_exposing_header_values(self):
        self.script(sampler(assertions="") + sampler())
        inspected = preflight.inspect_jmx(self.source)
        a, b = inspected["targets"]
        self.assertFalse(a["eligible"])
        self.assertTrue(b["eligible"])
        self.assertEqual({d["kind"] for d in b["dependencies"]},
                         {"HeaderManager", "ConfigTestElement", "JSONPathAssertion"})
        issue, = inspected["issues"]
        self.assertEqual((issue["scope"], issue["targets"], issue["position"]),
                         ("target", ["T01"], a["position"]))
        self.assertIn("业务断言", issue["reason"])
        self.assertIn("重检", issue["action"])
        self.script(sampler(assertions="") + sampler(assertions=""), shared=ASSERTION)
        self.assertTrue(all(t["eligible"] for t in preflight.inspect_jmx(self.source)["targets"]))
        self.script(sampler(assertions=ASSERTION.replace("JSONPathAssertion guiclass=",
                                                         'JSONPathAssertion enabled="false" guiclass=')))
        self.assertFalse(preflight.inspect_jmx(self.source)["targets"][0]["eligible"])
        doubtful = ASSERTION.replace('name="JSONVALIDATION">true', 'name="JSONVALIDATION">false')
        self.script(sampler(assertions=doubtful))
        warning, = preflight.inspect_jmx(self.source)["issues"]
        self.assertEqual(warning["scope"], "review")
        self.assertIn("核实", warning["action"])

    def test_csv_disabled_missing_referenced_and_shared_are_distinguished(self):
        both = sampler() + sampler("POST")
        self.script(both, csv_data(enabled=False))
        self.assertEqual(preflight.inspect_jmx(self.source)["issues"], [])
        uses_item = sampler().replace("private-fixture", "${item}") + sampler("POST")
        self.script(uses_item, csv_data(enabled=False))
        issue, = preflight.inspect_jmx(self.source)["issues"]
        self.assertEqual((issue["scope"], issue["targets"]), ("target", ["T01"]))
        self.assertIn("变量", issue["reason"])
        self.script(uses_item, csv_data())
        issue, = preflight.inspect_jmx(self.source)["issues"]
        self.assertEqual((issue["scope"], issue["targets"]), ("batch", ["T01", "T02"]))
        self.assertIn("CSV", issue["reason"])
        (self.root / "input.csv").write_text("item\n42\n", encoding="utf-8")
        self.script(uses_item, csv_data(names=""))
        result = preflight.inspect_jmx(self.source)
        self.assertEqual(result["issues"], [])
        self.assertIn("CSVDataSet", {d["kind"] for d in result["targets"][0]["dependencies"]})
        self.script(uses_item, csv_data(names="other"))
        self.assertEqual(preflight.inspect_jmx(self.source)["issues"][0]["targets"], ["T01"])

    def test_csv_validates_each_record_with_the_selected_quoting_and_header_mode(self):
        request = sampler().replace("private-fixture", "${b}")
        csv = self.root / "input.csv"
        source = csv_data(names="")
        quoted = source.replace("</CSVDataSet>", '<boolProp name="quotedData">true</boolProp></CSVDataSet>')
        explicit = csv_data(names="a, b").replace(
            "</CSVDataSet>", '<boolProp name="ignoreFirstLine">true</boolProp></CSVDataSet>')
        for config, text in (
                (source, "a,b\n42\n"),
                (source, "a,b\n1,2\nprivate-fixture\n"),
                (source, 'a,b\n"quoted,field",extra\n'),
                (explicit, "metadata\n42\n"),
                (quoted, 'a,b\n"only,one"\n'),
                (quoted, 'a,b\n1,"private-fixture\n')):
            with self.subTest(text=text):
                csv.write_text(text, encoding="utf-8")
                self.script(request, config)
                check = preflight.inspect_jmx(self.source)
                self.assertFalse(check["targets"][0]["eligible"])
                self.assertNotIn("private-fixture", str(check))
                with self.assertRaisesRegex(ValueError, "CSV"):
                    preflight.make_plan(self.source, self.options())
        for config, text in (
                (source, 'a,b\n"two,fields"\n'),
                (explicit, "metadata\n1,private-fixture\n"),
                (quoted, 'a,b\n"multi\nline","quoted,field"\n3,4\n')):
            with self.subTest(text=text):
                csv.write_text(text, encoding="utf-8")
                self.script(request, config)
                plan = preflight.make_plan(self.source, self.options())
                self.assertNotIn("private-fixture", str(plan))

    def test_csv_in_a_sibling_controller_is_a_thread_dependency_even_without_samplers(self):
        sibling = ('<GenericController guiclass="LogicControllerGui" testclass="GenericController"/>'
                   '<hashTree>' + csv_data() + '</hashTree>')
        self.script(sampler() + sibling)
        with self.assertRaisesRegex(ValueError, "CSV"):
            preflight.make_plan(self.source, self.options())
        issue, = preflight.inspect_jmx(self.source)["issues"]
        self.assertEqual((issue["position"], issue["targets"]), ("/1/1/3/1", ["T01"]))
        for inactive in (sibling.replace('<GenericController ', '<GenericController enabled="false" '),
                         sibling.replace(csv_data(), csv_data(enabled=False))):
            self.script(sampler() + inactive)
            self.assertEqual(preflight.make_plan(self.source, self.options())["files"], {})
        self.script(sampler() + sibling.replace(csv_data(), csv_data() + sampler("POST")))
        issue, = preflight.inspect_jmx(self.source)["issues"]
        self.assertEqual((issue["scope"], issue["targets"]), ("batch", ["T01", "T02"]))
        data = self.root / "input.csv"
        data.write_text("first\n", encoding="utf-8")
        plan = preflight.make_plan(self.source, self.options())
        self.assertIn({"kind": "CSVDataSet", "position": "/1/1/3/1"}, plan["targets"][0]["dependencies"])
        self.assertEqual(plan["files"], {"/1/1/3/1": hashlib.sha256(data.read_bytes()).hexdigest()})
        dest = self.root / "batch" / "plan.jmx"
        preflight.write_copy(self.source, "T01", dest, threads=50, duration=180, ramp=10, plan=plan)
        csv_path = ET.parse(dest).findtext(".//CSVDataSet/*[@name='filename']")
        self.assertEqual((dest.parent / csv_path).read_bytes(), data.read_bytes())

    def test_csv_in_a_later_controller_cannot_supply_the_current_request_variable(self):
        (self.root / "input.csv").write_text("first\n", encoding="utf-8")
        request = sampler().replace("private-fixture", "${item}")
        later = ('<GenericController guiclass="LogicControllerGui" testclass="GenericController"/>'
                 '<hashTree>' + csv_data() + '</hashTree>')
        self.script(request + later)
        with self.assertRaisesRegex(ValueError, "变量"):
            preflight.make_plan(self.source, self.options())
        self.script(request, csv_data())
        preflight.make_plan(self.source, self.options())

    def test_csv_in_other_thread_groups_does_not_block_or_bind_the_selected_plan(self):
        self.script(sampler())
        document = ET.parse(self.source)
        groups = document.find("./hashTree/hashTree")
        self.script(sampler() + sampler("POST"), csv_data())
        groups.extend(ET.parse(self.source).find("./hashTree/hashTree"))
        document.write(self.source, encoding="utf-8")
        scan = preflight.inspect_jmx(self.source)
        self.assertEqual([t["eligible"] for t in scan["targets"]], [True, False, False])
        self.assertEqual(scan["issues"][0]["targets"], ["T02", "T03"])
        plan = preflight.make_plan(self.source, self.options())
        with self.assertRaisesRegex(ValueError, "CSV"):
            preflight.make_plan(self.source, self.options("T02"))
        (self.root / "input.csv").write_text("other\n", encoding="utf-8")
        self.assertEqual(preflight.make_plan(self.source, self.options()), plan)
        dest = self.root / "selected.jmx"
        preflight.write_copy(self.source, "T01", dest, threads=50, duration=180, ramp=10, plan=plan)
        self.assertEqual(ET.parse(dest).findtext(".//CSVDataSet/*[@name='filename']"), "input.csv")

    def test_unrecognized_csv_placement_pauses_the_batch_even_if_the_file_exists(self):
        (self.root / "input.csv").write_text("one\n", encoding="utf-8")
        misplaced = HEADERS.replace("<hashTree/>", "<hashTree>" + csv_data() + "</hashTree>")
        self.script(sampler() + sampler("POST"), misplaced)
        with self.assertRaisesRegex(ValueError, "CSV.*范围"):
            preflight.make_plan(self.source, self.options())
        issue, = preflight.inspect_jmx(self.source)["issues"]
        self.assertEqual((issue["scope"], issue["position"], issue["targets"]),
                         ("batch", "/1/1/2/1", ["T01", "T02"]))

    def test_review_proposes_a_bounded_ladder_and_distinct_count_and_time_limits(self):
        self.script(sampler() + sampler("POST"))
        options = self.options("T01", "T02")
        review = preflight.prepare(self.source, options, intent="plan")
        self.assertEqual(review["status"], "review")
        plan = review["plan"]
        self.assertEqual((plan["step"], plan["tiers"]), (100, [50, 150, 250, 350, 450]))
        self.assertEqual((plan["duration"], plan["ramp"]), (180, 10))
        self.assertEqual(plan["limits"], {"coarse": 5, "fine": 3, "repeat": 2,
                         "target_runs": 10, "batch_runs": 20, "target_seconds": 2160, "batch_seconds": 4320})
        self.assertEqual(plan["overhead"], {"trial": 30, "prepare": 10, "wait": 5, "report": 15})
        self.assertEqual(plan["estimate"]["trial_runs"], 2)
        self.assertEqual(plan["estimate"]["formal_seconds"], 3600)
        self.assertEqual(plan["estimate"]["batch_seconds"], 4320)
        self.assertEqual(plan["protection"], {"interval": 10, "error_pct": 10, "consecutive": 2, "silence": 120})
        self.assertEqual(plan["repeatable"], ["T01", "T02"])
        self.assertEqual(plan["output"], options["output"])
        self.assertEqual(plan["targets"][1]["thresholds"],
                         {"p95_ms": "2500", "error_pct": "0.5", "min_samples": None})
        self.assertEqual(preflight.make_plan(self.source, self.options(end=155))["tiers"], [50, 100, 150, 155])
        self.assertFalse(Path(plan["output"]).exists())

    def test_quotas_preserve_endpoints_and_reserve_one_recheck_on_both_levels(self):
        self.script(sampler() + sampler("POST"))
        options = self.options("T01", "T02", start=1, end=6, step=1, duration=4, ramp=0,
                               limits={"coarse": 3, "fine": 1, "repeat": 1},
                               overhead={"trial": 5, "prepare": 1, "wait": 0, "report": 2})
        plan = preflight.make_plan(self.source, options)
        self.assertEqual(plan["tiers"], [1, 4, 6])
        self.assertEqual((plan["limits"]["target_runs"], plan["limits"]["batch_runs"]), (5, 10))
        self.assertEqual((plan["limits"]["target_seconds"], plan["limits"]["batch_seconds"]), (43, 86))
        for change in ({"repeat": 0}, {"target_runs": 1}, {"target_seconds": 21},
                       {"batch_runs": 3}, {"batch_seconds": 43}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "复验"):
                preflight.make_plan(self.source, {**options, "limits": {**options["limits"], **change}})
        for invalid in ({"step": 0}, {"end": False}, {"duration": 2, "ramp": 2},
                        {"start": 7}, {"limits": {"coarse": 1}}, {"limits": {"fine": -1}},
                        {"overhead": {"wait": -1}}, {"limits": {"batch_secons": 10}}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                preflight.make_plan(self.source, {**options, **invalid})
        short = {**options, "limits": {**options["limits"], "batch_seconds": 60}}
        self.assertIn("预算", "".join(preflight.make_plan(self.source, short)["warnings"]))
        self.assertEqual(preflight.make_plan(self.source, self.options(start=4, end=4))["tiers"], [4])

    def test_an_explicit_origin_and_per_request_repeat_permissions_are_mandatory(self):
        self.script(sampler() + sampler("POST"))
        invalid = ({"origin": "http://localhost"}, {"origin": "http://bad@127.0.0.1"},
                   {"origin": f"http://127.0.0.1:{self.port}/local"}, {"repeatable": []},
                   {"selected": ["T01", "T02"], "repeatable": ["T01"]},
                   {"selected": "T01"}, {"selected": ["T01", "T01"]},
                   {"selected": [], "repeatable": []}, {"unknown": True})
        for change in invalid:
            with self.subTest(keys=list(change)), self.assertRaises(ValueError):
                preflight.make_plan(self.source, self.options(**change))
        self.script(sampler(assertions="") + sampler())
        self.assertEqual(preflight.prepare(self.source, self.options(), intent="plan")["status"], "blocked")
        self.assertEqual(preflight.make_plan(self.source, self.options("T02"))["targets"][0]["id"], "T02")
        absolute = sampler().replace("/local", "https://different.invalid/local")
        self.script(absolute + sampler())
        with self.assertRaisesRegex(ValueError, "环境"):
            preflight.make_plan(self.source, self.options())
        self.script(sampler(extra='<stringProp name="HTTPSampler.port">123</stringProp>'))
        plan = preflight.make_plan(self.source, self.options(origin="http://127.0.0.1:123"))
        self.assertEqual(plan["origin"], "http://127.0.0.1:123")
        self.script(sampler(extra='<stringProp name="HTTPSampler.protocol">file</stringProp>'))
        self.assertFalse(preflight.inspect_jmx(self.source)["targets"][0]["eligible"])

    def test_conflicting_defaults_never_approve_either_port_unless_sampler_pins_it(self):
        other = 8081 if self.port != 8081 else 8082
        override = f'<stringProp name="HTTPSampler.port">{self.port}</stringProp>'
        self.script(sampler() + sampler(extra=override), http_defaults("port", other))
        for port in (self.port, other):
            with self.subTest(port=port), self.assertRaisesRegex(ValueError, "默认值"):
                preflight.make_plan(self.source, self.options(origin=f"http://127.0.0.1:{port}"))
        self.assertEqual([t["eligible"] for t in preflight.inspect_jmx(self.source)["targets"]], [False, True])
        preflight.make_plan(self.source, self.options("T02"))
        for harmless in (http_defaults("port", self.port), http_defaults("port", other, enabled=False)):
            self.script(sampler(), harmless)
            preflight.make_plan(self.source, self.options())

    def test_routing_defaults_cannot_hide_conflicts_or_enable_dynamic_redirects(self):
        req = sampler().replace('<boolProp name="HTTPSampler.follow_redirects">true</boolProp>', '')
        for field, first, second in (("follow_redirects", "true", "false"),
                                     ("auto_redirects", "true", "false"),
                                     ("proxyPort", "8888", "8889"),
                                     ("proxyScheme", "http", "https"),
                                     ("proxyHost", "localhost", "127.0.0.1")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "冲突"):
                self.script(req, http_defaults(field, first) + http_defaults(field, second))
                preflight.make_plan(self.source, self.options())
        self.script(sampler(), http_defaults("follow_redirects", "true") + http_defaults("follow_redirects", "false"))
        preflight.make_plan(self.source, self.options())
        (self.root / "input.csv").write_text("true\n", encoding="utf-8")
        self.script(req, csv_data() + http_defaults("follow_redirects", "${item}"))
        with self.assertRaisesRegex(ValueError, "重定向"):
            preflight.make_plan(self.source, self.options())

    def test_only_sampler_overrides_can_hide_an_unresolved_default_variable(self):
        timeout = '<stringProp name="HTTPSampler.connect_timeout">500</stringProp>'
        defaults = http_defaults("connect_timeout", "${missing}") + http_defaults("connect_timeout", 500)
        self.script(sampler() + sampler(extra=timeout), defaults)
        with self.assertRaisesRegex(ValueError, "变量"):
            preflight.make_plan(self.source, self.options())
        preflight.make_plan(self.source, self.options("T02"))

    def test_approval_digest_binds_inputs_effective_criteria_and_csv_content(self):
        self.script(sampler() + sampler("POST"), csv_data())
        data = self.root / "input.csv"
        data.write_text("one\n", encoding="utf-8")
        options = self.options("T01", "T02", thresholds={"min_samples": 4, "p95_ms": 900},
                               overrides={"T02": {"error_pct": "0.50001"}})
        plan = preflight.make_plan(self.source, options)
        self.assertEqual(plan["targets"][0]["thresholds"],
                         {"min_samples": 4, "p95_ms": "900", "error_pct": "0.5"})
        self.assertEqual(plan["targets"][1]["thresholds"]["error_pct"], "0.50001")
        self.assertEqual(json.loads(json.dumps(plan)), preflight.make_plan(self.source, options))
        for change in ({"thresholds": {"error_pct": -1}}, {"thresholds": {"error_pct": "NaN"}},
                       {"thresholds": {"min_samples": 0}}, {"overrides": {"T03": {}}},
                       {"output": "//other.invalid/folder"}):
            with self.subTest(keys=list(change)), self.assertRaises(ValueError):
                preflight.make_plan(self.source, {**options, **change})
        options["thresholds"]["min_samples"] = 2
        self.assertEqual(plan["options"]["thresholds"]["min_samples"], 4)
        changed = preflight.make_plan(self.source, options)
        self.assertNotEqual(plan["digest"], changed["digest"])
        data.write_text("two\n", encoding="utf-8")
        new_data = preflight.make_plan(self.source, options)
        self.assertNotEqual(new_data["digest"], changed["digest"])
        self.script(sampler(label="列表查询") + sampler("POST"), csv_data())
        self.assertNotEqual(preflight.make_plan(self.source, options)["digest"], new_data["digest"])
        options.pop("output")
        root = Path(preflight.make_plan(self.source, options)["output"])
        self.assertTrue(root.is_absolute() and root.parts[-2:] == ("jmeter", "runner"))

    def test_gui_copy_changes_one_loop_to_a_scheduled_load_and_keeps_business_data(self):
        raw = ('<boolProp name="HTTPSampler.postBodyRaw">true</boolProp>'
               '<elementProp name="HTTPsampler.Arguments" elementType="Arguments">'
               '<collectionProp name="Arguments.arguments"><elementProp name="" elementType="HTTPArgument">'
               '<stringProp name="Argument.value">{"id":"${item}"}</stringProp>'
               '</elementProp></collectionProp></elementProp>')
        nested = ('<GenericController testclass="GenericController" guiclass="LogicControllerGui" testname="订单"/>'
                  '<hashTree>' + sampler("POST", label="订单查询", extra=raw) + '</hashTree>')
        self.script(sampler() + nested + sampler(enabled=False), csv_data())
        data = self.root / "input.csv"
        data.write_text("123\n", encoding="utf-8")
        original = self.source.read_bytes()
        plan = preflight.make_plan(self.source, self.options("T02"))
        dest = self.root / "batch" / "stage" / "plan.jmx"
        label = preflight.write_copy(self.source, "T02", dest, threads=125, duration=180, ramp=10, plan=plan)
        self.assertEqual(label, "订单查询")
        copied = ET.parse(dest)
        self.assertEqual(copied.find(".//GenericController").get("testname"), "订单")
        samplers = copied.findall(".//HTTPSamplerProxy")
        self.assertEqual([s.get("enabled", "true") for s in samplers], ["false", "true", "false"])
        self.assertEqual(samplers[1].findtext(".//*[@name='Argument.value']"), '{"id":"${item}"}')
        self.assertEqual(copied.findtext(".//*[@name='Header.value']"), "private-fixture")
        self.assertEqual(copied.findtext(".//*[@name='EXPECTED_VALUE']"), "true")
        self.assertEqual((dest.parent / copied.findtext(".//CSVDataSet/*[@name='filename']")).read_bytes(),
                         data.read_bytes())
        for field, value in {"num_threads": "125", "ramp_time": "10", "scheduler": "true",
                             "duration": "180", "delay": "0"}.items():
            self.assertEqual(copied.findtext(f".//*[@name='ThreadGroup.{field}']"), value)
        self.assertEqual(copied.findtext(".//*[@name='LoopController.loops']"), "-1")
        trial = dest.with_name("trial.jmx")
        preflight.write_copy(self.source, "T02", trial, threads=1, duration=180, ramp=10, trial=True, plan=plan)
        trial_tree = ET.parse(trial)
        self.assertEqual(trial_tree.findtext(".//*[@name='LoopController.loops']"), "1")
        self.assertEqual(trial_tree.findtext(".//*[@name='ThreadGroup.num_threads']"), "1")
        self.assertEqual(trial_tree.findtext(".//*[@name='ThreadGroup.scheduler']"), "false")
        self.assertEqual(self.source.read_bytes(), original)

    def test_no_copy_can_overwrite_evidence_or_use_an_out_of_scope_or_stale_plan(self):
        self.script(sampler() + sampler("POST"), csv_data())
        data = self.root / "input.csv"
        data.write_text("123\n", encoding="utf-8")
        plan = preflight.make_plan(self.source, self.options("T02"))
        params = {"threads": 125, "duration": 180, "ramp": 10, "plan": plan}
        dest = self.root / "fresh.jmx"
        for change in ({"threads": 451}, {"threads": 49}, {"threads": True},
                       {"duration": 190}, {"ramp": 9}, {"plan": {**plan, "tiers": [1, 500]}}):
            with self.subTest(change=list(change)), self.assertRaises(ValueError):
                preflight.write_copy(self.source, "T02", dest, **{**params, **change})
        with self.assertRaises(ValueError):
            preflight.write_copy(self.source, "T01", dest, **params)
        with self.assertRaises(ValueError):
            preflight.write_copy(self.source, "T03", dest, **params)
        with self.assertRaises(ValueError):
            preflight.write_copy(self.source, "T02", self.source, **params)
        self.assertFalse(dest.exists())
        data.write_text("987\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重新确认"):
            preflight.write_copy(self.source, "T02", dest, **params)
        self.assertFalse(dest.exists())
        self.script(sampler(assertions=""))
        with self.assertRaisesRegex(ValueError, "业务断言"):
            preflight.write_copy(self.source, "T01", dest, threads=1, duration=10, ramp=1)

    def test_unknown_components_and_active_file_writers_hold_the_batch_but_keep_diagnostics(self):
        for shared in (
            '<UnknownProcessor testname="private-fixture"/><hashTree/>',
            '<ResultCollector><stringProp name="filename">output.csv</stringProp></ResultCollector><hashTree/>',
            '<HeaderManager testclass="UnknownProcessor"/><hashTree/>',
            '<HeaderManager><objProp><value class="Other"/></objProp></HeaderManager><hashTree/>',
            '<Arguments><elementProp name="a" elementType="Other"/></Arguments><hashTree/>',
            '<HeaderManager><stringProp name="TestElement.enabled">false</stringProp></HeaderManager><hashTree/>',
            '<ResultCollector reference="earlier"/><hashTree/>',
        ):
            with self.subTest(shared=shared):
                self.script(sampler() + sampler("POST"), shared)
                inspection = preflight.inspect_jmx(self.source)
                self.assertEqual(len(inspection["targets"]), 2)
                self.assertIn("batch", {i["scope"] for i in inspection["issues"]})
                self.assertNotIn("private-fixture", json.dumps(inspection))
                with self.assertRaises(ValueError):
                    preflight.make_plan(self.source, self.options())
        collector = ('<ResultCollector testclass="ResultCollector" guiclass="SummaryReport">'
                     '<objProp><name>saveConfig</name><value class="SampleSaveConfiguration">'
                     '<time>true</time><assertionsResultsToSave>0</assertionsResultsToSave>'
                     '</value></objProp><stringProp name="filename"/></ResultCollector><hashTree/>')
        self.script(sampler(), collector)
        self.assertTrue(preflight.inspect_jmx(self.source)["targets"][0]["eligible"])

    def test_no_ambiguous_requests_or_dynamic_execution_reach_a_plan(self):
        for name, value in (
            ("HTTPSampler.auto_redirects", "true"), ("HTTPSampler.image_parser", "true"),
            ("HTTPSampler.proxyHost", "different.invalid"), ("HTTPSampler.FILE_NAME", "local.txt"),
            ("HTTPSampler.implementation", "Custom"), ("HTTPSampler.path", "https://other.invalid"),
            ("TestPlan.comments", "${__time()}"),
        ):
            with self.subTest(name=name):
                self.script(sampler(extra=f'<stringProp name="{name}">{value}</stringProp>'))
                with self.assertRaises(ValueError):
                    preflight.make_plan(self.source, self.options())
        self.script(sampler().replace("X-Example", "Host") + sampler("POST"))
        self.assertFalse(preflight.inspect_jmx(self.source)["targets"][0]["eligible"])
        self.assertTrue(preflight.inspect_jmx(self.source)["targets"][1]["eligible"])
        self.script(sampler("private-fixture"))
        scanned = preflight.inspect_jmx(self.source)
        self.assertNotIn("private-fixture", json.dumps(scanned))
        self.assertFalse(scanned["targets"][0]["eligible"])
        self.script(sampler(label="Total"))
        self.assertFalse(preflight.inspect_jmx(self.source)["targets"][0]["eligible"])

    def test_resolves_plan_variables_and_ignores_shadowed_request_defaults(self):
        constants = ('<Arguments guiclass="ArgumentsPanel" testclass="Arguments" testname="来源">'
                     '<collectionProp name="Arguments.arguments"><elementProp name="kind" elementType="Argument">'
                     '<stringProp name="Argument.name">kind</stringProp>'
                     '<stringProp name="Argument.value">local</stringProp>'
                     '</elementProp></collectionProp></Arguments><hashTree/>')
        request = sampler().replace("private-fixture", "${kind}")
        self.script(request, constants)
        plan = preflight.make_plan(self.source, self.options())
        self.assertIn("Arguments", {d["kind"] for d in plan["targets"][0]["dependencies"]})
        self.script(request, constants.replace("<Arguments ", '<Arguments enabled="false" '))
        self.assertFalse(preflight.inspect_jmx(self.source)["targets"][0]["eligible"])
        domain = '<stringProp name="HTTPSampler.domain">127.0.0.1</stringProp>'
        self.script(sampler(extra=domain))
        self.source.write_text(self.source.read_text(encoding="utf-8").replace(domain,
            '<stringProp name="HTTPSampler.domain">${unused}</stringProp>', 1), encoding="utf-8")
        self.assertTrue(preflight.inspect_jmx(self.source)["targets"][0]["eligible"])

    def test_one_enabled_group_and_a_real_business_check_are_required(self):
        self.script(sampler(enabled=False) * 6 + sampler() + sampler("POST"), csv_data(enabled=False))
        valid = preflight.inspect_jmx(self.source)
        self.assertEqual(valid["disabled"], {"http": 6, "csv": 1})
        self.assertEqual(valid["groups"], [{"position": "/1/1", "threads": 5, "loops": 1}])
        source = self.source.read_text(encoding="utf-8")
        self.source.write_text(source.replace("<ThreadGroup ", '<ThreadGroup enabled="false" '), encoding="utf-8")
        result = preflight.inspect_jmx(self.source)
        self.assertEqual(result["targets"], [])
        self.assertIn("启用", result["issues"][0]["reason"])
        self.source.write_text(source.replace("ThreadGroup.main_controller", "no_main"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "循环"):
            preflight.make_plan(self.source, self.options())
        assertion = ('<ResponseAssertion testclass="ResponseAssertion" guiclass="AssertionGui">'
                     '<collectionProp name="Asserion.test_strings"><stringProp name="0">ok</stringProp>'
                     '</collectionProp><stringProp name="Assertion.test_field">Assertion.response_data</stringProp>'
                     '<intProp name="Assertion.test_type">16</intProp></ResponseAssertion><hashTree/>')
        self.script(sampler(assertions=assertion))
        self.assertTrue(preflight.inspect_jmx(self.source)["targets"][0]["eligible"])
        self.script(sampler(assertions=assertion.replace("Assertion.response_data", "Assertion.response_code")))
        self.assertFalse(preflight.inspect_jmx(self.source)["targets"][0]["eligible"])
