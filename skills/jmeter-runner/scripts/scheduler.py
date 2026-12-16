"""Review and dispatch one approved batch at a time."""

from copy import deepcopy
import time

from batch_record import BatchRecord, next_approval, read_previous
from executor import Execution
from exploration import next_step
from preflight import make_plan
from protection import Protection


def _affected(old, plan):
    """Only reuse completed work whose inputs and measurement conditions are unchanged."""
    if len(old["targets"]) != len(plan["targets"]) or "target_digests" not in old:
        raise ValueError("无法确定恢复接口的影响范围，请先核对原批次。")
    shared = ("source", "origin", "tiers", "duration", "ramp", "trial", "repeat_min_pct", "protection")
    changed = any(old[k] != plan[k] for k in shared)
    affected = []
    for before, after in zip(old["targets"], plan["targets"]):
        if any(before[k] != after[k] for k in ("id", "method", "position")):
            raise ValueError("恢复接口的编号、方法或位置发生变化，请先核对影响范围。")
        key = after["id"]
        if changed or before != after or old["target_digests"].get(key) != plan["target_digests"][key]:
            affected.append(key)
    return affected


def _review(plan, resume):
    fresh = make_plan(plan["source"], plan["options"])
    if fresh != plan:
        raise ValueError("脚本、依赖或执行计划已变更，请重新预检并确认。")
    previous = read_previous(plan, resume)
    keys = [t["id"] for t in plan["targets"]]
    limits = plan["limits"]
    per_target = ("coarse", "fine", "repeat", "target_runs", "target_seconds")
    remaining = {
        "batch_runs": limits["batch_runs"], "batch_seconds": limits["batch_seconds"],
        "targets": {key: {k: limits[k] for k in per_target} for key in keys},
    }
    spent = {"batch_seconds": 0, "batch_runs": 0,
             "targets": {k: dict.fromkeys((*per_target, "trials"), 0) for k in keys}}
    skipped, changes, affected = [], [], []
    if previous:
        old, saved = previous["plan"], previous["snapshot"]
        affected = _affected(old, plan)
        for title, fields in (
            ("脚本", ("source", "sha256")), ("文件依赖", ("files",)), ("目标环境", ("origin",)),
            ("接口或判据", ("targets", "repeatable")), ("负载", ("tiers", "duration", "ramp")),
            ("预算", ("limits", "overhead")), ("运行保护", ("protection",)),
        ):
            if any(old[k] != plan[k] for k in fields):
                changes.append(title + "已变更，请核对受影响范围。")
        for item in saved["targets"]:
            if item["id"] in affected:
                continue
            if item["status"] in ("passed", "no_candidate", "skipped") or (
                    item["status"] == "failed" and item["stages"][0]["status"] == "passed"):
                skipped.append(item["id"])
        spent = saved["spent"]
        for name in ("batch_runs", "batch_seconds"):
            remaining[name] -= spent[name]
        for key, quota in remaining["targets"].items():
            for name in per_target:
                quota[name] = max(0, quota[name] - spent["targets"][key][name])
    selected = [k for k in keys if k not in skipped]
    cost = plan["estimate"]
    minimum = cost["trial_cost"] + 2 * cost["stage_cost"]
    if not selected:
        raise ValueError("没有待恢复接口，请查看原批次。")
    if (not cost["trial_cost"] or remaining["batch_runs"] < 2 * len(selected)
            or remaining["batch_seconds"] < minimum * len(selected)):
        raise ValueError("整批预算无法保留试跑、首档和复验，请重新确认。")
    for key in selected:
        left = remaining["targets"][key]
        if (left["target_runs"] < 2 or left["target_seconds"] < minimum or left["coarse"] < 1
                or left["repeat"] < 1):
            raise ValueError(f"{key} 剩余预算无法保留试跑、首档和复验，请重新确认。")
    view = dict(selected=selected, skipped=skipped, affected=affected,
                approval=next_approval(plan, previous, selected),
                changes=changes, previous_digest=previous["plan"]["digest"] if previous else None,
                remaining=remaining, spent=spent)
    return view, previous


