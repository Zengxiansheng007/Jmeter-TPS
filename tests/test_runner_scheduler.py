"""Public batch decisions, the local receiver and offline JMeter replays."""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/jmeter-runner/scripts"))

import scheduler
from preflight import make_plan
import test_runner_executor as local
import test_runner_native as dashboard


def interval(rate, sign="+"):
    return (f"summary {sign}    100 in 00:00:10 = 10.0/s Avg: 10 Min: 9 Max: 13 "
            f"Err: {rate} ({rate}.00%) Active: 2 Started: 2 Finished: 0")


class Replay:
    """Replay only at the external JVM and clock boundaries. No actual subprocess."""

    def __init__(self, case):
        home = case.root / "offline"
        (home / "bin").mkdir(parents=True)
        with ZipFile(home / "bin/ApacheJMeter.jar", "w") as jar:
            jar.writestr("META-INF/MANIFEST.MF", "Implementation-Version: 5.6.3\n")
        (home / "bin" / ("java.exe" if os.name == "nt" else "java")).touch()
        case.enterContext(patch.dict(os.environ, JAVA_HOME=str(home), JMETER_HOME=str(home)))
        case.enterContext(patch("subprocess.run"))  # javac
        case.enterContext(patch("subprocess.Popen", self.launch))
        case.enterContext(patch("time.monotonic", lambda: self.seconds))
        case.enterContext(patch("time.sleep", lambda _: None))
        self.seconds = 0
        self.timeline = {}
        self.errors = {}
        self.tps = {}
        self.exits = []
        self.starts = []

    def launch(self, command, *, cwd, stdout, **kwargs):
        if "-n" not in command:
            raise AssertionError("Unexpected engine invocation")
        self.stdout = stdout
        key = cwd.parent.name.split("_")[0]
        _, phase, threads = cwd.name.split("_")
        operation = (key, phase, int(threads))
        self.starts.append(operation)
        self.events = list(self.timeline.get(operation, []))
        self.ended = False
        trial = phase == "trial"
        end = "Thread is done: " if trial else "Stopping because end time detected by thread: "
        worker = "o.a.j.t.JMeterThread: "
        (cwd / "jmeter.log").write_text(
            "o.a.j.t.ThreadGroup: Starting thread group... number=1 "
            f"threads={threads} ramp-up={0 if trial else 10} delayedStart=false\n"
            + "".join(f"INFO [tid={i}] {worker}{event}查询 1-{i}\n"
                      for i in range(1, int(threads) + 1)
                      for event in ("Thread started: ", end, "Thread finished: "))
            + "o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test\n"
              "INFO [tid=40] o.a.j.r.Summariser: summary = 1 in 00:00:01 = 1.0/s "
              "Avg: 9 Min: 9 Max: 9 Err: 0 (0.00%)\n", encoding="utf-8")
        (cwd / "result.jtl").write_text(
            "timeStamp,elapsed,label,responseCode,success\n1712345000000,9,查询,200,true\n", encoding="utf-8")
        self.stage = cwd
        dashboard.NativeStage.report(self, samples=1, tps=self.tps.get(operation, 100),
                                     error=self.errors.get(operation, 0))
        return self

    def poll(self):
        if self.ended or not self.events:
            return 0
        elapsed, message = self.events.pop(0)
        self.seconds += elapsed
        if callable(message):
            message(self.stage.parents[1])
        elif message:
            self.stdout.write((message + "\n").encode())
            self.stdout.flush()
        return None

    def terminate(self):
        self.ended = True
        self.exits.append(self.seconds)

    def wait(self, timeout):
        self.seconds += 1
        return 0


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()).resolve() / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.source = self.root / "local.jmx"
        (self.root / "values.csv").write_text("item\n", encoding="utf-8")
        self.output = self.root / "output"

    def plan(self, port=1, **changes):
        text = local.local_jmx(port)
        if port == 1:
            text = text.replace("PRIVATE_MARKER", "查询")
        self.source.write_text(text, encoding="utf-8")
        options = dict(selected=["T01", "T02"], repeatable=["T01", "T02"],
                       start=10, end=100, step=50, origin=f"http://127.0.0.1:{port}",
                       output=str(self.output), limits=dict(coarse=3, fine=3, repeat=2))
        return make_plan(self.source, {**options, **changes})

    def test_offline_allowances_include_all_launch_costs_and_no_dispatch(self):
        plan = self.plan()
        view = scheduler.review(plan)
        self.assertEqual(plan["tiers"], [10, 60, 100])
        self.assertEqual(plan["estimate"], dict(
            trial_runs=2, trial_cost=60, stage_cost=210, formal_seconds=2880,
            target_seconds=1740, batch_seconds=3480))
        self.assertEqual(view["selected"], ["T01", "T02"])
        self.assertEqual(view["approval"], plan["digest"])
        self.assertEqual(view["remaining"], dict(
            batch_runs=16, batch_seconds=3480,
            targets={t: dict(target_runs=8, target_seconds=1740, coarse=3, fine=3, repeat=2)
                     for t in ("T01", "T02")}))
        self.assertNotIn("127.0.0.1", json.dumps(view))
        self.assertFalse(self.output.exists())


    def test_approval_only_consumed_once_and_local_marker_prevents_any_launch(self):
        plan = self.plan()
        token = scheduler.review(plan)["approval"]
        for missing in (None, "", "yes"):
            with self.assertRaisesRegex(ValueError, "批准"):
                scheduler.dispatch(plan, missing)
        self.assertFalse(self.output.exists())

        def stop(batch, snapshot):
            if snapshot["event"] == "start":
                (batch / "STOP").touch()

        batch, result = scheduler.dispatch(plan, token, on_update=stop)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["remaining"]["batch_runs"], 16)
        self.assertFalse(list(batch.rglob("plan.jmx")))
        self.assertEqual(json.loads((batch / "snapshot.json").read_text(encoding="utf-8")), result)
        with self.assertRaisesRegex(ValueError, "批准"):
            scheduler.dispatch(plan, token)
        new_token = scheduler.review(plan)["approval"]
        self.assertNotEqual(token, new_token)
        second, _ = scheduler.dispatch(plan, new_token, on_update=stop)
        self.assertNotEqual(batch, second)
        self.assertTrue((batch / "STOP").is_file())
        (self.root / "values.csv").write_text("changed\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "变更"):
            scheduler.review(plan)

    @local.requires_jmeter
    def test_two_local_targets_stream_updates_and_trial_failure_is_not_a_failed_repeat(self):
        from summary import render
        port = local.ExecutorTests.listen(self, fail="/post")
        plan = self.plan(port, start=1, end=1, duration=2, ramp=0,
                         limits=dict(coarse=1, fine=0, repeat=1))
        events = []

        def show(batch, snapshot):
            entry = render(batch, snapshot)
            self.assertTrue(entry.is_file())
            events.append((snapshot["event"], snapshot["current"], len(self.requests)))

        batch, result = scheduler.dispatch(plan, plan["digest"], on_update=show)
        self.assertEqual(result["status"], "partial", result)
        first, second = result["targets"]
        self.assertIn(first["status"], ("passed", "failed"))
        self.assertEqual([s["phase"] for s in first["stages"]], ["trial", "coarse", "repeat"])
        self.assertEqual([(s["phase"], s["status"]) for s in second["stages"]], [("trial", "failed")])
        self.assertEqual(second["status"], "failed")
        self.assertIn("业务断言", second["reason"])
        self.assertIn("试跑失败", (batch / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(events[0], ("start", None, 0))
        self.assertEqual([e[1] for e in events if e[0] == "stage"], ["T01", "T01", "T01", "T02"])
        self.assertEqual([e[1] for e in events if e[0] == "target"], ["T01", "T02"])
        self.assertEqual(events[-1], ("finish", None, len(self.requests)))
        self.assertNotIn("PRIVATE_MARKER", json.dumps(result))
        self.assertEqual(result["remaining"]["batch_runs"], 2)
        self.assertLess(result["remaining"]["batch_seconds"], 244)
        self.assertEqual({r[:2] for r in self.requests[:-1]}, {("GET", "/read/item")})
        self.assertEqual(self.requests[-1][:2], ("POST", "/post"))
        self.assertGreater(len(self.requests), 3)
        earlier = None
        for stage in first["stages"] + second["stages"]:
            if earlier:
                self.assertLessEqual(earlier["ended_at"], stage["started_at"])
            earlier = stage
            directory = batch / stage["directory"]
            self.assertTrue((directory / "plan.jmx").is_file())
            self.assertTrue((directory / stage["report"]).is_file())

    def test_two_high_intervals_abort_only_current_target_without_a_repeat(self):
        replay = Replay(self)
        plan = self.plan()
        replay.timeline["T01", "coarse", 10] = [
            (10, interval(12)), (1, interval(12, "=")), (9, interval(15)), (1, ""),
        ]
        replay.timeline["T02", "coarse", 10] = [
            (10, interval(10)), (10, interval(10)), (1, ""),
        ]
        _, result = scheduler.dispatch(plan, plan["digest"])
        self.assertEqual(replay.starts, [("T01", "trial", 1), ("T01", "coarse", 10),
                                         ("T02", "trial", 1), ("T02", "coarse", 10)])
        self.assertEqual(result["status"], "partial")
        for item in result["targets"]:
            self.assertEqual(item["status"], "stopped")
            stage = item["stages"][-1]
            self.assertEqual(stage["stop_code"], "errors")
            self.assertIsNone(stage["tps"])
            self.assertEqual(stage["progress"]["intervals"], 2)
            self.assertIsNotNone(stage["stop_requested_at"])
            self.assertLessEqual(stage["stop_requested_at"], stage["ended_at"])

    def test_silent_formal_stops_at_160_not_159_and_reports_the_last_valid_progress(self):
        replay = Replay(self)
        plan = self.plan(selected=["T01"])
        replay.timeline["T01", "coarse", 10] = [
            (40, interval(6)), (119, interval(3, "=")), (1, "summary + PRIVATE_MARKER (0.00%)"),
            (0, ""), (0, ""),
        ]
        _, result = scheduler.dispatch(plan, plan["digest"])
        stage = result["targets"][0]["stages"][-1]
        self.assertEqual(stage["stop_code"], "silence")
        self.assertEqual(stage["status"], "paused")
        self.assertEqual(stage["progress"]["last_interval_seconds"], 40)
        self.assertEqual(stage["progress"]["silent_seconds"], 120)
        self.assertEqual(replay.exits, [160])
        self.assertEqual(result["remaining"]["batch_seconds"], 1579)
        self.assertIn("40 秒", stage["reason"])
        self.assertNotIn("PRIVATE_MARKER", json.dumps(result))
        self.assertLessEqual(stage["stop_requested_at"], stage["ended_at"])

    def test_batch_reserves_a_repeat_and_next_target_before_an_extra_probe(self):
        replay = Replay(self)
        plan = self.plan(limits=dict(coarse=3, fine=3, repeat=2, batch_runs=5))
        replay.timeline["T01", "coarse", 10] = [
            (10, interval(15)), (10, interval(0)), (10, interval(15)),
        ]
        _, result = scheduler.dispatch(plan, plan["digest"])
        self.assertEqual(replay.starts, [
            ("T01", "trial", 1), ("T01", "coarse", 10), ("T01", "coarse", 60), ("T01", "repeat", 60),
            ("T02", "trial", 1), ("T02", "coarse", 10), ("T02", "repeat", 10),
        ])
        self.assertEqual([t["winner"] for t in result["targets"]], [60, 10])
        self.assertEqual(result["remaining"]["batch_runs"], 0)
        self.assertEqual(result["remaining"]["targets"]["T01"]["target_runs"], 5)
        self.assertEqual(result["remaining"]["batch_seconds"], 3450)

    def test_real_elapsed_cost_limits_each_target_and_preserves_a_repeat(self):
        replay = Replay(self)
        plan = self.plan(limits=dict(coarse=3, fine=3, repeat=2,
                                     target_seconds=480, batch_seconds=960))
        for key in ("T01", "T02"):
            replay.timeline[key, "trial", 1] = [(20, "")]
            for phase in ("coarse", "repeat"):
                replay.timeline[key, phase, 10] = [(100, interval(0)), (100, interval(0))]
        _, result = scheduler.dispatch(plan, plan["digest"])
        self.assertEqual(replay.starts, [
            ("T01", "trial", 1), ("T01", "coarse", 10), ("T01", "repeat", 10),
            ("T02", "trial", 1), ("T02", "coarse", 10), ("T02", "repeat", 10),
        ])
        self.assertEqual(result["remaining"]["batch_seconds"], 120)
        for key in ("T01", "T02"):
            self.assertEqual(result["remaining"]["targets"][key]["target_seconds"], 60)
        self.assertEqual(result["remaining"]["batch_runs"], 12)

    def test_stage_watchdog_beats_silence_and_preserves_interrupted_evidence(self):
        replay = Replay(self)
        plan = self.plan(selected=["T01"], duration=20)
        replay.timeline["T01", "coarse", 10] = [(50, ""), (0, ""), (0, "")]
        batch, result = scheduler.dispatch(plan, plan["digest"])
        item, = result["targets"]
        stage = item["stages"][-1]
        self.assertEqual(replay.starts, [("T01", "trial", 1), ("T01", "coarse", 10)])
        self.assertEqual((stage["stop_code"], item["status"]), ("deadline", "stopped"))
        self.assertEqual(result["remaining"]["batch_runs"], 7)
        self.assertEqual(result["remaining"]["batch_seconds"], 409)
        self.assertIsNotNone(stage["stop_requested_at"])
        self.assertIsNotNone(stage["ended_at"])
        self.assertTrue((batch / stage["directory"] / "result.jtl").is_file())

    def test_silence_clock_starts_at_jvm_launch_not_at_compilation(self):
        replay = Replay(self)
        plan = self.plan(selected=["T01"])
        replay.timeline["T01", "coarse", 10] = [(119, ""), (1, ""), (0, ""), (0, "")]

        def compile_java(*args, **kwargs):
            replay.seconds += 5

        with patch("subprocess.run", compile_java):
            _, result = scheduler.dispatch(plan, plan["digest"])
        stage = result["targets"][0]["stages"][-1]
        self.assertEqual(replay.exits, [130])
        self.assertEqual(stage["progress"]["silent_seconds"], 120)
        self.assertIsNone(stage["progress"]["last_interval_seconds"])
        self.assertIn("未收到", stage["reason"])

    def test_resume_rechecks_completed_targets_and_keeps_earlier_spending(self):
        replay = Replay(self)
        plan = self.plan(end=10)
        replay.timeline["T02", "trial", 1] = [(1, lambda batch: (batch / "STOP").touch())]
        prior, stopped = scheduler.dispatch(plan, plan["digest"])
        self.assertEqual(stopped["targets"][0]["status"], "passed")
        unchanged = scheduler.review(plan, resume=prior)
        self.assertEqual(unchanged["skipped"], ["T01"])
        t02 = self.plan(end=10, overrides={"T02": {"p95_ms": 600}})
        self.assertEqual(scheduler.review(t02, resume=prior)["selected"], ["T02"])
        altered = self.plan(end=10, overrides={"T01": {"p95_ms": 600}})
        changed = scheduler.review(altered, resume=prior)
        self.assertEqual(changed["selected"], ["T01", "T02"])
        self.assertEqual(changed["affected"], ["T01"])
        self.assertEqual(changed["remaining"]["targets"]["T01"]["coarse"], 2)
        self.assertEqual(changed["remaining"]["targets"]["T01"]["repeat"], 1)
        with self.assertRaisesRegex(ValueError, "批准"):
            scheduler.dispatch(altered, unchanged["approval"], resume=prior)
        replay.timeline.clear()
        _, result = scheduler.dispatch(altered, changed["approval"], resume=prior)
        self.assertEqual(replay.starts[4:], [
            ("T01", "trial", 1), ("T01", "coarse", 10), ("T02", "trial", 1),
            ("T02", "coarse", 10), ("T02", "repeat", 10)])
        self.assertEqual(result["spent"]["targets"]["T01"]["trials"], 2)
        self.assertIsNone(result["targets"][0]["winner"])

    def test_shared_environment_or_request_change_cannot_skip_a_target_without_quota(self):
        replay = Replay(self)
        plan = self.plan()
        replay.timeline["T02", "trial", 1] = [(1, lambda batch: (batch / "STOP").touch())]
        prior, stopped = scheduler.dispatch(plan, plan["digest"])
        self.assertEqual(stopped["remaining"]["targets"]["T01"]["coarse"], 0)
        original = self.source.read_text(encoding="utf-8")
        for text, options in (
                (original.replace('name="HTTPSampler.port">1', 'name="HTTPSampler.port">2'),
                  {"origin": "http://127.0.0.1:2"}),
                (original.replace("/read/", "/updated/"), {}),
                (original, {"duration": 60}),
                (original, {"overrides": {"T01": {"error_pct": 1}}})):
            with self.subTest(options=options):
                self.source.write_text(text, encoding="utf-8")
                changed = make_plan(self.source, {**plan["options"], **options})
                with self.assertRaisesRegex(ValueError, "T01.*预算"):
                    scheduler.review(changed, resume=prior)
        (self.root / "values.csv").write_text("changed\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "T01.*预算"):
            scheduler.review(make_plan(self.source, plan["options"]), resume=prior)
        raised = self.plan(limits=dict(coarse=4))
        view = scheduler.review(raised, resume=prior)
        self.assertEqual(view["affected"], ["T01", "T02"])
        self.assertEqual(view["remaining"]["targets"]["T01"]["coarse"], 1)
        self.assertEqual(len(replay.starts), 6)

    def test_changed_input_resume_spends_original_quotas_and_pairs_only_fresh_evidence(self):
        from test_runner_preflight import csv_data
        replay = Replay(self)
        plan = self.plan()
        source = self.source.read_text(encoding="utf-8")
        prefix, end = source.rsplit("<JSONPathAssertion ", 1)
        self.source.write_text(prefix + csv_data() + "<JSONPathAssertion " + end, encoding="utf-8")
        (self.root / "input.csv").write_text("first\n", encoding="utf-8")
        plan = make_plan(self.source, plan["options"])
        replay.errors["T02", "coarse", 60] = 1
        replay.timeline["T02", "fine", 35] = [
            (9, lambda batch: (batch / "STOP").touch()), (0, ""), (0, ""),
        ]
        prior, stopped = scheduler.dispatch(plan, plan["digest"])
        self.assertEqual(stopped["status"], "stopped")
        self.assertEqual(stopped["targets"][0]["status"], "passed")
        self.assertEqual(stopped["targets"][1]["stages"][-1]["stop_code"], "user")
        original = (prior / "snapshot.json").read_bytes()
        unchanged = scheduler.review(plan, resume=prior)
        self.source.write_bytes(self.source.read_bytes().replace(b"/post", b"/updated"))
        (self.root / "input.csv").write_text("new\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "变更"):
            scheduler.dispatch(plan, unchanged["approval"], resume=prior)
        current = make_plan(self.source, plan["options"])
        view = scheduler.review(current, resume=prior)
        self.assertEqual(view["previous_digest"], plan["digest"])
        self.assertNotEqual(view["approval"], unchanged["approval"])
        self.assertIn("脚本", "".join(view["changes"]))
        self.assertIn("依赖", "".join(view["changes"]))
        self.assertEqual(view["affected"], ["T02"])
        self.assertEqual((view["skipped"], view["selected"]), (["T01"], ["T02"]))
        self.assertEqual(view["remaining"]["targets"]["T02"],
                         dict(target_runs=5, target_seconds=1730, coarse=1, fine=2, repeat=2))
        self.assertEqual(view["remaining"]["batch_runs"], 9)
        for bad in (None, unchanged["approval"], current["digest"]):
            with self.assertRaisesRegex(ValueError, "批准"):
                scheduler.dispatch(current, bad, resume=prior)
        self.assertEqual(len(replay.starts), 9)
        replay.tps["T02", "coarse", 10] = 500
        replay.tps["T02", "repeat", 10] = 200
        new, result = scheduler.dispatch(current, view["approval"], resume=prior)
        self.assertNotEqual(new, prior)
        self.assertEqual((prior / "snapshot.json").read_bytes(), original)
        self.assertEqual(replay.starts[9:], [
            ("T02", "trial", 1), ("T02", "coarse", 10), ("T02", "repeat", 10)])
        self.assertEqual([t["status"] for t in result["targets"]], ["skipped", "failed"])
        self.assertEqual(result["targets"][0]["stages"], [])
        self.assertIsNone(result["targets"][1]["winner"])
        self.assertEqual(result["remaining"]["batch_runs"], 7)
        self.assertEqual(result["remaining"]["targets"]["T02"]["coarse"], 0)
        with self.assertRaises(ValueError):
            scheduler.review(current, resume=prior)
        with self.assertRaises(ValueError):
            scheduler.review(current, resume=new)

    def test_post_authorization_change_pauses_all_items_without_retry(self):
        replay = Replay(self)
        plan = self.plan()
        events = []

        def edit_after_trial(path, snapshot):
            events.append(snapshot["event"])
            if snapshot["event"] == "stage":
                (self.root / "values.csv").write_text("PRIVATE_MARKER", encoding="utf-8")

        batch, result = scheduler.dispatch(plan, plan["digest"], on_update=edit_after_trial)
        self.assertEqual(replay.starts, [("T01", "trial", 1)])
        self.assertEqual(result["status"], "paused")
        self.assertIn("重新", result["reason"])
        self.assertEqual([t["status"] for t in result["targets"]], ["paused", "pending"])
        self.assertNotIn("PRIVATE_MARKER", json.dumps(result))
        self.assertEqual(events[-1], "finish")
        self.assertEqual(json.loads((batch / "snapshot.json").read_bytes()), result)

    def test_exhausted_restart_requires_new_allowance_without_resetting_spend(self):
        replay = Replay(self)
        plan = self.plan(selected=["T01"], start=10, end=10, limits=dict(coarse=1, fine=0, repeat=1))
        replay.timeline["T01", "coarse", 10] = [
            (20, lambda path: (path / "STOP").touch()), (0, ""), (0, ""),
        ]
        batch, result = scheduler.dispatch(plan, plan["digest"])
        self.assertEqual(result["remaining"]["batch_runs"], 1)
        with self.assertRaisesRegex(ValueError, "预算"):
            scheduler.review(plan, resume=batch)
        new = self.plan(selected=["T01"], start=10, end=10, limits=dict(coarse=2, fine=0, repeat=1))
        proposal = scheduler.review(new, resume=batch)
        self.assertEqual(proposal["remaining"]["batch_runs"], 2)
        self.assertEqual(proposal["remaining"]["batch_seconds"], 669)
        self.assertIn("预算", "".join(proposal["changes"]))
        self.assertEqual(len(replay.starts), 2)
        (batch / "batch.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "记录"):
            scheduler.dispatch(new, proposal["approval"], resume=batch)
        self.assertEqual(len(replay.starts), 2)

    def test_choices_are_refreshable_and_delayed_feedback_cannot_spend_the_repeat(self):
        replay = Replay(self)
        plan = self.plan(selected=["T01"], limits=dict(coarse=3, target_seconds=720))
        choices = []

        def delay_once(batch, snapshot):
            if snapshot["event"] == "choice":
                choices.append((snapshot["phase"], snapshot["threads"]))
                if len(choices) == 3:
                    replay.seconds += 400

        _, result = scheduler.dispatch(plan, plan["digest"], on_update=delay_once)
        self.assertEqual(choices, [("trial", 1), ("coarse", 10), ("coarse", 60), ("repeat", 10)])
        self.assertEqual(replay.starts, [("T01", "trial", 1), ("T01", "coarse", 10), ("T01", "repeat", 10)])
        self.assertEqual(result["targets"][0]["winner"], 10)
        self.assertEqual(result["remaining"]["targets"]["T01"]["target_seconds"], 320)

    def test_no_second_target_after_hard_window_including_callback_time(self):
        replay = Replay(self)
        plan = self.plan()
        def delay_on_switch(path, snapshot):
            if snapshot["event"] == "target" and snapshot["current"] == "T01":
                replay.seconds += 3490
        batch, result = scheduler.dispatch(plan, plan["digest"], on_update=delay_on_switch)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["targets"][1]["status"], "pending")
        self.assertEqual(result["remaining"]["batch_seconds"], 0)
        self.assertEqual(result["spent"]["batch_seconds"], 3490)
        self.assertEqual(result["spent"]["targets"]["T01"]["trials"], 1)
        self.assertEqual({op[0] for op in replay.starts}, {"T01"})
        new = self.plan(limits=dict(coarse=3, batch_seconds=4000))
        proposal = scheduler.review(new, resume=batch)
        self.assertEqual(proposal["remaining"]["batch_seconds"], 510)
        self.assertEqual(proposal["remaining"]["batch_runs"], 12)

    def test_archive_name_identifies_safe_script_names_and_hides_private_names(self):
        def stop(batch, snapshot):
            (batch / "STOP").touch(exist_ok=True)

        for stem, expected in (("PC端", "PC端"), ("本机双查询", "本机双查询"), ("PRIVATE_MARKER", "脚本")):
            self.source = self.root / f"{stem}.jmx"
            plan = self.plan()
            batch, result = scheduler.dispatch(plan, plan["digest"], on_update=stop)
            self.assertTrue(batch.name.startswith(expected + "-"))
            self.assertNotIn("PRIVATE_MARKER", batch.name)
            self.assertNotIn("PRIVATE_MARKER", json.dumps(result))

    def test_stop_while_rereading_csv_after_compilation_prevents_even_the_trial(self):
        replay = Replay(self)
        plan = self.plan()
        read = Path.read_bytes

        def stop_during_read(path):
            if path == self.root / "values.csv":
                for jvm in self.output.glob("*/*/*/.runner-jvm"):
                    (jvm.parents[2] / "STOP").touch()
            return read(path)

        with patch.object(Path, "read_bytes", stop_during_read):
            batch, result = scheduler.dispatch(plan, plan["digest"])
        self.assertTrue((batch / "STOP").exists())
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(replay.starts, [])
        self.assertEqual(result["spent"]["targets"]["T01"]["trials"], 0)

    def test_lost_approval_record_pauses_before_start_and_refuses_resume(self):
        replay = Replay(self)
        plan = self.plan()

        def remove_receipt(path, snapshot):
            if snapshot["event"] == "choice":
                for file in (self.output / ".runner").iterdir():
                    file.unlink()

        batch, result = scheduler.dispatch(plan, plan["digest"], on_update=remove_receipt)
        self.assertEqual(replay.starts, [])
        self.assertEqual(result["status"], "paused")
        with self.assertRaises(ValueError):
            scheduler.review(plan, resume=batch)
        with self.assertRaises(ValueError):
            scheduler.dispatch(plan, plan["digest"])

    def test_interrupted_report_delivery_preserves_last_complete_html(self):
        from summary import render
        replay = Replay(self)
        plan = self.plan()
        pages = []

        def publish(batch, snapshot):
            if len(pages) == 2:
                raise ValueError("PRIVATE_MARKER")
            pages.append(render(batch, snapshot).read_bytes())

        batch, result = scheduler.dispatch(plan, plan["digest"], on_update=publish)
        self.assertEqual(result["status"], "paused")
        self.assertEqual(replay.starts, [("T01", "trial", 1)])
        self.assertEqual((batch / "index.html").read_bytes(), pages[-1])
        self.assertEqual(result["targets"][0]["stages"][0]["status"], "passed")
        self.assertNotIn("PRIVATE_MARKER", json.dumps(result))
        self.assertEqual(result, json.loads((batch / "snapshot.json").read_bytes()))

    def test_ctrl_c_followed_by_reapproved_restart_keeps_trial_and_formal_usage(self):
        replay = Replay(self)
        plan = self.plan(selected=["T01"])
        def interrupt(batch):
            raise KeyboardInterrupt
        replay.timeline["T01", "coarse", 10] = [(25, interrupt), (0, ""), (0, "")]
        batch, first = scheduler.dispatch(plan, plan["digest"])
        stage = first["targets"][0]["stages"][-1]
        self.assertEqual(stage["stop_code"], "user")
        self.assertEqual(first["status"], "stopped")
        self.assertEqual(first["spent"]["batch_seconds"], 26)
        self.assertNotIn("phase", first)
        self.assertNotIn("threads", first)
        previous = scheduler.review(plan, resume=batch)
        self.assertEqual(previous["changes"], [])
        self.assertEqual(previous["remaining"]["batch_runs"], 7)
        replay.timeline.clear()
        _, restarted = scheduler.dispatch(plan, previous["approval"], resume=batch)
        self.assertEqual(restarted["status"], "completed")
        self.assertEqual(replay.starts[2:], [
            ("T01", "trial", 1), ("T01", "coarse", 10), ("T01", "coarse", 60), ("T01", "repeat", 60)])
        self.assertEqual(restarted["spent"]["targets"]["T01"]["trials"], 2)
        self.assertEqual(restarted["spent"]["batch_runs"], 4)
        self.assertEqual(restarted["remaining"]["batch_seconds"], 1714)

    def test_missing_statistics_is_local_and_shown_beside_the_partial_dashboard(self):
        from test_runner_summary import Page
        from summary import render
        replay = Replay(self)
        plan = self.plan(end=10)
        replay.timeline["T01", "coarse", 10] = [(1, lambda _: (replay.stage / "report/statistics.json").unlink())]
        batch, result = scheduler.dispatch(plan, plan["digest"])
        first, second = result["targets"]
        self.assertEqual((first["status"], second["status"]), ("paused", "passed"))
        stage = first["stages"][-1]
        self.assertEqual(stage["scope"], "target")
        self.assertEqual(stage["missing"], ["report/statistics.json"])
        self.assertIsNone(stage["tps"])
        self.assertFalse((batch / stage["directory"] / "report-recovered").exists())
        page = Page(render(batch, result))
        self.assertIn(stage["directory"] + "/report/index.html", page.links)
        self.assertIn("statistics.json", page.rows[1][-1])
        detail = page.rows[5][-2]
        for text in ("缺少", "statistics.json", "已保留", "plan.jmx", "result.jtl", "jmeter.log"):
            self.assertIn(text, detail)
        self.assertNotIn("详情已隐藏", detail)

    def test_mixed_or_wrong_formal_evidence_stops_the_batch_before_the_next_trial(self):
        replay = Replay(self)
        plan = self.plan()

        def contaminate(_):
            path = replay.stage / filename
            path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")

        replay.timeline["T01", "coarse", 10] = [(2, contaminate)]
        for filename, old, new in (
            ("result.jtl", "查询", "PRIVATE_MARKER"),
            ("report/index.html", "Runner-", "other-batch-"),
            ("report/content/js/dashboard.js", json.dumps("查询"), '"other"'),
            ("report/statistics.json", '"Total":', '"extra": {}, "Total":'),
        ):
            with self.subTest(filename=filename):
                replay.starts.clear()
                _, result = scheduler.dispatch(plan, scheduler.review(plan)["approval"])
                self.assertEqual(replay.starts, [("T01", "trial", 1), ("T01", "coarse", 10)])
                self.assertEqual(result["status"], "paused")
                self.assertEqual(result["targets"][1]["status"], "pending")
                stage = result["targets"][0]["stages"][-1]
                self.assertEqual(stage["scope"], "batch")
                self.assertIsNone(stage["tps"])
                self.assertNotIn("PRIVATE_MARKER", json.dumps(result))

    def test_unknown_shared_completion_issues_pause_the_whole_batch(self):
        replay = Replay(self)
        plan = self.plan()
        replay.timeline["T01", "coarse", 10] = [(15, lambda _: (replay.stage / "jmeter.log").unlink())]
        batch, result = scheduler.dispatch(plan, plan["digest"])
        self.assertEqual(result["status"], "paused")
        self.assertEqual(replay.starts, [("T01", "trial", 1), ("T01", "coarse", 10)])
        first, other = result["targets"]
        self.assertEqual((first["status"], other["status"]), ("paused", "pending"))
        self.assertIn("jmeter.log", first["stages"][-1]["missing"])
        self.assertIn("整批", result["reason"])
        self.assertEqual(scheduler.review(plan, resume=batch)["selected"], ["T01", "T02"])

    def test_jvm_launch_still_counts_when_stage_record_cannot_be_saved(self):
        replay = Replay(self)
        plan = self.plan()
        replay.timeline["T01", "coarse", 10] = [(5, lambda _: (replay.stage / "stage.json").touch())]
        _, result = scheduler.dispatch(plan, plan["digest"])
        self.assertEqual(result["status"], "paused")
        self.assertEqual(replay.starts, [("T01", "trial", 1), ("T01", "coarse", 10)])
        self.assertEqual(result["remaining"]["batch_runs"], 15)
        self.assertEqual(result["remaining"]["targets"]["T01"]["coarse"], 2)
