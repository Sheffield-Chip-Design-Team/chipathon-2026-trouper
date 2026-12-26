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
| [#71](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/71) | `SPI_MISO` is driven even when deselected | Give Trouper its own SPI bus (planned: RPi SPI1, untested). Fallback: buffer MISO with a tri-state gated by `HOST_CS`. Host programs: `--bus 1` |
| [#72](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/72) | `RESETB` is not synchronised | Release it 5.2 to 11.5 ns after a rising `IQ_CLK` edge (meets recovery and removal at all corners; counted at the A40 block, so a difference between the two pad and board delays shifts it) or with the clock stopped. If that cannot be controlled, release it at any time and check that the chip answers: with every flip-flop leaving reset on a random one of two clocks, the chip still worked in every gate-level run. That is evidence, not proof. The Z registers (`0x40` to `0x6F`) are not reset: they are undefined until the first training window. Hold `HOST_CS` high during reset. Something on the board has to drive `RESETB`: see the wiring table in the [guide](System%20and%20Integration%20Guide.md#41-host-spi-register-access) |
| Reset while running | `RESETB` during a memory transfer can cut a `PSRAM_SCK` pulse short and stops the write that is running. The memory may be left in QPI mode | After any `RESETB` with the PSRAM enabled, treat its contents as lost and run the PSRAM check below again. The clock must be running before `RESETB` is released if the release is to be timed to it |
| PSRAM reset | A chip-only reset can leave the PSRAM in QPI mode. The recovery added in [PR #65](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/pull/65) is not in A40 | Power-cycling the PSRAM with the chip is safest. Wait at least 150 µs before enabling it. If only `RESETB` is available, reset, then write and read back the PSRAM through the debug port (`fpga-emul/tools/a40_bringup.py`, stage `psram`). In simulation that works, with a memory model written from the datasheet: the start-up commands decode as harmless ones for any steady level on the floating `SIO[3:1]`. Weak pull-downs keep those levels steady. Do not use pull-ups: the memory wants `SIO[3:0]` low while it powers up |
| PSRAM wiring | Sign-off assumed no board delay on the PSRAM pins. The read-data hold time of the memory, 1.5 ns, is met on that basis (worst +1.35 ns) | Keep the PSRAM traces short, and check setup and hold with the delays of the real board |
| PSRAM check | `INIT_DONE` (`0x71[3]`) is set without reading the PSRAM, so it is 1 with no PSRAM fitted | Always do the write/read check above before relying on replay |

## Host software rules

| Item | Problem | Rule | Pi hosts |
|---|---|---|---|
| [#73](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/73) | A `W_COMMIT` landing outside its packet locks out the next packet's weights | Commit only while the same packet is waiting for weights. Never commit after a noise window. Clear `IRQ_STATUS` (write the bits to `0x03`) before waiting for the next packet: a bit left from the last one makes the host commit at once. To clear a stuck `W_VALID` without a reset, run an empty packet: `RX_HOLD`=1, `PKT_TIMEOUT_SYMS`=1, clear `IRQ_STATUS`, `RX_HOLD`=0, `SC_FORCE_LOCK`, wait for `PACKET_DONE`, `RX_HOLD`=1, put the timeout back, clear `IRQ_STATUS` (`recover_idle_w_valid()` in `a40_bringup.py`). Clear `REPLAY_MISSED`, `OVERFLOW`, `SAMPLE_SKIP` and `W_WR_REJECTED` after any packet that sets them: write `0x70 = 0x03`, never without bit 0, which would switch the PSRAM off | Guarded in `pi_packet_host.py`, which also recovers and clears the flags. `pi_blind_host.py` never commits |
| [#74](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/74) | A PSRAM debug access across a packet start may leave `DBG_BUSY` stuck (formal only); `PSRAM_EN` is writable for 2 clocks at packet end, and a write can also land on the clock a packet starts | Use PSRAM debug access, and write `0x70`, `0x77`, `0x78` and `0x7A`, only with `RX_HOLD`=1 and `PACKET_ACTIVE`=0. `0x70 = 0x03` is safe at any time, because `PSRAM_EN` stays 1. `0x7B` is the other exception: #77 needs it written with the receiver on. That is safe, because it is one register whose value is taken once, at the lock: a write landing on the lock clock gives either the old or the new value, or is refused with `CFG_WR_REJECTED`. The same slip on `0x70` can switch the PSRAM off inside a packet, which then has no replay | Done |
| [#75](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/75) | `W_PENDING`, `NOISE_READY` and `W_WR_REJECTED` can read wrong | Use `PACKET_PHASE == 2 && !W_VALID`. Read weights back. Noise window: clear `IRQ_STATUS`, trigger, wait for `NOISE_READY`, read `N_ACC` and Z, then read `IRQ_STATUS` again and discard the result if `CORR_LOCK` is set. The live lock and packet state is not enough: the packet may already have ended | `W_PENDING` ignored, weights read back. `a40_bringup.py` follows the noise rule |
| [#76](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/76) | SPI burst address stops at `0x76` and `0x79` in both directions | Never burst across them | Split automatically |
| [#77](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/77) | `PSRAM_RD_TRIM` 5 to 15 overrun the sample slot. One capture is lost at each replayed packet end | Trim 0 to 4. The sample itself cannot be saved, but it can be kept out of the next replay. `timing_ref` is never earlier than the last packet end, so only `REPLAY_BACKDATE` reaches across the gap, and only if the next lock comes at the first chance (3 symbols after the end, `SC_HITS_REQ=2`). Write `REPLAY_BACKDATE=0` when a packet ends and 1 again after 3.2 symbols. Such a packet is then replayed with up to one symbol less preamble. Without this, the replay slips by one sample at the end of its first symbol, in the preamble | Trim limit enforced, `REPLAY_BACKDATE` switched by `pi_packet_host.py` |
| [#78](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/78) | Out-of-range `SF_CFG` and `SC_THR` are accepted | `SF_CFG` 7 to 12, `SC_THR` at most `0x0FFF`, change under `RX_HOLD` | Enforced |
| [#79](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/79) | SPI reads are not synchronised and multi-byte values have no snapshot | Read changing status twice and compare. Read multi-byte values only when their source is stopped | Status confirm-read |
| [#80](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/80) | Detector, replay and accumulator limits (overlapping packets, `REPLAY_BACKDATE=3`, `SC_ANT_SEL=2`, near-guard noise). The first two are the lost sample of #77, which has a workaround. A cross term that clamps can come back into range, so its final value does not show it | `SC_HITS_REQ=2`, `REPLAY_BACKDATE=1` (0 for a while after each packet, #77), `SC_ANT_SEL` 0, 1 or 3, `SC_FILT`=0 (with 1, noise gives single false hits, though no lock at `SC_HITS_REQ=2`). Discard Z if any diagonal is at or above `0x7FFFFF`: no cross term can have clamped below that. Overlapping packets: see #77 | Done |
| [#81](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/81) | Bring-up rules the earlier documents got wrong: `RX_HOLD` release, weight conjugation and combiner headroom | Release `RX_HOLD` after configuration. Scale weights | Done |
| One detecting antenna | The packet detector listens to one antenna only. If that antenna is dead or weak, no packet is found, however good the others are | Pick an antenna that receives well: `--detect-antenna` 0, 1 or 3. `a40_bringup.py` names silent antennas | Option added, the user chooses |
| Detector level floor | Below about 19 codes rms on the detecting antenna the detector can never lock, whatever `SC_THR` is: the averaged level rounds to zero. In simulation nothing locks at 12, 16 or 18 codes and clean preambles do at 21. Close to the floor noise passes the threshold more often: with `SC_THR`=82, 136 single hits in 1,999 symbols at 22 codes rms against 22 at 42, and no false lock. At the reset value of 256 there were 0 to 4 in 6,000 to 12,000 at 22 codes | Set the radio gain so that noise alone gives at least 32 codes rms | `a40_bringup.py` measures it and warns |
| Carrier | A steady carrier looks like a preamble. One 3.4 dB below the noise gave 10 false locks in 300 symbols, and kept the chip busy with false packets 84 % of the time; at the centre frequency (DC) it gave none, because DC is removed | `a40_bringup.py --listen` counts locks with the transmitters off. Change frequency if there are any | Check added |
| Deaf after a lock | After every lock, a false one included, the chip hears no new packet until the packet timeout. See [Payload size and dead time](#payload-size-and-dead-time) | Set the timeout for the longest payload you expect: `--max-payload` | Done |
| Debug port in blind mode | A PSRAM debug read or write started in blind mode waits, with `DBG_BUSY`=1 and no error flag, until blind mode ends | Use the debug port only with `BLIND_EN`=0 | Done |
| `QSPI_OWNER` (`0x70[3]`) | It stops Trouper using the PSRAM but does not release the pins: `PSRAM_CE_N` and `PSRAM_SCK` stay driven. No other chip can take over the memory | Leave it 0. Read the memory through the debug port | The Pi hosts never set it |

`fpga-emul/sw/main.c` (FPGA bench firmware) and `firmware/picorv32/main.c`
(legacy, the chip has no CPU) do **not** implement the #73 guard. Do not reuse
their commit path as a silicon driver.

### Payload size and dead time

`PKT_TIMEOUT_SYMS` is 8 bits. For an 8-symbol preamble, explicit header, CRC and coding rate 4/5, the longest payload
that is replayed in full, in bytes, and how long the chip is deaf after a lock with the default setting:

| Bandwidth | | SF7 | SF8 | SF9 | SF10 | SF11 | SF12 |
|---|---|---|---|---|---|---|---|
| 125 kHz | payload | 152 | 174 | 129 | 64 | 67 | 65 |
| | deaf | 0.26 s | 0.52 s | 0.74 s | 0.82 s | 1.80 s | 3.28 s |
| 250 kHz | payload | 148 | 174 | 197 | 219 | 236 | 220 |
| | deaf | 0.13 s | 0.26 s | 0.52 s | 1.04 s | 2.05 s | 4.18 s |

These come from the moment replay stops in simulation with a steady tone; no LoRa frame was decoded. Where the timeout is
at its maximum of 255 there is no margin, and up to 4 bytes less fit if the lock comes at the very start of the preamble.
SF11 and SF12 at 125 kHz and SF12 at 250 kHz use the low data rate mode, as Semtech's driver does.
The combined signal leaves the chip about 9 symbols and 3 ms after it entered, or 8 symbols and 3 ms for a packet that
locked while `REPLAY_BACKDATE` was 0 (#77). The SX1302 sees every packet late by that much; allow for it in receive
windows and time stamps, which can differ by one symbol between packets.

### Clearing a host that was killed

Reception stays on if a host program is killed. To stop it by hand: write `0x1A = 3` (hold, and clear the refusal flag),
and if `0x27[4]` is set clear that bit. `a40_bringup.py` does both.

## Physical limits

| Item | Problem | Current position |
|---|---|---|
| [#68](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/68) | Sign-off SDC gave multicycle budget to single-cycle paths, so sign-off slack overstates margin | At typical, one rare path misses: the `training_acc` arm path, −0.80 ns with max-RC wiring (+0.38 ns nominal). That is lower than the table below because it gives this path one clock, as the hardware does, instead of the multicycle budget. The CIC path, used every sample, meets typical and fails SS 125 °C (−23.98 ns). Run a noise trigger and a forced lock at bring-up, and do not change configuration during a training window | |
| [#69](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/69) | Supply enters at one corner. About 93 mV total drop and current density above the 125 °C limit | Low concern for short room-temperature bench use. Measure supply current and voltage, and avoid long runs at a raised rail. Estimated core current is 27 mA at typical. At 85 °C one Metal1 rail is already at its limit (1.04x) and the VSS ring reaches its own near 33 mA. The worst VDD supply finger is at 45 % at 85 °C and 1.4x at 125 °C. At 27 mA and 125 °C the VDD Metal5 ring carries 2.1x and the VSS Metal4 ring 2.54x its limit | |
| [#70](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/70) | 32 MHz is not met at slow corners | See [Operating envelope](#operating-envelope). Characterise on silicon. The clock is fixed by the RF front end | |

### Operating envelope

Static timing of the final layout, job 9813, 32 MHz = 31.25 ns. No silicon data.

| Condition | Worst setup slack | With 5 % variation | Decimator path (every sample) limit |
|---|---|---|---|
| Typical 25 °C 3.3 V, nominal wiring | +1.75 ns | +0.19 ns | about 37 MHz |
| Typical 25 °C 3.3 V, slowest wiring | +0.66 ns | −0.97 ns | |
| Slow −40 °C 3.0 V | −11.1 ns | | about 26 MHz |
| Slow 125 °C 3.0 V | −29.4 ns | −32.6 ns | about 18 MHz |
| Slow 125 °C 4.5 V | −7.35 ns, a configuration path; −3.60 ns on the decimator path | | |

* A typical chip on the bench at room temperature is expected to work. A slow one may not, and neither cooling nor a
  higher rail is known to fix it. The rail is shared with the pads, so do not raise it above 3.6 V with 3.3 V parts
  connected.
* Hold, which a slower clock cannot fix, is met at every corner: worst +0.11 ns on top of a 0.5 ns allowance. With 5 %
  variation the fast corner still keeps about 0.47 ns of that allowance (path `_71067_` to
  `_71068_`).
* If a chip fails, first repeat the bring-up stages with the clock slowed. RF reception needs 32 MHz, but stages `id`
  to `remod` do not, and passing at a lower clock separates a timing failure from a defect.

* Signal edges: with typical transistors and the slowest wiring one internal net misses the slew limit twice and the
  capacitance limit once (`_39781_`, a readback bit of the cross-correlation bank). "Typical is clean" in
  `final/README.md` covers nominal wiring only. The slow corner has 7 slew and 3 capacitance violations, some of them in
  the PSRAM state logic. These are already in the timing above.

## Bring-up

Set up the radios first (`fpga-emul/tools/sx1257_setup.py`): `IQ_CLK` is a radio's `CLK_OUT`. Then run
`fpga-emul/tools/a40_bringup.py`. It stops at the first failing stage: `id`, `spi`, `reset`, `clock`, `psram`, `noise`,
`lock`, and on request `listen` and `remod`. Give `--no-reset` for a chip that has been used since its reset. The `psram`
stage writes and reads 66 lines and looks for a better `PSRAM_RD_TRIM` if they fail; give the one it finds to the packet
and blind hosts as `--trim`. Run it at 2 MHz (`--spi-hz 2e6`) as well as at the speed you will use. `CHIP_ID` alone proves only the SPI wiring, because it reads correctly with
`IQ_CLK` dead.

Measure and record on each chip: core supply current idle and receiving, supply voltage at the package, `SPI_MISO` level
with `HOST_CS` high, highest passing clock, and highest passing SPI clock.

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
| #72 | [#72](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/72), stays open |
| #71 | [#71](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/71), stays open |
| #68, #70 | [#68](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/68) and [#70](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/70), stay open |
| #69 | [#69](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/69), stays open |
| Detector level floor, carrier | [#96](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/96) |
| Debug port in blind mode | [#92](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/92) |
| `RESETB` during a transfer | [#72](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/72) |

## Verification of the Pi host rules

* `fpga-emul/tools/test_pi_host.py`: unit tests against a simulated SPI device.
* `cocotb/pi_host`: `a40_bringup.py`, the packet host and the blind host driving the taped-out RTL, with a dead clock, a
  dead PSRAM, a stale commit and a host stall injected. Weights are checked against the simulated channel.
* `cocotb/gap_errata` and `cocotb/gap_psram_reset`: each rule above, shown to be needed and to work.
* Packet host on a Raspberry Pi 3B with the job 9813 RTL on an Arty A7:
  see `fpga-emul/HARDWARE_SETUP.md`, "Raspberry Pi packet-triggered MRC".

## Checks on the taped-out netlist and layout

From the [verification gap review](../reports/verification-gap-review-2026-12.md)
and [#82](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/82).
All are simulation or tool runs, not silicon measurements.

* Netlist is logically equivalent to the RTL, and matches it in lockstep simulation.
* Host SPI passes with routed delays at TT, FF and SS (16/16 at each corner).
  SCK from 2 to 12 MHz works at all three, without a board; the documents and host programs stay at 2 MHz. Chip select
  must fall before the first SCK edge by 2 ns (fast), 4 ns (typical) or 6 ns (slow); shorter gaps corrupt the frame.
  Allow 50 ns. How soon it may rise after the last SCK edge was not swept: allow 50 ns there too. These are chip limits without board wiring.
  This does not exercise the DSP paths that miss timing at SS.
* Full KLayout deck: the only violations are five metal-density minimums on the
  stand-alone block, which chip-level fill addresses.
