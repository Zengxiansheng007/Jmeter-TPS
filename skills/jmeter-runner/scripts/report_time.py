"""Format legacy input for JMeter -g and read sampling boundaries from native HTML."""

from contextlib import contextmanager
import csv
from datetime import datetime
import re
import time


_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}")
_EPOCH = re.compile(r"[0-9]{1,15}")
_CELL = re.compile(r'<td>\s*(Start|End) Time:?\s*</td>\s*<td>\s*"([^"<]{1,32})"\s*</td>')


def valid_stamp(value):
    if not isinstance(value, str) or not _STAMP.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def check_timestamp(value):
    if not _EPOCH.fullmatch(value) and not valid_stamp(value):
        raise ValueError("Invalid JTL timestamp")


def sample_period(index):
    """Only accept an unambiguous native pair. Never substitute JVM times or row order."""
    cells = _CELL.findall(index)
    if len(cells) == 2:
        (first, start), (last, end) = cells
        if (first, last) == ("Start", "End") and valid_stamp(start) and valid_stamp(end) and start <= end:
            return start, end
    return None, None


@contextmanager
def recovery_input(source, scratch, deadline):
    # JMeter uses one date pattern to parse CSV and render HTML. Only change the time
    # column on a private CSV copy; preserve quoted fields and multiline failures.
    copy = scratch / "result.jtl"
    output = copy.open("x", encoding="utf-8", newline="")
    try:
        with output, source.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            fields = next(rows, [])
            column = fields.index("timeStamp")
            writer = csv.writer(output)
            writer.writerow(fields)
            for row in rows:
                if time.monotonic() >= deadline:
                    raise TimeoutError
                if len(row) != len(fields):
                    raise ValueError
                stamp = row[column]
                if _EPOCH.fullmatch(stamp):
                    seconds, millis = divmod(int(stamp), 1000)
                    row[column] = f"{datetime.fromtimestamp(seconds):%Y-%m-%d %H:%M:%S}.{millis:03}"
                elif not valid_stamp(stamp):
                    raise ValueError
                writer.writerow(row)
        yield copy
    finally:
        copy.unlink(missing_ok=True)
