"""Runner issue 13. Exercise the public stage reader against local JMeter artifacts."""

from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/jmeter-runner/scripts"))
from jmeter_cli import report_title
from native import assess


LABEL = "查询"


class NativeStage(unittest.TestCase):
    def setUp(self):
        temp = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        temp.mkdir()
        self.addCleanup(shutil.rmtree, temp)
        self.stage = temp / "批次" / "T01" / "01-coarse"
        self.stage.mkdir(parents=True)
        (self.stage / "jmeter.log").write_text("summary = 3 in 3s = 0.9/s", encoding="utf-8")

    def report(self, *, tps=3.814, error=0.5, samples=200, pct=(120, 2500, 2800),
               percentiles=(90, 95, 99), period=None):
        report = self.stage / "report"
        js = report / "content/js"
        js.mkdir(parents=True, exist_ok=True)
        title = report_title(self.stage, LABEL)
        index = f'<title>{title}</title><table id="statisticsTable"></table><script src="content/js/dashboard.js"></script>'
        if period:
            index += (f'<tr><td>Start Time</td><td>"{period[0]}"</td></tr>'
                      f'<tr><td>End Time</td><td>"{period[1]}"</td></tr>')
        (report / "index.html").write_text(index, encoding="utf-8")
        table = {
            "titles": ["Label", "#Samples", "FAIL", "Error %", "Average", "Min", "Max", "Median",
                       *(f"{n}th pct" for n in percentiles), "Transactions/s", "Received", "Sent"],
            "items": [{"data": [LABEL, samples, 1, error, 100, 80, 3000, 95, *pct, tps, 1, 2]}],
        }
        (js / "dashboard.js").write_text(
            'createTable($("#statisticsTable"), ' + json.dumps(table) + ', function(index, item){});',
            encoding="utf-8",
        )
        row = {"transaction": LABEL, "sampleCount": samples, "errorPct": error, "throughput": tps,
               "pct1ResTime": pct[0], "pct2ResTime": pct[1], "pct3ResTime": pct[2]}
        stats = {"Total": dict(row, transaction="Total", throughput=77), LABEL: row}
        (report / "statistics.json").write_text(json.dumps(stats), encoding="utf-8")

    def test_target_row_and_actual_percentile_order_keep_json_precision(self):
        self.report(pct=(2500, 2800, 120), percentiles=(95, 99, 90))
        result = assess(self.stage, LABEL, complete=True, percentiles=(95, 99, 90))
        self.assertEqual(result["status"], "compliant")
        self.assertEqual(result["report"], "report/index.html")
        self.assertEqual(result["samples"], 200)
        self.assertEqual(result["tps"], "3.814")
        self.assertEqual(result["error_pct"], "0.5")
        self.assertEqual(result["p95_ms"], "2500")
        self.assertEqual(result["display"]["tps"], "3.81")
        self.report(tps=3.806)
        lower = assess(self.stage, LABEL, complete=True)
        self.assertEqual((lower["tps"], lower["display"]["tps"]), ("3.806", "3.81"))
        json.dumps(result)

    def test_report_period_and_thread_observations_are_native_not_inferred(self):
        begin, end = "2001-02-03 09:07:01.125", "2001-02-03 09:07:13.250"
        self.report(samples=3, period=(begin, end))
        jtl = self.stage / "result.jtl"
        rows = ("timeStamp,elapsed,label,responseCode,success,grpThreads,allThreads\n"
                f"{begin},125,查询,200,true,1,8\n"
                "2001-02-03 09:07:02.000,100,查询,200,true,3,9\n"
                "2001-02-03 09:07:12.500,750,查询,200,true,1,8\n")
        jtl.write_text(rows, encoding="utf-8")
        result = assess(self.stage, LABEL, complete=True)
        self.assertEqual(result["status"], "compliant", result)
        self.assertEqual((result["sample_start"], result["sample_end"]), (begin, end))
        self.assertEqual(result["active_threads"], [1, 3])
        self.assertEqual((result["tps"], result["p95_ms"]), ("3.814", "2500"))

        self.report(samples=3, period=("71", "713"))
        jtl.write_text(rows.replace("grpThreads", "unused"), encoding="utf-8")
        legacy = assess(self.stage, LABEL, complete=True)
        self.assertEqual(legacy["status"], "compliant")
        for field in ("sample_start", "sample_end", "active_threads"):
            self.assertIsNone(legacy.get(field))
        jtl.write_text(rows.replace("09:07:02.000", "09:07:66.000"), encoding="utf-8")
        self.assertEqual(assess(self.stage, LABEL, complete=True)["status"], "unknown")

    def test_below_minimum_keeps_verified_observations_but_no_rankable_metrics(self):
        start, end = "2024-12-24 08:26:40.000", "2024-12-24 08:26:42.500"
        self.report(samples=3, period=(start, end))
        jtl = self.jtl()
        result = assess(self.stage, LABEL, complete=True, min_samples=4)
        self.assertEqual((result["status"], result["samples"]), ("invalid", 3))
        self.assertEqual((result.get("sample_start"), result.get("sample_end")), (start, end))
        self.assertEqual(result["active_threads"], [2])
        for key in ("tps", "p95_ms", "error_pct"):
            self.assertIsNone(result[key])
        jtl.write_bytes(b"".join(jtl.read_bytes().splitlines(keepends=True)[:-1]))
        partial = assess(self.stage, LABEL, complete=True, min_samples=4)
        self.assertEqual(partial["status"], "unknown")
        for key in ("sample_start", "sample_end", "active_threads"):
            self.assertIsNone(partial.get(key))

    def test_only_effective_thresholds_apply_to_original_values(self):
        self.report(error=0.501)
        result = assess(self.stage, LABEL, complete=True)
        self.assertEqual(result["status"], "over")
        self.assertIn("0.501", result["reason"])
        self.assertEqual(result["display"]["error_pct"], "0.50")
        override = assess(self.stage, LABEL, complete=True, error_pct="0.501")
        self.assertEqual(override["status"], "compliant")
        self.assertIn("少样本", override["reason"])
        strict = assess(self.stage, LABEL, complete=True, p95_ms="2499.999", error_pct=1)
        self.assertEqual(strict["status"], "over")
        self.assertIn("P95", strict["reason"])
        self.assertEqual(assess(self.stage, LABEL, complete=True)["status"], "over")

    def test_invalid_execution_takes_priority_over_threshold_violations(self):
        for count, complete, minimum, status, reason in [
            (0, True, None, "invalid", "零样本"),
            (99, True, 100, "invalid", "下限"),
            (100, True, 100, "over", "错误率"),
            (100, False, None, "invalid", "提前"),
            (100, None, None, "unknown", "完整"),
        ]:
            with self.subTest(samples=count, complete=complete, minimum=minimum):
                self.report(error=2, samples=count)
                result = assess(self.stage, LABEL, complete=complete, min_samples=minimum)
                self.assertEqual(result["status"], status)
                self.assertIn(reason, result["reason"])
                if complete:
                    self.assertEqual(result["samples"], count)
                if minimum is not None:
                    self.assertNotIn("少样本", result["reason"])

    def test_copied_execution_or_wrong_label_cannot_be_used_as_evidence(self):
        self.report()
        base = self.stage.parents[2]
        for parts in [("其他批次", "T01", "01-coarse"), ("批次", "T02", "01-coarse"),
                      ("批次", "T01", "02-repeat")]:
            with self.subTest(stage=parts):
                copied = shutil.copytree(self.stage, base.joinpath(*parts))
                result = assess(copied, LABEL, complete=True)
                self.assertEqual(result["status"], "unknown")
                self.assertIn("批次", result["reason"])
        moved = shutil.copytree(self.stage, base / "搬迁" / "批次" / "T01" / "01-coarse")
        self.assertEqual(assess(moved, LABEL, complete=True)["status"], "compliant")
        self.assertEqual(assess(self.stage, "其他", complete=True)["status"], "unknown")

    def test_foreign_dashboard_stops_the_batch_even_with_a_malformed_or_empty_jtl(self):
        self.report(samples=3)
        path = self.jtl()
        for body in (b"bad header\n", path.read_bytes().splitlines(keepends=True)[0], b""):
            with self.subTest(bytes=len(body)):
                path.write_bytes(body)
                other = self.stage.parents[2] / uuid.uuid4().hex / "T01" / "01-coarse"
                shutil.copytree(self.stage, other)
                result = assess(other, LABEL, complete=True, require_summary=True)
                self.assertEqual(result["scope"], "batch")
                self.assertIn("批次", result["reason"])
                self.assertIsNone(result["report"])
                self.assertIsNone(result["tps"])

    def test_unmodified_external_dashboard_requires_explicit_provenance(self):
        self.report()
        index = self.stage / "report/index.html"
        old = index.read_text(encoding="utf-8")
        source = "Apache JMeter Dashboard"
        index.write_text(old.replace(report_title(self.stage, LABEL), source), encoding="utf-8")
        self.assertEqual(assess(self.stage, LABEL, complete=True)["status"], "unknown")
        verified = assess(self.stage, LABEL, complete=True, source_title=source)
        self.assertEqual(verified["status"], "compliant")

    def test_missing_or_mixed_target_never_uses_total_row(self):
        self.report()
        path = self.stage / "report/statistics.json"
        stats = json.loads(path.read_text(encoding="utf-8"))
        for change in ["extra", "missing", "renamed", "duplicate"]:
            with self.subTest(change=change):
                changed = dict(stats)
                if change == "extra":
                    changed["example-private-marker"] = stats[LABEL]
                elif change == "missing":
                    del changed[LABEL]
                elif change == "renamed":
                    changed[LABEL] = dict(stats[LABEL], transaction="example-private-marker")
                text = json.dumps(changed)
                if change == "duplicate":
                    text = '{"查询": {}, ' + text[1:]
                path.write_text(text, encoding="utf-8")
                result = assess(self.stage, LABEL, complete=True)
                self.assertEqual(result["status"], "invalid" if change == "extra" else "unknown")
                self.assertIsNone(result["tps"])
                self.assertNotIn("example-private-marker", json.dumps(result, ensure_ascii=False))

    def test_no_substitution_for_missing_or_invalid_native_metrics(self):
        self.report()
        path = self.stage / "report/statistics.json"
        stats = json.loads(path.read_text(encoding="utf-8"))
        for key, value, name in [
            ("throughput", None, "throughput"), ("pct2ResTime", None, "P95"),
            ("sampleCount", None, "sampleCount"), ("errorPct", None, "errorPct"),
            ("throughput", float("inf"), "throughput"), ("pct2ResTime", -1, "P95"),
            ("errorPct", 101, "errorPct"), ("errorPct", float("nan"), "errorPct"),
            ("sampleCount", 1.5, "sampleCount"), ("sampleCount", True, "sampleCount"),
            ("throughput", "private-text", "throughput"),
        ]:
            with self.subTest(key=key, value=value):
                row = dict(stats[LABEL])
                if value is None:
                    del row[key]
                else:
                    row[key] = value
                path.write_text(json.dumps({"Total": stats["Total"], LABEL: row}), encoding="utf-8")
                result = assess(self.stage, LABEL, complete=True)
                self.assertEqual(result["status"], "unknown")
                self.assertIn(name, result["reason"])
                self.assertNotIn("private-text", str(result))
                self.assertFalse((self.stage / "report-recovered").exists())

    def test_only_5_6_3_statistics_table_with_consistent_p95_is_usable(self):
        for titles, config in [((95, 90, 99), (90, 95, 99)), ((90, 92, 99), (90, 92, 99)),
                               ((95, 95, 99), (95, 95, 99))]:
            with self.subTest(titles=titles, config=config):
                self.report(percentiles=titles)
                result = assess(self.stage, LABEL, complete=True, percentiles=config)
                self.assertEqual(result["status"], "unknown")
                self.assertIn("P95", result["reason"])
        self.report()
        script = self.stage / "report/content/js/dashboard.js"
        original = script.read_text(encoding="utf-8")
        for text in ["", original.replace("statisticsTable", "otherTable"),
                     original.replace("95th pct", "P90"), original.replace('"items":', '"extra":'),
                     original.replace(json.dumps(LABEL), '"other"')]:
            with self.subTest(length=len(text)):
                script.write_text(text, encoding="utf-8")
                self.assertEqual(assess(self.stage, LABEL, complete=True)["status"], "unknown")

    def test_swapped_statistics_file_cannot_override_current_dashboard(self):
        self.report()
        stats = self.stage / "report/statistics.json"
        for key, value in [("throughput", 3.806), ("sampleCount", 201), ("pct2ResTime", 2510), ("errorPct", 0.501)]:
            with self.subTest(key=key):
                self.report()
                data = json.loads(stats.read_text(encoding="utf-8"))
                data[LABEL][key] = value
                stats.write_text(json.dumps(data), encoding="utf-8")
                self.assertEqual(assess(self.stage, LABEL, complete=True)["status"], "unknown")

    def jtl(self, url=""):
        path = self.stage / "result.jtl"
        path.write_text(
            "timeStamp,elapsed,label,responseCode,responseMessage,threadName,dataType,success,"
            "failureMessage,bytes,sentBytes,grpThreads,allThreads,URL,Latency,IdleTime,Connect\n"
            f"1735000000000,2500,{LABEL},200,OK,线程 1-1,text,true,,10,10,2,2,{url},2000,0,10\n"
            f"1735000000100,1100,{LABEL},200,OK,线程 1-2,text,false,error,10,10,2,2,{url},1000,0,10\n"
            f"1735000001100,1000,{LABEL},200,OK,线程 1-2,text,true,,10,10,2,2,{url},1000,0,10\n",
            encoding="utf-8",
        )
        return path

    def test_partial_report_is_never_regenerated_even_with_complete_jtl(self):
        self.report(samples=3)
        self.jtl()
        path = self.stage / "report/statistics.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        del rows[LABEL]["pct2ResTime"]
        path.write_text(json.dumps(rows), encoding="utf-8")
        for missing in ("pct2ResTime", "statistics.json", "index.html"):
            with self.subTest(missing=missing):
                if missing.endswith((".json", ".html")):
                    (self.stage / "report" / missing).unlink()
                result = assess(self.stage, LABEL, complete=True)
                self.assertEqual(result["status"], "unknown")
                self.assertFalse((self.stage / "report-recovered").exists())

    def test_recovery_requires_complete_single_target_csv(self):
        path = self.jtl()
        good = path.read_text(encoding="utf-8")
        for complete, body, status, why in [
            (None, good, "unknown", "完整"),
            (False, good, "invalid", "提前"),
            (True, good.replace(LABEL, "other", 1), "invalid", "目标"),
            (True, good[:good.index("\n") + 1], "invalid", "零样本"),
            (True, good[:-5], "unknown", "JTL"),
            (True, good.replace(",false,", ",maybe,"), "unknown", "JTL"),
            (True, "label\n查询\n", "unknown", "JTL"),
            (True, "", "unknown", "JTL"),
        ]:
            with self.subTest(complete=complete, length=len(body)):
                path.write_text(body, encoding="utf-8")
                result = assess(self.stage, LABEL, complete=complete)
                self.assertEqual(result["status"], status)
                self.assertIn(why, result["reason"])
                self.assertFalse((self.stage / "report-recovered").exists())

    def test_complete_csv_rows_cannot_disguise_a_truncated_jtl_during_recovery(self):
        path = self.jtl()
        path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[:-1]))
        marker = "INFO [tid=40] o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test\n"
        summary = ("INFO [tid=40] o.a.j.r.Summariser: summary = 3 in 00:00:03 = 0.9/s "
                   "Avg: 10 Min: 9 Max: 13 Err: 0 (0.00%)\n")
        plus = summary.replace("summary =", "summary +")
        for log in ("summary = 3 in 3s = 0.9/s", marker + summary, marker + plus, marker, summary + marker,
                    plus + marker + plus.replace("3 in", "2 in")):
            with self.subTest(log=log):
                (self.stage / "jmeter.log").write_text(log, encoding="utf-8")
                result = assess(self.stage, LABEL, complete=True, jmeter_home=self.stage / "no-engine")
                self.assertIn("完整", result["reason"])
                self.assertNotIn("生成失败", result["reason"])
                self.assertEqual(result["status"], "unknown")
                self.assertIsNone(result["samples"])
                self.assertIsNone(result["tps"])
                self.assertFalse((self.stage / "report-recovered").exists())
        self.report(samples=3)
        result = assess(self.stage, LABEL, complete=True)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("JTL", result["reason"])

    def test_matching_dashboard_and_truncated_jtl_cannot_override_the_engine_total(self):
        jtl = self.jtl()
        original = jtl.read_bytes()
        marker = "INFO [tid=40] o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test\n"
        summary = ("INFO [tid=40] o.a.j.r.Summariser: summary = 3 in 00:00:03 = 0.9/s "
                   "Avg: 10 Min: 9 Max: 13 Err: 0 (0.00%)\n")
        log = self.stage / "jmeter.log"
        log.write_text(marker + summary, encoding="utf-8")
        self.report(samples=3)
        checked = assess(self.stage, LABEL, complete=True, require_summary=True)
        self.assertEqual((checked["status"], checked["samples"], checked["tps"]), ("compliant", 3, "3.814"))
        jtl.write_bytes(b"".join(original.splitlines(keepends=True)[:-1]))
        self.report(samples=2)
        for evidence in (marker + summary, marker):
            with self.subTest(final=bool(summary in evidence)):
                log.write_text(evidence, encoding="utf-8")
                bad = assess(self.stage, LABEL, complete=True, require_summary=True)
                self.assertEqual(bad["status"], "unknown")
                self.assertIn("结束摘要", bad["reason"])
                self.assertIsNone(bad["tps"])
                self.assertIsNone(bad["samples"])
        log.unlink()
        self.assertEqual(assess(self.stage, LABEL, complete=True)["status"], "compliant")
        self.assertEqual(assess(self.stage, LABEL, complete=True, require_summary=True)["status"], "unknown")
        jtl.unlink()
        self.assertEqual(assess(self.stage, LABEL, complete=True, require_summary=True)["status"], "unknown")

    def test_short_run_checks_the_final_summary_before_attempting_offline_generation(self):
        self.jtl()
        marker = "INFO [tid=40] o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test\n"
        summary = "summary + 3 in 00:00:03 = 0.9/s Avg: 10 Min: 9 Max: 13 Err: 0 (0.00%)\n"
        log = self.stage / "jmeter.log"
        console = self.stage / "console.log"
        for sign in ("+", "="):
            final = summary.replace("+", sign)
            log.write_text(marker + "INFO [tid=40] o.a.j.r.Summariser: " + final, encoding="utf-8")
            result = assess(self.stage, LABEL, complete=True, jmeter_home=self.stage / "no-engine")
            self.assertIn("生成失败", result["reason"])
        log.write_text(marker, encoding="utf-8")
        console.write_text(summary + "... end of run\n", encoding="utf-8")
        result = assess(self.stage, LABEL, complete=True, jmeter_home=self.stage / "no-engine")
        self.assertIn("生成失败", result["reason"])

    @unittest.skipUnless(os.environ.get("JAVA_HOME") and
                         (os.environ.get("JMETER_HOME") or shutil.which("jmeter")),
                         "offline JMeter 5.6.3 and a JDK required")
    def test_offline_recovery_uses_real_jmeter_once_without_replaying_samples(self):
        with socket.socket() as receiver:
            receiver.bind(("127.0.0.1", 0))
            receiver.listen()
            receiver.setblocking(False)
            jtl = self.jtl(f"http://127.0.0.1:{receiver.getsockname()[1]}/never-send")
            log = self.stage / "jmeter.log"
            plan = self.stage / "plan.jmx"
            plan.write_text("not executable", encoding="utf-8")
            originals = {f: f.read_bytes() for f in [jtl, plan, log]}
            (self.stage / "report").mkdir()
            result = assess(self.stage, LABEL, complete=True, percentiles=(95, 99, 40))
            self.assertEqual(result["status"], "over", result)
            self.assertEqual(result["report"], "report-recovered/index.html")
            index = self.stage / result["report"]
            self.assertTrue(index.is_file())
            self.assertFalse((self.stage / ".recovery/result.jtl").exists())
            # The first sample finishes last; JMeter, not CSV row order, owns both bounds.
            start = datetime.fromtimestamp(1735000000).strftime("%Y-%m-%d %H:%M:%S.000")
            end = datetime.fromtimestamp(1735000002).strftime("%Y-%m-%d %H:%M:%S.500")
            for page in [index, *index.parent.glob("content/pages/*.html")]:
                body = page.read_text(encoding="utf-8")
                for stamp in (start, end):
                    self.assertIn(f'<td>"{stamp}"</td>', body, page.name)
            self.assertFalse(any((self.stage / "report").iterdir()))
            stats = index.with_name("statistics.json")
            row = json.loads(stats.read_text(encoding="utf-8"))[LABEL]
            self.assertEqual((result["sample_start"], result["sample_end"]), (start, end))
            self.assertEqual(result["active_threads"], [2])
            self.assertEqual(row["sampleCount"], 3)
            self.assertEqual(row["errorCount"], 1)
            self.assertEqual(result["samples"], 3)
            self.assertEqual(result["error_pct"], str(row["errorPct"]))
            self.assertEqual(result["p95_ms"], str(row["pct1ResTime"]))
            self.assertNotEqual(row["pct1ResTime"], row["pct3ResTime"])
            self.assertEqual(result["tps"], str(row["throughput"]))
            second = assess(self.stage, LABEL, complete=True, percentiles=(95, 99, 40),
                            jmeter_home=self.stage / "no-engine")
            self.assertEqual(result, second)
            self.assertEqual({f: f.read_bytes() for f in originals}, originals)
            with self.assertRaises(BlockingIOError):
                receiver.accept()

    @unittest.skipUnless(os.environ.get("JAVA_HOME") and
                         (os.environ.get("JMETER_HOME") or shutil.which("jmeter")),
                         "offline JMeter 5.6.3 and a JDK required")
    def test_formatted_jtl_offline_recovery_keeps_quoted_multiline_errors(self):
        jtl = self.jtl()
        content = jtl.read_text(encoding="utf-8").replace("false,error,", 'false,"line one,\nline two",')
        for epoch, stamp in [("1735000000000", "2001-02-03 09:07:01.125"),
                             ("1735000000100", "2001-02-03 09:07:01.225"),
                             ("1735000001100", "2001-02-03 09:07:02.225")]:
            content = content.replace(epoch, stamp)
        jtl.write_text(content, encoding="utf-8")
        raw = jtl.read_bytes()
        result = assess(self.stage, LABEL, complete=True)
        self.assertEqual(result["status"], "over", result)
        self.assertEqual(result["sample_start"], "2001-02-03 09:07:01.125")
        self.assertEqual(result["sample_end"], "2001-02-03 09:07:03.625")
        self.assertEqual(result["samples"], 3)
        self.assertEqual(raw, jtl.read_bytes())

    def test_failed_generation_retains_private_evidence_and_pauses(self):
        path = self.jtl()
        original = path.read_bytes()
        result = assess(self.stage, LABEL, complete=True, jmeter_home=self.stage / "private-example")
        self.assertEqual(result["status"], "unknown")
        self.assertIn("离线生成失败", result["reason"])
        self.assertNotIn("private-example", str(result))
        self.assertIsNone(result["report"])
        self.assertEqual(original, path.read_bytes())

    def test_malformed_or_unreadable_report_does_not_start_recovery(self):
        self.report()
        index = self.stage / "report/index.html"
        index.write_bytes(b"\x80")
        result = assess(self.stage, LABEL, complete=True)
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["report"])
        self.assertFalse((self.stage / "report-recovered").exists())

    def test_bad_criteria_never_grant_ranking_or_leak_input(self):
        self.report()
        for options in [{"p95_ms": "NaN"}, {"error_pct": 101}, {"min_samples": -1},
                        {"error_pct": "private-example"}, {"min_samples": False}]:
            with self.subTest(options=options):
                result = assess(self.stage, LABEL, complete=True, **options)
                self.assertEqual(result["status"], "unknown")
                self.assertIn("判据", result["reason"])
                self.assertNotIn("private-example", str(result))
