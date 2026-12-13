"""Keep identifiable secrets out of published material, including reused literals."""

from collections import Counter
from html import escape, unescape
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus, unquote_plus, urlsplit


PRIVATE_KEY = re.compile(
    r"password|passwd|secret|token|api[-_]?key|cookie|session|authorization|credential|signature|"
    r"(?:^|[-_])(?:auth|sid|sign|jwt|bearer)(?:$|[-_])",
    re.I,
)


def cookie_values(row):
    values = set()
    for part in row.split(";"):
        key, _, value = part.partition("=")
        value = value.strip().strip('"')
        # Session keys identify even a very short value. Ignore ordinary flags like locale=1.
        if value and (len(value) >= 6 or PRIVATE_KEY.search(key.strip())):
            values.add(value)
    return values


def private_values(batch, *, include_profiles=True):
    values = set(batch.captured)
    for cookie in batch.cookies:
        values.update(cookie_values(cookie))
    values.update(batch.ctokens)
    if include_profiles and batch.profiles:
        for profile in batch.profiles.users:
            values.update(profile.values())
    return values - {""}


def reject_exposed(batch):
    values = private_values(batch)
    if not values:
        return

    def exposed(text):
        decoded = unquote_plus(unescape(text))
        for value in values:
            if len(value) <= 2 and value.isalnum():
                # A one-letter session value can also occur inside an unrelated word such as "query".
                token = rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])"
                if re.search(token, text) or re.search(token, decoded):
                    return True
            elif value in text or value in decoded:
                return True
        return False

    for i, message in enumerate(batch.errors):
        row = re.match(r"第 [1-9][0-9]* 行：", message)
        start = row.end() if row else 0
        if exposed(message[start:]):
            batch.errors[i] = message[:start] + "输入含身份材料，请脱敏后重新导入。"
    for target in list(batch.targets):
        parts = urlsplit(target.url)
        fields = [
            *target.supplied_titles,
            parts.path,
            parts.query,
            target.body or "",
            *[v for _, v in target.headers],
        ]
        if any(map(exposed, fields)):
            batch.errors.append(f"{target.id} 标题或业务字段重复使用私有凭据，请移除后重新预检。")
            batch.targets.remove(target)
            batch.expected = [pair for pair in batch.expected if pair[0] != target.id]


def markers_for(values):
    # Short private values are checked in user fields, not against bundled JMeter assets.
    return {encoded.encode() for v in values if len(v) >= 6 for encoded in (v, escape(v), quote_plus(v))}


def without_training_addresses(summary, profiles):
    # Each approved URL has one fixed slot. Keep titles and all other occurrences in the scan.
    origin = profiles.origin
    for path in ("/api/quotes", "/api/ratings"):
        summary = summary.replace(f" · GET {origin}{path}\n", f" · GET {path}\n", 1)
    site = "本机受控验证" if profiles.controlled else "官方演示站"
    login = f"\n{site} · {origin} · POST /api/users/token/login，账号 1、账号 2 各 1 次。\n"
    return summary.replace(login, login.replace(origin, ""), 1).encode()


def without_default_host(plan, host):
    # Check the actual property, then mask just its value in memory. Preserve comments and raw bytes.
    try:
        domains = ET.fromstring(plan).findall(
            "./hashTree/hashTree/hashTree/ConfigTestElement[@guiclass='HttpDefaultsGui']"
            "/stringProp[@name='HTTPSampler.domain']"
        )
    except ET.ParseError:
        return plan
    if len(domains) != 1 or domains[0].text != host:
        return plan
    field = f'<stringProp name="HTTPSampler.domain">{host}</stringProp>'.encode()
    return plan.replace(field, b'<stringProp name="HTTPSampler.domain" />', 1)


def template_text_only(templates, relative, data, marker):
    """Verify an exact JMeter asset or unchanged lines from the installed template."""
    if templates is None:
        return False
    asset = templates / relative
    if asset.is_file():
        return asset.read_bytes() == data
    source = asset.with_name(asset.name + ".fmkr")
    if not source.is_file():
        return False
    fixed = Counter(
        line for line in source.read_bytes().splitlines()
        if marker in line and b"${" not in line and b"<#" not in line
    )
    return Counter(line for line in data.splitlines() if marker in line) <= fixed


def clean_material(out, report, summary, values, *, profiles=None, templates=None):
    markers = markers_for(values)
    host_markers = set()
    demo_names = set()
    host = ""
    if profiles:
        host = urlsplit(profiles.origin).hostname or ""
        training = markers_for(value for user in profiles.users for value in user.values())
        # Never exempt a session, captured value or query token, even if also used by a profile.
        host_markers = {m for m in training - markers if m in host.encode()}
        names = markers_for(user["username"] for user in profiles.users)
        passwords = markers_for(user["password"] for user in profiles.users)
        demo_names = names - passwords - markers
        markers.update(training)
    if not markers:
        return True

    def exposed(data, *, masked=None, asset=None):
        for marker in markers:
            if marker in host_markers:
                if marker in (masked if masked is not None else data):
                    return True
            elif marker in data:
                # JMeter templates include static JS identifiers such as syntheticResponseTime.
                if asset is not None:
                    in_identifier = not re.search(rb"(?<!\w)" + re.escape(marker) + rb"(?!\w)", data)
                    if (marker in demo_names or in_identifier) and template_text_only(
                        templates, asset, data, marker
                    ):
                        continue
                return True
        return False

    visible = without_training_addresses(summary, profiles) if host_markers else None
    if exposed(summary.encode(), masked=visible):
        return False
    plan = out / "plan.jmx"
    for file in [plan, out / "result/full.jtl", *report.rglob("*")]:
        if file.is_file():
            data = file.read_bytes()
            visible = without_default_host(data, host) if host_markers and file == plan else None
            asset = file.relative_to(report) if file.is_relative_to(report) else None
            if exposed(data, masked=visible, asset=asset):
                return False
    return True
