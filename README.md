# rtlens

**Host-side real-time diagnostics for QNX 8.0.** Lint the image recipe, read a live
process snapshot, analyse a scheduling trace, and fail CI when a real-time budget
regresses — all from Linux, macOS or Windows, without a target on your desk.

```
              buildfile ──► rtlens buildfile ──► errors before you boot
QNX 8.0 target ── pidin ──► rtlens pidin     ──► scheduling snapshot
     rtprobe  ── RTRACE ──► rtlens trace     ──► latency / IPC / inversion
                                     └──────► rtlens gate ──► pass or fail
```

The name is the job: a lens on real time.

---

## The problem

**Problem**: QNX teams have `mkifs`, `pidin`, `slog2info`, and `tracelogger`, yet
none of them fail a pull request when a real-time deadline silently slips from
92 µs to 2.5 ms. Engineers still boot the target, eyeball `pidin`, and export
traces to a desktop IDE by hand.

**Solution**: `rtlens` turns a QNX 8.0 build recipe, a `pidin` snapshot, and an
`RTRACE` log into a single CI pass/fail gate (`exit 1`, with the exact offending
cycle and mutex address) plus a zero-JS offline HTML diagnostic report you can open
in any browser.

QNX gives you the tools to *build* a real-time system (`mkifs`, `qcc`, QEMU) and to
*look* at one (`pidin`, `slog2info`, `tracelogger`). What it does not give you is a
way to answer the question a team actually argues about before a release:

> “Is this build still meeting its deadlines, and if not, which line of code changed
> that?”

Answering it today means reading a boot failure by hand, eyeballing `pidin` output,
and exporting traces into a desktop IDE that only runs on one OS. None of that fits
in a pull request. `rtlens` puts the whole loop — build recipe, runtime snapshot,
probe trace, budget decision — into one command-line tool and one self-contained
HTML report.

## What it does

| Command | Input | Output |
| --- | --- | --- |
| `rtlens buildfile` | an `mkifs` buildfile | missing `.bootstrap`, duplicate virtual paths, bad `perms`, dangling links, unknown attributes — with line numbers |
| `rtlens pidin` | `pidin` snapshot from a live target | process/thread counts, FIFO/RR policy mix, mutex waiters, scheduling smells |
| `rtlens trace` | `RTRACE` probe records | dispatch latency p50/p95/p99, jitter, deadline misses, IPC round trips, priority inversion, and a 3-stage diagnosis for each error |
| `rtlens report` | any of the above | one offline HTML file with timeline and histograms |
| `rtlens gate` | trace + `rtspec.yml` | exit 0/1 for CI, with the actual value and the limit |
| `rtlens run` | a QNX IFS image | boots it under QEMU and captures the serial log |
| `rtlens doctor` | the host | exactly which QNX/QEMU pieces are missing and how to fix them |

### Why a host tool is a real QNX project

The hackathon rules explicitly allow “a host-based tool running on Windows, macOS,
or Linux that builds, tests, analyzes, or otherwise supports software targeting
QNX 8.0”, and require evidence of a genuine QNX connection. This repository contains:

* **QNX-specific source**: `target/rtprobe.c` uses `ChannelCreate`, `MsgSend`,
  `MsgReceivePulse`, `SIGEV_PULSE`, `SCHED_FIFO` and `PTHREAD_PRIO_INHERIT` — the
  primitives the analysis reasons about. No POSIX stand-in.
* **QNX build artefacts**: `samples/qemu-aarch64.build` is an `mkifs` buildfile for
  an aarch64le QEMU `virt` image; `target/Makefile` cross-compiles with
  `qcc -V8.0.0,gcc_ntoaarch64le`.
* **QNX formats parsed**: the `mkifs` attribute grammar, `pidin`’s priority column
  (`21f`, `12r`, `10o`), `slog2info` output, and `ClockTime()` nanosecond stamps.
* **QNX semantics encoded**: priority inheritance, FIFO vs RR, pulse delivery,
  native message passing, IFS bootstrap order.

The host analyser is tested on recorded target output; the target binary and image
are built with the free QNX Everywhere SDP. `docs/EVIDENCE.md` records exactly what
was run and what needs an SDP.

## Quickstart (no QNX install needed)

```sh
git clone https://github.com/jackhyunwoo/rtlens && cd rtlens
python3 -m pip install -e .

rtlens buildfile samples/qemu-aarch64.build
rtlens trace samples/rtprobe-bad.log
rtlens gate --trace samples/rtprobe-bad.log --policy samples/rtspec.yml ; echo "exit=$?"
rtlens report --trace samples/rtprobe-bad.log --pidin samples/pidin.txt \
              --buildfile samples/qemu-aarch64.build --policy samples/rtspec.yml \
              --out report.html
```

Expected (abridged):

```
777 probe records · 3.00 s · 2 tasks · 8 deadline misses · 2 inversions
  control     n=300  dispatch p50/p99/max     92/  2509/  2531 µs  σ= 390  miss=8
  telemetry   n=60   dispatch p50/p99/max    507/  2428/  2527 µs  σ= 479  miss=0
ERR  QNX-RT101  control: 8/300 cycles missed the 5000 us deadline
ERR  QNX-RT105  priority inversion on 0x4012ab00: control (prio 21) waited 3200 us
                for logger (prio 10) without inheritance
FAIL — 10 violation(s)
```

The same inputs with `samples/rtprobe-healthy.log` exit **0**.

## Diagnosis, not just detection

A parser tells you that a deadline was missed. `rtlens` names the likely cause and
the first place to look, in the terminal and in the HTML report
(`Detected → Candidate Cause → Investigate First`):

