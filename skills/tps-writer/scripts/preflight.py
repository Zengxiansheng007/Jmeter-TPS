"""Offline request intake. Keep collected errors alongside usable targets."""

from dataclasses import dataclass, field
import json
from urllib.parse import urlsplit

import quickpizza
from accounts import read_column
from approval import Approval, digest
from plan import generate
from privacy import reject_exposed
from requests_input import Target, parse_requests


RULES = {
    "quotes": "HTTP 200，有效 JSON，顶层 quotes 是非空字符串数组，无登录失效提示",
    "ratings": "HTTP 200，有效 JSON，顶层 ratings 是数组（允许为空），无登录失效提示",
    "success": "HTTP 2xx，有效 JSON，顶层 success 是布尔值 true，无登录失效提示",
    "code-zero": "HTTP 2xx，有效 JSON，顶层 code 是数值 0，无登录失效提示",
}


@dataclass
class Batch:
    targets: list[Target]
    errors: list[str]
    expected: list[tuple[str, str]] = field(default_factory=list)
    cookies: list[str] = field(default_factory=list, repr=False)
    ctokens: list[str] = field(default_factory=list, repr=False)
    profiles: quickpizza.Profiles | None = field(default=None, repr=False)
    quickpizza: bool = False
    authorized: bool = False
    approval: Approval | None = None
    scope_sha256: str = ""
    captured: set[str] = field(default_factory=set, repr=False)


def official_site(url):
    return f"{url.scheme}://{url.hostname.rstrip('.')}" == quickpizza.OFFICIAL and url.port in (None, 443)


def pizza_defaults(batch, guests, accounts, rules):
    environments = set()
    for target in batch.targets:
        url = urlsplit(target.url)
        environments.add((url.scheme, url.hostname, url.port))
        if not official_site(url) and url.hostname not in ("localhost", "127.0.0.1", "::1"):
            batch.errors.append(f"{target.id} QuickPizza 仅适用于官方演示站或本机受控站")
        if target.method != "GET" or url.path not in ("/api/quotes", "/api/ratings"):
            batch.errors.append(f"{target.id} QuickPizza 仅支持语录与评分的 GET 查询")
            continue
        rule = url.path.rsplit("/", 1)[1]
        (guests if rule == "quotes" else accounts).add(target.id)
        rules.setdefault(target.id, set()).add(rule)
    if len(environments) > 1:
        batch.errors.append("QuickPizza 登录与查询需要在同一个环境")


def classify(batch, args):
    targets = {t.id: t for t in batch.targets}
    rules: dict[str, set[str]] = {}
    for entry in args.rule:
        label, _, rule = entry.partition("=")
        if label not in targets or rule not in ("quotes", "ratings", "success"):
            batch.errors.append(
                "请为有效编号提供 --rule T01=success、quotes 或 ratings，数值 0 需 --confirmed-code-zero"
            )
            continue
        rules.setdefault(label, set()).add(rule)
    for label in args.confirmed_code_zero:
        rules.setdefault(label, set()).add("code-zero")
    guests, accounts = set(args.guest_target), set(args.login_target)
    if batch.quickpizza:
        pizza_defaults(batch, guests, accounts, rules)
    if (guests | accounts | set(rules)) - targets.keys():
        batch.errors.append("有编号未匹配目标，请按本次清单重新核对身份和判据")
    for label, target in targets.items():
        url = urlsplit(target.url)
        if not batch.quickpizza and official_site(url):
            if url.path == "/api/ratings":
                batch.errors.append(
                    f"{label} 官方评分查询须使用 --quickpizza 和 --quickpizza-users，"
                    "按语录、评分顺序提供两条 GET 请求，授权后分别登录两个不同的演示账号"
                )
                continue
            if url.path == "/api/quotes" and (
                target.method != "GET"
                or label not in guests
                or label in accounts
                or rules.get(label) != {"quotes"}
            ):
                batch.errors.append(f"{label} 官方语录查询须使用访客 GET 和 quotes 判据，请核对 --quickpizza")
                continue
        if (label in guests) == (label in accounts):
            batch.errors.append(f"{label} 请确认唯一身份，指定 --guest-target 或 --login-target")
        else:
            target.identity = "guest" if label in guests else "login"
        choices = rules.get(label, set())
        if len(choices) != 1:
            batch.errors.append(f"{label} 请根据接口约定确认唯一的业务判据")
        else:
            target.rule = next(iter(choices))


