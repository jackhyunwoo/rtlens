"""``pidin`` snapshot parsing and scheduling sanity checks.

Judges (and users) can produce the input for this module with one command on a
live QNX 8.0 target::

    pidin > pidin.txt

Every row is ``pid tid name prio STATE Blocked``.  The priority column carries a
scheduling-policy suffix on QNX (``f`` FIFO, ``r`` round-robin, ``o`` other,
blank = default), which is why a generic ``ps`` parser cannot read it.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .buildfile import Finding

_THREAD_ROW = re.compile(
    r"^\s*(\d+)\s+(\d+)\s+(.+?)\s+(\d{1,3})([froO ]?)\s+([A-Z_]{3,16})\s*(.*?)\s*$"
)
_INFO_ROW = re.compile(r"^(CPU|Release|FreeMem|Boot|Processes|Threads)\s*:\s*(.+)$")

POLICIES = {"f": "FIFO", "r": "RR", "o": "OTHER", "O": "OTHER", " ": "DEFAULT", "": "DEFAULT"}

STATES = {
    "READY",
    "RUNNING",
    "RECEIVING",
    "SEND",
    "REPLY",
    "MUTEX",
    "CONDVAR",
    "NANOSLEEP",
    "JOIN",
    "WAITPAGE",
    "WAITTHREAD",
    "WAITCTX",
    "SEM",
    "SIGWAITINFO",
    "SIGSUSPEND",
    "STOPPED",
    "DEAD",
    "BARRIER",
    "RWLOCK_READ",
    "RWLOCK_WRITE",
    "INTR",
    "MQ_SEND",
    "MQ_RECEIVE",
}


@dataclass
class Thread:
    pid: int
    tid: int
    name: str
    prio: int
    policy: str
    state: str
    blocked: str
    line: int

    @property
    def key(self) -> str:
        return f"{self.pid}:{self.tid}"

    def to_dict(self) -> Dict[str, object]:
        return {
            "pid": self.pid,
            "tid": self.tid,
            "name": self.name,
            "priority": self.prio,
            "policy": self.policy,
            "state": self.state,
            "blocked": self.blocked,
        }


@dataclass
class PidinSnapshot:
    threads: List[Thread] = field(default_factory=list)
    info: Dict[str, str] = field(default_factory=dict)
    findings: List[Finding] = field(default_factory=list)

    @property
    def processes(self) -> int:
        return len({t.pid for t in self.threads})

    def by_state(self) -> Dict[str, int]:
        return dict(Counter(t.state for t in self.threads))

    def by_policy(self) -> Dict[str, int]:
        return dict(Counter(t.policy for t in self.threads))

    def mutex_waiters(self) -> List[Thread]:
        return [t for t in self.threads if t.state == "MUTEX"]

    def summary(self) -> Dict[str, object]:
        realtime = [t for t in self.threads if t.policy in ("FIFO", "RR")]
        return {
            "processes": self.processes,
            "threads": len(self.threads),
            "by_state": self.by_state(),
            "by_policy": self.by_policy(),
            "realtime_threads": len(realtime),
            "max_priority": max((t.prio for t in self.threads), default=0),
            "mutex_waiters": len(self.mutex_waiters()),
            "info": self.info,
        }

    def to_dict(self) -> Dict[str, object]:
        return {
            "summary": self.summary(),
            "threads": [t.to_dict() for t in self.threads],
            "findings": [f.to_dict() for f in self.findings],
        }


def parse_pidin(text: str) -> PidinSnapshot:
    snap = PidinSnapshot()
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if not line.strip():
            continue
        info = _INFO_ROW.match(line.strip())
        if info:
            snap.info[info.group(1)] = info.group(2).strip()
            continue
        if line.lstrip().lower().startswith(("pid ", "pid\t")):
            continue  # header
        match = _THREAD_ROW.match(line)
        if not match:
            continue
        pid, tid, name, prio, suffix, state, blocked = match.groups()
        state = state.upper()
        if state not in STATES:
            continue
        snap.threads.append(
            Thread(
                pid=int(pid),
                tid=int(tid),
                name=name.strip(),
                prio=int(prio),
                policy=POLICIES.get(suffix, "DEFAULT"),
                state=state,
                blocked=blocked.strip(),
                line=line_no,
            )
        )

    if not snap.threads:
        snap.findings.append(
            Finding(
                "QNX-PI000",
                "error",
                0,
                "no pidin thread rows found",
                "Pass the output of 'pidin' or 'pidin -F \"%a %b %n %p %J %B\"'.",
            )
        )
        return snap

    snap.findings.extend(_lint(snap))
    return snap


def _lint(snap: PidinSnapshot) -> List[Finding]:
    findings: List[Finding] = []

    kernel_idle = lambda t: t.prio == 0 and ("procnto" in t.name or "idle" in t.name)
    zero_prio = [
        t for t in snap.threads if t.prio == 0 and "idle" not in t.name and not kernel_idle(t)
    ]
    for thread in zero_prio:
        findings.append(
            Finding(
                "QNX-PI101",
                "info",
                thread.line,
                f"{thread.name} ({thread.key}) runs at priority 0",
                "Priority 0 is the idle priority; a real-time thread there only runs "
                "when nothing else is runnable.",
            )
        )

    high = [t for t in snap.threads if t.prio > 63]
    for thread in high[:5]:
        findings.append(
            Finding(
                "QNX-PI102",
                "info",
                thread.line,
                f"{thread.name} ({thread.key}) uses priority {thread.prio} (>63)",
                "Priorities above 63 need PROCMGR_AID_PRIORITY; confirm the process "
                "has the ability or pthread_setschedparam will fail with EPERM.",
            )
        )

    shared = Counter(
        (t.pid, t.prio)
        for t in snap.threads
        if t.policy == "FIFO" and t.state in ("READY", "RUNNING") and not kernel_idle(t)
    )
    for (pid, prio), count in shared.items():
        if count > 1:
            sample = next(t for t in snap.threads if t.pid == pid and t.prio == prio)
            findings.append(
                Finding(
                    "QNX-PI103",
                    "warning",
                    sample.line,
                    f"{count} FIFO threads in pid {pid} share priority {prio}",
                    "Equal-priority FIFO threads run to completion in arrival order; "
                    "use SCHED_RR or distinct priorities when they must share a CPU.",
                )
            )

    for thread in snap.mutex_waiters()[:10]:
        findings.append(
            Finding(
                "QNX-PI104",
                "info",
                thread.line,
                f"{thread.name} ({thread.key}, prio {thread.prio}) is blocked on a mutex",
                "Re-run 'pidin -v' to see the owner pid-tid, then check whether the "
                "owner runs lower than the waiter (priority inversion).",
            )
        )

    if snap.processes and snap.threads:
        running = sum(1 for t in snap.threads if t.state == "RUNNING")
        cpus = _cpu_count(snap.info.get("CPU", ""))
        if cpus and running > cpus:
            findings.append(
                Finding(
                    "QNX-PI105",
                    "warning",
                    0,
                    f"{running} threads report RUNNING with {cpus} CPU(s)",
                    "pidin samples processes one at a time, so this can be a harmless "
                    "artifact; if it persists across snapshots, check for a spinning "
                    "high-priority thread.",
                )
            )
    return findings


def _cpu_count(cpu_field: str) -> Optional[int]:
    match = re.search(r"(\d+)\s*CPU", cpu_field, re.IGNORECASE)
    if match:
        return int(match.group(1))
    return None
