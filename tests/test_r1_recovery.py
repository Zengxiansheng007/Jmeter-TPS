"""R1 #7. Observe failed batches, diagnostic runs and recovery at the real CLI."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest


WRITER = Path(__file__).resolve().parents[1] / "skills/tps-writer/scripts/writer.py"
JMETER = shutil.which("jmeter.bat") or shutil.which("jmeter")
if os.environ.get("JMETER_HOME"):
    JMETER = str(Path(os.environ["JMETER_HOME"]) / "bin" / ("jmeter.bat" if os.name == "nt" else "jmeter"))


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


@unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.received = []
        self.delay = threading.Event()
        self.addCleanup(self.delay.set)
        self.response = (200, '{"success":"PRIVATE_RESPONSE"}')

        class Receiver(BaseHTTPRequestHandler):
            def do_GET(handler):
                self.received.append((handler.command, handler.path, handler.headers.get("X-Check")))
                status, body = self.response if handler.path.startswith("/first") else (200, '{"success":true}')
                if status is None:
                    self.delay.wait(30)
                    return
                handler.send_response(status)
                handler.send_header("Content-Type", "application/json")
                handler.end_headers()
                handler.wfile.write(body.encode())

            def log_message(handler, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.cmd = [sys.executable, "-B", "-X", "utf8", WRITER, "--jmeter", JMETER, "--out", self.root]
        self.source = self.root / "batch.txt"
        self.source.write_text(
            f"首项\ncurl '{self.base}/first?t=2&t=1' -H 'X-Check: original'\n"
            f"独立查询\ncurl '{self.base}/next'\n", encoding="utf8",
        )
        self.inputs = [
            "--requests", self.source, "--guest-target", "T01", "--guest-target", "T02",
            "--rule", "T01=success", "--rule", "T02=success",
        ]

    def submit(self, *args, code=0):
        p = subprocess.run([*self.cmd, *args], cwd=self.root, capture_output=True, encoding="utf8", timeout=120)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        self.assertNotIn("PRIVATE_RESPONSE", p.stdout + p.stderr)
        return Path(p.stdout.splitlines()[0])

    def authorize(self):
        preview = self.submit(*self.inputs)
        self.assertFalse(self.received)
        return [*self.inputs, "--authorize", read(preview / "preflight.json")["scope_sha256"], "--execute"]

    def test_failed_target_keeps_independent_result_and_safe_difference(self):
        args = self.authorize()
        for status, response, difference in [
            (503, '{"success":true}', "HTTP 503"),
            (200, '{"success":"PRIVATE_RESPONSE"}', "实测 字符串"),
            (200, '{"success":true,"msg":"登录失效 PRIVATE_RESPONSE"}', "存在登录失效提示"),
        ]:
            with self.subTest(difference):
                self.response = (status, response)
                self.received.clear()
                out = self.submit(*args, code=1)
                self.assertEqual(self.received, [("GET", "/first?t=2&t=1", "original"), ("GET", "/next", None)])
                self.assertIn("/first?t=2&amp;t=1", (out / "plan.jmx").read_text(encoding="utf8"))
                self.assertIn("Running the test!", (out / "result/full.private.log").read_text(encoding="utf8"))
                record = read(out / "result/execution.json")
                self.assertEqual([(s["target"], s["success"]) for s in record["samples"]], [("T01", False), ("T02", True)])
                summary = (out / "summary.md").read_text(encoding="utf8")
                for marker in ("暂不可交接", "T01 · 访客", "布尔值 true", difference, "整批复验"):
                    self.assertIn(marker, summary)
                self.assertNotIn(b"PRIVATE_RESPONSE", (out / "result/full.jtl").read_bytes())

    def test_timeout_is_one_attempt_and_no_silent_replay(self):
        self.response = (None, None)
        args = self.authorize()
        out = self.submit(*args, code=1)
        self.assertEqual([path for _, path, _ in self.received], ["/first?t=2&t=1", "/next"])
        first, second = read(out / "result/execution.json")["samples"]
        self.assertEqual(first["timeout_state"], "server_unknown")
        self.assertFalse(first["success"])
        self.assertTrue(second["success"])
        summary = (out / "summary.md").read_text(encoding="utf8")
        self.assertIn("已尝试 1 次，服务端结果未知", summary)
        self.submit(*self.inputs, "--approval", out / "preflight.json", "--execute", code=2)
        self.assertEqual(len(self.received), 2)