def identities(batch, args):
    login = [t.id for t in batch.targets if t.identity == "login"]
    labels = "、".join(login)
    count = 0
    supplied = args.quickpizza_users or args.quickpizza_test_users
    if supplied and not batch.quickpizza:
        batch.errors.append("演示身份仅适用于 --quickpizza")
    if batch.quickpizza:
        if login or supplied:
            try:
                batch.profiles = quickpizza.profiles(args, batch.targets)
            except ValueError as exc:
                batch.errors.append(str(exc))
        if args.accounts or args.accounts_stdin or args.ctokens:
            batch.errors.append("QuickPizza 由 Writer 准备演示身份，无需提供现有会话")
        count = 2
    elif login:
        if not args.accounts and not args.accounts_stdin:
            batch.errors.append(f"{labels} 缺少已有授权账号材料，请提供 --accounts 或 --accounts-stdin")
        else:
            try:
                batch.cookies = read_column(args.accounts, "cookie", stdin=args.accounts_stdin)
                count = len(batch.cookies)
            except ValueError as exc:
                batch.errors.append(f"{labels} {exc}")
    if args.ctoken_target or args.ctokens:
        requested = set(args.ctoken_target)
        if not requested or not args.ctokens or not requested.issubset(login) or batch.quickpizza:
            batch.errors.append("仅可为已有授权会话的登录目标同时指定 --ctoken-target 和 --ctokens")
        else:
            try:
                batch.ctokens = read_column(args.ctokens, "ctoken")
                if len(batch.ctokens) != count:
                    batch.errors.append(f"{labels} 查询值行数应与账号数一致")
            except ValueError as exc:
                batch.errors.append(f"{labels} {exc}")
    for target in batch.targets:
        target.ctoken = target.id in args.ctoken_target
        if target.identity == "guest":
            batch.expected.append((target.id, "guest"))
        elif target.identity == "login":
            batch.expected.extend((target.id, str(i)) for i in range(1, count + 1))


def describe(target):
    parts = urlsplit(target.url)
    return dict(
        id=target.id,
        titles=target.titles,
        method=target.method,
        environment=f"{parts.scheme}://{parts.netloc}",
        path=parts.path or "/",
        identity=target.identity,
        rule=target.rule,
        follow=target.follow,
        encoding=target.encoding,
        ctoken=target.ctoken,
    )


def differences(previous, scope):
    reasons = []
    before, after = previous["targets"], scope["targets"]
    if len(after) > len(before):
        reasons.append("新增目标，业务范围扩大")
    if previous["input_sha256"] != scope["input_sha256"]:
        reasons.append("原始输入已变，请重新核对编号、身份和判据")
    if previous["accounts_sha256"] != scope["accounts_sha256"]:
        reasons.append("账号、查询值或行序已变")
    if previous["quickpizza"] != scope["quickpizza"]:
        reasons.append("登录准备已变")
    for old, new in zip(before, after):
        for key, label in (
            ("rule", "业务判据"),
            ("follow", "跳转约定"),
            ("identity", "身份"),
            ("ctoken", "查询值约定"),
        ):
            if old[key] != new[key]:
                reasons.append(f"{new['id']} {label}已变")
    return reasons


def reuse_approval(batch, args, scope):
    try:
        previous = json.loads(args.approval.read_text(encoding="utf-8-sig"))
        if (
            isinstance(previous, dict)
            and previous.get("authorized") is True
            and previous.get("errors") == []
            and digest({k: previous[k] for k in scope}) == previous.get("scope_sha256")
        ):
            if args.resend_uncertain:
                batch.errors.append("重发安全性不明，请确认本次重发风险后重新授权")
            elif previous["scope_sha256"] == batch.scope_sha256:
                batch.authorized = True
                return
            else:
                batch.errors.extend(differences(previous, scope))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    batch.errors.append("未找到适用的已确认清单，请重新确认当前范围")


def authorize(batch, args, text):
    scope = dict(
        targets=[describe(t) for t in batch.targets],
        expected=batch.expected,
        quickpizza=batch.quickpizza,
        input_sha256=digest(text),
        accounts_sha256=digest([batch.cookies, batch.ctokens]),
        resend_uncertain=args.resend_uncertain,
    )
    if batch.profiles:
        scope["accounts_sha256"] = digest(batch.profiles.users)
        scope["login_url"] = batch.profiles.origin + quickpizza.LOGIN
    batch.scope_sha256 = digest(scope)
    if not batch.errors:
        if args.authorize is not None:
            batch.authorized = args.authorize == batch.scope_sha256
            if not batch.authorized:
                batch.errors.append("输入范围、身份或判据与授权摘要不符，请核对后重新确认")
        elif args.approval is not None:
            reuse_approval(batch, args, scope)
    if batch.authorized:
        try:
            if args.approval:
                approval = Approval.load(args.approval.parent, batch.scope_sha256)
                for label, state in approval.targets.items():
                    if state["repeat"]:
                        batch.errors.append(f"{label} 同一症状重复，停止重发，请补充排查依据并重新确认")
                    elif state["risk"]:
                        batch.errors.append(
                            f"{label} 有未确定结果或非只读请求，请用 --resend-uncertain 重新确认重发风险"
                        )
            else:
                approval = Approval.create(args.out, batch.scope_sha256)
            if not batch.errors:
                if args.execute:
                    approval.reserve()
                approval.associate(args.out)
                batch.approval = approval
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            batch.errors.append("授权记录缺失、变化或上轮未完成。请核实登录与重发风险后重新确认")
        batch.authorized = not batch.errors
    return dict(**scope, scope_sha256=batch.scope_sha256, authorized=batch.authorized, errors=batch.errors)


