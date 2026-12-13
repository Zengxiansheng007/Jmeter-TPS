"""R1 Writer. Parse browser cURLs without running pasted commands."""

import argparse
import signal
import sys
from pathlib import Path

import batch_run
import quickpizza
from environment import prepare_output
from preflight import prepare


class WriterParser(argparse.ArgumentParser):
    def error(self, message):
        # A malformed pasted command may contain sensitive values in unknown arguments.
        self.print_usage()
        self.exit(2, "参数缺失、重复或格式不正确。请参考 --help，原始请求只通过 --requests 文件提供。\n")


def main():
    parser = WriterParser(allow_abbrev=False, description="整理浏览器请求，生成离线试跑清单和 JMX 草稿")
    parser.epilog = "仅复核用 --verify 轮次目录，原生报告损坏用 --rebuild-report 原轮目录。均不发送请求。"
    if any(arg.split("=", 1)[0] in ("--verify", "--rebuild-report") for arg in sys.argv[1:]):
        from delivery import verify

        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--verify", type=Path)
        mode.add_argument("--rebuild-report", type=Path)
        parser.add_argument("--jmeter", default="jmeter.bat")
        args = parser.parse_args()
        if args.verify:
            return verify(args.verify)
        return verify(args.rebuild_report, rebuild_with=args.jmeter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--requests", type=Path)
    source.add_argument("--diagnose", metavar="T01", help="单选原轮的一个目标，诊断证据独立保存")
    parser.add_argument("--from-run", type=Path, help="单选诊断使用的已授权整批目录")
    parser.add_argument("--new-evidence", type=Path, help="重复故障后补充本机排查依据，只记录摘要")
    parser.add_argument("--execute", action="store_true", help="获得授权后执行最终 JMX 一轮")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--jmeter", default="jmeter.bat")
    parser.add_argument("--guest-target", action="append", default=[])
    parser.add_argument("--login-target", action="append", default=[])
    parser.add_argument("--rule", action="append", metavar="T01=success", default=[])
    parser.add_argument("--confirmed-code-zero", action="append", metavar="T01", default=[])
    parser.add_argument("--quickpizza", action="store_true", help="使用 QuickPizza 只读查询和双账号约定")
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--quickpizza-users", type=Path, help="官方演示站固定版本的基础登录示例（仅读取）或百人练习 JSON")
    profiles.add_argument("--quickpizza-test-users", type=Path, help="仅限本机受控环境的虚构身份 JSON")
    accounts = parser.add_mutually_exclusive_group()
    accounts.add_argument("--accounts", type=Path, help="UTF-8 单列 cookie 账号文件")
    accounts.add_argument(
        "--accounts-stdin", action="store_true", help="用标准输入提供完整 Cookie 或单列数据"
    )
    parser.add_argument("--ctokens", type=Path)
    parser.add_argument("--ctoken-target", action="append", default=[])
    parser.add_argument("--resend-uncertain", action="store_true", help="重发安全性不明，本次需重新确认")
    authorization = parser.add_mutually_exclusive_group()
    authorization.add_argument("--authorize", metavar="SHA256", help="明确同意清单中的本轮范围")
    authorization.add_argument("--approval", type=Path, help="复用已明确授权的同一范围 preflight.json")
    args = parser.parse_args()
    if (args.diagnose is None) != (args.from_run is None) or (args.new_evidence and not args.from_run):
        parser.error("单选诊断需同时指定 --diagnose 和 --from-run")
    if args.from_run and any(
        (
            args.rule,
            args.confirmed_code_zero,
            args.guest_target,
            args.login_target,
            args.accounts,
            args.accounts_stdin,
            args.ctokens,
            args.ctoken_target,
            args.quickpizza,
            args.quickpizza_users,
            args.quickpizza_test_users,
        )
    ):
        parser.error("单选不得修改身份或判据")
    args.out = prepare_output(args.out)
    print(args.out)
    if args.from_run:
        from diagnostics import diagnose

        return diagnose(args)
    batch = prepare(args)
    if args.execute and not batch.errors:
        if batch.authorized and batch.profiles and not quickpizza.prepare_sessions(args.out, batch):
            batch.approval.incomplete()
            return 2
        return batch_run.execute(args, batch)
    return 2 if batch.errors else 0


if __name__ == "__main__":
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    raise SystemExit(main())
