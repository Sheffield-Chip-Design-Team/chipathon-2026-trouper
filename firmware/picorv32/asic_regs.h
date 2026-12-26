#ifndef ASIC_REGS_H
#define ASIC_REGS_H

#include <stdint.h>

/*
 * Register map — authoritative source: planning/Register Map.md (7-bit space,
 * 0x00-0x7F, all registers 8-bit, multi-byte values big-endian MSB-first).
 *
 * ASIC_REG_BASE is the address at which the 128-byte register bank is decoded
 * in the CPU's address space (an SoC-integration detail — must match the
 * Grouper PicoRV32 wrapper's peripheral decode). Override at build time with
 * -DASIC_REG_BASE=... if the integration differs.
 *
 * Define ASIC_REG_TESTMEM to back the register accesses with a local array
 * (g_regfile[256]) instead of MMIO, for host/RTL-free unit testing.
 */
#ifdef ASIC_REG_TESTMEM
extern volatile uint8_t g_regfile[256];
#define ASIC_REG_BASE ((uintptr_t)g_regfile)
#else
#ifndef ASIC_REG_BASE
#define ASIC_REG_BASE 0x00010000u
#endif
#endif

#define REG8(addr)       (*(volatile uint8_t *)(uintptr_t)(addr))
#define ASIC_REG(offset) REG8(ASIC_REG_BASE + (offset))

enum {
    /* Global / IRQ (0x00-0x03) */
    REG_CHIP_ID          = 0x00,
    REG_CHIP_REV         = 0x01,
    REG_IRQ_STATUS       = 0x02,   /* R  sticky sources */
    REG_IRQ_CLEAR        = 0x03,   /* W  write-1-to-clear */

    /* RX / modem config (0x08-0x0F).
     * NOTE: SF_CFG, BW_CFG, PKT_TIMEOUT_SYMS, SC_HITS_REQ, SC_ANT_SEL,
     * ARRAY_SYNC_CTRL, BRINGUP_CTRL, BRINGUP_AMPL and
     * (below) TACC_WINDOW_SYMS are GATED — hardware rejects writes unless RX_HOLD is
     * set and no packet is active. See REG_RX_HOLD and asic_cfg_begin(). */

    /* Deterministic bring-up sample source (BRINGUP_SRC). Injects a known
     * 500 kS/s complex stream at the re-modulator input so mrc_combiner and
     * sd_remod can be proven without a working frontend/SC/PSRAM path.
     * Bring-up only — clear REG_BRINGUP_CTRL before releasing RX_HOLD.
     * At 0x10/0x11 (former RX_GAIN block); was 0x06/0x07 before the main rebase.
     * See planning/foundational-block-bringup-plan.md. */
    REG_BRINGUP_CTRL     = 0x10,   /* [0] EN, [2:1] MODE             (gated) */
    REG_BRINGUP_AMPL     = 0x11,   /* signed ampl, HW-clamped ±64    (gated) */

    REG_MIMO_CTRL        = 0x08,   /* [0] MODE, [7:4] ANTENNA_EN */
    REG_SF_CFG           = 0x09,   /* [3:0] SF 7-12                  (gated) */
    REG_BW_CFG           = 0x0A,   /* [0] bw_sel                     (gated) */
    REG_PKT_TIMEOUT_SYMS = 0x0B,   /* packet timeout in symbols      (gated) */
    REG_SC_HITS_REQ      = 0x0E,   /* [1:0] locks after value+1 hits (gated) */
    REG_COMB_CFG         = 0x0F,   /* [2:0] COMB_POST_GAIN_SHIFT, [5:4] REMOD_BACKOFF_SHIFT */

    /* Receiver hold / config interlock (0x1A).
     * [0] RX_HOLD: 1 = SC detector held disabled AND the gated config
     *     registers are writable; 0 = detector may lock, those writes are
     *     refused.  SET OUT OF RESET — the receiver comes up disabled and
     *     firmware MUST clear it before any packet can be detected.
     * [1] CFG_WR_REJECTED: RO sticky, write 1 to clear.  Set when a gated
     *     write was dropped, i.e. the driver got the sequence wrong. */
    REG_RX_HOLD          = 0x1A,

    /* [1:0] sc_ant_sel: which antenna branch feeds the SC correlator.  Lives
     * with the SC group rather than in BW_CFG -- it is correlator routing, not
     * a bandwidth setting.  Same gate as the other structural config. */
    /* Multi-ASIC acquisition sync (0x18). [0] ARRAY_SYNC_EN, resets to 0:
     * the shared ARRAY_ACQ_N pin is inert in both directions until set, so an
     * unused pad cannot start the receiver. Both chips of a linked pair must
     * set it at bring-up. Gated. See planning/array-acquisition-sync.md. */
    REG_ARRAY_SYNC_CTRL  = 0x18,   /* [0] ARRAY_SYNC_EN              (gated) */
    REG_SC_ANT_SEL       = 0x1B,   /* [1:0] SC correlator branch     (gated) */

