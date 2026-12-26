/*
 * LoRa MIMO DSP Chain FPGA Emulation Firmware
 * Arty A7-100T, MicroBlaze, 32 MHz DSP clock
 *
 * fpga_dsp_wrap now instantiates trouper_top.v directly (spi_slave + reg_bank
 * included), so this firmware talks to the ASIC's real host-SPI register
 * interface (see planning/Register Map.md) through a dedicated axi_quad_spi
 * core (axi_quad_spi_1), instead of memory-mapping a custom parallel register
 * file. Real SX1257 samples run through the full chain to REMOD_A_I/Q.
 *
 * There is no int8-level injection port on trouper_top.v itself, but
 * fpga_dsp_wrap.v has an Ethernet-fed injection path: samples pushed here are
 * ΣΔ-re-modulated (via sd_remod, the same core used for the TX path) back
 * into a 1-bit stream that replaces the real SX1257 pins, so injected signals
 * go through the real R=64 decimator and the rest of the chain — unlike the
 * old int8-level bypass. Pushed through axi_inj_ctrl (a separate small AXI
 * peripheral, not part of the ASIC register map).
 *
 * Network (direct cable):
 *   FPGA  192.168.10.2  MAC 02:12:34:56:78:9B
 *   Host  192.168.10.1
 *   UDP status port:  5006  (FPGA -> host, periodic register snapshot)
 *   UDP inject port:  5007  (host -> FPGA, int8 I/Q samples)
 *   UDP control port: 5008  (host -> FPGA, config / weight load)
 *
 * UDP status packet (port 5006):
 *   [0..3]  magic = 0x4C4D494D ("LMIM")
 *   [4]     pkt_type = 2 (status)
 *   [5]     reserved
 *   [6..7]  reserved
 *   [8..11] seq (u32 BE)
 *   [12..]  dsp_status_t (see below)
 *
 * UDP inject packet (port 5007, host -> FPGA):
 *   [0..3]  magic = 0x494E4A54 ("INJT")
 *   [4..7]  sample_count (u32 BE)
 *   [8..]   samples: each = {i0,q0,i1,q1,i2,q2,i3,q3} (8 bytes, int8)
 *
 * UDP control packet (port 5008, host -> FPGA):
 *   [0..3]  magic = 0x43544C52 ("CTLR")
 *   [4]     cmd: 1=set_sf, 2=set_sc_thr, 3=set_bw,
 *                4=load_fw_weights, 5=commit_fw_weights, 6=set_inj_en,
 *                7=replay_upload, 8=replay_config, 9=replay_start,
 *                10=replay_abort, 11=set_debug
 *   [5..]   cmd-specific payload (see handle_control_pkt())
 */

#include "xparameters.h"
#include "xstatus.h"
#include "xemaclite.h"
#include "xspi.h"
#include "xil_printf.h"
#include "xil_io.h"
#include "sleep.h"
#include <string.h>

#ifndef MRC_BENCH_SELF_TRIGGER
#define MRC_BENCH_SELF_TRIGGER 0
#endif

/* The directed benchmark also publishes its result in BRAM for JTAG capture,
 * independent of UART bring-up. */
volatile u32 mrc_bench_state;
volatile u32 mrc_bench_n_acc;
volatile u32 mrc_bench_compute_ticks;
volatile u32 mrc_bench_total_ticks;

#if MRC_BENCH_SELF_TRIGGER
#define xil_printf(...) ((void)0)
#endif

/* UARTLite is not reset by an MDM processor reset.  A previous debug run can
 * therefore leave TXFULL asserted and deadlock the very first xil_printf(). */
#ifdef XPAR_AXI_UARTLITE_0_BASEADDR
#define UART_BASE XPAR_AXI_UARTLITE_0_BASEADDR
#else
#define UART_BASE 0x40600000u
#endif
#define UART_CONTROL       (UART_BASE + 0x0cu)
#define UART_RESET_FIFOS   0x03u

static void uart_boot_init(void) {
    Xil_Out32(UART_CONTROL, UART_RESET_FIFOS);
}

/* -----------------------------------------------------------------------
 * Network configuration
 * ----------------------------------------------------------------------- */
#define FPGA_MAC        {0x02, 0x12, 0x34, 0x56, 0x78, 0x9B}
#define FPGA_IP         {192, 168, 10, 2}
#define HOST_IP_DEFAULT {192, 168, 10, 1}
#define HOST_MAC_BCAST  {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF}

#define UDP_SPORT       5006
#define UDP_STATUS_PORT 5006
#define UDP_INJECT_PORT 5007
#define UDP_CTRL_PORT   5008

/* -----------------------------------------------------------------------
 * axi_inj_ctrl register map (fpga-emul/rtl/axi_inj_ctrl.v) — FPGA-only
 * helper peripheral, NOT part of the ASIC register map.
 * ----------------------------------------------------------------------- */
#ifdef XPAR_AXI_INJ_CTRL_0_BASEADDR
  #define INJ_BASE  XPAR_AXI_INJ_CTRL_0_BASEADDR
#else
  #define INJ_BASE  0x00010000UL   /* fallback -- check Vivado address map */
#endif

#define INJ_CTRL    (INJ_BASE + 0x00)
#define INJ_STATUS  (INJ_BASE + 0x04)
#define INJ_LO      (INJ_BASE + 0x08)
#define INJ_HI      (INJ_BASE + 0x0C)
#define INJ_PERIOD  (INJ_BASE + 0x10)
#define INJ_CAP_ADDR    (INJ_BASE + 0x14)
#define INJ_CAP_DATA    (INJ_BASE + 0x18)
#define INJ_CAP_LENGTH  (INJ_BASE + 0x1C)
#define INJ_REPLAY_CTRL (INJ_BASE + 0x20)
#define INJ_REPLAY_STAT (INJ_BASE + 0x24)
#define INJ_COEFF(n)    (INJ_BASE + 0x30 + 4u*(n))
#define INJ_NOISE(n)    (INJ_BASE + 0x40 + 4u*(n))
#define INJ_NOISE_SEED  (INJ_BASE + 0x50)
#define INJ_LOOP_CTRL   (INJ_BASE + 0x54)   /* [0] LOOP_EN [1] RESEED [2] MOD_SYNC */
#define INJ_GAP_LEN     (INJ_BASE + 0x58)
#define INJ_LOOP_COUNT  (INJ_BASE + 0x5C)
#define INJ_SAMPLE_CNT  (INJ_BASE + 0x60)
/* DDR source (DDR_REPLAY builds; inert elsewhere, DDR_STATUS.calib reads 0) */
#define INJ_DDR_BASE    (INJ_BASE + 0x64)
#define INJ_DDR_LENGTH  (INJ_BASE + 0x68)
#define INJ_DDR_CTRL    (INJ_BASE + 0x6C)   /* [0] SRC [1] ARM [2] STREAM */
#define INJ_DDR_STATUS  (INJ_BASE + 0x70)   /* [0] calib [1] underrun [2] axi err [3] armed [15:8] level */
#define INJ_DDR_RING    (INJ_BASE + 0x74)
#define INJ_DDR_LIMIT   (INJ_BASE + 0x78)
#define INJ_DDR_FETCHED (INJ_BASE + 0x7C)
/* Output capture: trouper_top remod bits, CIC /64, 16-bit {I,Q} (BENCH_CLK) */
#define INJ_OUT_CTRL    (INJ_BASE + 0x80)   /* [0] ARM (rising edge) */
#define INJ_OUT_STATUS  (INJ_BASE + 0x84)   /* [0] busy [1] done [30:16] count */
#define INJ_OUT_DELAY   (INJ_BASE + 0x88)
#define INJ_OUT_LEN     (INJ_BASE + 0x8C)
#define INJ_OUT_ADDR    (INJ_BASE + 0x90)
#define INJ_OUT_DATA    (INJ_BASE + 0x94)
#define INJ_OUT_AT      (INJ_BASE + 0x98)   /* trigger SAMPLE_COUNT when OUT_CTRL[1] */   /* read: word at OUT_ADDR, OUT_ADDR++ */
#if defined(XPAR_MIG_0_BASEADDRESS)
  #define DDR_ADDR XPAR_MIG_0_BASEADDRESS
#elif defined(XPAR_MIG7SERIES_0_BASEADDR)
  #define DDR_ADDR XPAR_MIG7SERIES_0_BASEADDR
#else
  #define DDR_ADDR 0x80000000UL               /* create_project.tcl pins it here */
#endif
#define DDR_SIZE        0x10000000UL          /* 256 MB */

#define INJ_STATUS_FIFO_EMPTY (1u << 0)
#define INJ_STATUS_FIFO_FULL  (1u << 1)
#define INJ_STATUS_UNDERRUN   (1u << 2)

#define INJ_RD(a)   Xil_In32(a)
#define INJ_WR(a,v) Xil_Out32((a),(v))

/* -----------------------------------------------------------------------
 * axi_clk_sync_mon register map (fpga-emul/rtl/axi_clk_sync_mon.v) — FPGA-only.
 * Measures whether the other three SX1257 CLK_OUTs are phase-locked to the one
 * used as the DSP sample clock (F4). See clk_sync_measure().
 * ----------------------------------------------------------------------- */
#ifdef XPAR_AXI_CLK_SYNC_MON_0_BASEADDR
  #define CSM_BASE  XPAR_AXI_CLK_SYNC_MON_0_BASEADDR
#else
  #define CSM_BASE  0x00020000UL   /* fallback -- check Vivado address map */
#endif

#define CSM_CTRL     (CSM_BASE + 0x00)   /* [0]=ARM (self-clearing) [1]=CONTINUOUS */
#define CSM_STATUS   (CSM_BASE + 0x04)   /* [0]=DONE [1]=RUNNING [10:8]=LEVEL[2:0] */
#define CSM_WINDOW   (CSM_BASE + 0x08)   /* [4:0]=window exponent (2^W cycles) */
#define CSM_TOGGLES0 (CSM_BASE + 0x10)   /* CLK_OUT_1 (F3)  toggle count */
#define CSM_TOGGLES1 (CSM_BASE + 0x14)   /* CLK_OUT_3 (D3) */
#define CSM_TOGGLES2 (CSM_BASE + 0x18)   /* CLK_OUT_4 (C15/D15) */

#define CSM_CTRL_ARM   (1u << 0)
#define CSM_STATUS_DONE (1u << 0)

/* -----------------------------------------------------------------------
 * axi_gpio_nss_en_0 — RFFE NSS decoder enable (SN74LVC139A 1E-bar, active
 * low). Board-side fix for PCB review finding 4 (2026-07-08): the decoder
 * had no way to deselect all four radios. The board now routes 1E to a
 * spare header pin (Arty J15); this GPIO is the FPGA-side half of that fix.
 * Bit0 default is HIGH at power-up (decoder disabled, matching R21's
 * pull-up) — drive it LOW once RFFE SPI is ready to talk to the radios, see
 * rffe_nss_enable() below.
 * ----------------------------------------------------------------------- */
#ifdef XPAR_AXI_GPIO_NSS_EN_0_BASEADDR
  #define NSS_EN_BASE  XPAR_AXI_GPIO_NSS_EN_0_BASEADDR
#else
  #define NSS_EN_BASE  0x00030000UL   /* fallback -- check Vivado address map */
#endif
#define NSS_EN_DATA  (NSS_EN_BASE + 0x00)   /* AXI GPIO channel-1 GPIO_DATA */

/* -----------------------------------------------------------------------
 * Trouper register map (planning/Register Map.md) — 7-bit address space,
 * accessed over SPI via axi_quad_spi_1 (see reg_write/reg_read below).
 * ----------------------------------------------------------------------- */
