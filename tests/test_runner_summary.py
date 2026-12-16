"""Offline reports, replaying only synthetic local batches through public APIs."""

from html.parser import HTMLParser
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import shutil
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/jmeter-runner/scripts"))
from summary import render
from native import assess
import test_runner_native


class Page(HTMLParser):
    """Read the report as delivered, ignoring layout, classes and whitespace."""

    def __init__(self, path):
        super().__init__()
        self.html = path.read_text(encoding="utf-8")
        self.links, self.rows, self.words = [], [], []
        self.hidden = False
        self.feed(self.html)
        self.text = " ".join(self.words)

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.hidden = True
        if tag == "tr":
            self.rows.append([])
        if tag in ("td", "th"):
            self.cell = []
        if tag == "a":
            self.links.append(dict(attrs)["href"])

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.hidden = False
        if tag in ("td", "th"):
            self.rows[-1].append(" ".join(self.cell))
            del self.cell

    def handle_data(self, data):
        if data.strip() and not self.hidden:
            self.words.append(data.strip())
            if hasattr(self, "cell"):
                self.cell.append(data.strip())


def target(key="T01", name="主题查询", **fields):
    thresholds = dict(p95_ms="2500", error_pct="0.5", min_samples=None)
    return dict({"id": key, "name": name, "status": "pending", "winner": None,
                 "reason": "", "thresholds": thresholds, "notes": [], "stages": []}, **fields)