| Code | Detected | Candidate cause | Investigate first |
| --- | --- | --- | --- |
| `QNX-RT105` | `control` (prio 21) waited **3,200 µs** on mutex `0x4012ab00` held by `logger` (prio 10) with inheritance off, while `telemetry` (prio 12) could preempt the owner | Mutex created without `PTHREAD_PRIO_INHERIT`, so a medium-priority thread stretches a short critical section into milliseconds | `pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT)` where `logger` initialises `0x4012ab00` |
| `QNX-RT101` | `control` missed **8/300** cycles (worst response 5,595 µs vs the 5,000 µs budget; dispatch p99 2,509 µs vs p50 92 µs) | Tail latency tied to blocking on `0x4012ab00` rather than steady CPU overload | Compare with `samples/rtprobe-healthy.log` (0 misses, p99 dispatch 112 µs) and re-run the gate with inheritance enabled |

```
$ rtlens trace samples/rtprobe-bad.log
ERR  QNX-RT105  priority inversion on 0x4012ab00: control (prio 21) waited 3200 us ...
      Detected:          control (prio 21) waited 3,200 µs on mutex 0x4012ab00 held by
                         logger (prio 10, held 3,050 µs) with inheritance off;
                         telemetry (prio 12) could preempt the owner
      Candidate cause:   Mutex 0x4012ab00 is created without PTHREAD_PRIO_INHERIT ...
      Investigate first: Check pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT)
                         where logger initialises mutex 0x4012ab00 ...
```

## With a QNX 8.0 target

```sh
source ~/qnx800/qnxsdp-env.sh          # free QNX Everywhere license
rtlens doctor                          # tells you what is still missing
make -C target                         # cross-compile rtprobe for aarch64le
mkifs samples/qemu-aarch64.build ifs.bin
rtlens run --image ifs.bin --arch aarch64le --trace-out trace.log
rtlens gate --trace trace.log --policy samples/rtspec.yml
```

On hardware instead of QEMU, `pidin` and `slog2info` are enough:

```sh
pidin > pidin.txt
slog2info -b rtprobe -f -t > probe.log
rtlens pidin pidin.txt
rtlens trace probe.log --html report.html
```

## The trace format

One line per event, printed by the target and captured on the serial console or in
`slog2info`. Timestamps are nanoseconds from `ClockTime(CLOCK_MONOTONIC)`.

```
RTRACE v1 kind=task  task=control seq=41 prio=21 period_us=10000 deadline_us=8000 \
                     wake=... start=... end=...
RTRACE v1 kind=ipc   ch=0x7f001200 client=4121:2 server=4122:1 send=... recv=... reply=... bytes=64
RTRACE v1 kind=mutex id=0x4012ab00 owner=logger:10 waiter=control:21 wait_ns=... held_ns=... boost=0
RTRACE v1 kind=irq   irq=56 entry=... handler_ns=92
RTRACE v1 kind=mark  label=run_start ts=...
```

Anything before `RTRACE` on a line is ignored, so `slog2info -f -t` prefixes and
serial boot chatter do not break parsing.

## The gate

`rtspec.yml` is the contract between the real-time engineer and CI:

```yaml
version: 1
max_dispatch_p99_us: 1000
max_jitter_us: 250
max_deadline_miss_rate: 0.0
forbid_priority_inversion: true
tasks:
  control:
    max_dispatch_p99_us: 400      # 10 ms period, 8 ms deadline
```

Per-task values override defaults. `rtlens gate` prints the actual value, the limit
and a hint, and exits 1 — so a regression blocks the merge like a failing unit test.

## How it is built

```
rtlens/
  buildfile.py   mkifs grammar, attribute stickiness, structural rules
  pidin.py       QNX priority-policy column, state machine, contention checks
  trace.py       probe parser, statistics, inversion/IPC/jitter analysis
  policy.py      rtspec evaluation with per-task overrides
  report.py      dependency-free HTML + inline SVG
  qemu.py        machine selection, serial capture, environment doctor
  cli.py         argparse front end, exit codes for CI
target/rtprobe.c QNX 8.0 workload: channels, pulses, FIFO, PI mutex
samples/         buildfiles, pidin snapshot, healthy and fault-injected traces
tests/           55 tests, no QNX required
```

Python 3.9+, one dependency (`PyYAML`). No JavaScript, no CDN, no telemetry.

## Tests

```sh
python3 -m pytest tests -q      # 55 passed
```

Three showcase runs, if you want to see the evidence rather than the count:

```sh
# 1) Priority inversion detection (with vs without PTHREAD_PRIO_INHERIT)
pytest -q tests/test_trace.py -k "inversion"

# 2) mkifs sticky attribute & [] reset grammar edge cases
pytest -q tests/test_buildfile.py -k "sticky or reset"

# 3) CI gate pass/fail exit codes (healthy=0, bad=1)
rtlens gate --trace samples/rtprobe-healthy.log --policy samples/rtspec.yml
rtlens gate --trace samples/rtprobe-bad.log --policy samples/rtspec.yml
```

The suite covers the buildfile grammar (including attribute replacement and `[]`
reset), `pidin` policy suffixes and false-positive guards, percentile math, dropped
probe records, inversion detection with and without inheritance, the 3-stage
diagnosis payload, policy overrides, HTML escaping, and every CLI exit code.

## Roadmap

* `tracelogger` binary kernel-event import (the text path is already stable).
* Per-core timelines (`pidin -F "%a %b %n %p %J %C"`) and CPU affinity checks.
* GitHub Action that annotates the failing task on the pull request diff.
* `rtlens diff` between two reports to name the commit that broke the budget.

## License

MIT — see [LICENSE](LICENSE).
