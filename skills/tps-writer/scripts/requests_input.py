"""Parse a batch of browser cURLs as data. No command execution."""

from dataclasses import dataclass, field
import re
import shlex
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from privacy import PRIVATE_KEY, cookie_values


@dataclass
class Target:
    method: str
    url: str
    headers: list[tuple[str, str]]
    body: str | None
    encoding: str = "UTF-8"
    follow: bool = False
    id: str = ""
    identity: str = ""
    rule: str = ""
    ctoken: bool = False
    titles: list[str] = field(default_factory=list)
    supplied_titles: set[str] = field(default_factory=set, repr=False)

    def add_title(self, title: str | None, number: int):
        # A later alias can match a generated line label. Keep its provenance even after deduplication.
        if title:
            self.supplied_titles.add(title)
        label = title or f"第 {number} 行"
        if label not in self.titles:
            self.titles.append(label)


def cmd_words(command):
    # Chrome cmd uses ^" for delimiters and ^\" or ^\^" for literal quotes.
    words, word, quoted, started = [], [], False, False
    i = 0
    while i < len(command):
        c = command[i]
        if command.startswith(('^\\^"', '^\\"', '\\"'), i):
            width = 4 if command.startswith('^\\^"', i) else (3 if c == "^" else 2)
            word.append('"')
            i += width
        elif command.startswith('^"', i) or c == '"':
            quoted = not quoted
            i += 2 if c == "^" else 1
        elif c == "^":
            if i + 1 == len(command):
                raise ValueError("cmd 转义不完整")
            word.append(command[i + 1])
            i += 2
        elif c.isspace() and not quoted:
            if started:
                words.append("".join(word))
            word, started = [], False
            i += 1
            continue
        else:
            word.append(c)
            i += 1
        started = True
    if quoted:
        raise ValueError("cmd 引号不完整")
    if started:
        words.append("".join(word))
    return words


def browser_words(command):
    # Chrome cmd escapes argument delimiters. Carets inside Bash strings are literal data.
    windows = command.split(None, 1)[0] == "curl.exe"
    output = []
    i = 0
    quote = None
    escapes = {"n": "\n", "r": "\r", "t": "\t", "'": "'", '"': '"', "\\": "\\"}
    while i < len(command):
        ch = command[i]
        if quote is None and i and command[i - 1].isspace():
            if command.startswith('^"', i):
                return cmd_words(command)
            if command.startswith(("'", "$'"), i):
                windows = False
        # Replace ANSI-C literals with safely quoted text before POSIX tokenization.
        if quote is None and command.startswith("$'", i):
            value = []
            i += 2
            while i < len(command) and command[i] != "'":
                if command[i] == "\\":
                    i += 1
                    if i >= len(command) or command[i] not in escapes:
                        raise ValueError("请提供明确的正文转义")
                    value.append(escapes[command[i]])
                else:
                    value.append(command[i])
                i += 1
            if i == len(command):
                raise ValueError("正文引号不完整")
            output.append(shlex.quote("".join(value)))
        elif ch == "\\" and quote != "'" and i + 1 < len(command):
            output.append(command[i : i + 2])
            i += 1
        else:
            output.append(ch)
            if ch in ("'", '"') and quote in (None, ch):
                quote = None if quote else ch
        i += 1
    return cmd_words(command) if windows else shlex.split("".join(output))


INVALID_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
FIELD_NAME = re.compile(r"""(?:^|[?&;{,\s])["']?([\w.-]+)["']?\s*[:=]""")


def contains_private_field(text):
    decoded = unquote_plus(text)
    if re.search(r"(?i)\b(?:bearer|basic)\s+[a-z0-9._~+/=-]{6,}", decoded):
        return True
    return any(PRIVATE_KEY.search(key) for key in FIELD_NAME.findall(decoded))


def checked_title(label, number, errors):
    if INVALID_TEXT.search(label) or "${" in label or contains_private_field(label):
        errors.append(f"第 {number} 行：请提供无凭据和动态表达式的标题")
        return None
    return label


def markdown_link(text):
    link = re.fullmatch(r"\[([^]]+)\]\((https?://[^)]+)\)", text)
    if link and link[1].strip().lower().startswith(("https://", "http://")) and link[1] != link[2]:
        raise ValueError("链接文字与实际地址不同，请提供唯一地址")
    return link