#define REG_CHIP_ID           0x00u
#define REG_CHIP_REV          0x01u
#define REG_IRQ_STATUS        0x02u
#define REG_IRQ_CLEAR         0x03u
#define REG_DBG_CTRL0         0x04u
#define REG_DBG_CTRL1         0x06u
#define REG_MIMO_CTRL         0x08u
#define REG_SF_CFG            0x09u
#define REG_BW_CFG            0x0Au
#define REG_PKT_TIMEOUT_SYMS  0x0Bu
#define REG_SC_THR_HI         0x0Cu
#define REG_SC_THR_LO         0x0Du
#define REG_SC_HITS_REQ       0x0Eu
#define REG_COMB_CFG          0x0Fu
#define REG_PACKET_STATUS     0x1Cu
#define REG_ACTIVE_STATUS     0x1Du
#define REG_WGT_CTRL          0x1Eu
#define REG_TACC_NOISE_TRIG   0x1Fu
#define REG_TRAINING_STATUS   0x20u
#define REG_N_ACC_HI          0x21u
#define REG_N_ACC_MID         0x22u
#define REG_N_ACC_LO          0x23u
#define REG_SC_DBG_FLAGS      0x26u
#define REG_SC_FIRST_HIT      0x28u   /* 4 bytes, big-endian */
#define REG_SC_LOCK_SNAP      0x2Cu   /* 4 bytes, big-endian */
#define REG_PSRAM_CTRL         0x70u
#define REG_PSRAM_STATUS       0x71u
#define REG_PSRAM_DBG_ADDR_LO  0x72u
#define REG_PSRAM_DBG_ADDR_MID 0x73u
#define REG_PSRAM_DBG_ADDR_HI  0x74u
#define REG_PSRAM_DBG_CTRL     0x75u   /* [2]=WR_TRIG [0]=RD_TRIG [7]=DBG_BUSY (RO) */
#define REG_PSRAM_DBG_DATA     0x76u   /* R, pops one byte per read */
#define REG_PSRAM_DBG_WDATA    0x79u   /* W, pushes one byte per write */
#define REG_RX_HOLD            0x1Au
#define REG_TACC_CFG           0x27u   /* [3:0] window syms [4] BLIND_EN [5] TACC_FILT */
#define REG_REPLAY_DELAY_LO    0x77u
#define REG_REPLAY_DELAY_HI    0x78u
#define REG_W_BANK_BASE       0x30u   /* 16 bytes: 4 branches x {re_hi,re_lo,im_hi,im_lo} */
#define REG_Z_BASE             0x40u   /* 36 bytes: 6 complex int24 off-diagonal pairs */
#define REG_ZDIAG_BASE        0x64u   /* 12 bytes: 4 branches x 3-byte [31:8] */

#define W_BANK_LEN            16u
#define ZDIAG_LEN             12u
#define Z_MATRIX_LEN          48u

/* AXI Timer 0: free-running 100 MHz up-counter (10 ns/tick). */
#ifdef XPAR_AXI_TIMER_0_BASEADDR
#define BENCH_TIMER_BASE XPAR_AXI_TIMER_0_BASEADDR
#else
#define BENCH_TIMER_BASE 0x41C00000u
#endif
#define TMR_TCSR0       (BENCH_TIMER_BASE + 0x00u)
#define TMR_TLR0        (BENCH_TIMER_BASE + 0x04u)
#define TMR_TCR0        (BENCH_TIMER_BASE + 0x08u)
#define TMR_CSR_LOAD    0x00000020u
#define TMR_CSR_ENABLE  0x00000080u

/* IRQ_STATUS / IRQ_CLEAR bits */
#define IRQ_CORR_LOCK         (1u << 0)
#define IRQ_TRAINING_DONE     (1u << 1)
#define IRQ_W_MISSED_PACKET   (1u << 2)
#define IRQ_PACKET_DONE       (1u << 3)
#define IRQ_NOISE_READY       (1u << 4)

/* PACKET_STATUS bits */
#define PKT_ACTIVE            (1u << 0)
#define PKT_PHASE_MASK        (0x7u << 1)
#define PKT_TRAINING_DONE     (1u << 4)
#define PKT_W_PENDING         (1u << 5)
#define PKT_W_VALID           (1u << 6)
#define PKT_W_MISSED          (1u << 7)

/* SC_DBG_FLAGS bits */
#define SC_DBG_HIT            (1u << 0)
#define SC_DBG_LOCK           (1u << 3)

/* PSRAM_STATUS bits */
#define PSRAM_INIT_DONE        (1u << 3)

/* Defaults (match reg_bank reset values, see Register Map.md) */
#define DEFAULT_SF          7u
#define DEFAULT_BW_SEL      0u    /* 0 = 250 kHz */
#define DEFAULT_SC_THR      0x01CCu
#define DEFAULT_SC_HITS     2u
#define DEFAULT_ANT_EN      0xFu /* all 4 antennas */
#define DEFAULT_PKT_TIMEOUT 0x50u

#define MAGIC_DATA          0x4C4D494Du  /* "LMIM" */
#define MAGIC_INJECT        0x494E4A54u  /* "INJT" */
#define MAGIC_CONTROL       0x43544C52u  /* "CTLR" */
#define PKT_STATUS          2u
#define PKT_SOAK            3u   /* per-event loop-soak record (Mode A) */
#define PKT_DDR_ACK         4u   /* [5]=cmd [6..9]=offset [10..13]=DDR_STATUS [14..15]=err */
#define PKT_DDR_DATA        5u
#define PKT_BLIND           8u   /* per-block blind-combining record (blind_rec_t) */
#define PKT_TW_ACK          7u   /* timed register ops done: [5]=n, n x 16 B {target,actual,loop,op,addr,data,rb} */
#define PKT_OUT_DATA        6u   /* [5]=0 [6..7]=addr [8..9]=n words [10..]=n x u32 LE {I<<16|Q} */   /* [5]=0 [6..9]=offset [10..11]=n [12..]=raw DDR bytes */

#define MAX_INJ_SAMPLES     512u  /* max samples per inject UDP packet */

/* Control commands (UDP port 5008) */
#define CMD_SET_SF            1u
#define CMD_SET_SC_THR         2u
#define CMD_SET_BW             3u
#define CMD_LOAD_FW_WEIGHTS    4u
#define CMD_COMMIT_FW_WEIGHTS  5u
#define CMD_SET_INJ_EN         6u
#define CMD_REPLAY_UPLOAD       7u
#define CMD_REPLAY_CONFIG       8u
#define CMD_REPLAY_START        9u
#define CMD_REPLAY_ABORT        10u
#define CMD_SET_DEBUG           11u
#define CMD_REG_WRITE           12u  /* [5]=addr [6]=data -- raw reg_write(), bring-up only */
#define CMD_REG_READ            13u  /* [5]=addr -- raw reg_read(), result on UART, bring-up only */
#define CMD_REG_WRITE_BURST     14u  /* [5]=addr [6]=n [7..]=n data bytes -- raw reg_write_burst() */
#define CMD_WRITE_VERIFY_PULSE  15u  /* [5..7]=24-bit base addr (or 0 for default) -- PSRAM debug
                                      * write+read+compare entirely in C (no UDP/UART round trip,
                                      * microsecond-fast), pulses rffe_nss_en (J15) high for ~5us
                                      * on a real detected mismatch. Bring-up only (Open Risks
                                      * #72/#73): gives the scope/ILA a hardware trigger tied to a
                                      * *verified* failure instead of guessing at software timing.
                                      * rffe_nss_en is otherwise idle during no-AFE bench testing. */
#define CMD_LOOP_CONFIG         16u  /* [5..8] GAP_LEN BE u32, [9] {MOD_SYNC,RESEED,LOOP_EN} */
#define CMD_LOOP_START          17u  /* clear IRQs, enter soak mode, start looping replay */
#define CMD_LOOP_STOP           18u  /* abort replay, leave soak mode */
/* DDR sample store (DDR_REPLAY builds). Offsets are bytes from DDR_ADDR;
 * sample k of a capture at offset B lives at B + 2k as a LE halfword
 * {I[15:8],Q[7:0]}. Every DDR command is acknowledged (PKT_DDR_ACK on 5006)
 * so the host can run stop-and-wait uploads. */
#define CMD_DDR_WRITE           19u  /* [5..8] offset BE (4-aligned) [9..10] n samples BE
                                        (<= DDR_MAX_WR) [11..] n x {I,Q} */
#define CMD_DDR_CONFIG          20u  /* [5..8] offset BE [9..12] length samples BE
                                        [13..16] ring samples BE (0 = length) [17] {QUAD,STREAM,-,SRC} */
#define CMD_DDR_READ            21u  /* [5..8] offset BE [9..10] n bytes BE (<= 1024) */
#define CMD_DDR_STATUS          22u  /* ack only: DDR_STATUS + FETCHED on UART */
#define DDR_MAX_WR              700u
#define CMD_OUT_ARM             23u  /* [5..8] delay BE [9..10] len BE; arms capture at the
                                        next replay start; ack = PKT_DDR_ACK with OUT_STATUS */
#define CMD_OUT_READ            24u  /* [5..6] addr BE [7..8] n words BE (<= 350) */
#define CMD_TIMED_OPS           25u  /* [5]=n (1..TW_MAX), then n x 7 B {target u32 BE (INJ_SAMPLE_CNT),
                                      * op (0 write+readback, 1 read, 2 write only), addr, data}, sorted
                                      * by target; replaces any pending batch, except an all-zero-target
                                      * batch, which runs at once; acked with PKT_TW_ACK */
/* Blind block combining (BLIND_EN, 0x27[4]; planning/blind-combining-direction-2026-12-09.md).
 * The injector loop must already be configured (CMD_REPLAY_CONFIG/UPLOAD + CMD_LOOP_CONFIG). */
#define CMD_BLIND_CONFIG        26u  /* [5]=W syms [6]=flags {bit0 TACC_FILT} [7]=K blocks summed (1..8)
                                      * [8]=lag (1: W in the same gap, delay = 1 period; 2: pipelined,
                                      * delay = 2 periods) [9..10]=REPLAY_DELAY units of 64 samples BE.
                                      * flags bit1 NO_SHIFT: plain power iteration (no min-diag shift) */
#define CMD_BLIND_START         27u  /* enter blind mode, clear IRQs, start the injector loop */
#define CMD_BLIND_STOP          28u  /* stop the injector, leave blind mode (BLIND_EN=0) */
#define CMD_STIM_START          29u  /* start the injector loop only: NO host-SPI traffic and
                                      * no IRQ servicing, for an external host (RPi, SW0 up) */

/* -----------------------------------------------------------------------
 * Ethernet helpers (identical to AFE eval firmware)
 * ----------------------------------------------------------------------- */
#define ETH_ADDR_LEN    6
#define IP_ADDR_LEN     4
#define ETH_TYPE_ARP    0x0806u
#define ETH_TYPE_IPV4   0x0800u
#define ARP_OPER_REQ    0x0001u
#define ARP_OPER_REPLY  0x0002u
#define IPPROTO_ICMP    1u
#define IPPROTO_UDP     17u
#define ICMP_ECHO_REQ   8u
#define ICMP_ECHO_REPLY 0u
#define ETH_HDR_LEN     14u
#define IPV4_HDR_LEN    20u
#define UDP_HDR_LEN     8u
#define ARP_PKT_LEN     28u
#define MIN_ETH_LEN     60u

static u8 FpgaMac[ETH_ADDR_LEN] = FPGA_MAC;
static u8 FpgaIp[IP_ADDR_LEN]   = FPGA_IP;
static u8 HostIp[IP_ADDR_LEN]   = HOST_IP_DEFAULT;
static u8 HostMac[ETH_ADDR_LEN] = HOST_MAC_BCAST;

static XEmacLite EmacInst;
static XSpi     SpiInst;      /* axi_quad_spi_0 -> SX1257 front-ends */
static XSpi     SpiHost;      /* axi_quad_spi_1 -> trouper_top host-SPI slave */

static u8  RxBuf[XEL_MAX_FRAME_SIZE];
static u8  TxBuf[XEL_MAX_FRAME_SIZE];
static u32 udp_seq = 0;

static u16 be16r(const u8 *p) { return (u16)(((u16)p[0]<<8)|p[1]); }
static u32 be32r(const u8 *p) {
    return ((u32)p[0]<<24)|((u32)p[1]<<16)|((u32)p[2]<<8)|p[3];
}
static void be16w(u8 *p, u16 v) { p[0]=v>>8; p[1]=v&0xFF; }
static void be32w(u8 *p, u32 v) {
    p[0]=v>>24; p[1]=(v>>16)&0xFF; p[2]=(v>>8)&0xFF; p[3]=v&0xFF;
}

static u16 ip_cksum(const u8 *d, unsigned len) {
    u32 s=0; unsigned i;
    for(i=0;i+1<len;i+=2) s+=((u32)d[i]<<8)|d[i+1];
    if(len&1) s+=(u32)d[len-1]<<8;
    while(s>>16) s=(s&0xFFFF)+(s>>16);
    return (u16)~s;
}

static void eth_send(const u8 *f, unsigned len) {
    unsigned sl = (len < MIN_ETH_LEN) ? MIN_ETH_LEN : len;
    XEmacLite_Send(&EmacInst, (u8*)f, sl);
}

/* Build full Ethernet/IPv4/UDP frame into TxBuf[].
 * Returns pointer to payload start; writes headers up to that point. */