class Report(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        root.mkdir()
        self.addCleanup(shutil.rmtree, root)
        self.batch = root / "测试_一"
        self.batch.mkdir()

    def measure(self, phase, threads, tps, *, p95=1950, error=0.12, target_id="T01",
                label="主题查询", thresholds=None, recovered=False):
        target_dir = self.batch / f"{target_id}_{label}"
        ordinal = len(list(target_dir.glob("*"))) + 1
        path = target_dir / f"{ordinal:02}_{phase}_{threads}"
        fixture = test_runner_native.NativeStage()
        fixture.stage = path
        fixture.report(tps=tps, pct=(900, p95, 2900), error=0 if phase == "trial" else error,
                       samples=1 if phase == "trial" else 200)
        if recovered:
            (path / "report").rename(path / "report-recovered")
        result = assess(path, test_runner_native.LABEL, complete=True, **(thresholds or {}))
        self.assertIn(result["status"], ("compliant", "over"), result)
        if phase == "trial":
            result.update(status="passed", reason="业务断言通过")
        return dict(result, phase=phase, threads=threads, directory=path.relative_to(self.batch).as_posix())

    def test_configured_active_and_selected_threads_and_native_window_are_distinct(self):
        stages = [self.measure("trial", 1, 1), self.measure("coarse", 2, 1),
                  self.measure("coarse", 3, 2), self.measure("repeat", 3, 2)]
        trial, low, high, repeat = stages
        trial.update(active_threads=[1])
        high.update(active_threads=[1, 2], planned_duration=30, sample_start="2001-02-03 09:07:01.125",
                    sample_end="2001-02-03 09:07:13.250", started_at="2001-02-03T01:06:59Z")
        repeat.update(active_threads=[2, 3], planned_duration=30)
        item = target(status="passed", winner=3, stages=stages)
        page = Page(render(self.batch, dict(status="completed", tiers=[1, 2, 3], duration=30, ramp=3,
                                            targets=[item])))
        self.assertIn("1 → 2 → 3", page.text)
        self.assertIn("含升压 3 秒", page.text)
        top = dict(zip(page.rows[0], page.rows[1], strict=True))
        self.assertEqual(top["入选并发数"], "3")
        self.assertIn("设置并发数", page.rows[2])
        records = [dict(zip(page.rows[2], row, strict=True)) for row in page.rows[3:]]
        self.assertEqual([row["设置并发数"] for row in records], ["1", "2", "3", "3"])
        self.assertEqual([row["实际活跃线程数"] for row in records], ["1", "—", "1、2", "2、3"])
        self.assertEqual([row["计划时长"] for row in records], ["单次", "—", "30 秒", "30 秒"])
        self.assertEqual(records[2]["采样开始时间"], high["sample_start"])
        self.assertEqual(records[2]["采样结束时间"], high["sample_end"])
        self.assertNotIn("01:06:59", page.html)
        self.assertIn("grpThreads", page.text)

    def test_untrusted_missing_or_partial_sampling_evidence_stays_blank(self):
        stage = self.measure("coarse", 10, 100)
        stage.update(active_threads=[1, "<secret>"], planned_duration="<secret>",
                     sample_start="2001-02-03 09:07:01.125", sample_end="<secret>")
        item = target(status="running", stages=[stage])
        page = Page(render(self.batch, dict(status="running", targets=[item])))
        self.assertNotIn("secret", page.html)
        record = dict(zip(page.rows[2], page.rows[3], strict=True))
        for field in ("实际活跃线程数", "计划时长", "采样开始时间", "采样结束时间"):
            self.assertEqual(record[field], "—")
        self.assertEqual(record["设置并发数"], "10")

    def test_batch_entry_exists_at_start_and_retains_last_complete_update(self):
        item = target()
        batch = dict(status="running", reason="", targets=[item])
        entry = render(self.batch, batch)
        self.assertEqual(entry, self.batch / "index.html")
        start = Page(entry)
        for phrase in ("分享汇总前", "接口名", "链接", "错误详情", "原始材料仅留本机"):
            self.assertIn(phrase, start.text)
        self.assertIn("进行中", start.text)
        self.assertIn("未执行", start.text)
        self.assertIn("主题查询", start.rows[1][0])
        self.assertEqual(start.rows[1][1:6], ["—"] * 5)
        self.assertNotIn("0.00", start.text)
        self.assertFalse(any(link for link in start.links if not link.startswith("#")))
        item.update(status="paused", reason="缺少有效业务断言")
        batch["status"] = "paused"
        self.assertEqual(render(self.batch, batch), entry)
        last = Page(entry)
        self.assertIn("暂停", last.text)
        self.assertIn("缺少有效业务断言", last.text)
        self.assertNotIn("已完成", last.text)
        with self.assertRaises(ValueError):
            render(self.batch, {"status": "completed"})
        self.assertEqual(Page(entry).html, last.html)

    def test_fallback_retains_both_pairs_in_execution_order_while_second_target_pauses(self):
        stages = [self.measure("trial", 1, 1), self.measure("coarse", 100, 400),
                  self.measure("coarse", 150, 400), self.measure("repeat", 150, 310),
                  self.measure("repeat", 100, 390, recovered=True)]
        first = target(status="passed", winner=100, stages=stages, reason="复验通过")
        second = target("T02", "事项查询", status="paused", reason="缺少有效业务断言")
        snapshot = dict(status="partial", reason="", targets=[first, second])
        page = Page(render(self.batch, snapshot))
        self.assertIn("部分暂停", page.text)
        self.assertNotIn("已完成", page.text)
        self.assertEqual(page.rows[1][1:6], ["100", "400.00", "390.00", "1950.00 ms", "0.12%"])
        self.assertIn("递补", page.rows[1][-1])
        self.assertIn("150", page.rows[1][-1])
        self.assertIn("复验失败", page.rows[7][-2])
        self.assertIn("低于首次", page.rows[7][-2])
        self.assertIn("90%", page.rows[7][-2])
        self.assertIn("复验通过", page.rows[8][-2])
        self.assertIn("暂停", page.rows[2][-1])
        self.assertIn("离线恢复", page.text)
        self.assertEqual(page.rows[4][page.rows[3].index("样本数")], "1")
        for row, phase in zip(page.rows[4:9], ("试跑", "粗测", "粗测", "复验", "复验"), strict=True):
            self.assertIn(phase, row[0])
        self.assertEqual([[row[1], row[page.rows[3].index("总 TPS")]] for row in page.rows[4:9]],
                         [["1", "1.00"], ["100", "400.00"], ["150", "400.00"],
                          ["150", "310.00"], ["100", "390.00"]])
        reports = [href for href in page.links if not href.startswith("#")]
        self.assertEqual(reports[-5:], ["T01_主题查询/" + path for path in (
            "01_trial_1/report/index.html", "02_coarse_100/report/index.html",
            "03_coarse_150/report/index.html", "04_repeat_150/report/index.html",
            "05_repeat_100/report-recovered/index.html")])
        for link in reports:
            self.assertTrue((self.batch / link).is_file())
        second.update(status="no_candidate", reason="首档超标")
        snapshot.update(status="completed")
        finished = Page(render(self.batch, snapshot))
        self.assertIn("已完成", finished.text)
        self.assertIn("无合规档", finished.rows[2][-1])

    def test_interrupted_stages_list_materials_and_distinguish_missing_from_zero(self):
        folder = "T01_主题查询/01_trial_1"
        path = self.batch / folder
        path.mkdir(parents=True)
        for name in ("plan.jmx", "jmeter.log"):
            (path / name).write_text("example-private-marker")
        stage = dict(phase="trial", threads=1, status="unknown", directory=folder,
                     reason="无法确认本档执行完整", report=None, samples=None)
        item = target(status="paused", stages=[stage], reason="试跑证据不完整")
        batch = dict(status="paused", reason="暂停本批", targets=[item])
        page = Page(render(self.batch, batch))
        self.assertIn("不可判定", page.text)
        self.assertIn("缺少", page.text)
        self.assertIn("result.jtl", page.text)
        self.assertIn("plan.jmx", page.text)
        self.assertIn("jmeter.log", page.text)
        self.assertIn("原生报告", page.text)
        self.assertNotIn("example-private-marker", page.html)
        self.assertFalse(any(link for link in page.links if not link.startswith("#")))
        self.assertEqual(page.rows[-1][-6:-2], ["—"] * 4)
        for status, expected in (("skipped", "未执行"), ("unverified", "未复验"),
                                 ("failed", "复验失败"), ("stopped", "中止"),
                                 ("unknown", "不可判定")):
            item.update(status=status, reason="核对本次记录")
            item["stages"] = []
            self.assertIn(expected, Page(render(self.batch, batch)).rows[1][-1])
        stage.update(status="failed", samples=0, reason="零样本")
        item.update(status="failed", stages=[stage], reason="试跑无效")
        page = Page(render(self.batch, batch))
        self.assertIn("试跑失败", page.rows[1][-1])
        self.assertEqual(page.rows[-1][-6:-2], ["—", "—", "—", "0"])

    def test_chinese_private_marker_never_appears_in_names_or_report_links(self):
        marker = "隐私标记张三"
        private = self.measure("coarse", 10, 1, label=marker)
        clean = self.measure("coarse", 20, 2, label="接口T01")
        item = target(name=marker, reason=marker, stages=[private, clean])
        page = Page(render(self.batch, dict(status="running", targets=[item])))
        self.assertNotIn(marker, page.html)
        self.assertIn("T01_接口T01/01_coarse_20/report/index.html", page.links)

    def test_unknown_chinese_fragments_are_hidden_in_diagnostics_and_links(self):
        label = "绝密标记张三"
        private = self.measure("coarse", 10, 1, label=label)
        safe = self.measure("coarse", 20, 2, label="接口T01")
        safe["reason"] = "请求成功，但业务断言失败，顾小宁"
        item = target(name=label, reason="陈小可查询", notes=["李春华"], stages=[private, safe])
        page = Page(render(self.batch, dict(status="running", targets=[item], reason="叶小舟")))
        for private_text in (label, "顾小宁", "陈小可", "李春华", "叶小舟"):
            self.assertNotIn(private_text, page.html)
        self.assertIn("T01_接口T01/01_coarse_20/report/index.html", page.links)
        self.assertIn("详情已隐藏", page.text)

    def test_show_exact_numeric_quota_notes_without_allowing_path_fragments(self):
        from exploration import next_step
        stage = self.measure("coarse", 10, 400)
        plan = dict(tiers=[10], limits=dict(coarse=3, fine=3, repeat=2, target_runs=8))
        notes = next_step(plan, [stage])["notes"]
        quota = "本接口正式执行 1/8 次。粗测 1/3，细测 0/3，复验 0/2。"
        notes.extend([quota + "检查/记录", quota.replace("1/3", "3/1/3")])
        item = target(status="running", stages=[stage], notes=notes)
        page = Page(render(self.batch, dict(status="running", targets=[item])))
        self.assertIn(quota, page.text)
        self.assertNotIn("检查/记录", page.text)
        self.assertNotIn("3/1/3", page.text)

    def test_same_named_batches_keep_relative_reports_and_never_emit_private_fields(self):
        marker = "SYNTHETIC_PRIVATE_MARKER"
        self.batch = self.batch.parent / f"{marker}_1130"
        self.batch.mkdir()
        first = self.measure("coarse", 30, 10)
        old_entry = render(self.batch, dict(status="running", reason="", targets=[target(stages=[first])]))
        saved = old_entry.read_bytes()
        self.batch = self.batch.parent / f"{marker}_1150"
        self.batch.mkdir()
        item = self.measure("coarse", 30, 20, label="接口T01")
        item["reason"] = 'Cookie: user=' + marker
        raw = f'{marker}<script>alert(1)</script>'
        raw_report = f'../{marker}_1130/T01_主题查询/01_coarse_30/report/index.html'
        failures = [dict(phase="fine", threads=31, status="unknown", samples=None,
                         reason=raw, directory=folder, report=report) for folder, report in (
            (item["directory"], raw_report),
            (f"T01_{marker}/02_fine_31", "report/index.html"),
            ("T01_接口T01/02_fine_31", "https://example.invalid/" + marker))]
        snapshot = dict(status="paused", reason=marker, secret=marker, targets=[
            target(name=raw, reason="口令=" + marker, notes=[raw], status="paused", stages=[item, *failures])])
        page = Page(render(self.batch, snapshot))
        self.assertNotIn(marker, page.html)
        self.assertNotIn(marker, Page(old_entry).html)
        self.assertNotIn("example.invalid", page.html)
        self.assertNotIn("alert(1)", page.html)
        self.assertNotIn(str(self.batch.parent), page.html)
        self.assertEqual(old_entry.read_bytes(), saved)
        new_links = [link for link in page.links if not link.startswith("#")]
        self.assertEqual(new_links, ["T01_接口T01/01_coarse_30/report/index.html"])
        self.assertIn("T01_主题查询/01_coarse_30/report/index.html", Page(old_entry).links)
        self.assertIn("20.00", page.rows[3])
        self.assertIn("10.00", Page(old_entry).rows[3])

    def test_three_offline_charts_keep_same_thread_pairs_native_precision_and_local_thresholds(self):
        stages = [self.measure("trial", 1, 99), self.measure("coarse", 100, 350),
                  self.measure("coarse", 150, 400), self.measure("repeat", 150, 310, error=0.501)]
        options = dict(target_id="T02", label="事项查询", thresholds={
            "error_pct": "1.25", "p95_ms": "2000", "min_samples": 100})
        other = [self.measure("coarse", 50, 3.806, **options),
                 self.measure("fine", 51, 3.814, **options),
                 self.measure("repeat", 51, 3.814, **options)]
        batch = dict(status="completed", reason="", targets=[
            target(status="failed", stages=stages, reason="复验超标"),
            target("T02", "事项查询", status="passed", winner=51, stages=other, thresholds=options["thresholds"])])
        page = Page(render(self.batch, batch))
        self.assertNotRegex(page.html, r"<(?:script|link|img)\b|https?://")
        charts = [ET.fromstring(svg) for svg in re.findall(r"<svg\b.*?</svg>", page.html, re.S)]
        self.assertEqual(len(charts), 6)
        for chart, title in zip(charts, ("总 TPS", "P95", "错误率") * 2, strict=True):
            self.assertIn(title, chart.attrib["aria-label"])
            self.assertIn("并发数", "".join(chart.itertext()))
            self.assertTrue(chart.findall('.//*[@tabindex="0"]'))

        def points(chart):
            return [point.text for point in chart.findall(".//title") if "并发" in point.text]
        self.assertEqual(len(points(charts[0])), 3)
        self.assertTrue(any("150 并发" in p and "首次" in p and "400" in p for p in points(charts[0])))
        self.assertTrue(any("150 并发" in p and "复验" in p and "310" in p for p in points(charts[0])))
        self.assertTrue(any("0.501" in p for p in points(charts[2])))
        for metric in ("3.806", "3.814"):
            self.assertTrue(any(metric in p for p in points(charts[3])))
        self.assertIn("3.81", page.rows[2])
        self.assertIn("0.50%", page.rows[7])
        self.assertIn("0.501", page.text)
        self.assertIn("少样本", page.text)
        for chart, limit in zip(charts, (None, "2500 ms", "0.5%", None, "2000 ms", "1.25%")):
            lines = [line for line in chart.findall(".//line") if "上限" in line.get("aria-label", "")]
            self.assertEqual(len(lines), int(bool(limit)))
            if limit:
                self.assertIn(limit, lines[0].get("aria-label"))
                self.assertEqual(lines[0].get("y1"), lines[0].get("y2"))

    def test_trend_uses_native_order_by_threads_and_names_both_limits_of_the_evidence(self):
        history = [self.measure("coarse", 50, 300), self.measure("coarse", 150, 350),
                   self.measure("fine", 100, 400), self.measure("repeat", 100, 390)]
        item = target(status="passed", winner=100, stages=history, notes=["细测次数已用尽"])
        snapshot = dict(status="completed", reason="", tiers=[50, 100, 150, 200], targets=[item])
        page = Page(render(self.batch, snapshot))
        for text in ("100 并发", "峰值", "回落", "建议", "50–100", "未测", "51–99", "151–200",
                     "细测次数已用尽", "判定原值", "少样本"):
            self.assertIn(text, page.text)
        item.update(status="unverified", winner=None, stages=history[:2], reason="预算不足")
        snapshot["tiers"] = [50, 150]
        limited = Page(render(self.batch, snapshot))
        self.assertIn("尚未探明性能上限", limited.text)
        self.assertIn("未复验", limited.text)
        self.assertIn("不足以推荐", limited.text)
        item.update(stages=history[:1])
        sparse = Page(render(self.batch, snapshot))
        self.assertIn("不足以判断", sparse.text)
        self.assertNotIn("尚未探明性能上限", sparse.text)

    def test_report_and_exploration_agree_at_and_below_exact_decimal_cutoff(self):
        from exploration import next_step
        first = self.measure("coarse", 10, 400)
        first.update(tps="400.00000000000000000000000001")
        repeat = self.measure("repeat", 10, 360)
        plan = dict(tiers=[10], limits=dict(coarse=1, fine=0, repeat=1, target_runs=2), repeat_min_pct=90)
        for later, passed in [("360.000000000000000000000000008", False),
                              ("360.000000000000000000000000009", True)]:
            stages = [first, dict(repeat, tps=later)]
            result = next_step(plan, stages)
            self.assertEqual(result["status"], "passed" if passed else "failed")
            item = target(status="passed", winner=10, stages=stages)
            page = Page(render(self.batch, dict(status="completed", targets=[item])))
            self.assertEqual(page.rows[1][1], "10" if passed else "—")
            self.assertIn("复验通过" if passed else "复验失败", page.rows[-1][-2])

    def test_incomplete_pairs_never_publish_an_approved_reading_or_fake_an_all_clear(self):
        first = self.measure("coarse", 150, 400)
        failed = self.measure("repeat", 150, 359.99999)
        item = target(status="passed", winner=150, stages=[first], reason="复验通过")
        batch = dict(status="completed", reason="", targets=[item])
        for stages in ([first], [first, failed], [first, dict(failed, tps=None)],
                       [first, dict(failed, status="paused")]):
            with self.subTest(stages=len(stages)):
                item.update(stages=stages)
                page = Page(render(self.batch, batch))
                self.assertEqual(page.rows[1][1:6], ["—"] * 5)
                self.assertIn("不可判定", page.rows[1][-1])
                self.assertNotIn("已完成", page.text)
        exact = self.measure("repeat", 150, 360)
        item.update(stages=[first, exact])
        self.assertEqual(Page(render(self.batch, batch)).rows[1][1:4], ["150", "400.00", "360.00"])
