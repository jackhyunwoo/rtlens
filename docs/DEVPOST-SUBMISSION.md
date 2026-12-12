# Devpost submission — ready to paste

Hackathon: **QNX Global Hackathon: The power to shape the world**
Deadline: **December 15, 2026, 2:00 pm EST** · Category: **Developer Tooling & Host Tools**
Bonus: **Best Codelab / Tutorial**, **Best Use of QNX-specific Technologies**

This file is a copy deck, not a claim that the submission is filed. Replace the two
`<...>` URLs and the video link before submitting.

---

## Project name

**rtlens**

## Elevator pitch (≤ 200 chars)

Host-side real-time diagnostics for QNX 8.0: lint the mkifs image, analyse pidin and
scheduling traces, and fail CI when a deadline budget regresses.

## Category

Developer Tooling & Host Tools

## Inspiration

**Problem**: QNX teams have `mkifs`, `pidin`, `slog2info`, and `tracelogger`, yet
none of them fail a pull request when a real-time deadline silently slips from
92 µs to 2.5 ms. Engineers still boot the target, eyeball `pidin`, and export
traces to a desktop IDE by hand.

**Solution**: `rtlens` turns a QNX 8.0 build recipe, a `pidin` snapshot, and an
`RTRACE` log into a single CI pass/fail gate (`exit 1` with the exact offending cycle
and mutex address) plus a zero-JS offline HTML diagnostic report you can open in any
browser.

Every QNX team eventually has the same argument before a release: “is this build
still meeting its deadlines?” The tools to answer it exist — mkifs, pidin, slog2info,
tracelogger — but they are separate, target-bound, and mostly read by a human on a
desktop IDE. Nothing in that loop fits in a pull request, and nothing turns “the
control loop is late” into a line of code to review. I wanted the real-time budget to
sit next to the unit tests: a command that fails the merge.

## What it does

rtlens is a host-side toolkit with one lens on real time:

1. **`rtlens buildfile`** parses the mkifs grammar — sticky attribute lists, `[]`
   reset, `.bootstrap`, `[type=link]`, `[virtual=]` — and reports the mistakes mkifs
   only reveals as a board that does not boot: procnto before startup, duplicate
   virtual paths, non-octal perms, links without targets, unknown attributes.
2. **`rtlens pidin`** reads a live `pidin` snapshot, including QNX’s priority-policy
   suffix (`21f`, `12r`, `10o`), and summarises FIFO/RR usage, mutex waiters and
   scheduling smells without false-flagging the kernel’s idle threads.
3. **`rtlens trace`** analyses `RTRACE` records from a target probe: dispatch latency
   p50/p95/p99, jitter, deadline misses, IPC round-trip and queue time, IRQ handler
   time, and priority inversion — with a **3-stage diagnosis** (Detected → Candidate
   Cause → Investigate First) under every error.
4. **`rtlens report`** writes one self-contained HTML file — timeline, histograms,
   tables, findings — with inline SVG and no JavaScript, so it opens anywhere.
5. **`rtlens gate`** evaluates a `rtspec.yml` budget with per-task overrides and exits
   1 with the actual value and the limit.
6. **`rtlens run`** builds the QEMU command line for aarch64le or x86_64, captures the
   serial console, and pipes probe records back into the analyser.
7. **`rtlens doctor`** names the missing SDP or QEMU piece and how to fix it.

The repository also contains `target/rtprobe.c`, a QNX 8.0 workload built on native
channels, pulses, SCHED_FIFO threads and `PTHREAD_PRIO_INHERIT`, plus an aarch64le
mkifs buildfile and a qcc Makefile, so every number in the demo can be reproduced on
real QNX 8.0.

## Diagnosis, not just detection

A parser tells you that a deadline was missed. rtlens names the likely cause and the
next investigation step, so the output reads like a junior engineer's triage note
rather than a regex hit.

**QNX-RT105 — priority inversion on mutex 0x4012ab00**

* **Detected**: control (prio 21) waited 3,200 µs on the mutex held by logger
  (prio 10) with inheritance off, while telemetry (prio 12) could preempt the owner.
* **Candidate cause**: the mutex is created without PTHREAD_PRIO_INHERIT, so a
  medium-priority thread stretches a short critical section into milliseconds.
* **Investigate first**: pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT)
  where logger initialises the mutex.

**QNX-RT101 — deadline miss in control**

* **Detected**: control missed 8/300 cycles (worst response 5,595 µs vs the 5,000 µs
  budget; dispatch p99 2,509 µs vs p50 92 µs).
* **Candidate cause**: tail latency is tied to blocking on 0x4012ab00 rather than
  steady CPU overload.
* **Investigate first**: compare with samples/rtprobe-healthy.log (0 misses, p99
  dispatch 112 µs) and re-run the gate with inheritance enabled.

The terminal prints the same three stages under each `ERR` line, and the HTML report
has a **Diagnosis — Detected → Candidate Cause → Investigate First** table above the
timeline, so a reviewer reads the story of the failure without opening a trace viewer.

## How I built it

* **Python 3.9+, one dependency (PyYAML).** The analyser is pure standard library, so
  it runs unchanged on Linux, macOS and Windows — the host platforms the category is
  about.
