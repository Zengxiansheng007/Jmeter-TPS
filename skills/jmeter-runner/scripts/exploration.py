"""Choose one formal JMeter stage from the approved plan and one target's history."""

from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext
from itertools import pairwise


def _reading(stage):
    """Preserve native precision. Incomplete readings never count as zero."""
    if stage.get("status") in ("compliant", "over"):
        try:
            number = Decimal(str(stage.get("tps")))
            if number.is_finite() and number >= 0:
                return number
        except (InvalidOperation, ValueError):
            pass
    return None


def _coverage(tiers, measurements):
    seen = sorted(s["threads"] for s in measurements)
    gaps = []
    for a, b in pairwise([tiers[0] - 1, *seen, tiers[-1] + 1]):
        if b - a > 1:
            gaps.append(str(a + 1) if b - a == 2 else f"{a + 1}–{b - 1}")
    measured = sorted(s["threads"] for s in measurements if s["tps"] is not None)
    return f"有效实测并发 {'、'.join(map(str, measured)) or '无'}。未测区间 {'、'.join(gaps) or '无'}。"


def _probe(tiers, first, notes):
    # If a peak probe exceeds the limits, never explore above it again.
    over = [s["threads"] for s in first if s["status"] == "over"]
    if over:
        high = min(over)
        low = max(s["threads"] for s in first if s["threads"] < high)
        if high - low == 1:
            notes.append(f"{low} 与 {high} 之间已无可测整数。")
            return None
        mid = (low + high) // 2
        return f"{low} 合规，{high} 超标，取中点 {mid} 细测。", "fine", mid

    coarse = [(s["tps"], s["threads"]) for s in first if s["phase"] == "coarse"]
    if len(coarse) < len(tiers):
        threads = tiers[len(coarse)]
        return f"按批准阶梯粗测 {threads} 并发。", "coarse", threads
    if len(coarse) >= 2 and coarse[-1][0] > coarse[-2][0]:
        notes.append("达到批准上限时 TPS 仍在增长，尚未探明性能上限。")
    _, peak = max(coarse)
    i = tiers.index(peak)
    if 0 < i < len(tiers) - 1:
        seen = {s["threads"] for s in first}
        for neighbor in (tiers[i - 1], tiers[i + 1]):
            mid = (peak + neighbor) // 2
            if mid not in seen:
                return f"粗测峰值在 {peak} 并发，补测与 {neighbor} 之间的 {mid} 并发。", "fine", mid


def _reproduced(first, later):
    with localcontext() as ctx:
        ctx.prec = len(first.as_tuple().digits) + 1  # exact multiplication by a single digit
        return later >= first * Decimal("0.9")


def next_step(plan, history):
    """Decide from one batch only. The scheduler gates trials and caps time and batch costs."""
    tiers, limits = plan["tiers"], plan["limits"]
    formal = [dict(s, tps=_reading(s)) for s in history if s["phase"] != "trial"]
    counts = Counter(s["phase"] for s in formal)
    first = [s for s in formal if s["phase"] != "repeat"]
    repeats = [s for s in formal if s["phase"] == "repeat"]
    notes = [
        f"本接口正式执行 {len(formal)}/{limits['target_runs']} 次。粗测 {counts['coarse']}/{limits['coarse']}，"
        f"细测 {counts['fine']}/{limits['fine']}，复验 {counts['repeat']}/{limits['repeat']}。"
    ]

    def decision(reason, phase="done", threads=None, *, status="running", winner=None):
        return {"phase": phase, "threads": threads, "reason": reason,
                "status": status, "winner": winner, "notes": notes}

    def interrupted(s):
        if s["status"] == "stopped":
            return decision(f"{s['threads']} 并发运行中止，停止该接口后续测试。", status="stopped")
        if s["tps"] is None:
            why = "测量无效" if s["status"] == "invalid" else "不可判定"
            return decision(f"{s['threads']} 并发{why}，暂停该接口。", status="paused")

    if (any(type(s.get("threads")) is not int or not tiers[0] <= s["threads"] <= tiers[-1] for s in formal)
            or formal != first + repeats or len(formal) > limits["target_runs"]
            or any(counts[k] > limits[k] for k in ("coarse", "fine", "repeat"))):
        return decision("执行档位或次数与批准计划不符，暂停核对。", status="paused")

    notes.insert(0, _coverage(tiers, first))
    # Replay each observed probe against its predecessor before trusting the ranking.
    proposal = _probe(tiers, [], [])
    for i, s in enumerate(first):
        if problem := interrupted(s):
            return problem
        if not proposal or proposal[1:] != (s["phase"], s["threads"]):
            return decision("探索档位与批准阶梯或选档规则不符，暂停核对。", status="paused")
        if i == 0 and s["status"] == "over":
            return decision("最低档普通超标，本次未找到合规档。", status="no_candidate")
        proposal = _probe(tiers, first[:i+1], notes if i == len(first) - 1 else [])

    if proposal:
        reason, phase, threads = proposal
        if counts[phase] >= limits[phase]:
            notes.append({"coarse": "粗测", "fine": "细测"}[phase] + "额度已用完。")
        elif len(first) + 1 >= limits["target_runs"]:
            notes.append("为复验预留一次正式执行额度，结束探索。")
        elif not repeats and limits["repeat"] > 0:
            return decision(reason, phase, threads)

    # Rank original TPS only. Higher concurrency breaks exact ties.
    candidates = sorted(((s["tps"], s["threads"]) for s in first if s["status"] == "compliant"),
                        reverse=True)
    for i, repeat in enumerate(repeats):
        if problem := interrupted(repeat):
            return problem
        if i >= len(candidates) or repeat["threads"] != candidates[i][1]:
            return decision("复验档位与候选顺序不一致，暂停核对。", status="paused")
        tps, threads = candidates[i]
        later = repeat["tps"]
        prefix = "递补" if i else ""
        pair = f"{prefix}{threads} 并发首次 {tps} TPS，复验 {later} TPS。"
        if repeat["status"] == "compliant" and _reproduced(tps, later):
            return decision(pair + "两次均合规且复验达到首次的 90%，通过。", status="passed", winner=threads)
        why = "普通超标" if repeat["status"] == "over" else "未达到首次的 90%"
        notes.append(f"{pair}{why}，复验未通过。")
    candidates = candidates[len(repeats):]
    if repeats and not candidates:
        return decision("所有合规候选均已尝试，复验未通过。", status="failed")
    if not candidates:
        return decision("额度不足以安排首档和复验。", status="unverified")
    if len(repeats) >= limits["repeat"] or len(formal) >= limits["target_runs"]:
        pending = "、".join(str(n) for _, n in candidates)
        return decision(f"执行或复验额度已用完，{pending} 并发尚未复验。", status="unverified")

    tps, threads = candidates[0]
    tied = len(candidates) > 1 and candidates[1][0] == tps
    why = "首次总 TPS 并列，优先高并发" if tied else "按首次总 TPS 排名"
    action = "递补复验" if repeats else "复验"
    return decision(f"{why}，{action} {threads} 并发（{tps} TPS）。", "repeat", threads)