static u8 *udp_build_hdr(const u8 *dst_mac, const u8 *dst_ip,
                          u16 sport, u16 dport, u16 payload_len) {
    u8 *p = TxBuf;
    u16 ip_tot = (u16)(IPV4_HDR_LEN + UDP_HDR_LEN + payload_len);
    memcpy(p, dst_mac, ETH_ADDR_LEN); p += ETH_ADDR_LEN;
    memcpy(p, FpgaMac, ETH_ADDR_LEN); p += ETH_ADDR_LEN;
    be16w(p, ETH_TYPE_IPV4); p += 2;
    p[0]=0x45; p[1]=0;
    be16w(p+2, ip_tot);
    be16w(p+4, (u16)udp_seq);
    be16w(p+6, 0x4000);
    p[8]=64; p[9]=IPPROTO_UDP;
    be16w(p+10,0);
    memcpy(p+12, FpgaIp, IP_ADDR_LEN);
    memcpy(p+16, dst_ip, IP_ADDR_LEN);
    be16w(p+10, ip_cksum(p, IPV4_HDR_LEN));
    p += IPV4_HDR_LEN;
    be16w(p, sport); be16w(p+2, dport);
    be16w(p+4, (u16)(UDP_HDR_LEN+payload_len));
    be16w(p+6, 0);
    p += UDP_HDR_LEN;
    return p;
}

/* -----------------------------------------------------------------------
 * ARP / ICMP / host MAC learning
 * ----------------------------------------------------------------------- */
static void handle_arp(const u8 *rx, unsigned rlen) {
    const u8 *a = rx + ETH_HDR_LEN;
    u8 *ta = TxBuf + ETH_HDR_LEN;
    if (rlen < ETH_HDR_LEN+ARP_PKT_LEN) return;
    if (be16r(a)!=0x0001||be16r(a+2)!=0x0800) return;
    if (be16r(a+6)!=ARP_OPER_REQ) return;
    if (memcmp(a+24, FpgaIp, IP_ADDR_LEN)!=0) return;
    memcpy(HostMac, a+8, ETH_ADDR_LEN);
    memcpy(HostIp,  a+14, IP_ADDR_LEN);
    memcpy(TxBuf, a+8, ETH_ADDR_LEN);
    memcpy(TxBuf+6, FpgaMac, ETH_ADDR_LEN);
    be16w(TxBuf+12, ETH_TYPE_ARP);
    be16w(ta,0x0001); be16w(ta+2,0x0800);
    ta[4]=6; ta[5]=4; be16w(ta+6,ARP_OPER_REPLY);
    memcpy(ta+8, FpgaMac, ETH_ADDR_LEN); memcpy(ta+14, FpgaIp, IP_ADDR_LEN);
    memcpy(ta+18, a+8, ETH_ADDR_LEN);    memcpy(ta+24, a+14, IP_ADDR_LEN);
    xil_printf("ARP reply to %d.%d.%d.%d\r\n", a[14],a[15],a[16],a[17]);
    eth_send(TxBuf, ETH_HDR_LEN+ARP_PKT_LEN);
}

static void handle_icmp(const u8 *rx, unsigned rlen) {
    const u8 *ip = rx+ETH_HDR_LEN;
    unsigned ihl, tot, icml, txl;
    if (rlen < ETH_HDR_LEN+IPV4_HDR_LEN+8) return;
    if (memcmp(rx, FpgaMac, ETH_ADDR_LEN)!=0) return;
    if (be16r(rx+12)!=ETH_TYPE_IPV4||(ip[0]>>4)!=4) return;
    ihl=(ip[0]&0xF)*4; if(ip[9]!=IPPROTO_ICMP) return;
    if(memcmp(ip+16, FpgaIp, IP_ADDR_LEN)!=0) return;
    if(ip[ihl]!=ICMP_ECHO_REQ) return;
    tot=be16r(ip+2); icml=tot-ihl; txl=ETH_HDR_LEN+tot;
    memcpy(TxBuf, rx+6, ETH_ADDR_LEN); memcpy(TxBuf+6, FpgaMac, ETH_ADDR_LEN);
    be16w(TxBuf+12, ETH_TYPE_IPV4);
    u8 *tip=TxBuf+ETH_HDR_LEN; memcpy(tip, ip, tot);
    tip[8]=64; tip[9]=IPPROTO_ICMP;
    memcpy(tip+12, FpgaIp, IP_ADDR_LEN); memcpy(tip+16, ip+12, IP_ADDR_LEN);
    be16w(tip+10,0); be16w(tip+10, ip_cksum(tip, ihl));
    u8 *tic=tip+ihl; tic[0]=ICMP_ECHO_REPLY; tic[1]=0;
    be16w(tic+2,0); be16w(tic+2, ip_cksum(tic,icml));
    eth_send(TxBuf, txl);
}

/* -----------------------------------------------------------------------
 * Trouper host-SPI register access (axi_quad_spi_1 -> trouper_top spi_slave)
 * Frame format matches rtl-test/tb/tb_trouper_spi.v: command byte
 * {R/W#, addr[6:0]} followed by N data bytes, HOST_CS held low for the
 * whole burst (auto-increment address).
 * ----------------------------------------------------------------------- */
static void tw_service(void);   /* timed register ops, defined below */
static u8 soak_mode;            /* tentative definition; set by CMD_LOOP_START */

static void reg_write(u8 addr, u8 data) {
    u8 tx[2] = { (u8)(addr & 0x7Fu), data };
    XSpi_SetSlaveSelect(&SpiHost, 1u);
    XSpi_Transfer(&SpiHost, tx, NULL, 2);
}

static u8 reg_read(u8 addr) {
    u8 tx[2] = { (u8)(0x80u | (addr & 0x7Fu)), 0x00u };
    u8 rx[2] = { 0, 0 };
    XSpi_SetSlaveSelect(&SpiHost, 1u);
    XSpi_Transfer(&SpiHost, tx, rx, 2);
    return rx[1];
}

static void reg_write_burst(u8 addr, const u8 *data, u32 n) {
    u8 tx[1u + 16u];
    tx[0] = (u8)(addr & 0x7Fu);
    memcpy(&tx[1], data, n);
    XSpi_SetSlaveSelect(&SpiHost, 1u);
    XSpi_Transfer(&SpiHost, tx, NULL, 1u + n);
}

static void reg_read_burst(u8 addr, u8 *data, u32 n) {
    u8 tx[1u + 16u];
    u8 rx[1u + 16u];
    tx[0] = (u8)(0x80u | (addr & 0x7Fu));
    memset(&tx[1], 0, n);
    XSpi_SetSlaveSelect(&SpiHost, 1u);
    XSpi_Transfer(&SpiHost, tx, rx, 1u + n);
    memcpy(data, &rx[1], n);
}

/* -----------------------------------------------------------------------
 * Automatic fixed-point eigenvector MRC computation
 * ----------------------------------------------------------------------- */
#define EIGVEC_ITERS 8
#define EIGVEC_SCALE 12

static u32 timer_read(void) { return Xil_In32(TMR_TCR0); }

static void timer_init(void) {
    Xil_Out32(TMR_TCSR0, 0u);
    Xil_Out32(TMR_TLR0, 0u);
    Xil_Out32(TMR_TCSR0, TMR_CSR_LOAD);
    Xil_Out32(TMR_TCSR0, TMR_CSR_ENABLE);
}

static s32 read_s24(const u8 *p) {
    u32 v = ((u32)p[0] << 16) | ((u32)p[1] << 8) | p[2];
    if (v & 0x00800000u) v |= 0xFF000000u;
    return (s32)v;
}

static u32 read_u24(const u8 *p) {
    return ((u32)p[0] << 16) | ((u32)p[1] << 8) | p[2];
}

static u32 abs_s32(s32 v) {
    return (v < 0) ? (u32)(-(u32)v) : (u32)v;
}

/* Read the complete 0x40-0x6f matrix window. The SPI helper is deliberately
 * limited to 16 data bytes, so use three contiguous transactions. */
static void read_z_matrix(u8 z[Z_MATRIX_LEN]) {
    reg_read_burst(REG_Z_BASE +  0u, z +  0u, 16u);
    reg_read_burst(REG_Z_BASE + 16u, z + 16u, 16u);
    reg_read_burst(REG_Z_BASE + 32u, z + 32u, 16u);
}

static u32 read_n_acc(void) {
    u8 n[3];
    reg_read_burst(REG_N_ACC_HI, n, 3u);
    return ((u32)(n[0] & 0x03u) << 16) | ((u32)n[1] << 8) | n[2];
}

/* Compute from an already captured register window and return the 16-byte
 * big-endian Q1.15 shadow-bank image. Layout of z[] is exactly 0x40-0x6f. */
/* Z register window -> 16 values in compute order: r01 q01 r02 q02 r03 q03
 * r12 q12 r13 q13 r23 q23 (signed) then Zdiag 0..3 (unsigned). */
static void z_to_vals(const u8 z[Z_MATRIX_LEN], s32 v[16]) {
    int k;
    for (k = 0; k < 12; k++) v[k] = read_s24(z + 3 * k);
    for (k = 0; k < 4; k++)  v[12 + k] = (s32)read_u24(z + 0x24 + 3 * k);
}

static int compute_eigvec_vals(const s32 v[16], u8 weights[W_BANK_LEN], int shift);

static int compute_eigvec_weights(const u8 z[Z_MATRIX_LEN], u32 n_acc,
                                  u8 weights[W_BANK_LEN]) {
    s32 v[16];
    if (n_acc == 0u) return 0;
    z_to_vals(z, v);
    return compute_eigvec_vals(v, weights, 0);
}

/* shift != 0: subtract min(diag) * I before the power iteration. The
 * eigenvectors are unchanged, but when the noise floor dominates Z the top
 * two eigenvalues are nearly equal and 8 unshifted iterations barely leave
 * e0 (bench + host emulation 2026-12-09: SER 0.105 vs 0.008 exact at
 * -10 dB/branch, Rayleigh SF7); shifted, 8 iterations match the exact
 * eigenvector. Used by the blind path, which has no separate noise estimate. */
static int compute_eigvec_vals(const s32 v[16], u8 weights[W_BANK_LEN], int shift) {
    s32 r01, q01, r02, q02, r03, q03;
    s32 r12, q12, r13, q13, r23, q23;
    u32 zd0, zd1, zd2, zd3, mx = 1u, t;
    s16 d0, d1, d2, d3;
    s16 m01r, m01i, m02r, m02i, m03r, m03i;
    s16 m12r, m12i, m13r, m13i, m23r, m23i;
    s32 vr[4] = { 1 << EIGVEC_SCALE, 0, 0, 0 };
    s32 vi[4] = { 0, 0, 0, 0 };
    int sh = 0, iter, k;

    r01=v[0]; q01=v[1]; r02=v[2]; q02=v[3]; r03=v[4]; q03=v[5];
    r12=v[6]; q12=v[7]; r13=v[8]; q13=v[9]; r23=v[10]; q23=v[11];
    zd0=(u32)v[12]; zd1=(u32)v[13]; zd2=(u32)v[14]; zd3=(u32)v[15];
    if (shift) {
        u32 c = zd0;
        if (zd1 < c) c = zd1;
        if (zd2 < c) c = zd2;
        if (zd3 < c) c = zd3;
        zd0 -= c; zd1 -= c; zd2 -= c; zd3 -= c;
    }

#define UPD_ABS(x) do { t=abs_s32(x); if(t>mx) mx=t; } while(0)
    UPD_ABS(r01); UPD_ABS(q01); UPD_ABS(r02); UPD_ABS(q02);
    UPD_ABS(r03); UPD_ABS(q03); UPD_ABS(r12); UPD_ABS(q12);
    UPD_ABS(r13); UPD_ABS(q13); UPD_ABS(r23); UPD_ABS(q23);
#undef UPD_ABS
    if (zd0 > mx) mx = zd0;
    if (zd1 > mx) mx = zd1;
    if (zd2 > mx) mx = zd2;
    if (zd3 > mx) mx = zd3;
    if (mx <= 1u) return 0;

    { u32 tmp=mx, lim=(1u<<EIGVEC_SCALE)-1u; while(tmp>lim){tmp>>=1; sh++;} }
    d0=(s16)(zd0>>sh); d1=(s16)(zd1>>sh);
    d2=(s16)(zd2>>sh); d3=(s16)(zd3>>sh);
    m01r=(s16)(r01>>sh); m01i=(s16)(q01>>sh);
    m02r=(s16)(r02>>sh); m02i=(s16)(q02>>sh);
    m03r=(s16)(r03>>sh); m03i=(s16)(q03>>sh);
    m12r=(s16)(r12>>sh); m12i=(s16)(q12>>sh);
    m13r=(s16)(r13>>sh); m13i=(s16)(q13>>sh);
    m23r=(s16)(r23>>sh); m23i=(s16)(q23>>sh);

    for (iter=0; iter<EIGVEC_ITERS; iter++) {
        s32 wr[4], wi[4]; u32 wmx=1u; int sh2=0;
        tw_service();   /* keep timed ops on time during the ~ms compute */
        wr[0]=(s32)d0*vr[0]+(s32)m01r*vr[1]-(s32)m01i*vi[1]+(s32)m02r*vr[2]-(s32)m02i*vi[2]+(s32)m03r*vr[3]-(s32)m03i*vi[3];
        wi[0]=(s32)d0*vi[0]+(s32)m01r*vi[1]+(s32)m01i*vr[1]+(s32)m02r*vi[2]+(s32)m02i*vr[2]+(s32)m03r*vi[3]+(s32)m03i*vr[3];
        wr[1]=(s32)m01r*vr[0]+(s32)m01i*vi[0]+(s32)d1*vr[1]+(s32)m12r*vr[2]-(s32)m12i*vi[2]+(s32)m13r*vr[3]-(s32)m13i*vi[3];
        wi[1]=(s32)m01r*vi[0]-(s32)m01i*vr[0]+(s32)d1*vi[1]+(s32)m12r*vi[2]+(s32)m12i*vr[2]+(s32)m13r*vi[3]+(s32)m13i*vr[3];
        wr[2]=(s32)m02r*vr[0]+(s32)m02i*vi[0]+(s32)m12r*vr[1]+(s32)m12i*vi[1]+(s32)d2*vr[2]+(s32)m23r*vr[3]-(s32)m23i*vi[3];
        wi[2]=(s32)m02r*vi[0]-(s32)m02i*vr[0]+(s32)m12r*vi[1]-(s32)m12i*vr[1]+(s32)d2*vi[2]+(s32)m23r*vi[3]+(s32)m23i*vr[3];
        wr[3]=(s32)m03r*vr[0]+(s32)m03i*vi[0]+(s32)m13r*vr[1]+(s32)m13i*vi[1]+(s32)m23r*vr[2]+(s32)m23i*vi[2]+(s32)d3*vr[3];
        wi[3]=(s32)m03r*vi[0]-(s32)m03i*vr[0]+(s32)m13r*vi[1]-(s32)m13i*vr[1]+(s32)m23r*vi[2]-(s32)m23i*vr[2]+(s32)d3*vi[3];
        for(k=0;k<4;k++){t=abs_s32(wr[k]);if(t>wmx)wmx=t;t=abs_s32(wi[k]);if(t>wmx)wmx=t;}
        {u32 tmp=wmx;while(tmp>(1u<<EIGVEC_SCALE)){tmp>>=1;sh2++;}}
        for(k=0;k<4;k++){vr[k]=wr[k]>>sh2;vi[k]=wi[k]>>sh2;}
    }

    mx=1u;
    for(k=0;k<4;k++){t=abs_s32(vr[k]);if(t>mx)mx=t;t=abs_s32(vi[k]);if(t>mx)mx=t;}
    for(k=0;k<4;k++){
        s16 re=(s16)((vr[k]*32767)/(s32)mx);
        s16 im=(s16)((-vi[k]*32767)/(s32)mx);
        weights[4*k+0]=(u8)((u16)re>>8); weights[4*k+1]=(u8)re;
        weights[4*k+2]=(u8)((u16)im>>8); weights[4*k+3]=(u8)im;
    }
    return 1;
}

