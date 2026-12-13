"""R1 #5. Run real JMeter against synthetic guest-only loopback responses."""

import csv
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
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


@unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
class LocalAssertions(unittest.TestCase):
    def test_business_rules(self):
        # Rule, HTTP status, body, expected failure detail (None for a pass).
        cases = [
            ("quotes", 200, '{"quotes":[]}', "空数组"),
            ("ratings", 200, '{"ratings":[]}', None),
            ("quotes", 200, '{"quotes":["好吃",""]}', None),
            ("quotes", 200, '{"quotes":["好吃",1]}', "非字符串"),
            ("quotes", 200, '{"quotes":["好吃",null]}', "非字符串"),
            ("quotes", 200, '{"quotes":"PRIVATE_BODY"}', "实测 字符串"),
            ("quotes", 200, '{"success":true}', "缺失"),
            ("quotes", 200, '{"other":{"quotes":["好吃"]}}', "缺失"),
            ("ratings", 200, '{"ratings":[{"score":1}]}', None),
            ("ratings", 200, '{"ratings":{}}', "对象"),
            ("ratings", 200, '{"ratings":null}', "null"),
            ("ratings", 200, '{"success":true}', "缺失"),
            ("ratings", 200, '{"ratings":[]}', None),
            ("ratings", 200, '{"ratings":[]} garbage PRIVATE_BODY', "无效 JSON"),
            ("ratings", 200, '{"ratings":[]}{}', "无效 JSON"),
            ("quotes", 200, '{"quotes":["x"],}', "无效 JSON"),
            ("quotes", 200, "<html>login PRIVATE_BODY</html>", "无效 JSON"),
            ("quotes", 201, '{"quotes":["x"]}', "HTTP 200"),
            ("ratings", 500, '{"ratings":[]}', "HTTP 200"),
            ("ratings", 200, '{"ratings":[],"error":"登录失效 PRIVATE_BODY"}', "登录失效"),
            ("quotes", 200, '{"quotes":["x"],"message":"登入失效"}', "登录失效"),
            ("ratings", 200, r'{"ratings":[],"error":{"message":"\u767b\u5f55\u5931\u6548"}}', "登录失效"),
            ("ratings", 200, '{"ratings":[],"error":"请重新登录"}', "登录失效"),
            ("quotes", 200, '{"quotes":["x"],"messages":["Session expired"]}', "登录失效"),
            ("ratings", 200, '{"ratings":[],"error":"Invalid session PRIVATE_BODY"}', "登录失效"),
            ("ratings", 200, '{"ratings":[],"error":"Session invalid"}', "登录失效"),
            ("quotes", 200, '{"quotes":["x"],"message":"Expired token"}', "登录失效"),
            ("quotes", 200, '{"quotes":["x"],"message":"Token has expired"}', "登录失效"),
            ("ratings", 200, '{"ratings":[],"error":"Invalid score"}', None),
            ("ratings", 200, '{"ratings":[],"message":"评分成功"}', None),
            ("success", 201, '{"success":true}', None),
            ("success", 200, '{"success":1}', "实测 数值"),
            ("success", 200, '{"success":"true"}', "实测 字符串"),
            ("success", 200, '{"nested":{"success":true}}', "缺失"),
            ("code-zero", 200, '{"success":false,"code":0}', None),
            ("success", 200, '{"success":false,"code":0}', "布尔值 false"),
            ("code-zero", 201, '{"code":0.0}', None),
            ("code-zero", 200, '{"code":"0"}', "实测 字符串"),
            ("code-zero", 200, '{"code":false}', "布尔值 false"),
            ("code-zero", 200, '{"code":1e-400}', "非零数值"),
            ("code-zero", 200, '{"code":0,"message":"登录态已过期"}', "登录失效"),
            ("code-zero", 301, '{"code":0}', "HTTP 2xx"),
        ]
        for case in json.loads(Path(__file__).with_name("r1_login_hints.json").read_bytes()):
            body = json.dumps({"ratings": [], "messages": case["messages"]})
            cases.append(("ratings", 200, body, "登录失效" if case["expired"] else None))
        seen = []

        class Receiver(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("Cookie")))
                if not self.path[1:].isdigit():
                    self.send_error(404)
                    return
                _, status, body, _ = cases[int(self.path[1:]) - 1]
                self.send_response(status)
                if status == 301:
                    self.send_header("Location", "/must-not-follow")
                self.send_header("Content-Type", "application/json; charset=UTF-8")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, out = root / "input.md", root / "trial"
            commands, options = [], []
            for n, (rule, _, _, _) in enumerate(cases, 1):
                label = f"T{n:02d}"
                commands.append(f"查询样例 {n}\ncurl 'http://127.0.0.1:{server.server_port}/{n}'")
                options.extend(["--guest-target", label])
                if rule == "code-zero":
                    options.extend(["--confirmed-code-zero", label])
                else:
                    options.extend(["--rule", f"{label}={rule}"])
            source.write_text("\n".join(commands), encoding="utf8")
            preflight = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-X",
                    "utf8",
                    WRITER,
                    "--requests",
                    source,
                    "--out",
                    out,
                    "--jmeter",
                    JMETER,
                    *options,
                ],
                cwd=root,
                capture_output=True,
                timeout=90,
            )
            self.assertEqual(preflight.returncode, 0, preflight.stdout + preflight.stderr)
            self.assertEqual(seen, [])
            # Enable only a disposable copy of this loopback guest fixture.
            tree = ET.parse(out / "draft.jmx")
            group = tree.find(".//ThreadGroup")
            self.assertEqual(group.get("enabled"), "false")
            self.assertEqual(group.findtext(".//*[@name='LoopController.loops']"), "1")
            self.assertEqual(group.findtext(".//*[@name='LoopController.continue_forever']"), "false")
            group.set("enabled", "true")
            test_plan = root / "guest.jmx"
            tree.write(test_plan, encoding="utf-8", xml_declaration=True)
            jar = Path(JMETER).with_name("ApacheJMeter.jar")
            java = Path(os.environ["JAVA_HOME"]) / "bin" / "java" if os.environ.get("JAVA_HOME") else "java"
            run = subprocess.run(
                [
                    java,
                    "-Dfile.encoding=UTF-8",
                    "-jar",
                    jar,
                    "-n",
                    "-t",
                    test_plan,
                    "-l",
                    "sample.jtl",
                    "-j",
                    "private.log",
                ],
                cwd=root,
                capture_output=True,
                timeout=35,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertCountEqual(
                seen,
                [(f"/{n}", None) for n in range(1, len(cases) + 1)],
                run.stdout[-1200:] + run.stderr[-1200:],
            )
            with (root / "sample.jtl").open(encoding="utf-8-sig", newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), len(cases))
            self.assertNotIn("PRIVATE_BODY", (root / "sample.jtl").read_text(encoding="utf8"))
            for n, (rule, status, _, detail) in enumerate(cases, 1):
                with self.subTest(target=n, rule=rule):
                    (row,) = [r for r in rows if r["label"].endswith(f"[T{n:02d}]")]
                    self.assertEqual(row["responseCode"], str(status))
                    self.assertEqual(row["success"], "true" if detail is None else "false", row)
                    if detail:
                        self.assertIn(detail, row["failureMessage"])
                        if status == 200 and detail != "登录失效":
                            self.assertIn(rule.split("-")[0], row["failureMessage"])
                    else:
                        self.assertEqual(row["failureMessage"], "")


if __name__ == "__main__":
    unittest.main()
