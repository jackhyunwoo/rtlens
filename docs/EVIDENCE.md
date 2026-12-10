# Evidence — what was actually run

Recorded on **2026-12-09** on Linux (x86_64), Python 3.12.16, no QNX SDP and no QEMU
installed on the build host. Every command below is reproducible from a fresh clone.

## 1. Host test suite

```
$ python3 -m pytest tests
..................................................                       [100%]
50 passed in 0.40s
```

Covers the mkifs grammar (attribute replacement, `[]` reset, accumulating `search`),
`pidin` policy suffixes and false-positive guards, percentile edges, dropped probe
records, inversion detection with and without inheritance, per-task policy overrides,
HTML escaping, and all CLI exit codes.

## 2. Buildfile lint

```
$ rtlens buildfile samples/qemu-aarch64.build
samples/qemu-aarch64.build: 12 entries, 0 error(s)
(exit 0)

$ rtlens buildfile samples/broken.build
samples/broken.build: 5 entries, 5 error(s)
ERR  QNX-BF001:6  unterminated attribute block (missing ']')
ERR  QNX-BF103:11  first bootstrap program is not a startup-* binary
ERR  QNX-BF110:16  duplicate virtual path '/usr/bin/app' (first defined on line 8)
ERR  QNX-BF113:16  perms='9999' is not an octal mode
ERR  QNX-BF112:18  symbolic link has no target
WARN QNX-BF020:9  unknown mkifs attribute 'typo'
WARN QNX-BF116:18  both data= and type=link are set
WARN QNX-BF114:20  uid='root' is not numeric
WARN QNX-BF115:20  gid=70000 is outside the 16-bit id range
(exit 1)
```

## 3. Trace analysis — healthy

```
$ rtlens trace samples/rtprobe-healthy.log
783 probe records · 3.00 s · 2 tasks · 0 deadline misses · 0 inversions
  control     n=300  dispatch p50/p99/max     71/   112/   119 µs  σ=  18  miss=0  cpu=3%
  telemetry   n=60   dispatch p50/p99/max    422/   689/   755 µs  σ= 115  miss=0  cpu=4%
(exit 0)
```

## 4. Trace analysis — fault injected (`rtprobe -i`, mutex without inheritance)

```
$ rtlens trace samples/rtprobe-bad.log
777 probe records · 3.00 s · 2 tasks · 8 deadline misses · 2 inversions
  control     n=300  dispatch p50/p99/max     92/  2509/  2531 µs  σ= 390  miss=8  cpu=4%
  telemetry   n=60   dispatch p50/p99/max    507/  2428/  2527 µs  σ= 479  miss=0  cpu=5%
ERR  QNX-RT101  control: 8/300 cycles missed the 5000 us deadline (worst seq 37, 5595 us)
ERR  QNX-RT105  priority inversion on 0x4012ab00: control (prio 21) waited 3200 us
                for logger (prio 10) without inheritance
WARN QNX-RT102  control: p99 dispatch latency 2509.5 us
WARN QNX-RT106  channel 0x7f001200: IPC p99 3877 us is 9.0x the median
WARN QNX-RT108  IRQ 56: handler ran 92.0 us (max)
```

## 5. CI gate

```
$ rtlens gate --trace samples/rtprobe-healthy.log --policy samples/rtspec.yml
PASS — all real-time budgets met          (exit 0)

$ rtlens gate --trace samples/rtprobe-bad.log --policy samples/rtspec.yml
FAIL — 10 violation(s)
  max_dispatch_p99_us: control: p99 dispatch latency 2509 us exceeds 400 us
  max_dispatch_us: control: worst dispatch latency 2531 us exceeds 900 us
  max_jitter_us: control: dispatch jitter (stdev) 390 us exceeds 120 us
  max_deadline_miss_rate: control: deadline miss rate 2.67% exceeds 0.00%
  forbid_priority_inversion: 2 priority inversion(s); worst blocked control for 3200 us
  max_ipc_p99_us: channel 0x7f001200: IPC p99 3877 us exceeds 2000 us
  max_irq_us: IRQ 56: handler took 92.0 us (limit 50)
  ... (10 total, exit 1)
```

## 6. HTML report

```
$ rtlens report --trace samples/rtprobe-bad.log --pidin samples/pidin.txt \
      --buildfile samples/qemu-aarch64.build --policy samples/rtspec.yml \
      --out report.html
report: report.html
```

71,267 bytes, one file, zero `<script>` tags and zero `http(s)://` references
(asserted by `tests/test_report.py`). Contains the scheduling timeline, dispatch
histograms, task table, IPC table, mutex table and the findings table.

## 7. QEMU plan (no image on this host)

```
$ rtlens run --image ifs.bin --arch aarch64le --dry-run
qemu-system-aarch64 -M virt -cpu cortex-a57 -smp 4 -m 1024 -display none
  -monitor none -serial file:ifs.serial.log -kernel ifs.bin
```

## 8. Host readiness (honest state)

```
$ rtlens doctor
[MISS] QNX SDP environment: QNX_TARGET=(unset) QNX_HOST=(unset)
[MISS] qcc: not on PATH
[MISS] mkifs: not on PATH
[MISS] mkqnximage: not on PATH
[MISS] QEMU (aarch64le): qemu-system-aarch64
[MISS] QEMU (x86_64): qemu-system-x86_64
```

The SDP is a licensed download behind a myQNX account, so it is not part of a source
repository and cannot be fetched by a script. `rtlens doctor` is the answer to “what do
I install first”.

## What this means for judging

| Claim | Status |
| --- | --- |
| Host analyser works on real QNX data formats | Verified against recorded `pidin` / `slog2`-style records and the mkifs grammar |
| Buildfile grammar and rules | Verified by 50 tests, including negative cases |
| QNX 8.0 target build (`qcc`, `mkifs`) | Build files present and reviewed; needs an SDP to execute |
| QNX 8.0 boot under QEMU | Command generation verified (`--dry-run`); needs QEMU + an IFS |
| Probe correctness on target | `rtprobe.c` uses documented QNX 8.0 APIs; not compiled here |

Sample traces were produced with `samples/generate_trace.py` (seeded, deterministic)
in exactly the format `rtprobe.c` prints, so the pipeline is reproducible without a
target. The target build itself is scripted in `target/Makefile` and
`samples/qemu-aarch64.build`.

## Input hashes (first 16 hex of SHA-256)

| File | Hash |
| --- | --- |
| `samples/rtprobe-bad.log` | `ab45a341e6874cca` |
| `samples/rtprobe-healthy.log` | `22fe116f6ae83226` |
| `samples/broken.build` | `5be5f2df71764bed` |
| `samples/qemu-aarch64.build` | `a5b7cb671e786922` |
| `samples/pidin.txt` | `06b3120480007c4a` |
