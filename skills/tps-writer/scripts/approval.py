"""Private local reuse state shared by every reference to one explicit authorization."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path


def digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf8")
    return hashlib.sha256(canonical).hexdigest()


def approval_scope(manifest):
    """Fields covered by the scope hash in an existing preflight record."""
    return {k: v for k, v in manifest.items() if k not in ("scope_sha256", "authorized", "errors")}


def resend_risk(record, targets):
    """A previous read-only approval cannot settle a missing or timed-out result."""
    labels = {t["id"] for t in targets}
    return (
        any(t["method"] not in ("GET", "HEAD", "OPTIONS") for t in targets)
        or record.get("exit_code") != 0
        or record.get("bindings_verified") is False
        or not record["accounts_unchanged"]
        or bool(record["duplicate"] or record["unexpected"] or record["binding_errors"])
        or any(target in labels for target, _ in record["missing"])
        or any(
            s["target"] in labels and (s["timeout_state"] or s["responseCode"] == "NO_HTTP")
            for s in record["samples"]
        )
    )


@dataclass
class Approval:
    directory: Path
    scope: str
    revision: int
    targets: dict

    @property
    def current(self):
        return self.directory / f"{self.revision:06d}.json"

    def snapshot(self):
        data = dict(scope=self.scope, revision=self.revision, targets=self.targets)
        return dict(data, checksum=digest(data))

    @classmethod
    def create(cls, out, scope):
        directory = out / ".private/approval-history"
        directory.mkdir(parents=True)
        approval = cls(directory, scope, 0, {})
        approval.save(approval.snapshot())
        return approval

    def associate(self, out):
        private = out / ".private"
        private.mkdir(exist_ok=True)
        with (private / "approval.json").open("x", encoding="utf8") as stream:
            json.dump({"directory": str(self.directory), "scope": self.scope}, stream)

    @classmethod
    def load(cls, source, scope):
        link = json.loads((source / ".private/approval.json").read_bytes())
        directory = Path(link["directory"])
        if (
            link["scope"] != scope
            or not directory.is_absolute()
            or directory.name != "approval-history"
            or directory.parent.name != ".private"
            or json.loads((directory.parent / "approval.json").read_bytes()) != link
        ):
            raise ValueError
        # One initial state plus exactly one outcome per reservation, including failed preparations.
        revision = len(list(directory.glob("*.started")))
        if len(list(directory.glob("*.json"))) != revision + 1:
            raise ValueError
        approval = cls(directory, scope, revision, {})
        state = json.loads(approval.current.read_bytes())
        approval.targets = state["targets"]
        if state != approval.snapshot():
            raise ValueError
        return approval

    def reserve(self):
        # Concurrent readers can have the same snapshot. Claim it before any login or launch.
        self.revision += 1
        self.current.with_suffix(".started").touch(exist_ok=False)

    def finish(self, record, targets, evidence=None):
        from diagnostics import symptom

        for item in targets:
            label = item["id"]
            prior = self.targets.get(label, {})
            last = symptom(record, label)
            self.targets[label] = dict(
                last=last,
                repeat=bool(last and last == prior.get("last")),
                risk=resend_risk(record, [item]),
                seen=prior.get("seen", []) + ([evidence] if evidence else []),
            )
        self.save(self.snapshot())

    def incomplete(self):
        # No business results can make a failed preparation safe to repeat.
        self.save(dict(scope=self.scope, revision=self.revision, incomplete=True))

    def save(self, outcome):
        with self.current.open("x", encoding="utf8") as stream:
            json.dump(outcome, stream)
