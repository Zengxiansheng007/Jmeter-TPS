"""Keep identifiable secrets out of published material, including reused literals."""

from html import escape, unescape
import re
from urllib.parse import quote_plus, unquote_plus, urlsplit


def cookie_values(row):
    # Ignore non-identifying flags like locale=1 while tracking distinctive Cookie values.
    values = (part.partition("=")[2].strip() for part in row.split(";"))
    return {value for value in values if len(value) >= 6}


def private_values(batch):
    values = set(batch.captured)
    for cookie in batch.cookies:
        values.update(cookie_values(cookie))
    values.update(batch.ctokens)
    if batch.profiles:
        for profile in batch.profiles.users:
            values.update(profile.values())
    return values - {""}


def reject_exposed(batch):
    values = private_values(batch)
    if not values:
        return

    def exposed(text):
        decoded = unquote_plus(unescape(text))
        return any(value in text or value in decoded for value in values)

    for i, message in enumerate(batch.errors):
        if exposed(message):
            batch.errors[i] = "输入含身份材料，请脱敏后重新导入。"
    for target in list(batch.targets):
        parts = urlsplit(target.url)
        fields = [*target.titles, parts.path, parts.query, target.body or "", *[v for _, v in target.headers]]
        if any(map(exposed, fields)):
            batch.errors.append(f"{target.id} 标题或业务字段重复使用私有凭据，请移除后重新预检。")
            batch.targets.remove(target)
            batch.expected = [pair for pair in batch.expected if pair[0] != target.id]


def clean_material(out, report, summary, values):
    # Input fields are checked above even for short login names and query values. Short substrings
    # cannot identify secrets in vendor assets, timestamps and metrics (e.g. 1 or admin).
    markers = {encoded.encode() for v in values if len(v) >= 6 for encoded in (v, escape(v), quote_plus(v))}
    if any(marker in summary.encode() for marker in markers):
        return False
    if markers:
        for file in [out / "plan.jmx", out / "result/full.jtl", *report.rglob("*")]:
            if file.is_file():
                data = file.read_bytes()
                for marker in markers:
                    if marker not in data:
                        continue
                    # JMeter templates include static JS identifiers such as syntheticResponseTime.
                    if not file.is_relative_to(report) or re.search(
                        rb"(?<!\w)" + re.escape(marker) + rb"(?!\w)", data
                    ):
                        return False
    return True
