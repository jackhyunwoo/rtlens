# Codelab: find and fix a priority inversion in QNX 8.0

**Duration:** 30–40 minutes · **Level:** intermediate · **Cost:** free (QNX Everywhere)

A 21-priority control thread misses its 5 ms deadline. Nothing crashed, no error was
logged, and the code “looks fine”. In this codelab you will boot a QNX 8.0 image,
capture a real scheduling trace, prove the cause is a priority inversion, fix it with
one mutex attribute, and put the budget under CI so it cannot regress.

You do not need QNX hardware. The image runs under QEMU on Linux, macOS or Windows.

---

## What you need

| Tool | Version | How to get it |
| --- | --- | --- |
| QNX SDP | 8.0 (QNX Everywhere, free non-commercial) | <https://qnx.software/en/developers/get-started/qnx-everywhere> — create a myQNX account, request the license, install with QNX Software Center |
| QEMU | 10.x recommended | `sudo apt install qemu-system-arm` or the QNX quickstart notes |
| rtlens | 1.0 | `python3 -m pip install -e .` in this repository |
| Python | 3.9+ | — |

Check the host before you start:

```sh
source ~/qnx800/qnxsdp-env.sh
rtlens doctor
```

Every line should be `OK`. If `QNX SDP environment` is `MISS`, the `source` line did
not run in this shell. If a QEMU line is `MISS`, install QEMU and reopen the shell.

> **Shortcut:** steps 1–3 need an SDP. Steps 4–7 can be done with the recorded traces
> in `samples/` if you only want the analysis half.

---

## Step 1 — Understand the image recipe (5 min)

An IFS is built by `mkifs` from a buildfile. Open `samples/qemu-aarch64.build`:

```
.bootstrap = {
    startup-qemu-virt -v
    procnto-smp-instr
}
```

The `.bootstrap` entry is the first thing the board runs: a `startup-*` binary sets
up the syspage, then `procnto` becomes the microkernel. Order matters — reverse these
two and the image builds but never boots. That is why `rtlens` treats it as an error,
not a style nit:

```sh
rtlens buildfile samples/broken.build
```

```
ERR  QNX-BF103:11  first bootstrap program is not a startup-* binary
ERR  QNX-BF110:16  duplicate virtual path '/usr/bin/app'
ERR  QNX-BF113:16  perms='9999' is not an octal mode
```

**Checkpoint:** the command exits 1 and names the line of each problem. The clean
sample exits 0.

---

## Step 2 — Boot QNX 8.0 in QEMU (10 min)

Cross-compile the probe and build the image:

```sh
make -C target                     # qcc -V8.0.0,gcc_ntoaarch64le
mkifs samples/qemu-aarch64.build ifs.bin
```

Boot it with the serial console captured to a file:

```sh
rtlens run --image ifs.bin --arch aarch64le --trace-out trace.log --timeout 40
```

`rtlens run` picks `qemu-system-aarch64 -M virt -cpu cortex-a57`, disables the
display, and writes the console to `ifs.serial.log`. You should see the QNX boot
banner and then:

```
rtprobe: duration=20s server_prio=21 inherit=1
RTRACE v1 kind=task task=control seq=1 prio=21 ...
```

**Checkpoint:** `grep -c RTRACE ifs.serial.log` returns a few hundred.

> If the guest stops at `startup-qemu-virt`, the `com.qnx.qnx800.target.qemuvirt`
> package is missing from your SDP. Install it in QNX Software Center and rebuild.

---

## Step 3 — Read a healthy trace (5 min)

```sh
rtlens trace samples/rtprobe-healthy.log
```

```
783 probe records · 3.00 s · 2 tasks · 0 deadline misses · 0 inversions
  control     n=300  dispatch p50/p99/max  71/ 112/ 119 µs  σ= 18  miss=0  cpu=3%
  telemetry   n=60   dispatch p50/p99/max 422/ 689/ 755 µs  σ=115  miss=0  cpu=4%
```

Three numbers matter, and they are not the mean:

* **dispatch** — time from the timer pulse to the first instruction of the thread.
  This is what the scheduler and your priorities control.
* **jitter (σ)** — the standard deviation of dispatch. A control loop cares about the
  worst cycle, not the average.
* **response** — wake to end of work. Compare it with the deadline.

Here the control thread wakes within 119 µs of a 10 ms period and has 8 ms of
deadline, so it has roughly 65× headroom.

---

## Step 4 — Inject the fault (5 min)

The same binary accepts `-i`, which initialises the shared mutex **without**
priority inheritance:

```c
/* target/rtprobe.c */
pthread_mutexattr_init(&attr);
if (!g_invert) {
    pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT);
}
```

Boot again with `rtprobe -d 20 -p 21 -i` in the boot script (or run it from the
guest shell) and capture the trace. Then analyse the recorded equivalent:

```sh
rtlens trace samples/rtprobe-bad.log
```