def parse_one(command, captured):
    if INVALID_TEXT.search(command) or any(x in command for x in ("${", "$(", chr(96))):
        raise ValueError("需要静态文本，不能使用动态表达式")
    words = browser_words(command)[1:]
    if any("${" in word for word in words):
        raise ValueError("请求包含 JMeter 表达式，请提供字面值")
    tokens = iter(words)
    headers: list[tuple[str, str]] = []
    url, method, body, follow = None, None, None, False
    encoding = "UTF-8"
    captured_session = ""
    for arg in tokens:
        link = markdown_link(arg)
        if link:
            arg = link[2]
        if arg in ("-L", "--location"):
            follow = True
        elif arg == "--compressed":
            continue
        elif arg.startswith(("https://", "http://")) and url is None:
            url = arg
        elif arg in (
            "-X",
            "--request",
            "-H",
            "--header",
            "-d",
            "--data",
            "--data-raw",
            "-b",
            "--cookie",
            "--url",
        ):
            value = next(tokens, None)
            if value is None:
                raise ValueError("选项缺少值")
            if arg in ("-b", "--cookie"):
                if captured_session or any(ord(c) < 32 for c in value):
                    raise ValueError("请提供唯一完整 Cookie")
                captured_session = value
                captured.update(cookie_values(captured_session))
                if "=" not in value:
                    raise ValueError("请提供完整的本地 Cookie 行")
            elif arg in ("-X", "--request"):
                if method is not None:
                    raise ValueError("每条 cURL 需要唯一请求方法")
                method = value
            elif arg == "--url":
                if url:
                    raise ValueError("每条 cURL 需要唯一地址")
                url = value
            elif arg in ("-H", "--header"):
                key, sep, val = value.partition(":")
                name = key.lower()
                if not sep or not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_|~-]+", key):
                    raise ValueError("需要完整的请求头")
                if name != "cookie" and PRIVATE_KEY.search(name):
                    raise ValueError("需要本地凭据引用或静态签名约定")
                if re.search(r"[\r\n]", val):
                    raise ValueError("请求头含非法换行")
                if name != "cookie" and (
                    contains_private_field(val) or re.search(r"://[^/\s]*@", unquote_plus(val))
                ):
                    raise ValueError("请求头包含凭据，需要脱敏地址")
                if name not in ("cookie", "content-length", "host"):
                    if name == "content-type" and any(k.lower() == name for k, _ in headers):
                        raise ValueError("请提供唯一的 Content-Type")
                    headers.append((key, val.lstrip()))
                if name == "cookie":
                    if captured_session:
                        raise ValueError("请提供唯一完整 Cookie")
                    captured_session = val.lstrip()
                    captured.update(cookie_values(captured_session))
                if name == "content-type":
                    if re.search("multipart/|octet-stream", val, re.I):
                        raise ValueError("需提供可重放的文本正文")
                    match = re.search(r'charset\s*=\s*"?([\w.-]+)', val, re.I)
                    if match:
                        encoding = match[1]
            else:
                if body is not None or (arg != "--data-raw" and value.startswith("@")):
                    raise ValueError("请提供完整的单段内联文本正文")
                body = value
        else:
            raise ValueError("上传、二进制或未识别选项，需提供完整静态文本请求")
    if url and (any(c.isspace() for c in url) or "\\" in url):
        raise ValueError("请提供已编码的 HTTP(S) 地址")
    parts = urlsplit(url or "")
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError("需要明确的 HTTP(S) 地址")
    if parts.port == 0:
        raise ValueError("端口无效")
    if follow and method and method not in ("GET", "HEAD"):
        raise ValueError("显式方法与跳转组合需要确认各跳的方法和正文，请提供最终目标的完整 cURL")
    method = method or ("POST" if body is not None else "GET")
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS") or (
        body is not None and method in ("GET", "HEAD", "OPTIONS")
    ):
        raise ValueError("请确认方法及正文传输方式")
    if body is not None:
        if contains_private_field(body):
            raise ValueError("请先移除正文中的敏感凭据")
        media = next(
            (v.partition(";")[0].strip().lower() for k, v in headers if k.lower() == "content-type"), ""
        )
        if media and not (
            media in ("application/json", "application/x-www-form-urlencoded")
            or media.startswith("text/")
            or media.endswith("+json")
        ):
            raise ValueError("仅支持 JSON、URL 编码表单或纯文本正文")
        try:
            body.encode(encoding)
        except (LookupError, UnicodeError):
            raise ValueError("正文编码无效") from None
        if not any(k.lower() == "content-type" for k, v in headers):
            headers.append(("Content-Type", "application/x-www-form-urlencoded"))
    query = []
    for item in parts.query.split("&"):
        key = unquote_plus(item.partition("=")[0]).lower()
        if key == "ctoken":
            token = item.partition("=")[2]
            captured.update((token, unquote_plus(token)))
            continue
        elif PRIVATE_KEY.search(key) or contains_private_field(item):
            raise ValueError("查询串凭据或动态签名需另行提供本地引用")
        else:
            query.append(item)
    clean = urlunsplit(parts._replace(query="&".join(query), fragment=""))
    identity = (
        method,
        parts._replace(fragment=""),
        tuple(sorted(((k.lower(), v) for k, v in headers), key=lambda pair: pair[0])),
        body,
        encoding.lower(),
        follow,
    )
    return identity, Target(method, clean, headers, body, encoding, follow)