static void handle_training_done(void) {
    u8 z[Z_MATRIX_LEN], weights[W_BANK_LEN];
    u32 total_start=timer_read(), compute_start, compute_ticks, total_ticks;
    u32 n_acc=read_n_acc();
    tw_service();
    read_z_matrix(z);
    tw_service();
    compute_start=timer_read();
    if (!compute_eigvec_weights(z,n_acc,weights)) {
        mrc_bench_n_acc = n_acc;
        mrc_bench_state = 2u; /* IRQ observed, but empty training matrix. */
        xil_printf("MRC: skipped (N_ACC=%u or empty Z)\r\n",(unsigned)n_acc);
        return;
    }
    compute_ticks=timer_read()-compute_start;
    reg_write_burst(REG_W_BANK_BASE,weights,W_BANK_LEN);
    reg_write(REG_WGT_CTRL,0x01u);
    total_ticks=timer_read()-total_start;
    mrc_bench_n_acc = n_acc;
    mrc_bench_compute_ticks = compute_ticks;
    mrc_bench_total_ticks = total_ticks;
    mrc_bench_state = 1u;
    tw_service();
    if (!soak_mode) xil_printf("MRC: N_ACC=%u compute=%u cyc (%u us) total=%u cyc (%u us)\r\n",
               (unsigned)n_acc,(unsigned)compute_ticks,(unsigned)(compute_ticks/100u),
               (unsigned)total_ticks,(unsigned)(total_ticks/100u));
}

#if MRC_BENCH_SELF_TRIGGER
static void run_mrc_bench_synthetic(void) {
    /* Deterministic 4x4 Hermitian matrix with distinct diagonal terms. This
     * exercises the exact MicroBlaze eigenvector code without depending on the
     * host-SPI register transport or RF inputs. */
    u8 z[Z_MATRIX_LEN] = {0};
    u8 weights[W_BANK_LEN];
    u32 total_start, compute_start, compute_ticks, total_ticks;
    u32 n_acc = 1024u;

    /* Diagonal terms: 0x001400, 0x001200, 0x001000, 0x000E00. */
    z[0x24u] = 0x00u; z[0x25u] = 0x14u; z[0x26u] = 0x00u;
    z[0x27u] = 0x00u; z[0x28u] = 0x12u; z[0x29u] = 0x00u;
    z[0x2Au] = 0x00u; z[0x2Bu] = 0x10u; z[0x2Cu] = 0x00u;
    z[0x2Du] = 0x00u; z[0x2Eu] = 0x0Eu; z[0x2Fu] = 0x00u;

    total_start = timer_read();
    compute_start = timer_read();
    if (!compute_eigvec_weights(z, n_acc, weights)) {
        mrc_bench_n_acc = 0u;
        mrc_bench_state = 2u;
        return;
    }
    compute_ticks = timer_read() - compute_start;
    total_ticks = timer_read() - total_start;
    mrc_bench_n_acc = n_acc;
    mrc_bench_compute_ticks = compute_ticks;
    mrc_bench_total_ticks = total_ticks;
    mrc_bench_state = 1u;
}
#endif

static void service_training_irq(void) {
    u8 irq=reg_read(REG_IRQ_STATUS);
    if (irq & IRQ_TRAINING_DONE) {
        handle_training_done();
        reg_write(REG_IRQ_CLEAR,IRQ_TRAINING_DONE);
    }
}

/* -----------------------------------------------------------------------
 * UDP: send DSP status packet (port 5006)
 * ----------------------------------------------------------------------- */
typedef struct {
    u32 seq;
    u8  packet_status;   /* PACKET_STATUS (0x1C) */
    u8  sc_dbg_flags;    /* SC_DBG_FLAGS (0x26) */
    u8  irq_status;      /* IRQ_STATUS (0x02), cleared after read */
    u8  reserved;
    u8  w_bank[W_BANK_LEN];   /* 0x30-0x3F, raw big-endian int16 pairs */
    u8  zdiag[ZDIAG_LEN];     /* 0x64-0x6F, 4 x 24-bit big-endian */
    u32 inj_status;
    u32 replay_status;
} dsp_status_t;

static void send_status_pkt(void) {
    dsp_status_t s;
    s.seq           = udp_seq;
    s.packet_status = reg_read(REG_PACKET_STATUS);
    s.sc_dbg_flags  = reg_read(REG_SC_DBG_FLAGS);
    s.irq_status    = reg_read(REG_IRQ_STATUS);
    s.reserved      = 0;
    reg_read_burst(REG_W_BANK_BASE, s.w_bank, W_BANK_LEN);
    reg_read_burst(REG_ZDIAG_BASE,  s.zdiag,  ZDIAG_LEN);
    s.inj_status     = INJ_RD(INJ_STATUS);
    s.replay_status  = INJ_RD(INJ_REPLAY_STAT);

    /* Ack any sticky IRQ bits we just observed */
    if (s.irq_status) reg_write(REG_IRQ_CLEAR, s.irq_status);

    u16 payload_len = (u16)(12u + sizeof(dsp_status_t));
    u8 *p = udp_build_hdr(HostMac, HostIp, UDP_SPORT, UDP_STATUS_PORT, payload_len);
    be32w(p, MAGIC_DATA); p[4]=PKT_STATUS; p[5]=0;
    be16w(p+6, 1); be32w(p+8, udp_seq);
    p += 12;
    memcpy(p, &s, sizeof(s));
    udp_seq++;
    eth_send(TxBuf, (unsigned)(p - TxBuf + sizeof(dsp_status_t)));

    if (s.irq_status & IRQ_CORR_LOCK)
        xil_printf("[IRQ] CORR_LOCK\r\n");
    if (s.irq_status & IRQ_TRAINING_DONE)
        xil_printf("[IRQ] TRAINING_DONE\r\n");
    if (s.irq_status & IRQ_W_MISSED_PACKET)
        xil_printf("[IRQ] W_MISSED_PACKET\r\n");
    if (s.irq_status & IRQ_PACKET_DONE)
        xil_printf("[IRQ] PACKET_DONE\r\n");
    if (s.irq_status & IRQ_NOISE_READY)
        xil_printf("[IRQ] NOISE_READY\r\n");
}

/* -----------------------------------------------------------------------
 * Mode A loop soak (2026-12-07). While soak_mode is set the injector loops
 * one BRAM capture forever and every IRQ_STATUS event becomes one UDP record
 * (port 5006, type PKT_SOAK), so the host can check that every pass after
 * the first is identical: SC_LOCK_SNAP/SC_FIRST_HIT advance by exactly one
 * pass length, and Z/N_ACC/W/status repeat bit-for-bit. This is the only
 * IRQ consumer in soak mode (the periodic status snapshot would otherwise
 * read-and-clear IRQ_STATUS and race it).
 * ----------------------------------------------------------------------- */
static u8  soak_mode = 0;
static u32 soak_seq  = 0;

typedef struct {
    u32 soak_seq;        /* record number since CMD_LOOP_START */
    u32 loop_count;      /* INJ_LOOP_COUNT when the event was serviced */
    u32 sample_count;    /* INJ_SAMPLE_CNT when the event was serviced */
    u8  irq;             /* IRQ_STATUS bits handled by this record */
    u8  packet_status;   /* PACKET_STATUS (0x1C) */
    u8  sc_dbg_flags;    /* SC_DBG_FLAGS (0x26) */
    u8  inj_status;      /* INJ_STATUS (bit 2 = underrun) */
    u8  sc_first_hit[4]; /* valid when irq & CORR_LOCK */
    u8  sc_lock_snap[4]; /* valid when irq & CORR_LOCK */
    u8  n_acc[3];        /* valid when irq & TRAINING_DONE */
    u8  pad;
    u8  z[Z_MATRIX_LEN]; /* valid when irq & TRAINING_DONE (0x40-0x6F) */
    u8  w_bank[W_BANK_LEN]; /* valid when irq & PACKET_DONE */
} soak_rec_t;

/* -----------------------------------------------------------------------
 * Timed register ops (2026-12-08, register-write fuzzing). The host queues up
 * to TW_MAX trouper register writes/reads, each fired when the injector's
 * free-running sample counter reaches its target, so a write can be placed at
 * a chosen point of a looped packet (lock, training window, replay, gap...).
 * Main-loop polling: typical latency a few samples; the ack reports the
 * counter value actually seen just before each op so late ops are visible.
 * ----------------------------------------------------------------------- */
#define TW_MAX 12u
typedef struct { u32 target, actual, loop; u8 op, addr, data, rb; } tw_op_t;
static tw_op_t tw[TW_MAX];
static u8 tw_n = 0, tw_i = 0;

static void tw_exec(tw_op_t *o) {
    o->actual = INJ_RD(INJ_SAMPLE_CNT);
    o->loop   = INJ_RD(INJ_LOOP_COUNT);
    if (o->op == 1u)      o->rb = reg_read(o->addr);
    else {
        reg_write(o->addr, o->data);
        o->rb = (o->op == 0u) ? reg_read(o->addr) : 0u;
    }
}

static void tw_send(const tw_op_t *ops, u8 n) {
    u8 i, *p = udp_build_hdr(HostMac, HostIp, UDP_SPORT, UDP_STATUS_PORT, (u16)(8u + 16u * n));
    be32w(p, MAGIC_DATA); p[4] = PKT_TW_ACK; p[5] = n; p[6] = 0; p[7] = 0;
    for (i = 0; i < n; ++i) {
        u8 *e = p + 8u + 16u * i;
        be32w(e, ops[i].target); be32w(e + 4, ops[i].actual); be32w(e + 8, ops[i].loop);
        e[12] = ops[i].op; e[13] = ops[i].addr; e[14] = ops[i].data; e[15] = ops[i].rb;
    }
    eth_send(TxBuf, (unsigned)(p - TxBuf + 8u + 16u * n));
}

