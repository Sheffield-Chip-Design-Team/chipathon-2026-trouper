# System and Integration Guide

Audience: whoever is bringing up the Trouper test PCB or firmware once
silicon (or an FPGA-emulated stand-in) is on the bench. This document is a
**procedure and protocol reference** — it tells you what to wire, what order
to power things up in, and what to send over SPI to get a first packet. It
does not re-derive the DSP chain or the design rationale: that's
[System Architecture](../planning/System%20Architecture.md) (block diagram, clock
domains, area) and the individual [blocks/](../planning/blocks) specs. It does not
catalog known bugs and open questions either: that's
[Open Risks](../planning/Open%20Risks.md), which is the authoritative, continuously
updated list — this guide only calls out the handful of risks that bite
*during bring-up specifically*, with a pointer to the full entry.

**Status:** written 2026-07-11, against the current PSRAM-based (no
on-chip SRAM), fixed-R=64-half-band, single-clock-plus-`ce_16m` RTL.
Several Open Risks items are still being closed as this is written (see
`Open Risks.md` for current state) — re-check that file before relying on
any specific timing/behavior claim here for a real bring-up session.

---

## 1. What Trouper expects to be connected to

| External part | Qty | Interface | Trouper's role |
| --- | --- | --- | --- |
| SX1257 RF front-end | 4 | 1-bit ΣΔ IQ in (`IQ_DATA_I/Q[0:3]`), shared `IQ_CLK` | Consumes the RX bitstreams; does **not** configure the SX1257s (external SPI, outside Trouper RTL) |
| SX1302 LoRa baseband | 1 | 1-bit ΣΔ IQ out (`REMOD_A_I/Q`) | Produces the MRC-combined (or bypass) re-modulated stream; Trouper never talks to SX1302 over SPI |
| APS6404L PSRAM | 1 | QPI (`PSRAM_SCK`/`PSRAM_CE_N`/`PSRAM_SIO[3:0]`) | Owns and sequences the PSRAM protocol itself (`psram_buf_ctrl`) — firmware only flips `PSRAM_CTRL.PSRAM_EN` and polls `INIT_DONE`, it never speaks QPI directly |
| Host RPi | 1 | SPI slave on its own bus, RPi SPI1 (`HOST_CS`/`SPI_SCK`/`SPI_MOSI`/`SPI_MISO`), `IRQ_OUT` | Primary bring-up and register-access path; this guide's SPI recipes assume the host is the RPi |
| PCB clocking | 1 | TCXO fanout → `XTB` ×4; SX1257_1 `CLK_OUT` → Trouper `IQ_CLK` + SX1302 | Frozen source-synchronous topology: the TCXO reference frequency-locks all four front-ends, while SX1257_1 `CLK_OUT` clocks the ASIC and SX1302 Radio A |

Full pad-by-pad list, direction, and electrical notes: [Pinout](../planning/Pinout.md).

---

## 2. Power and reset