```
777 probe records · 3.00 s · 2 tasks · 8 deadline misses · 2 inversions
  control     n=300  dispatch p50/p99/max  92/ 2509/ 2531 µs  σ=390  miss=8
ERR  QNX-RT101  control: 8/300 cycles missed the 5000 us deadline
ERR  QNX-RT105  priority inversion on 0x4012ab00: control (prio 21) waited
                3200 us for logger (prio 10) without inheritance
```

**Checkpoint:** p99 dispatch jumped from 112 µs to 2509 µs, and eight cycles are
late. The median barely moved (71 → 92 µs) — which is exactly why averages hide
real-time bugs.

---

## Step 5 — Why this is a priority inversion (5 min)

Three threads share one mutex:

| Thread | Priority | Behaviour |
| --- | --- | --- |
| `control` | 21 (FIFO) | locks the mutex every 10 ms, does 220 µs of work |
| `logger` | 10 (FIFO) | locks the same mutex, every 5th time for 3 ms |
| `telemetry` | 12 (FIFO) | runs 2 ms every 50 ms |

The sequence that breaks the deadline:

1. `logger` (prio 10) takes the mutex.
2. `control` (prio 21) becomes runnable and blocks on the mutex.
3. `telemetry` (prio 12) becomes runnable. It outranks `logger`, so it preempts.
4. `logger` cannot release the mutex, so `control` — the highest-priority thread in
   the system — waits behind a chain of lower-priority work.

This is unbounded: any medium-priority thread can extend the wait. QNX solves it with
priority inheritance: while a low-priority thread holds a mutex that a higher-priority
thread wants, the holder inherits the waiter's priority, so `telemetry` can no longer
preempt it.

`rtlens` looks for the signature in the trace itself: a `kind=mutex` record where
`waiter_prio > owner_prio` and `boost=0`.

---

## Step 6 — Fix it (5 min)

Remove `-i` so the mutex is created with `PTHREAD_PRIO_INHERIT`, or edit your own
code:

```c
pthread_mutexattr_t attr;
pthread_mutexattr_init(&attr);
pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT);
pthread_mutex_init(&lock, &attr);
```

Rebuild, boot, capture, analyse. The inversion records become `boost=1` and the
analysis reports none:

```
783 probe records · 3.00 s · 2 tasks · 0 deadline misses · 0 inversions
```

**Checkpoint:** `rtlens gate --trace <your-trace> --policy samples/rtspec.yml`
prints `PASS` and exits 0.

> Inheritance bounds the wait to the holder's critical section. It does not make a
> 3 ms hold free: if `logger` holds the mutex for longer than the control deadline,
> the deadline still misses. Shorten the critical section too.

---

## Step 7 — Put the budget in CI (5 min)

A fix that is not tested comes back. `samples/rtspec.yml` states the budget:

```yaml
version: 1
max_deadline_miss_rate: 0.0
forbid_priority_inversion: true
tasks:
  control:
    max_dispatch_p99_us: 400
```

Run it as a build step:

```sh
rtlens gate --trace trace.log --policy samples/rtspec.yml
```

```
FAIL — 1 violation(s)
  max_dispatch_p99_us: control: p99 dispatch latency 2509 us exceeds 400 us
    → Check the timeline for the cycles with the worst dispatch; ...
```

Exit code 1 fails the job. The included GitHub Actions workflow
(`.github/workflows/ci.yml`) does exactly this, and also asserts that the
fault-injected trace *must* fail — a gate that never fails is not a gate.

---

## Step 8 — Make it yours (optional)

Add one line to your own QNX code and you get the same analysis:

```c
#define RTP_TASK(task, period_us, deadline_us, wake, start, end) \
    slog2f(buf, 0, SLOG2_INFO, \
           "RTRACE v1 kind=task task=%s seq=%u prio=%d period_us=%u " \
           "deadline_us=%u wake=%llu start=%llu end=%llu", \
           task, seq, prio, period_us, deadline_us, \
           (unsigned long long)(wake), (unsigned long long)(start), \
           (unsigned long long)(end))
```

Then:

```sh
slog2info -b myapp -f -t > myapp.log
rtlens trace myapp.log --html myapp.html
```

Open `myapp.html` — timeline, histograms, IPC table, and every finding, in one file
you can attach to a ticket.

---

## What you learned

* An IFS boots in a fixed order: `startup-*` then `procnto`; `mkifs` will happily
  build a broken image.
* Dispatch latency and jitter decide whether a deadline is met, not average CPU use.
* Priority inversion is visible in data: `waiter_prio > owner_prio` with `boost=0`.
* `PTHREAD_PRIO_INHERIT` bounds the inversion; a critical section longer than the
  deadline still misses.
* A real-time budget belongs in CI, next to unit tests.

## Clean up

```sh
rm -f ifs.bin ifs.serial.log trace.log report.html
```