static void tw_service(void) {
    while (tw_i < tw_n) {
        tw_op_t *o = &tw[tw_i];
        if ((s32)(INJ_RD(INJ_SAMPLE_CNT) - o->target) < 0) return;
        tw_exec(o);
        tw_i++;
    }
    if (tw_n) {
        tw_send(tw, tw_n);
        tw_n = 0; tw_i = 0;
    }
}

static void soak_service(void) {
    soak_rec_t r;
    u8 irq = reg_read(REG_IRQ_STATUS);
    if (!irq) return;
    memset(&r, 0, sizeof(r));
    r.soak_seq     = soak_seq++;
    r.loop_count   = INJ_RD(INJ_LOOP_COUNT);
    r.sample_count = INJ_RD(INJ_SAMPLE_CNT);
    r.irq          = irq;
    r.packet_status = reg_read(REG_PACKET_STATUS);
    r.sc_dbg_flags = reg_read(REG_SC_DBG_FLAGS);
    r.inj_status   = (u8)INJ_RD(INJ_STATUS);
    if (irq & IRQ_CORR_LOCK) {
        reg_read_burst(REG_SC_FIRST_HIT, r.sc_first_hit, 4);
        reg_read_burst(REG_SC_LOCK_SNAP, r.sc_lock_snap, 4);
    }
    if (irq & IRQ_TRAINING_DONE) {
        reg_read_burst(REG_N_ACC_HI, r.n_acc, 3);
        read_z_matrix(r.z);   /* reg_read_burst is capped at 16 bytes */
    }
    if (irq & IRQ_PACKET_DONE)
        reg_read_burst(REG_W_BANK_BASE, r.w_bank, W_BANK_LEN);
    reg_write(REG_IRQ_CLEAR, irq);
    /* Same automatic MRC weight path as normal operation. */
    if (irq & IRQ_TRAINING_DONE)
        handle_training_done();

    u16 payload_len = (u16)(12u + sizeof(soak_rec_t));
    u8 *p = udp_build_hdr(HostMac, HostIp, UDP_SPORT, UDP_STATUS_PORT, payload_len);
    be32w(p, MAGIC_DATA); p[4]=PKT_SOAK; p[5]=0;
    be16w(p+6, 1); be32w(p+8, udp_seq);
    p += 12;
    memcpy(p, &r, sizeof(r));
    udp_seq++;
    eth_send(TxBuf, (unsigned)(p - TxBuf + sizeof(soak_rec_t)));
}

/* -----------------------------------------------------------------------
 * Blind block combining (2026-12-09). BLIND_EN runs training_acc on a free
 * grid of (W+1)-symbol periods: W symbols accumulated, TRAINING_DONE + IRQ,
 * then a 1-symbol gap before the next period re-zeroes Z, so Z must be read
 * inside the gap. TRAINING_STATUS.DONE (0x20[0]) stays 1 for exactly that
 * gap, so reading it after the critical SPI work is an exact in-gap check.
 * PSRAM replays continuously at REPLAY_DELAY x 64 samples behind live:
 *   lag 1: delay = 1 period, the replay of block k starts at the end of its
 *          own gap -> read Z, compute and write W all inside the gap;
 *   lag 2: delay = 2 periods, the replay of block k starts at the end of the
 *          NEXT block's gap -> in each gap write the W computed last period,
 *          then read Z; the compute has a whole period.
 * W is the eigenvector of the sum of the last K blocks' Z (sliding window).
 * One PKT_BLIND record per block; the periodic status snapshot is off
 * (it would read-and-clear IRQ_STATUS).
 * ----------------------------------------------------------------------- */
#define BLIND_KMAX 8u
static u8  blind_mode = 0, blind_win = 8, blind_filt = 1, blind_k = 8, blind_lag = 2, blind_shift = 1;
static u16 blind_delay = 0;
static u32 blind_seq = 0;
static s32 blind_ring[BLIND_KMAX][16];
static u8  blind_ring_n = 0, blind_ring_i = 0;
static u8  blind_w_pend[W_BANK_LEN], blind_have_pend = 0;

typedef struct {
    u32 seq;
    u32 s_irq;           /* INJ_SAMPLE_CNT when the IRQ was seen */
    u32 s_crit;          /* ... after the in-gap SPI work (Z read [+ W write]) */
    u32 s_w;             /* ... after this record's W write (0 = none) */
    u32 t_crit;          /* timer ticks (10 ns) IRQ seen -> critical work done */
    u32 t_compute;       /* timer ticks spent in the eigenvector */
    u32 loop_count;      /* INJ_LOOP_COUNT */
    u8  irq;             /* IRQ_STATUS seen */
    u8  st_crit;         /* TRAINING_STATUS after the critical work ([0]=still in gap) */
    u8  st_w;            /* TRAINING_STATUS after the W write (lag 1) */
    u8  flags;           /* [0] compute ok [1] W written [2] ring full */
    u8  n_acc[3];
    u8  pad;
    u8  z[Z_MATRIX_LEN]; /* this block's raw Z window 0x40-0x6F */
    u8  w[W_BANK_LEN];   /* W written in this record (lag 1) or computed (lag 2) */
} blind_rec_t;

static void blind_send(const blind_rec_t *r) {
    u8 *p = udp_build_hdr(HostMac, HostIp, UDP_SPORT, UDP_STATUS_PORT,
                          (u16)(12u + sizeof(blind_rec_t)));
    be32w(p, MAGIC_DATA); p[4] = PKT_BLIND; p[5] = 0;
    be16w(p + 6, 1); be32w(p + 8, udp_seq);
    memcpy(p + 12, r, sizeof(*r));
    udp_seq++;
    eth_send(TxBuf, (unsigned)(p + 12 - TxBuf + sizeof(blind_rec_t)));
}

/* External-host mode (CMD_STIM_START): the RPi owns the chip SPI, so the
 * firmware only timestamps each rising edge of the chip IRQ seen on the
 * axi_gpio_irq input (no SPI) and sends a PKT_BLIND record with seq + s_irq
 * (flags 0x80) -- the PC uses it to locate the block grid / W switches. */
#ifndef XPAR_AXI_GPIO_IRQ_BASEADDR
  #define XPAR_AXI_GPIO_IRQ_BASEADDR 0x40010000u
#endif
static u8 stim_ext = 0, stim_irq_prev = 0;
static void stim_irq_service(void) {
    u8 lvl = (u8)(Xil_In32(XPAR_AXI_GPIO_IRQ_BASEADDR) & 1u);
    if (lvl && !stim_irq_prev) {
        blind_rec_t r;
        memset(&r, 0, sizeof(r));
        r.s_irq = INJ_RD(INJ_SAMPLE_CNT);
        r.seq = blind_seq++;
        r.loop_count = INJ_RD(INJ_LOOP_COUNT);
        r.flags = 0x80u;
        blind_send(&r);
    }
    stim_irq_prev = lvl;
}

static void blind_service(void) {
    blind_rec_t r;
    u32 t0, tc;
    s32 v[16], sum[16];
    u8 irq = reg_read(REG_IRQ_STATUS);
    int k, j, ok;
    if (!(irq & IRQ_TRAINING_DONE)) return;
    t0 = timer_read();
    memset(&r, 0, sizeof(r));
    r.seq = blind_seq++;
    r.s_irq = INJ_RD(INJ_SAMPLE_CNT);
    r.irq = irq;
    if (blind_lag == 2u && blind_have_pend) {      /* deadline: this gap */
        reg_write_burst(REG_W_BANK_BASE, blind_w_pend, W_BANK_LEN);
        r.flags |= 2u;
    }
    reg_read_burst(REG_N_ACC_HI, r.n_acc, 3);
    read_z_matrix(r.z);
    r.st_crit = reg_read(REG_TRAINING_STATUS);
    r.s_crit = INJ_RD(INJ_SAMPLE_CNT);
    r.t_crit = timer_read() - t0;
    reg_write(REG_IRQ_CLEAR, IRQ_TRAINING_DONE);

    z_to_vals(r.z, v);
    memcpy(blind_ring[blind_ring_i], v, sizeof(v));
    blind_ring_i = (u8)((blind_ring_i + 1u) % blind_k);
    if (blind_ring_n < blind_k) blind_ring_n++;
    if (blind_ring_n == blind_k) r.flags |= 4u;
    memset(sum, 0, sizeof(sum));
    for (j = 0; j < blind_ring_n; j++)
        for (k = 0; k < 16; k++) sum[k] += blind_ring[j][k];
    tc = timer_read();
    ok = compute_eigvec_vals(sum, r.w, blind_shift);
    r.t_compute = timer_read() - tc;
    if (ok) {
        r.flags |= 1u;
        if (blind_lag == 1u) {
            reg_write_burst(REG_W_BANK_BASE, r.w, W_BANK_LEN);
            r.s_w = INJ_RD(INJ_SAMPLE_CNT);
            r.st_w = reg_read(REG_TRAINING_STATUS);
            r.flags |= 2u;
        } else {
            memcpy(blind_w_pend, r.w, W_BANK_LEN);
            blind_have_pend = 1;
        }
    }
    r.loop_count = INJ_RD(INJ_LOOP_COUNT);
    blind_send(&r);
}

/* psram_buf_ctrl latches the replay offset when BLIND_EN rises, so the
 * delay MUST be written before 0x27[4] (and restored only after it clears).
 *
 * TACC_FILT (0x27[5]) and BW_CFG feed the training multiplier, which the
 * signoff SDC times as a 3-cycle path (training_operand). RX_HOLD does not
 * stop the accumulator while BLIND_EN is set, so change TACC_FILT only while
 * BLIND_EN is 0 and the accumulator has drained (>= 64 clocks, 2 us), never
 * in the same write that sets or clears BLIND_EN (Firmware Spec 3a). */
static void blind_set(u8 en) {
    u8 cfg = reg_read(REG_TACC_CFG);
    u8 filt = (en && blind_filt) ? 0x20u : 0u;
    reg_write(REG_RX_HOLD, 0x01u);
    reg_write(REG_TACC_CFG, (u8)(cfg & ~0x10u));            /* 1. BLIND_EN off, filter unchanged */
    usleep(2);                                              /*    accumulator drains */
    reg_write(REG_TACC_CFG, (u8)((blind_win & 0x0Fu) | filt)); /* 2. filter/window, blind still off */
    if (en) {
        reg_write(REG_REPLAY_DELAY_LO, (u8)(blind_delay & 0xFFu));
        reg_write(REG_REPLAY_DELAY_HI, (u8)(blind_delay >> 8));
        reg_write(REG_TACC_CFG, (u8)((blind_win & 0x0Fu) | filt | 0x10u)); /* 3. BLIND_EN on, filter unchanged */
    }
    if (!en) {  /* back to the packet-mode default margin (1500 samples) */
        reg_write(REG_REPLAY_DELAY_LO, 0xDCu);
        reg_write(REG_REPLAY_DELAY_HI, 0x05u);
    }
    reg_write(REG_RX_HOLD, 0x00u);
}

/* -----------------------------------------------------------------------
 * Handle inject packet: host -> FPGA samples for the axi_inj_ctrl FIFO
 * (fpga_dsp_wrap's SD-modulator injection path -- see file header)
 * ----------------------------------------------------------------------- */
static void handle_inject_pkt(const u8 *payload, unsigned plen) {
    u32 n_samples, i;
    const u8 *sp;

    if (plen < 8) return;
    if (be32r(payload) != MAGIC_INJECT) return;
    n_samples = be32r(payload+4);
    if (n_samples > MAX_INJ_SAMPLES) n_samples = MAX_INJ_SAMPLES;
    if (plen < 8u + n_samples*8u) return;

    sp = payload + 8;
    for (i=0; i<n_samples; i++) {
        /* Wait if FIFO full (back-pressure) */
        u32 timeout = 100000;
        while ((INJ_RD(INJ_STATUS) & INJ_STATUS_FIFO_FULL) && --timeout);

        /* Write {i0,q0,i1,q1} to INJ_LO, then {i2,q2,i3,q3} to INJ_HI.
         * INJ_HI write pushes the 64-bit entry into the FIFO. */
        u32 lo = ((u32)(u8)sp[0]<<24)|((u32)(u8)sp[1]<<16)|
                 ((u32)(u8)sp[2]<<8) |(u8)sp[3];
        u32 hi = ((u32)(u8)sp[4]<<24)|((u32)(u8)sp[5]<<16)|
                 ((u32)(u8)sp[6]<<8) |(u8)sp[7];
        INJ_WR(INJ_LO, lo);
        INJ_WR(INJ_HI, hi);
        sp += 8;
    }
    xil_printf("INJ: pushed %u samples\r\n", (unsigned)n_samples);
}

/* -----------------------------------------------------------------------
 * DDR sample store helpers
 * ----------------------------------------------------------------------- */