- There is **one power pad, `VDD_CORE`**, at **3.3 V baseline** (matches all
  four external parts' native voltage). It feeds both the digital core and
  the padring — there is no separate `VDD_IO` pad; the reference PDN config
  ties them to one net (**corrected 2026-08-19**, was previously documented
  here as two independent rails — see [Pinout](../planning/Pinout.md) and
  [5V core voltage strategy](../planning/5v-core-voltage-strategy.md)
  §2026-08-19). The 5 V-core contingency (see
  [Open Risks](../planning/Open%20Risks.md) #27) would need a genuine second
  voltage domain built into the PDN first — it isn't a rail you can already
  dial independently at bring-up.
- `RESETB` is the **raw, unsynchronized, active-low** reset pin — there is
  no on-chip POR or deglitch circuit (Open Risks #27, item 3). Hold it low
  through the entire power-up transient before releasing.
- The very first SPI transaction after `RESETB` release is now safe (Open
  Risks item 26, closed 2026-07-02) — you do **not** need a dummy/throwaway
  read before the first real register access.
- **PSRAM power-up timing is entirely a host/firmware discipline
  requirement, not something Trouper enforces in hardware** (Open Risks #27,
  item 1): the APS6404L needs ≥150 µs after its own power-up before its
  `RSTEN`/`RST` sequence is safe, and nothing in the RTL times this — do not
  write `PSRAM_CTRL.PSRAM_EN=1` immediately on release of `RESETB`; wait for
  the PSRAM's own power-up spec first.

---

## 3. Clock architecture (what you need to know to wire it, not why)

- The 32 MHz TCXO fanout drives all four SX1257 `XTB` pins (**max 1.8 V
  pk-pk** on that path — see [Pinout](../planning/Pinout.md) if inserting a
  buffer/divider). It does not directly drive Trouper `IQ_CLK`.
- SX1257_1 `CLK_OUT` drives both Trouper `IQ_CLK` and SX1302 pin 43
  `RADIO_A_CLK_I` on one controlled fanout. SX1257_2–4 `CLK_OUT` are NC;
  never tie clock outputs together. This is the frozen board clock topology.
- Internally Trouper derives a `ce_16m` clock-enable (not a second clock
  tree) for the control-plane blocks; this is invisible from the outside —
  nothing to wire, mentioned only so you don't go looking for a `CLK_16M`
  pad that doesn't exist.

---

## 4. Protocol quickstarts

### 4.1 Host SPI register access

Mode 0, up to 2 MHz `SPI_SCK` (higher worked in simulation only, see the errata). Trouper drives `SPI_MISO` all the
time, so it needs a bus of its own. On a Raspberry Pi that is SPI1: add `dtoverlay=spi1-1cs` to `config.txt` and wire

| Trouper | Pi signal | GPIO | Header pin |
| --- | --- | --- | --- |
| `HOST_CS` | SPI1 CE0 | 18 | 12 |
| `SPI_SCK` | SPI1 SCLK | 21 | 40 |
| `SPI_MOSI` | SPI1 MOSI | 20 | 38 |
| `SPI_MISO` | SPI1 MISO | 19 | 35 |
| `IRQ_OUT` | input | 25 | 22 |
| `RESETB` | output, any free GPIO, or a reset supervisor on the board | not fixed | |
| ground | | | 39 |

This wiring has not been tried on a Pi yet. `RESETB` needs a pull-down, so something must drive it high or the chip stays
in reset and SPI reads 0x00. The programs do not drive it: release it by hand, for example with `pinctrl set <gpio> op dh`.

Two warnings about GPIO18. With the overlay in `config.txt` it is driven high from the moment the Pi boots, which feeds an
unpowered chip through its protection diode. Load the overlay after the board has power (`sudo dtoverlay spi1-1cs`), or fit
a buffer or series resistors. And Semtech's `reset_lgw.sh` uses GPIO18 as `SX1302_POWER_EN_PIN`: change it there if the
packet forwarder runs on the same Pi. `IRQ_OUT` is optional: the programs can poll. Frame format:

```
Byte 0 (command): bit[7] = R/W# (1=read, 0=write), bits[6:0] = register address (0x00-0x7F)
Byte 1 (data):    write value, or 0xFF dummy on read (MISO drives the real value back)
```

- While `HOST_CS` stays low after byte 1, each additional byte accesses the
  **next** address (auto-increment, wraps mod 128) — useful for burst reads
  of the `Z` bank or a burst write of the `W_SHADOW` bank. Exception:
  the address stops at `0x76` and `0x79` in both directions, so never burst
  across them (errata #76).
- `0x7F` is permanently reserved (protocol-escape code) — never write it as
  a register address.
- Full map: [Register Map](../planning/Register%20Map.md). It is the single
  authoritative source — do not use `firmware/picorv32/asic_regs.h` (stale,
  Open Risks #20) or `Trouper Chip Specification.md`'s register-address
  prose (drifted in places, Open Risks #24).

### 4.2 Grouper bus — REMOVED

**Gone as of 2026-09-01: Grouper is not taping out.** The `GRP_*` byte bus, the
AHB-Lite `H*` endpoint and `IRQ_GROUPER` were deleted from
`src/top/trouper_top.v`. Host SPI (§4.1) is the only register path, and there is
nothing to tie off or arbitrate against.

This also closes two bring-up hazards outright rather than mitigating them: the
Grouper-overlaps-SPI dropped-write case (Open Risks #16) and the un-synchronised
inter-project bus clock (Open Risks #29) can no longer occur.

### 4.3 PSRAM QPI

You never speak this protocol directly. `psram_buf_ctrl` runs its own
`RSTEN(0x66) → RST(0x99) → tRST wait → Enter QPI(0x35)` sequence
automatically once `PSRAM_CTRL.PSRAM_EN` (`0x70[0]`) is set — poll
`PSRAM_STATUS.INIT_DONE` (`0x71[3]`). It is set without reading the PSRAM, so
also write and read back a few bytes through the debug port before relying on
replay (`fpga-emul/tools/a40_bringup.py`). The
debug-readback path (`0x72`–`0x76`) lets you read arbitrary PSRAM bytes over
SPI without firmware — handy for confirming real captured samples during
bring-up (see Register Map `0x72`–`0x76` section).

---

## 5. Bring-up sequence

This is the minimum path from power-on to a first locked/replayed packet,
driving everything from the host RPi over SPI (no Grouper firmware needed).
For the taped-out chip, read [A40 Silicon Errata](A40%20Silicon%20Errata.md) first.

**`RX_HOLD` (`0x1A`) resets to 1. The receiver never locks until you write
`0x1A = 0x00` after configuration (step 6).**

1. **Power up** the chip (`VDD_CORE`) and the PSRAM at 3.3 V with `RESETB`
   held low and `HOST_CS` high, and wait until both supplies and the PSRAM's own
   power-up time (150 us) have settled. Keep `RESETB` low.
   On a new board do the [first power-up checks](#first-power-up-of-a-new-board) before this.
2. **Set up the radios** over their own SPI (`fpga-emul/tools/sx1257_setup.py`, once per radio). `IQ_CLK` is the
   `CLK_OUT` of one of them, so without that radio Trouper has no clock. Never switch off its `CLK_OUT`. Which chip select
   reaches which radio depends on the board. The planning documents count the radios both from 0 (antenna inputs) and
   from 1 (clock): find out on the board which antenna the clock radio serves.
   Then check that `IQ_CLK` runs and **release `RESETB`** (release timing: errata #72). The SX1257 datasheet contradicts
   itself on whether `CLK_OUT` runs before the radio is set up, so do not count on it earlier.
3. **Confirm SPI and the clock are alive**: read `CHIP_ID` (`0x00`) — expect
   `0xA7`. That works without `IQ_CLK`, so also write a register and read it
   back. `a40_bringup.py` does this and the checks after it.
4. **Configure the modem** with `RX_HOLD`=1 (it is after reset). `SF_CFG`, `BW_CFG`, `PKT_TIMEOUT_SYMS`, `SC_HITS_REQ`
   and `SC_ANT_SEL` are refused otherwise, also between packets, and set `CFG_WR_REJECTED` (`0x1A[1]`):
   - `SF_CFG` (`0x09`) — spreading factor 7–12
   - `BW_CFG` (`0x0A`) — `bw_sel` (bit 0: 0=250 kHz, 1=125 kHz)
   - `SC_ANT_SEL` (`0x1B[1:0]`) — the one antenna the detector listens to, default 0. Use 0, 1 or 3 (#80)
   - `PKT_TIMEOUT_SYMS` (`0x0B`), SC threshold/hits (`0x0C`–`0x0E`)
   - `MIMO_CTRL` (`0x08`) — mode + `ANTENNA_EN`, must land **before** the
     first `sc_lock` (latched at the lock edge)
5. **Enable PSRAM**: write `PSRAM_CTRL.PSRAM_EN=1` (`0x70[0]`), poll
   `PSRAM_STATUS.INIT_DONE` (`0x71[3]`). This is required even if you don't
   care about same-packet replay — PSRAM is also the SC detector's delay
   line, so `sc_lock` cannot fire without it.
6. **Clear old interrupts and release `RX_HOLD`**: write `0x03 = 0xFF`, then `0x1A = 0x00`.
7. **Wait for acquisition**: poll `IRQ_STATUS` (`0x02`) bit 0
   (`IRQ_CORR_LOCK`), or watch the `IRQ_OUT` pad. Remember the SC correlator
   only evaluates the antenna selected by `sc_ant_sel` (default 0) — if
   that antenna is dead or deep-faded on your bench setup, acquisition will
   silently never happen (Open Risks #9).
8. **On `IRQ_TRAINING_DONE`** (`IRQ_STATUS` bit 1): read the `Z_kl`/`Z_kk`
   bank (`0x40`–`0x6F`), compute weights externally (see
   `sim/models/eigvec_fw.py` for the reference algorithm), write them to
   `W_SHADOW` (`0x30`–`0x3F`, burst write is convenient here), then pulse
   `WGT_CTRL.W_COMMIT` (`0x1E[0]`). The combiner computes `Σ w_k·x_k`, so the
   weights must already be conjugated, and scaled down enough that the output
   does not clip (inputs at the gain-control target clip about two thirds of
   samples with full-scale weights). Commit only while the same packet is
   waiting for weights: `PACKET_PHASE` = 2 and `W_VALID` = 0 (`0x1C`, `0x1E`; errata #73).
   The deadline is 5 symbols after the training window, 2.56 ms at SF7/250 kHz.
9. **Monitor `PACKET_STATUS`** (`0x1C`) / `IRQ_STATUS` for `PACKET_DONE`,
   **clear `IRQ_STATUS`** (write `0xFF` to `0x03`; the bits stay set until then, and an old
   bit would make step 8 commit too early), then repeat from step 7 for the next packet — `sc_lock` re-arms
   automatically at packet end.

### First power-up of a new board

Do this once per board, before the radios and the host drive the chip. Limits
are from the APS6404L and SX1257 datasheets; the chip itself has no measured
absolute maximum ratings yet, so keep its inputs between ground and its supply.

The SX1302 also has a 1.2 V core supply. Its datasheet wants it on before the 3.3 V supply and off after it.

1. Unpowered: check for shorts from 3.3 V to ground, and that the PSRAM pulls
   of [Pinout](../planning/Pinout.md) are fitted.
2. Keep the host pins as inputs and the clock source off until the 3.3 V rail
   is up: a driven pin feeds an unpowered chip through its protection diodes.
   Power off in the reverse order.
3. First without the ASIC and PSRAM fitted (or their supply link open), measure
   what the rest of the board draws. Then set the current limit of the supply a
   little above that plus the parts you add. The core estimate in the errata is
   a calculation, not a limit.
4. With an oscilloscope, record 3.3 V at the ASIC and at the PSRAM, `PSRAM_CE_N`,
   `PSRAM_SCK` and `RESETB` through power-up and power-down. Go on only if
   `PSRAM_CE_N` stays within 200 mV of the PSRAM supply until its first
   command, no PSRAM pin exceeds that supply by 0.4 V, `PSRAM_SCK` stays low and
   `RESETB` stays low until 150 us after both supplies are stable.
5. Go on with step 1 of the bring-up sequence. In step 2, check the level and
   frequency of `IQ_CLK` at the ASIC pin before `RESETB` is released.

### Accepting the receiver

`a40_bringup.py` passing means that the control path, clock, memory and
accumulator work. Its forced-lock stage skips the detector and commits no
weights, and it does not judge the radio inputs: `silent_antennas` in its noise
stage lists inputs that give exactly zero (stuck, or a radio without clock). A
radio that is not fitted leaves its inputs floating, and they can read anything:
pull unused `IQ_DATA` inputs down.
The receiver itself is accepted only when all of these pass:

1. Each antenna alone, with a signal generator at a known offset from the
   carrier: its `Z_kk` rises well above the noise window and the others do not. With
   the cable off, it returns to the noise value.
2. The offset has the expected sign on `REMOD_A` in bypass for that antenna (I
   and Q not swapped).
3. LoRa packets lock without a forced lock, on detector antennas 0, 1 and 3.
4. `pi_packet_host.py` reports `committed` and `replay` for every packet.
5. The SX1302 decodes the packets with a good CRC, in bypass and combined, and
   with one antenna disconnected at a time.

For a debug-only bring-up (confirming the RX chain sees real samples before
wiring up the SC/training/weight loop at all), the PSRAM debug-read path
(§4.3) lets you dump raw captured IQ bytes over SPI with no packet logic
involved.

---

## 6. Bring-up-specific hazards

This is **not** a substitute for [Open Risks](../planning/Open%20Risks.md) — it is the
subset of entries most likely to actually bite you during initial bring-up,
so you don't have to read the whole file to get started. Check the full
file for current status before treating any of these as settled.

| Risk | What you'll observe | Ref |
| --- | --- | --- |
| No on-chip PSRAM tPU wait / no POR | Random first-boot corruption or PSRAM init failure if `RESETB`/power sequencing isn't disciplined by the host | Open Risks #27 (startup items 1, 3) |
| SC correlator is single-antenna (`sc_ant_sel`, default 0) | Never acquiring lock even with good SNR on antennas 1-3, if antenna 0 is dead/disconnected on the bench | Open Risks #9 |
| "Silence" during PSRAM buffering is actually a DC tone | SX1302 sees an unexpected tone instead of silence between preamble lock and `W_COMMIT` | Open Risks #5 |

---

## References

- [System Architecture](../planning/System%20Architecture.md) — block diagram, clock
  domains, gate/area summary, operating modes
- [Pinout](../planning/Pinout.md) — full pad list, electrical notes, SX1257 board-level
  pin dispositions
- [Register Map](../planning/Register%20Map.md) — authoritative register reference
- [Open Risks](../planning/Open%20Risks.md) — full, continuously-updated risk register
- [Trouper Chip Specification](../planning/Trouper%20Chip%20Specification.md) — formal
  requirements (TRPR-* IDs); note some sections have drifted from RTL, see
  Open Risks #24
- `cocotb/tests/test_startup.py` — the regression coverage behind §2's
  power/reset claims
