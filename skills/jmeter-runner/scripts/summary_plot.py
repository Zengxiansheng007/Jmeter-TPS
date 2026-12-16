"""Inline SVG. Coordinates use native decimal values. Labels use dashboard precision."""

from decimal import Decimal, ROUND_CEILING


_METRICS = {
    "tps": ("总 TPS", ""),
    "p95_ms": ("P95 响应时间", " ms"),
    "error_pct": ("错误率", "%"),
}
_LEFT, _RIGHT, _BASE, _HEIGHT = 58, 337, 126, 114


def _ticks(high):
    if not high:
        return [Decimal(0)]
    unit = Decimal(10) ** (high / 4).adjusted()
    step = next(f * unit for f in (1, 2, Decimal("2.5"), 5, 10) if 4 * f * unit >= high)
    count = int((high / step).to_integral_value(rounding=ROUND_CEILING))
    return [i * step for i in range(count + 1)]


def _tick_text(value):
    if not value:
        return "0"
    fixed = format(value.normalize(), "f")
    return fixed if len(fixed) <= 7 else f"{value.normalize():E}"


def _x_labels(xs):
    """Keep both endpoints. Crowded labels remain available via keyboard and pointer."""
    labels = []
    last = max(xs)
    edge = 0
    for n, x in xs.items():
        half = 3.8 * len(str(n)) + 4
        if n not in (min(xs), last) and (x - half < edge or x + half > xs[last] - 3.8 * len(str(last)) - 4):
            continue
        labels.append(f'<text x="{x:.3f}" y="147">{n}</text>')
        edge = x + half
    return "".join(labels)


def _point(stage, metric, x, y, unit):
    repeat = stage["phase"] == "repeat"
    phase = "复验" if repeat else "首次"
    title = f'<title>{stage["threads"]} 并发 · {phase} · 原值 {stage[metric]}{unit}</title>'
    if repeat:
        # An open diamond still reveals the first reading at identical coordinates.
        return f'<path class="repeat" d="M{x:.3f},{y:.3f} m0,-8 8,8 -8,8 -8,-8 Z">{title}</path>'
    return f'<circle class="first" cx="{x:.3f}" cy="{y:.3f}" r="4.2">{title}</circle>'


def _readout(n, records, metric, unit):
    parts = [f"{n} 并发"]
    for record in records:
        label = "复验" if record["phase"] == "repeat" else "首次"
        parts.append(f'{label} {record["display"][metric]}{unit}')
    return "　".join(parts)


def _probes(xs, values, metric, unit, winner):
    # Adjacent columns share a boundary. Tab steps through all distinct loads,
    # even when two loads are less than a pixel apart on a wide scale.
    readings = {n: _readout(n, records, metric, unit) for n, records in values.items()}
    focus = readings.get(winner, readings[max(xs)])

    def caption(text):
        return f'<rect y="176" width="360" height="28" rx="5"/><text x="180" y="195">{text}</text>'

    parts = [f'<g class="readout">{caption(focus)}</g>']
    coords = list(xs.values())
    low = _LEFT - 10
    for i, (n, x) in enumerate(xs.items()):
        high = (_RIGHT + 10) if i + 1 == len(coords) else (x + coords[i + 1]) / 2
        label = readings[n]
        parts.append(f"""<g class="probe" tabindex="0" role="img" aria-label="{label}">
<rect x="{low:.3f}" width="{high-low:.3f}" height="156" fill="transparent"/>
<g class="readout"><line x1="{x:.3f}" x2="{x:.3f}" y1="8" y2="{_BASE}"/>{caption(label)}</g></g>""")
        low = high
    return "".join(parts)