def review(plan, *, resume=None):
    """Reinspect the local inputs and expose only approval and allowance information."""
    return _review(plan, resume)[0]


class _Batch:
    def __init__(self, record, on_update):
        self.record = record
        self.plan = record.plan
        self.on_update = on_update
        targets = [dict(id=t["id"], name=t["name"], thresholds=t["thresholds"],
                        status="pending", reason="等待试跑。", winner=None, notes=[], stages=[])
                   for t in self.plan["targets"]]
        for target in targets:
            if target["id"] in record.view["skipped"]:
                target.update(status="skipped", reason="此前已处理，请查阅原批次结果。")
        self.remaining = deepcopy(record.view["remaining"])
        self.spent = deepcopy(record.view["spent"])
        self.start = time.monotonic()
        self.end = self.start + self.remaining["batch_seconds"]
        self.snapshot = dict(status="running", reason="准备试跑。", tiers=self.plan["tiers"],
                             duration=self.plan["duration"], ramp=self.plan["ramp"],
                             targets=targets, remaining=self.remaining, spent=self.spent, current=None)

    def publish(self, event):
        now = time.monotonic()
        self.remaining["batch_seconds"] = max(0, self.end - now)
        before = self.record.view["spent"]
        self.spent["batch_seconds"] = before["batch_seconds"] + (now - self.start)
        key = self.snapshot["current"]
        if key:
            self.remaining["targets"][key]["target_seconds"] = max(0, self.target_end - now)
            elapsed = now - self.target_start
            self.spent["targets"][key]["target_seconds"] = before["targets"][key]["target_seconds"] + elapsed
        if event in ("target", "finish"):
            self.snapshot.pop("phase", None)
            self.snapshot.pop("threads", None)
        self.snapshot["event"] = event
        self.record.save(self.snapshot)
        if self.on_update:
            try:
                self.on_update(self.record.path, deepcopy(self.snapshot))
            except Exception:
                self.on_update = None
                raise ValueError("汇总更新失败，请查看上一次完整记录。") from None

    def stop(self):
        if (self.record.path / "STOP").exists():
            return "user"
        if not self.record.confirmed():
            raise ValueError("批准记录已失效。")

    def charge(self, key, phase):
        """Charge each started JVM exactly once, including incomplete measurements."""
        spent = self.spent["targets"][key]
        if phase == "trial":
            spent["trials"] += 1
        else:
            spent[phase] += 1
            spent["target_runs"] += 1
            self.spent["batch_runs"] += 1
            self.remaining["targets"][key][phase] -= 1
            self.remaining["targets"][key]["target_runs"] -= 1
            self.remaining["batch_runs"] -= 1

    def target(self, item):
        key = item["id"]
        self.snapshot["current"] = key
        quota = self.remaining["targets"][key]
        self.target_start = time.monotonic()
        self.target_end = self.target_start + quota["target_seconds"]
        limits = dict(quota)
        pending = sum(t["status"] == "pending" for t in self.snapshot["targets"]) - 1
        cost = self.plan["estimate"]
        reserve = pending * (cost["trial_cost"] + 2 * cost["stage_cost"])
        formal = 0

        def slots():
            seconds = min(self.target_end, self.end - reserve) - time.monotonic()
            return max(0, min(quota["target_runs"], self.remaining["batch_runs"] - 2 * pending,
                              int(seconds // cost["stage_cost"])))

        item.update(status="running", reason="试跑 1 线程，调用 1 次。")
        while True:
            phase, threads = "trial", 1
            if item["stages"]:
                limits["target_runs"] = formal + slots()
                step = next_step({**self.plan, "limits": limits}, item["stages"])
                item.update({k: step[k] for k in ("reason", "status", "notes", "winner")})
                if step["status"] != "running":
                    return
                phase, threads = step["phase"], step["threads"]

            self.snapshot.update(phase=phase, threads=threads, reason=item["reason"])
            self.publish("choice")
            if self.stop():
                self.snapshot.update(status="stopped", reason="用户已要求停止。")
                item.update(status="stopped", reason=self.snapshot["reason"])
                return
            # Publishing the report costs time. Reconsider the choice before starting JMeter.
            if phase != "trial" and slots() < (1 if phase == "repeat" else 2):
                continue
            if phase == "trial" and slots() < 2:
                item.update(status="stopped", reason="剩余时间不足以保留首档和复验。")
                if time.monotonic() >= self.end:
                    self.snapshot.update(status="stopped", reason="整批执行时间已耗尽。")
                return
            guard = Protection(self.plan["protection"], phase != "trial")
            allowance = cost["trial_cost" if phase == "trial" else "stage_cost"]
            deadline = min(self.end, self.target_end, time.monotonic() + allowance)
            try:
                stage = self.engine.run(key, phase, threads, stop=lambda: self.stop() or guard.check(),
                                        deadline=deadline, on_summary=guard)
            finally:
                if guard.launch is not None:
                    self.charge(key, phase)
            guard.annotate(stage)
            item["stages"].append(stage)
            if phase != "trial" and guard.launch is not None:
                formal += 1
            item["reason"] = stage["reason"]
            self.snapshot["reason"] = item["reason"]
            self.publish("stage")
            if stage["status"] not in ("passed", "compliant", "over"):
                if phase != "trial":
                    item["notes"] = next_step({**self.plan, "limits": limits}, item["stages"])["notes"]
                item["status"] = stage["status"] if stage["status"] in ("failed", "stopped") else "paused"
                if stage["stop_code"] in ("user", "deadline"):
                    self.snapshot.update(status="stopped", reason=stage["reason"])
                elif stage["scope"] != "target":
                    self.snapshot.update(status="paused", reason=f"{key} 异常的影响范围未确认，暂停整批。")
                return

    def schedule(self, home):
        self.publish("start")
        self.engine = Execution(self.plan, self.plan["digest"], self.record.path, home)
        active = [t for t in self.snapshot["targets"] if t["status"] == "pending"]
        for item in active:
            if time.monotonic() >= self.end:
                self.snapshot.update(status="stopped", reason="整批执行时间已耗尽。")
                break
            if self.stop():
                self.snapshot.update(status="stopped", reason="用户已要求停止。")
                break
            self.target(item)
            if self.snapshot["status"] == "running":
                self.snapshot["reason"] = item["reason"]
            self.publish("target")
            if self.snapshot["status"] != "running":
                break
        else:
            if any(t["status"] in ("paused", "stopped", "unverified") or t["stages"][0]["status"] == "failed"
                   for t in active):
                self.snapshot.update(status="partial", reason="部分接口未完成，请核对原因。")
            else:
                self.snapshot.update(status="completed", reason="本批次已执行完毕。")

    def run(self, home):
        try:
            self.schedule(home)
        except KeyboardInterrupt:
            self.snapshot.update(status="stopped", reason="用户已要求停止。")
        except (OSError, ValueError):
            self.snapshot.update(status="paused", reason="执行输入、授权或记录无法确认，请重新预检并核对。")
        for item in self.snapshot["targets"]:
            if item["status"] == "running":
                item.update(status=self.snapshot["status"], reason=self.snapshot["reason"])
                self.publish("target")
        self.snapshot["current"] = None
        self.publish("finish")
        return self.record.path, self.snapshot


def dispatch(plan, approval, jmeter_home=None, *, resume=None, on_update=None):
    """Consume one approval, report updates and return the batch path and public result."""
    plan = deepcopy(plan)
    view, previous = _review(plan, resume)
    record = BatchRecord(plan, view, approval, previous)
    return _Batch(record, on_update).run(jmeter_home)
