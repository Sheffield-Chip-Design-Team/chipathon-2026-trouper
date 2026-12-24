# A40 (Trouper) silicon errata

Applies to the taped-out revision: P&R job 9813, tag `tapeout-a40-9813`.
Findings come from pre-silicon review and simulation. Nothing here has been
measured on fabricated parts yet. Issue numbers refer to
[GitHub issues](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues),
which hold the reproduction steps and figures.

Closing an issue means the work on A40 is finished (for example a verified host
workaround). The behaviour stays in the silicon, so it stays in this list.
Hardware fixes are tracked in separate `next-silicon` issues.

## Board rules

| Item | Problem | Rule |
|---|---|---|
| [#71](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/71) | `SPI_MISO` is driven even when deselected | Give Trouper its own SPI bus (planned: RPi SPI1, untested). Fallback: buffer MISO with a tri-state gated by `HOST_CS` |
| [#72](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/72) | `RESETB` is not synchronised | Release it 3.3 to 14.8 ns after a rising `IQ_CLK` edge (typical corner) or with the clock stopped. Hold `HOST_CS` high during reset |
| PSRAM reset | A chip-only reset can leave the PSRAM in QPI mode. The recovery added in [PR #65](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/pull/65) is not in A40 | Power-cycle the PSRAM with the chip. Wait at least 150 µs before enabling it |

## Host software rules

| Item | Problem | Rule | Pi hosts |
|---|---|---|---|
| [#73](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/73) | A `W_COMMIT` landing outside its packet locks out the next packet's weights | Commit only while the same packet is waiting for weights. Never commit after a noise window | Guarded in `pi_packet_host.py`. `pi_blind_host.py` never commits |
| [#74](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/74) | A PSRAM debug access across a packet start may leave `DBG_BUSY` stuck (formal only); `PSRAM_EN` is writable for 2 clocks at packet end | Use PSRAM debug access only under `RX_HOLD`. Do not write `PSRAM_EN` around a packet end | Neither host uses it |
| [#75](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/75) | `W_PENDING`, `NOISE_READY` and `W_WR_REJECTED` can read wrong | Use `PACKET_PHASE == 2 && !W_VALID`. Check lock and packet state after a noise read. Read weights back | `W_PENDING` ignored, weights read back. No noise windows |
| [#76](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/76) | SPI burst address stops at `0x76` and `0x79` in both directions | Never burst across them | Split automatically |
| [#77](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/77) | `PSRAM_RD_TRIM` 5 and 6 overrun the sample slot. One capture is lost at each replayed packet end | Trim 0 to 4. The lost sample has no workaround | Trim limit enforced |
| [#78](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/78) | Out-of-range `SF_CFG` and `SC_THR` are accepted | `SF_CFG` 7 to 12, `SC_THR` at most `0x0FFF`, change under `RX_HOLD` | Enforced |
| [#79](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/79) | SPI reads are not synchronised and multi-byte values have no snapshot | Read changing status twice and compare. Read multi-byte values only when their source is stopped | Status confirm-read |
| [#80](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/80) | Detector, replay and accumulator limits (overlapping packets, `REPLAY_BACKDATE=3`, `SC_ANT_SEL=2`, near-guard noise) | `SC_HITS_REQ=2`, `REPLAY_BACKDATE=1`, keep accumulator headroom. Overlapping packets have no workaround | Partial: saturated blocks are dropped |
| [#81](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/81) | Bring-up rules the earlier documents got wrong: `RX_HOLD` release, weight conjugation and combiner headroom | Release `RX_HOLD` after configuration. Scale weights | Done |

`fpga-emul/sw/main.c` (FPGA bench firmware) and `firmware/picorv32/main.c`
(legacy, the chip has no CPU) do **not** implement the #73 guard. Do not reuse
their commit path as a silicon driver.

## Physical limits

| Item | Problem | Current position |
|---|---|---|
| [#68](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/68) | Sign-off SDC gave multicycle budget to single-cycle paths, so sign-off slack overstates margin | At typical, one rare path misses: the `training_acc` arm path, −0.80 ns with max-RC wiring (+0.38 ns nominal). The CIC path, used every sample, meets typical and fails SS 125 °C (−23.98 ns). Run a noise trigger and a forced lock at bring-up, and do not change configuration during a training window | |
| [#69](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/69) | Supply enters at one corner. About 93 mV total drop and current density above the 125 °C limit | Low concern for short room-temperature bench use. Measure supply current and voltage, and avoid long runs at a raised rail | |
| [#70](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/70) | 32 MHz is not met at slow corners | Characterise on silicon. The clock is fixed by the RF front end |

## Hardware follow-ups

| A40 erratum | Next silicon |
|---|---|
| #73 | [#83](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/83) |
| #74 | [#92](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/92) |
| #75 | [#93](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/93) |
| #76 | [#84](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/84) |
| #78 | [#85](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/85) |
| #77 | [#94](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/94) |
| #79 | [#95](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/95) |
| #80 | [#96](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/96) |

## Verification of the Pi host rules

* `fpga-emul/tools/test_pi_host.py`: unit tests against a simulated SPI device.
* `cocotb/tests/test_pi_blind_host.py`: the blind host driving the taped-out RTL
  over SPI. From `cocotb/blind_mode`:
  `make COCOTB_TEST_MODULES=test_pi_blind_host`.
* Packet host on a Raspberry Pi 3B with the job 9813 RTL on an Arty A7:
  see `fpga-emul/HARDWARE_SETUP.md`, "Raspberry Pi packet-triggered MRC".

## Checks on the taped-out netlist and layout

From the [verification gap review](../reports/verification-gap-review-2026-12.md)
and [#82](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/82).
All are simulation or tool runs, not silicon measurements.

* Netlist is logically equivalent to the RTL, and matches it in lockstep simulation.
* Host SPI passes with routed delays at TT, FF and SS (16/16 at each corner).
  This does not exercise the DSP paths that miss timing at SS.
* Full KLayout deck: the only violations are five metal-density minimums on the
  stand-alone block, which chip-level fill addresses.
