"""R1 #4. Open a Writer-verified plan directly and observe only loopback traffic."""

import csv
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

from test_r1_run import JMETER, WRITER


HERE = Path(__file__).resolve().parent
GUEST = ("/api/quotes", "guest")
USERS = [("/api/ratings", "1"), ("/api/ratings", "2")]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(JMETER and shutil.which("java"), "需要 JMeter 5.6.3 和 Java")
class Selection(unittest.TestCase):
    def setUp(self):
        if root := os.environ.get("TPS_SELECTION_EVIDENCE"):
            self.root = Path(root) / self._testMethodName
            self.root.mkdir(parents=True)
        else:
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            self.root = Path(tmp.name)
        self.received = []
        self.gui_cases = {}
        marker = self.root / "gui/active"

        class Receiver(BaseHTTPRequestHandler):
            def log_message(handler, *args):
                pass

            def do_GET(handler):
                cookies = tuple(handler.headers.get_all("Cookie") or [])
                who = {(): "guest", ("sid=fixture1",): "1", ("sid=fixture2",): "2"}.get(cookies, "unknown")
                self.received.append((handler.path, who))
                if marker.is_file():
                    case = marker.read_text(encoding="ascii")
                    self.gui_cases.setdefault(case, []).append((handler.path, who))
                body = b'{"quotes":["ok"]}' if handler.path == GUEST[0] else b'{"ratings":[]}'
                handler.send_response(200)
                handler.send_header("Content-Type", "application/json")
                handler.send_header("Content-Length", str(len(body)))
                handler.end_headers()
                handler.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        source = self.root / "batch.md"
        source.write_text(
            f"查询披萨语录\ncurl '{base}/api/quotes'\n查询我的评分\ncurl '{base}/api/ratings'\n",
            encoding="utf8",
        )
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
            "--guest-target",
            "T01",
            "--login-target",
            "T02",
            "--accounts-stdin",
            "--rule",
            "T01=quotes",
            "--rule",
            "T02=ratings",
        ]

        def submit(out, *flags):
            process = subprocess.run(
                [*args, "--out", out, *flags],
                cwd=self.root,
                capture_output=True,
                timeout=150,
                input="cookie\nsid=fixture1\nsid=fixture2\n",
                encoding="utf8",
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)

        submit("review")
        self.assertFalse(self.received)
        scope = json.loads((self.root / "review/preflight.json").read_text(encoding="utf8"))
        submit("本轮", "--execute", "--authorize", scope["scope_sha256"])
        self.assertCountEqual(self.received, [GUEST, *USERS])
        self.plan = self.root / "本轮/plan.jmx"
        self.digest = sha(self.plan)
        record = json.loads((self.plan.parent / "result/execution.json").read_text(encoding="utf8"))
        self.assertEqual(record["sha256_before"], self.digest)
        self.assertEqual(record["sha256_after"], self.digest)
        self.home = Path(JMETER).resolve().parents[1]
        self.observations = [
            dict(case="Writer", expected=[GUEST, *USERS], actual=list(self.received), sha256=self.digest)
        ]
        self.addCleanup(self.save)

    def save(self):
        (self.root / "observations.json").write_text(
            json.dumps(self.observations, ensure_ascii=False, indent=2),
            encoding="utf8",
        )

    def observe(self, case, start, expected):
        actual = self.received[start:]
        current = sha(self.plan)
        self.observations.append(dict(case=case, expected=expected, actual=actual, sha256=current))
        self.assertEqual(current, self.digest)
        self.assertCountEqual(actual, expected, case)

    def cli(self, case, target, expected, reason=None, accounts=2):
        out = self.root / case
        out.mkdir()
        command = [
            "java",
            "-Dfile.encoding=UTF-8",
            "-Djava.awt.headless=true",
            "-jar",
            self.home / "bin/ApacheJMeter.jar",
            "-n",
            "-t",
            self.plan,
            "-j",
            "jmeter.log",
            "-l",
            "result.jtl",
            "-Jjmeterengine.nongui.port=0",
            "-Jjmeter.exit.check.pause=0",
            f"-Jaccounts={accounts}",
            "-Jsample_variables=account_no",
        ]
        if target is not None:
            command.append("-Jtarget=" + target)
        start = len(self.received)
        process = subprocess.run(command, cwd=out, capture_output=True, timeout=60)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.observe(case, start, expected)
        log = (out / "jmeter.log").read_text(encoding="utf8")
        if reason:
            self.assertIn(reason, log)
        if reason != "File accounts.csv must exist and be readable":
            self.assertNotIn(" ERROR ", log)
        with (out / "result.jtl").open(encoding="utf-8-sig", newline="") as stream:
            samples = [
                (row["label"], row["account_no"], row["responseCode"], row["success"])
                for row in csv.DictReader(stream)
            ]
        self.assertCountEqual(
            samples,
            [
                ("查询披萨语录 [T01]" if path == GUEST[0] else "查询我的评分 [T02]", who, "200", "true")
                for path, who in expected
            ],
        )

    @unittest.skipUnless(shutil.which("javac"), "需要完整 JDK 以隔离 GUI 偏好")
    def test_gui_and_cli_select_on_same_verified_file(self):
        proof = [
            self.plan.parent / path
            for path in ("result/execution.json", "result/full.jtl", "report/statistics.json")
        ]
        before = list(map(sha, proof))
        start = len(self.received)
        out = self.root / "gui"
        out.mkdir()
        hosts = out / "hosts"
        hosts.write_text(f"127.0.0.1 localhost {socket.gethostname()}\n", encoding="utf8")
        subprocess.run(
            ["javac", "-encoding", "UTF-8", "-d", out, HERE / "MemoryPreferences.java"],
            check=True,
            cwd=out,
            timeout=30,
        )
        cp = os.pathsep.join(
            map(str, [out, self.home / "lib/*", self.home / "lib/ext/*", self.home / "bin/ApacheJMeter.jar"])
        )
        command = [
            "java",
            "-Dfile.encoding=UTF-8",
            "-Djava.util.prefs.PreferencesFactory=MemoryPreferences",
            "-Djdk.net.hosts.file=" + str(hosts),
            "-Dlog4j.configurationFile=" + str(self.home / "bin/log4j2.xml"),
            "-Djmeter.logfile=" + str(out / "gui.log"),
            "-cp",
            cp,
            "groovy.ui.GroovyMain",
            HERE / "r1_selection_gui.groovy",
            self.home,
            self.plan,
        ]
        process = subprocess.run(
            command,
            cwd=out,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=100,
            encoding="utf8",
            errors="replace",
        )
        (out / "gui.txt").write_text(process.stdout, encoding="utf8")
        self.assertEqual(process.returncode, 0, process.stdout[:4600])
        expected = {
            "initial": [],
            "all": [GUEST, *USERS],
            "blank": [],
            "guest": [GUEST],
            "login": USERS,
            "restored": [],
            "invalid": [],
            "numeric": [],
            "again": [GUEST, *USERS],
            "cleared": [],
            "renamed": USERS,
            "duplicate": [],
            "deselected": [],
        }
        self.assertCountEqual(self.received[start:], [row for rows in expected.values() for row in rows])
        for case, wanted in expected.items():
            actual = self.gui_cases.get(case, [])
            self.observations.append(
                dict(case="GUI-" + case, expected=wanted, actual=actual, sha256=sha(self.plan))
            )
            self.assertCountEqual(actual, wanted, case)
            self.assertIn(f"END {case} {self.digest}", process.stdout)
        self.assertEqual(sha(self.plan), self.digest)
        log = (out / "gui.log").read_text(encoding="utf8")
        self.assertEqual(log.count("TPS_MISSING"), 5)
        self.assertEqual(log.count("TPS_BAD_LAYOUT"), 1)
        self.assertEqual(log.count("TPS_INVALID"), 2)
        self.assertNotIn(" ERROR ", log)

        (out / "active").unlink()
        self.cli("all", "ALL", [GUEST, *USERS])
        self.cli("guest", "T01", [GUEST])
        self.cli("login", "T02", USERS)
        self.cli("initial", None, [], "TPS_MISSING")
        self.cli("blank", "", [], "TPS_MISSING")
        self.cli("invalid", "T99", [], "TPS_INVALID")
        self.cli("one-account", "T02", USERS[:1], accounts=1)
        self.assertEqual(list(map(sha, proof)), before)

    def test_login_requires_distinct_complete_account_rows(self):
        for case, body in [
            ("invalid-row", "not-a-cookie\nsid=fixture2"),
            ("duplicate", "sid=one; k=2\nk=2; sid=one"),
            ("too-few", "sid=fixture1"),
        ]:
            with self.subTest(case=case):
                (self.plan.parent / ".private/accounts.csv").write_bytes(f"cookie\n{body}\n".encode())
                self.cli(case, "T02", [], "TPS_BAD_ACCOUNTS")

    def test_missing_mixed_plan_csv_blocks_authenticated_requests(self):
        (self.plan.parent / ".private/accounts.csv").rename(self.root / "offline.csv")
        self.cli("login", "T02", [], "File accounts.csv must exist and be readable")


if __name__ == "__main__":
    unittest.main()
