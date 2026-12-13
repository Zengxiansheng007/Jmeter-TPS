"""Read authorized local rows without exposing their values in diagnostics."""

from pathlib import Path
import sys


def read_column(path: Path | None, header: str, *, stdin=False):
    try:
        if stdin:
            raw = sys.stdin.buffer.read()
        elif path is not None:
            raw = path.read_bytes()
        else:
            raise ValueError(f"缺少 {header} 文件")
        rows = raw.decode("utf-8-sig").replace("\r\n", "\n").removesuffix("\n").split("\n")
    except (OSError, UnicodeError):
        rows = []
    # A pasted Cookie is accepted over stdin only. Files always have a header.
    if stdin and len(rows) == 1 and "=" in rows[0]:
        item = rows[0]
        if item.lower().startswith("cookie:"):
            item = item.partition(":")[2].lstrip()
        rows = [header, item]
    if (
        rows[:1] != [header]
        or len(rows) < 2
        or any(
            not row.strip()
            or "${" in row
            or any(ord(ch) < 32 or ord(ch) == 127 or ch in "\u0085\u2028\u2029" for ch in row)
            for row in rows[1:]
        )
    ):
        raise ValueError(f"需要有效的 UTF-8 单列 {header} 文件，每个账号一行")
    if header == "cookie":
        seen = set()
        for number, row in enumerate(rows[1:], 1):
            # HTTP clients trim outer whitespace. Such a row cannot match the emitted header exactly.
            if row != row.strip():
                raise ValueError(f"账号 {number} 首尾含空白，无法唯一核对实际 Cookie")
            fields = [part.strip().partition("=") for part in row.rstrip("; ").split(";")]
            if any(not name or not sep or not name.isascii() or " " in name for name, sep, _ in fields):
                raise ValueError(f"账号 {number} 需要完整 Cookie")
            canonical = tuple(sorted(fields))
            if canonical in seen:
                raise ValueError(f"账号 {number} 的 Cookie 重复，无法唯一核对身份")
            seen.add(canonical)
    return rows[1:]
