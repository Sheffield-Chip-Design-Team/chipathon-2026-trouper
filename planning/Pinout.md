# ASIC Pinout

GF180MCU MIMO ASIC logical pin list. **27 pins occupying all 27 A40 slots**: 25 signal +
`VDD_CORE` + `VSS`. The allocation is now FULL — no spare slot remains. (The budget was
corrected from 28 to **27** by the integrator on 2026-09-03; `DBG1` was merged onto the
`IRQ_OUT` pad — split-selector debug mux, `DBG_CTRL0`/`DBG_CTRL1` — to fit without losing
a debug channel. See `planning/two-pin-digital-debug-plan.md`.)

> **Terminology.** Trouper is a hardened macro and instantiates **no IO cells at
> all**. A *slot* is a padring position allocated to this project; a *boundary
> pin* is a `PINS` entry on the macro edge, which is what our P&R places and
> checks; a *pad cell* is a `gf180mcu_fd_io__*` instance in the shared padring,
> instantiated by the integrator. The `_OE`/`_IE`/`_CS`/`_SL`/`_PU`/`_PD`/
> `_PDRV*` signals below are core outputs that will *drive* pad-cell control
> inputs. **No DRC, LVS or antenna result from any Trouper run covers a pad
> cell** — none is present in the netlist or layout to check. Pad-cell signoff is
> planned separately and gated on the integrator: `planning/pad-cell-signoff-plan.md`. Older revisions of this doc quoted 24 or 25 by excluding `VSS` on the
grounds that ground was shared die-wide and not a per-project pad — that is no longer
true. The A40 padring requires a per-project `VSS` pin, `info.yaml` declares it, and the
integrator places it at slot W12, so **it consumes a slot and must be counted** in any
budget comparison. `info.yaml`'s entry count (27) is the authoritative occupancy number.
**`VDD_IO` removed 2026-08-19** — it is the same net as `VDD_CORE` in every current PDN
config (no independent IO rail is actually built), so it isn't a second pin. See
`planning/5v-core-voltage-strategy.md` §2026-08-19, Open Risks #27.

**Allocation status — CORRECTED 2026-09-03: the assigned budget is 27 pads.** Trouper's
A40 ACV allocation is **27 pad slots** (integrator feedback superseded the 2026-08-30
figure of 28). `info.yaml` declares **27** pins — 25 signal + `VDD_CORE` + `VSS`, all of
which take a slot — so **27 of 27 are used and none are spare**. The 28th pin would have
been a second dedicated debug pad (`DBG1_OUT`); instead `DBG1` now rides the `IRQ_OUT`
pad via a split-selector mux (`DBG_CTRL0` → `DBG0_OUT`, `DBG_CTRL1` → the shared
`IRQ_OUT`/`DBG1` pad; the pad carries the sticky interrupt unless `DBG_CTRL1.EN=1`). Both
debug channels are retained. The budget is exactly full: any further pin need must
displace something already allocated. Weigh that before adding anything.

This supersedes the earlier working assumption of a **22-pad** team allocation, and with
it the pin half of the NR=3 / `IRQ_OUT`-waiver contingency: neither is needed to fit the
pad count. `planning/nr3-fallback-2026-08.md` is retained for the **die-size** half of
that analysis only. The separate **1117.5×1117.5 µm** square-die question is itself
superseded for the A40 build, which defers to the integrator DEF at 1675×1110 (see
`planning/a40-padframe-integration-2026-08.md`). **See:**
`planning/1117sq-margin-reclaim-2026-08.md`, `planning/nr3-fallback-2026-08.md`, Open Risks
#46, #52.

**Related:** [System Architecture](System%20Architecture.md), [Trouper Chip Specification](Trouper%20Chip%20Specification.md)

---

## Signal pads (25)

