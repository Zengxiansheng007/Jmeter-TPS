"""Public execution boundary with a hand-written plan and a bounded loopback receiver."""

from datetime import datetime, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import tempfile
import unittest
import uuid
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/jmeter-runner/scripts"))

from executor import Execution
from preflight import make_plan


def local_jmx(port):
    def sampler(name, method, path):
        return f"""
        <HTTPSamplerProxy testname="{name}" testclass="HTTPSamplerProxy" guiclass="HttpTestSampleGui">
          <stringProp name="HTTPSampler.method">{method}</stringProp>
          <stringProp name="HTTPSampler.path">{path}</stringProp>
          <boolProp name="HTTPSampler.follow_redirects">true</boolProp>
          <elementProp name="HTTPsampler.Arguments" elementType="Arguments">
            <collectionProp name="Arguments.arguments"/>
          </elementProp>
        </HTTPSamplerProxy>
        <hashTree>
          <JSONPathAssertion testclass="JSONPathAssertion" guiclass="JSONPathAssertionGui" testname="业务成功">
            <stringProp name="JSON_PATH">$.ok</stringProp>
            <stringProp name="EXPECTED_VALUE">true</stringProp>
            <boolProp name="JSONVALIDATION">true</boolProp>
            <boolProp name="ISREGEX">false</boolProp>
          </JSONPathAssertion><hashTree/>
        </hashTree>"""

    return f"""<jmeterTestPlan version="1.2" properties="5.0" jmeter="5.6.3"><hashTree>
    <TestPlan testclass="TestPlan" guiclass="TestPlanGui" testname="手写计划"/><hashTree>
      <ThreadGroup testclass="ThreadGroup" guiclass="ThreadGroupGui" testname="查询">
        <intProp name="ThreadGroup.num_threads">5</intProp>
        <stringProp name="ThreadGroup.on_sample_error">continue</stringProp>
        <elementProp name="ThreadGroup.main_controller" elementType="LoopController">
          <stringProp name="LoopController.loops">1</stringProp>
        </elementProp>
      </ThreadGroup>
      <hashTree>
        <ConfigTestElement testclass="ConfigTestElement" guiclass="HttpDefaultsGui" testname="默认地址">
          <stringProp name="HTTPSampler.protocol">http</stringProp>
          <stringProp name="HTTPSampler.domain">127.0.0.1</stringProp>
          <stringProp name="HTTPSampler.port">{port}</stringProp>
        </ConfigTestElement><hashTree/>
        <CSVDataSet testclass="CSVDataSet" guiclass="TestBeanGUI" testname="本地数据">
          <stringProp name="filename">values.csv</stringProp>
          <stringProp name="variableNames">key</stringProp>
          <boolProp name="recycle">true</boolProp>
          <stringProp name="delimiter">,</stringProp>
        </CSVDataSet><hashTree/>
        <ConstantTimer guiclass="ConstantTimerGui" testclass="ConstantTimer" testname="节流">
          <stringProp name="ConstantTimer.delay">150</stringProp>
        </ConstantTimer><hashTree/>
        {sampler('查询', 'GET', '/read/${key}')}
        {sampler('PRIVATE_MARKER', 'POST', '/post')}
      </hashTree>
    </hashTree></hashTree></jmeterTestPlan>"""


requires_jmeter = unittest.skipUnless(
    os.environ.get("JAVA_HOME") and (os.environ.get("JMETER_HOME") or shutil.which("jmeter")),
    "local JMeter 5.6.3 and JDK required",
)


