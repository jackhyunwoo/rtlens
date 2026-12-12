"""Self-contained HTML report: one file you can attach to a ticket or a judge's
browser without a server, a CDN, or JavaScript.

Charts are inline SVG generated from the same numbers as the JSON output, so the
report and the CI gate can never disagree.
"""

from __future__ import annotations

import html
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .buildfile import Buildfile, Finding
from .pidin import PidinSnapshot
from .policy import Violation
from .trace import TaskStats, TraceReport

_CSS = """
:root{--ink:#14181d;--muted:#5b6572;--line:#dfe4ea;--bg:#f6f7f9;--card:#fff;
--ok:#1f7a4d;--warn:#b06a00;--bad:#b3311f;--accent:#0b5fff;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
header{background:#11161c;color:#fff;padding:28px 36px 24px}
header h1{margin:0 0 4px;font-size:26px;letter-spacing:-.02em}
header p{margin:0;color:#a9b4c2;font-size:13px}
main{max-width:1120px;margin:0 auto;padding:28px 20px 60px}
h2{font-size:19px;margin:34px 0 12px;letter-spacing:-.01em}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:12px;margin-top:22px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.card .k{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
.card .v{font-size:24px;font-weight:650;margin-top:2px}
.card .s{font-size:12px;color:var(--muted)}
.card.bad .v{color:var(--bad)} .card.warn .v{color:var(--warn)} .card.ok .v{color:var(--ok)}
.banner{border-radius:10px;padding:16px 18px;margin-top:18px;border:1px solid var(--line);
background:#fff;display:flex;gap:14px;align-items:flex-start}
.banner .tag{font-weight:700;letter-spacing:.04em;font-size:13px;padding:3px 10px;border-radius:999px;color:#fff}
.banner.pass .tag{background:var(--ok)} .banner.fail .tag{background:var(--bad)}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);
border-radius:10px;overflow:hidden;font-size:13.5px}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{background:#f0f2f5;font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}
tr:last-child td{border-bottom:0}
td.num{text-align:right;font-variant-numeric:tabular-nums}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px}
.sev{display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:700;color:#fff}
.sev.error{background:var(--bad)} .sev.warning{background:var(--warn)} .sev.info{background:#51606f}
.hint{color:var(--muted);font-size:12.5px}
.panel{background:#fff;border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-top:12px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:860px){.grid2{grid-template-columns:1fr}}
footer{color:var(--muted);font-size:12px;margin-top:40px;border-top:1px solid var(--line);padding-top:14px}
.empty{color:var(--muted);font-style:italic}
.diag{background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden;margin-top:12px}
.diag td{font-size:13px}
.diag .code{font-weight:700;white-space:nowrap}
.diag .step{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.06em;
color:var(--muted);margin-bottom:2px}
"""


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _fmt_us(value_ns: float) -> str:
    us = value_ns / 1000.0
    if us >= 1000:
        return f"{us / 1000:.2f} ms"
    if us >= 10:
        return f"{us:.0f} µs"
    return f"{us:.1f} µs"


