"""R1 #6. Synthetic accounts and a controlled loopback server, no public traffic."""

import csv
import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


WRITER = Path(__file__).resolve().parents[1] / "skills/tps-writer/scripts/writer.py"
JMETER = shutil.which("jmeter.bat") or shutil.which("jmeter")
if os.environ.get("JMETER_HOME"):
    JMETER = str(Path(os.environ["JMETER_HOME"]) / "bin" / ("jmeter.bat" if os.name == "nt" else "jmeter"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf8"))


def writer_modules():
    return patch.object(sys, "path", [str(WRITER.parent), *sys.path])


class DemoInputs(unittest.TestCase):
    def test_only_unmodified_template_text_can_match_a_demo_display_name(self):
        with writer_modules():
            from privacy import clean_material
            from quickpizza import Profiles

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            templates = root / "templates"
            report = root / "report"
            for folder in (templates, report, root / "result"):
                folder.mkdir()
            (root / "plan.jmx").write_bytes(b"<plan/>")
            (root / "result/full.jtl").write_bytes(b"business")
            name = "synthetic_style"
            users = [
                dict(username=name, password="fixture_only_a"),
                dict(username="synthetic_b", password="fixture_only_b"),
            ]
            demo = Profiles("http://127.0.0.1:12345", users, True)
            fixed = b'<div class="synthetic_style">Card</div>\n'
            (templates / "index.html.fmkr").write_bytes(fixed + b"${title}\n")
            page = report / "index.html"
            page.write_bytes(fixed + b"Report\n")
            (templates / "theme.css").write_bytes(b".synthetic_style{}")
            style = report / "theme.css"
            style.write_bytes(b".synthetic_style{}")

            def verified(*values):
                return clean_material(root, report, "ok", set(values), profiles=demo, templates=templates)

            self.assertTrue(verified())
            self.assertFalse(verified(name))  # A real session marker is never exempt.
            users[1]["password"] = name
            self.assertFalse(verified())
            users[1]["password"] = "fixture_only_b"
            for extra in (
                fixed, b"synthetic_style", b"fixture_only_b", b"xfixture_only_by", b"unrelated synthetic_style"
            ):
                page.write_bytes(fixed + extra)
                self.assertFalse(verified())
            page.write_bytes(fixed + b"prefix_session_value_suffix")
            self.assertFalse(verified("session_value"))
            page.write_bytes(fixed)
            style.write_bytes(style.read_bytes() + b" /* modified */")
            self.assertFalse(verified())

    def test_only_pinned_positive_examples_are_accepted_for_official_preflight(self):
        from types import SimpleNamespace

        with writer_modules():
            import quickpizza

        # The official example also contains registration and negative login cases.
        # The test substitutes a pinned, synthetic example. Never execute the file.
        lines = [""] * 103
        lines[28] = '    let data = {username: "synthetic_first", password: "fixture_1"};'
        lines[80] = '      username: "synthetic_wrong",'
        lines[81] = '      password: "wrong",'
        lines[92] = '      username: "synthetic_second",'
        lines[93] = '      password: "fixture_2",'
        data = "\n".join(lines).encode()
        pin = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        expected = [
            {"username": "synthetic_first", "password": "fixture_1"},
            {"username": "synthetic_second", "password": "fixture_2"},
        ]
        targets = [
            SimpleNamespace(url=quickpizza.OFFICIAL + path, follow=False)
            for path in ("/api/quotes", "/api/ratings")
        ]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "example.txt"
            args = SimpleNamespace(quickpizza_users=source, quickpizza_test_users=None, execute=False)
            source.write_bytes(data)
            with patch.object(quickpizza, "EXAMPLES_BLOB", pin):
                demo = quickpizza.profiles(args, targets)
                self.assertFalse(demo.controlled)
                self.assertTrue(demo.distinct)
                self.assertEqual(demo.users, expected)
                source.write_bytes(data + b" ")
                with self.assertRaisesRegex(ValueError, "版本"):
                    quickpizza.profiles(args, targets)


class Bindings(unittest.TestCase):
    def test_three_successes_and_correct_totals_do_not_excuse_swapped_cookies(self):
        with writer_modules():
            from batch_run import reconcile
        with tempfile.TemporaryDirectory() as tmp:
            jtl = Path(tmp) / "samples.jtl"
            jtl.write_text(
                "label,account_no,intended_account_no,responseCode,elapsed,success\n"
                "查询披萨语录 [T01],guest,guest,200,2,true\n"
                "查询我的评分 [T02],1,2,200,4,true\n"
                "查询我的评分 [T02],2,1,200,3,true\n",
                encoding="utf8",
            )
            expected = [("T01", "guest"), ("T02", "1"), ("T02", "2")]
            result = reconcile(expected, jtl)
            self.assertEqual(result["duplicate"] + result["missing"] + result["unexpected"], [])
            self.assertFalse(result["passed"])
            self.assertCountEqual(result["binding_errors"], [["T02", "2", "1"], ["T02", "1", "2"]])


@unittest.skipUnless(JMETER, "需要真实 JMeter 5.6.3")
class QuickPizza(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.received: list[tuple[str, str]] = []
        self.swap_receipt = False
        self.plan_note = ""
        self.second_replied = threading.Event()
        self.order: list[int] = []
        self.sessions = ["FixtureSessionAlpha", "FixtureSessionBravo"]
        self.first_result: tuple[int, object] = (200, {"token": self.sessions[0]})
        self.second_result: tuple[int, object] | None = (200, {"token": self.sessions[1]})

        class Receiver(BaseHTTPRequestHandler):
            def log_message(handler, *args):
                pass

            def do_GET(handler):
                cookies = handler.headers.get_all("Cookie") or []
                if (
                    handler.headers.get("Authorization")
                    or handler.headers.get("Accept") != "application/json"
                ):
                    self.received.append(("unexpected", handler.path))
                    return handler.reply(400, {})
                if handler.path == "/api/quotes" and not cookies:
                    self.received.append(("T01", "guest"))
                    if self.plan_note:
                        (plan,) = self.root.rglob("plan.jmx")
                        with plan.open("a", encoding="utf8") as stream:
                            stream.write(f"<!-- {self.plan_note} -->")
                    return handler.reply(200, {"quotes": ["本机语录"]})
                for number, token in enumerate(self.sessions, 1):
                    if handler.path == "/api/ratings" and cookies == ["qp_user_token=" + token]:
                        self.received.append(("T02", str(number)))
                        if number == 1:
                            self.second_replied.wait(timeout=5)
                            if self.swap_receipt:
                                (receipt,) = self.root.rglob("preparation.json")
                                claim = read_json(receipt)
                                for attempt in claim["attempts"]:
                                    attempt["session_row"] = "2" if attempt["account_no"] == "1" else "1"
                                receipt.write_text(json.dumps(claim), encoding="utf8")
                        self.order.append(number)
                        handler.reply(200, {"ratings": []})
                        if number == 2:
                            self.second_replied.set()
                        return
                self.received.append(("unexpected", handler.path))
                handler.reply(400, {})

            def reply(handler, status, data):
                content = data if isinstance(data, bytes) else json.dumps(data).encode()
                handler.send_response(status)
                if status == 302:
                    handler.send_header("Location", "/unexpected")
                handler.send_header("Content-Type", "application/json")
                handler.send_header("Content-Length", str(len(content)))
                handler.end_headers()
                handler.wfile.write(content)

            def do_POST(handler):
                content = handler.rfile.read(int(handler.headers.get("Content-Length", 0)))
                person = json.loads(content)
                if (
                    handler.path != "/api/users/token/login"
                    or person not in self.users
                    or handler.headers.get("Content-Type") != "application/json"
                    or handler.headers.get("Cookie")
                    or handler.headers.get("Authorization")
                ):
                    self.received.append(("unexpected", handler.path))
                    return handler.reply(400, {})
                index = self.users.index(person)
                self.received.append(("prepare", str(index + 1)))
                if index == 0:
                    return handler.reply(*self.first_result)
                if self.second_result is None:
                    handler.close_connection = True
                    return
                handler.reply(*self.second_result)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.origin = f"http://127.0.0.1:{server.server_port}"
        self.source = self.root / "queries.md"
        self.source.write_text(
            f"查询披萨语录\ncurl '{self.origin}/api/quotes' -H 'Accept: application/json'\n"
            f"查询我的评分\ncurl '{self.origin}/api/ratings' -H 'Accept: application/json'\n",
            encoding="utf8",
        )
        self.users = [dict(username=f"synthetic_user_{n}", password=f"fixture_only_{n}") for n in (1, 2)]
        self.fixture = self.root / "fixture.json"
        self.options: list[str | Path] = ["--quickpizza", "--quickpizza-test-users", self.fixture]

    def submit(self, *extra, code=0):
        assert JMETER
        self.fixture.write_text(json.dumps({"users": self.users}), encoding="utf8")
        run = subprocess.run(
            [
                sys.executable,
                "-B",
                "-X",
                "utf8",
                WRITER,
                "--requests",
                self.source,
                "--out",
                self.root / "runs",
                "--jmeter",
                JMETER,
                *self.options,
                *extra,
            ],
            cwd=self.root,
            encoding="utf8",
            capture_output=True,
            timeout=120,
        )
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        self.out = Path(run.stdout.splitlines()[0])
        self.summary = (self.out / "summary.md").read_text(encoding="utf8")
        return read_json(self.out / "preflight.json")

    def test_authorization_covers_ordered_profiles_without_sending(self):
        pending = self.submit()
        self.assertFalse(pending["authorized"])
        self.assertEqual(pending["expected"], [["T01", "guest"], ["T02", "1"], ["T02", "2"]])
        for text in ("POST /api/users/token/login", "本机受控", "3 条业务样本", "账号 1", "账号 2"):
            self.assertIn(text, self.summary)
        approved = self.submit("--authorize", pending["scope_sha256"])
        self.assertTrue(approved["authorized"])
        prior = self.out / "preflight.json"
        self.users.reverse()
        changed = self.submit("--approval", prior, "--execute", code=2)
        self.assertFalse(changed["authorized"])
        self.assertNotEqual(changed["scope_sha256"], pending["scope_sha256"])
        self.assertIn("行序", self.summary)
        self.assertEqual(self.received, [])
        self.assertFalse((self.out / "result").exists())

    def test_incomplete_or_duplicate_identities_stop_before_any_network(self):
        first, second = self.users
        for supplied, reason in [
            ([first], "账号 2"),
            ([first, dict(second, username=first["username"])], "身份重复"),
            ([first, dict(second, password="")], "账号 2"),
            ([first, dict(second, username="not_a_fixture")], "虚构身份"),
        ]:
            with self.subTest(reason=reason):
                self.users = supplied
                pending = self.submit(code=2)
                self.assertIn("T02", self.summary)
                self.assertIn(reason, self.summary)
                self.assertTrue(pending["errors"])
                self.assertFalse((self.out / "result").exists())
                self.assertEqual(self.received, [])

    def test_public_fixture_and_loopback_modes_cannot_be_mixed_or_redirected(self):
        original = self.source.read_text(encoding="utf8")
        local = "--quickpizza-test-users"
        official = "--quickpizza-users"
        for mode, request, reason in [
            (official, original, "官方演示站"),
            (local, original.replace("curl ", "curl -L "), "跳转"),
            (local, original.replace("/api/quotes", "/api/quotes?another=1"), "两条只读"),
            (local, original.replace(self.origin, "https://quickpizza.grafana.com"), "本机受控"),
            (official, original.replace(self.origin, "https://quickpizza.grafana.com"), "版本"),
        ]:
            with self.subTest(reason=reason):
                self.options = ["--quickpizza", mode, self.fixture]
                self.source.write_text(request, encoding="utf8")
                self.submit(code=2)  # offline, even for a malformed fixture bearing the public URL
                self.assertIn(reason, self.summary)
        self.assertEqual(self.received, [])

    def test_first_login_401_has_a_sanitized_reason_and_stops_without_retry(self):
        scope = self.submit()["scope_sha256"]
        for payload, wanted in [
            ({"error": "authentication failed"}, "账号未初始化或凭据不匹配"),
            ({"error": "invalid csrf token"}, "请求校验失败"),
            ({"error": "private_marker"}, "原因未确认"),
            (b"private_marker", "原因未确认"),
        ]:
            with self.subTest(reason=wanted):
                self.received.clear()
                self.first_result = (401, payload)
                self.submit("--authorize", scope, "--execute", code=2)
                self.assertEqual(self.received, [("prepare", "1")])
                receipt = read_json(self.out / "preparation.json")
                self.assertFalse(receipt["ready"])
                (attempt,) = receipt["attempts"]
                self.assertEqual((attempt["http_status"], attempt["status"]), (401, "failed"))
                self.assertIsNone(attempt["session_row"])
                self.assertIn(wanted, attempt["reason"])
                self.assertIn("HTTP 401", self.summary)
                self.assertNotIn("private_marker", self.summary + str(receipt))
                self.assertFalse((self.out / "result").exists())
                self.assertFalse((self.out / ".private/accounts.csv").exists())

    def test_second_login_failure_is_recorded_without_business_or_retry(self):
        self.second_result = (302, {"message": "private_response"})
        scope = self.submit()["scope_sha256"]
        self.assertEqual(self.received, [])
        self.submit("--authorize", scope, "--execute", code=2)
        self.assertEqual(self.received, [("prepare", "1"), ("prepare", "2")])
        record = read_json(self.out / "preparation.json")
        self.assertEqual(record["scope_sha256"], scope)
        self.assertFalse(record["ready"])
        self.assertEqual(
            [(a["account_no"], a["http_status"], a["status"]) for a in record["attempts"]],
            [("1", 200, "ready"), ("2", 302, "failed")],
        )
        self.assertIn("T02", self.summary)
        self.assertIn("账号 2", self.summary)
        self.assertIn("待补", self.summary)
        self.assertNotIn("private_response", self.summary)
        self.assertNotIn(self.sessions[0], str(record))
        self.assertFalse((self.out / "plan.jmx").exists())
        self.assertFalse((self.out / "result").exists())

    def test_two_logins_require_two_unambiguous_results(self):
        scope = self.submit()["scope_sha256"]
        for data, reason in [
            ({"token": self.sessions[0]}, "会话重复"),
            ({"token": self.sessions[1], "username": self.users[0]["username"]}, "身份不符"),
            ({"token": "invalid\nrow"}, "可用的会话"),
            ({"token": self.sessions[1], "message": "登录失效"}, "登录失效"),
            ({"token": self.sessions[1], "success": False}, "未成功"),
            (b'{"token":"ambiguous_one","token":"ambiguous_two"}', "有效 JSON"),
        ]:
            with self.subTest(reason=reason):
                self.received.clear()
                self.second_result = (200, data)
                self.submit("--authorize", scope, "--execute", code=2)
                self.assertEqual(self.received, [("prepare", "1"), ("prepare", "2")])
                record = read_json(self.out / "preparation.json")
                self.assertFalse(record["ready"])
                self.assertIn(reason, record["attempts"][1]["reason"])
                self.assertIsNone(record["attempts"][1]["session_row"])
                self.assertNotIn(self.sessions[1], str(record))
                self.assertFalse((self.out / "plan.jmx").exists())
                self.assertFalse((self.out / "result").exists())

    def test_only_three_business_samples_and_two_independent_logins(self):
        self.submit("--execute", code=2)
        self.assertFalse(self.received)
        scope = self.submit()["scope_sha256"]
        self.assertFalse(self.received)
        self.submit("--authorize", scope, "--execute")
        self.assertEqual(self.received[:2], [("prepare", "1"), ("prepare", "2")])
        expected = [("T01", "guest"), ("T02", "1"), ("T02", "2")]
        self.assertCountEqual(self.received[2:], expected)
        self.assertEqual(self.order, [2, 1])
        preparation = self.out / "preparation.json"
        receipt = read_json(preparation)
        self.assertEqual(receipt["site"], "loopback")
        self.assertTrue(receipt["ready"])
        self.assertTrue(receipt["distinct_identities"])
        self.assertEqual(
            [(r["account_no"], r["session_row"], r["status"]) for r in receipt["attempts"]],
            [("1", "1", "ready"), ("2", "2", "ready")],
        )
        record = read_json(self.out / "result/execution.json")
        self.assertEqual(record["selection"], "ALL")
        self.assertTrue(record["passed"])
        self.assertEqual(record["preparation_sha256"], hashlib.sha256(preparation.read_bytes()).hexdigest())
        self.assertTrue(record["bindings_verified"])
        self.assertCountEqual(
            [(s["target"], s["intended_account_no"], s["account_no"]) for s in record["samples"]],
            [(target, user, user) for target, user in expected],
        )
        self.assertLessEqual(receipt["attempts"][1]["ended_at"], record["started_at"])
        with (self.out / "result/full.jtl").open(encoding="utf8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertCountEqual(
            [(r["label"][-4:-1], r["account_no"], r["success"]) for r in rows],
            [(target, user, "true") for target, user in expected],
        )
        stats = read_json(self.out / "report/statistics.json")
        self.assertEqual(
            {label: (data["sampleCount"], data["errorCount"]) for label, data in stats.items()},
            {"Total": (3, 0), "查询披萨语录 [T01]": (1, 0), "查询我的评分 [T02]": (2, 0)},
        )
        for path in self.out.rglob("*"):
            if path.is_file() and ".private" not in path.parts and not path.name.endswith(".private.log"):
                for marker in [b"synthetic_user_", b"fixture_only_", b"FixtureSession"]:
                    self.assertNotIn(marker, path.read_bytes(), path.name)

    def test_training_host_or_substring_in_fixed_addresses_allows_verified_handoff(self):
        host = "127.0.0.1"
        self.users[0]["password"] = host
        self.users[1]["password"] = host[:7]
        scope = self.submit()["scope_sha256"]
        self.submit("--authorize", scope, "--execute")
        record = read_json(self.out / "result/execution.json")
        self.assertTrue(record["redacted"] and record["handoff"])
        self.assertEqual(self.summary.count(self.origin), 3)
        self.assertIn(
            f'<stringProp name="HTTPSampler.domain">{host}</stringProp>',
            (self.out / "plan.jmx").read_text(encoding="utf8"),
        )
        checked = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", WRITER, "--verify", self.out],
            capture_output=True,
            encoding="utf8",
            timeout=30,
        )
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertCountEqual(
            self.received, [("prepare", "1"), ("prepare", "2"), ("T01", "guest"), ("T02", "1"), ("T02", "2")]
        )

    def test_training_host_is_still_private_in_titles_headers_and_plan_comments(self):
        host = "127.0.0.1"
        self.users[0]["password"] = host
        self.users[1]["password"] = host[:7]
        clean = self.source.read_text(encoding="utf8")
        for modified in (
            clean.replace("查询披萨语录", f"查询 {host}"),
            clean.replace("curl ", f"curl -H 'X-Note: {host[:7]}' ", 1),
        ):
            self.source.write_text(modified, encoding="utf8")
            blocked = self.submit(code=2)
            self.assertTrue(any("T01" in e and "私有凭据" in e for e in blocked["errors"]))
            self.assertFalse(self.received)

        # A matching address in a comment must fail the privacy check independently of the version check.
        self.source.write_text(clean, encoding="utf8")
        scope = self.submit()["scope_sha256"]
        self.plan_note = self.origin + "/api/quotes"
        self.submit("--authorize", scope, "--execute", code=1)
        record = read_json(self.out / "result/execution.json")
        self.assertFalse(record["redacted"])
        self.assertFalse(record["handoff"])
        self.assertIn("脱敏", self.summary)
        self.assertNotIn(host, self.summary)

    def test_swapped_session_rows_block_handoff_even_when_report_has_zero_errors(self):
        scope = self.submit()["scope_sha256"]
        self.swap_receipt = True
        self.submit("--authorize", scope, "--execute", code=1)
        record = read_json(self.out / "result/execution.json")
        self.assertFalse(record["bindings_verified"])
        self.assertFalse(record["passed"])
        self.assertEqual([s["success"] for s in record["samples"]], [True, True, True])
        self.assertEqual(read_json(self.out / "report/statistics.json")["Total"]["errorCount"], 0)
        self.assertIn("暂不可交接", self.summary)
        self.assertIn("身份绑定", self.summary)
        self.assertIn("重新", self.summary)

    def test_disconnect_during_second_preparation_is_unknown_and_never_retried(self):
        self.second_result = None
        scope = self.submit()["scope_sha256"]
        self.submit("--authorize", scope)
        grant = self.out / "preflight.json"
        self.submit("--approval", grant, "--execute", code=2)
        self.assertEqual(self.received, [("prepare", "1"), ("prepare", "2")])
        receipt = read_json(self.out / "preparation.json")
        self.assertEqual(receipt["attempts"][1]["status"], "unknown")
        self.assertIn("连接断开", self.summary)
        self.assertIn("服务端结果未知", self.summary)
        self.assertFalse((self.out / "result").exists())

        # The scope was authorized, but the interrupted login may already have taken effect.
        failed = self.out
        self.submit("--approval", grant, "--execute", code=2)
        self.assertIn("登录", self.summary)
        blocked = self.submit("--approval", failed / "preflight.json", "--execute", code=2)
        self.assertFalse(blocked["authorized"])
        self.assertIn("重发", self.summary)
        self.assertEqual(self.received, [("prepare", "1"), ("prepare", "2")])
        self.assertFalse((self.out / "preparation.json").exists())

    def test_single_rating_diagnosis_reuses_both_rows_without_another_login(self):
        scope = self.submit()["scope_sha256"]
        self.submit("--authorize", scope)
        self.assertEqual(self.received, [])
        self.submit("--approval", self.out / "preflight.json", "--execute")
        self.assertEqual(len(self.received), 5)
        self.received.clear()
        assert JMETER
        cmd: list[str | Path] = [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            WRITER,
            "--jmeter",
            JMETER,
            "--from-run",
            self.out,
            "--diagnose",
            "T02",
            "--out",
            self.root / "diagnosis",
            "--approval",
            self.out / "preflight.json",
            "--execute",
        ]
        result = subprocess.run(cmd, capture_output=True, encoding="utf8", timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertCountEqual(self.received, [("T02", "1"), ("T02", "2")])
        self.assertIn("暂不可交接", result.stdout)
        self.assertFalse((self.root / "diagnosis/preparation.json").exists())
        rows = self.out / ".private/accounts.csv"
        rows.write_bytes(rows.read_bytes() + b"\n")
        blocked = subprocess.run(cmd, capture_output=True, encoding="utf8", timeout=30)
        self.assertEqual(blocked.returncode, 2)
        self.assertEqual(len(self.received), 2)

    def test_existing_authorized_sessions_at_other_sites_do_not_trigger_login(self):
        accounts = self.root / "existing.csv"
        accounts.write_text(
            "cookie\n" + "".join("qp_user_token=" + row + "\n" for row in self.sessions), encoding="utf8"
        )
        self.options = [
            "--guest-target",
            "T01",
            "--login-target",
            "T02",
            "--accounts",
            accounts,
            "--rule",
            "T01=quotes",
            "--rule",
            "T02=ratings",
        ]
        scope = self.submit()["scope_sha256"]
        self.submit("--authorize", scope, "--execute")
        self.assertCountEqual(self.received, [("T01", "guest"), ("T02", "1"), ("T02", "2")])
        self.assertFalse((self.out / "preparation.json").exists())

    def test_english_expiry_in_either_order_stops_preparation_without_echoing_values(self):
        scope = self.submit()["scope_sha256"]
        for hint in ("Invalid session", "Session invalid", "Expired token", "Token has expired"):
            with self.subTest(hint=hint):
                self.received.clear()
                self.second_result = (200, {"token": "Q9vZ", "messages": [hint + " Q9vZ"]})
                self.submit("--authorize", scope, "--execute", code=2)
                self.assertEqual(self.received, [("prepare", "1"), ("prepare", "2")])
                receipt = read_json(self.out / "preparation.json")
                self.assertFalse(receipt["ready"])
                self.assertIn("登录失效", self.summary)
                self.assertNotIn("Q9vZ", self.summary + str(receipt))
                self.assertFalse((self.out / "result").exists())

    def test_nested_expiry_uses_decoded_values_and_ignores_object_keys(self):
        scope = self.submit()["scope_sha256"]
        for case in read_json(Path(__file__).with_name("r1_login_hints.json")):
            with self.subTest(messages=case["messages"]):
                self.received.clear()
                self.second_result = (200, {"token": self.sessions[1], "messages": case["messages"]})
                self.submit("--authorize", scope, "--execute", code=2 if case["expired"] else 0)
                receipt = read_json(self.out / "preparation.json")
                self.assertEqual(receipt["ready"], not case["expired"])
                self.assertNotIn("PRIVATE_BODY", self.summary + str(receipt))
                self.assertNotIn(self.sessions[1], self.summary + str(receipt))
                if case["expired"]:
                    self.assertIn("登录失效", self.summary)
                    self.assertEqual(self.received, [("prepare", "1"), ("prepare", "2")])
                    self.assertFalse((self.out / "result").exists())
                else:
                    self.assertCountEqual(self.received[2:], [("T01", "guest"), ("T02", "1"), ("T02", "2")])

    def test_malformed_login_json_and_expired_login_never_start_a_batch(self):
        scope = self.submit()["scope_sha256"]
        for data in (
            b'{"token":"FixtureSessionBravo","other":NaN}',
            {"token": self.sessions[1], "message": "会话已过期"},
        ):
            with self.subTest(kind=type(data).__name__):
                self.received.clear()
                self.second_result = (200, data)
                self.submit("--authorize", scope, "--execute", code=2)
                self.assertEqual(self.received, [("prepare", "1"), ("prepare", "2")])
                self.assertFalse(read_json(self.out / "preparation.json")["ready"])
                self.assertFalse((self.out / "result").exists())


if __name__ == "__main__":
    unittest.main()
