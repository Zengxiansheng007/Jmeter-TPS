"""R1 #8. Check the delivered bytes and real dashboard through the normal Writer CLI."""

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


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(directory):
    return {f: digest(f) for f in directory.rglob("*") if f.is_file()}


@unittest.skipUnless(JMETER, "需要实际 JMeter 5.6.3")
class Delivery(unittest.TestCase):
    root: Path
    run_dir: Path
    received: list[tuple[str, str | None]]
    base: str
    output: str

    @classmethod
    def submit(cls, *args, code=0):
        command = [sys.executable, "-B", "-X", "utf8", WRITER, "--jmeter", JMETER, *args]
        result = subprocess.run(command, cwd=cls.root, capture_output=True, encoding="utf8", timeout=120)
        if result.returncode != code or result.stderr:
            raise AssertionError(result.stderr + result.stdout)
        return result.stdout

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.received = []

        class Receiver(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/missing":
                    (cls.root / "missing/summary.md").unlink()
                elif self.path == "/tainted":
                    with (cls.root / "tainted/summary.md").open("a", encoding="utf8") as stream:
                        stream.write("PRIVATE_ROW_811")
                else:
                    cls.received.append((self.path, self.headers.get("Cookie")))
                self.send_response(200, "PRIVATE_REASON_89")
                self.end_headers()
                self.wfile.write(b'{"success":true,"note":"PRIVATE_BODY_31"}')

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        cls.base = f"http://127.0.0.1:{server.server_port}"
        source, accounts = cls.root / "batch.md", cls.root / "accounts.csv"
        source.write_text(
            f"查看首页\ncurl '{cls.base}/front' -b 'sid=CAPTURED_812'\n"
            f"查询我的订单\ncurl '{cls.base}/mine?ctoken=OLD_QUERY_123'\n"
            f"订单列表\ncurl '{cls.base}/mine?ctoken=OLD_QUERY_123'\n",
            encoding="utf8",
        )
        accounts.write_bytes(b"cookie\nsid=PRIVATE_ROW_811\nsid=PRIVATE_ROW_822; mode=synthetic\n")
        out = cls.root / "指定目录"
        args = [
            "--requests",
            source,
            "--out",
            out,
            "--guest-target",
            "T01",
            "--login-target",
            "T02",
            "--accounts",
            accounts,
            "--rule",
            "T01=success",
            "--rule",
            "T02=success",
        ]
        cls.submit(*args)
        before = snapshot(out)
        scope = read(out / "preflight.json")["scope_sha256"]
        cls.output = cls.submit(*args, "--authorize", scope, "--execute")
        cls.run_dir = Path(cls.output.splitlines()[0])
        if cls.run_dir.parent != out or any(digest(f) != value for f, value in before.items()):
            raise AssertionError("已有预检目录被覆盖")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(tmp.cleanup)
        self.out = shutil.copytree(self.run_dir, Path(tmp.name) / "copy")
        self.record = read(self.out / "result/execution.json")
        self.summary = (self.out / "summary.md").read_text(encoding="utf8")

    def tearDown(self):
        self.assertCountEqual(
            self.received,
            [
                ("/front", None),
                ("/mine", "sid=PRIVATE_ROW_811"),
                ("/mine", "sid=PRIVATE_ROW_822; mode=synthetic"),
            ],
        )

    def test_delivery_matches_the_executed_plan_and_original_titles(self):
        plan = digest(self.out / "plan.jmx")
        for key in ("sha256_before", "sha256_after", "sha256_delivery"):
            self.assertEqual(self.record[key], plan)
        self.assertTrue(self.record["handoff"])
        self.assertTrue(self.record["redacted"])
        self.assertEqual(self.record["engine_starts"], 1)
        self.assertNotIn("整批未执行", self.output)
        self.assertNotIn("暂不可交接", self.output)
        for text in (
            "可交接",
            "查看首页",
            "查询我的订单",
            "订单列表",
            "T01 · 访客 · 预期 1 次，实际 1 次",
            "T02 · 账号 2 · 预期 1 次，实际 1 次",
            ".private/accounts.csv",
            "GUI",
            "-Jtarget=ALL",
            "-Jaccounts=2",
            "plan.jmx",
            "result/full.jtl",
            "report/index.html",
            plan,
        ):
            self.assertIn(text, self.summary)
        files = [self.out / f for f in ["plan.jmx", "result/full.jtl", "summary.md"]]
        files.extend(f for f in (self.out / "report").rglob("*") if f.is_file())
        for file in files:
            for marker in (
                b"CAPTURED_",
                b"OLD_QUERY_",
                b"PRIVATE_ROW_",
                b"PRIVATE_BODY_",
                b"PRIVATE_REASON_",
            ):
                self.assertNotIn(marker, file.read_bytes(), file.name)
        before = snapshot(self.out)
        self.assertIn("可交接", self.submit("--verify", self.out))
        self.assertEqual(snapshot(self.out), before)

    def test_per_target_statistics_and_displayed_page_must_agree_with_the_jtl(self):
        report = self.out / "report"
        stats = read(report / "statistics.json")
        first, second = "查看首页 [T01]", "查询我的订单 [T02]"
        self.assertEqual(stats["Total"]["sampleCount"], 3)
        self.assertEqual(stats[first]["sampleCount"], 1)
        self.assertEqual(stats[second]["sampleCount"], 2)
        self.assertEqual(stats["Total"]["errorCount"], 0)
        stats[first]["sampleCount"], stats[second]["sampleCount"] = 2, 1
        script = report / "content/js/dashboard.js"
        for path, value in [
            (report / "statistics.json", json.dumps(stats)),
            (
                script,
                script.read_text(encoding="utf8").replace('"查看首页 [T01]", 1, 0', '"查看首页 [T01]", 1, 1'),
            ),
            (report / "index.html", "<html>broken</html>"),
            (report / "content/js/dashboard-commons.js", ""),
        ]:
            with self.subTest(file=path.name):
                original = path.read_bytes()
                path.write_text(value, encoding="utf8")
                output = self.submit("--verify", self.out, code=1)
                self.assertIn("暂不可交接", output)
                self.assertIn("--rebuild-report", output)
                path.write_bytes(original)

    def test_verify_rejects_changed_material_and_cannot_approve_a_partial_run(self):
        paths = {
            "plan.jmx": "JMX",
            "preflight.json": "预检",
            ".private/accounts.csv": "账号",
            "summary.md": "摘要",
            "result/full.jtl": "JTL",
        }
        for name, hint in paths.items():
            path = self.out / name
            with self.subTest(file=name):
                original = path.read_bytes()
                path.write_bytes(original + b"\n")
                result = self.submit("--verify", self.out, code=1)
                self.assertIn("暂不可交接", result)
                self.assertIn(hint, result)
                path.write_bytes(original)
        log = self.out / "result/full.private.log"
        original = log.read_bytes()
        log.write_bytes(original + b"Running the test!\n")
        self.assertIn("启动次数", self.submit("--verify", self.out, code=1))
        log.write_bytes(original)
        path = self.out / "result/execution.json"
        cases: list[dict[str, object]] = [
            {"samples": []},
            {"selection": "T01"},
            {"exit_code": 130},
            {"expected": [["T01", "guest"]]},
            {"accounts_unchanged": False},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                path.write_text(json.dumps({**self.record, **changes}), encoding="utf8")
                self.assertIn("暂不可交接", self.submit("--verify", self.out, code=1))

    def test_native_report_rebuild_leaves_the_source_untouched_and_sends_nothing(self):
        (self.out / "report/index.html").write_text("broken", encoding="utf8")
        originals = snapshot(self.out)
        destination = Path(self.submit("--rebuild-report", self.out).splitlines()[0])
        self.assertEqual(destination.parent, self.out)
        self.assertTrue((destination / "report/index.html").is_file())
        stats = read(destination / "report/statistics.json")
        for name, total in (("Total", 3), ("查看首页 [T01]", 1), ("查询我的订单 [T02]", 2)):
            self.assertEqual(stats[name]["sampleCount"], total)
            self.assertEqual(stats[name]["errorCount"], 0)
        summary = (destination / "summary.md").read_text(encoding="utf8")
        self.assertIn("重建", summary)
        self.assertIn("../result/full.jtl", summary)
        self.assertNotIn("暂不可交接", summary)
        self.assertEqual({path: digest(path) for path in originals}, originals)
        self.assertIn("可交接", self.submit("--verify", destination))
        self.assertIn("暂不可交接", self.submit("--verify", self.out, code=1))
        (self.out / "plan.jmx").write_bytes(b"modified")
        self.assertIn("暂不可交接", self.submit("--verify", destination, code=1))

    def test_rebuild_never_makes_up_for_missing_or_repeated_combinations(self):
        jtl = self.out / "result/full.jtl"
        rows = jtl.read_text(encoding="utf8").splitlines()
        first = next(row for row in rows if ",1,1,GET," in row)
        second = next(row for row in rows if ",2,2,GET," in row)
        rows[rows.index(second)] = first
        jtl.write_text("\n".join(rows) + "\n", encoding="utf8")
        for action in ("--verify", "--rebuild-report"):
            before = snapshot(self.out)
            result = self.submit(action, self.out, code=1)
            self.assertIn("T02 · 账号 1 · 重复", result)
            self.assertIn("T02 · 账号 2 · 缺失", result)
            self.assertNotIn("--rebuild-report", result)
            self.assertEqual(before, snapshot(self.out))

    def test_tampered_or_missing_summary_blocks_handoff_without_echoing_account_values(self):
        for mode in ("missing", "tainted"):
            with self.subTest(mode=mode):
                self.verify_bad_summary(mode)

    def verify_bad_summary(self, mode):
        accounts = self.root / "single-row.csv"
        accounts.write_bytes(b"cookie\nsid=PRIVATE_ROW_811\n")
        trial = self.root / mode
        source = self.root / f"{mode}.md"
        source.write_text(f"核对隐私\ncurl '{self.base}/{mode}'\n", encoding="utf8")
        args = [
            "--requests",
            source,
            "--login-target",
            "T01",
            "--accounts",
            accounts,
            "--rule",
            "T01=success",
        ]
        prior = Path(self.submit(*args, "--out", self.root / f"{mode}-preflight").splitlines()[0])
        before = snapshot(prior)
        scope = read(prior / "preflight.json")["scope_sha256"]
        result = self.submit(*args, "--out", trial, "--authorize", scope, "--execute", code=1)
        output = Path(result.splitlines()[0])
        self.assertEqual(snapshot(prior), before)
        self.assertIn("暂不可交接", result)
        self.assertIn("脱敏", result)
        self.assertNotIn("PRIVATE_ROW_811", result)
        self.assertNotIn("PRIVATE_ROW_811", (output / "summary.md").read_text(encoding="utf8"))
        self.assertFalse(read(output / "result/execution.json")["redacted"])


class SharingBoundary(unittest.TestCase):
    def test_private_values_reused_in_titles_or_business_fields_never_reach_a_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source, accounts = folder / "batch.md", folder / "accounts.csv"
            accounts.write_bytes(b"cookie\nsid=ACCOUNT_LITERAL_911; local=127.0.0\n")
            inputs = [
                "来源 CAPTURE_LITERAL_71\ncurl 'http://127.0.0.1/ok' -b 'sid=CAPTURE_LITERAL_71'",
                "业务参数\ncurl 'http://127.0.0.1/ok?ctoken=QUERY_LITERAL_72&q=QUERY%5FLITERAL%5F72'",
                "普通正文\ncurl 'http://127.0.0.1/ok' --data-raw '{\"comment\":\"ACCOUNT_LITERAL_911\"}'",
                "私有标记\ncurl 'http://127.0.0.1/ok' -H 'X-Note: Bearer OTHER_LITERAL_912'",
                "curl 'http://127.0.0.1/127.0.0'",
                "curl 'http://127.0.0.1/query?label=127.0.0'",
                "curl 'http://127.0.0.1/post' -d 'note=127.0.0'",
            ]
            for i, request in enumerate(inputs):
                with self.subTest(source=i):
                    source.write_text(request + "\n", encoding="utf8")
                    out = folder / f"trial-{i}"
                    command: list[str | Path] = [
                        sys.executable,
                        "-B",
                        "-X",
                        "utf8",
                        WRITER,
                        "--requests",
                        source,
                        "--out",
                        out,
                        "--login-target",
                        "T01",
                        "--rule",
                        "T01=success",
                        "--accounts",
                        accounts,
                        "--jmeter",
                        "missing-jmeter.bat",
                    ]
                    run = subprocess.run(command, cwd=folder, capture_output=True, timeout=20)
                    self.assertEqual(run.returncode, 2)
                    self.assertNotIn(b"LITERAL", run.stdout + run.stderr)
                    self.assertEqual(read(out / "preflight.json")["targets"], [])
                    self.assertFalse((out / "draft.jmx").exists())
                    for file in snapshot(out):
                        self.assertNotIn(b"LITERAL", file.read_bytes())

    def test_short_login_and_query_values_are_checked_against_user_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source, users = folder / "batch.md", folder / "synthetic.json"
            users.write_text(
                json.dumps(
                    {
                        "users": [
                            {"username": "synthetic_test_a", "password": "FX2ab"},
                            {"username": "synthetic_test_b", "password": "FX3ab"},
                        ]
                    }
                ),
                encoding="utf8",
            )
            source.write_text(
                "带有 FX2ab 的标题\ncurl 'http://127.0.0.1:18467/api/quotes?ctoken=Z24q'\n"
                "评分 Z24q\ncurl 'http://127.0.0.1:18467/api/ratings'\n",
                encoding="utf8",
            )
            out = folder / "safe"
            result = subprocess.run(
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
                    "--quickpizza",
                    "--quickpizza-test-users",
                    users,
                    "--jmeter",
                    "missing-jmeter.bat",
                ],
                cwd=folder,
                capture_output=True,
                timeout=20,
            )
            self.assertEqual(result.returncode, 2)
            for marker in (b"FX2ab", b"Z24q"):
                self.assertNotIn(marker, result.stdout + result.stderr)
                for file in snapshot(out):
                    self.assertNotIn(marker, file.read_bytes())


if __name__ == "__main__":
    unittest.main()
