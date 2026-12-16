"""Resolve a fixed target origin and method without DNS or JMeter side effects."""

import re
from urllib.parse import urlsplit


def origin(value, *, has_path=False):
    try:
        if not isinstance(value, str) or re.search(r"[\s\\\x00-\x1f]", value):
            raise ValueError
        url = urlsplit(value)
        if (url.scheme not in ("http", "https") or not url.hostname
                or not re.fullmatch(r"(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]+)?", url.netloc)
                or url.port == 0):
            raise ValueError
        if not has_path and (url.path not in ("", "/") or "?" in value or "#" in value):
            raise ValueError
        host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
        default = 443 if url.scheme == "https" else 80
        port = "" if url.port in (None, default) else f":{url.port}"
        return f"{url.scheme}://{host}{port}"
    except ValueError:
        raise ValueError("请指定唯一的 HTTP(S) 目标环境，仅含协议、主机和可选端口。") from None


def endpoint(request, configs):
    def effective(key, default=""):
        for item in [request, *reversed(configs)]:
            value = item.get("HTTPSampler." + key)
            if value:
                return value
        return default

    if any(effective(flag, "false").lower() != "false" for flag in ("auto_redirects", "image_parser")):
        raise ValueError
    if (effective("proxyHost") or effective("FILE_NAME")
            or effective("implementation") not in ("", "HttpClient4")):
        raise ValueError
    method = effective("method", "GET")
    if method not in {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}:
        raise ValueError
    path = effective("path")
    if path.startswith(("http://", "https://")):
        return method, origin(path, has_path=True)
    if path.startswith(("//", "\\", "$")) or ":" in path.partition("/")[0]:
        raise ValueError
    protocol = effective("protocol", "http")
    domain = effective("domain")
    port = effective("port")
    suffix = f":{port}" if port and port != "0" else ""
    return method, origin(f"{protocol}://{domain}{suffix}")