/* DDR_STATUS.underrun is clear-on-read: read it exactly once per ack. */
static void send_ddr_ack_st(u8 cmd, u32 off, u32 st, u16 err) {
    u8 *p = udp_build_hdr(HostMac, HostIp, UDP_SPORT, UDP_STATUS_PORT, 16u);
    be32w(p, MAGIC_DATA); p[4] = PKT_DDR_ACK; p[5] = cmd;
    be32w(p + 6, off); be32w(p + 10, st); be16w(p + 14, err);
    eth_send(TxBuf, (unsigned)(p - TxBuf + 16u));
}
static void send_ddr_ack(u8 cmd, u32 off, u16 err) {
    u8 *p = udp_build_hdr(HostMac, HostIp, UDP_SPORT, UDP_STATUS_PORT, 16u);
    be32w(p, MAGIC_DATA); p[4] = PKT_DDR_ACK; p[5] = cmd;
    be32w(p + 6, off); be32w(p + 10, INJ_RD(INJ_DDR_STATUS) & ~2u); be16w(p + 14, err);
    eth_send(TxBuf, (unsigned)(p - TxBuf + 16u));
}

/* With DDR_SRC set, (re)arm the reader so it flushes and prefetches from
 * sample 0 before the pacer's first pop. No-op for BRAM replay. */
static void ddr_arm_if_src(void) {
    u32 c = INJ_RD(INJ_DDR_CTRL);
    u32 t = 100000;
    if (!(c & 1u)) return;
    INJ_WR(INJ_DDR_CTRL, c & ~2u);
    INJ_WR(INJ_DDR_CTRL, c | 2u);
    while ((((INJ_RD(INJ_DDR_STATUS) >> 8) & 0xFFu) < 8u) && --t) ;
    if (!t) xil_printf("DDR: arm timeout, status=0x%08X\r\n", (unsigned)INJ_RD(INJ_DDR_STATUS));
}

/* -----------------------------------------------------------------------
 * Handle control packet (UDP port 5008)
 * ----------------------------------------------------------------------- */
