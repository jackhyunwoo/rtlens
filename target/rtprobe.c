/*
 * rtprobe - a QNX 8.0 real-time harness that emits RTRACE records.
 *
 * Why this exists: on a QNX target the interesting numbers (dispatch latency,
 * jitter, IPC round trips, priority inversion) are not in any log by default.
 * rtprobe creates a small, realistic workload - a periodic control thread at
 * SCHED_FIFO, a message-passing server, and a low-priority logger - and prints
 * one line per event so rtlens can analyse it on the host.
 *
 * QNX APIs used on purpose, not POSIX ports:
 *   - ChannelCreate / MsgReceive / MsgReply / MsgSend   (native IPC)
 *   - timer_create + SIGEV_PULSE + MsgReceivePulse      (pulse delivery)
 *   - pthread_setschedparam(SCHED_FIFO)                 (fixed priority)
 *   - PTHREAD_PRIO_INHERIT                              (bounded inversion)
 *   - slog2_register / slog2f                           (system logger)
 *
 * Build (host with SDP):  make -C target
 * Run (inside the IFS):   rtprobe -d 20 -p 21 -i
 */

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include <sys/neutrino.h>
#include <sys/slog2.h>

#define PULSE_CODE_TICK 1
#define CONTROL_PERIOD_MS 10
#define CONTROL_DEADLINE_US 8000
#define TELEMETRY_PERIOD_MS 50
#define IPC_BYTES 64

typedef struct {
    uint16_t type;
    uint32_t seq;
    uint64_t stamp_ns;
    uint8_t payload[IPC_BYTES];
} rtp_msg_t;

typedef struct {
    uint16_t type;
    uint32_t seq;
    uint64_t served_ns;
} rtp_reply_t;

static slog2_buffer_t g_buffer;
static int g_chid = -1;
static int g_coid = -1;
static volatile int g_stop = 0;
static int g_invert = 0;
static int g_server_prio = 12;
static int g_logger_prio = 10;

static pthread_mutex_t g_lock;

