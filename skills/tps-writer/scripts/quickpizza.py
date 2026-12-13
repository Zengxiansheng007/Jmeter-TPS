"""QuickPizza training fixture. No generic login or network preflight."""

from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import hashlib
import json
import re
import socket
import ssl
from urllib.parse import urlsplit


OFFICIAL = "https://quickpizza.grafana.com"
EXAMPLES_BLOB = "214b2ac5b4bb4591c5f35e25823275d974cf1633"
USERS_BLOB = "681411efe4bfc390aa639732f618bd11bc90b876"
LOGIN = "/api/users/token/login"
EXPIRY = re.compile(
    r"(?:登[录入](?:状态|态|信息|凭证|会话)?|会话)(?:已经|已)?(?:过期|失效|超时)"
    r"|未登[录入]|请(?:先|重新)登[录入]"
    r"|\b(?:login|session|token)\s+(?:(?:has|is)\s+)?(?:expired|invalid|timed\s+out)\b"
    r"|\b(?:expired|invalid|timed\s+out)\s+(?:(?:access|refresh)\s+)?(?:login|session|token)\b"
    r"|\b(?:please\s+(?:log|sign)\s*in|not\s+logged\s+in|login\s+required)\b",
    re.I,
)


@dataclass
class Profiles:
    origin: str
    users: list[dict[str, str]] = field(repr=False)
    controlled: bool
    source_blob: str | None = None

    @property
    def distinct(self):
        return len({user["username"].casefold() for user in self.users}) == 2