def _plot(metric, values, limit, winner):
    title, unit = _METRICS[metric]
    high = max(limit or 0, *(s[metric] for group in values.values() for s in group))
    ticks = _ticks(high)
    top = ticks[-1] or 1

    def y(value):
        return _BASE - _HEIGHT * value / top

    a, b = min(values), max(values)
    right = min(_RIGHT, 355 - 4 * len(str(b)))
    xs = {n: (_LEFT + right) / 2 if a == b else _LEFT + (right - _LEFT) * (n - a) / (b - a)
          for n in values}
    axes = "".join(
        f'<line x1="{_LEFT}" x2="{_RIGHT}" y1="{y(t):.3f}" y2="{y(t):.3f}"/>'
        f'<text text-anchor="end" x="{_LEFT - 12}" y="{y(t) + 4:.3f}">{_tick_text(t)}</text>'
        for t in ticks
    )
    threshold = ""
    if limit is not None:
        threshold = (f'<line class="limit" x1="{_LEFT}" x2="{_RIGHT}" '
                     f'y1="{y(limit):.3f}" y2="{y(limit):.3f}" aria-label="上限 {limit}{unit}"/>')
    dots, line = [], []
    for n, records in values.items():
        for record in records:
            x, height = xs[n], y(record[metric])
            dots.append(_point(record, metric, x, height, unit))
            if record["phase"] != "repeat":
                line.append(f"{x:.3f},{height:.3f}")
    return f"""<svg viewBox="0 0 360 205" role="group" aria-label="{title}随并发数的变化">
<g class="axes">{axes}{_x_labels(xs)}<text x="180" y="165">并发数</text></g>
{threshold}<polyline points="{' '.join(line)}"/>{''.join(dots)}
{_probes(xs, values, metric, unit, winner)}
</svg>"""


def charts(target):
    values = {}
    for stage in target["stages"]:
        if stage["phase"] != "trial" and stage["status"] in ("compliant", "over"):
            values.setdefault(stage["threads"], []).append(stage)
    values = dict(sorted(values.items()))
    figures = []
    for key, (name, unit) in _METRICS.items():
        limit = target["thresholds"].get(key)
        caption = name + (" (ms)" if key == "p95_ms" else "")
        if limit is not None:
            caption += f'<span>上限 {limit}{unit}</span>'
        plot = _plot(key, values, limit, target.get("winner")) if values else "<p>暂无有效正式档</p>"
        figures.append(f'<figure><figcaption>{caption}</figcaption>{plot}</figure>')
    return f'<div class="charts">{"".join(figures)}</div>'


def _interval(start, end):
    return str(start) if start == end else f"{start}–{end}"


def _trend(points, ceiling):
    if len(points) < 2:
        return "首次测量不足两档，不足以判断趋势或拐点。"
    first, last = points[0], points[-1]
    previous = None
    for before, after in zip(points, points[1:]):
        a, b = before["tps"], after["tps"]
        change = "增长" if a < b else "回落" if a > b else "持平"
        if previous and change != previous:
            pivot = "达到局部峰值" if previous == "增长" and change == "回落" else "为"
            return (f'首次总 TPS 在 {before["threads"]} 并发时{pivot} {before["display"]["tps"]}，'
                    f'到 {after["threads"]} 并发时{change}（{after["display"]["tps"]}）。')
        previous = change
    start, end = first["threads"], last["threads"]
    result = f"首次总 TPS 在 {start}–{end} 并发的实测点间{previous}。"
    if end == ceiling and last["status"] == "compliant" and previous == "增长":
        result += "尚未探明性能上限。"
    return result


def _guidance(points, target):
    winner = target.get("winner")
    if not winner:
        return "尚无通过复验的档位，证据不足以推荐并发区间。"
    tested_again = {s["threads"] for s in target["stages"] if s["phase"] == "repeat"}
    lower = [s for s in points if s["threads"] < winner]
    if lower and lower[-1]["status"] == "compliant" and lower[-1]["threads"] not in tested_again:
        start = lower[-1]["threads"]
        return f"建议在 {start}–{winner} 并发内进一步验证。仅 {winner} 并发通过复验。"
    return f"建议以 {winner} 并发为参考。相邻档位未经复验确认，不能据此推定连续合规区间。"


def analysis(target):
    """Describe observed first readings, without interpolating capacity across gaps."""
    formal = [s for s in target["stages"] if s["phase"] != "trial"]
    if not formal:
        return ""
    points = sorted((s for s in formal if s["phase"] != "repeat" and s["status"] in ("compliant", "over")),
                    key=lambda s: s["threads"])
    tiers = target["tiers"]
    attempted = sorted({s["threads"] for s in formal})
    bounds = tiers or attempted
    edges = [bounds[0] - 1, *attempted, bounds[-1] + 1]
    gaps = [_interval(a + 1, b - 1) for a, b in zip(edges, edges[1:]) if b - a > 1]
    scope = "计划范围" if tiers else "已测范围"
    missing = "、".join(gaps) if gaps else "无"
    lowest, highest = bounds[0], bounds[-1]
    return f"""<div class="analysis">
<p><strong>实测趋势</strong>{_trend(points, highest if tiers else None)}</p>
<p><strong>并发建议</strong>{_guidance(points, target)}</p>
<p><strong>覆盖范围</strong>{scope} {_interval(lowest, highest)} 并发，未测档位 {missing}。</p>
</div>"""
