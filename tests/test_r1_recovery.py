"""R1 #7. Observe failed batches, diagnostic runs and recovery at the real CLI."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import signal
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
        self.waiting = threading.Event()
        self.delay = threading.Event()
        self.addCleanup(self.delay.set)
        self.response = (200, '{"success":"PRIVATE_RESPONSE"}')

        class Receiver(BaseHTTPRequestHandler):
            def do_GET(handler):
                self.received.append((handler.command, handler.path, handler.headers.get("X-Check")))
                status, body = (
                    self.response if handler.path.startswith("/first") else (200, '{"success":true}')
                )
                if status is None:
                    self.waiting.set()
                    self.delay.wait(30)
                    return
                handler.send_response(status)
                handler.send_header("Content-Type", "application/json")
                handler.end_headers()
                handler.wfile.write(body.encode())

            def do_POST(handler):
                handler.rfile.read(int(handler.headers["Content-Length"]))
                handler.do_GET()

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
            f"独立查询\ncurl '{self.base}/next'\n",
            encoding="utf8",
        )
        self.inputs = [
            "--requests",
            self.source,
            "--guest-target",
            "T01",
            "--guest-target",
            "T02",
            "--rule",
            "T01=success",
            "--rule",
            "T02=success",
        ]

    def submit(self, *args, code=0):
        p = subprocess.run(
            [*self.cmd, *args], cwd=self.root, capture_output=True, encoding="utf8", timeout=120
        )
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
                self.assertEqual(
                    self.received, [("GET", "/first?t=2&t=1", "original"), ("GET", "/next", None)]
                )
                self.assertIn("/first?t=2&amp;t=1", (out / "plan.jmx").read_text(encoding="utf8"))
                self.assertIn(
                    "Running the test!", (out / "result/full.private.log").read_text(encoding="utf8")
                )
                record = read(out / "result/execution.json")
                self.assertEqual(
                    [(s["target"], s["success"]) for s in record["samples"]], [("T01", False), ("T02", True)]
                )
                summary = (out / "summary.md").read_text(encoding="utf8")
                for marker in ("暂不可交接", "T01 · 访客", "布尔值 true", difference, "整批复验"):
                    self.assertIn(marker, summary)
                self.assertNotIn(b"PRIVATE_RESPONSE", (out / "result/full.jtl").read_bytes())

    def test_wrong_array_shape_is_reported_without_echoing_its_contents(self):
        self.response = (200, '{"success":[true,"Q9vZ"]}')
        out = self.submit(*self.authorize(), code=1)
        summary = (out / "summary.md").read_text(encoding="utf8")
        (detail,) = [line for line in summary.splitlines() if "原判据" in line and "T01" in line]
        self.assertIn("顶层 success 是布尔值 true", detail)
        self.assertIn("实测 非空数组", detail)
        self.assertIn("字段类型", detail)
        self.assertNotIn("Q9vZ", summary)
        self.assertNotIn(b"Q9vZ", (out / "result/full.jtl").read_bytes())

    def test_reusing_original_or_derived_approval_after_post_sends_nothing(self):
        self.source.write_text(f"回显\ncurl '{self.base}/echo' -d 'n=2'\n", encoding="utf8")
        self.inputs = ["--requests", self.source, "--guest-target", "T01", "--rule", "T01=success"]
        grant = self.submit(*self.authorize()[:-1]) / "preflight.json"
        copy = self.submit(*self.inputs, "--approval", grant) / "preflight.json"
        self.assertFalse(self.received)
        posted = self.submit(*self.inputs, "--approval", grant, "--execute")
        self.assertEqual(self.received, [("POST", "/echo", None)])
        for prior in (grant, copy, posted / "preflight.json"):
            denied = self.submit(*self.inputs, "--approval", prior, "--execute", code=2)
            self.assertFalse(read(denied / "preflight.json")["authorized"])
            self.assertIn("重发", (denied / "summary.md").read_text(encoding="utf8"))
        self.assertEqual(self.received, [("POST", "/echo", None)])

    def test_timeout_is_one_attempt_and_no_silent_replay(self):
        self.response = (None, None)
        grant = self.submit(*self.authorize()[:-1]) / "preflight.json"
        out = self.submit(*self.inputs, "--approval", grant, "--execute", code=1)
        self.assertEqual([path for _, path, _ in self.received], ["/first?t=2&t=1", "/next"])
        first, second = read(out / "result/execution.json")["samples"]
        self.assertEqual(first["timeout_state"], "server_unknown")
        self.assertFalse(first["success"])
        self.assertTrue(second["success"])
        summary = (out / "summary.md").read_text(encoding="utf8")
        self.assertIn("已尝试 1 次，服务端结果未知", summary)
        self.submit(*self.inputs, "--approval", grant, "--execute", code=2)
        self.submit(*self.inputs, "--approval", out / "preflight.json", "--execute", code=2)
        self.assertEqual(len(self.received), 2)
        select = ["--from-run", out, "--diagnose", "T01"]
        self.submit(*select, "--approval", out / "preflight.json", "--execute", code=2)
        request = read(self.submit(*select) / "preflight.json")
        self.assertTrue(request["resend_uncertain"])
        self.assertEqual(len(self.received), 2)
        self.response = (200, '{"success":true}')
        self.submit(*select, "--authorize", request["scope_sha256"], "--execute")
        self.assertEqual([p for _, p, _ in self.received[2:]], ["/first?t=2&t=1"])

    def test_user_stop_separates_finished_unknown_and_not_started(self):
        self.response = (None, None)
        self.source.write_text(
            f"curl '{self.base}/done'\ncurl '{self.base}/first'\ncurl '{self.base}/pending'\n",
            encoding="utf8",
        )
        self.inputs.extend(["--guest-target", "T03", "--rule", "T03=success"])
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        with subprocess.Popen(
            [*self.cmd, *self.authorize()],
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf8",
            creationflags=flags,
        ) as process:
            self.assertTrue(self.waiting.wait(60))
            process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
            stdout, stderr = process.communicate(timeout=35)
        self.assertEqual(process.returncode, 1, stderr + stdout)
        self.assertEqual([p for _, p, _ in self.received], ["/done", "/first"])
        out = Path(stdout.splitlines()[0])
        record = read(out / "result/execution.json")
        self.assertEqual([s["target"] for s in record["samples"]], ["T01"])
        self.assertEqual(record["unknown"], [["T02", "guest"]])
        self.assertEqual(record["not_started"], [["T03", "guest"]])
        self.assertIn("状态未知", stdout)
        self.assertIn("明确未开始", stdout)
        self.assertIn("暂不可交接", stdout)

    def test_single_diagnosis_and_full_recheck_keep_failed_evidence(self):
        args = self.authorize()
        original = self.submit(*args, code=1)
        files = [
            "plan.jmx",
            "result/full.jtl",
            "result/execution.json",
            "summary.md",
            "report/statistics.json",
        ]
        before = {name: (original / name).read_bytes() for name in files}
        diagnose = ["--from-run", original.name, "--diagnose", "T01"]
        preview = self.submit(*diagnose)
        self.assertEqual(read(preview / "preflight.json")["expected"], [["T01", "guest"]])
        self.assertEqual(len(self.received), 2)
        self.response = (200, '{"success":true}')
        isolated = self.submit(*diagnose, "--approval", original / "preflight.json", "--execute")
        self.assertEqual([p for _, p, _ in self.received], ["/first?t=2&t=1", "/next", "/first?t=2&t=1"])
        record = read(isolated / "result/execution.json")
        self.assertEqual(record["selection"], "T01")
        self.assertFalse(record["handoff"])
        self.assertEqual(record["sha256_before"], read(original / "result/execution.json")["sha256_before"])
        self.assertEqual([s["target"] for s in record["samples"]], ["T01"])
        self.assertIn("暂不可交接", (isolated / "summary.md").read_text(encoding="utf8"))
        self.assertFalse((isolated / "plan.jmx").exists())
        self.source.write_text(self.source.read_text(encoding="utf8").replace("t=2", "t=3"), encoding="utf8")
        self.submit(*self.inputs, "--approval", original / "preflight.json", "--execute", code=2)
        revision = read(self.submit(*self.inputs) / "preflight.json")
        rerun = self.submit(*self.inputs, "--authorize", revision["scope_sha256"], "--execute")
        self.assertNotEqual(before["plan.jmx"], (rerun / "plan.jmx").read_bytes())
        self.assertEqual(len({rerun, original, isolated}), 3)
        self.assertEqual([p for _, p, _ in self.received[3:]], ["/first?t=3&t=1", "/next"])
        self.assertTrue(read(rerun / "result/execution.json")["passed"])
        self.assertEqual(before, {name: (original / name).read_bytes() for name in files})

    def test_two_full_reads_with_the_same_failure_stop_full_and_single_replays(self):
        first = self.submit(*self.authorize(), code=1)
        approval = ["--approval", first / "preflight.json", "--execute"]
        before = {path: path.read_bytes() for path in first.rglob("*") if path.is_file()}
        second = self.submit(*self.inputs, *approval, code=1)
        self.assertEqual(len(self.received), 4)
        self.assertEqual([p.name for p, data in before.items() if p.read_bytes() != data], [])
        self.assertIn("停止重发", (second / "summary.md").read_text(encoding="utf8"))
        self.submit(*self.inputs, *approval, code=2)
        self.submit("--from-run", first, "--diagnose", "T01", *approval, code=2)
        self.assertEqual(len(self.received), 4)

    def test_same_symptom_stops_diagnostic_replays_without_new_evidence(self):
        original = self.submit(*self.authorize(), code=1)
        args = [
            "--from-run",
            original,
            "--diagnose",
            "T01",
            "--approval",
            original / "preflight.json",
            "--execute",
        ]
        first = self.submit(*args, code=1)
        blocked = self.submit(*args, code=2)
        self.assertEqual([p for _, p, _ in self.received], ["/first?t=2&t=1", "/next", "/first?t=2&t=1"])
        self.submit(*self.inputs, "--approval", original / "preflight.json", "--execute", code=2)
        self.assertEqual(len(self.received), 3)
        for out in (first, blocked):
            summary = (out / "summary.md").read_text(encoding="utf8")
            self.assertIn("停止重发", summary)
            self.assertIn("待补", summary)
            self.assertIn("实测 字符串", summary)
        note = self.root / "repair.md"
        note.write_text("服务已修复字段类型", encoding="utf8")
        self.response = (200, '{"success":true}')
        self.submit(*args, "--new-evidence", note)
        self.assertEqual(len(self.received), 4)