All signal pads use **GF180 5 V-capable IO cells**, run at **3.3 V**. There is one power
pad (`VDD_CORE`) and one ground pad (`VSS`, slot W12) — see the
supply section below for why `VDD_IO` isn't a separate listed pad. The `bi_24t` cell itself
*can* electrically support an independent pad-driver rail (`DVDD`/`DVSS`) at a different
voltage from its core-logic rail (`VDD`/`VSS`, SPICE-confirmed, Open Risks #27), but nothing
in the current PDN config uses that capability — full detail in the supply section below.

### RX data from SX1257 (8 pads, input)

See "Board wiring — I/Q orientation through the RX chain" below for the pin-level mapping and the SX1257 datasheet erratum.

| Pad name | Dir | Connected to | Description |
|---|---|---|---|
| `IQ_DATA_I[0]` | in | SX1257_0 I_OUT | 1-bit ΣΔ RX I stream, antenna 0 |
| `IQ_DATA_Q[0]` | in | SX1257_0 Q_OUT | 1-bit ΣΔ RX Q stream, antenna 0 |
| `IQ_DATA_I[1]` | in | SX1257_1 I_OUT | 1-bit ΣΔ RX I stream, antenna 1 |
| `IQ_DATA_Q[1]` | in | SX1257_1 Q_OUT | 1-bit ΣΔ RX Q stream, antenna 1 |
| `IQ_DATA_I[2]` | in | SX1257_2 I_OUT | 1-bit ΣΔ RX I stream, antenna 2 |
| `IQ_DATA_Q[2]` | in | SX1257_2 Q_OUT | 1-bit ΣΔ RX Q stream, antenna 2 |
| `IQ_DATA_I[3]` | in | SX1257_3 I_OUT | 1-bit ΣΔ RX I stream, antenna 3 |
| `IQ_DATA_Q[3]` | in | SX1257_3 Q_OUT | 1-bit ΣΔ RX Q stream, antenna 3 |

### Clock and reset (2 pads, input)

| Pad name | Dir | Connected to | Description |
|---|---|---|---|
| `IQ_CLK` | in | SX1257_1 `CLK_OUT` (pin 10) | 32 MHz source-synchronous clock for Trouper; SX1257_1 `CLK_OUT` is also routed to SX1302 `RADIO_A_CLK_I` |
| `RESETB` | in | PCB reset / host | Active-low global reset |

### ΣΔ re-mod outputs to SX1302 (2 pads, output)

See "Board wiring — I/Q orientation through the RX chain" below for the pin-level mapping and the SX1257 datasheet erratum.

| Pad name | Dir | Connected to | Description |
|---|---|---|---|
| `REMOD_A_I` | out | SX1302 Radio A I | 1-bit ΣΔ MRC-combined output stream (I) |
| `REMOD_A_Q` | out | SX1302 Radio A Q | 1-bit ΣΔ MRC-combined output stream (Q) |

### PSRAM dedicated control (2 pads, output)

| Pad name | Dir | Connected to | Description |
|---|---|---|---|
| `PSRAM_SCK` | out | APS6404L `CLK` | PSRAM serial clock |
| `PSRAM_CE_N` | out | APS6404L `CE#` | PSRAM active-low chip enable |

### Host SPI (4 pads)

Dedicated interface for external register access and bring-up.

| Pad name | Dir | Connected to | Description |
|---|---|---|---|
| `SPI_MOSI` | in | Host SPI MOSI | Host-to-Trouper register writes and commands |
| `SPI_MISO` | out | Host SPI MISO | Trouper-to-host readback |
| `SPI_SCK` | in | Host SPI SCK | SPI clock, Mode 0, up to 2 MHz (2 to 12 MHz worked in simulation with routed delays, without a board) |
| `HOST_CS` | in | Host SPI chip select | Active-low slave select |

### Interrupt output / shared debug pad (1 pad, output)

| Pad name | Dir | Connected to | Description |
|---|---|---|---|
| `IRQ_OUT` | out | Host RPi IRQ GPIO (+ debug test point) | Level-high sticky interrupt (packet ready, preamble lock, etc.) **by default**. Also carries debug-probe channel `DBG1` when `DBG_CTRL1.EN=1` (`0x06`); reverts to the interrupt when `DBG_CTRL1.EN=0`. Firmware polls `IRQ_STATUS` (`0x02`) while the pad is borrowed for debug. |

`DBG1` shares this pad rather than occupying a 28th slot (integrator budget is 27,
corrected 2026-09-03). The mux is a pure output override — nothing in the core reads
`IRQ_OUT` back, so debug traffic on it cannot perturb the receiver (TRPR-DBG-004).

### Array acquisition sync (1 pad, bidirectional) — NOT YET COMMITTED

| Pad name | Dir | Connected to | Description |
|---|---|---|---|
| `ARRAY_ACQ_N` | bidir | Shared board net, one external pull-up | Active-low wired-AND acquisition-sync line between Trouper instances in one array. A chip pulls it low on a natural SC lock; an idle peer takes the falling edge as `sc_lock_sync`. Open drain is *emulated* — `A` is tied 0 and `OE` selects drive-low vs. Hi-Z. No device may drive it high. |

Acquisition aid only: it carries no sample data, phase, weights, or clock, and it
does not add spatial degrees of freedom to a single chip. Protocol, coherency
prerequisites, and the firmware-side combining story are in
`planning/array-acquisition-sync.md`.

**Status:** declared last but one in `info.yaml` (A40 slot N15, after `VDD`, so no
existing pin moves). The 27-pad allocation (corrected 2026-09-03) covers it with no spare
— what remains is that no P&R run has been built against the 27-pin DEF, and the pad has
had no electrical review (Open Risks #52, #53). Self-contained: deleting the `info.yaml`
entry, the two `io_placement` entries, and the `ARRAY_ACQ_N_*` ports backs it out
completely.

### Digital debug probe — 1 dedicated pad + the shared `IRQ_OUT` pad — NOT YET COMMITTED

| Pad name | Dir | Connected to | Description |
|---|---|---|---|
| `DBG0_OUT` | out | Logic analyser / test point | Register-selected debug probe, dedicated pad (d0 column of the mux table) |
| `IRQ_OUT` | out | Host RPi IRQ GPIO + test point | Shared: sticky interrupt by default, debug channel `DBG1` (d1 column) when `DBG_CTRL1.EN=1` |

Split selector: `DBG_CTRL0` (`0x04`) drives `DBG0_OUT`, `DBG_CTRL1` (`0x06`) drives the
shared pad. Each byte is `[7]EN [6:4]GROUP [3:2]ANT [1:0]SEL` and is decoded
independently, so the two pads can point at unrelated signals — e.g. pin the shared pad
to the `IRQ` group (`irq_out`) while `DBG0` roams the other groups. `GROUP` selects one
of eight source groups (raw RX, decimated IQ, SC, packet/weights, PSRAM, combiner, IRQ);
`DBG_STATUS` (`0x05`) reads both driven pad values back as a connectivity check. `DBG0`
drives 0 during reset and whenever `DBG_CTRL0.EN=0`; the shared pad reverts to the sticky
interrupt whenever `DBG_CTRL1.EN=0`. The probe is feed-forward only and cannot alter
receiver behaviour (TRPR-DBG-004). Full mux encoding and the first-silicon sequence:
`planning/two-pin-digital-debug-plan.md`.

**Board obligation:** both pads can toggle on every 32 MHz edge in raw-RX mode, so route
them short, populate the 0-ohm series-resistor footprint at each ASIC pin (including the
`IRQ_OUT` net — its pad slew was moved to fast for this reason), and probe with a
low-capacitance active probe. Put a ground test point beside each. `IRQ_OUT` can no
longer double as a dedicated analyser trigger while `DBG_CTRL1` is armed — trigger on
`DBG0_OUT` or an `IRQ`-group selection instead.

**Status:** `DBG0_OUT` at slot N16, unconfirmed by the integrator; with `ARRAY_ACQ_N` it
takes the allocation to exactly 27 of 27. Open Risks #52. Self-contained: deleting the
`DBG0_OUT` `info.yaml` entry + `io_placement` entries + ports, dropping `DBG_CTRL1` and
the `dbg_ctrl1` decode, and reverting `IRQ_OUT_OUT` to `rb_irq_out_sticky` + `IRQ_OUT_SL`
to `1'b1` backs the feature out completely.

### PSRAM data bus (4 pads, bidirectional)

Dedicated PSRAM QPI data nibble. JTAG and GPIO have been removed (no TAP in RTL; see Trouper Chip Specification §4.16), so these four pads carry only `PSRAM_SIO[3:0]`.

| Pad name | Dir | Connected to | Description |
|---|---|---|---|
| `PSRAM_SIO[0]` | bidir | APS6404L `SIO0` | PSRAM QPI data bit 0 |
| `PSRAM_SIO[1]` | bidir | APS6404L `SIO1` | PSRAM QPI data bit 1 |
| `PSRAM_SIO[2]` | bidir | APS6404L `SIO2` | PSRAM QPI data bit 2 |
| `PSRAM_SIO[3]` | bidir | APS6404L `SIO3` | PSRAM QPI data bit 3 |

---

## Board wiring — I/Q orientation through the RX chain (2026-08-30)

Trouper sits between four SX1257s and the SX1302, replacing what would otherwise
be a direct radio→concentrator link. I and Q are **not interchangeable**:
swapping them conjugates the signal, which inverts the LoRa chirp direction. The
pad order below is already correct and **must not be "tidied"** — see the
non-adjacency and erratum notes.

### The rule: wire by pin *name*, end to end

| Signal | SX1257 pin | → Trouper pad | → SX1302 pin |
|---|---|---|---|
| I, antenna 0 | 15 `I_OUT` | `IQ_DATA_I_0` (W13) | — |
| Q, antenna 0 | 14 `Q_OUT` | `IQ_DATA_Q_0` (W14) | — |
| I, antenna 1 | 15 `I_OUT` | `IQ_DATA_I_1` (W15) | — |
| Q, antenna 1 | 14 `Q_OUT` | `IQ_DATA_Q_1` (W16) | — |
| I, antenna 2 | 15 `I_OUT` | `IQ_DATA_I_2` (W17) | — |
| Q, antenna 2 | 14 `Q_OUT` | `IQ_DATA_Q_2` (W18) | — |
| I, antenna 3 | 15 `I_OUT` | `IQ_DATA_I_3` (W19) | — |
| Q, antenna 3 | 14 `Q_OUT` | `IQ_DATA_Q_3` (W20) | — |
| Combined I | — | `REMOD_A_I` (N01) | 41 `RADIO_A_IQ[3]` |
| Combined Q | — | `REMOD_A_Q` (N02) | 44 `RADIO_A_IQ[0]` |
| 32 MHz clock | SX1257_1 pin 10 `CLK_OUT` | `IQ_CLK` (W21) | 43 `RADIO_A_CLK_I` |

Name-based wiring reproduces Semtech's own reference topology: the SX1302
datasheet's Table 2-1 peer column maps `RADIO_A_IQ[3]` ← SX125x `DIO4`/`I_OUT`
and `RADIO_A_IQ[0]` ← `DIO1`/`Q_OUT`, i.e. by name. Inserting Trouper in the
middle preserves that as long as both halves follow names.

SX1302 pins 45 / 48 / 49 (`IQ[1]`, `IQ[4]`, `IQ[2]` — TX `I_IN`, `Q_IN`,
`CLK_IN`) are unused: Trouper is receive-only.

### ⚠ Erratum — the SX1257 pin table contradicts itself

`DS_SX1257_V1.2.pdf` pin list, verbatim:

```
14   Q_OUT   O   Digital baseband data output from I (inphase) channel ADC
15   I_OUT   O   Digital baseband data output from Q (quadrature) channel ADC
```

The pin **named** `Q_OUT` is **described** as carrying I, and vice versa. The
table above follows the **names**, because the SX1302 side is name-consistent and
name-based wiring reproduces the reference design. **Do not re-derive this from
the description column.** Resolve it by measurement at bring-up (see
`Test Plan.md` → "I/Q orientation check"), never from the document.

Compounding the trap: pins 14/15 are adjacent in **Q-then-I** ascending order,
while Trouper's pads ascend **I-then-Q**. The visually tidy, non-crossing fanout
at the SX1257 is therefore the **wrong** one. Each antenna's pair must cross.

### SX1302 I and Q are not adjacent — this is fine

Pins 41 and 44 straddle `RADIO_A_MISO` (42) and `RADIO_A_CLK_I` (43), so no pad
ordering yields a clean parallel two-wire run; the pair must fan around two pins
at the SX1302 end regardless. That is a trivial routing cost and **not** a reason
to reorder pads. What matters is that the ascending order matches — I on the
lower pin, Q on the higher — so `N01→41`, `N02→44` routes **without crossing**.

The west-edge interleave (`I0,Q0,I1,Q1,…`) is likewise deliberate: four separate
SX1257s each fan out to one adjacent pad pair. Grouping all I then all Q would
drive every Q trace across four pads.

### Consequences of getting it wrong

There is **no I/Q swap or invert control in the RTL or register map** — this was
considered on 2026-08-30 and deliberately rejected (see below). A wiring error is
a board rework, so it is worth catching at bring-up rather than in a PER sweep.

- **Uniform swap (all four antennas)** — `Z → conj(Z)`, `w → conj(w)`, output
  conjugated. Benign-ish and consistent: a uniform spectral inversion.
- **Per-antenna swap (one branch only)** — the dangerous case. `Z_kl` between a
  swapped and an unswapped branch becomes a pseudo-correlation averaging toward
  zero over random phase, so **that branch gets ≈zero MRC weight while its
  `ZDIAG` power reading stays healthy**. No crash, no flag — a silent drop from
  4-branch to 3-branch diversity (≈1.2 dB) that a bench test would not notice.

**Why no swap register bit:** a mux pair at the combiner *output* is downstream
of the combining, so it can fix only the uniform case — which is equally fixable
by the board rework that caused it — and cannot un-swap a single input branch,
which is the case that actually costs diversity. The mitigation is the bring-up
`Z_kl` check in `Test Plan.md`, which catches both cases at zero silicon cost.

### Clock note

The frozen clock topology is deliberately two-stage. A 32 MHz TCXO fanout buffer
drives the four SX1257 `XTB` inputs with length-matched routes (and never exceeds
the XTB 1.8 V pk-pk limit). SX1257_1 `CLK_OUT` then drives the controlled,
point-to-point clock net to both Trouper `IQ_CLK` (W21) and SX1302 pin 43.
SX1257_2–4 `CLK_OUT` are left NC; never tie clock outputs together. This makes
Trouper's falling-edge I/Q capture source-synchronous to antenna 0 and its
re-modulated output synchronous to the SX1302 Radio-A clock.

The other three SX1257 streams are frequency-locked by their common,
length-matched XTB reference. Their fixed device/PCB phase skew is a recorded
bring-up risk (Open Risk #70), not a CDC: the RTL captures all I/Q pads on the
falling edge, halfway between their rising-edge updates. Confirm the available
eye on hardware when the FPGA fixture arrives. Although the SX1257 pin table
labels `CLK_OUT` as 36 MHz, 32 MHz is a supported reference configuration and
the front ends must be programmed for the 32 MHz `RxAdcTrim` setting.

---

## A40 pad-control tie-offs (shared-padframe integration, 2026-08-28)

The A40 (ACV) workshop padring exposes each pad's full IO-cell control interface to
the core, and has **no output-only cell** — every functional output sits on a
bidirectional pad. `trouper_top.v` therefore drives all pad-control pins itself
(`src/top/trouper_top.v`, "A40 padframe pad-control tie-offs" block) so integration
is a straight wire-up with no assumptions about a padring wrapper. 97 added pad-control
ports (was 106 before `DBG1` was merged onto the `IRQ_OUT` pad on 2026-09-03, which
removed `DBG1`'s 8 constant control outputs and one unused `_IN`).

**Drive-strength encoding.** `PDRV` is a 2-bit code on `bi_t`. Written below in
`info.yaml`-legacy order as `PDRV0,PDRV1` — note this is the *reverse* of the
binary code, so read carefully:

| `{PDRV1,PDRV0}` | written below as | Drive | Measured edge @12 pF (10–90%) |
|---|---|---|---|
| `00` | `0,0` | 4 mA | 4.78 ns |
| `01` | `1,0` | 8 mA | 2.44 ns |
| `10` | `0,1` | 12 mA | 1.68 ns |
| `11` | `1,1` | 16 mA | 1.31 ns |

`bi_24t` (`PSRAM_SCK` only) has no `PDRV` — fixed 24 mA. The mA values come from
a peer project's annotations and are **not** confirmed against a GF180 IO
databook, but they are corroborated by the PDK's own liberty transition times:
the measured edges scale 1.00 / 1.94 / 2.78 / 3.50 against an ideal 1 / 2 / 3 / 4.

Slew `SL` is provisional pending SI review **except `PSRAM_SCK_SL`, which is
fixed** — see the constraint note below the table.

| Pad group | Added control pins (per pad) | Tie value |
|---|---|---|
| 13 input pads (`IQ_DATA_{I,Q}_0..3`, `IQ_CLK`, `RESETB`, `HOST_CS`, `SPI_SCK`, `SPI_MOSI`) | `_PU`, `_PD` | `0`, `0` — on-chip pulls off; the board must keep `HOST_CS` high (pull-up) and `RESETB` low (pull-down or a reset supervisor) until the host drives them; a pull-up on `RESETB` would release reset during power-up |
| `PSRAM_SIO_0..3` (true bidir; `_OUT/_IN/_OE` already existed) | `_IE`, `_CS`, `_SL`, `_PU`, `_PD`, `_PDRV0`, `_PDRV1` | `_IE=~_OE`, `_CS=0`, `_SL=0`, `_PU=0`, `_PD=0`, `_PDRV0=1`, `_PDRV1=1` — input enabled only while the lane is released, CMOS, fast, no pull, max drive. This prevents the uncharacterized `IE=OE=1` state of `gf180mcu_fd_io__bi_t`. |
| `PSRAM_CE_N` (output on `bi_t`) | `_IN`(unused), `_OE`,`_IE`,`_CS`,`_SL`,`_PU`,`_PD`,`_PDRV0`,`_PDRV1` | `_OE=1`, `_SL=0` fast, drive `1,1` max, rest `0` |
| `PSRAM_SCK` (output on `bi_24t`, drive fixed) | `_IN`(unused), `_OE`,`_IE`,`_CS`,`_SL`,`_PU`,`_PD` | `_OE=1`, `_SL=0` fast, rest `0` |
| `REMOD_A_I`, `REMOD_A_Q` (output on `bi_t`) | as `PSRAM_CE_N` | `_OE=1`, `_SL=0` fast, drive `1,1` **max (16 mA, raised from `1,0`/8 mA on 2026-08-30)**, rest `0` |
| `SPI_MISO` (output on `bi_t`) | as `PSRAM_CE_N` | `_OE=1` (Option A: host link point-to-point, per TRPR-SPS-008), `_SL=1` slow, drive `1,0` mid, rest `0` |
| `IRQ_OUT` (output on `bi_t`; shared with `DBG1`) | as `PSRAM_CE_N` | `_OE=1`, `_SL=0` **fast** (changed from slow 2026-09-03), drive `1,0` mid, rest `0`. Fast slew because the `DBG1` debug probe shares this pad and raw-RX mode toggles every 32 MHz edge; the board damps the RPi IRQ net with a series resistor instead (`TRPR-SPS-008` slow-slew choice reversed for this pin). |
| `DBG0_OUT` (output on `bi_t`) | `_IN`(unused), `_OE`,`_IE`,`_CS`,`_SL`,`_PU`,`_PD`,`_PDRV0`,`_PDRV1` | `_OE=1`, `_IE=0` (output-only — never enable a receiver on a pin nothing drives), `_CS=0` CMOS, `_SL=0` **fast**, `_PU=0`/`_PD=0`, drive `1,0` = 8 mA. Fast slew differs from `SPI_MISO` deliberately: raw-RX mode toggles every 32 MHz edge, so the host link's slow-slew setting is not adequate here. |
| `ARRAY_ACQ_N` (emulated open drain on `bi_t`) | `_OUT`,`_IN`,`_OE`,`_IE`,`_CS`,`_SL`,`_PU`,`_PD`,`_PDRV0`,`_PDRV1` | `_OUT=0` always, `_OE` = core drive request (this is the open-drain emulation), `_IE=1`, `_CS=1` **Schmitt** (long shared board net), `_SL=1` slow, **`_PU=1`** (the only pad on the chip with an internal pull enabled — see below), `_PD=0`, drive `0,0` min 4 mA |

**`PSRAM_SCK_SL = 0` is a hard constraint, not a provisional value.** The
APS6404L specifies `t_KHKL` (CLK rise/fall time) as a **maximum of 1.5 ns**,
measured 20–80%. Liberty transitions are 10–90%, so the limit is ≈2.0 ns at
10–90% (`t₂₀₋₈₀ ≈ 0.75 × t₁₀₋₉₀` for a linear ramp). On `bi_24t` at a realistic
~13.6 pF load: `SL=0` gives 1.12 ns (0.84 ns at 20–80%, ~44% margin), while
`SL=1` gives 2.19 ns (1.64 ns at 20–80%) — **a datasheet violation**. `SL=0`
holds up to roughly 28 pF. Do not slow this pad to damp ringing; use a series
resistor instead, and keep it ≲33 Ω so the added RC stays inside `t_KHKL`.

**Why the PSRAM lanes are at max drive.** Under-drive is unfixable once the die
exists — nothing on a board can speed up a weak driver — whereas an over-driven
net can be damped with a series resistor. Drive is therefore biased high
deliberately. For calibration: every silicon-proven design on wafer.space Run 1
(shuttle G801) ran **24 mA** on all bidirectional pads via `bi_24t`, including
several booting from external SPI flash, so 16 mA here is *below* proven-working
drive rather than above it. Series-resistor footprints (0402, populated 0 Ω)
close to the ASIC pin on `SIO[3:0]`, `CE_N`, `SCK` and `REMOD_A_{I,Q}` are the
intended post-silicon lever and should be on the PCB.

**PSRAM power-up state is a board obligation (Open Risks #55 item 5, #69).**
The APS6404L wants SCK low, CE# high (tracking VDD), SIO[3:0] low and no
commands for its first 150 µs, then a software reset. The ASIC cannot hold
that state before its own supply is up. Once powered with `RESETB` low it drives
`PSRAM_SCK` low and `PSRAM_CE_N` high (their `_OE` is tied 1); `PSRAM_SIO[3:0]`
stay Hi-Z, and all internal pulls are off (`_PU`=`_PD`=`0` in the table above). The PCB must therefore carry:
- weak pull-downs on `PSRAM_SCK` and `PSRAM_SIO[3:0]`;
- a pull-up on `PSRAM_CE_N` to the PSRAM supply;
- a low-ESR 1 µF cap next to PSRAM VDD;
- firmware holding `PSRAM_CTRL.PSRAM_EN` off ≥ 150 µs after PSRAM power is
  valid (also Open Risks #55 item 1);
- total PSRAM-net loading within the datasheet's 15 pF characterisation
  limit (the `PSRAM_SCK_SL=0` / drive analysis above assumes ~13.6 pF).

**Verification (2026-08-29).** These values are asserted against this table by
`cocotb/pad_tieoffs` (`cocotb/tests/test_pad_tieoffs.py`, job 5223) — all 96
constants in reset and re-checked every clock through live QPI traffic, plus
`PSRAM_SIO_n_IE == ~_OE` per lane — and structurally by
`sim/tests/test_pad_tieoff_ports.py` (no undriven pad-control output). The
suite was negative-controlled against three injected faults (job 5225). **If a
value in the table below changes, update the RTL, this table, and the expected
table in `test_pad_tieoffs.py` together** — the test reads this document as the
source of truth, not the RTL. See `planning/Traceability.md` §"A40 pad-control
tie-offs".

**`ARRAY_ACQ_N_PU=1` is deliberate and unique.** Every other input pad on the
chip disables its internal pulls, because every other input is always driven by
something on the board. `ARRAY_ACQ_N` is the one pin a board may legitimately
leave unpopulated — a single-chip receiver has no array to synchronise with —
and an undriven input with `IE=1` sits the receiver near mid-rail drawing static
current. The internal pull-up removes that, and holds the pin at its idle level
so nothing can be misread as a peer event.

It is **not** a substitute for the external pull-up. On a real multi-chip net
the board resistor is still mandatory; the internal devices then sit in parallel
with it, one per participating chip, and must be counted in the pull-up sizing
and V_OL budget (Open Risks #53). The functional protection for an unused pin is
`ARRAY_SYNC_CTRL[0] ARRAY_SYNC_EN` (register `0x18`), which resets to 0 — see
`planning/Register Map.md`.

`SPI_MISO_OE` is tied `1` (not gated by `HOST_CS`): the SPI slave already drives
`SPI_MISO=0` when deselected (TRPR-SPS-008) and the host MISO net is point-to-point.
Flip to `~HOST_CS` only if the integrator confirms a shared host-SPI MISO bus.

As of 2026-08-28 the 18 functional ports in `src/top/trouper_top.v` were renamed
to the A40 generator convention `<pad>_<terminal>` — `PSRAM_SIO_{n}_OUT/_IN/_OE`,
`REMOD_A_{I,Q}_OUT`, `PSRAM_SCK_OUT`, `PSRAM_CE_N_OUT`, `SPI_MISO_OUT`,
`IRQ_OUT_OUT` — so the integrator's `A40_ACV.def` matches `trouper_top` verbatim
(no name mapping on hook-up). Testbenches still use the old names and are being
updated separately. Grouper `GRP_*` / AHB `H*` / `IRQ_GROUPER` were die-internal
(south abutment edge), never pads, and were removed entirely on 2026-09-01.

---

## Pad cell type selection (`info.yaml` `io_type`) — reviewed 2026-08-30

`io_type` in `info.yaml` selects the physical IO cell. **This is Trouper's
choice, not the integrator's** — unlike the pull/slew/drive tie-offs above,
there is no core-side pin for it, so it can only be changed here, and only
while `info.yaml` is still open.

| `io_type` | Cell | Core-side control pins |
|---|---|---|
| `input_cmos` | `gf180mcu_fd_io__in_c` | `PU`, `PD` only |
| `input_schmitt` | `gf180mcu_fd_io__in_s` | `PU`, `PD` only |
| `bidirectional` | `gf180mcu_fd_io__bi_t` | full set incl. `CS`, `SL`, `PDRV[1:0]` |
| `bidirectional_24ma` | `gf180mcu_fd_io__bi_24t` | as above but **no `PDRV`** (24 mA fixed) |

Note the asymmetry: on **bidirectional** pads CMOS-vs-Schmitt is a runtime pin
(`CS`, tied 0 = CMOS on all ten). On **input** pads it is not a pin at all —
`in_c` and `in_s` have identical `PU/PD/PAD/Y` interfaces, so the choice exists
only in `info.yaml`. The two cells are both **75 × 350 µm**, so switching one is
a drop-in with no padring geometry or DEF pin change.

### `IQ_CLK` is `input_cmos` — deliberate, do not "fix" to Schmitt

**Decision 2026-08-30: keep CMOS; guarantee edge quality at the board instead.**

`psram_buf_ctrl.v` derives the PSRAM clock as a gated copy of the core clock
(`assign sck = sck_en & clk_32m`) — it does **not** regenerate the waveform, so
`PSRAM_SCK` inherits `IQ_CLK`'s duty cycle directly. The APS6404L requires
`t_CH`/`t_CL` = 0.45–0.55 × `t_CLK` (45–55%). A Schmitt input's rise/fall delays
are deliberately asymmetric, and that asymmetry grows as the process slows:

| Corner | `in_c` duty @32 MHz | `in_s` duty @32 MHz |
|---|---|---|
| FF −40 °C 3v63 | 49.70% | 50.86% |
| TT 25 °C 3v30 | 49.88% | 52.13% |
| **SS 125 °C 2v97** | **50.20%** | **54.90%** ⚠️ |

`in_s` at SS lands 0.1% from the PSRAM's 55% limit — and that assumes a perfect
50% input, before any TCXO duty tolerance. `in_c` holds within 0.3% of ideal at
every corner. CMOS is also the lower-jitter choice, and `IQ_CLK` is both the ΣΔ
sampling clock and the source of the QPI timing budget.

**The board-side obligation this creates:** CMOS has no hysteresis, so a slow or
noisy clock edge can produce *multiple* transitions — extra clock edges, a hard
failure rather than a degradation. Therefore **keep the `IQ_CLK` path short and
buffered close to the package** (`resources/DS_5PB12xx_ClockBuffer.pdf`). If a
breadboard-compatible package is used, the TCXO buffer belongs on the carrier
next to the chip, **not** at the far end of a jumper wire. Fixing a degraded
clock edge with a Schmitt input is the wrong trade: it spends duty-cycle margin
that the table above shows does not exist.

### Host SPI inputs are all `input_schmitt`

`HOST_CS`, `SPI_SCK` and **`SPI_MOSI`** (changed from `input_cmos` 2026-08-30)
are Schmitt. Rationale: all three arrive from the RPi on the same cable, which
may be long jumper wire, so they share the same degraded-edge exposure. `SPI_SCK`
and `HOST_CS` are the most sensitive (a glitch manufactures a clock edge or
aborts a frame), but `MOSI` was made consistent with them since the cell swap is
free and same-size. None of these feed a duty-cycle-critical path, so the
`IQ_CLK` argument above does not apply to them.

`IQ_DATA_{I,Q}_0..3` remain `input_cmos`: short board traces from the SX1257s,
where minimising delay and jitter matters more than hysteresis.

---

## Supply pads (2 pads: VDD_CORE and VSS)

| Pad name | Voltage | Count | Description |
|---|---|---|---|
| `VDD_CORE` | 3.3 V (baseline) | 1 | Core + pad-driver supply. Feeds both the digital core and the padring — there is no separate `VDD_IO` pin; see below. |
| `VSS` | 0 V | 1 | Ground, slot W12. It takes one of the 27 slots, but electrically it is the ground of the whole die: the reference IO cell library gives no way to isolate/segment `VSS` even if desired — it is the one rail every pad, every voltage domain, and (per Open Risks #29) every macro on the MPW shares unconditionally. |

> **Voltage plan (corrected 2026-08-19):** `VDD_CORE` (this pad) also feeds the padring —
> `VDD_NETS`/`GND_NETS` declare one voltage domain and the reference padring template ties
> the core PDN ring straight to the padring's power taps, with no secondary DVDD net or
> extra tap pair instantiated anywhere. 3.3 V baseline (all external parts native 3.3 V),
> so removing the separate `VDD_IO` pad doesn't change baseline behavior — one voltage
> either way, now one pin instead of two. The open item is that 32 MHz SS timing does not close at the 3.0 V slow corner (Open Risks item 1). The **contingency** — split-rail **5 V core / 3.6 V IO** — is *not* a config flip: it needs (a) a genuine secondary voltage domain + its own `dvdd`/`dvss` taps added to the PDN (not present in any current config), and (b) the remaining structural unknowns in Open Risks #27 (ESD/latch-up across the split, power-on rail sequencing, pad-ring IR drop) resolved. The cell-level down-shift itself is SPICE-proven safe (SS = +1.40 ns, DRC/LVS clean, `bi_24t` characterization job 4347). Until the PDN split is actually built, raising core voltage raises the pad rail too — external board-level level shifters on every 3.3 V-only-facing pad are the fallback. See [Open Risks](Open%20Risks.md) #27, `planning/5v-core-voltage-strategy.md` §2026-08-19.

---

## Inter-Project Interconnect (No ASIC Pads)

**None as of 2026-09-01.** Trouper has no inter-project interconnect: Grouper is
not taping out, so the `GRP_*` byte bus, the AHB-Lite `H*` endpoint and
`IRQ_GROUPER` were all removed from `src/top/trouper_top.v`. Every remaining
top-level port is a package pad (or a pad-control tie-off). Host SPI is the sole
register master, and `IRQ_OUT` is the only interrupt output.

Historically this section listed the Grouper register bus (`GRP_ADDR/WDATA/WE/
RE/RDATA/READY`, with an AHB-Lite slave as the eventual target) and the
`IRQ_GROUPER` line, all as die-internal MPW wires consuming no pads. See
`planning/Trouper Chip Specification.md` §5 for the retained requirement IDs.

---

## Pads Not Allocated

- **SX1257 DIO pins:** Not connected to Trouper pads. AFE polling and bring-up remain external to Trouper.
- **SX1257 `CLK_IN`:** Not connected; the radios and ASIC share the board clock reference instead.
- **AFE chip-select / configuration pins:** Not allocated to Trouper package pads in the current revision.
- **Additional PSRAM control pins:** Not required. The current allocation uses dedicated `PSRAM_SCK` and `PSRAM_CE_N`, with `PSRAM_SIO[3:0]` on four dedicated data pads.
- **`sc_lock_in`/`sc_lock_out` (NR2/3 cascade OR-lock):** superseded 2026-08-30 by the
  `ARRAY_ACQ_N` pad above, which does the same job on one bidirectional wired-AND pin
  instead of two unidirectional ones. See the deferred entry at the end of this section
  for the original framing.
- **JTAG / GPIO pins:** Removed. No JTAG TAP is instantiated in the RTL and GPIO was never wired out of the macro; host debug uses the SPI register / PSRAM-readback path. See Trouper Chip Specification §4.16.
- **`sc_lock_in`/`sc_lock_out` (NR2/3 cascade OR-lock) — SUPERSEDED 2026-08-30 by `ARRAY_ACQ_N`:** Previously deferred as "no pad available" against a 26-pad budget — that was against the stale 25-pad count. **2026-08-19:** with `VDD_IO` removed, current pinout is 24 pads. **2026-08-30:** the assigned allocation is confirmed at **28 pads** (later corrected to **27**, 2026-09-03), so the headroom argument is settled — and the headroom was spent, on `ARRAY_ACQ_N` (one bidirectional wired-AND pin doing the same job as these two unidirectional ones). "No pad available" was never the real reason and is now definitively not. `ARRAY_ACQ_N` deliberately does **not** OR into `sc_lock_force` (`SC_FORCE_LOCK`, `reg_bank` 0x19): that register is a diagnostic override with no verified preamble edge behind it, so propagating it between chips would establish an invalid shared time origin. A peer event instead enters `sc_detector` on the idle-gated `sc_lock_sync` port and reconstructs `timing_ref` normally. `IRQ_OUT` could not have doubled as this pin in any case — it is output-only.
