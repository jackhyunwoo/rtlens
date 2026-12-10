# 3-minute demo script — rtlens

Format: screen recording, 1920×1080, terminal at 18–20 pt, no music (third-party
music is not allowed unless licensed). Record at 30 fps. Every command below is
copy-paste ready and produces the shown output from a fresh clone.

Total: **2:55**.

---

### 0:00–0:18 — The hook (report, red)

**Screen:** `report.html` open at the top, scrolled to the FAIL banner and the
timeline with red bars.

**Voice-over:**
> “This control thread missed its deadline eight times in three seconds. No crash. No
> error log. The median dispatch time barely moved — 71 to 92 microseconds — so every
> average in the dashboard says the system is fine. It isn’t.”

**On-screen text:** `8 deadline misses · p99 dispatch 2.5 ms · median unchanged`

---

### 0:18–0:40 — The gap

**Screen:** terminal, `rtlens --help`.

**Voice-over:**
> “QNX gives you mkifs, pidin, slog2info and QEMU. What it doesn’t give you is a way
> to answer the only question that matters before a release: is this build still
> meeting its deadlines — and if not, which line changed that? Today that work lives
> in a desktop IDE, outside the pull request. rtlens puts it in one command.”

---

### 0:40–1:15 — Build failures before boot (lint)

**Screen:**

```sh
rtlens buildfile samples/broken.build
```

**Voice-over:**
> “Start before the target. An IFS is built from a buildfile, and mkifs will happily
> produce an image that never boots. rtlens reads the same grammar and reports what
> mkifs only tells you with a dead board: the bootstrap puts procnto before startup,
> two entries own the same virtual path, perms is not octal, a symlink has no target.
> Line numbers, exit code one — so this runs in CI.”

**Screen:** run the clean file, show `0 error(s)`.

---

### 1:15–2:05 — The trace and the inversion

**Screen:**

```sh
rtlens trace samples/rtprobe-bad.log
```

**Voice-over:**
> “On the target, a 200-line QNX probe creates a believable workload: a 21-priority
> FIFO control thread on a ten millisecond pulse, a message-passing server, and a
> low-priority logger sharing a mutex. It prints one record per event with
> ClockTime nanosecond stamps.”

**Screen:** highlight the `ERR QNX-RT105` line.

> “Here is the finding: control, priority 21, waited 3.2 milliseconds for logger,
> priority 10, and the mutex had no inheritance. That is a priority inversion — and
> it is the reason eight cycles are late. Not a guess: the trace has the waiter
> priority, the owner priority and the boost flag.”

**Screen:** open `report.html`, scroll the timeline and one histogram.

> “One HTML file, no server, no JavaScript: timeline, dispatch distribution, IPC
> round trips, mutex table.”

---

### 2:05–2:35 — The fix, proven

**Screen:** show the two lines of `rtprobe.c` that set `PTHREAD_PRIO_INHERIT`, then:

```sh
rtlens trace samples/rtprobe-healthy.log
rtlens gate --trace samples/rtprobe-healthy.log --policy samples/rtspec.yml
```

**Voice-over:**
> “Same binary, one flag: give the mutex priority inheritance. p99 dispatch is back to
> 112 microseconds, zero misses, zero inversions. The gate passes. The bad trace still
> fails — which is the point: a gate that cannot fail is not a gate.”

---

### 2:35–2:55 — Close

**Screen:** `rtlens gate` failing with exit 1, then the repo tree.

**Voice-over:**
> “rtlens is a host-side tool for QNX 8.0: lint the image, read the process snapshot,
> analyse the trace, and fail the build when a real-time budget regresses. Python,
> MIT, fifty tests, and a codelab that walks through this exact bug. The repo has the
> QNX probe, the mkifs buildfile and the qcc makefile, so you can reproduce every
> number on your own target.”

**End card:** repo URL · codelab URL · `MIT`

---

## Recording checklist

- [ ] Fresh clone, `python3 -m pip install -e .`, `python3 -m pytest tests -q` (50 passed) before recording.
- [ ] `report.html` pre-generated from the bad trace.
- [ ] Terminal clears between segments; no personal paths, tokens or email in frame.
- [ ] Cursor hidden while output prints.
- [ ] Upload to YouTube as **Public**, title `rtlens — real-time diagnostics for QNX 8.0`, description includes the repo and codelab links.
- [ ] Confirm the video plays in a private window (judges must not hit “sign in”).