* **QNX formats first.** I implemented the mkifs attribute grammar and `pidin`’s
  policy column from the QNX 8.0 documentation rather than inventing a config format,
  so the tool reads files engineers already have.
* **Probe records, not guesswork.** `rtprobe.c` uses `ClockTime(CLOCK_MONOTONIC)` and
  emits nanosecond records; `slog2info` prefixes and serial chatter are tolerated by
  the parser.
* **Deterministic stats.** Percentiles are computed directly (no numpy), so the JSON,
  the HTML and the gate can never disagree.
* **Tests as the spec.** 55 tests cover attribute replacement, `[]` reset, policy
  suffixes, percentile edges, dropped records, inversion with and without
  inheritance, HTML escaping and every CLI exit code.
* **A real failure, injected.** `rtprobe -i` removes `PTHREAD_PRIO_INHERIT`, which
  reproduces a textbook inversion: a 21-priority thread waiting 3.2 ms behind a
  10-priority logger while a 12-priority thread preempts. The healthy trace passes the
  same policy the bad trace fails, which is what makes the demo honest.

## Challenges

* **mkifs attribute stickiness.** Attribute lists apply to every following entry, and
  a new list replaces the previous one. Getting that wrong makes a linter that flags
  correct buildfiles. `search` is the documented exception and accumulates; `[]`
  resets. The tests pin all three behaviours.
* **Telling a real-time problem from an artefact.** `pidin` samples processes one at a
  time, so “more RUNNING threads than CPUs” is usually harmless; the kernel’s idle
  threads sit at priority 0 and are not scheduling bugs. Both are guarded explicitly.
* **Percentiles on small samples.** A trace can have 20 cycles; the percentile function
  interpolates and clamps rather than assuming a normal distribution.
* **No SDP in the build host.** The QNX SDP is licensed and must be installed by the
  developer, so the target build is scripted and documented, and the host analysis is
  verified against recorded target-format output. `docs/EVIDENCE.md` states exactly
  what was and was not executed.

## Accomplishments

* A complete loop from image recipe to CI decision, in one installable command.
* A report that a judge can open in a browser with no server and no network.
* A demo failure that is reproducible with one flag on a real QNX 8.0 image.
* 55 host tests and a 30-minute codelab that teaches the underlying QNX concepts.

## What I learned

* Priority inheritance bounds an inversion but does not make a long critical section
  free; the trace shows both numbers.
* Dispatch latency, not CPU utilisation, is the metric that predicts a missed
  deadline; the median can stay flat while p99 triples.
* A linter is only useful if it understands the tool’s real grammar, including the
  parts that are undocumented in tutorials.

## What’s next

* Import binary `tracelogger` kernel events (the text path is stable today).
* Per-core timelines and CPU-affinity checks from `pidin -F ... %C`.
* `rtlens diff` between two reports to name the commit that broke the budget.
* A GitHub Action that annotates the failing task directly on the pull request.

## Built with

`Python` · `QNX 8.0` · `QNX Neutrino` · `mkifs` · `qcc` · `pidin` · `slog2` · `QEMU` ·
`aarch64` · `PyYAML` · `MIT License`

## Try it out

* Code repository: <https://github.com/jackhyunwoo/rtlens>
* HTML report sample: <https://github.com/jackhyunwoo/rtlens/blob/main/docs/report.html>
* Codelab: <https://github.com/jackhyunwoo/rtlens/blob/main/CODELAB.md>
* Demo video: `<YOUTUBE URL>`

## How it uses QNX 8.0 (reviewer guide)

| Evidence | File |
| --- | --- |
| QNX native IPC and pulses | `target/rtprobe.c` — `ChannelCreate`, `MsgSend`, `MsgReceivePulse`, `SIGEV_PULSE` |
| Fixed-priority scheduling | `target/rtprobe.c` — `pthread_setschedparam(SCHED_FIFO)` |
| Priority inheritance | `target/rtprobe.c` — `pthread_mutexattr_setprotocol(PTHREAD_PRIO_INHERIT)` |
| QNX logger | `target/rtprobe.c` — `slog2_register`, `slog2f`; parsed from `slog2info` output |
| IFS recipe | `samples/qemu-aarch64.build` — `.bootstrap` with `startup-qemu-virt` + `procnto-smp-instr` |
| Cross build | `target/Makefile` — `qcc -V8.0.0,gcc_ntoaarch64le` |
| Target boot | `rtlens run` — `qemu-system-aarch64 -M virt -cpu cortex-a57 -kernel ifs.bin` |
| QNX data formats | `rtlens/buildfile.py`, `rtlens/pidin.py`, `rtlens/trace.py` |

## Submission checklist

- [ ] Devpost account, “Join Hackathon” clicked, category **Developer Tooling & Host Tools** selected.
- [ ] Repository public, **LICENSE at the root**, license visible in the About section.
- [ ] `README.md` build and run instructions name QNX version (8.0), target (QEMU aarch64le virt / hardware) and toolchain (qcc 8.0, gcc_ntoaarch64le).
- [ ] Video uploaded to YouTube, **public**, under 3 minutes, link added.
- [ ] Codelab URL added to the bonus field.
- [ ] Text description pasted (this file).
- [ ] Optional: `Best Use of QNX-specific Technologies` write-up — one paragraph on native message passing, pulse delivery and priority inheritance, pointing at `target/rtprobe.c`.
