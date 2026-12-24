/* The time-critical part of pi_packet_host.commit(), eigenvector method only.
 * It must issue the same SPI transactions in the same order as the Python
 * version (test_pi_host.py compares them), so keep the two in step.
 * Configuration, polling and logging stay in Python. */
#include <linux/spi/spidev.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>

int eig4_weights(const uint8_t *raw, uint8_t *w);

enum { WGT_CTRL = 0x1E, PACKET = 0x1C, N_ACC = 0x21, LOCK_SNAP = 0x2C,
       W_BANK = 0x30, Z_BANK = 0x40, PSRAM_STATUS = 0x71 };
enum { STATUS_MASK = 0xDF, WAITING = 0x15, APPLIED = 0x57 };
/* skip reasons are positive, faults negative; see pi_packet_host.py */
enum { COMMITTED, LATE_ENTRY, BAD_COUNT, BAD_Z, LATE_WRITE, REJECTED, LATE_COMMIT };
enum { E_SPI = -1, E_SHADOW = -2, E_UNSTABLE = -3, E_VERIFY = -4 };

struct commit4_result {
    uint64_t done_ns;
    uint32_t n_acc;
    uint8_t w[16], status, flags;
};

/* Test hook: full duplex in place, one chip-select per call. NULL on hardware. */
typedef int (*xfer_fn)(uint8_t *buf, int n);

struct bus { int fd; uint32_t hz; xfer_fn test; int error; };

static uint64_t now_ns(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);    /* time.monotonic_ns() */
    return t.tv_sec * 1000000000ull + t.tv_nsec;
}

static void xfer(struct bus *b, uint8_t *buf, int n)
{
    if (b->error) return;
    if (b->test) { b->error = b->test(buf, n) ? E_SPI : 0; return; }
    struct spi_ioc_transfer t = { .tx_buf = (uintptr_t)buf, .rx_buf = (uintptr_t)buf,
                                  .len = n, .speed_hz = b->hz, .bits_per_word = 8 };
    if (ioctl(b->fd, SPI_IOC_MESSAGE(1), &t) != n) b->error = E_SPI;
}

static void rd(struct bus *b, uint8_t addr, uint8_t *out, int n)
{
    uint8_t buf[64] = { 0x80 | addr };
    xfer(b, buf, n + 1);
    memcpy(out, buf + 1, n);
}

/* TRPR-SPS-012: accept a volatile byte only when two separate reads agree. */
static uint8_t confirmed(struct bus *b, uint8_t addr)
{
    for (int i = 0; i < 4; i++) {
        uint8_t x, y;
        rd(b, addr, &x, 1);
        rd(b, addr, &y, 1);
        if (x == y) return x;
    }
    if (!b->error) b->error = E_UNSTABLE;
    return 0;
}

static int run(struct bus *b, const uint8_t *lock, uint64_t deadline,
               uint32_t max_n, struct commit4_result *r)
{
    uint8_t z[48], back[16], now[4], s0[3], s1[3];

    if (now_ns() >= deadline) return LATE_ENTRY;
    rd(b, N_ACC, now, 3);
    r->n_acc = now[0] << 16 | now[1] << 8 | now[2];
    if (b->error) return b->error;
    if (!r->n_acc || r->n_acc > max_n) return BAD_COUNT;
    rd(b, Z_BANK, z, 48);
    if (b->error) return b->error;
    if (!eig4_weights(z, r->w)) return BAD_Z;
    if (now_ns() >= deadline) return LATE_WRITE;

    uint8_t wr[17] = { W_BANK };
    memcpy(wr + 1, r->w, 16);
    xfer(b, wr, 17);
    rd(b, W_BANK, back, 16);
    if (b->error) return b->error;
    if (memcmp(back, r->w, 16)) return E_SHADOW;

    /* same lock, buffer healthy, still waiting for weights */
    rd(b, LOCK_SNAP, now, 4);
    if (b->error) return b->error;
    if (memcmp(now, lock, 4)) return REJECTED;
    uint8_t psram = confirmed(b, PSRAM_STATUS);
    if (b->error) return b->error;
    if ((psram & 0xFC) != 0x88) return REJECTED;
    rd(b, PACKET, s0, 3);
    rd(b, PACKET, s1, 3);
    if (b->error) return b->error;
    if (memcmp(s0, s1, 3) || (s0[0] & STATUS_MASK) != WAITING || (s0[2] & 0x38))
        return REJECTED;
    if (now_ns() >= deadline) return LATE_COMMIT;

    uint8_t pulse[2] = { WGT_CTRL, 1 };
    xfer(b, pulse, 2);
    r->done_ns = now_ns();
    r->status = confirmed(b, PACKET);
    r->flags = confirmed(b, WGT_CTRL);
    rd(b, LOCK_SNAP, now, 4);
    if (b->error) return b->error;
    if ((r->status & STATUS_MASK) != APPLIED || (r->flags & 0x38) || memcmp(now, lock, 4))
        return E_VERIFY;
    return COMMITTED;
}

int commit4(int fd, uint32_t hz, const uint8_t *lock, uint64_t deadline,
            uint32_t max_n, struct commit4_result *r, xfer_fn test)
{
    struct bus b = { fd, hz, test, 0 };
    memset(r, 0, sizeof *r);
    return run(&b, lock, deadline, max_n, r);
}