    /* Packet / weight-path / training control (0x1C-0x23) */
    REG_PACKET_STATUS    = 0x1C,   /* [0]ACTIVE [3:1]PHASE [4]TRAINING_DONE [5]W_PENDING [6]W_VALID [7]W_MISSED */
    REG_WGT_CTRL         = 0x1E,   /* [0]W_COMMIT(W1P) [1]W_VALID [2]W_PENDING [3]W_MISSED [4]W_COMMIT_LATE [5]W_WR_REJECTED */
    REG_TACC_NOISE_TRIG  = 0x1F,   /* [0] W1P arm noise accumulation */
    REG_TACC_WINDOW_SYMS = 0x27,   /* [3:0] window in symbols, <8 clamps to 8; [4]BLIND_EN [5]TACC_FILT (gated) */
    REG_TRAINING_STATUS  = 0x20,   /* [0]TRAINING_DONE [1]TRAINING_ARMED */
    REG_N_ACC_HI         = 0x21,   /* samples [17:16] (bits[1:0]) */
    REG_N_ACC_MID        = 0x22,   /* samples [15:8] */
    REG_N_ACC_LO         = 0x23,   /* samples [7:0] */

    /* W shadow bank (0x30-0x3F) — 4 complex Q1.15 pairs, big-endian.
     * Branch k: RE_HI = 0x30 + 4*k, IM_HI = 0x32 + 4*k. */
    REG_W_0_RE_HI        = 0x30,
    REG_W_0_IM_HI        = 0x32,

    /* Z_kl off-diagonal pair readback — 24-bit [31:8], 3 bytes/component (0x40-0x63).
     * Component base addresses (I then Q, MSB-first). */
    REG_Z01_I            = 0x40, REG_Z01_Q = 0x43,
    REG_Z02_I            = 0x46, REG_Z02_Q = 0x49,
    REG_Z03_I            = 0x4C, REG_Z03_Q = 0x4F,
    REG_Z12_I            = 0x52, REG_Z12_Q = 0x55,
    REG_Z13_I            = 0x58, REG_Z13_Q = 0x5B,
    REG_Z23_I            = 0x5E, REG_Z23_Q = 0x61,

    /* Z_kk diagonal — 24-bit [31:8], 3 bytes each (0x64-0x6F) */
    REG_ZDIAG_0          = 0x64,
    REG_ZDIAG_1          = 0x67,
    REG_ZDIAG_2          = 0x6A,
    REG_ZDIAG_3          = 0x6D
};

/* IRQ_STATUS / IRQ_CLEAR source bits (planning/Register Map.md 0x02) */
enum {
    IRQ_CORR_LOCK       = 1u << 0,
    IRQ_TRAINING_DONE   = 1u << 1,
    IRQ_W_MISSED_PACKET = 1u << 2,
    IRQ_PACKET_DONE     = 1u << 3,
    IRQ_NOISE_READY     = 1u << 4
};

enum { WGT_CTRL_W_COMMIT = 1u << 0 };

enum {
    RX_HOLD_BIT             = 1u << 0,  /* 1 = detector held, config writable */
    RX_HOLD_CFG_WR_REJECTED = 1u << 1   /* RO sticky, W1C */
};

/* BRINGUP_CTRL (0x10) fields. */
enum {
    BRINGUP_EN         = 1u << 0,
    BRINGUP_MODE_ZERO  = 0u << 1,
    BRINGUP_MODE_DC    = 1u << 1,
    BRINGUP_MODE_TONE  = 2u << 1,   /* fs/4 complex rotation */
    BRINGUP_MODE_PRBS  = 3u << 1
};

enum {
    PACKET_STATUS_ACTIVE_BIT        = 1u << 0,
    PACKET_STATUS_TRAINING_DONE_BIT = 1u << 4,
    PACKET_STATUS_W_PENDING_BIT     = 1u << 5,
    PACKET_STATUS_W_VALID_BIT       = 1u << 6,
    PACKET_STATUS_W_MISSED_BIT      = 1u << 7
};

static inline uint8_t reg_read8(uint32_t offset)              { return ASIC_REG(offset); }
static inline void    reg_write8(uint32_t offset, uint8_t v)  { ASIC_REG(offset) = v; }

/* ---------------------------------------------------------------------------
 * Config interlock (RX_HOLD, 0x1A).
 *
 * The gated registers (SF_CFG, BW_CFG, PKT_TIMEOUT_SYMS, SC_HITS_REQ,
 * TACC_WINDOW_SYMS) may only be written while the SC detector is held
 * disabled.  That makes "config writable" and "detector able to lock"
 * mutually exclusive, which is what lets the timing constraints assume a
 * quasi-static source cannot change near the edge that captures it
 * (Open Risks #43, planning/mcp-config-settle-gate-design.md).
 *
 * RX_HOLD is SET out of reset, so the receiver starts disabled:
 *
 *     asic_cfg_begin();                      // hold (no-op after reset)
 *     reg_write8(REG_SF_CFG, 9);
 *     reg_write8(REG_BW_CFG, 0);
 *     ...
 *     if (asic_cfg_write_rejected()) { ... } // optional: catch a bad sequence
 *     asic_cfg_commit();                     // release -> detector can lock
 *
 * Reconfiguring later needs the same bracket: once released, gated writes are
 * DROPPED (silently, apart from the sticky CFG_WR_REJECTED bit).  Note the
 * hold alone is not sufficient mid-packet -- writes also require
 * PACKET_STATUS.ACTIVE == 0.
 * ------------------------------------------------------------------------ */