def unique_fields(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("重复字段")
    return result


def decode_json(data):
    def reject_nonfinite(_):
        raise ValueError("无效 JSON 数值")

    return json.loads(
        data.decode("utf-8-sig"), object_pairs_hook=unique_fields, parse_constant=reject_nonfinite
    )


def example_users(data):
    """Only the two expected-200 login examples in Grafana's pinned k6 input, as data."""
    # k6/internal/01.quickpizza.js, lines 29 and 93–94. Never run the example, which
    # also contains registration, intentional failures and unrelated HTTP requests.
    lines = data.decode("utf8").splitlines()
    first = lines[28].strip().removeprefix("let data = {").removesuffix("};")
    second = lines[92].strip() + " " + lines[93].strip().removesuffix(",")
    users = []
    for row in (first, second):
        fields = re.fullmatch(r'username: ("[^"]+"), password: ("[^"]+")', row)
        if not fields:
            raise ValueError("官方登录示例结构不符")
        users.append(dict(username=json.loads(fields[1]), password=json.loads(fields[2])))
    return users


def profiles(args, targets):
    source = args.quickpizza_users or args.quickpizza_test_users
    if not source:
        if args.execute:
            raise ValueError("T02 待补两个不同的 QuickPizza 演示身份，请重新预检")
        return None
    controlled = args.quickpizza_test_users is not None
    origin = OFFICIAL
    if controlled:
        parts = urlsplit(targets[0].url if targets else "")
        if parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port:
            raise ValueError("本机受控身份仅限 127.0.0.1 的 HTTP 测试端口")
        origin = f"http://127.0.0.1:{parts.port}"
    if [t.url for t in targets] != [origin + "/api/quotes", origin + "/api/ratings"]:
        site = "本机受控站" if controlled else "官方演示站"
        raise ValueError(f"T01、T02 仅允许{site}的两条只读查询，按语录、评分排序")
    if any(t.follow for t in targets):
        raise ValueError("T01、T02 验收查询不跟随跳转")
    try:
        data = source.read_bytes()
    except OSError:
        raise ValueError("T02 演示身份文件无法读取") from None
    blob = None
    if not controlled:
        blob = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        if blob not in (EXAMPLES_BLOB, USERS_BLOB):
            raise ValueError("T02 官方演示数据版本不符，请核对固定来源的原始文件")
    try:
        users = example_users(data) if blob == EXAMPLES_BLOB else decode_json(data)["users"]
    except (IndexError, ValueError, TypeError, KeyError, RecursionError):
        raise ValueError("T02 演示身份文件无法读取") from None
    selected = []
    for number in (1, 2):
        if not isinstance(users, list) or len(users) < number or not isinstance(users[number - 1], dict):
            raise ValueError(f"T02 待补账号 {number} 的演示身份")
        profile = users[number - 1]
        name, password = profile.get("username"), profile.get("password")
        if not all(isinstance(value, str) and value.strip() == value and value for value in (name, password)):
            raise ValueError(f"T02 待补账号 {number} 的完整演示身份")
        if controlled and not name.startswith("synthetic_"):
            raise ValueError(f"T02 账号 {number} 须使用本机专用虚构身份")
        selected.append(dict(username=name, password=password))
    pair = Profiles(origin, selected, controlled, blob)
    if not pair.distinct:
        raise ValueError("T02 演示身份重复，待补与账号 1 不同的账号 2")
    return pair


def has_login_hint(value):
    """Match decoded string values, including nested arrays and objects, just like response.groovy."""
    if isinstance(value, str):
        return EXPIRY.search(value) is not None
    if isinstance(value, dict):
        return any(map(has_login_hint, value.values()))
    if isinstance(value, list):
        return any(map(has_login_hint, value))
    return False


def denied_reason(response):
    """Report only recognized error categories. Do not echo response bodies or headers."""
    try:
        raw = response.read(1025)
        if len(raw) <= 1024:
            error = decode_json(raw)
            if error == {"error": "authentication failed"}:
                return "演示账号未初始化或凭据不匹配，请核对演示数据来源与站点版本"
            if error == {"error": "invalid csrf token"}:
                return "请求校验失败，请核对登录方式与站点版本"
    except (ValueError, OSError, HTTPException, RecursionError):
        pass
    return "原因未确认，请核对演示身份和站点版本"


def login(profiles, user, attempt):
    """One POST, one response, no redirect handler, retries or ambient Cookie jar."""
    if profiles.controlled:
        connection = HTTPConnection("127.0.0.1", urlsplit(profiles.origin).port, timeout=15)
    else:
        connection = HTTPSConnection(
            urlsplit(OFFICIAL).netloc, timeout=15, context=ssl.create_default_context()
        )
    with closing(connection):
        connection.request(
            "POST",
            LOGIN,
            json.dumps(user).encode(),
            {"Content-Type": "application/json", "Accept": "application/json"},
        )
        response = connection.getresponse()
        attempt["http_status"] = response.status
        if response.status != 200:
            attempt["reason"] = f"登录返回 HTTP {response.status}"
            if response.status == 401:
                attempt["reason"] += "，" + denied_reason(response)
            return None
        raw = response.read(65537)
        if len(raw) > 65536:
            attempt["reason"] = "登录响应过大，无法核验"
            return None
        body = decode_json(raw)
    if has_login_hint(body):
        attempt["reason"] = "登录响应提示登录失效"
        return None
    token = body.get("token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9._~+/=-]{1,8192}", token):
        attempt["reason"] = "登录响应没有可用的会话"
        return None
    if body.get("success", True) is not True or body.get("error"):
        attempt["reason"] = "登录响应表明未成功"
        return None
    if not profiles.controlled and len(token) != 16:
        attempt["reason"] = "官方演示站登录响应的会话长度不符"
        return None
    if body.get("username", user["username"]) != user["username"]:
        attempt["reason"] = "登录响应与请求身份不符"
        return None
    return "qp_user_token=" + token


def network_reason(error):
    for kind, reason in [
        (socket.gaierror, "DNS 解析失败"),
        (ssl.SSLCertVerificationError, "TLS 证书验证失败"),
        (ssl.SSLError, "TLS 连接失败"),
        (TimeoutError, "登录超时"),
        (KeyboardInterrupt, "用户中断登录准备"),
        (ConnectionRefusedError, "连接被拒绝"),
        (ConnectionError, "连接断开"),
        (HTTPException, "HTTP 响应不完整"),
    ]:
        if isinstance(error, kind):
            return reason
    return "登录连接失败"


def prepare_sessions(out, batch):
    """Persist sanitized attempts separately, even if login preparation stops early."""
    demo = batch.profiles
    receipt = dict(
        site="loopback" if demo.controlled else "official",
        scope_sha256=batch.scope_sha256,
        distinct_identities=demo.distinct,
        demo_source_blob=demo.source_blob,
        ready=False,
        attempts=[],
    )

    def save():
        (out / "preparation.json").write_text(
            json.dumps(receipt, indent=2, ensure_ascii=False), encoding="utf8"
        )

    summary = out / "summary.md"
    lines = ["", "## 登录准备", "", "脱敏记录见 preparation.json，登录准备不计入业务样本。"]
    for number, user in enumerate(demo.users, 1):
        account = str(number)
        attempt = dict(
            account_no=account,
            session_row=None,
            status="started",
            reason="",
            http_status=None,
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        receipt["attempts"].append(attempt)
        save()
        cookie = None
        try:
            cookie = login(demo, user, attempt)
        except (OSError, HTTPException, KeyboardInterrupt) as error:
            attempt.update(status="unknown", reason=network_reason(error) + "，服务端结果未知")
        except (ValueError, RecursionError):
            attempt["reason"] = "登录响应不是有效 JSON"
        attempt["ended_at"] = datetime.now(timezone.utc).isoformat()
        if cookie in batch.cookies:
            attempt["reason"] = "会话重复，无法唯一绑定登录身份"
            cookie = None
        if not cookie:
            if attempt["status"] != "unknown":
                attempt["status"] = "failed"
            lines.append(
                f"- 账号 {account} · {attempt['reason']}。T02 待补有效身份，核对原因和重发风险后另开一轮。"
            )
            save()
            break
        batch.cookies.append(cookie)
        attempt.update(session_row=account, status="ready")
        lines.append(f"- 账号 {account} · 登录成功，本轮会话编号 {account}。")
        save()
    receipt["ready"] = len(batch.cookies) == 2
    if receipt["ready"]:
        lines.append("T02 按相同编号绑定本机会话行，逐条核对实际发送的身份。")
        snapshot = "\n".join(["cookie", *batch.cookies, ""]).encode("utf8")
        receipt["accounts_sha256"] = hashlib.sha256(snapshot).hexdigest()
    save()
    with summary.open("a", encoding="utf8") as stream:
        stream.write("\n".join(lines) + "\n")
    if not receipt["ready"]:
        print(summary.read_text(encoding="utf8"))
    return receipt["ready"]


def verify_bindings(out, record):
    """Join the approved scope, two preparations and actual JTL credentials by row."""
    try:
        data = (out / "preparation.json").read_bytes()
        receipt = json.loads(data)
        scope = json.loads((out / "preflight.json").read_bytes())
        rows = (out / ".private/accounts.csv").read_bytes()
        attempts = [
            (item["account_no"], item["session_row"], item["status"], item["http_status"])
            for item in receipt["attempts"]
        ]
        samples = sorted((s["target"], s["intended_account_no"], s["account_no"]) for s in record["samples"])
        return (
            scope["authorized"] is True
            and scope["quickpizza"] is True
            and receipt["ready"] is True
            and receipt["distinct_identities"] is True
            and receipt["scope_sha256"] == scope["scope_sha256"]
            and receipt["accounts_sha256"] == hashlib.sha256(rows).hexdigest()
            and record["preparation_sha256"] == hashlib.sha256(data).hexdigest()
            and attempts == [("1", "1", "ready", 200), ("2", "2", "ready", 200)]
            and samples == [("T01", "guest", "guest"), ("T02", "1", "1"), ("T02", "2", "2")]
        )
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return False
