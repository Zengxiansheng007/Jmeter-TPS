"""Compare both JMeter 5.6.3 dashboard tables to the same business samples."""

from collections import Counter
import csv
import hashlib
import json
import re


def table_rows(report):
    index = (report / "index.html").read_text(encoding="utf8")
    if not all(
        marker in index
        for marker in (
            "Apache JMeter Dashboard",
            '"full.jtl"',
            'id="statisticsTable"',
            'src="content/js/dashboard.js"',
            'src="content/js/dashboard-commons.js"',
            "</html>",
        )
    ):
        raise ValueError
    for resource in re.findall(r'(?:href|src)="([^"#]+)"', index):
        if "://" not in resource and not (report / resource).stat().st_size:
            raise ValueError
    # The browser renders dashboard.js, not statistics.json. Read the data without executing JS.
    script = (report / "content/js/dashboard.js").read_text(encoding="utf8")
    _, table = script.split('createTable($("#statisticsTable"), ')
    data, _ = json.JSONDecoder().raw_decode(table)
    return [row["data"][:3] for row in [data["overall"], *data["items"]]]


def checked_hash(report, jtl):
    """Return the complete native report fingerprint only after both tables agree."""
    try:
        totals: Counter[str] = Counter()
        errors: Counter[str] = Counter()
        with jtl.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream, strict=True):
                for key in (row["label"], "Total"):
                    totals[key] += 1
                    errors[key] += row["success"] != "true"
        expected = sorted([name, count, errors[name]] for name, count in totals.items())
        stats = json.loads((report / "statistics.json").read_bytes())
        if not expected or set(stats) != totals.keys():
            return None
        if any(item["transaction"] != name for name, item in stats.items()):
            return None
        rows = [[k, item["sampleCount"], item["errorCount"]] for k, item in stats.items()]
        for table in (rows, table_rows(report)):
            if sorted(table) != expected or any(type(n) is not int for row in table for n in row[1:]):
                return None
        fingerprint = hashlib.sha256()
        for file in sorted(report.rglob("*")):
            if file.is_file():
                fingerprint.update(file.relative_to(report).as_posix().encode())
                fingerprint.update(hashlib.sha256(file.read_bytes()).digest())
        return fingerprint.hexdigest()
    except (OSError, csv.Error, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
