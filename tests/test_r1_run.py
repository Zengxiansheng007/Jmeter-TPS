"""R1 #3. Compare an authorized Writer run to independent loopback observations."""

import csv
import hashlib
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


class Reconciliation(unittest.TestCase):
    def test_equal_total_can_have_missing_duplicate_and_unexpected_pairs(self):
        sys.path.insert(0, str(WRITER.parent))
        try:
            from batch_run import reconcile
        finally:
            sys.path.pop(0)

        with tempfile.TemporaryDirectory() as tmp:
            jtl = Path(tmp) / "full.jtl"
            jtl.write_text(
                "label,account_no,responseCode,elapsed,success,wire_method\n"
                "公开 [T01],guest,200,2,true,GET\n"
                "订单 [T02],1,200,3,true,GET\n"
                "订单 [T02],1,200,3,true,GET\n",
                encoding="utf8",
            )
            expected = [("T01", "guest"), ("T02", "1"), ("T02", "2")]
            result = reconcile(expected, jtl)
            self.assertFalse(result["passed"])
            self.assertEqual(result["missing"], [["T02", "2"]])
            self.assertEqual(result["duplicate"], [["T02", "1"]])
            self.assertEqual(result["unexpected"], [])
            with jtl.open("a", encoding="utf8") as stream:
                stream.write("调试 [T99],guest,200,1,true,GET\n")
            result = reconcile(expected, jtl)
            self.assertFalse(result["passed"])
            self.assertEqual(result["unexpected"], [["T99", "guest"]])


@unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
class SingleRound(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.received: list[tuple[str, list[str]]] = []
        self.wire: list[tuple[str, str, str | None, bytes]] = []
        self.locations: dict[str, str] = {}
        self.second = threading.Event()
        self.reply_order: list[str] = []

        class Receiver(BaseHTTPRequestHandler):
            def log_message(handler, *args):
                pass

            def do_GET(handler):
                cookie = handler.headers.get_all("Cookie") or []
                self.received.append((handler.path, cookie))
                self.wire.append(
                    (
                        handler.command,
                        handler.path,
                        handler.headers.get("X-Action"),
                        handler.rfile.read(int(handler.headers.get("Content-Length", 0))),
                    )
                )
                if len(self.received) > 12:
                    raise RuntimeError("unexpected replay")
                if handler.path == "/reordered":
                    (snapshot,) = self.root.rglob(".private/accounts.csv")
                    snapshot.write_text("cookie\nsid=changed\n", encoding="utf8")
                if handler.path == "/disconnect":
                    handler.close_connection = True
                    return
                if handler.path in self.locations:
                    handler.send_response(302)
                    handler.send_header("Location", self.locations[handler.path])
                    handler.end_headers()
                    return
                payload = b'{"success":true}'
                first = cookie == ["sid=MOCK_ONE; ctoken=IN_COOKIE"]
                if first:
                    self.second.wait(timeout=5)
                if cookie:
                    self.reply_order.append(cookie[0])
                embedded = handler.path == "/embedded"
                if embedded:
                    payload = b'<html><img src="/ignored"></html>'
                handler.send_response(201 if first else 200, "PRIVATE_REASON")
                handler.send_header("Content-Type", "text/html" if embedded else "application/json")
                handler.send_header("Content-Length", str(len(payload)))
                handler.end_headers()
                handler.wfile.write(payload)
                if cookie == ["sid=MOCK_TWO"]:
                    self.second.set()

            do_POST = do_PUT = do_GET

        self.base = self.receiver(Receiver)
        self.handler = Receiver

    def receiver(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        return f"http://127.0.0.1:{server.server_port}"

    def run_writer(self, requests, *options, code=0, stdin=None):
        source = self.root / "batch.md"
        source.write_text(requests, encoding="utf8")
        args = [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            WRITER,
            "--requests",
            source,
            "--jmeter",
            JMETER,
            "--out",
            self.root / "轮次 1",
            *options,
        ]

        def submit(expected, *flags):
            process = subprocess.run(
                [*args, *flags], input=stdin, capture_output=True, encoding="utf8", timeout=120, cwd=self.root
            )
            if process.returncode != expected:
                for file in Path(process.stdout.splitlines()[0]).glob("result/*.log"):
                    print(file.read_text(encoding="utf8", errors="replace")[-2000:])
                self.fail(process.stderr + process.stdout)
            if "--execute" in flags:
                self.assertNotIn("整批未执行", process.stdout)
            return Path(process.stdout.splitlines()[0])

        preflight = submit(0)
        scope = json.loads((preflight / "preflight.json").read_text(encoding="utf8"))
        self.assertFalse(self.received, "预检时发生提前重放")
        self.out = submit(code, "--execute", "--authorize", scope["scope_sha256"])
        self.jtl = self.out / "result/full.jtl"
        with self.jtl.open(encoding="utf-8-sig", newline="") as stream:
            self.rows = list(csv.DictReader(stream))
        self.record = json.loads((self.out / "result/execution.json").read_text(encoding="utf8"))
        self.assertEqual(self.record["expected"], scope["expected"])
        self.assertEqual(self.record["selection"], "ALL")
        self.assertLess(self.record["started_at"], self.record["ended_at"])
        sha = hashlib.sha256((self.out / "plan.jmx").read_bytes()).hexdigest()
        self.assertEqual(self.record["sha256_before"], sha)
        self.assertEqual(self.record["sha256_after"], sha)
        self.assertEqual(self.record["jtl_sha256"], hashlib.sha256(self.jtl.read_bytes()).hexdigest())
        self.assertTrue((self.out / "report/index.html").is_file())
        logs = (self.out / "result/full.private.log").read_text(encoding="utf8")
        self.assertEqual(logs.count("Running the test!"), 1)

    def test_guest_only_once_no_account_material(self):
        self.run_writer(
            f"公开查询\ncurl '{self.base}/public?tag=2&ctoken=OLD&tag=a%20b' -b 'sid=CAPTURE'\n",
            "--guest-target",
            "T01",
            "--rule",
            "T01=success",
        )
        self.assertEqual(self.received, [("/public?tag=2&tag=a%20b", [])])
        self.assertFalse((self.out / ".private/accounts.csv").exists())
        self.assertEqual(self.record["threads"], 1)
        self.assertEqual(self.record["expected"], [["T01", "guest"]])
        self.assertTrue(self.record["passed"])
        (row,) = self.rows
        self.assertEqual((row["account_no"], row["responseCode"], row["success"]), ("guest", "200", "true"))
        self.assertGreaterEqual(int(row["elapsed"]), 0)

    def test_guest_and_two_authorized_rows_arrive_once_even_out_of_order(self):
        self.run_writer(
            f"公开查询\ncurl '{self.base}/public' -b 'sid=CAPTURE'\n"
            f"我的订单\ncurl '{self.base}/mine?use=1&ctoken=OLD&use=2' -H 'Cookie: sid=CAPTURE'\n",
            "--guest-target",
            "T01",
            "--login-target",
            "T02",
            "--accounts-stdin",
            "--rule",
            "T01=success",
            "--rule",
            "T02=success",
            stdin="cookie\nsid=MOCK_ONE; ctoken=IN_COOKIE\nsid=MOCK_TWO\n",
        )
        self.assertCountEqual(
            self.received,
            [
                ("/public", []),
                ("/mine?use=1&use=2", ["sid=MOCK_ONE; ctoken=IN_COOKIE"]),
                ("/mine?use=1&use=2", ["sid=MOCK_TWO"]),
            ],
        )
        self.assertEqual(self.reply_order, ["sid=MOCK_TWO", "sid=MOCK_ONE; ctoken=IN_COOKIE"])
        self.assertEqual(self.record["threads"], 2)
        self.assertTrue(self.record["passed"])
        self.assertCountEqual(
            [(s["target"], s["account_no"], s["responseCode"]) for s in self.record["samples"]],
            [("T01", "guest", "200"), ("T02", "1", "201"), ("T02", "2", "200")],
        )
        self.assertEqual(len(set(row["threadName"] for row in self.rows)), 2)
        for path in (self.jtl, self.out / "plan.jmx", self.out / "result/execution.json"):
            for marker in (b"MOCK_", b"IN_COOKIE", b"CAPTURE"):
                self.assertNotIn(marker, path.read_bytes())

    def test_two_accounts_each_use_their_own_explicit_query_value(self):
        accounts = self.root / "accounts.csv"
        accounts.write_bytes(b"cookie\r\nsid=test-a\r\nsid=test-b\r\n")
        tokens = self.root / "values.txt"
        tokens.write_bytes(b"ctoken\nA/1 +&\nB=2%\n")
        self.run_writer(
            f"本人信息\ncurl '{self.base}/me?k=z&ctoken=OLD&k=%2f' -b 'sid=CAPTURE'\n",
            "--login-target",
            "T01",
            "--accounts",
            accounts,
            "--rule",
            "T01=success",
            "--ctoken-target",
            "T01",
            "--ctokens",
            tokens,
        )
        self.assertCountEqual(
            self.received,
            [
                ("/me?k=z&k=%2f&ctoken=A%2F1%20%2B%26", ["sid=test-a"]),
                ("/me?k=z&k=%2f&ctoken=B%3D2%25", ["sid=test-b"]),
            ],
        )
        self.assertTrue(self.record["passed"])
        self.assertCountEqual([row["account_no"] for row in self.rows], ["1", "2"])
        self.assertEqual([row["wire_ctoken"] for row in self.rows], ["true", "true"])
        for path in (self.out / "plan.jmx", self.jtl):
            self.assertNotIn(b"A%2F1", path.read_bytes())

    def test_only_opted_in_same_origin_hops_are_followed(self):
        other = self.receiver(self.handler)
        self.locations = {"/same": "/last", "/cross": other + "/never", "/none": "/ignored"}
        self.run_writer(
            f"跟随\ncurl -L '{self.base}/same'\n"
            f"跨源\ncurl --location '{self.base}/cross'\n"
            f"默认\ncurl '{self.base}/none'\n",
            "--login-target",
            "T01",
            "--login-target",
            "T02",
            "--guest-target",
            "T03",
            "--accounts-stdin",
            "--rule",
            "T01=success",
            "--rule",
            "T02=success",
            "--rule",
            "T03=success",
            stdin="Cookie: sid=EXAMPLE",
            code=1,
        )
        self.assertEqual(
            self.received,
            [
                ("/same", ["sid=EXAMPLE"]),
                ("/last", ["sid=EXAMPLE"]),
                ("/cross", ["sid=EXAMPLE"]),
                ("/none", []),
            ],
        )
        self.assertEqual(
            [(row["responseCode"], row["redirect_codes"]) for row in self.rows],
            [("200", "302"), ("REDIRECT_BLOCKED", "302"), ("302", "")],
        )
        self.assertEqual(self.rows[0]["success"], "true")
        self.assertFalse(self.record["passed"])

    def test_carets_in_bash_json_are_literal_and_equivalent_cmd_input_is_sent_once(self):
        inputs = r"""符号查询
curl 'URL' -H 'Content-Type: application/json' --data-raw '{"operator":"^"}'
命令提示符
curl ^"URL^" -H ^"Content-Type: application/json^" --data-raw ^"{^\^"operator^\^":^\^"^^^\^"}^"
含空格的符号
curl 'URL' -H 'Content-Type: application/json' --data-raw '{"operator":"a ^"}'
""".replace("URL", self.base + "/r")
        self.run_writer(
            inputs,
            *[s for n in ("T01", "T02") for s in ("--guest-target", n, "--rule", n + "=success")],
        )
        self.assertEqual(
            self.wire,
            [
                ("POST", "/r", None, b'{"operator":"^"}'),
                ("POST", "/r", None, b'{"operator":"a ^"}'),
            ],
        )
        manifest = json.loads((self.out / "preflight.json").read_text(encoding="utf8"))
        self.assertEqual(manifest["targets"][0]["titles"], ["符号查询", "命令提示符"])

    def test_three_accounts_two_requests_keep_ordered_queries_and_encoded_bodies(self):
        path = "/v2/update?x=2&flag&x=1&code=%2F"
        inputs = f"""JSON
curl '{self.base}{path}' -H 'X-Action: json' -H 'Content-Type: application/json' --data-raw '{{"x":"风"}}'
中文
curl -X PUT '{self.base}{path}' -H 'X-Action: text' -H 'Content-Type: text/plain; charset=GBK' --data-raw $'中文\\r\\n尾'
"""
        self.run_writer(
            inputs,
            "--login-target",
            "T01",
            "--login-target",
            "T02",
            "--accounts-stdin",
            "--rule",
            "T01=success",
            "--rule",
            "T02=success",
            stdin="cookie\nsid=test-1\nsid=test-2\nsid=test-3\n",
        )
        self.assertEqual(self.record["threads"], 3)
        self.assertCountEqual(self.received, [(path, [f"sid=test-{n}"]) for n in (1, 2, 3)] * 2)
        self.assertCountEqual(
            self.wire,
            [
                ("POST", path, "json", '{"x":"风"}'.encode()),
                ("PUT", path, "text", "中文\r\n尾".encode("gbk")),
            ]
            * 3,
        )
        self.assertCountEqual(
            [(s["target"], s["account_no"], s["wire_method"]) for s in self.record["samples"]],
            [
                (target, account, method)
                for target, method in (("T01", "POST"), ("T02", "PUT"))
                for account in ("1", "2", "3")
            ],
        )
        self.assertTrue(self.record["passed"])
        summary = (self.out / "summary.md").read_text(encoding="utf8")
        self.assertNotIn("整批未执行", summary)
        self.assertIn("T02 · 账号 3 · 预期 1 次，实际 1 次", summary)
        self.assertIn("6 条业务样本", summary)

    def test_ambiguous_or_unmatchable_cookie_rows_are_blocked_preflight(self):
        assert JMETER
        source = self.root / "query.txt"
        source.write_text(f"curl '{self.base}/me'\n", encoding="utf8")
        for i, rows in enumerate(["sid=a; k=b\nk=b; sid=a\n", "sid=a \n"]):
            out = self.root / f"blocked-{i}"
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-X",
                    "utf8",
                    WRITER,
                    "--requests",
                    source,
                    "--jmeter",
                    JMETER,
                    "--out",
                    out,
                    "--execute",
                    "--login-target",
                    "T01",
                    "--rule",
                    "T01=success",
                    "--accounts-stdin",
                ],
                input="cookie\n" + rows,
                cwd=self.root,
                capture_output=True,
                encoding="utf8",
                timeout=60,
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual((out / "preflight.status").read_text().strip(), "blocked")
            self.assertFalse((out / "result").exists())
            self.assertFalse(self.received)

    def test_no_automatic_retry_or_embedded_download_and_next_form_is_intact(self):
        self.run_writer(
            f"连接断开\ncurl '{self.base}/disconnect'\n"
            f"页面\ncurl '{self.base}/embedded'\n"
            f"表单\ncurl '{self.base}/form?v=1&v=2' --data 'k=a+b&k=%2f&v=1'\n",
            *[s for n in ("T01", "T02", "T03") for s in ("--guest-target", n, "--rule", n + "=success")],
            code=1,
        )
        self.assertEqual(
            self.wire,
            [
                ("GET", "/disconnect", None, b""),
                ("GET", "/embedded", None, b""),
                ("POST", "/form?v=1&v=2", None, b"k=a+b&k=%2f&v=1"),
            ],
        )
        self.assertEqual(len(self.rows), 3)
        self.assertEqual(self.rows[0]["success"], "false")
        self.assertEqual(self.rows[1]["success"], "false")
        self.assertEqual(self.rows[2]["success"], "true")
        self.assertNotIn(b"PRIVATE_REASON", self.jtl.read_bytes())

    def test_changed_local_rows_invalidate_the_run_even_when_http_succeeded(self):
        self.run_writer(
            f"查询\ncurl '{self.base}/reordered'\n",
            "--login-target",
            "T01",
            "--accounts-stdin",
            "--rule",
            "T01=success",
            stdin="sid=synthetic",
            code=1,
        )
        self.assertEqual(self.received, [("/reordered", ["sid=synthetic"])])
        self.assertFalse(self.record["passed"])
        self.assertFalse(self.record["accounts_unchanged"])


if __name__ == "__main__":
    unittest.main()
