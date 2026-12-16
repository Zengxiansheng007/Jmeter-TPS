"""One approved JMeter process per stage, with a single-sample trial gate."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import time

from preflight import make_plan, write_copy
from runner_process import execute, now
from stage_evidence import evaluate


_BINDINGS = {
    "脚本版本": ("sha256", "source"),
    "文件依赖": ("files",),
    "目标环境": ("origin",),
    "接口、判据或调用许可": ("targets", "repeatable", "repeat_min_pct"),
    "负载": ("tiers", "step", "duration", "ramp", "trial"),
    "预算或估算": ("limits", "estimate", "overhead"),
    "停止规则": ("protection",),
    "输出位置": ("output",),
}


def _save(directory, stage):
    report = Path(stage["report"] or "report/index.html").parent
    artifacts = ["plan.jmx", "result.jtl", "jmeter.log", report / "index.html", report / "statistics.json",
                 report / "content/js/dashboard.js"]
    stage["missing"] = [Path(f).as_posix() for f in artifacts if not (directory / f).is_file()]
    if stage["missing"]:
        stage["reason"] += "。缺少 " + "、".join(stage["missing"])
    with (directory / "stage.json").open("x", encoding="utf-8") as record:
        json.dump(stage, record, ensure_ascii=False, indent=2)
    return stage


class Execution:
    """One private approved batch. Scheduling and remaining budgets belong to the caller."""

    def __init__(self, plan, approval, batch_dir, jmeter_home=None):
        self._plan = plan
        self._approval = approval
        self._batch = Path(batch_dir)
        self._home = jmeter_home
        self._check_approval()
        self._trials = {}
        self._approved_at = now()
        self._sequence = Counter()

    def _check_approval(self):
        plan = self._plan
        if not isinstance(plan, dict) or not self._approval or self._approval != plan.get("digest"):
            raise ValueError("缺少本次计划的明确批准，请核对计划后重新确认。")
        try:
            current = make_plan(plan["source"], plan["options"])
        except (KeyError, TypeError, ValueError, OSError):
            raise ValueError("无法确认脚本、依赖或计划，请重新预检并确认。") from None
        if current != plan:
            changes = [title for title, keys in _BINDINGS.items()
                       if any(plan.get(k) != current[k] for k in keys)]
            raise ValueError(("、".join(changes) or "计划") + "已变更，请重新确认。")
        if self._batch.resolve().parent != Path(current["output"]):
            raise ValueError("批次目录不在获准的输出目录下，请重新确认。")

    def run(self, target_id, phase, threads, *, on_summary=None, stop=None, deadline=None):
        self._check_approval()
        plan = self._plan
        target = next((t for t in plan["targets"] if t["id"] == target_id), None)
        if not target or phase not in ("trial", "coarse", "fine", "repeat"):
            raise ValueError("接口或执行阶段未获准。")
        trial = phase == "trial"
        minimum, maximum = (1, 1) if trial else (plan["tiers"][0], plan["tiers"][-1])
        if type(threads) is not int or not minimum <= threads <= maximum:
            raise ValueError("并发数超出获准范围。")
        if trial and target_id in self._trials:
            raise ValueError("本批次已试跑该接口，不能重复执行。")
        if not trial and not self._trials.get(target_id):
            raise ValueError("该接口尚未通过本批次试跑。")

        parent = self._batch / (target_id + "_" + target["name"].replace(" ", ""))
        if parent.resolve().parent != self._batch.resolve():
            raise ValueError("接口目录不在本批次内，请核对输出位置。")
        self._trials[target_id] = False
        self._sequence[target_id] += 1
        directory = parent / f"{self._sequence[target_id]:02}_{phase}_{threads}"
        directory.mkdir(parents=True)
        stage = {
            "directory": directory.relative_to(self._batch).as_posix(),
            "phase": phase, "threads": threads, "scope": "batch", "status": "unknown",
            "reason": "JMeter 启动失败", "report": None, "tps": None, "p95_ms": None,
            "error_pct": None, "samples": None, "approved_at": self._approved_at,
            "started_at": None, "stop_requested_at": None, "ended_at": None, "stop_code": None,
        }
        if deadline is None:
            deadline = time.monotonic() + 60 + (0 if trial else plan["duration"])
        copy = directory / "plan.jmx"
        label = write_copy(plan["source"], target_id, copy, threads=threads,
                           duration=plan["duration"], ramp=plan["ramp"], trial=trial, plan=plan)
        digest = sha256(copy.read_bytes()).digest()

        def recheck():
            self._check_approval()
            if copy.resolve() != copy.absolute() or sha256(copy.read_bytes()).digest() != digest:
                raise ValueError("运行副本已变更，请重新预检并确认。")

        code = execute(directory, label, stage, home=self._home, interval=plan["protection"]["interval"],
                       deadline=deadline, stop=stop, on_summary=on_summary, check_launch=recheck)
        if code == 0:
            evaluate(directory, label, stage, ramp=plan["ramp"], thresholds=target["thresholds"],
                     home=self._home, deadline=deadline)
        self._trials[target_id] = stage["status"] in ("passed", "compliant", "over")
        return _save(directory, stage)