def parse_requests(text, captured):
    # Rich-text export escapes Markdown punctuation and encodes leading spaces.
    if re.search(r"(?m)^&#x20; ", text):
        text = re.sub(r"(?m)^&#x20; ", " ", text)
        text = re.sub(r"\\([\\:.\-])", r"\1", text)
        text = text.replace("^\\\n", "^\n").replace("^\\\r\n", "^\r\n")
        text = re.sub(
            r"\[(https?://[^]\s]+)\]\((https?://[^)\s]+)\)", lambda m: m[1] if m[1] == m[2] else m[0], text
        )
    targets: dict[tuple, Target] = {}
    errors: list[str] = []
    links: list[tuple[str | None, str, int]] = []
    title = None
    title_line = 0
    next_line = 1
    for raw in re.split(r"(?<![\\^])\n", text):
        number = next_line
        next_line += raw.count("\n") + 1
        line = re.sub(r"[\\^]\n", "", raw).strip()
        if not line or line.startswith(chr(96) * 3):
            continue
        table_row = line.startswith("|")
        if table_row:
            cells = [x.strip().strip(chr(96)) for x in line.strip("|").split("|")]
            if all(re.fullmatch("[-: ]+", x) for x in cells) or cells[-1].lower() in ("curl", "请求", "链接"):
                continue
            if len(cells) != 2:
                errors.append(f"第 {number} 行：请将表格行重贴为标题和完整 cURL")
                title = None
                continue
            title, line = cells
            title = checked_title(title, number, errors)
        try:
            link = markdown_link(line)
        except ValueError as error:
            errors.append(f"第 {number} 行：{error}")
            title = None
            continue
        if link or line.startswith(("https://", "http://")):
            url = link[2] if link else line
            aliases: list[str | None] = [title] if title else []
            if link and link[1] != url:
                alias = checked_title(link[1], number, errors)
                if alias != link[1]:
                    title = None
                    continue
                aliases.append(alias)
            if not aliases:
                aliases.append(None)
            links.extend((alias, url, number) for alias in aliases)
            title = None
        elif re.match(r"curl(?:\.exe)?\s", line):
            try:
                key, target = parse_one(line, captured)
                if key not in targets:
                    target.id = f"T{len(targets) + 1:02d}"
                    targets[key] = target
                targets[key].add_title(title, number)
            except (ValueError, UnicodeError) as error:
                message = (
                    str(error)
                    if type(error) is ValueError
                    and not str(error).isascii()
                    and not str(error).startswith("Port")
                    else "请核对参数、引号及地址"
                )
                # Even tokenization can fail before we discover a session copied into the title.
                errors.append(f"第 {number} 行：{message}")
            title = None
        elif not table_row and len(line) < 100 and not any(c in line for c in ("=", "://", " -", "@")):
            if title:
                errors.append(f"第 {title_line} 行：需要完整 cURL")
            title_line = number
            title = checked_title(
                re.sub(r"^[0-9]+、\s*", "", line.lstrip("# ").rstrip("：:")), number, errors
            )
        else:
            errors.append(f"第 {number} 行：需要完整浏览器 cURL")
            title = None
    if title:
        errors.append(f"第 {title_line} 行：需要完整 cURL")
    for label, url, number in links:
        matches = [target for key, target in targets.items() if key[1].geturl() == url]
        if len(matches) == 1:
            matches[0].add_title(label, number)
        else:
            errors.append(f"第 {number} 行：链接需对应唯一完整 cURL，请补贴该项")
    if not targets and not errors:
        errors.append("需要完整 cURL")
    return list(targets.values()), errors