static void handle_control_pkt(const u8 *payload, unsigned plen) {
    u8 cmd;
    if (plen < 5) return;
    if (be32r(payload) != MAGIC_CONTROL) return;
    cmd = payload[4];

    switch (cmd) {
    case CMD_SET_SF: {
        u8 val = payload[5] & 0xFu;
        if (val < 7u || val > 12u) val = DEFAULT_SF;
        reg_write(REG_SF_CFG, val);
        xil_printf("CTRL: SF=%u\r\n", (unsigned)val);
        break;
    }

    case CMD_SET_SC_THR: {
        if (plen < 9) { xil_printf("CTRL: SET_SC_THR short (%u B), ignored\r\n", plen); return; }
        u16 thr  = be16r(payload+6) & 0x0FFFu;
        u8  hits = payload[8] & 0x3u;
        if (hits == 0u) hits = 1u;
        reg_write(REG_SC_THR_HI, (u8)(thr >> 8));
        reg_write(REG_SC_THR_LO, (u8)(thr & 0xFF));
        reg_write(REG_SC_HITS_REQ, hits);
        xil_printf("CTRL: sc_thr=0x%03X hits=%u\r\n",
                   (unsigned)thr, (unsigned)hits);
        break;
    }

    case CMD_SET_BW: {
        u8 bw_sel = payload[5] & 0x1u;  /* 0=250 kHz, 1=125 kHz */
        reg_write(REG_BW_CFG, bw_sel);
        xil_printf("CTRL: bw_sel=%u\r\n", (unsigned)bw_sel);
        break;
    }

    case CMD_LOAD_FW_WEIGHTS: {
        /* Payload[5..20]: W_0_re,W_0_im,...,W_3_re,W_3_im (4x2xint16 BE) ==
         * 16 bytes, written directly into the 0x30-0x3F shadow bank. */
        if (plen < 5u + W_BANK_LEN) return;
        reg_write_burst(REG_W_BANK_BASE, payload+5, W_BANK_LEN);
        xil_printf("CTRL: fw weights loaded\r\n");
        break;
    }

    case CMD_COMMIT_FW_WEIGHTS:
        reg_write(REG_WGT_CTRL, 0x01u);   /* W1P */
        xil_printf("CTRL: fw weights committed\r\n");
        break;

    case CMD_SET_INJ_EN: {
        u32 en = payload[5] & 0x1u;
        INJ_WR(INJ_CTRL, en);
        xil_printf("CTRL: inj_en=%u (%s)\r\n", (unsigned)en,
                   en ? "injected samples -> hw_iq" : "real SX1257 pins -> hw_iq");
        break;
    }

    case CMD_REPLAY_UPLOAD: {
        /* [5..6] start address, [7] count, [8..] repeated signed {I,Q}.
         * This preloads BRAM before a run; it is intentionally not a
         * real-time sample-streaming interface. */
        u32 addr, n, i;
        if (plen < 8u) return;
        addr = be16r(payload + 5);
        n = payload[7];
        if (n == 0u || n > 128u || plen < 8u + 2u*n) return;
        INJ_WR(INJ_CAP_ADDR, addr);
        for (i = 0; i < n; ++i)
            INJ_WR(INJ_CAP_DATA, ((u32)payload[8u+2u*i] << 8) | payload[9u+2u*i]);
        break;
    }

    case CMD_REPLAY_CONFIG: {
        /* [5..6] length, [7..8] seed, 4x {I,Q} Q1.15 BE, 4 noise bytes. */
        u32 i;
        if (plen < 29u) return;
        INJ_WR(INJ_CAP_LENGTH, be16r(payload + 5));
        INJ_WR(INJ_NOISE_SEED, be16r(payload + 7));
        for (i = 0; i < 4; ++i) {
            u32 off = 9u + 4u*i;
            INJ_WR(INJ_COEFF(i), ((u32)be16r(payload + off) << 16) |
                                      be16r(payload + off + 2));
            INJ_WR(INJ_NOISE(i), payload[25u+i]);
        }
        xil_printf("CTRL: replay configured len=%u\r\n", (unsigned)be16r(payload+5));
        break;
    }

    case CMD_REPLAY_START:
        INJ_WR(INJ_CTRL, 0u);  /* exclusive with the preserved live-FIFO mode */
        INJ_WR(INJ_REPLAY_CTRL, 2u);
        ddr_arm_if_src();
        INJ_WR(INJ_REPLAY_CTRL, 1u);
        xil_printf("CTRL: replay start\r\n");
        break;

    case CMD_REPLAY_ABORT:
        INJ_WR(INJ_REPLAY_CTRL, 2u);
        xil_printf("CTRL: replay abort\r\n");
        break;

    case CMD_SET_DEBUG:
        /* [5] DBG_CTRL0 -> dedicated DBG0, [6] DBG_CTRL1 -> shared DBG1/IRQ.
         * Each is {EN,GROUP[2:0],ANT[1:0],SEL[1:0]}; see debug_probe_mux.
         * The core rejects these writes only while packet_active, so this is
         * safe during acquisition/replay bring-up. */
        if (plen < 7u) return;
        reg_write(REG_DBG_CTRL0, payload[5]);
        reg_write(REG_DBG_CTRL1, payload[6]);
        xil_printf("CTRL: debug ctrl0=0x%02X ctrl1=0x%02X\r\n",
                   (unsigned)payload[5], (unsigned)payload[6]);
        break;

    case CMD_REG_WRITE: {
        /* Bring-up only: raw single-byte reg_write, same driver path (real
         * axi_quad_spi_1 -> spi_slave -> reg_bank) as every other command
         * here -- unlike the JTAG-to-AXI register-poke harness used for the
         * Risk #72 investigation, this goes through firmware's own FIFO
         * handling. Used to sweep PSRAM_RD_TRIM (0x7A) and exercise the
         * debug write/read-back port (0x72-0x79) without JTAG. */
        if (plen < 7u) return;
        reg_write(payload[5], payload[6]);
        xil_printf("REGW: 0x%02X <= 0x%02X\r\n",
                   (unsigned)payload[5], (unsigned)payload[6]);
        break;
    }

    case CMD_REG_READ: {
        u8 v;
        if (plen < 6u) return;
        v = reg_read(payload[5]);
        xil_printf("REGR: 0x%02X => 0x%02X\r\n", (unsigned)payload[5], (unsigned)v);
        break;
    }

    case CMD_REG_WRITE_BURST: {
        u8 n;
        if (plen < 7u) return;
        n = payload[6];
        if (n == 0u || n > 16u || plen < 7u + n) return;
        reg_write_burst(payload[5], payload + 7, n);
        xil_printf("REGWB: 0x%02X <= %u bytes\r\n", (unsigned)payload[5], (unsigned)n);
        break;
    }

    case CMD_WRITE_VERIFY_PULSE: {
        static const u8 pattern[8] = {0xA5,0x5A,0xDE,0xAD,0xBE,0xEF,0x10,0x27};
        u32 base, to, i;
        u8 got[8], mismatch;

        if (plen < 8u) return;
        base = ((u32)payload[5] << 16) | ((u32)payload[6] << 8) | payload[7];

        reg_write(REG_PSRAM_DBG_ADDR_LO, (u8)(base & 0xFFu));
        reg_write(REG_PSRAM_DBG_ADDR_MID, (u8)((base >> 8) & 0xFFu));
        reg_write(REG_PSRAM_DBG_ADDR_HI, (u8)((base >> 16) & 0x7Fu));
        /* Corruption in this fast path consistently lands on the LAST byte
         * pushed -- a targeted hypothesis over the general busy-poll delay
         * below: a small settle read between pushes, absent in a tight
         * back-to-back SPI loop but always present in the slow UDP/UART
         * path, may be needed for each pushed byte to latch before the next
         * push arrives. */
        for (i = 0u; i < 8u; i++) {
            reg_write(REG_PSRAM_DBG_WDATA, pattern[i]);
            for (to = 0u; to < 500u; to++) { __asm__ volatile (""); }  /* ~5us @ 100MHz */
        }
        reg_write(REG_PSRAM_DBG_CTRL, 0x04u);   /* WR_TRIG */
        /* Settle: this fast all-SPI polling loop (no UDP/UART round trip
         * between accesses) can race DBG_BUSY's own assertion latency --
         * the slow python/UDP test never hit this because its UART-confirm
         * round trip imposed tens of ms between every register access.
         * A few dummy reads burn enough SPI-transaction time to be safe. */
        reg_read(REG_PSRAM_DBG_CTRL);
        reg_read(REG_PSRAM_DBG_CTRL);
        to = 100000u;
        while ((reg_read(REG_PSRAM_DBG_CTRL) & 0x80u) && --to) {}

        /* New hypothesis (2026-09-14): near-100% failure here vs ~8% on the
         * slow UDP/UART path, both issuing the identical register sequence,
         * points less at an SPI-timing race in this loop and more at the
         * *chip* needing real settle time after a write before a read of
         * the SAME address is reliable -- something psram_buf_ctrl inserts
         * no explicit delay for, and the slow path only avoided by
         * accident (tens of ms of incidental UART-round-trip gap). Testing
         * directly with an explicit ~50 us busy-wait between write-done and
         * read-start (100 MHz AXI clock, 5000 iterations). Not a claimed
         * fix -- an experiment to see whether the failure rate responds. */
        for (to = 0u; to < 500000u; to++) { __asm__ volatile (""); }  /* ~5ms @ 100MHz */

        reg_write(REG_PSRAM_DBG_ADDR_LO, (u8)(base & 0xFFu));
        reg_write(REG_PSRAM_DBG_ADDR_MID, (u8)((base >> 8) & 0xFFu));
        reg_write(REG_PSRAM_DBG_ADDR_HI, (u8)((base >> 16) & 0x7Fu));
        reg_write(REG_PSRAM_DBG_CTRL, 0x01u);   /* RD_TRIG, no AUTO_INC */
        reg_read(REG_PSRAM_DBG_CTRL);
        reg_read(REG_PSRAM_DBG_CTRL);
        to = 100000u;
        while ((reg_read(REG_PSRAM_DBG_CTRL) & 0x80u) && --to) {}

        /* New targeted hypothesis: debug ops are serviced from spare cycles
         * of the continuous ~2us background S_WRITE/del-read loop (see
         * psram_buf_ctrl.v comments). If dbg_idx only advances at most once
         * per background cycle, popping via 0x76 faster than ~2us apart
         * could read a byte before its predecessor's index-advance has been
         * serviced, biasing corruption toward the LAST bytes popped -- which
         * is exactly what's been observed. A bare reg_read() SPI transaction
         * (~1.3-2.5us at the current C_SCK_RATIO) may already be close to
         * that boundary; test with an explicit ~5us wait between each pop,
         * comfortably longer than one background cycle. */
        mismatch = 0u;
        for (i = 0u; i < 8u; i++) {
            got[i] = reg_read(REG_PSRAM_DBG_DATA);
            for (to = 0u; to < 500u; to++) { __asm__ volatile (""); }  /* ~5us @ 100MHz */
            if (got[i] != pattern[i]) mismatch = 1u;
        }

        if (mismatch) {
            /* rffe_nss_en (J15) idle-low during no-AFE bench testing --
             * repurposed as a bring-up trigger pulse here. ~2-5 us wide
             * (a short busy-wait; not calibrated, just wide enough for a
             * 60 MHz-bandwidth scope / 32 MHz ILA to reliably catch). */
            Xil_Out32(NSS_EN_DATA, 1u);
            for (to = 0u; to < 500u; to++) { __asm__ volatile (""); }
            Xil_Out32(NSS_EN_DATA, 0u);
            xil_printf("WVP: MISMATCH base=0x%06X got=%02X %02X %02X %02X %02X %02X %02X %02X PULSED\r\n",
                       (unsigned)base, got[0], got[1], got[2], got[3], got[4], got[5], got[6], got[7]);
        } else {
            xil_printf("WVP: PASS base=0x%06X\r\n", (unsigned)base);
        }
        break;
    }

    case CMD_BLIND_CONFIG:
        if (plen < 11u) return;
        blind_win   = payload[5] & 0x0Fu;
        blind_filt  = payload[6] & 1u;
        blind_shift = (payload[6] & 2u) ? 0u : 1u;   /* flags bit1 = NO_SHIFT */
        blind_k     = (payload[7] < 1u) ? 1u : (payload[7] > BLIND_KMAX ? BLIND_KMAX : payload[7]);
        blind_lag   = (payload[8] == 1u) ? 1u : 2u;
        blind_delay = be16r(payload + 9);
        xil_printf("CTRL: blind W=%u filt=%u K=%u lag=%u delay=%u x64\r\n",
                   (unsigned)blind_win, (unsigned)blind_filt, (unsigned)blind_k,
                   (unsigned)blind_lag, (unsigned)blind_delay);
        break;

    case CMD_BLIND_START:
        INJ_WR(INJ_CTRL, 0u);
        INJ_WR(INJ_REPLAY_CTRL, 2u);
        soak_mode = 0;
        blind_set(1);
        reg_write(REG_IRQ_CLEAR, 0xFFu);
        blind_seq = 0; blind_ring_n = 0; blind_ring_i = 0; blind_have_pend = 0;
        blind_mode = 1;
        ddr_arm_if_src();
        INJ_WR(INJ_REPLAY_CTRL, 1u);
        xil_printf("CTRL: blind start\r\n");
        break;

    case CMD_STIM_START:
        INJ_WR(INJ_CTRL, 0u);
        INJ_WR(INJ_REPLAY_CTRL, 2u);
        soak_mode = 0; blind_mode = 0;
        blind_seq = 0; stim_irq_prev = 0; stim_ext = 1;
        ddr_arm_if_src();
        INJ_WR(INJ_REPLAY_CTRL, 1u);
        xil_printf("CTRL: stimulus start (external host)\r\n");
        break;

    case CMD_BLIND_STOP:
        INJ_WR(INJ_REPLAY_CTRL, 2u);
        blind_mode = 0;
        blind_set(0);
        reg_write(REG_IRQ_CLEAR, 0xFFu);
        xil_printf("CTRL: blind stop after %u blocks\r\n", (unsigned)blind_seq);
        break;

    case CMD_LOOP_CONFIG:
        if (plen < 10u) return;
        INJ_WR(INJ_GAP_LEN, be32r(payload + 5));
        INJ_WR(INJ_LOOP_CTRL, payload[9] & 0x7u);
        xil_printf("CTRL: loop gap=%u ctrl=%u\r\n", (unsigned)be32r(payload + 5),
                   (unsigned)(payload[9] & 0x7u));
        break;

    case CMD_LOOP_START:
        INJ_WR(INJ_CTRL, 0u);
        INJ_WR(INJ_REPLAY_CTRL, 2u);          /* stop anything in flight */
        reg_write(REG_IRQ_CLEAR, 0xFFu);
        soak_seq = 0;
        soak_mode = 1;
        ddr_arm_if_src();
        INJ_WR(INJ_REPLAY_CTRL, 1u);
        xil_printf("CTRL: loop soak start\r\n");
        break;

    case CMD_LOOP_STOP:
        INJ_WR(INJ_REPLAY_CTRL, 2u);
        soak_mode = 0; stim_ext = 0;
        xil_printf("CTRL: loop soak stop after %u records\r\n", (unsigned)soak_seq);
        break;

    case CMD_DDR_WRITE: {
        u32 off, n, i;
        volatile u32 *w;
        if (plen < 11u) return;
        off = be32r(payload + 5);
        n = be16r(payload + 9);
        if ((off & 3u) || n == 0u || n > DDR_MAX_WR || off + 2u*n > DDR_SIZE ||
            plen < 11u + 2u*n) { send_ddr_ack(cmd, off, 1u); break; }
        if (!(INJ_RD(INJ_DDR_STATUS) & 1u)) { send_ddr_ack(cmd, off, 2u); break; }
        w = (volatile u32 *)(DDR_ADDR + off);
        for (i = 0; i + 1u < n; i += 2u) {
            const u8 *sp = payload + 11u + 2u*i;
            *w++ = ((u32)sp[0] << 8) | sp[1] | ((u32)sp[2] << 24) | ((u32)sp[3] << 16);
        }
        if (i < n) {
            const u8 *sp = payload + 11u + 2u*i;
            *(volatile u16 *)w = (u16)(((u32)sp[0] << 8) | sp[1]);
        }
        send_ddr_ack(cmd, off, 0u);
        break;
    }

    case CMD_DDR_CONFIG: {
        u32 off, len, ring, fl;
        if (plen < 18u) return;
        off = be32r(payload + 5); len = be32r(payload + 9);
        ring = be32r(payload + 13); fl = payload[17];
        if ((off & 3u) || off >= DDR_SIZE) { send_ddr_ack(cmd, off, 1u); break; }
        INJ_WR(INJ_REPLAY_CTRL, 2u);
        INJ_WR(INJ_DDR_CTRL, 0u);
        INJ_WR(INJ_DDR_BASE, DDR_ADDR + off);
        INJ_WR(INJ_DDR_LENGTH, len);
        INJ_WR(INJ_DDR_RING, ring);
        INJ_WR(INJ_DDR_LIMIT, 0u);
        INJ_WR(INJ_DDR_CTRL, fl & 0xDu);   /* SRC, STREAM, QUAD */
        xil_printf("CTRL: DDR src=%u off=0x%08X len=%u ring=%u stream=%u\r\n",
                   (unsigned)(fl & 1u), (unsigned)off, (unsigned)len,
                   (unsigned)ring, (unsigned)((fl >> 2) & 1u));
        send_ddr_ack(cmd, off, 0u);
        break;
    }

    case CMD_DDR_READ: {
        u32 off, n;
        u8 *p;
        if (plen < 11u) return;
        off = be32r(payload + 5); n = be16r(payload + 9);
        if (n == 0u || n > 1024u || off + n > DDR_SIZE) { send_ddr_ack(cmd, off, 1u); break; }
        p = udp_build_hdr(HostMac, HostIp, UDP_SPORT, UDP_STATUS_PORT, (u16)(12u + n));
        be32w(p, MAGIC_DATA); p[4] = PKT_DDR_DATA; p[5] = 0;
        be32w(p + 6, off); be16w(p + 10, (u16)n);
        memcpy(p + 12, (const void *)(DDR_ADDR + off), n);
        eth_send(TxBuf, (unsigned)(p - TxBuf + 12u + n));
        break;
    }

    case CMD_OUT_ARM: {
        if (plen < 11u) return;
        INJ_WR(INJ_OUT_DELAY, be32r(payload + 5));
        INJ_WR(INJ_OUT_LEN, be16r(payload + 9));
        INJ_WR(INJ_OUT_CTRL, 0u);
        if (plen >= 15u) {          /* [11..14] OUT_AT BE: trigger at that SAMPLE_COUNT */
            INJ_WR(INJ_OUT_AT, be32r(payload + 11));
            INJ_WR(INJ_OUT_CTRL, 3u);
        } else
            INJ_WR(INJ_OUT_CTRL, 1u);
        /* AT mode acks with the current SAMPLE_COUNT so the host can tell
         * whether the target was still in the future */
        send_ddr_ack_st(cmd, be32r(payload + 5),
                        (plen >= 15u) ? INJ_RD(INJ_SAMPLE_CNT) : INJ_RD(INJ_OUT_STATUS), 0u);
        break;
    }

    case CMD_OUT_READ: {
        u32 addr, n, i;
        u8 *p;
        if (plen < 9u) return;
        addr = be16r(payload + 5); n = be16r(payload + 7);
        if (n == 0u || n > 350u || addr + n > 16384u) { send_ddr_ack(cmd, addr, 1u); break; }
        p = udp_build_hdr(HostMac, HostIp, UDP_SPORT, UDP_STATUS_PORT, (u16)(10u + 4u*n));
        be32w(p, MAGIC_DATA); p[4] = PKT_OUT_DATA; p[5] = 0;
        be16w(p + 6, (u16)addr); be16w(p + 8, (u16)n);
        INJ_WR(INJ_OUT_ADDR, addr);
        for (i = 0; i < n; ++i) {
            u32 w = INJ_RD(INJ_OUT_DATA);
            p[10u+4u*i] = (u8)w; p[11u+4u*i] = (u8)(w >> 8);
            p[12u+4u*i] = (u8)(w >> 16); p[13u+4u*i] = (u8)(w >> 24);
        }
        eth_send(TxBuf, (unsigned)(p - TxBuf + 10u + 4u*n));
        break;
    }

    case CMD_DDR_STATUS: {
        u32 st = INJ_RD(INJ_DDR_STATUS), f = INJ_RD(INJ_DDR_FETCHED);
        xil_printf("DDR: status=0x%08X fetched=%u\r\n", (unsigned)st, (unsigned)f);
        send_ddr_ack_st(cmd, f, st, 0u);
        break;
    }

    case CMD_TIMED_OPS: {
        u8 n, i;
        if (plen < 6u) return;
        n = payload[5];
        if (n == 0u || n > TW_MAX || plen < 6u + 7u * (unsigned)n) return;
        {   /* all targets 0: run now, leave any pending timed batch alone */
            static tw_op_t imm[TW_MAX];
            u8 all0 = 1u;
            for (i = 0; i < n; ++i) if (be32r(payload + 6u + 7u * i) != 0u) all0 = 0u;
            tw_op_t *dst = all0 ? imm : tw;
            if (!all0) { tw_n = 0; tw_i = 0; }
            for (i = 0; i < n; ++i) {
                const u8 *e = payload + 6u + 7u * i;
                dst[i].target = be32r(e); dst[i].op = e[4]; dst[i].addr = (u8)(e[5] & 0x7Fu);
                dst[i].data = e[6]; dst[i].actual = 0; dst[i].loop = 0; dst[i].rb = 0;
            }
            if (all0) { for (i = 0; i < n; ++i) tw_exec(&imm[i]); tw_send(imm, n); }
            else      tw_n = n;
        }
        break;
    }

    default:
        xil_printf("CTRL: unknown cmd %u\r\n", (unsigned)cmd);
        break;
    }
}

/* -----------------------------------------------------------------------
 * Ethernet frame dispatch
 * ----------------------------------------------------------------------- */
static void handle_udp(const u8 *rx, unsigned rlen) {
    const u8 *ip  = rx + ETH_HDR_LEN;
    unsigned   ihl, udplen;
    const u8  *udp, *payload;
    u16        dport;

    if (rlen < ETH_HDR_LEN+IPV4_HDR_LEN+UDP_HDR_LEN) return;
    if ((ip[0]>>4)!=4) return;
    if (memcmp(ip+16, FpgaIp, IP_ADDR_LEN)!=0) return;
    if (ip[9]!=IPPROTO_UDP) return;
    ihl = (ip[0]&0xF)*4;
    udp = ip+ihl;
    dport  = be16r(udp+2);
    udplen = be16r(udp+4);
    if (udplen < UDP_HDR_LEN) return;
    payload = udp+UDP_HDR_LEN;
    unsigned plen = udplen-UDP_HDR_LEN;

    /* Learn host addresses from any incoming UDP */
    memcpy(HostMac, rx+6, ETH_ADDR_LEN);
    memcpy(HostIp,  ip+12, IP_ADDR_LEN);

    if      (dport == UDP_INJECT_PORT) handle_inject_pkt(payload, plen);
    else if (dport == UDP_CTRL_PORT)   handle_control_pkt(payload, plen);
}

