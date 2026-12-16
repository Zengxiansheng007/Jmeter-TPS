"""Runner #15. Replay one target against the public decision interface."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/jmeter-runner/scripts"))
from exploration import next_step


def plan(*tiers, **limits):
    return {"tiers": list(tiers), "repeat_min_pct": 90,
            "limits": {"coarse": 5, "fine": 3, "repeat": 2, "target_runs": 10, **limits}}


def stage(threads, tps, status="compliant", phase="coarse"):
    return {"threads": threads, "phase": phase, "status": status, "tps": tps}


class Exploration(unittest.TestCase):
    def test_coarse_follows_the_approved_ladder_including_the_short_last_step(self):
        approved = plan(10, 60, 100)
        history = [stage(1, 999, "passed", "trial")]
        for threads in (10, 60, 100):
            step = next_step(approved, history)
            self.assertEqual((step["phase"], step["threads"]), ("coarse", threads))
            self.assertEqual(step["status"], "running")
            self.assertIsNone(step["winner"])
            history.append(stage(threads, 100))

    def test_over_at_the_floor_stops_without_extrapolating_below_the_approved_range(self):
        choice = next_step(plan(10, 60, 100), [stage(10, 99, "over")])
        self.assertEqual((choice["phase"], choice["threads"]), ("done", None))
        self.assertEqual(choice["status"], "no_candidate")
        self.assertIn("本次未找到合规档", choice["reason"])
        self.assertIn("11–100", "".join(choice["notes"]))

    def test_over_narrows_the_last_valid_bracket_even_when_higher_tiers_remain(self):
        approved = plan(100, 150, 200)
        history = [stage(100, 400), stage(150, 600, "over")]
        for threads, status in [(125, "compliant"), (137, "over"), (131, "compliant")]:
            step = next_step(approved, history)
            self.assertEqual((step["phase"], step["threads"]), ("fine", threads))
            self.assertIn("超标", step["reason"])
            history.append(stage(threads, 450, status, "fine"))

    def test_adjacent_integers_go_directly_to_repeat(self):
        step = next_step(plan(100, 101), [stage(100, 410), stage(101, 420, "over")])
        self.assertEqual((step["phase"], step["threads"]), ("repeat", 100))
        self.assertIn("整数", "".join(step["notes"]))

    def test_native_tps_outweighs_display_rounding_and_trial_tps_is_excluded(self):
        from test_runner_native import LABEL, NativeStage
        from native import assess

        reports = NativeStage()
        reports.setUp()
        self.addCleanup(reports.doCleanups)
        history = [stage(1, 999, "passed", "trial")]
        for i, (threads, tps) in enumerate([(10, 3.8), (60, 3.814), (100, 3.806)], 1):
            reports.stage = reports.stage.parent / f"{i:02}_coarse_{threads}"
            reports.report(tps=tps)
            sample = assess(reports.stage, LABEL, complete=True)
            history.append(dict(sample, phase="coarse", threads=threads))
        self.assertEqual([s["display"]["tps"] for s in history[2:]], ["3.81", "3.81"])
        step = next_step(plan(10, 60, 100, fine=0), history)
        self.assertEqual((step["phase"], step["threads"]), ("repeat", 60))
        self.assertIn("3.814", step["reason"])

    def test_at_the_ceiling_keeps_rising_tps_and_unmeasured_gaps_visible(self):
        choice = next_step(plan(10, 60, 100), [stage(10, 10), stage(60, 20), stage(100, 21)])
        self.assertEqual((choice["phase"], choice["threads"]), ("repeat", 100))
        notes = "".join(choice["notes"])
        self.assertIn("尚未探明性能上限", notes)
        self.assertIn("10、60、100", notes)
        self.assertIn("11–59、61–99", notes)

    def test_probe_both_sides_of_the_original_peak_even_if_first_probe_wins(self):
        for tiers, left, right in [((50, 100, 150), 75, 125), ((10, 60, 100), 35, 80)]:
            approved = plan(*tiers)
            history = [stage(n, tps) for n, tps in zip(tiers, [120, 230, 210])]
            for threads in (left, right):
                step = next_step(approved, history)
                self.assertEqual((step["phase"], step["threads"]), ("fine", threads))
                self.assertIn("峰值", step["reason"])
                history.append(stage(threads, 250 if threads == left else 240, phase="fine"))
            choice = next_step(approved, history)
            self.assertEqual((choice["phase"], choice["threads"]), ("repeat", left))

    def test_peak_probes_and_boundary_search_share_one_fine_allowance(self):
        history = [stage(10, 90), stage(60, 120), stage(100, 100), stage(35, 50, "over", "fine")]
        step = next_step(plan(10, 60, 100, fine=2), history)
        self.assertEqual((step["phase"], step["threads"]), ("fine", 22))
        limited = next_step(plan(10, 60, 100, fine=1), history)
        self.assertEqual((limited["phase"], limited["threads"]), ("repeat", 60))
        self.assertIn("细测额度", "".join(limited["notes"]))

    def test_shortened_allowances_save_one_slot_for_repeat(self):
        peak = [stage(10, 90), stage(60, 150), stage(100, 100)]
        for limits, history, expected in [
            ({"target_runs": 2}, peak[:1], 10),
            ({"coarse": 2}, peak[:2], 60),
            ({"target_runs": 4}, peak, 60),
            ({"target_runs": 3}, [stage(10, 90), stage(60, 50, "over")], 10),
            ({"fine": 1}, peak + [stage(35, 180, phase="fine")], 35),
        ]:
            with self.subTest(limits=limits):
                step = next_step(plan(10, 60, 100, **limits), history)
                self.assertEqual((step["phase"], step["threads"]), ("repeat", expected))
                self.assertIn("额度", "".join(step["notes"]))

    def test_when_even_one_repeat_is_unaffordable_do_not_start_another_stage(self):
        for limits, history in [({"target_runs": 1}, []), ({"coarse": 0}, []),
                                ({"repeat": 0}, [stage(10, 200)]),
                                ({"target_runs": 2}, [stage(10, 200), stage(60, 210)])]:
            with self.subTest(limits=limits):
                step = next_step(plan(10, 60, 100, **limits), history)
                self.assertEqual((step["phase"], step["status"]), ("done", "unverified"))
                self.assertIsNone(step["winner"])
                self.assertIn("额度", step["reason"])

    def test_only_a_real_tie_prefers_more_threads_and_ninety_percent_is_inclusive(self):
        approved = plan(100, 150, repeat=1, target_runs=3)
        history = [stage(100, "400"), stage(150, "400.0")]
        choice = next_step(approved, history)
        self.assertEqual((choice["phase"], choice["threads"]), ("repeat", 150))
        self.assertIn("并列", choice["reason"])
        history.append(stage(150, "360", phase="repeat"))
        result = next_step(approved, history)
        self.assertEqual((result["phase"], result["status"], result["winner"]), ("done", "passed", 150))
        self.assertIn("400.0", result["reason"])
        self.assertIn("360", result["reason"])
        self.assertIn("90%", result["reason"])

    def test_only_an_eligible_second_choice_can_replace_a_failed_repeat(self):
        for status, later, why in [("compliant", "310", "90%"), ("over", "420", "超标")]:
            with self.subTest(status=status):
                approved = plan(100, 150)
                history = [stage(100, 400), stage(150, 400), stage(150, later, status, "repeat")]
                retry = next_step(approved, history)
                self.assertEqual((retry["phase"], retry["threads"]), ("repeat", 100))
                self.assertIn("递补", retry["reason"])
                history.append(stage(100, 390, phase="repeat"))
                result = next_step(approved, history)
                self.assertEqual((result["status"], result["winner"]), ("passed", 100))
                self.assertIn("递补", result["reason"])
                self.assertIn("400", result["reason"])
                self.assertIn("390", result["reason"])
                record = "".join(result["notes"])
                for detail in ("150", later, why, "未通过"):
                    self.assertIn(detail, record)

    def test_untried_candidates_stay_unverified_and_failed_candidates_never_repeat_again(self):
        history = [stage(100, 400), stage(150, 400), stage(150, 310, phase="repeat")]
        for limits in ({"repeat": 1}, {"target_runs": 3}):
            with self.subTest(limits=limits):
                result = next_step(plan(100, 150, **limits), history)
                self.assertEqual((result["status"], result["winner"]), ("unverified", None))
                self.assertIn("100", result["reason"])
                self.assertIn("未复验", result["reason"])
                self.assertIn("额度", result["reason"])
        history.append(stage(100, "359.99999999999999999", phase="repeat"))
        result = next_step(plan(100, 150, repeat=3), history)
        self.assertEqual((result["status"], result["winner"]), ("failed", None))
        self.assertIn("复验未通过", result["reason"])

    def test_invalid_unknown_and_interrupted_stages_never_prompt_probes_or_fallback(self):
        for phase in ("coarse", "repeat"):
            for status, expected in [("invalid", "paused"), ("unknown", "paused"),
                                     ("paused", "paused"), ("stopped", "stopped")]:
                with self.subTest(phase=phase, status=status):
                    history = [stage(10, 100), stage(60, 200)]
                    history.append(stage(60 if phase == "repeat" else 100, None, status, phase))
                    decision = next_step(plan(10, 60, 100), history)
                    self.assertEqual((decision["phase"], decision["status"]), ("done", expected))
                    self.assertIsNone(decision["winner"])

    def test_mismatched_or_duplicate_repeat_never_borrows_another_tiers_first_value(self):
        history = [stage(100, 400), stage(150, 400)]
        for repeats in [[stage(100, 390, phase="repeat")],
                        [stage(150, 310, phase="repeat"), stage(150, 390, phase="repeat")]]:
            result = next_step(plan(100, 150), history + repeats)
            self.assertEqual((result["status"], result["winner"]), ("paused", None))
            self.assertIn("复验", result["reason"])

    def test_shortened_budget_and_ceiling_observations_stay_visible_after_repeat(self):
        history = [stage(10, 50), stage(60, 100), stage(100, 200), stage(100, 190, phase="repeat")]
        result = next_step(plan(10, 60, 100, target_runs=4), history)
        notes = "".join(result["notes"])
        self.assertIn("尚未探明性能上限", notes)
        self.assertIn("4/4", notes)
        self.assertIn("1/2", notes)
        self.assertIn("11–59、61–99", notes)
        limited = next_step(plan(10, 60, 100, target_runs=2), [stage(10, 50), stage(10, 49, phase="repeat")])
        self.assertIn("预留", "".join(limited["notes"]))

    def test_use_full_decimal_precision_for_the_repeat_cutoff(self):
        history = [stage(100, "400.00000000000000000000000001"), stage(100, "360", phase="repeat")]
        result = next_step(plan(100), history)
        self.assertEqual((result["status"], result["winner"]), ("failed", None))

    def test_missing_or_non_numeric_tps_and_inconsistent_history_pause_safely(self):
        for history in [[stage(10, None)], [stage(10, "private-marker")], [stage(10, "NaN")],
                        [stage(10, "Infinity")], [stage(10, -1)], [stage(60, 200)],
                        [stage(10, 200), stage(10, 199)], [stage(10, 200), stage(101, 220, phase="fine")]]:
            with self.subTest(history=history):
                result = next_step(plan(10, 60, 100), history)
                self.assertEqual((result["phase"], result["status"]), ("done", "paused"))
                self.assertNotIn("private-marker", str(result))

    def test_a_partial_or_aborted_stage_keeps_prior_failed_repeat_visible(self):
        history = [stage(100, 400), stage(150, 400),
                   stage(150, 310, phase="repeat"), stage(100, None, "stopped", "repeat")]
        result = next_step(plan(100, 150), history)
        self.assertEqual((result["status"], result["winner"]), ("stopped", None))
        self.assertIn("310", "".join(result["notes"]))
        self.assertIn("未通过", "".join(result["notes"]))

    def test_an_incomplete_first_measurement_is_not_part_of_the_measured_range(self):
        history = [stage(10, 100), stage(60, None, "invalid")]
        result = next_step(plan(10, 60, 100), history)
        self.assertIn("60", result["reason"])
        self.assertIn("实测并发 10。", "".join(result["notes"]))

    def test_replay_rejects_extra_unapproved_stages_even_if_their_tps_is_high(self):
        for history in [
            [stage(10, 30), stage(100, 500, phase="other")],
            [stage(10, 30), stage(60, 200, "over"), stage(100, 500)],
            [stage(10, 30), stage(60, 200), stage(100, 500),
             stage(100, 310, phase="repeat"), stage(60, 190, phase="repeat")],
        ]:
            with self.subTest(history=history):
                result = next_step(plan(10, 60, 100, repeat=1), history)
                self.assertEqual((result["status"], result["winner"]), ("paused", None))
