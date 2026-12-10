#!/usr/bin/env python3
"""Generate deterministic RTRACE sample logs used by the tests and the demo.

The numbers mimic an aarch64le QNX 8.0 target at 1 GHz-class timings: a 10 ms
control loop with an 8 ms deadline, a 50 ms telemetry task, one MsgSend channel
and one IRQ.  The "bad" trace adds the failure modes rtlens exists to find.
"""

from __future__ import annotations

import random
from pathlib import Path

BASE = 1_200_000_000_000  # ns, arbitrary monotonic origin


def _task_lines(rng, name, prio, period_us, deadline_us, cycles, dispatch_fn, work_us_fn):
    lines = []
    wake = BASE
    for seq in range(1, cycles + 1):
        dispatch = dispatch_fn(rng, seq)
        work = work_us_fn(rng, seq)
        start = wake + dispatch
        end = start + work
        lines.append(
            f"RTRACE v1 kind=task task={name} seq={seq} prio={prio} "
            f"period_us={period_us} deadline_us={deadline_us} "
            f"wake={wake} start={start} end={end}"
        )
        wake += period_us * 1000
    return lines, wake


def healthy(path: Path) -> None:
    rng = random.Random(7)
    lines = []
    control, end = _task_lines(
        rng,
        "control",
        21,
        10_000,
        8_000,
        300,
        lambda r, s: int(r.gauss(70, 18) * 1000),
        lambda r, s: int(r.gauss(260, 45) * 1000),
    )
    lines += control
    telemetry, _ = _task_lines(
        rng,
        "telemetry",
        12,
        50_000,
        40_000,
        60,
        lambda r, s: int(r.gauss(420, 120) * 1000),
        lambda r, s: int(r.gauss(2_100, 350) * 1000),
    )
    lines += telemetry
    lines.append(f"RTRACE v1 kind=mark label=run_start ts={BASE}")
    lines.append(f"RTRACE v1 kind=mark label=run_stop ts={end}")

    for i in range(300):
        send = BASE + i * 10_000_000 + rng.randint(0, 4_000_000)
        queue = int(abs(rng.gauss(40, 18)) * 1000)
        service = int(abs(rng.gauss(320, 70)) * 1000)
        recv = send + queue
        reply = recv + service
        lines.append(
            f"RTRACE v1 kind=ipc ch=0x7f001200 client=4121:2 server=4122:1 "
            f"send={send} recv={recv} reply={reply} bytes={64 + (i % 4) * 32} rcvid={i}"
        )

    for i in range(120):
        entry = BASE + i * 25_000_000 + rng.randint(0, 2_000_000)
        lines.append(
            f"RTRACE v1 kind=irq irq=56 entry={entry} handler_ns={int(abs(rng.gauss(9, 2)) * 1000)}"
        )

    lines.append(
        f"RTRACE v1 kind=mutex id=0x4012ab00 owner=logger:10 waiter=control:21 "
        f"ts={BASE + 900_000_000} wait_ns={int(abs(rng.gauss(60, 15)) * 1000)} "
        f"held_ns={int(abs(rng.gauss(120, 20)) * 1000)} boost=1"
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def unhealthy(path: Path) -> None:
    rng = random.Random(11)
    lines = []
    spikes = {37, 38, 39, 141, 142, 242, 243, 244}
    control, end = _task_lines(
        rng,
        "control",
        21,
        10_000,
        5_000,
        300,
        lambda r, s: int((r.gauss(90, 25) + (2_400 if s in spikes else 0)) * 1000),
        lambda r, s: int((r.gauss(300, 60) + (2_700 if s in spikes else 0)) * 1000),
    )
    lines += control
    telemetry, _ = _task_lines(
        rng,
        "telemetry",
        12,
        50_000,
        40_000,
        60,
        lambda r, s: int((r.gauss(500, 160) + (1_800 if s % 13 == 0 else 0)) * 1000),
        lambda r, s: int(r.gauss(2_300, 380) * 1000),
    )
    lines += telemetry
    lines.append(f"RTRACE v1 kind=mark label=run_start ts={BASE}")
    lines.append(f"RTRACE v1 kind=mark label=run_stop ts={end}")

    for i in range(300):
        if i in (60, 61, 62, 63, 64, 200, 201):
            continue  # simulate dropped probe records
        send = BASE + i * 10_000_000 + rng.randint(0, 5_000_000)
        queue = int(abs(rng.gauss(60, 30)) * 1000)
        service = int(abs(rng.gauss(380, 90)) * 1000)
        if i % 47 == 0:
            service += 3_400_000
        recv = send + queue
        reply = recv + service
        lines.append(
            f"RTRACE v1 kind=ipc ch=0x7f001200 client=4121:2 server=4122:1 "
            f"send={send} recv={recv} reply={reply} bytes={64 + (i % 4) * 32} rcvid={i}"
        )

    for i in range(120):
        entry = BASE + i * 25_000_000 + rng.randint(0, 2_000_000)
        handler = int(abs(rng.gauss(11, 2)) * 1000)
        if i % 29 == 0:
            handler = 92_000
        lines.append(f"RTRACE v1 kind=irq irq=56 entry={entry} handler_ns={handler}")

    for ts, wait_us in ((BASE + 350_000_000, 3_200), (BASE + 1_450_000_000, 2_600)):
        lines.append(
            f"RTRACE v1 kind=mutex id=0x4012ab00 owner=logger:10 waiter=control:21 "
            f"ts={ts} wait_ns={wait_us * 1000} held_ns={3_050_000} boost=0"
        )

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    healthy(here / "rtprobe-healthy.log")
    unhealthy(here / "rtprobe-bad.log")
    print("wrote rtprobe-healthy.log and rtprobe-bad.log")
