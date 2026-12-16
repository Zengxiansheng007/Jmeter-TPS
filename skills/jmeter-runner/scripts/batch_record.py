"""Keep single-use approval receipts and atomic local batch records."""

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4

from jmx_tree import display_name


def _hash(data):
    return sha256(data).hexdigest()


def _claim(plan, approval):
    if not re.fullmatch(r"[0-9a-f]{64}", approval):
        raise ValueError("无法识别本次批准记录。")
    return Path(plan["output"]) / ".runner" / approval


def next_approval(plan, previous, selected):
    approval = plan["digest"]
    if previous:
        return _hash(f"resume:{previous['seal']}:{approval}:{','.join(selected)}".encode())
    while _claim(plan, approval).exists():
        approval = _hash(approval.encode())
    if any(Path(plan["output"]).glob(f"*-{approval[:12]}")):
        raise ValueError("本批次批准记录缺失，请核对本机记录。")
    return approval


def read_previous(plan, resume):
    if resume is None:
        return None
    try:
        path = Path(resume)
        if str(path).startswith(("//", "\\\\")) or path.resolve().parent != Path(plan["output"]):
            raise ValueError
        raw = (path / "batch.json").read_bytes()
        data = json.loads(raw)
        seal = _hash(raw)
        receipt = _claim(plan, data["review"]["approval"])
        if (receipt.resolve() != receipt or receipt.with_suffix(".resumed").exists()
                or receipt.read_text(encoding="utf-8") != f"{path.name}\n{seal}"
                or data["snapshot"] != json.loads((path / "snapshot.json").read_bytes())
                or data["snapshot"]["status"] not in ("paused", "stopped", "partial")):
            raise ValueError
        return dict(data, receipt=receipt, seal=seal)
    except (OSError, TypeError, KeyError, ValueError, RecursionError):
        raise ValueError("找不到可恢复的最新中断记录，或批次已恢复、记录不完整或有变更。") from None


def _write(path, data):
    temp = path.with_name(f".{uuid4().hex}.tmp")
    with temp.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)
    temp.replace(path)


class BatchRecord:
    def __init__(self, plan, view, approval, previous):
        if approval != view["approval"]:
            raise ValueError("请核对本批次计划并明确批准，已用的批准不能重复执行。")
        stem = Path(plan["source"]).stem
        title = stem if stem == "PC端" or display_name(stem, "") == stem else "脚本"
        script = title + "-" + _hash(stem.encode())[:8]
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.path = Path(plan["output"]) / f"{script}-{stamp}-{approval[:12]}"
        self.receipt = _claim(plan, approval)
        self.receipt.parent.mkdir(parents=True, exist_ok=True)
        if self.receipt.parent.resolve() != self.receipt.parent:
            raise ValueError("请核对批准记录的本机保存位置。")
        try:
            if previous:
                previous["receipt"].with_suffix(".resumed").touch(exist_ok=False)
            with self.receipt.open("x", encoding="utf-8") as file:
                file.write(self.path.name)
        except FileExistsError:
            raise ValueError("本次批准已使用，不能重复执行。") from None
        self.path.mkdir()
        self.plan = plan
        self.view = view
        self.history = list(previous["history"]) if previous else []
        self.history.append(dict(approval=approval, digest=plan["digest"], batch=self.path.name))

    def confirmed(self):
        try:
            return (self.path.resolve() == self.path and self.receipt.resolve() == self.receipt
                    and self.receipt.read_text(encoding="utf-8") == self.path.name)
        except OSError:
            return False

    def save(self, snapshot):
        state = self.path / "batch.json"
        _write(state, dict(plan=self.plan, review=self.view, history=self.history, snapshot=snapshot))
        _write(self.path / "snapshot.json", snapshot)
        if snapshot["event"] == "finish" and self.confirmed():
            with self.receipt.open("a", encoding="utf-8") as file:
                file.write("\n" + _hash(state.read_bytes()))