def save_checklist(batch, args, manifest):
    out = args.out
    status = "blocked" if batch.errors else ("approved" if batch.authorized else "pending")
    lines = ["# 试跑清单", "", "整批未执行，暂不可交接。", "", "## 已解析目标", ""]
    for item in manifest["targets"]:
        label = item["id"]
        identity = {"guest": "访客", "login": "账号"}.get(item["identity"], "身份待确认")
        rule = RULES.get(item["rule"], "判据待确认")
        names = "、".join(item["titles"])
        users = [user for name, user in batch.expected if name == label]
        count = len(users)
        if item["identity"] == "login" and users:
            identity = "、".join(f"账号 {user}" for user in users)
        details = []
        if item["follow"]:
            details.append("仅跟随同源跳转")
        if item["ctoken"]:
            details.append("按账号补充查询 ctoken")
        if details:
            identity += " · " + " · ".join(details)
        lines.extend(
            [
                f"- {label} {names} · {item['method']} {item['environment']}{item['path']}",
                f"  - {identity} · 预计 {count or '待定'} 次 · {rule}",
            ]
        )
    lines.extend(["", "## 试跑范围", ""])
    if batch.quickpizza and any(t.identity == "login" for t in batch.targets):
        lines.append("登录准备单独记录。分别登录两个不同的 QuickPizza 演示账号，再查询评分。")
        if batch.profiles:
            if batch.profiles.source_blob == quickpizza.EXAMPLES_BLOB:
                lines.append("官方基础登录示例 · 账号 1 为预置演示用户，账号 2 为共享演示用户。")
            elif batch.profiles.source_blob == quickpizza.USERS_BLOB:
                lines.append("官方百人练习数据 · 需要站点已初始化这批账号。失败后不会自动切换身份。")
            site = "本机受控验证" if batch.profiles.controlled else "官方演示站"
            lines.append(
                f"{site} · {batch.profiles.origin} · POST {quickpizza.LOGIN}，账号 1、账号 2 各 1 次。"
            )
    elif all(t.identity for t in batch.targets):
        lines.append("无需登录准备，访客不带账号 Cookie。")
    if len(set(label for label, _ in batch.expected)) == len(batch.targets) and batch.targets:
        lines.append(f"已解析目标预计共 {len(batch.expected)} 条业务样本，每个组合 1 次。")
    if args.resend_uncertain:
        lines.append("重发安全性不明，须重新评估重复请求的影响并明确确认。")
    if batch.targets:
        lines.append("本地编辑草稿见 draft.jmx，线程组已禁用。")
    if batch.errors:
        lines.extend(["", "## 待补材料", "", *("- " + error for error in batch.errors)])
    elif batch.authorized:
        lines.append("已沿用相同范围授权。" if args.approval else "已确认本轮登录准备和整批执行范围。")
    else:
        lines.extend(
            [
                "",
                "请集中确认上述身份、判据、登录准备及整批执行范围。确认后可传入以下参数。",
                "",
                f"`--authorize {batch.scope_sha256}`",
            ]
        )
    (out / "preflight.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
    (out / "preflight.status").write_text(status + "\n", encoding="utf8")
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    if not (args.execute and batch.authorized):
        print("\n".join(lines))


def prepare(args):
    try:
        text = args.requests.read_text(encoding="utf-8-sig")
        captured: set[str] = set()
        targets, errors = parse_requests(text, captured)
        batch = Batch(targets, errors, captured=captured)
    except (OSError, UnicodeError):
        text = ""
        batch = Batch([], ["请提供可读取的 UTF-8 浏览器 cURL 文件"])
    batch.quickpizza = args.quickpizza
    classify(batch, args)
    identities(batch, args)
    reject_exposed(batch)
    if batch.targets:
        try:
            generate(batch.targets, args.out / "draft.jmx", args.jmeter)
        except ValueError as exc:
            batch.errors.append(f"全部目标 · {exc}。仅保留离线编辑草稿")
    manifest = authorize(batch, args, text)
    save_checklist(batch, args, manifest)
    return batch
