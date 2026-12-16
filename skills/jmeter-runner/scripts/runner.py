"""Public UTF-8 JSON Lines interface to JMeter Runner."""

import argparse
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import sys

from preflight import prepare
import scheduler
from summary import render


def emit(data):
    print(json.dumps(data, ensure_ascii=False, allow_nan=False), flush=True)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes unknown arguments, including private values.
        if self.prog.endswith(" run"):
            raise ValueError("执行需提供原件、--options 和明确批准的 --approve，请用 run --help 核对。")
        raise ValueError("命令或参数无效，请用 --help 核对。")


def parse_args():
    parser = Parser(prog="runner.py", description="JMeter 逐接口压测。默认离线。")
    flags = [arg.split("=")[0] for arg in sys.argv[1:] if arg.startswith("--")]
    if len(flags) != len(set(flags)):
        parser.error("duplicate")
    commands = parser.add_subparsers(dest="intent", required=True)
    commands.add_parser("write", help="仅说明编写请求的交接方式")
    for name, help_text in (("inspect", "离线检查"), ("plan", "离线准备确认单"),
                            ("run", "按本次批准的计划发起请求")):
        command = commands.add_parser(name, help=help_text, allow_abbrev=False)
        command.add_argument("source", nargs="?", help="本机 JMX 原件")
        if name != "inspect":
            command.add_argument("--options", required=name == "run", help="本机 JSON 计划选项")
            command.add_argument("--resume", help="上一中断批次目录")
        if name == "plan":
            command.add_argument("--private-sheet", help="私密确认单，使用未占用的新文件名")
        if name == "run":
            command.add_argument("--approve", required=True, help="本次明确批准的完整 approval 值")
            command.add_argument("--jmeter-home", help="JMeter 5.6.3 根目录")
    return parser.parse_args(sys.argv[1:] or ["--help"])


def local_file(value):
    path = Path(value)
    if (str(path).startswith(("//", "\\\\")) or ":" in str(path)[len(path.drive):]
            or path.resolve().drive.startswith("\\\\")):
        raise ValueError("仅支持本机文件或目录。")
    return path


def read_options(filename):
    def unique(pairs):
        # A threshold can sit just above the last representable binary digit.
        obj = {k: str(v) if k in ("p95_ms", "error_pct") and isinstance(v, Decimal) else v
               for k, v in pairs}
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    try:
        options = json.loads(local_file(filename).read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                             parse_float=Decimal)
        if not isinstance(options, dict):
            raise ValueError
        return options
    except (ValueError, OSError, RecursionError, InvalidOperation):
        raise ValueError("请提供本机 UTF-8 JSON 对象，字段名不能重复。") from None


def preview(result, args):
    plan = result.pop("plan")
    review = scheduler.review(plan, resume=args.resume)
    if args.private_sheet:
        try:
            with local_file(args.private_sheet).open("x", encoding="utf-8") as sheet:
                json.dump({"plan": plan, **review}, sheet, ensure_ascii=False, indent=2)
        except OSError:
            raise ValueError("无法保存私密确认单，请指定本机可用的新文件名。") from None
    public = {key: plan[key] for key in (
        "sha256", "digest", "targets", "repeatable", "step", "tiers", "duration", "ramp",
        "limits", "overhead", "trial", "repeat_min_pct", "protection", "estimate", "warnings", "files",
    )}
    for field in ("origin", "output"):
        public[field + "_id"] = sha256(plan[field].encode()).hexdigest()[:16]
    return {**result, "plan": public, **review}


def progress(report, snapshot):
    event = {key: snapshot.get(key) for key in (
        "event", "status", "reason", "current", "phase", "threads",
    )}
    event["report"] = report
    targets = snapshot["targets"]
    if snapshot["event"] == "stage":
        target = next(t for t in targets if t["id"] == snapshot["current"])
        event["stage"] = target["stages"][-1]
    if snapshot["event"] in ("target", "finish"):
        event["targets"] = [
            {key: t[key] for key in ("id", "status", "reason", "winner")} for t in targets
            if snapshot["current"] in (None, t["id"])
        ]
    emit(event)


def run(plan, args):
    report = None
    update_failed = False

    def publish(batch, snapshot):
        nonlocal report, update_failed
        try:
            report = render(batch, snapshot).relative_to(batch.parent).as_posix()
        except ValueError:
            # A failed callback pauses scheduling. The final ledger may still be available.
            update_failed = True
            if snapshot["event"] != "finish":
                raise
            return
        progress(report, snapshot)

    home = local_file(args.jmeter_home) if args.jmeter_home else None
    _, snapshot = scheduler.dispatch(plan, args.approve, home, resume=args.resume, on_update=publish)
    if update_failed:
        progress(report, {**snapshot, "reason": "中文汇总未更新，请核对上一次完整页面和本机批次记录。"})
        return 3
    if snapshot["status"] != "completed":
        return 3
    return 0 if all(t["status"] in ("passed", "skipped") for t in snapshot["targets"]) else 4


def execute():
    args = parse_args()
    options = None
    if getattr(args, "options", None):
        options = read_options(args.options)
    if getattr(args, "resume", None) is not None:
        args.resume = local_file(args.resume)
    intent = "plan" if args.intent == "run" else args.intent
    result = prepare(getattr(args, "source", None), options, intent=intent)
    if result["status"] == "review":
        if args.intent == "run":
            return run(result["plan"], args)
        result = preview(result, args)
    emit(result)
    return 2 if result["status"] in ("missing", "blocked") else 0


def main():
    try:
        return execute()
    except ValueError as exc:
        emit({"status": "blocked", "message": str(exc)})
    except (OSError, RuntimeError, TypeError, OverflowError):
        emit({"status": "blocked", "message": "无法完成操作，请核对本机输入、计划和运行记录。"})
    return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
