"""Public Runner CLI, its offline review and the local JMeter receiver."""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

SKILL = Path(__file__).resolve().parents[1] / "skills/jmeter-runner"
sys.path.insert(0, str(SKILL / "scripts"))

import runner
import test_runner_executor as local
from test_runner_scheduler import Replay


CLI = [sys.executable, "-B", "-X", "utf8", str(SKILL / "scripts/runner.py")]


class RunnerCliTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()).resolve() / uuid.uuid4().hex
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.source = self.root / "PRIVATE_MARKER.jmx"
        self.port = local.ExecutorTests.listen(self, fail="/post")
        self.source.write_text(local.local_jmx(self.port), encoding="utf-8")
        (self.root / "values.csv").write_text("item\n", encoding="utf-8")

    def invoke(self, *args, code=0):
        result = subprocess.run(CLI + list(args), cwd=self.root, encoding="utf-8",
                                capture_output=True, timeout=90)
        self.assertEqual(result.stderr, "")
        for private in ("PRIVATE_MARKER", "127.0.0.1", self.root.name, "values.csv"):
            self.assertNotIn(private, result.stdout)
        self.assertEqual(result.returncode, code, result.stdout)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_offline_review_includes_only_effective_timer_delays(self):
        demo = (SKILL / "assets/demo.jmx").read_text(encoding="utf-8")
        self.source.write_text(demo, encoding="utf-8")
        targets = self.invoke("inspect", self.source)[0]["inspection"]["targets"]
        expected = {"kind": "ConstantTimer", "position": "/1/1/3", "delay_ms": 250}
        for target in targets:
            self.assertIn(expected, target["dependencies"])
        plan = self.invoke("plan", *self.plan_files(origin="http://127.0.0.1:18080"))[0]["plan"]
        self.assertEqual([t["dependencies"] for t in plan["targets"]],
                         [t["dependencies"] for t in targets])

        local_timer = ('<ConstantTimer><stringProp name="ConstantTimer.delay">'
                       '${PRIVATE_MARKER}</stringProp></ConstantTimer><hashTree/>')
        changed = demo.replace("<ConstantTimer ", '<ConstantTimer enabled="false" ')
        self.source.write_text(changed.replace("<JSONPathAssertion ", local_timer + "<JSONPathAssertion ", 1),
                               encoding="utf-8")
        first, second = self.invoke("inspect", self.source)[0]["inspection"]["targets"]
        self.assertEqual([d for d in first["dependencies"] if d["kind"] == "ConstantTimer"],
                         [{"kind": "ConstantTimer", "position": "/1/1/5/1"}])
        self.assertFalse(first["eligible"])
        self.assertTrue(second["eligible"])
        self.assertNotIn("ConstantTimer", [d["kind"] for d in second["dependencies"]])
        self.assertEqual(self.requests, [])

    def test_offline_cli_keeps_unicode_when_stdout_is_already_a_text_sink(self):
        with patch.object(sys, "argv", [CLI[-1], "inspect", str(self.source)]), redirect_stdout(StringIO()) as out:
            with self.assertRaises(SystemExit) as done:
                runpy.run_path(CLI[-1], run_name="__main__")
        self.assertEqual(done.exception.code, 0)
        self.assertIn("离线检查", json.loads(out.getvalue())["message"])
        self.assertEqual(self.requests, [])

    def test_offline_intents_stop_after_explaining_the_next_step(self):
        original = self.source.read_bytes()
        checked, = self.invoke("inspect", self.source)
        self.assertEqual(checked["status"], "checked")
        self.assertEqual([row["method"] for row in checked["inspection"]["targets"]], ["GET", "POST"])
        missing, = self.invoke("plan", self.source, code=2)
        self.assertEqual(missing["status"], "missing")
        self.assertEqual(missing["inspection"], checked["inspection"])
        self.assertEqual(set(missing["missing"]), {"origin", "selected", "repeatable", "start", "end"})
        self.assertEqual(self.invoke("write")[0]["status"], "write")
        self.assertEqual(self.invoke("inspect", code=2)[0]["status"], "blocked")
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.requests, [])

    def plan_files(self, **extra):
        options = dict(origin=f"http://127.0.0.1:{self.port}", selected=["T01", "T02"],
                       repeatable=["T01", "T02"], start=1, end=1, duration=2, ramp=1,
                       limits=dict(coarse=1, fine=0, repeat=1), output=str(self.root / "output"))
        config = self.root / "options.json"
        config.write_text(json.dumps({**options, **extra}), encoding="utf-8-sig")
        return self.source, "--options", config

    def test_confirmation_views_show_effective_terms_but_only_local_sheet_identifies_source(self):
        args = self.plan_files(start=50, end=450, limits={"coarse": 5},
                               overrides={"T02": {"p95_ms": 1000}})
        sheet = self.root / "private.json"
        view, = self.invoke("plan", *args, "--private-sheet", sheet)
        self.assertEqual(view["status"], "review")
        self.assertEqual(view["selected"], ["T01", "T02"])
        self.assertEqual(view["remaining"]["batch_runs"], 20)
        plan = view["plan"]
        self.assertEqual(plan["tiers"], [50, 150, 250, 350, 450])
        self.assertEqual(plan["step"], 100)
        self.assertEqual(plan["protection"]["silence"], 120)
        self.assertEqual(plan["estimate"]["stage_cost"], 32)
        self.assertEqual(plan["targets"][1]["thresholds"]["p95_ms"], "1000")
        self.assertEqual(plan["repeatable"], view["selected"])
        self.assertNotEqual(plan["origin_id"], plan["output_id"])
        self.assertNotIn("options", plan)
        private = json.loads(sheet.read_text(encoding="utf-8"))
        self.assertEqual(private["approval"], view["approval"])
        self.assertEqual(private["plan"]["source"], str(self.source))
        self.assertEqual(private["plan"]["origin"], f"http://127.0.0.1:{self.port}")
        self.assertEqual(self.invoke("plan", *args)[0], view)
        self.assertFalse((self.root / "output").exists())
        self.assertEqual(self.requests, [])

    def test_chinese_private_marker_is_not_a_public_request_or_batch_name(self):
        marker = "隐私标记张三"
        self.source = self.root / f"{marker}.jmx"
        self.source.write_text(local.local_jmx(self.port).replace("PRIVATE_MARKER", marker), encoding="utf-8")
        args = self.plan_files()
        checked, = self.invoke("inspect", self.source)
        review, = self.invoke("plan", *args)
        self.assertNotIn(marker, str((checked, review)))
        self.assertEqual(review["plan"]["targets"][1]["name"], "接口 T02")
        events = self.invoke("run", *args, "--approve", review["approval"],
                             "--jmeter-home", self.root / "missing-engine", code=3)
        self.assertNotIn(marker, str(events))
        entry = self.root / "output" / events[-1]["report"]
        self.assertNotIn(marker, entry.read_text(encoding="utf-8"))

    def test_unknown_chinese_names_use_tree_ids_even_when_they_contain_known_words(self):
        marker = "绝密标记张三"
        self.source = self.root / f"{marker}列表.jmx"
        source = local.local_jmx(self.port).replace("PRIVATE_MARKER", "分类查询")
        self.source.write_text(source.replace('testname="查询"', f'testname="订单{marker}查询"'), encoding="utf-8")
        args = self.plan_files()
        checked, = self.invoke("inspect", self.source)
        review, = self.invoke("plan", *args)
        self.assertNotIn(marker, str((checked, review)))
        first, second = review["plan"]["targets"]
        self.assertEqual((first["name"], first["position"]), ("接口 T01", "/1/1/4"))
        self.assertEqual(second["name"], "分类查询")
        events = self.invoke("run", *args, "--approve", review["approval"],
                             "--jmeter-home", self.root / "missing-engine", code=3)
        self.assertNotIn(marker, str(events))
        entry = self.root / "output" / events[-1]["report"]
        self.assertNotIn(marker, entry.read_text(encoding="utf-8"))
        self.assertTrue(entry.parent.name.startswith("脚本-"))
        copy = entry.parent / "T01_接口T01/01_trial_1/plan.jmx"
        self.assertIn(marker, copy.read_text(encoding="utf-8"))
        self.assertEqual(self.requests, [])

    def test_unsafe_or_ambiguous_inputs_do_not_echo_values_or_overwrite_files(self):
        args = self.plan_files()
        original = self.source.read_bytes()
        for options in (
                ("--private-sheet", self.source),
                ("--private-sheet", self.root / "PRIVATE_MARKER" / "sheet.json"),
                ("--private-sheet", r"\\PRIVATE_MARKER\share\sheet.json"),
                ("--resume", self.root / "PRIVATE_MARKER"),
                ("--extra", "PRIVATE_MARKER"),
                ("--options", args[-1])):
            self.assertEqual(self.invoke("plan", *args, *options, code=2)[0]["status"], "blocked")
        for raw in ('["PRIVATE_MARKER"]', '{"PRIVATE_MARKER": ', '{"start": 10, "start": 100}'):
            args[-1].write_text(raw, encoding="utf-8")
            self.assertEqual(self.invoke("plan", *args, code=2)[0]["status"], "blocked")
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.requests, [])

    def test_refuse_missing_stale_or_changed_approvals_before_creating_a_batch(self):
        args = self.plan_files()
        approved = self.invoke("plan", *args)[0]["approval"]
        for approval in ([], ["--approve", "PRIVATE_MARKER"], ["--app", approved]):
            blocked, = self.invoke("run", *args, *approval, code=2)
            self.assertIn("批准", blocked["message"])
        (self.root / "values.csv").write_text("another\n", encoding="utf-8")
        self.assertEqual(self.invoke("run", *args, "--approve", approved, code=2)[0]["status"], "blocked")
        self.assertFalse((self.root / "output").exists())
        self.assertEqual(self.requests, [])

    def test_launch_failure_still_gives_a_local_report_and_requires_a_new_resume_decision(self):
        args = self.plan_files(limits=dict(coarse=1, fine=0, repeat=1, target_seconds=140, batch_seconds=280))
        approved = self.invoke("plan", *args)[0]["approval"]
        fail = ["--jmeter-home", self.root / "missing-engine"]
        events = self.invoke("run", *args, *fail, "--approve", approved, code=3)
        self.assertEqual([row["event"] for row in events], ["start", "choice", "stage", "target", "finish"])
        self.assertEqual(events[0]["status"], "running")
        self.assertEqual(events[1]["current"], "T01")
        self.assertEqual(events[2]["phase"], "trial")
        self.assertEqual(events[-1]["status"], "paused")
        report = Path(events[0]["report"])
        self.assertFalse(report.is_absolute())
        self.assertEqual(report.name, "index.html")
        saved = self.root / "output" / report
        self.assertIn("暂停", saved.read_text(encoding="utf-8"))
        self.assertEqual(self.invoke("run", *args, *fail, "--approve", approved, code=2)[0]["status"], "blocked")
        resume = ["--resume", saved.parent]
        new, = self.invoke("plan", *args, *resume)
        self.assertEqual(new["previous_digest"], approved)
        self.assertNotEqual(new["approval"], approved)
        rejected, = self.invoke("run", *args, *resume, *fail, "--approve", approved, code=2)
        self.assertEqual(rejected["status"], "blocked")
        resumed = self.invoke("run", *args, *resume, *fail, "--approve", new["approval"], code=3)
        self.assertNotEqual(resumed[0]["report"], events[0]["report"])
        self.assertEqual(self.requests, [])

    @local.requires_jmeter
    def test_trial_and_repeat_evidence_are_separate_when_next_target_fails(self):
        args = self.plan_files()
        plan, = self.invoke("plan", *args)
        original = self.source.read_bytes()
        events = self.invoke("run", *args, "--approve", plan["approval"], code=3)
        stages = [row for row in events if row["event"] == "stage"]
        self.assertEqual([(row["current"], row["phase"]) for row in stages],
                         [("T01", "trial"), ("T01", "coarse"), ("T01", "repeat"), ("T02", "trial")])
        self.assertEqual(stages[0]["stage"]["status"], "passed")
        self.assertEqual(stages[-1]["stage"]["status"], "failed")
        self.assertEqual(events[-1]["status"], "partial")
        self.assertEqual(events[-1]["targets"][1]["status"], "failed")
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual([(method, path) for method, path, _ in self.requests],
                         [("GET", "/read/item")] * (len(self.requests) - 1) + [("POST", "/post")])
        entry = self.root / "output" / events[-1]["report"]
        page = entry.read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE_MARKER", page)
        for row in stages[1:3]:
            stage = row["stage"]
            local_report = entry.parent / stage["directory"] / stage["report"]
            self.assertTrue(local_report.exists())
            self.assertIn(local_report.relative_to(entry.parent).as_posix(), page)
            readings = json.loads((local_report.parent / "statistics.json").read_text(encoding="utf-8"))
            self.assertEqual(float(stage["tps"]), readings["查询"]["throughput"])

    def replay_cli(self, *argv):
        with patch.object(sys, "argv", ["runner.py", *map(str, argv)]), redirect_stdout(StringIO()) as output:
            code = runner.main()
        self.assertNotIn("PRIVATE_MARKER", output.getvalue())
        return code, json.loads(output.getvalue().splitlines()[-1])

    def test_normal_completion_only_exits_zero_for_verified_winners(self):
        args = self.plan_files(selected=["T01"], repeatable=["T01"], duration=180, ramp=10)
        review, = self.invoke("plan", *args)
        replay = Replay(self)

        replay.errors["T01", "coarse", 1] = 1
        code, result = self.replay_cli("run", *args, "--approve", review["approval"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["targets"][0]["status"], "no_candidate")
        self.assertEqual(code, 4)
        replay.errors.clear()
        _, next_review = self.replay_cli("plan", *args)
        code, result = self.replay_cli("run", *args, "--approve", next_review["approval"])
        self.assertEqual(result["targets"][0]["status"], "passed")
        self.assertEqual(result["targets"][0]["winner"], 1)
        self.assertEqual(code, 0)

    def test_bundled_example_can_be_reviewed_without_an_engine_or_receiver(self):
        demo = SKILL / "assets"
        view, = self.invoke("plan", demo / "demo.jmx", "--options", demo / "demo.json")
        self.assertEqual(view["status"], "review")
        self.assertEqual(view["inspection"]["disabled"]["csv"], 1)
        self.assertEqual([t["method"] for t in view["inspection"]["targets"]], ["GET", "POST"])
        self.assertEqual(view["selected"], ["T01"])
        self.assertEqual(view["plan"]["tiers"], [1])
        self.assertEqual(view["plan"]["trial"], {"threads": 1, "loops": 1})

    def test_lost_report_update_surfaces_a_pause_and_keeps_the_prior_complete_page(self):
        args = self.plan_files(selected=["T01"], duration=180, ramp=10)
        review, = self.invoke("plan", *args)
        replay = Replay(self)
        replace = os.replace

        def disk_failure(src, dst):
            if Path(dst).name == "index.html" and replay.starts:
                raise OSError("PRIVATE_MARKER")
            replace(src, dst)

        with patch("os.replace", disk_failure):
            code, last = self.replay_cli("run", *args, "--approve", review["approval"])
        self.assertEqual(code, 3)
        self.assertEqual(last["status"], "paused")
        self.assertIn("上一次", last["reason"])
        self.assertTrue((self.root / "output" / last["report"]).is_file())
        self.assertEqual(replay.starts, [("T01", "trial", 1)])

    def test_threshold_review_retains_decimal_precision_from_json(self):
        args = self.plan_files(thresholds={"error_pct": 0.5})
        config = args[-1]
        original = config.read_text(encoding="utf-8-sig")
        config.write_text(original.replace("0.5", "0.50000000000000001"), encoding="utf-8")
        view, = self.invoke("plan", *args)
        self.assertEqual(view["plan"]["targets"][0]["thresholds"]["error_pct"], "0.50000000000000001")