def _svg_histogram(task: TaskStats, width: int = 500, height: int = 170) -> str:
    values = [c.dispatch_ns / 1000.0 for c in task.cycles]
    if not values:
        return '<p class="empty">no cycles</p>'
    bins = min(22, max(6, int(math.sqrt(len(values)) * 2)))
    lo, hi = min(values), max(values)
    span = hi - lo or 1.0
    counts = [0] * bins
    for value in values:
        index = min(bins - 1, int((value - lo) / span * bins))
        counts[index] += 1
    peak = max(counts)
    pad_l, pad_b, pad_t = 40, 28, 12
    plot_w = width - pad_l - 12
    plot_h = height - pad_b - pad_t
    bar_w = plot_w / bins
    parts = [f'<svg viewBox="0 0 {width} {height}" style="width:100%;height:auto" role="img" aria-label="dispatch latency histogram">']
    for tick in (0, peak // 2 or 1, peak):
        y = pad_t + plot_h - (tick / peak * plot_h if peak else 0)
        parts.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - 12}" y2="{y:.1f}" stroke="#e6eaef"/>'
            f'<text x="{pad_l - 6}" y="{y + 4:.1f}" font-size="10" fill="#7b8592" '
            f'text-anchor="end">{tick}</text>'
        )
    for i, count in enumerate(counts):
        h = count / peak * plot_h if peak else 0
        x = pad_l + i * bar_w
        fill = "#0b5fff" if count else "#eef1f5"
        parts.append(
            f'<rect x="{x + 1:.1f}" y="{pad_t + plot_h - h:.1f}" width="{max(bar_w - 2, 1):.1f}" '
            f'height="{h:.1f}" fill="{fill}" rx="2"/>'
        )
    parts.append(
        f'<text x="{pad_l}" y="{height - 8}" font-size="10" fill="#7b8592">{lo:.0f} µs</text>'
        f'<text x="{width - 12}" y="{height - 8}" font-size="10" fill="#7b8592" '
        f'text-anchor="end">{hi:.0f} µs</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def _svg_timeline(report: TraceReport, width: int = 1080, lane_h: int = 38) -> str:
    tasks = [t for t in report.tasks.values() if t.cycles]
    if not tasks:
        return '<p class="empty">no task cycles in this trace</p>'
    start = min(c.wake for t in tasks for c in t.cycles)
    end = max(c.end for t in tasks for c in t.cycles)
    span = max(1, end - start)
    pad_l = 120
    top = 26
    height = top + lane_h * len(tasks) + 30
    plot_w = width - pad_l - 20
    parts = [f'<svg viewBox="0 0 {width} {height}" style="width:100%;height:auto" role="img" aria-label="scheduling timeline">']
    parts.append(
        f'<text x="{pad_l}" y="14" font-size="10" fill="#7b8592">0 s</text>'
        f'<text x="{width - 20}" y="14" font-size="10" fill="#7b8592" text-anchor="end">'
        f"{span / 1e9:.2f} s</text>"
    )
    for row, task in enumerate(tasks):
        y = top + row * lane_h
        parts.append(
            f'<text x="{pad_l - 10}" y="{y + 18}" font-size="12" fill="#14181d" '
            f'text-anchor="end">{_esc(task.name)}</text>'
            f'<line x1="{pad_l}" y1="{y + 24}" x2="{width - 20}" y2="{y + 24}" stroke="#e6eaef"/>'
        )
        for cycle in task.cycles:
            x = pad_l + (cycle.wake - start) / span * plot_w
            w = max(1.4, (cycle.end - cycle.wake) / span * plot_w)
            if cycle.miss:
                fill = "#b3311f"
            elif cycle.deadline_us and cycle.response_ns > 0.5 * cycle.deadline_us * 1000:
                fill = "#c98a1e"
            else:
                fill = "#2f7a55"
            parts.append(
                f'<rect x="{x:.1f}" y="{y + 10}" width="{w:.1f}" height="14" rx="2" fill="{fill}">'
                f"<title>{_esc(task.name)} seq {cycle.seq}: dispatch "
                f"{cycle.dispatch_ns / 1000:.0f} µs, response {cycle.response_ns / 1000:.0f} µs"
                f"</title></rect>"
            )
    legend_y = height - 8
    parts.append(
        f'<rect x="{pad_l}" y="{legend_y - 8}" width="10" height="10" fill="#2f7a55"/>'
        f'<text x="{pad_l + 16}" y="{legend_y}" font-size="10" fill="#5b6572">within budget</text>'
        f'<rect x="{pad_l + 130}" y="{legend_y - 8}" width="10" height="10" fill="#c98a1e"/>'
        f'<text x="{pad_l + 146}" y="{legend_y}" font-size="10" fill="#5b6572">>50% of deadline</text>'
        f'<rect x="{pad_l + 290}" y="{legend_y - 8}" width="10" height="10" fill="#b3311f"/>'
        f'<text x="{pad_l + 306}" y="{legend_y}" font-size="10" fill="#5b6572">deadline missed</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def _findings_table(findings: Sequence[Finding]) -> str:
    if not findings:
        return '<p class="empty">No findings. The inputs are clean.</p>'
    rows = []
    for finding in sorted(
        findings, key=lambda f: ({"error": 0, "warning": 1, "info": 2}.get(f.severity, 9), f.code)
    ):
        where = f"line {finding.line}" if finding.line else "—"
        rows.append(
            "<tr>"
            f'<td><span class="sev {_esc(finding.severity)}">{_esc(finding.severity)}</span></td>'
            f"<td><code>{_esc(finding.code)}</code></td>"
            f"<td>{_esc(finding.message)}"
            + (f'<div class="hint">{_esc(finding.hint)}</div>' if finding.hint else "")
            + f"</td><td>{_esc(where)}</td></tr>"
        )
    return (
        '<table><thead><tr><th>Severity</th><th>Code</th><th>Finding</th><th>Where</th>'
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
    )


def _diagnosis_section(findings: Sequence[Finding]) -> str:
    """One row per diagnostic code: Detected -> Candidate Cause -> Investigate First."""
    seen = set()
    rows: List[str] = []
    for finding in findings:
        diagnosis = finding.diagnosis
        if not diagnosis or finding.code in seen:
            continue
        seen.add(finding.code)
        rows.append(
            "<tr>"
            f'<td class="code"><code>{_esc(finding.code)}</code>'
            f'<div class="hint">{_esc(finding.message)}</div></td>'
            f'<td><span class="step">Detected</span>{_esc(diagnosis["detected"])}</td>'
            f'<td><span class="step">Candidate cause</span>'
            f'{_esc(diagnosis["candidate_cause"])}</td>'
            f'<td><span class="step">Investigate first</span>'
            f'{_esc(diagnosis["investigate_first"])}</td>'
            "</tr>"
        )
    if not rows:
        return ""
    return (
        "<h2>Diagnosis — Detected \u2192 Candidate Cause \u2192 Investigate First</h2>"
        '<div class="diag"><table><thead><tr><th>Finding</th><th>Detected</th>'
        "<th>Candidate cause</th><th>Investigate first</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _task_table(report: TraceReport) -> str:
    if not report.tasks:
        return '<p class="empty">No periodic task records (kind=task) in this trace.</p>'
    rows = []
    for task in report.tasks.values():
        d, r = task.dispatch, task.response
        rows.append(
            "<tr>"
            f"<td>{_esc(task.name)}</td>"
            f'<td class="num">{len(task.cycles)}</td>'
            f'<td class="num">{d.p50 / 1000:.0f} / {d.p99 / 1000:.0f} / {d.maximum / 1000:.0f}</td>'
            f'<td class="num">{r.p99 / 1000:.0f}</td>'
            f'<td class="num">{d.stdev / 1000:.0f}</td>'
            f'<td class="num">{task.misses} ({task.miss_rate * 100:.1f}%)</td>'
            f'<td class="num">{task.utilization * 100:.0f}%</td>'
            "</tr>"
        )
    return (
        "<table><thead><tr><th>Task</th><th>Cycles</th>"
        "<th>Dispatch p50/p99/max (µs)</th><th>Response p99 (µs)</th><th>Jitter σ (µs)</th>"
        "<th>Deadline misses</th><th>CPU</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def _ipc_table(report: TraceReport) -> str:
    if not report.channels:
        return '<p class="empty">No IPC records (kind=ipc) in this trace.</p>'
    rows = []
    for channel in report.channels:
        rows.append(
            "<tr>"
            f"<td><code>{_esc(channel.channel)}</code></td>"
            f"<td>{_esc(channel.client)} → {_esc(channel.server)}</td>"
            f'<td class="num">{channel.count}</td>'
            f'<td class="num">{channel.rtt.p50 / 1000:.0f} / {channel.rtt.p99 / 1000:.0f} / '
            f"{channel.rtt.maximum / 1000:.0f}</td>"
            f'<td class="num">{channel.queue.p99 / 1000:.0f}</td>'
            f'<td class="num">{channel.worst_bytes}</td>'
            "</tr>"
        )
    return (
        "<table><thead><tr><th>Channel</th><th>Client → server</th><th>Messages</th>"
        "<th>RTT p50/p99/max (µs)</th><th>Queue p99 (µs)</th><th>Max bytes</th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
    )


def _mutex_table(report: TraceReport) -> str:
    if not report.mutex_events:
        return '<p class="empty">No mutex contention records (kind=mutex) in this trace.</p>'
    rows = []
    for event in report.mutex_events:
        state = "inversion" if event.inversion else "ok"
        rows.append(
            "<tr>"
            f"<td><code>{_esc(event.mutex)}</code></td>"
            f"<td>{_esc(event.owner)} ({event.owner_prio})</td>"
            f"<td>{_esc(event.waiter)} ({event.waiter_prio})</td>"
            f'<td class="num">{event.wait_ns / 1000:.0f}</td>'
            f'<td class="num">{event.held_ns / 1000:.0f}</td>'
            f"<td>{'yes' if event.boost else 'no'} / {state}</td>"
            "</tr>"
        )
    return (
        "<table><thead><tr><th>Mutex</th><th>Owner (prio)</th><th>Waiter (prio)</th>"
        "<th>Wait µs</th><th>Held µs</th><th>Inheritance</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def _pidin_section(pidin: PidinSnapshot) -> str:
    summary = pidin.summary()
    by_state = summary["by_state"]
    state_text = ", ".join(f"{k}: {v}" for k, v in sorted(by_state.items(), key=lambda kv: -kv[1])[:6])
    realtime = [
        t for t in pidin.threads if t.policy in ("FIFO", "RR")
    ]
    realtime.sort(key=lambda t: (-t.prio, t.pid))
    rows = "".join(
        f"<tr><td>{_esc(t.name)}</td><td><code>{t.key}</code></td>"
        f'<td class="num">{t.prio}</td><td>{_esc(t.policy)}</td><td>{_esc(t.state)}</td>'
        f"<td><code>{_esc(t.blocked[:60])}</code></td></tr>"
        for t in realtime[:25]
    )
    table = (
        "<table><thead><tr><th>Thread</th><th>pid:tid</th><th>Prio</th><th>Policy</th>"
        "<th>State</th><th>Blocked on</th></tr></thead><tbody>" + rows + "</tbody></table>"
        if realtime
        else '<p class="empty">No FIFO/RR threads in this snapshot.</p>'
    )
    return (
        f'<p class="hint">{summary["processes"]} processes, {summary["threads"]} threads, '
        f'{summary["realtime_threads"]} real-time threads. States: {_esc(state_text)}.</p>'
        + table
    )


def _violations_section(violations: Optional[Sequence[Violation]]) -> str:
    if violations is None:
        return ""
    if not violations:
        return (
            '<div class="banner pass"><span class="tag">PASS</span><div>'
            "<strong>All real-time budgets are met.</strong><br>"
            '<span class="hint">Policy: rtspec.yml. Safe to merge.</span></div></div>'
        )
    rows = "".join(
        f"<tr><td><code>{_esc(v.rule)}</code></td><td>{_esc(v.message)}</td>"
        f'<td class="num">{v.actual:g}</td><td class="num">{v.limit:g}</td></tr>'
        for v in violations
    )
    return (
        f'<div class="banner fail"><span class="tag">FAIL</span><div>'
        f"<strong>{len(violations)} budget violation(s).</strong><br>"
        '<span class="hint">The gate exits 1; the build should not ship this image.</span>'
        "</div></div>"
        "<table style=\"margin-top:12px\"><thead><tr><th>Rule</th><th>Detail</th>"
        "<th>Actual</th><th>Limit</th></tr></thead><tbody>" + rows + "</tbody></table>"
    )


def render_html(
    report: TraceReport,
    pidin: Optional[PidinSnapshot] = None,
    buildfile: Optional[Buildfile] = None,
    violations: Optional[Sequence[Violation]] = None,
    sources: Optional[Sequence[Tuple[str, str]]] = None,
    generated: Optional[datetime] = None,
) -> str:
    generated = generated or datetime.now(timezone.utc)
    all_findings: List[Finding] = list(report.findings)
    if pidin:
        all_findings.extend(pidin.findings)
    if buildfile:
        all_findings.extend(buildfile.findings)

    errors = sum(1 for f in all_findings if f.severity == "error")
    warnings = sum(1 for f in all_findings if f.severity == "warning")
    worst_dispatch = max(
        (t.dispatch.p99 for t in report.tasks.values()), default=0.0
    )
    total_cycles = sum(len(t.cycles) for t in report.tasks.values())

    cards = [
        ("Tasks", str(len(report.tasks)), f"{total_cycles} cycles", ""),
        (
            "Deadline misses",
            str(report.deadline_misses),
            "0 is the only acceptable number for hard real time",
            "bad" if report.deadline_misses else "ok",
        ),
        (
            "Worst p99 dispatch",
            _fmt_us(worst_dispatch),
            "wake → first instruction",
            "warn" if worst_dispatch > 500_000 else "ok",
        ),
        (
            "Priority inversions",
            str(len(report.inversions)),
            "unbounded waits behind a lower priority owner",
            "bad" if report.inversions else "ok",
        ),
        (
            "Findings",
            str(errors + warnings),
            f"{errors} errors · {warnings} warnings",
            "bad" if errors else ("warn" if warnings else "ok"),
        ),
    ]
    card_html = "".join(
        f'<div class="card {cls}"><div class="k">{_esc(k)}</div><div class="v">{_esc(v)}</div>'
        f'<div class="s">{_esc(s)}</div></div>'
        for k, v, s, cls in cards
    )

    histogram_cards = "".join(
        f'<div class="panel"><strong>{_esc(task.name)}</strong>'
        f'<div class="hint">dispatch latency, {len(task.cycles)} cycles</div>'
        f"{_svg_histogram(task)}</div>"
        for task in list(report.tasks.values())[:4]
    )

    hist_empty = '<p class="empty">no tasks</p>'
    source_rows = "".join(
        f"<tr><td><code>{_esc(name)}</code></td><td><code>{_esc(digest)}</code></td></tr>"
        for name, digest in (sources or [])
    )

    parts = [
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>rtlens report — {_esc(generated.strftime('%Y-%m-%d %H:%M UTC'))}</title>",
        f"<style>{_CSS}</style></head><body>",
        "<header><h1>rtlens — QNX 8.0 real-time report</h1>",
        f"<p>Generated {_esc(generated.strftime('%Y-%m-%d %H:%M UTC'))} · "
        f"{report.records} probe records · window {report.window_ns / 1e9:.2f} s</p></header><main>",
        f'<div class="cards">{card_html}</div>',
        _violations_section(violations),
        "<h2>Findings</h2>",
        _findings_table(all_findings),
        _diagnosis_section(all_findings),
        "<h2>Scheduling timeline</h2>",
        '<div class="panel">' + _svg_timeline(report) + "</div>",
        "<h2>Dispatch latency distribution</h2>",
        f'<div class="grid2">{histogram_cards or hist_empty}</div>',
        "<h2>Periodic tasks</h2>",
        _task_table(report),
        "<h2>IPC (MsgSend / MsgReceive / MsgReply)</h2>",
        _ipc_table(report),
        "<h2>Mutex contention</h2>",
        _mutex_table(report),
    ]
    if pidin:
        parts += ["<h2>Process snapshot (pidin)</h2>", _pidin_section(pidin)]
    if buildfile:
        parts += [
            "<h2>Buildfile</h2>",
            f'<p class="hint"><code>{_esc(buildfile.path)}</code> · '
            f"{len(buildfile.entries)} entries · {len(buildfile.errors())} errors</p>",
        ]
    parts += [
        "<footer>rtlens 1.0 · QNX 8.0 host tooling · inputs are hashed below so a report "
        "can be tied to the exact build artefact."
        + (f"<br><br><table><thead><tr><th>Input</th><th>SHA-256</th></tr></thead><tbody>{source_rows}</tbody></table>" if source_rows else "")
        + "</footer></main></body></html>",
    ]
    return "".join(parts)


def write_report(path: str, content: str) -> str:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return str(target)