class ExecutorTests(unittest.TestCase):
    def listen(self, *, fail=None, redirect=None, stall=None):
        self.requests = []

        class Receiver(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(handler):
                self.requests.append((handler.command, handler.path, datetime.now(timezone.utc)))
                if stall is not None and not stall.wait(4):
                    return
                handler.send_response(302 if redirect == handler.path else 200)
                if redirect == handler.path:
                    handler.send_header("Location", "/must-not-follow")
                handler.send_header("Content-Type", "application/json")
                handler.end_headers()
                handler.wfile.write(json.dumps({"ok": handler.path != fail}).encode("ascii"))

            do_POST = do_GET

        server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def setUp(self):
        root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        root.mkdir()
        self.addCleanup(shutil.rmtree, root)
        self.source = root / "local.jmx"
        self.data = root / "values.csv"
        self.data.write_text("item\n", encoding="utf-8")
        self.batch = root / "output" / "batch-01"
        self.batch.mkdir(parents=True)

    def plan(self, port=1, **changes):
        self.source.write_text(local_jmx(port), encoding="utf-8")
        options = dict(selected=["T01"], repeatable=["T01"], start=1, end=2,
                       duration=2, ramp=1, origin=f"http://127.0.0.1:{port}",
                       output=str(self.batch.parent))
        return make_plan(self.source, {**options, **changes})

    def test_approval_binds_this_plan_and_output_before_any_launch(self):
        port = self.listen()
        plan = self.plan(port)
        for approval in (None, "", "yes", self.plan(port, end=3)["digest"]):
            with self.assertRaisesRegex(ValueError, "批准"):
                Execution(plan, approval, self.batch)
        with self.assertRaisesRegex(ValueError, "目录"):
            Execution(plan, plan["digest"], self.batch.parent.parent / "elsewhere")
        plan["limits"]["target_runs"] += 1
        with self.assertRaisesRegex(ValueError, "预算.*确认"):
            Execution(plan, plan["digest"], self.batch)
        self.assertEqual(list(self.batch.iterdir()), [])
        self.assertEqual(self.requests, [])

    def test_each_launch_checks_current_dependencies_and_permitted_scope(self):
        plan = self.plan(start=50, end=250)
        run = Execution(plan, plan["digest"], self.batch).run
        for args in (("T02", "trial", 1), ("T01", "trial", 2), ("T01", "trial", True),
                     ("T01", "probe", 1), ("T01", "coarse", 50), ("T01", "fine", 300)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                run(*args)
        self.data.write_text("changed\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "依赖.*变更"):
            run("T01", "trial", 1)
        self.data.write_text("item\n", encoding="utf-8")
        self.source.write_text(local_jmx(2), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重新"):
            run("T01", "trial", 1)
        self.assertEqual(list(self.batch.iterdir()), [])

    def test_start_failure_retains_copy_marks_missing_artifacts_and_closes_gate(self):
        plan = self.plan()
        run = Execution(plan, plan["digest"], self.batch, self.batch / "PRIVATE_MARKER").run
        trial = run("T01", "trial", 1)
        self.assertEqual((trial["status"], trial["scope"]), ("unknown", "batch"))
        self.assertIn("启动", trial["reason"])
        self.assertIn("result.jtl", trial["missing"])
        self.assertIn("report/index.html", trial["missing"])
        self.assertNotIn("PRIVATE_MARKER", json.dumps(trial))
        directory = self.batch / trial["directory"]
        self.assertTrue((directory / "plan.jmx").is_file())
        self.assertEqual(json.loads((directory / "stage.json").read_text(encoding="utf-8")), trial)
        with self.assertRaises(ValueError):
            run("T01", "coarse", 1)
        with self.assertRaises(ValueError):
            run("T01", "trial", 1)

    @requires_jmeter
    def test_approved_trial_sends_one_target_and_keeps_its_native_evidence(self):
        plan = self.plan(self.listen(), start=50, end=250, thresholds={"min_samples": 5})
        run = Execution(plan, plan["digest"], self.batch).run
        trial = run("T01", "trial", 1, deadline=time.monotonic() + 25)
        self.assertEqual(trial["status"], "passed", trial)
        self.assertEqual(trial["samples"], 1)
        self.assertEqual(trial["active_threads"], [1])
        self.assertIsNone(trial["planned_duration"])
        self.assertEqual(trial["directory"], "T01_查询/01_trial_1")
        index = (self.batch / trial["directory"] / trial["report"]).read_text(encoding="utf-8")
        for key in ("sample_start", "sample_end"):
            self.assertRegex(trial[key], r"^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}$")
            self.assertIn(f'<td>"{trial[key]}"</td>', index)
        self.assertEqual(trial["missing"], [])
        self.assertEqual(trial["report"], "report/index.html")
        (event,) = self.requests
        self.assertEqual(event[:2], ("GET", "/read/item"))
        self.assertLess(datetime.fromisoformat(trial["approved_at"]), event[2])
        self.assertLess(event[2], datetime.fromisoformat(trial["ended_at"]))
        self.assertNotIn("PRIVATE_MARKER", json.dumps(trial))

        with self.assertRaisesRegex(ValueError, "并发"):
            run("T01", "fine", 300)

        def interrupt():
            raise KeyboardInterrupt

        # Verify the chosen 125-thread copy offline. Never apply that load in this test.
        stopped = run("T01", "fine", 125, stop=interrupt)
        self.assertEqual(stopped["stop_code"], "user")
        self.assertIsNone(stopped["started_at"])
        copy = ET.parse(self.batch / stopped["directory"] / "plan.jmx")
        self.assertEqual(copy.findtext(".//*[@name='ThreadGroup.num_threads']"), "125")
        self.assertEqual(len(self.requests), 1)

    @requires_jmeter
    def test_failed_business_assertion_on_http_200_blocks_all_formal_runs(self):
        plan = self.plan(self.listen(fail="/post"), selected=["T02"], repeatable=["T02"])
        run = Execution(plan, plan["digest"], self.batch).run
        result = run("T02", "trial", 1)
        with self.assertRaises(ValueError):
            run("T02", "coarse", 1)
        self.assertEqual([r[:2] for r in self.requests], [("POST", "/post")])
        self.assertEqual((result["status"], result["scope"]), ("failed", "target"), result)
        self.assertIn("业务断言", result["reason"])
        self.assertEqual(result["samples"], 1)
        self.assertNotIn("PRIVATE_MARKER", json.dumps(result))
        self.assertEqual(result["missing"], [])

    @requires_jmeter
    def test_redirect_does_not_send_another_request(self):
        plan = self.plan(self.listen(redirect="/read/item"))
        result = Execution(plan, plan["digest"], self.batch).run("T01", "trial", 1)
        self.assertEqual([r[:2] for r in self.requests], [("GET", "/read/item")])
        self.assertEqual(result["status"], "failed")
        self.assertIn("请求", result["reason"])

    @requires_jmeter
    def test_formal_and_repeat_are_independent_full_runs_of_only_the_approved_target(self):
        # Leave room for thread ramp and HTTP client startup before checking >1 s of traffic.
        plan = self.plan(self.listen(), selected=["T01", "T02"], repeatable=["T01", "T02"], duration=3)
        original = self.source.read_bytes()
        run = Execution(plan, plan["digest"], self.batch).run
        self.assertEqual(run("T01", "trial", 1)["status"], "passed")
        previous = None
        for phase in ("coarse", "repeat"):
            before = len(self.requests)
            lines = []
            stage = run("T01", phase, 2, on_summary=lines.append, deadline=time.monotonic() + 25)
            self.assertTrue(any(line.startswith("summary ") for line in lines))
            self.assertEqual(stage["status"], "compliant", stage)
            self.assertEqual(stage["planned_duration"], 3)
            self.assertTrue(stage["active_threads"])
            self.assertTrue(stage["sample_start"] <= stage["sample_end"])
            self.assertNotEqual(stage["directory"], previous)
            previous = stage["directory"]
            directory = self.batch / stage["directory"]
            tree = ET.parse(directory / "plan.jmx")
            self.assertEqual(tree.findtext(".//*[@name='ThreadGroup.num_threads']"), "2")
            self.assertEqual(tree.findtext(".//*[@name='ThreadGroup.ramp_time']"), "1")
            self.assertEqual(tree.findtext(".//*[@name='ThreadGroup.duration']"), "3")
            events = self.requests[before:]
            self.assertGreater((events[-1][2] - events[0][2]).total_seconds(), 1)
            self.assertEqual({r[:2] for r in events}, {("GET", "/read/item")})
            self.assertEqual(stage["missing"], [])
            stats = json.loads((directory / "report/statistics.json").read_text(encoding="utf-8"),
                               parse_float=Decimal)["查询"]
            self.assertEqual(stage["samples"], stats["sampleCount"])
            self.assertEqual(Decimal(stage["tps"]), stats["throughput"])
            self.assertEqual(Decimal(stage["p95_ms"]), stats["pct2ResTime"])
        self.assertEqual(self.source.read_bytes(), original)

    def test_hard_deadline_already_over_cannot_even_start_the_trial(self):
        plan = self.plan(self.listen())
        stage = Execution(plan, plan["digest"], self.batch).run(
            "T01", "trial", 1, deadline=time.monotonic() - 1,
        )
        self.assertIsNone(stage["started_at"])
        self.assertEqual((stage["status"], stage["stop_code"]), ("stopped", "deadline"))
        self.assertEqual(self.requests, [])

    @requires_jmeter
    def test_silent_child_is_stopped_on_user_signal_and_actual_end_is_recorded(self):
        stall = threading.Event()
        plan = self.plan(self.listen(stall=stall))
        run = Execution(plan, plan["digest"], self.batch).run
        lines = []
        trial = run("T01", "trial", 1, on_summary=lines.append,
                    stop=lambda: "user" if self.requests else None, deadline=time.monotonic() + 20)
        self.assertEqual((trial["status"], trial["stop_code"], trial["scope"]), ("stopped", "user", "batch"))
        self.assertTrue(any("Starting standalone test" in line for line in lines))
        self.assertEqual(len(self.requests), 1)
        requested = datetime.fromisoformat(trial["stop_requested_at"])
        self.assertLess((requested - self.requests[0][2]).total_seconds(), 2)
        self.assertLessEqual(requested, datetime.fromisoformat(trial["ended_at"]))
        self.assertIsNone(trial["tps"])

    @requires_jmeter
    def test_exit_zero_is_insufficient_without_one_exact_sample_and_clean_engine_finish(self):
        # Replay possible JVM outputs at the external process boundary; never launch a sampler.
        header = "timeStamp,elapsed,label,responseCode,success\n"
        good = "1712345000000,9,查询,200,true\n"
        default_log = (
            "INFO o.a.j.t.ThreadGroup: Starting thread group... number=1 threads=1 ramp-up=0 delayedStart=false\n"
            "INFO o.a.j.t.JMeterThread: Thread started: 查询 1-1\n"
            "INFO o.a.j.t.JMeterThread: Thread is done: 查询 1-1\n"
            "INFO o.a.j.t.JMeterThread: Thread finished: 查询 1-1\n"
            "INFO o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test\n"
        )
        real_process = subprocess.Popen

        def simulated(command, **kwargs):
            directory = Path(kwargs["cwd"])
            if "-n" in command:
                (directory / "result.jtl").write_text(header + samples, encoding="utf-8")
                (directory / "jmeter.log").write_text(log, encoding="utf-8")
            return real_process([sys.executable, "-B", "-c", "pass"], **kwargs)

        for samples, log, reason in (
            ("", default_log, "零样本"),
            (good * 2, default_log, "多样本"),
            (good.replace("查询", "其他"), default_log, "目标"),
            (good, "ERROR o.a.j.t.JMeterThread: Test failed!\n" + default_log, "引擎"),
            (good, "", "完整"),
        ):
            with self.subTest(reason=reason), patch("subprocess.Popen", simulated):
                plan = self.plan()
                run = Execution(plan, plan["digest"], self.batch.parent / reason).run
                result = run("T01", "trial", 1)
                self.assertNotEqual(result["status"], "passed")
                self.assertIn(reason, result["reason"])
                with self.assertRaises(ValueError):
                    run("T01", "coarse", 1)

    @requires_jmeter
    def test_copy_and_relative_csv_are_bound_again_immediately_before_launch(self):
        port = self.listen()
        for variant in ("copy", "csv"):
            plan = self.plan(port)
            batch = self.batch.parent / variant
            run = Execution(plan, plan["digest"], batch).run

            def edit_before_launch():
                path = batch / "T01_查询/01_trial_1"
                if (path / "plan.jmx").is_file():
                    if variant == "csv":
                        self.data.write_text("other\n", encoding="utf-8")
                    else:
                        with (path / "plan.jmx").open("a", encoding="utf-8") as output:
                            output.write("\n<!-- modified -->\n")

            with self.subTest(variant=variant), self.assertRaisesRegex(ValueError, "确认"):
                run("T01", "trial", 1, stop=edit_before_launch)
        self.assertEqual(self.requests, [])

    @requires_jmeter
    def test_exhausted_csv_finishes_early_even_if_jmeter_produces_a_valid_report(self):
        options = self.plan(self.listen())["options"]
        self.source.write_text(self.source.read_text(encoding="utf-8").replace(
            '<boolProp name="recycle">true</boolProp>',
            '<boolProp name="recycle">false</boolProp><boolProp name="stopThread">true</boolProp>',
        ), encoding="utf-8")
        plan = make_plan(self.source, options)
        run = Execution(plan, plan["digest"], self.batch).run
        self.assertEqual(run("T01", "trial", 1)["status"], "passed")
        stage = run("T01", "coarse", 1)
        self.assertEqual(stage["status"], "invalid", stage)
        self.assertIn("提前结束", stage["reason"])
        self.assertEqual(stage["report"], "report/index.html")
        self.assertIsNone(stage["tps"])
        with self.assertRaises(ValueError):
            run("T01", "repeat", 1)

    @requires_jmeter
    def test_launch_os_failure_and_user_interrupt_during_preparation_preserve_audit(self):
        real_process = subprocess.Popen

        def fail_java(command, **kwargs):
            if "-n" in command or isinstance(fault, KeyboardInterrupt):
                raise fault
            return real_process([sys.executable, "-B", "-c", "pass"], **kwargs)

        for fault, reason in ((OSError("PRIVATE_MARKER"), "启动"), (KeyboardInterrupt(), "用户")):
            with self.subTest(reason=reason), patch("subprocess.Popen", fail_java):
                plan = self.plan()
                stage = Execution(plan, plan["digest"], self.batch.parent / reason).run("T01", "trial", 1)
                self.assertEqual(stage["scope"], "batch")
                self.assertIn(reason, stage["reason"])
                self.assertIsNone(stage["started_at"])
                self.assertNotIn("PRIVATE_MARKER", json.dumps(stage))

    @requires_jmeter
    def test_budget_expires_during_execution_without_waiting_for_a_summary(self):
        plan = self.plan(self.listen(stall=threading.Event()))
        run = Execution(plan, plan["digest"], self.batch).run
        deadline = time.monotonic() + 4
        stage = run("T01", "trial", 1, deadline=deadline)
        self.assertEqual((stage["status"], stage["stop_code"]), ("stopped", "deadline"))
        self.assertIsNotNone(stage["started_at"])
        self.assertLessEqual(stage["stop_requested_at"], stage["ended_at"])
        self.assertLess(time.monotonic(), deadline + 3)
        self.assertLessEqual(len(self.requests), 1)

    @requires_jmeter
    def test_timer_and_deadline_may_end_the_same_worker_but_cannot_cover_another(self):
        from test_runner_native import NativeStage

        # Reproduce the two JMeter 5.6.3 messages emitted at the timer boundary.
        def worker(tid, message, level="INFO"):
            return f"{level} [tid={tid}] o.a.j.t.JMeterThread: {message}\n"

        def events(threads, end):
            starts = "".join(worker(48 + i, f"Thread started: 查询 1-{i}") for i in range(1, threads + 1))
            finishes = "".join(worker(48 + i, f"Thread finished: 查询 1-{i}") for i in range(1, threads + 1))
            return (f"INFO o.a.j.t.ThreadGroup: Starting thread group... number=1 threads={threads} ramp-up=0 "
                    f"delayedStart=false\n{starts}{end}{finishes}"
                    "INFO o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test\n"
                    f"INFO [tid=40] o.a.j.r.Summariser: summary = {threads} in 00:00:01 = 1.0/s "
                    "Avg: 9 Min: 9 Max: 9 Err: 0 (0.00%)\n")

        trial_log = events(1, worker(49, "Thread is done: 查询 1-1"))
        timer = worker(49, "The delay would be longer than the scheduled period, so stop thread now.", "DEBUG")
        first = worker(49, "Stopping because end time detected by thread: 查询 1-1")
        second = worker(50, "Stopping because end time detected by thread: 查询 1-2")
        real_process = subprocess.Popen

        def replay(command, **kwargs):
            if "-n" in command:
                fixture = NativeStage()
                fixture.stage = Path(kwargs["cwd"])
                trial = "trial" in fixture.stage.name
                fixture.report(samples=1 if trial else threads, error=0)
                header = "timeStamp,elapsed,label,responseCode,success\n"
                sample = "1712345000000,9,查询,200,true\n"
                (fixture.stage / "result.jtl").write_text(header + sample * (1 if trial else threads), encoding="utf-8")
                (fixture.stage / "jmeter.log").write_text(trial_log if trial else formal, encoding="utf-8")
            return real_process([sys.executable, "-B", "-c", "pass"], **kwargs)

        hundred = "".join(
            worker(48 + i, "The delay would be longer than the scheduled period, so stop thread now.", "DEBUG")
            + worker(48 + i, f"Stopping because end time detected by thread: 查询 1-{i}")
            for i in range(1, 101)
        )
        for threads, formal, expected in (
            (100, events(100, hundred), "compliant"),
            (2, events(2, timer + first + second), "compliant"),
            (2, events(2, timer + first), "invalid"),
            (2, events(2, first + second.replace("查询 1-2", "查询 1-1")), "unknown"),
            (2, events(2, first + second).replace("[tid=49] ", ""), "unknown"),
        ):
            with self.subTest(threads=threads, expected=expected), patch("subprocess.Popen", replay):
                plan = self.plan(start=threads, end=threads, ramp=0)
                batch = self.batch.parent / uuid.uuid4().hex
                run = Execution(plan, plan["digest"], batch).run
                self.assertEqual(run("T01", "trial", 1)["status"], "passed")
                stage = run("T01", "coarse", threads)
                self.assertEqual(stage["status"], expected, stage)
                if expected != "compliant":
                    self.assertIsNone(stage["tps"])