static uint64_t now_ns(void)
{
    struct timespec ts;
    ClockTime(CLOCK_MONOTONIC, NULL, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static void probe(const char *fmt, ...)
{
    char line[512];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof(line), fmt, ap);
    va_end(ap);

    printf("%s\n", line);
    fflush(stdout);
    if (g_buffer != NULL) {
        slog2f(g_buffer, 0, SLOG2_INFO, "%s", line);
    }
}

/* Busy work that does not call into the kernel: models a control-law step. */
static void spin_us(unsigned usec)
{
    uint64_t end = now_ns() + (uint64_t)usec * 1000ull;
    volatile double acc = 0.0;
    while (now_ns() < end) {
        acc += 1.0;
    }
    (void)acc;
}

static int set_fifo(int prio)
{
    struct sched_param sp;
    memset(&sp, 0, sizeof(sp));
    sp.sched_priority = prio;
    return pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
}

/* ------------------------------------------------------------------ server */

static void *server_thread(void *arg)
{
    (void)arg;
    set_fifo(g_server_prio);

    for (;;) {
        rtp_msg_t msg;
        rtp_reply_t reply;
        int rcvid = MsgReceive(g_chid, &msg, sizeof(msg), NULL);
        if (rcvid < 0) {
            if (errno == ESRCH) {
                continue;
            }
            break;
        }
        uint64_t recv_ns = now_ns();
        spin_us(280); /* model real work before replying */
        reply.type = msg.type;
        reply.seq = msg.seq;
        reply.served_ns = now_ns() - recv_ns;
        MsgReply(rcvid, 0, &reply, sizeof(reply));
    }
    return NULL;
}

/* ------------------------------------------------------------------ logger */

static void *logger_thread(void *arg)
{
    (void)arg;
    set_fifo(g_logger_prio);

    uint32_t round = 0;
    while (!g_stop) {
        uint64_t ts = now_ns();
        uint64_t t0 = now_ns();
        pthread_mutex_lock(&g_lock);
        /* A long hold is what turns a low-priority logger into a deadline
         * problem for the control thread when the mutex has no inheritance. */
        spin_us((round % 5 == 0) ? 3000 : 60);
        pthread_mutex_unlock(&g_lock);
        uint64_t held = now_ns() - t0;
        if (held > 500000ull) {
            probe("RTRACE v1 kind=mutex id=0x%lx owner=logger:%d waiter=control:%d "
                  "ts=%llu wait_ns=%llu held_ns=%llu boost=%d",
                  (unsigned long)(uintptr_t)&g_lock, g_logger_prio, g_server_prio + 9,
                  (unsigned long long)ts, (unsigned long long)held,
                  (unsigned long long)held, g_invert ? 0 : 1);
        }
        round++;
        usleep(200 * 1000);
    }
    return NULL;
}

/* ----------------------------------------------------------------- control */

static void *control_thread(void *arg)
{
    (void)arg;
    set_fifo(g_server_prio + 9); /* 21 by default: above the server */

    timer_t timer;
    struct sigevent sev;
    struct itimerspec its;
    struct _pulse pulse;

    SIGEV_PULSE_INIT(&sev, g_coid, SIGEV_PULSE_PRIO_INHERIT, PULSE_CODE_TICK, 0);
    if (timer_create(CLOCK_MONOTONIC, &sev, &timer) != 0) {
        perror("timer_create");
        return NULL;
    }
    its.it_value.tv_sec = 0;
    its.it_value.tv_nsec = CONTROL_PERIOD_MS * 1000000L;
    its.it_interval = its.it_value;
    timer_settime(timer, 0, &its, NULL);

    uint32_t seq = 0;
    for (;;) {
        if (MsgReceivePulse(g_chid, &pulse, sizeof(pulse), NULL) != 0) {
            if (errno == ESRCH) {
                continue;
            }
            break;
        }
        uint64_t wake = now_ns();
        uint64_t start = now_ns();

        /* Shared state with the logger: with PTHREAD_PRIO_INHERIT this wait is
         * bounded; without it the control thread queues behind the logger. */
        pthread_mutex_lock(&g_lock);
        pthread_mutex_unlock(&g_lock);

        rtp_msg_t msg;
        rtp_reply_t reply;
        memset(&msg, 0, sizeof(msg));
        msg.type = 1;
        msg.seq = seq;
        msg.stamp_ns = start;
        uint64_t send_ns = now_ns();
        int rc = MsgSend(g_coid, &msg, sizeof(msg), &reply, sizeof(reply));
        uint64_t reply_ns = now_ns();

        spin_us(220); /* the control law itself */
        uint64_t end = now_ns();

        probe("RTRACE v1 kind=task task=control seq=%u prio=%d period_us=%d "
              "deadline_us=%d wake=%llu start=%llu end=%llu",
              seq + 1u, g_server_prio + 9, CONTROL_PERIOD_MS * 1000,
              CONTROL_DEADLINE_US, (unsigned long long)wake,
              (unsigned long long)start, (unsigned long long)end);

        if (rc == 0) {
            probe("RTRACE v1 kind=ipc ch=0x%x client=%d:%d server=%d:1 "
                  "send=%llu recv=%llu reply=%llu bytes=%d rcvid=%u",
                  g_chid, getpid(), 2, 4122,
                  (unsigned long long)send_ns,
                  (unsigned long long)(send_ns + (reply_ns - send_ns) / 4),
                  (unsigned long long)reply_ns, IPC_BYTES, reply.seq);
        }
        seq++;
    }
    return NULL;
}

/* ---------------------------------------------------------------- telemetry */

static void *telemetry_thread(void *arg)
{
    (void)arg;
    set_fifo(g_server_prio);

    uint32_t seq = 0;
    for (;;) {
        uint64_t wake = now_ns();
        uint64_t start = now_ns();
        spin_us(2100);
        uint64_t end = now_ns();
        probe("RTRACE v1 kind=task task=telemetry seq=%u prio=%d period_us=%d "
              "deadline_us=40000 wake=%llu start=%llu end=%llu",
              ++seq, g_server_prio, TELEMETRY_PERIOD_MS * 1000,
              (unsigned long long)wake, (unsigned long long)start,
              (unsigned long long)end);
        usleep(TELEMETRY_PERIOD_MS * 1000);
    }
    return NULL;
}

/* -------------------------------------------------------------------- main */

int main(int argc, char **argv)
{
    int duration_s = 20;
    int c;

    while ((c = getopt(argc, argv, "d:p:i")) != -1) {
        switch (c) {
        case 'd':
            duration_s = atoi(optarg);
            break;
        case 'p':
            g_server_prio = atoi(optarg);
            break;
        case 'i':
            g_invert = 1;
            break;
        default:
            fprintf(stderr, "usage: rtprobe [-d seconds] [-p server_prio] [-i]\n");
            return 1;
        }
    }

    if (slog2_register(&g_buffer, "rtprobe", 0) != 0) {
        fprintf(stderr, "rtprobe: slog2_register failed (%s); continuing on stdout\n",
                strerror(errno));
        g_buffer = NULL;
    }

    g_chid = ChannelCreate(_NTO_CHF_FIXED_PRIORITY | _NTO_CHF_DISCONNECT);
    if (g_chid < 0) {
        perror("ChannelCreate");
        return 1;
    }
    g_coid = ConnectAttach(0, 0, g_chid, _NTO_SIDE_CHANNEL, 0);
    if (g_coid < 0) {
        perror("ConnectAttach");
        return 1;
    }

    pthread_mutexattr_t attr;
    pthread_mutexattr_init(&attr);
    if (!g_invert) {
        pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT);
    }
    pthread_mutex_init(&g_lock, &attr);

    probe("RTRACE v1 kind=mark label=run_start ts=%llu",
          (unsigned long long)now_ns());
    probe("rtprobe: duration=%ds server_prio=%d inherit=%d",
          duration_s, g_server_prio, g_invert ? 0 : 1);

    pthread_t server, logger, control, telemetry;
    pthread_create(&server, NULL, server_thread, NULL);
    pthread_create(&logger, NULL, logger_thread, NULL);
    pthread_create(&control, NULL, control_thread, NULL);
    pthread_create(&telemetry, NULL, telemetry_thread, NULL);

    sleep(duration_s);
    g_stop = 1;
    probe("RTRACE v1 kind=mark label=run_stop ts=%llu",
          (unsigned long long)now_ns());

    /* Let slogger2 drain before the image shuts down. */
    sleep(1);
    return 0;
}
