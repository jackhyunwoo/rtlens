"""Real-time trace analysis for QNX 8.0 probe output.

The input is line oriented and deliberately simple to produce from C::

    RTRACE v1 kind=task task=motor seq=41 period_us=10000 deadline_us=8000 \
        wake=120000000000 start=120000004000 end=120000006500 prio=21

Timestamps are nanoseconds from ``ClockTime()`` on the target, so the analysis is
independent of how ``slog2info`` formats its own date column.  Lines may be
prefixed by anything (a serial console, ``slog2info -f -t``, ``dmesg``); the
parser locates the first ``RTRACE`` token in each line.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .buildfile import Finding

_NS = 1_000_000_000
_MARKER = re.compile(r"RTRACE\s+v1\s+(.*)$")
_KV = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(\S+)")


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = max(0.0, min(1.0, pct)) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(ordered[low])
    return float(ordered[low] + (ordered[high] - ordered[low]) * (rank - low))


@dataclass
class Stats:
    count: int
    minimum: float
    mean: float
    p50: float
    p95: float
    p99: float
    maximum: float
    stdev: float

    @classmethod
    def of(cls, values: Sequence[float]) -> "Stats":
        if not values:
            return cls(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        mean = sum(values) / len(values)
        var = sum((v - mean) ** 2 for v in values) / len(values)
        return cls(
            count=len(values),
            minimum=float(min(values)),
            mean=mean,
            p50=_percentile(values, 0.50),
            p95=_percentile(values, 0.95),
            p99=_percentile(values, 0.99),
            maximum=float(max(values)),
            stdev=math.sqrt(var),
        )

    def to_dict(self) -> Dict[str, object]:
        return {
            "count": self.count,
            "min_us": round(self.minimum / 1000, 3),
            "mean_us": round(self.mean / 1000, 3),
            "p50_us": round(self.p50 / 1000, 3),
            "p95_us": round(self.p95 / 1000, 3),
            "p99_us": round(self.p99 / 1000, 3),
            "max_us": round(self.maximum / 1000, 3),
            "stdev_us": round(self.stdev / 1000, 3),
        }


@dataclass
class Cycle:
    task: str
    seq: int
    prio: int
    period_us: float
    deadline_us: float
    wake: int
    start: int
    end: int

    @property
    def dispatch_ns(self) -> int:
        return self.start - self.wake

    @property
    def response_ns(self) -> int:
        return self.end - self.wake

    @property
    def miss(self) -> bool:
        return self.deadline_us > 0 and self.response_ns > self.deadline_us * 1000


@dataclass
class TaskStats:
    name: str
    cycles: List[Cycle]
    dispatch: Stats
    response: Stats
    misses: int
    miss_rate: float
    utilization: float
    period_drift_pct: float
    dropped: int

    def to_dict(self) -> Dict[str, object]:
        first = self.cycles[0] if self.cycles else None
        return {
            "task": self.name,
            "cycles": len(self.cycles),
            "period_us": first.period_us if first else 0,
            "deadline_us": first.deadline_us if first else 0,
            "priority": first.prio if first else 0,
            "dispatch": self.dispatch.to_dict(),
            "response": self.response.to_dict(),
            "misses": self.misses,
            "miss_rate": round(self.miss_rate, 6),
            "utilization": round(self.utilization, 4),
            "period_drift_pct": round(self.period_drift_pct, 3),
            "dropped_records": self.dropped,
        }


@dataclass
class IpcChannel:
    channel: str
    client: str
    server: str
    count: int
    rtt: Stats
    queue: Stats
    worst_bytes: int

    def to_dict(self) -> Dict[str, object]:
        return {
            "channel": self.channel,
            "client": self.client,
            "server": self.server,
            "messages": self.count,
            "rtt": self.rtt.to_dict(),
            "queue": self.queue.to_dict(),
            "max_bytes": self.worst_bytes,
        }


@dataclass
class MutexEvent:
    mutex: str
    owner: str
    waiter: str
    owner_prio: int
    waiter_prio: int
    held_ns: int
    wait_ns: int
    boost: bool

    @property
    def inversion(self) -> bool:
        return self.waiter_prio > self.owner_prio and not self.boost

    def to_dict(self) -> Dict[str, object]:
        return {
            "mutex": self.mutex,
            "owner": self.owner,
            "waiter": self.waiter,
            "owner_priority": self.owner_prio,
            "waiter_priority": self.waiter_prio,
            "held_us": round(self.held_ns / 1000, 3),
            "wait_us": round(self.wait_ns / 1000, 3),
            "priority_inheritance": self.boost,
            "inversion": self.inversion,
        }


@dataclass
class TraceReport:
    tasks: Dict[str, TaskStats] = field(default_factory=dict)
    channels: List[IpcChannel] = field(default_factory=list)
    mutex_events: List[MutexEvent] = field(default_factory=list)
    irq: Dict[int, Stats] = field(default_factory=dict)
    marks: Dict[str, int] = field(default_factory=dict)
    window_ns: int = 0
    records: int = 0
    findings: List[Finding] = field(default_factory=list)

    @property
    def deadline_misses(self) -> int:
        return sum(t.misses for t in self.tasks.values())

    @property
    def inversions(self) -> List[MutexEvent]:
        return [m for m in self.mutex_events if m.inversion]

    def to_dict(self) -> Dict[str, object]:
        return {
            "records": self.records,
            "window_s": round(self.window_ns / _NS, 6),
            "tasks": {name: t.to_dict() for name, t in self.tasks.items()},
            "ipc": [c.to_dict() for c in self.channels],
            "mutex": [m.to_dict() for m in self.mutex_events],
            "irq": {
                str(irq): {
                    "count": s.count,
                    "mean_us": round(s.mean / 1000, 3),
                    "p99_us": round(s.p99 / 1000, 3),
                    "max_us": round(s.maximum / 1000, 3),
                }
                for irq, s in self.irq.items()
            },
            "marks": self.marks,
            "deadline_misses": self.deadline_misses,
            "priority_inversions": len(self.inversions),
            "findings": [f.to_dict() for f in self.findings],
        }


def _int(value: Optional[str], default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        try:
            return int(float(value))
        except ValueError:
            return default


def _float(value: Optional[str], default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _split_name_prio(value: str) -> Tuple[str, int]:
    """Parse ``control:21`` into ("control", 21)."""
    if ":" in value:
        name, _, prio = value.rpartition(":")
        if prio.lstrip("-").isdigit():
            return name, int(prio)
    return value, 0


def parse_trace(text: str) -> Dict[str, List[Dict[str, str]]]:
    """Return probe records grouped by ``kind``."""
    grouped: Dict[str, List[Dict[str, str]]] = {}
    for line in text.splitlines():
        marker = _MARKER.search(line)
        if not marker:
            continue
        fields = dict(_KV.findall(marker.group(1)))
        kind = fields.pop("kind", "")
        if not kind:
            continue
        grouped.setdefault(kind, []).append(fields)
    return grouped


def _task_stats(name: str, cycles: List[Cycle]) -> TaskStats:
    cycles.sort(key=lambda c: c.seq)
    dispatch = Stats.of([c.dispatch_ns for c in cycles])
    response = Stats.of([c.response_ns for c in cycles])
    misses = sum(1 for c in cycles if c.miss)
    span = cycles[-1].wake - cycles[0].wake if len(cycles) > 1 else 0
    busy = sum(max(0, c.end - c.start) for c in cycles)
    drift = 0.0
    if len(cycles) > 2 and cycles[0].period_us > 0:
        gaps = [cycles[i].wake - cycles[i - 1].wake for i in range(1, len(cycles))]
        ideal = cycles[0].period_us * 1000
        err = max(abs(g - ideal) for g in gaps) / ideal * 100 if ideal else 0.0
        drift = err
    dropped = 0
    if len(cycles) > 1:
        seqs = [c.seq for c in cycles]
        dropped = max(0, (max(seqs) - min(seqs) + 1) - len(set(seqs)))
    return TaskStats(
        name=name,
        cycles=cycles,
        dispatch=dispatch,
        response=response,
        misses=misses,
        miss_rate=(misses / len(cycles)) if cycles else 0.0,
        utilization=(busy / span) if span else 0.0,
        period_drift_pct=drift,
        dropped=dropped,
    )


def analyze_trace(text: str) -> TraceReport:
    grouped = parse_trace(text)
    report = TraceReport(records=sum(len(v) for v in grouped.values()))

    cycles_by_task: Dict[str, List[Cycle]] = {}
    for fields in grouped.get("task", []):
        cycle = Cycle(
            task=fields.get("task", "unnamed"),
            seq=_int(fields.get("seq")),
            prio=_int(fields.get("prio")),
            period_us=_float(fields.get("period_us")),
            deadline_us=_float(fields.get("deadline_us")),
            wake=_int(fields.get("wake")),
            start=_int(fields.get("start")),
            end=_int(fields.get("end")),
        )
        cycles_by_task.setdefault(cycle.task, []).append(cycle)

    all_times: List[int] = []
    for name, cycles in cycles_by_task.items():
        report.tasks[name] = _task_stats(name, cycles)
        all_times.extend([c.wake for c in cycles] + [c.end for c in cycles])

    channels: Dict[Tuple[str, str, str], List[Tuple[int, int, int, int]]] = {}
    for fields in grouped.get("ipc", []):
        key = (fields.get("ch", "?"), fields.get("client", "?"), fields.get("server", "?"))
        sample = (
            _int(fields.get("send")),
            _int(fields.get("recv")),
            _int(fields.get("reply")),
            _int(fields.get("bytes")),
        )
        channels.setdefault(key, []).append(sample)
        all_times.extend(filter(None, [sample[0], sample[2]]))

    for (channel, client, server), samples in channels.items():
        rtts = [max(0, reply - send) for send, _, reply, _ in samples if reply]
        queues = [max(0, recv - send) for send, recv, _, _ in samples if recv]
        report.channels.append(
            IpcChannel(
                channel=channel,
                client=client,
                server=server,
                count=len(samples),
                rtt=Stats.of(rtts),
                queue=Stats.of(queues),
                worst_bytes=max((b for *_, b in samples), default=0),
            )
        )

    for fields in grouped.get("mutex", []):
        owner, owner_prio = _split_name_prio(fields.get("owner", "?"))
        waiter, waiter_prio = _split_name_prio(fields.get("waiter", "?"))
        report.mutex_events.append(
            MutexEvent(
                mutex=fields.get("id", "?"),
                owner=owner,
                waiter=waiter,
                owner_prio=owner_prio,
                waiter_prio=waiter_prio,
                held_ns=_int(fields.get("held_ns")),
                wait_ns=_int(fields.get("wait_ns")),
                boost=fields.get("boost", "0") in ("1", "true", "yes"),
            )
        )

    irq_values: Dict[int, List[float]] = {}
    for fields in grouped.get("irq", []):
        irq_values.setdefault(_int(fields.get("irq")), []).append(_float(fields.get("handler_ns")))
        all_times.extend(filter(None, [_int(fields.get("entry"))]))
    report.irq = {irq: Stats.of(values) for irq, values in irq_values.items()}

    for fields in grouped.get("mark", []):
        report.marks[fields.get("label", "mark")] = _int(fields.get("ts"))
        all_times.extend(filter(None, [_int(fields.get("ts"))]))

    if all_times:
        report.window_ns = max(all_times) - min(all_times)

    report.findings = _analyze_findings(report)
    return report


def _mid_priority_tasks(report: TraceReport, owner_prio: int, waiter_prio: int) -> List[TaskStats]:
    """Tasks that sit between an owner and a waiter can stretch a mutex wait."""
    return [
        task
        for task in report.tasks.values()
        if task.cycles and owner_prio < task.cycles[0].prio < waiter_prio
    ]


def _analyze_findings(report: TraceReport) -> List[Finding]:
    findings: List[Finding] = []

    for task in report.tasks.values():
        if task.misses:
            worst = max(task.cycles, key=lambda c: c.response_ns)
            blocking = [
                event
                for event in report.mutex_events
                if event.inversion and event.waiter == task.name
            ]
            detected = (
                f"{task.name}: {task.misses}/{len(task.cycles)} cycles missed the "
                f"{worst.deadline_us:g} \u00b5s deadline (worst seq {worst.seq}, response "
                f"{worst.response_ns / 1000:,.0f} \u00b5s); dispatch p99 "
                f"{task.dispatch.p99 / 1000:,.0f} \u00b5s vs p50 "
                f"{task.dispatch.p50 / 1000:,.0f} \u00b5s (max "
                f"{task.dispatch.maximum / 1000:,.0f} \u00b5s)"
            )
            if blocking:
                mutex = sorted({event.mutex for event in blocking})[0]
                candidate_cause = (
                    f"Tail latency is tied to blocking on mutex {mutex} (priority "
                    f"inversion), not steady CPU overload: p50 stays at "
                    f"{task.dispatch.p50 / 1000:,.0f} \u00b5s while p99 reaches "
                    f"{task.dispatch.p99 / 1000:,.0f} \u00b5s and only "
                    f"{task.misses} of {len(task.cycles)} cycles are late"
                )
                investigate_first = (
                    f"Compare the {mutex} wait records with a known-good trace "
                    "(samples/rtprobe-healthy.log: 0 misses, p99 dispatch 112 \u00b5s) and "
                    "re-run rtlens gate with PTHREAD_PRIO_INHERIT enabled"
                )
            else:
                candidate_cause = (
                    f"Tail latency dominates: p99 {task.dispatch.p99 / 1000:,.0f} \u00b5s "
                    f"against p50 {task.dispatch.p50 / 1000:,.0f} \u00b5s with only "
                    f"{task.misses}/{len(task.cycles)} cycles late points to a blocking "
                    "wait or a long non-preemptible section rather than CPU overload"
                )
                investigate_first = (
                    "Look at the slowest cycles in the timeline panel (worst seq "
                    f"{worst.seq}), then check mutex and IPC records in the same window "
                    "for the blocking wait that pushed them past the deadline"
                )
            findings.append(
                Finding(
                    "QNX-RT101",
                    "error",
                    0,
                    f"{task.name}: {task.misses}/{len(task.cycles)} cycles missed the "
                    f"{worst.deadline_us:g} us deadline (worst seq {worst.seq}, "
                    f"{worst.response_ns / 1000:.0f} us)",
                    "Compare dispatch latency with the deadline to separate scheduler "
                    "delay from too much work inside the cycle.",
                    detected=detected,
                    candidate_cause=candidate_cause,
                    investigate_first=investigate_first,
                )
            )
        if task.dispatch.p99 > 1_000_000:
            findings.append(
                Finding(
                    "QNX-RT102",
                    "warning",
                    0,
                    f"{task.name}: p99 dispatch latency {task.dispatch.p99 / 1000:.1f} us",
                    "Above 1 ms suggests a lower-priority ISR, a long non-preemptible "
                    "section, or CPU contention; inspect the timeline panel.",
                )
            )
        if task.period_drift_pct > 2.0:
            findings.append(
                Finding(
                    "QNX-RT103",
                    "warning",
                    0,
                    f"{task.name}: wake period drifts up to {task.period_drift_pct:.1f}% "
                    "from the requested period",
                    "TimerCreate pulse delivery should be periodic; drift points to "
                    "timer coalescing or a saturated CPU.",
                )
            )
        if task.dropped:
            findings.append(
                Finding(
                    "QNX-RT104",
                    "warning",
                    0,
                    f"{task.name}: {task.dropped} probe records missing from the sequence",
                    "The probe likely dropped messages (slog2 buffer wrapped). Increase "
                    "the rtprobe buffer size or shorten the run.",
                )
            )

    for event in report.mutex_events:
        if event.inversion:
            between = _mid_priority_tasks(report, event.owner_prio, event.waiter_prio)
            preemptors = ", ".join(
                f"{task.name} (prio {task.cycles[0].prio})" for task in between
            )
            preempt_text = (
                f"; {preemptors} could preempt the owner" if preemptors else ""
            )
            findings.append(
                Finding(
                    "QNX-RT105",
                    "error",
                    0,
                    f"priority inversion on {event.mutex}: {event.waiter} "
                    f"(prio {event.waiter_prio}) waited {event.wait_ns / 1000:.0f} us for "
                    f"{event.owner} (prio {event.owner_prio}) without inheritance",
                    "Initialise the mutex with PTHREAD_PRIO_INHERIT or raise the owner "
                    "priority; unbounded inversion is the classic cause of missed "
                    "deadlines.",
                    detected=(
                        f"{event.waiter} (prio {event.waiter_prio}) waited "
                        f"{event.wait_ns / 1000:,.0f} \u00b5s on mutex {event.mutex} held by "
                        f"{event.owner} (prio {event.owner_prio}, held "
                        f"{event.held_ns / 1000:,.0f} \u00b5s) with inheritance off"
                        f"{preempt_text}"
                    ),
                    candidate_cause=(
                        f"Mutex {event.mutex} is created without PTHREAD_PRIO_INHERIT, so "
                        "a medium-priority thread can preempt the low-priority owner and "
                        "stretch a short critical section into milliseconds"
                    ),
                    investigate_first=(
                        "Check pthread_mutexattr_setprotocol(&attr, "
                        "PTHREAD_PRIO_INHERIT) where "
                        f"{event.owner} initialises mutex {event.mutex}; then re-run "
                        "rtlens gate and confirm the inversion is gone"
                    ),
                )
            )

    for channel in report.channels:
        if channel.count >= 5 and channel.rtt.p50 > 0 and channel.rtt.p99 > 5 * channel.rtt.p50:
            findings.append(
                Finding(
                    "QNX-RT106",
                    "warning",
                    0,
                    f"channel {channel.channel}: IPC p99 {channel.rtt.p99 / 1000:.0f} us is "
                    f"{channel.rtt.p99 / max(channel.rtt.p50, 1):.1f}x the median",
                    "A long tail usually means the server thread runs below the client "
                    "priority, so each MsgSend waits for a reschedule.",
                )
            )
        if channel.queue.p99 > 500_000:
            findings.append(
                Finding(
                    "QNX-RT107",
                    "info",
                    0,
                    f"channel {channel.channel}: requests queue {channel.queue.p99 / 1000:.0f} us "
                    "before the server calls MsgReceive",
                    "If the client has a deadline, raise the server priority or add a "
                    "second server thread.",
                )
            )

    for irq, stats in report.irq.items():
        if stats.maximum > 50_000:
            findings.append(
                Finding(
                    "QNX-RT108",
                    "warning",
                    0,
                    f"IRQ {irq}: handler ran {stats.maximum / 1000:.1f} us (max)",
                    "Keep handlers short: attach an event with InterruptAttachEvent and "
                    "do the work in a thread at a controlled priority.",
                )
            )
    return findings
