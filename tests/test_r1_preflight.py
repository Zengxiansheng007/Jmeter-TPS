"""R1 #2. Exercise the Writer CLI, observable drafts and a loopback receiver."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET


WRITER = Path(__file__).resolve().parents[1] / "skills/tps-writer/scripts/writer.py"
JMETER = shutil.which("jmeter.bat") or shutil.which("jmeter")
if os.environ.get("JMETER_HOME"):
    JMETER = str(Path(os.environ["JMETER_HOME"]) / "bin" / ("jmeter.bat" if os.name == "nt" else "jmeter"))


class Preflight(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.received: list[tuple[str, int]] = []

        class Receiver(BaseHTTPRequestHandler):
            def handle_one_request(handler):
                self.received.append(handler.client_address)
                super().handle_one_request()

        server = HTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.base = f"http://127.0.0.1:{server.server_port}"

    def tearDown(self):
        self.assertEqual(self.received, [], "预检不得登录或发送业务请求")

    def submit(self, text, *options, code=0, launcher=JMETER, stdin=None):
        source = self.root / "batch.md"
        source.write_text(text, encoding="utf8")
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-X",
                "utf8",
                str(WRITER),
                "--requests",
                str(source),
                "--out",
                str(self.root / "runs"),
                "--jmeter",
                launcher or "jmeter.bat",
                *options,
            ],
            input=stdin,
            cwd=self.root,
            capture_output=True,
            encoding="utf8",
            timeout=90,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.console = result.stdout + result.stderr
        self.out = Path(result.stdout.splitlines()[0])
        self.summary = (self.out / "summary.md").read_text(encoding="utf8")
        self.status = (self.out / "preflight.status").read_text(encoding="utf8").strip()
        return json.loads((self.out / "preflight.json").read_text(encoding="utf8"))

    @unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
    def test_equivalent_browser_requests_and_aliases_share_one_editable_draft(self):
        url = self.base + "/v2/a/b?x=1&x=2&flag&k=a%20b"
        data = self.submit(
            f"## 查询清单\ncurl '{url}' \\\n  -H 'X-Business: app'\n"
            f'命令提示符\ncurl ^"{url.replace("&", "^&")}^" ^\n  -H ^"X-Business: app^"\n'
            f'| 标题 | 请求 |\n| --- | --- |\n| 表格标题 | curl.exe "{url}" -H "x-business: app" |\n'
            f"[别名]({url})",
            "--guest-target",
            "T01",
            "--rule",
            "T01=success",
        )
        self.assertEqual(self.status, "pending")
        self.assertEqual(data["expected"], [["T01", "guest"]])
        self.assertEqual(data["targets"][0]["titles"], ["查询清单", "命令提示符", "表格标题", "别名"])
        tree = ET.parse(self.out / "draft.jmx")
        (group,) = tree.findall(".//ThreadGroup")
        self.assertEqual(group.get("enabled"), "false")
        (sampler,) = tree.findall(".//HTTPSamplerProxy")
        self.assertEqual(sampler.get("testname"), "查询清单 [T01]")
        self.assertEqual(sampler.findtext("*[@name='HTTPSampler.path']"), "/v2/a/b?x=1&x=2&flag&k=a%20b")
        self.assertEqual(tree.findtext(".//HeaderManager//*[@name='Header.value']"), "app")
        self.assertIn("整批未执行", self.summary)

    @unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
    def test_distinct_requests_preserve_method_origin_query_headers_encoding_and_body(self):
        url = self.base + "/v1/orders?a=2&a=1"
        raw = r"""JSON 新建