static void process_rx(unsigned rlen) {
    if (rlen < ETH_HDR_LEN) return;
    u16 etype = be16r(RxBuf+12);
    if      (etype == ETH_TYPE_ARP)  handle_arp(RxBuf, rlen);
    else if (etype == ETH_TYPE_IPV4) {
        const u8 *ip = RxBuf+ETH_HDR_LEN;
        if ((ip[0]>>4)==4) {
            if      (ip[9]==IPPROTO_ICMP) handle_icmp(RxBuf, rlen);
            else if (ip[9]==IPPROTO_UDP)  handle_udp(RxBuf, rlen);
        }
    }
}

/* -----------------------------------------------------------------------
 * SX1257 helpers (same as AFE eval firmware) — unchanged, still on
 * axi_quad_spi_0 (SpiInst)
 * ----------------------------------------------------------------------- */
/* Datasheet rev 1.2, tables 5-2 to 5-4. 0x04-0x06 are the TX frequency. */
#define SX1257_REG_MODE    0x00
#define SX1257_REG_FRF_MSB 0x01
#define SX1257_REG_FRF_MID 0x02
#define SX1257_REG_FRF_LSB 0x03
#define SX1257_REG_RX_BW   0x0D
#define SX1257_MODE_RX     0x03   /* StandbyEnable + RxEnable */
#define SX1257_RX_BW_32M   0xF9   /* reset value 0xFD with RxAdcTrim = 110 for a 32 MHz reference */
/* FRF for 868 MHz: 0xD90000 */

/* Enable/disable the RFFE NSS decoder (see NSS_EN_* above). All-deselect
 * (en=0) is the power-on-safe state (matches R21's pull-up); enabling it
 * once before the first sx1257_write() and leaving it enabled is fine — the
 * 2-bit address already guarantees exactly one decoder output is asserted
 * per transaction (review's "shared MISO is safe" finding). */
static void rffe_nss_enable(u8 en) {
    Xil_Out32(NSS_EN_DATA, en ? 0u : 1u);  /* active-low: en=1 -> drive 0 */
}

static void sx1257_write(u8 chip, u8 reg, u8 val) {
    u8 buf[2] = {(u8)(reg|0x80u), val};
    XSpi_SetSlaveSelect(&SpiInst, 1u<<chip);
    XSpi_Transfer(&SpiInst, buf, NULL, 2);
}

static void sx1257_init_chip(u8 chip) {
    sx1257_write(chip, SX1257_REG_MODE,    0x01); /* standby */
    usleep(1000);
    sx1257_write(chip, SX1257_REG_RX_BW,   SX1257_RX_BW_32M);
    sx1257_write(chip, SX1257_REG_FRF_MSB, 0xD9);
    sx1257_write(chip, SX1257_REG_FRF_MID, 0x00);
    sx1257_write(chip, SX1257_REG_FRF_LSB, 0x00);
    sx1257_write(chip, SX1257_REG_MODE,    SX1257_MODE_RX);
    usleep(5000);
    xil_printf("SX1257[%u] init done\r\n", (unsigned)chip);
}

/* -----------------------------------------------------------------------
 * clk_sync_measure — run one CLK_OUT phase-lock measurement window and print
 * the result over UART. win_exp selects the window length (2^win_exp dsp_clk
 * cycles); e.g. 25 ~= 1.05 s at 32 MHz. A locked channel reads ~0 toggles; an
 * unlocked one reads a large count that scales with the window.
 * Requires the SX1257s configured and their CLK_OUTs running first.
 * ----------------------------------------------------------------------- */
static void clk_sync_measure(unsigned win_exp) {
    u32 st, t0, t1, t2;
    u32 spins = 0;

    Xil_Out32(CSM_WINDOW, win_exp & 0x1Fu);
    Xil_Out32(CSM_CTRL,   CSM_CTRL_ARM);        /* one-shot */

    /* Poll DONE. Bounded so a dead sample clock can't hang the CPU forever. */
    do {
        st = Xil_In32(CSM_STATUS);
    } while (!(st & CSM_STATUS_DONE) && (++spins < 200000000u));

    if (!(st & CSM_STATUS_DONE)) {
        xil_printf("CLKSYNC: TIMEOUT (no DONE) - is the DSP sample clock (F4 "
                   "CLK_OUT) running? status=0x%08X\r\n", (unsigned)st);
        return;
    }

    t0 = Xil_In32(CSM_TOGGLES0);
    t1 = Xil_In32(CSM_TOGGLES1);
    t2 = Xil_In32(CSM_TOGGLES2);

    xil_printf("CLKSYNC win=2^%u  levels=%u%u%u\r\n",
               win_exp & 0x1Fu,
               (unsigned)((st >> 10) & 1u),
               (unsigned)((st >> 9)  & 1u),
               (unsigned)((st >> 8)  & 1u));
    xil_printf("  CLK_OUT_1(F3)      toggles=%u  %s\r\n",
               (unsigned)t0, t0 == 0 ? "LOCKED" : "NOT-LOCKED");
    xil_printf("  CLK_OUT_3(D3)      toggles=%u  %s\r\n",
               (unsigned)t1, t1 == 0 ? "LOCKED" : "NOT-LOCKED");
    xil_printf("  CLK_OUT_4(C15/D15) toggles=%u  %s\r\n",
               (unsigned)t2, t2 == 0 ? "LOCKED" : "NOT-LOCKED");
    xil_printf("  (a handful of toggles = locked but sampled near the edge; a "
               "large count that grows with the window = truly not locked)\r\n");
}

/* -----------------------------------------------------------------------
 * main
 * ----------------------------------------------------------------------- */
int main(void) {
    uart_boot_init();
    xil_printf("\r\n===== LoRa MIMO DSP Emulation =====\r\n");
    xil_printf("FPGA 192.168.10.2  MAC 02:12:34:56:78:9B\r\n");

#if MRC_BENCH_SELF_TRIGGER
    timer_init();
    run_mrc_bench_synthetic();
    while (1) {
        /* Idle while the result is captured over JTAG. */
    }
#else
    /* ---- Ethernet ---- */
    {
        XEmacLite_Config *ec = XEmacLite_LookupConfig(
#ifdef SDT
            XPAR_XEMACLITE_0_BASEADDR
#else
            XPAR_EMACLITE_0_DEVICE_ID
#endif
        );
        if (!ec) { xil_printf("EmacLite config fail\r\n"); return XST_FAILURE; }
        XEmacLite_CfgInitialize(&EmacInst, ec, ec->BaseAddress);
        XEmacLite_SetMacAddress(&EmacInst, FpgaMac);
        XEmacLite_FlushReceive(&EmacInst);
    }

    /* ---- SPI: SX1257 front-ends (axi_quad_spi_0) ---- */
    {
        XSpi_Config *sc = XSpi_LookupConfig(
#ifdef SDT
            XPAR_XSPI_0_BASEADDR
#else
            XPAR_SPI_0_DEVICE_ID
#endif
        );
        if (!sc) { xil_printf("SPI0 config fail\r\n"); return XST_FAILURE; }
        XSpi_CfgInitialize(&SpiInst, sc, sc->BaseAddress);
        XSpi_SetOptions(&SpiInst, XSP_MASTER_OPTION|XSP_MANUAL_SSELECT_OPTION);
        XSpi_Start(&SpiInst);
        XSpi_IntrGlobalDisable(&SpiInst);
    }

    /* ---- SPI: trouper_top host-SPI slave (axi_quad_spi_1) ---- */
    {
        XSpi_Config *sc = XSpi_LookupConfig(
#ifdef SDT
            XPAR_XSPI_1_BASEADDR
#else
            XPAR_SPI_1_DEVICE_ID
#endif
        );
        if (!sc) { xil_printf("SPI1 (host) config fail\r\n"); return XST_FAILURE; }
        XSpi_CfgInitialize(&SpiHost, sc, sc->BaseAddress);
        XSpi_SetOptions(&SpiHost, XSP_MASTER_OPTION|XSP_MANUAL_SSELECT_OPTION);
        XSpi_Start(&SpiHost);
        XSpi_IntrGlobalDisable(&SpiHost);
    }

    timer_init();

    /* ---- Verify the host-SPI link is alive before configuring ---- */
    {
        u8 chip_id  = reg_read(REG_CHIP_ID);
        u8 chip_rev = reg_read(REG_CHIP_REV);
        xil_printf("trouper_top: CHIP_ID=0x%02X CHIP_REV=0x%02X %s\r\n",
                   (unsigned)chip_id, (unsigned)chip_rev,
                   (chip_id == 0xA7) ? "OK" : "MISMATCH");
    }

    /* ---- Configure defaults over the host-SPI link ---- */
    reg_write(REG_MIMO_CTRL, (u8)(DEFAULT_ANT_EN << 4));  /* MODE=MRC, all ants */
    reg_write(REG_SF_CFG, DEFAULT_SF);
    reg_write(REG_BW_CFG, DEFAULT_BW_SEL);
    reg_write(REG_PKT_TIMEOUT_SYMS, DEFAULT_PKT_TIMEOUT);
    reg_write(REG_SC_THR_HI, (u8)(DEFAULT_SC_THR >> 8));
    reg_write(REG_SC_THR_LO, (u8)(DEFAULT_SC_THR & 0xFF));
    reg_write(REG_SC_HITS_REQ, DEFAULT_SC_HITS);
    /* COMB_CFG left at its reset default (0x10). */

    /* Match the receiver bring-up contract exercised by the measured-capture
     * cocotb test.  RX_HOLD resets asserted so the structural configuration
     * above is accepted; the detector cannot produce SC hit/lock until it is
     * explicitly released.  Likewise PSRAM buffering is opt-in at reset and
     * must be initialized before acquisition starts. */
    {
        u32 spins = 0;
        reg_write(REG_PSRAM_CTRL, 0x01u);       /* PSRAM_EN */
        while (!(reg_read(REG_PSRAM_STATUS) & PSRAM_INIT_DONE) &&
               ++spins < 10000u)
            usleep(10);
        xil_printf("PSRAM: %s (status=0x%02X)\r\n",
                   (spins < 10000u) ? "INIT_DONE" : "INIT_TIMEOUT",
                   (unsigned)reg_read(REG_PSRAM_STATUS));
        reg_write(REG_RX_HOLD, 0x00u);          /* detector may acquire */
    }

#if MRC_BENCH_SELF_TRIGGER || defined(NO_SX1257)
    xil_printf("NO_SX1257: SX1257 init skipped (register-link bring-up only)\r\n");
#else
    {
        u8 chip;
        rffe_nss_enable(1);   /* decoder live: exactly one radio selected at a time */
        for (chip=0; chip<4; chip++) sx1257_init_chip(chip);
    }
#endif

    /* CLK_OUT phase-lock check: the SX1257s are configured and their CLK_OUTs
     * are running, so measure whether the other three are locked to the F4
     * sample clock that drives the DSP domain. Short window (2^20 ~= 33 ms) at
     * startup; re-run with a longer window over UDP/JTAG for a tighter bound. */
    clk_sync_measure(20u);

    xil_printf("Ready. TRAINING_DONE automatically computes and commits MRC weights.\r\n");
    xil_printf("UDP 5008 manual weight load/commit remains available for tests.\r\n");
    xil_printf("Send to UDP 5007 to inject I/Q samples (see CMD_SET_INJ_EN).\r\n");
    xil_printf("Status snapshots streamed to UDP 5006.\r\n");

    /* =========================================================================
     * Main loop — poll Ethernet, periodically snapshot registers over SPI
     * ========================================================================= */
    u32 loop_cnt = 0;
    u32 replay_stat_prev = 0u;

    while (1) {
        /* Poll the sticky training IRQ every pass. The CSR path is the same
         * internal SPI interface used by an external controller on silicon. */
        tw_service();
        if (stim_ext)       stim_irq_service();
        else if (blind_mode) blind_service();
        else if (soak_mode) soak_service();
        else                service_training_irq();
        tw_service();

#if !MRC_BENCH_SELF_TRIGGER
        unsigned rlen = XEmacLite_Recv(&EmacInst, RxBuf);
        if (rlen) process_rx(rlen);
#endif

        /* A completion snapshot makes the host sweep self-contained: every
         * replay condition gets the post-run lock/training/weight state rather
         * than relying on the coarse periodic-report cadence. */
        {
            u32 replay_stat = INJ_RD(INJ_REPLAY_STAT);
            if ((replay_stat & 2u) && !(replay_stat_prev & 2u) && !blind_mode)
                send_status_pkt();
            replay_stat_prev = replay_stat;
        }

        /* Send a status snapshot roughly every ~50k loop iterations */
        loop_cnt++;
        if (!soak_mode && !blind_mode && loop_cnt >= 50000u) {
            loop_cnt = 0;
            send_status_pkt();
        }
    }
#endif

    return 0;
}
