"""Watch native JMeter intervals. Console data never supplies formal metrics."""

from decimal import Decimal
import re
import time


_INTERVAL = re.compile(
    r"summary\s+\+\s+(\d+)\s+in\s+\d+:[0-5]\d:[0-5]\d\s+=\s+\d+(?:[.,]\d+)?/s"
    r"\s+Avg:\s+\d+\s+Min:\s+\d+\s+Max:\s+\d+\s+Err:\s+(\d+)\s+\((\d+(?:[.,]\d+)?)%\)"
    r"(?:\s+Active:\s+\d+\s+Started:\s+\d+\s+Finished:\s+\d+)?"
)


class Protection:
    def __init__(self, rules, formal):
        self.rules = rules
        self.consecutive = 0
        self.reason = None
        self.launch = self.last = None
        self.formal = formal
        self.progress = {"intervals": 0, "last_interval_seconds": None}

    def started(self):
        self.launch = self.last = time.monotonic()

    def check(self):
        if self.launch is None:
            return None
        silence = time.monotonic() - self.last
        if self.formal and not self.reason and silence >= self.rules["silence"]:
            self.reason = "silence"
            self.progress["silent_seconds"] = int(silence)
        return self.reason

    def annotate(self, stage):
        stage["progress"] = self.progress
        if stage["stop_code"] == "silence":
            elapsed = self.progress["last_interval_seconds"]
            last = f"最后有效区间在第 {elapsed} 秒" if elapsed is not None else "本档未收到有效区间"
            stage["reason"] = f"{last}，连续 {self.progress['silent_seconds']} 秒无有效区间摘要，暂停该接口。"

    def __call__(self, line):
        match = _INTERVAL.fullmatch(line.strip())
        if not match or self.check():
            return
        samples, errors, pct = match.groups()
        rate = Decimal(pct.replace(",", "."))
        if not 0 <= int(errors) <= int(samples) or not int(samples) or rate > 100:
            return
        self.last = time.monotonic()
        self.progress.update(intervals=self.progress["intervals"] + 1, error_pct=str(rate),
                             last_interval_seconds=int(self.last - self.launch))
        self.consecutive = self.consecutive + 1 if rate >= self.rules["error_pct"] else 0
        if self.consecutive >= self.rules["consecutive"]:
            self.reason = "errors"