curl 'URL' -H 'Content-Type: application/json' --data-raw '{"n":"雪"}'
JSON 修改
curl 'URL' -H 'Content-Type: application/json' --data-raw '{"n":"风"}'
仅方法不同
curl -X PUT 'URL' -H 'Content-Type: application/json' --data-raw '{"n":"雪"}'
仅业务头不同
curl 'URL' -H 'Content-Type: application/json' -H 'X-Action: old' --data-raw '{"n":"雪"}'
表单
curl 'URL' --data 'x=1&x=2+3&k=%2f'
纯文本
curl 'URL' -H 'Content-Type: text/plain; charset=GBK' --data-raw $'中文\r\n尾'
纯文本 UTF
curl 'URL' -H 'Content-Type: text/plain; charset=UTF-8' --data-raw $'中文\r\n尾'
仅查询顺序不同
curl 'REVERSE' -H 'Content-Type: application/json' --data-raw '{"n":"雪"}'
例外地址
curl 'https://example.invalid/v1/orders?a=2&a=1' -H 'Content-Type: application/json' --data-raw '{"n":"雪"}'
"""
        data = self.submit(
            raw.replace("URL", url).replace("REVERSE", self.base + "/v1/orders?a=1&a=2"),
            *[
                s
                for i in range(1, 10)
                for s in ("--guest-target", f"T{i:02d}", "--rule", f"T{i:02d}=success")
            ],
        )
        self.assertEqual([t["id"] for t in data["targets"]], [f"T{i:02d}" for i in range(1, 10)])
        tree = ET.parse(self.out / "draft.jmx")
        defaults = tree.find(".//ConfigTestElement")
        samplers = tree.findall(".//HTTPSamplerProxy")

        def values(node, *fields):
            return tuple(node.findtext(f"*[@name='HTTPSampler.{k}']") for k in fields)

        address = ("protocol", "domain", "port")
        self.assertEqual(values(defaults, *address), ("http", "127.0.0.1", self.base.split(":")[-1]))
        self.assertEqual(values(samplers[0], *address), ("", "", ""))
        self.assertEqual(values(samplers[-1], *address), ("https", "example.invalid", "443"))
        self.assertEqual(values(samplers[2], "method", "path"), ("PUT", "/v1/orders?a=2&a=1"))
        self.assertEqual(values(samplers[7], "path"), ("/v1/orders?a=1&a=2",))
        self.assertEqual(
            [s.findtext(".//*[@name='Argument.value']") for s in samplers[:7]],
            [
                '{"n":"雪"}',
                '{"n":"风"}',
                '{"n":"雪"}',
                '{"n":"雪"}',
                "x=1&x=2+3&k=%2f",
                "中文\r\n尾",
                "中文\r\n尾",
            ],
        )
        self.assertEqual(values(samplers[5], "contentEncoding"), ("GBK",))
        self.assertEqual(values(samplers[6], "contentEncoding"), ("UTF-8",))

    def test_one_blocked_checklist_retains_partial_draft_and_no_credentials(self):
        data = self.submit(
            f"读取信息\ncurl '{self.base}/info?ctoken=LOCAL_QUERY' -b 'sid=LOCAL_ONLY'\n"
            f"需登录\ncurl '{self.base}/info?ctoken=LOCAL_QUERY' -X DELETE\n"
            f"[无法消歧]({self.base}/info?ctoken=LOCAL_QUERY)\n"
            f"上传\ncurl '{self.base}/upload' -F 'doc=@example.txt'\n"
            f"动态内容\ncurl '{self.base}/bad' --data-raw '$(echo attempt > executed.txt)'\n",
            "--login-target",
            "T02",
            "--rule",
            "T02=success",
            launcher="missing-jmeter.bat",
            code=2,
        )
        self.assertFalse((self.root / "executed.txt").exists())
        self.assertEqual(self.status, "blocked")
        self.assertFalse(data["authorized"])
        self.assertEqual(len(ET.parse(self.out / "draft.jmx").findall(".//HTTPSamplerProxy")), 2)
        for hint in (
            "T01",
            "读取信息",
            "身份",
            "判据",
            "T02",
            "账号",
            "第 5 行：链接需对应唯一完整 cURL",
            "第 7 行：上传",
            "第 9 行：需要静态文本",
            "Java",
            "JMeter",
            "整批未执行",
            "暂不可交接",
        ):
            self.assertIn(hint, self.summary)
        for file in self.out.iterdir():
            if file.is_file():
                self.assertNotIn(b"LOCAL_", file.read_bytes())

    @unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
    def test_official_ratings_cannot_use_generic_identity_and_quotes_require_guest_rule(self):
        # These public URLs are only ever parsed offline. No authorization or execution.
        data = self.submit(
            "评分\ncurl 'https://quickpizza.grafana.com/api/ratings'\n"
            "语录\ncurl 'https://QuickPizza.Grafana.com:443/api/quotes'\n",
            "--login-target",
            "T01",
            "--rule",
            "T01=ratings",
            "--login-target",
            "T02",
            "--rule",
            "T02=success",
            "--accounts-stdin",
            stdin="cookie\nsid=SYNTHETIC_ROW\n",
            code=2,
        )
        self.assertFalse(data["authorized"])
        self.assertIn("T01", self.summary)
        self.assertIn("--quickpizza", self.summary)
        self.assertIn("两个不同", self.summary)
        self.assertTrue(
            any("T02" in error and "访客" in error and "quotes" in error for error in data["errors"])
        )
        self.assertNotIn("SYNTHETIC_ROW", self.summary)
        self.assertFalse((self.out / "preparation.json").exists())
        self.submit(
            "语录\ncurl 'https://quickpizza.grafana.com/api/quotes'\n",
            "--guest-target",
            "T01",
            "--rule",
            "T01=quotes",
        )
        self.assertEqual(self.status, "pending")

    def check_editor_ports(self, default_port, ports):
        assert JMETER
        home = Path(JMETER).resolve().parents[1]
        classpath = os.pathsep.join(str(home / d / "*") for d in ("bin", "lib", "lib/ext"))
        java = shutil.which("java") or "java"
        if os.environ.get("JAVA_HOME"):
            java = str(Path(os.environ["JAVA_HOME"]) / "bin" / "java")
        gui = subprocess.run(
            [
                java,
                "-Dfile.encoding=UTF-8",
                "-Djava.awt.headless=true",
                "-cp",
                classpath,
                "groovy.ui.GroovyMain",
                Path(__file__).with_name("r1_preflight_gui.groovy"),
                home,
                self.out / "draft.jmx",
                default_port,
                json.dumps(ports),
            ],
            capture_output=True,
            encoding="utf8",
            timeout=60,
            cwd=self.root,
        )
        self.assertEqual(gui.returncode, 0, gui.stderr + gui.stdout)

    @unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
    def test_default_ports_visible_in_editor_only_override_for_exceptions(self):
        for scheme, port, other, alternate in (
            ("https", "443", "http", "80"),
            ("http", "80", "https", "443"),
        ):
            with self.subTest(protocol=scheme):
                self.submit(
                    f"语录\ncurl '{scheme}://127.0.0.1/api/quotes'\n"
                    f"评分\ncurl '{scheme}://127.0.0.1:{port}/api/ratings'\n"
                    f"协议例外\ncurl '{other}://127.0.0.1/other'\n"
                    f"端口例外\ncurl '{scheme}://127.0.0.1:8443/custom'\n",
                    *[
                        v
                        for n in range(1, 5)
                        for v in ("--guest-target", f"T{n:02d}", "--rule", f"T{n:02d}=success")
                    ],
                )
                self.check_editor_ports(port, ["", "", alternate, "8443"])

    @unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
    def test_quickpizza_authorization_covers_preparation_and_all_pairs_without_sending(self):
        text = (
            f"查询披萨语录\ncurl '{self.base}/api/quotes'\n" f"查询我的评分\ncurl '{self.base}/api/ratings'\n"
        )
        pending = self.submit(text, "--quickpizza")
        self.assertEqual(self.status, "pending")
        self.assertFalse(pending["authorized"])
        self.assertTrue(pending["quickpizza"])
        self.check_editor_ports(self.base.split(":")[-1], ["", ""])
        self.assertEqual(pending["expected"], [["T01", "guest"], ["T02", "1"], ["T02", "2"]])
        for hint in (
            "登录准备",
            "两个不同",
            "访客",
            "3 条业务样本",
            "HTTP 200",
            "非空字符串数组",
            "ratings",
            "允许为空",
            "无登录失效",
            self.base,
        ):
            self.assertIn(hint, self.summary)
        approved = self.submit(text, "--quickpizza", "--authorize", pending["scope_sha256"])
        self.assertTrue(approved["authorized"])
        self.assertEqual(self.status, "approved")
        prior = self.out / "preflight.json"
        reused = self.submit(text, "--quickpizza", "--approval", prior)
        self.assertTrue(reused["authorized"])
        self.assertIn("沿用", self.summary)
        self.assertNotEqual(self.out, prior.parent)
        self.assertEqual(json.loads(prior.read_text(encoding="utf8")), approved)
        self.assertFalse((self.out / "result").exists())

    @unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
    def test_approved_scope_is_bound_to_request_rules_accounts_and_replay_risk(self):
        text = f"读取订单\ncurl '{self.base}/order?ctoken=OLD_CAPTURE' -H 'Cookie: sid=OLD_CAPTURE'\n"
        source = self.root / "local.tsv"
        source.write_text("cookie\nsid=LOCAL_ONE\nsid=LOCAL_TWO\n", encoding="utf8")
        base = ("--login-target", "T01", "--accounts", source)
        options = (*base, "--rule", "T01=success")
        pending = self.submit(text, *options)
        self.assertEqual(pending["expected"], [["T01", "1"], ["T01", "2"]])
        approved = self.submit(text, *options, "--authorize", pending["scope_sha256"])
        self.assertTrue(approved["authorized"])
        prior = self.out / "preflight.json"
        self.assertNotIn("OLD_CAPTURE", (self.out / "draft.jmx").read_text(encoding="utf8"))
        self.assertNotIn("LOCAL_", prior.read_text(encoding="utf8"))
        for updated, flags, detail in (
            (
                text + f"新增目标\ncurl '{self.base}/new'\n",
                (*options, "--guest-target", "T02", "--rule", "T02=ratings"),
                "新增",
            ),
            (text, (*base, "--confirmed-code-zero", "T01"), "判据"),
            (text.replace("curl ", "curl -L "), options, "跳转"),
            (text, (*options, "--resend-uncertain"), "重发"),
        ):
            with self.subTest(detail=detail):
                refused = self.submit(updated, *flags, "--approval", prior, code=2)
                self.assertFalse(refused["authorized"])
                self.assertNotEqual(refused["scope_sha256"], pending["scope_sha256"])
                self.assertIn(detail, " ".join(refused["errors"]))
        source.write_text("cookie\nsid=LOCAL_TWO\nsid=LOCAL_ONE\n", encoding="utf8")
        refused = self.submit(text, *options, "--approval", prior, code=2)
        self.assertFalse(refused["authorized"])
        self.assertIn("账号", " ".join(refused["errors"]))

    @unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
    def test_ambiguous_link_text_reports_each_row_and_retains_only_valid_aliases(self):
        url = self.base + "/search?q=a"
        data = self.submit(
            f"查询\ncurl '{url}' \\\n  -H 'X-Source: mobile'\n"
            f"[{self.base}/other]({url})\n"
            f"| 表格别名 | [{self.base}/other]({url}) |\n"
            f"[检索]({url})\n| 同址 | [{url}]({url}) |\n",
            "--guest-target",
            "T01",
            "--rule",
            "T01=success",
            code=2,
        )
        self.assertEqual(self.status, "blocked")
        self.assertEqual(data["targets"][0]["titles"], ["查询", "检索", "同址"])
        for row in (4, 5):
            self.assertIn(f"第 {row} 行：链接文字与实际地址不同", self.summary)
        self.assertEqual(len(ET.parse(self.out / "draft.jmx").findall(".//HTTPSamplerProxy")), 1)

    def test_markdown_wrapped_url_and_unsafe_material_do_not_break_the_draft(self):
        url = self.base + "/api/search?x=1"
        data = self.submit(
            f"检索\ncurl '[{url}]({url})'\n"
            f"| 另一个标题 | [标题链接]({url}) |\n"
            f"无效链接\ncurl '[{url}]({self.base}/other)'\n"
            f"二进制\ncurl '{self.base}/image' -H 'Content-Type: image/png' -d abc\n"
            f"多重方法\ncurl '{self.base}/edit' -X GET -X DELETE\n"
            f"敏感正文\ncurl '{self.base}/update' -d 'password=NEVER_OUTPUT'\n"
            f"[cookie=NEVER_OUTPUT]({url})\n"
            f"隐藏控制符\ncurl '{self.base}/invalid' --data-raw 'a\x02b'\n",
            launcher="missing-jmeter.bat",
            code=2,
        )
        self.assertEqual(data["targets"][0]["titles"], ["检索", "另一个标题", "标题链接"])
        self.assertEqual(len(data["targets"]), 1)
        self.assertEqual(len(ET.parse(self.out / "draft.jmx").findall(".//HTTPSamplerProxy")), 1)
        for row, reason in (
            (5, "链接文字与实际地址不同"),
            (7, "仅支持 JSON"),
            (9, "每条 cURL 需要唯一请求方法"),
            (11, "请先移除正文中的敏感凭据"),
            (14, "需要静态文本"),
        ):
            self.assertIn(f"第 {row} 行：{reason}", self.summary)
        for file in self.out.iterdir():
            if file.is_file():
                self.assertNotIn(b"NEVER_OUTPUT", file.read_bytes())

    @unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
    def test_short_session_values_are_private_but_flags_and_unrelated_words_are_safe(self):
        data = self.submit(
            f"抓包标题V4x7K\ncurl '{self.base}/read' -b 'sid=V4x7K; locale=1'\n"
            f"账号查询\ncurl '{self.base}/order?note=A5%79Z3'\n"
            f"普通正文\ncurl '{self.base}/post' -H 'Cookie: JSESSIONID=q' -d 'note=q'\n"
            f"查询 1\ncurl '{self.base}/query?seq=1'\n",
            *[s for n in range(1, 5) for s in ("--login-target", f"T{n:02d}", "--rule", f"T{n:02d}=success")],
            "--accounts-stdin",
            stdin="cookie\nsid=A5yZ3; locale=1\n",
            code=2,
        )
        self.assertEqual(self.status, "blocked")
        self.assertEqual([t["titles"] for t in data["targets"]], [["查询 1"]])
        self.assertEqual(data["expected"], [["T04", "1"]])
        self.assertIn("/query?seq=1", (self.out / "draft.jmx").read_text(encoding="utf8"))
        for marker in ("V4x7K", "A5yZ3", "A5%79Z3", "note=q"):
            self.assertNotIn(marker, self.console)
            for file in self.out.rglob("*"):
                if file.is_file():
                    self.assertNotIn(marker.encode(), file.read_bytes(), file.name)

    def test_failed_captures_report_the_row_without_repeating_suspect_titles(self):
        data = self.submit(
            f"上传备注K5vM2\ncurl '{self.base}/fail' -b 'sid=K5vM2' -F 'doc=@example.txt'\n"
            f"不支持C8wS5\ncurl '{self.base}/fail' --unknown -H 'Cookie: sid=C8wS5'\n"
            f"引号不全J3qT7\ncurl '{self.base}/bad' -b 'sid=J3qT7\n"
            f"缺少命令N7eT0\n-b 'sid=N7eT0'\n"
            f"正常请求\ncurl '{self.base}/read'\n",
            "--guest-target",
            "T01",
            "--rule",
            "T01=success",
            launcher="missing-jmeter.bat",
            code=2,
        )
        self.assertEqual([t["titles"] for t in data["targets"]], [["正常请求"]])
        self.assertEqual(data["expected"], [["T01", "guest"]])
        self.assertIn("/read", (self.out / "draft.jmx").read_text(encoding="utf8"))
        for marker in ("K5vM2", "C8wS5", "J3qT7", "N7eT0"):
            self.assertNotIn(marker, self.console)
            for file in self.out.rglob("*"):
                if file.is_file():
                    self.assertNotIn(marker.encode(), file.read_bytes(), file.name)
        for row in (2, 4, 6, 8):
            self.assertIn(f"第 {row} 行：", self.summary)

    @unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
    def test_only_user_supplied_titles_are_checked_for_short_session_reuse(self):
        request = f"curl '{self.base}/read' -b 'sid=1'\n"
        options = ("--guest-target", "T01", "--rule", "T01=success")
        data = self.submit(request, *options)
        self.assertEqual(self.status, "pending")
        self.assertEqual(data["targets"][0]["titles"], ["第 1 行"])
        self.assertEqual(data["expected"], [["T01", "guest"]])
        self.assertNotIn("sid=1", (self.out / "draft.jmx").read_text(encoding="utf8"))

        # A user can also supply exactly the generated text as an alias of the same request.
        for alias in (f"第 1 行\n{request}", f"[第 1 行]({self.base}/read)\n"):
            with self.subTest(alias=alias):
                denied = self.submit(request + alias, *options, code=2)
                self.assertEqual(self.status, "blocked")
                self.assertEqual(denied["targets"], [])
                self.assertFalse((self.out / "draft.jmx").exists())

    def test_generated_diagnostic_row_is_safe_but_the_message_is_still_checked(self):
        data = self.submit(
            f"curl '{self.base}/read' -b 'sid=1' -F 'doc=@example.txt'\n"
            f"curl '{self.base}/bad' -b 'sid=JSON' -H 'Content-Type: image/png' -d abc\n",
            launcher="missing-jmeter.bat",
            code=2,
        )
        self.assertEqual(
            data["errors"],
            [
                "第 1 行：上传、二进制或未识别选项，需提供完整静态文本请求",
                "第 2 行：输入含身份材料，请脱敏后重新导入。",
            ],
        )
        self.assertIn(data["errors"][0], self.summary)
        self.assertNotIn("JSON", self.console)
        self.assertFalse((self.out / "draft.jmx").exists())

    def test_incomplete_table_request_stays_on_its_own_row(self):
        data = self.submit(
            "| 查询 | curl.exe |\n"
            f"curl '{self.base}/read'\n"
            "| 标题 | 请求 |\n| --- | --- |\n"
            f"| 有效表格 | curl '{self.base}/other' |\n"
            f"| 别名 | [链接文字]({self.base}/other) |\n"
            "待补标题\n下一项\n"
            f"curl '{self.base}/last'\n",
            *[s for n in ("T01", "T02", "T03") for s in ("--guest-target", n, "--rule", n + "=success")],
            launcher="missing-jmeter.bat",
            code=2,
        )
        self.assertIn("第 1 行：需要完整浏览器 cURL", data["errors"])
        self.assertIn("第 7 行：需要完整 cURL", data["errors"])
        self.assertNotIn("第 0 行", self.console)
        self.assertEqual(
            [t["titles"] for t in data["targets"]],
            [["第 2 行"], ["有效表格", "别名", "链接文字"], ["下一项"]],
        )
        self.assertEqual(len(ET.parse(self.out / "draft.jmx").findall(".//HTTPSamplerProxy")), 3)

    def test_sensitive_keys_and_headers_are_never_echoed(self):
        keys = ("cookie", "authorization", "X-Auth-Token", "session%49d", "credential", "passwd", "sid")
        calls = [f"curl '{self.base}/info?{key}=PRIVATE_MARKER'" for key in keys]
        calls += [
            f"curl '{self.base}/info' -H 'X-Cookie: PRIVATE_MARKER'",
            f"curl '{self.base}/info' -H 'Referer: {self.base}/?session_id=PRIVATE_MARKER'",
            f"公开\ncurl '{self.base}/info?ctoken=PRIVATE_MARKER&safe=1'",
        ]
        data = self.submit("\n".join(calls), launcher="missing-jmeter.bat", code=2)
        self.assertEqual([t["titles"] for t in data["targets"]], [["公开"]])
        self.assertIn("/info?safe=1", (self.out / "draft.jmx").read_text(encoding="utf8"))
        for file in self.out.iterdir():
            if file.is_file():
                self.assertNotIn(b"PRIVATE_MARKER", file.read_bytes())


if __name__ == "__main__":
    unittest.main()
