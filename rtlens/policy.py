"""CI gate: turn a trace report into a pass/fail decision against a policy file.

The point of ``rtlens`` is not a one-off chart.  A real-time budget belongs in the
build pipeline next to the unit tests, so a regression in dispatch latency or a
new priority inversion fails the merge instead of shipping.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import yaml

from .buildfile import Finding
from .pidin import PidinSnapshot
from .trace import TraceReport

DEFAULT_POLICY: Dict[str, object] = {
    "version": 1,
    "max_dispatch_p99_us": 1000,
    "max_dispatch_us": 2000,
    "max_jitter_us": 250,
    "max_deadline_miss_rate": 0.0,
    "max_task_utilization": 0.85,
    "max_ipc_p99_us": 2000,
    "max_irq_us": 50,
    "forbid_priority_inversion": True,
    "forbid_buildfile_errors": True,
    "tasks": {},
}


@dataclass
class Violation:
    rule: str
    actual: float
    limit: float
    message: str
    hint: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "rule": self.rule,
            "actual": round(self.actual, 3),
            "limit": round(self.limit, 3),
            "message": self.message,
            "hint": self.hint,
        }


def load_policy(path: Optional[str]) -> Dict[str, object]:
    policy = dict(DEFAULT_POLICY)
    if not path:
        return policy
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("policy file must contain a mapping")
    if data.get("version", 1) != 1:
        raise ValueError("unsupported policy version")
    policy.update({k: v for k, v in data.items() if k != "version"})
    return policy


def evaluate(
    report: Optional[TraceReport] = None,
    policy: Optional[Dict[str, object]] = None,
    buildfile_findings: Optional[Sequence[Finding]] = None,
    pidin: Optional[PidinSnapshot] = None,
) -> List[Violation]:
    policy = policy or dict(DEFAULT_POLICY)
    violations: List[Violation] = []

    if report is not None:
        overrides = policy.get("tasks") or {}
        for task in report.tasks.values():
            task_policy = {**policy, **(overrides.get(task.name, {}) if isinstance(overrides, dict) else {})}
            p99 = task.dispatch.p99 / 1000
            limit = float(task_policy.get("max_dispatch_p99_us", 0) or 0)
            if limit and p99 > limit:
                violations.append(
                    Violation(
                        "max_dispatch_p99_us",
                        p99,
                        limit,
                        f"{task.name}: p99 dispatch latency {p99:.0f} us exceeds {limit:g} us",
                        "Check the timeline for the cycles with the worst dispatch; look "
                        "for a lower-priority ISR or a long mutex hold.",
                    )
                )
            worst = task.dispatch.maximum / 1000
            limit_max = float(task_policy.get("max_dispatch_us", 0) or 0)
            if limit_max and worst > limit_max:
                violations.append(
                    Violation(
                        "max_dispatch_us",
                        worst,
                        limit_max,
                        f"{task.name}: worst dispatch latency {worst:.0f} us exceeds "
                        f"{limit_max:g} us",
                        "One-off spikes are often a cold cache or a debug print; confirm "
                        "it is not periodic before relaxing the budget.",
                    )
                )
            jitter = task.dispatch.stdev / 1000
            limit_j = float(task_policy.get("max_jitter_us", 0) or 0)
            if limit_j and jitter > limit_j:
                violations.append(
                    Violation(
                        "max_jitter_us",
                        jitter,
                        limit_j,
                        f"{task.name}: dispatch jitter (stdev) {jitter:.0f} us exceeds "
                        f"{limit_j:g} us",
                        "Jitter, not the mean, is what breaks control loops; pin the "
                        "thread to a core or raise its priority.",
                    )
                )
            limit_miss = float(task_policy.get("max_deadline_miss_rate", 0) or 0)
            if task.miss_rate > limit_miss:
                violations.append(
                    Violation(
                        "max_deadline_miss_rate",
                        task.miss_rate * 100,
                        limit_miss * 100,
                        f"{task.name}: deadline miss rate {task.miss_rate * 100:.2f}% "
                        f"exceeds {limit_miss * 100:.2f}%",
                        "Reduce work in the cycle or move non-critical work to a lower "
                        "priority thread.",
                    )
                )
            limit_u = float(task_policy.get("max_task_utilization", 1.0) or 1.0)
            if task.utilization > limit_u:
                violations.append(
                    Violation(
                        "max_task_utilization",
                        task.utilization * 100,
                        limit_u * 100,
                        f"{task.name}: CPU utilisation {task.utilization * 100:.0f}% exceeds "
                        f"{limit_u * 100:.0f}%",
                        "Leave headroom for the next feature; a task above 85% has no "
                        "room for a longer worst case.",
                    )
                )

        if policy.get("forbid_priority_inversion", True):
            inversions = report.inversions
            if inversions:
                worst = max(inversions, key=lambda e: e.wait_ns)
                violations.append(
                    Violation(
                        "forbid_priority_inversion",
                        len(inversions),
                        0,
                        f"{len(inversions)} priority inversion(s); worst blocked "
                        f"{worst.waiter} for {worst.wait_ns / 1000:.0f} us behind "
                        f"{worst.owner}",
                        "Use PTHREAD_PRIO_INHERIT mutexes, or keep the shared critical "
                        "section shorter than the waiter's deadline.",
                    )
                )

        limit_ipc = float(policy.get("max_ipc_p99_us", 0) or 0)
        if limit_ipc:
            for channel in report.channels:
                p99 = channel.rtt.p99 / 1000
                if p99 > limit_ipc:
                    violations.append(
                        Violation(
                            "max_ipc_p99_us",
                            p99,
                            limit_ipc,
                            f"channel {channel.channel}: IPC p99 {p99:.0f} us exceeds "
                            f"{limit_ipc:g} us",
                            "Raise the server priority or batch requests; MsgSend is "
                            "only as fast as the server's next MsgReceive.",
                        )
                    )

        limit_irq = float(policy.get("max_irq_us", 0) or 0)
        if limit_irq:
            for irq, stats in report.irq.items():
                worst = stats.maximum / 1000
                if worst > limit_irq:
                    violations.append(
                        Violation(
                            "max_irq_us",
                            worst,
                            limit_irq,
                            f"IRQ {irq}: handler took {worst:.1f} us (limit {limit_irq:g})",
                            "Move work out of the handler with InterruptAttachEvent.",
                        )
                    )

    if buildfile_findings and policy.get("forbid_buildfile_errors", True):
        errors = [f for f in buildfile_findings if f.severity == "error"]
        if errors:
            violations.append(
                Violation(
                    "forbid_buildfile_errors",
                    len(errors),
                    0,
                    f"{len(errors)} buildfile error(s); first: {errors[0].message} "
                    f"(line {errors[0].line})",
                    "Fix buildfile errors before running the image; mkifs may produce an "
                    "image that does not boot.",
                )
            )

    if pidin is not None:
        mutex_waiters = pidin.mutex_waiters()
        if policy.get("forbid_priority_inversion", True) and len(mutex_waiters) >= 2:
            violations.append(
                Violation(
                    "pidin_mutex_contention",
                    len(mutex_waiters),
                    1,
                    f"{len(mutex_waiters)} threads are blocked on mutexes in this snapshot",
                    "Capture 'pidin -v' to identify the owners; concurrent waiters often "
                    "mean an over-wide critical section.",
                )
            )

    return violations