static inline void asic_cfg_begin(void)
{
    reg_write8(REG_RX_HOLD, RX_HOLD_BIT);
}

static inline void asic_cfg_commit(void)
{
    reg_write8(REG_RX_HOLD, 0u);
}

static inline int asic_cfg_write_rejected(void)
{
    return (reg_read8(REG_RX_HOLD) & RX_HOLD_CFG_WR_REJECTED) != 0u;
}

/* Clearing the sticky bit is a read-modify-write: reg_bank takes rx_hold from
 * wdata[0] on EVERY write to 0x1A, so a bare `write(RX_HOLD_CFG_WR_REJECTED)`
 * would clear the flag and silently release the hold at the same time. */
static inline void asic_cfg_clear_rejected(void)
{
    uint8_t hold = (uint8_t)(reg_read8(REG_RX_HOLD) & RX_HOLD_BIT);
    reg_write8(REG_RX_HOLD, (uint8_t)(hold | RX_HOLD_CFG_WR_REJECTED));
}

/* PKT_TIMEOUT_SYMS per SF/BW (Open Risks #14).  The packet ends T symbols
 * after timing_ref and the replay trails the input by ~9*M + 1516 samples, so
 * the SX1302 only gets the whole packet if
 *     preamble + 4.25 + payload_syms + 9 + 1516/M  <=  T.
 * The reset value 80 truncates SF7 payloads above ~26 B.  These values cover
 * the LoRaWAN EU868 max PHY payload (+~3 sym margin; preamble 8, CR 4/5,
 * explicit header, CRC) except where the 8-bit field caps at 255: SF7 <= 148 B
 * (BW250) / 152 B (BW125), SF8 <= 174 B, SF9/10/12 at BW250 <= 197/219/220 B.
 * Larger T also lengthens the
 * post-packet window in which no new packet can lock, so use a smaller value
 * if the deployment's payloads are known to be short.
 * Bench-checked 2026-12-08 (fpga-emul/tools/synth_sweep.py, SF7/BW250):
 * T=80 keeps 26 B / cuts 30 B, T=255 keeps 148 B / cuts 160 B.
 * Write inside the asic_cfg_begin()/asic_cfg_commit() bracket with SF_CFG. */
static inline uint8_t asic_pkt_timeout_syms(uint8_t sf, uint8_t bw_sel_125)
{
    /*                       SF7  SF8  SF9  SF10 SF11 SF12 */
    static const uint8_t t125[6] = {255, 255, 180, 100, 110, 100};
    static const uint8_t t250[6] = {255, 255, 255, 255, 250, 255};
    if (sf < 7u || sf > 12u)
        return 255u;
    return bw_sel_125 ? t125[sf - 7u] : t250[sf - 7u];
}

/* Big-endian 16-bit at [hi, hi+1] */
static inline uint16_t reg_read16_be(uint32_t hi)
{
    return (uint16_t)(((uint16_t)reg_read8(hi) << 8) | reg_read8(hi + 1u));
}
static inline void reg_write16_be(uint32_t hi, uint16_t v)
{
    reg_write8(hi,      (uint8_t)(v >> 8));
    reg_write8(hi + 1u, (uint8_t)(v & 0xffu));
}

/* Big-endian signed 24-bit [b2,b1,b0] holding bits [31:8] of a signed int32
 * accumulator, returned sign-extended to int32 (i.e. the value Z_kl >> 8). */
static inline int32_t reg_read24_be_signed(uint32_t b2_off)
{
    uint32_t b2 = reg_read8(b2_off);
    uint32_t b1 = reg_read8(b2_off + 1u);
    uint32_t b0 = reg_read8(b2_off + 2u);
    int32_t v = (int32_t)((b2 << 16) | (b1 << 8) | b0);
    if (v & 0x00800000) v |= (int32_t)0xFF000000u;   /* sign-extend 24 -> 32 */
    return v;
}

/* Big-endian unsigned 24-bit [31:8] (diagonal energy, non-negative). */
static inline uint32_t reg_read24_be_unsigned(uint32_t b2_off)
{
    uint32_t b2 = reg_read8(b2_off);
    uint32_t b1 = reg_read8(b2_off + 1u);
    uint32_t b0 = reg_read8(b2_off + 2u);
    return (b2 << 16) | (b1 << 8) | b0;
}

/* 18-bit accumulation count across 0x21(HI[17:16]) / 0x22(MID) / 0x23(LO). */
static inline uint32_t reg_read_n_acc(void)
{
    uint32_t hi  = reg_read8(REG_N_ACC_HI) & 0x03u;
    uint32_t mid = reg_read8(REG_N_ACC_MID);
    uint32_t lo  = reg_read8(REG_N_ACC_LO);
    return (hi << 16) | (mid << 8) | lo;
}

#endif
