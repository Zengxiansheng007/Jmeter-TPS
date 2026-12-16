"""Watch native JMeter intervals. Console data never supplies formal metrics."""

from decimal import Decimal
import re
import time


_SUMMARY = re.compile(
    r"summary\s+([+=])\s+(\d+)\s+in\s+\d+:[0-5]\d:[0-5]\d\s+=\s+\d+(?:[.,]\d+)?/s"
    r"\s+Avg:\s+\d+\s+Min:\s+\d+\s+Max:\s+\d+\s+Err:\s+(\d+)\s+\((\d+(?:[.,]\d+)?)%\)"
    r"(?:\s+Active:\s+\d+\s+Started:\s+\d+\s+Finished:\s+\d+)?"
)


def confirms_jtl(stage, rows, *, required):
    """The engine's final count can attest completeness, never supply a reported metric."""
    path = stage / "jmeter.log"
    log = path.read_text(encoding="utf-8") if path.exists() else ""
    engine = log.partition("o.a.j.JMeter: Generating Dashboard")[0]
    prior, marker, final = engine.partition("o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test")
    prefix = "o.a.j.r.Summariser: "
    if prefix in engine:
        lines = [s.partition(prefix)[2] for s in final.splitlines() if prefix in s]
    else:
        # An external JTL may have only the captured console or no engine logs.
        console = stage / "console.log"
        text = console.read_text(encoding="utf-8") if console.exists() else engine
        lines = [s for s in text.splitlines() if s.startswith("summary ")]
        if not marker and not required and not lines:
            return True  # standalone caller attests provenance and completeness
        if (marker or required) and "... end of run" not in text.splitlines():
            return False
    if not lines:
        return False
    match = _SUMMARY.fullmatch(lines[-1].strip())
    if not match and not marker and not required:
        match = re.fullmatch(r"summary\s+(=)\s+(\d+)\s+in\s+\d+s\s+=\s+\d+(?:[.,]\d+)?/s", lines[-1])
    # An interval can represent the whole run only when no earlier interval exists.
    return bool(match and int(match[2]) == rows and
                (match[1] == "=" or (len(lines) == 1 and prefix not in prior)))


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
        match = _SUMMARY.fullmatch(line.strip())
        if not match or match[1] != "+" or self.check():
            return
        _, samples, errors, pct = match.groups()
        rate = Decimal(pct.replace(",", "."))
        if not 0 <= int(errors) <= int(samples) or not int(samples) or rate > 100:
            return
        self.last = time.monotonic()
        self.progress.update(intervals=self.progress["intervals"] + 1, error_pct=str(rate),
                             last_interval_seconds=int(self.last - self.launch))
        self.consecutive = self.consecutive + 1 if rate >= self.rules["error_pct"] else 0
        if self.consecutive >= self.rules["consecutive"]:
            self.reason = "errors"
