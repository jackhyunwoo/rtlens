# rtprobe — QNX 8.0 target harness

`rtprobe` is the only part of rtlens that runs on the target. It creates a small
real-time workload and prints `RTRACE` records; everything else (parsing,
statistics, the report, the CI gate) runs on the host.

| QNX API | Where | Why it matters |
| --- | --- | --- |
| `ChannelCreate`, `MsgReceive`, `MsgReply` | `server_thread` | native IPC, no sockets or pipes |
| `MsgSend`, `ConnectAttach` | `control_thread` | client side round-trip |
| `timer_create` + `SIGEV_PULSE` + `MsgReceivePulse` | `control_thread` | periodic pulse, not `nanosleep` |
| `pthread_setschedparam(SCHED_FIFO)` | all threads | fixed-priority scheduling |
| `PTHREAD_PRIO_INHERIT` | `main` | bounded inversion unless `-i` is passed |
| `slog2_register` / `slog2f` | `probe` | records also survive on the serial console |

## Build

```sh
source ~/qnx800/qnxsdp-env.sh
make -C target                 # aarch64le
make -C target QNX_ARCH=gcc_ntox86_64
```

## Run

Add the binary to the image (the sample buildfile already does this) and boot:

```sh
mkifs samples/qemu-aarch64.build ifs.bin
qemu-system-aarch64 -M virt -cpu cortex-a57 -m 1024 -display none \
    -serial file:serial.log -kernel ifs.bin
```

Inside the guest, or from the boot script:

```sh
rtprobe -d 20 -p 21        # healthy: priority inheritance on
rtprobe -d 20 -p 21 -i     # fault injection: inversion on
```

`-i` is the demo lever: it initialises the mutex without `PTHREAD_PRIO_INHERIT`,
so the low-priority logger's 3 ms hold blocks the 21-priority control thread and
`rtlens gate` fails. Same binary, one flag, and the report explains why.

## Record format

```
RTRACE v1 kind=task task=control seq=41 prio=21 period_us=10000 deadline_us=8000 \
    wake=120000000000 start=120000004000 end=120000006500
RTRACE v1 kind=ipc ch=0x7f001200 client=4121:2 server=4122:1 \
    send=... recv=... reply=... bytes=64 rcvid=41
RTRACE v1 kind=mutex id=0x4012ab00 owner=logger:10 waiter=control:21 \
    ts=... wait_ns=... held_ns=... boost=0
RTRACE v1 kind=mark label=run_start ts=...
```

Timestamps come from `ClockTime(CLOCK_MONOTONIC)` in nanoseconds, so the analysis
does not depend on how `slog2info` prints its own date column. Add your own
`kind=irq` records if you attach an interrupt handler; the analyser already
computes handler-time statistics and flags handlers over 50 µs.
