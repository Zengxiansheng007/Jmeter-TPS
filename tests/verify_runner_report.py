"""Offline acceptance probe for a local, completed single-target JTL and engine log."""

from pathlib import Path
import shutil
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/jmeter-runner/scripts"))
from native import assess
from summary import render
from test_runner_summary import Page, target


def verify(source, label, threads, duration, minimum=None):
    """Report observed cells from a fresh recovery without running a test plan."""
    batch = Path(tempfile.gettempdir()).resolve() / uuid.uuid4().hex
    batch.mkdir()
    try:
        directory = f"T01_主题查询/01_coarse_{threads}"
        stage = batch / directory
        stage.mkdir(parents=True)
        for name in ("result.jtl", "jmeter.log"):
            shutil.copyfile(source / name, stage / name)
        result = assess(stage, label, complete=True, min_samples=minimum, require_summary=True)
        record = dict(result, directory=directory, phase="coarse", threads=threads, planned_duration=duration)
        item = target(status="running", stages=[record])
        item["thresholds"]["min_samples"] = minimum
        page = Page(render(batch, dict(status="running", targets=[item])))
        cells = dict(zip(page.rows[-2], page.rows[-1], strict=True))
        print(result["status"], *(cells[key] for key in (
            "设置并发数", "实际活跃线程数", "计划时长", "采样开始时间", "采样结束时间",
            "总 TPS", "P95", "错误率", "样本数", "报告")), sep=" | ")
        return 0 if result["report"] else 2
    finally:
        shutil.rmtree(batch)


if __name__ == "__main__":
    folder, sampler, configured, seconds, *minimum = sys.argv[1:]
    sys.exit(verify(Path(folder), sampler, int(configured), int(seconds), *map(int, minimum)))
