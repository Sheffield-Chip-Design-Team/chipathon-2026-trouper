# Firmware Spec (Grouper Project for Trouper)

> **A40 (taped out):** there is no Grouper, no `GRP_*` bus and no CPU on or next to the chip. A Raspberry Pi over SPI is the
> only master (`fpga-emul/tools/pi_packet_host.py`). Sections 0 to 0b and 3a (write rules, timeouts, blind mode) apply to it;
> the memory map, the `GRP_*` interface, boot and interrupt sections do not.

This note is the implementation handoff for the ASIC PicoRV32 firmware workstream.

It is intentionally narrower than [blocks/PicoRV32 Integration](blocks/PicoRV32%20Integration.md):
the goal here is to define exactly what someone should build, what is out of scope, and how the
work will be accepted.

## Objective

Deliver PicoRV32 firmware residing in the **Grouper** project that:

- boots from the Grouper CPU SRAM via the SPI firmware-load path.
- services the control-plane tasks for both Grouper and **Trouper**.
- handles the primary weight-computation path for the Trouper MIMO RX datapath via the shared AHB-Lite bus.
- is simple enough to verify against the current register map and RTL.

## Key Architectural Rule

There is currently no dedicated hardware `weight_gen` block in the tapeout plan due to area
pressure.

That means:
- packet detection and training accumulation remain Trouper-owned (hardware).
- weight computation is firmware-owned (residing in Grouper).
- the firmware path is the primary path for MRC-class combining.

The system must still degrade safely if firmware is absent or late, but that degraded mode is no
longer "full baseline MRC". It is a fallback mode such as:
- bypass / passthrough
- strongest-antenna selection
- previous-packet weights, if explicitly accepted by policy

The firmware assignee therefore owns a functional datapath requirement, not just an enhancement
feature.

## Fallback Requirement

Because weights are firmware-computed in the current plan, the firmware spec must explicitly
define late/missing-weight behavior.

The default fallback policy for now should be:
- if no current-packet weights are ready by the safe-switch point, the current packet remains
bypass
- `W_MISSED_PACKET` is treated as a functional event to count and debug
- firmware may optionally reuse old weights later, but only if the team explicitly accepts that
behavior

This fallback policy should be implemented and verified, not left implicit.

## Implementation Scope

The firmware assignee owns:
- PicoRV32 bare-metal runtime
- interrupt handling
- register-bank access helpers
- SPI-master pass-through helpers for SX1257 transactions
- firmware-owned diagnostics registers
- AGC control logic
- primary software weight computation path
- per-branch noise floor estimation (EMA) via periodic Training Accumulator triggers
- ~~optional TX preparation / restore path~~ (out of scope — RX-only ASIC)

The firmware assignee does not own:
- RTL changes required to make the firmware possible
- host-side SPI loader / RPi tooling
- simulation-model algorithm studies outside the firmware control loop
- ChirpStack integration
- FPGA-emulation host utilities

If the assignee needs RTL changes, they should raise them as explicit blockers instead of silently
working around them.

## Interfaces

### CPU memory map

- `0x00000000`–`0x00000FFF`: 4 KiB unified CPU SRAM (in Grouper)
- `0x00010000`–`0x0001007F`: Trouper register bank, 7-bit map `0x00`–`0x7F`, reached over
  the `GRP_*` byte bus (Grouper has priority over the host SPI slave)

> **Corrected 2026-07-26 (audit item 19).** This list previously placed an **SPI master
> peripheral**, an **IRQ controller** and a **JTAG/SWD TAP** "in Trouper" at
> `0x00010100`–`0x000103FF`. None exists: TRPR-SPM-001 removes the SPI master (SX1257
> configuration is external), §4.16 removes JTAG, and interrupt aggregation is not a
> peripheral — it is the sticky `IRQ_STATUS` register inside `reg_bank`, read at `0x02`
> and cleared via `0x03`, driving the `IRQ_OUT` pad and `IRQ_GROUPER` line. The register
> window is also 128 bytes, not 256: the map is 7-bit.

### Primary firmware-visible events

From `IRQ_STATUS` / `IRQ_CLEAR`:
- `IRQ_CORR_LOCK`
- `IRQ_TRAINING_DONE`
- `IRQ_W_MISSED_PACKET`
- `IRQ_PACKET_DONE`
- `IRQ_NOISE_READY`

### Primary firmware-owned outputs

> A40 (job 9813) has no `COND_NUM`, `SNR_0`, `NULL_QUALITY`, `NOISE_WIN_CTRL` or `SX_*` registers. They were removed
> from the RTL (see the removed list in `Register Map.md`). On A40 the host keeps its own diagnostics, and noise
> windows use `TACC_NOISE_TRIG` (`0x1F`).

The firmware must be able to write:
- `COND_NUM`
- `SNR_0`
- `NULL_QUALITY`
- `W` shadow bank
- `W_COMMIT`
- `NOISE_WIN_CTRL`
- `SX_TARGET` / `SX_ADDR` / `SX_DATA` / `SX_CTRL`

### Primary firmware inputs

> **Read coherency (mandatory):** the host SPI read tap is combinational with
> **no synchroniser**, and `SPI_SCK` is async to the core, so volatile status
> fields (`PACKET_STATUS`, `TRAINING_STATUS`, `PSRAM_STATUS`, `WGT_CTRL` RO
> bits, `IRQ_STATUS`, `SC_STAT`/`SC_DBG_FLAGS`, `DBG_BUSY`, …) can return a torn
> or momentarily-metastable byte on a single read. Before acting on one,
> firmware SHALL **confirm-read**: issue **two independent command-plus-data
> transactions to the same address, deasserting `HOST_CS` between them**, and
> accept the value only if both complete bytes agree (bounded retry, then treat
> as a bus error). Two consecutive bytes of one CS-low burst do *not* count —
> burst mode auto-increments the address. Read the frozen banks — `Z`/`Zdiag`
> (`0x40`–`0x6F`) and the final `N_ACC` — only after `TRAINING_DONE` is
> confirm-read set; that bulk read is then a single coherent transaction.
> **Mid-window `N_ACC` is not recoverable** (it counts faster than a read
> completes) — treat it as an approximate progress indicator only. This is a
> **probabilistic mitigation, not a hardware guarantee** — do not use a
> volatile field as the sole input to a correctness-critical decision. Full
> rules and the per-register
> classification: `planning/Register Map.md` § *Host SPI read coherency —
> firmware contract* (spec TRPR-SPS-012, Open Risk #38).

The firmware must be able to read:
- `PACKET_STATUS`
- `ACTIVE_MODE`
- `ACTIVE_ANTENNA_EN`
- `ENERGY_*`
- `SC_STAT`
- `TRAINING_STATUS`
- `N_ACC`
- `Z_SHIFT`
- `Z_j`

## Deliverables

## 0. Config interlock — RX_HOLD (`0x1A`) — READ THIS FIRST

**The receiver comes up disabled.** `RX_HOLD` (`0x1A[0]`) is **set out of
reset**: it holds the SC detector cleared, so no packet can be detected until
firmware clears it. A driver that configures the chip and then waits for a lock
will wait forever.

`RX_HOLD` also gates configuration. These registers are writable **only** while
`RX_HOLD == 1` *and* `PACKET_STATUS.ACTIVE == 0`; outside that window hardware
**drops the write** and latches `CFG_WR_REJECTED` (`0x1A[1]`, RO sticky, W1C):

| Addr | Register |
|---|---|
| `0x09` | `SF_CFG` |
| `0x0A` | `BW_CFG` (`bw_sel`) |
| `0x1B` | `SC_ANT_SEL` (`sc_ant_sel`) |
| `0x0B` | `PKT_TIMEOUT_SYMS` |
| `0x0E` | `SC_HITS_REQ` |
| `0x27` | `TACC_WINDOW_SYMS` |
| `0x10`/`0x11` | `BRINGUP_CTRL` / `BRINGUP_AMPL` |
| `0x18` | `ARRAY_SYNC_CTRL` |

**Required sequence, at boot and for every later reconfiguration:**

```c
asic_cfg_begin();                  /* RX_HOLD = 1 (no-op straight after reset) */
reg_write8(REG_SF_CFG, sf);
reg_write8(REG_BW_CFG, bw);
/* ... remaining gated writes ... */
if (asic_cfg_write_rejected())     /* optional but recommended */
    /* sequence bug: a gated write was dropped */;
asic_cfg_commit();                 /* RX_HOLD = 0 -> detector may lock */
```

Helpers are in `firmware/picorv32/asic_regs.h`. Note `asic_cfg_clear_rejected()`
is a read-modify-write: `reg_bank` takes `rx_hold` from `wdata[0]` on *every*
write to `0x1A`, so clearing the sticky bit naively would release the hold too.

**Why it exists:** it makes "config writable" and "detector able to lock"
mutually exclusive, which is what allows the 32 MHz timing constraints to treat
these registers as quasi-static (Open Risks #43,
`planning/mcp-config-settle-gate-design.md`). It is enforced in hardware, not a
convention — the write is refused, not merely discouraged.

## 0a. Register write timing rules (bench-measured 2026-12-08)

Measured by fuzzing writes at nine packet phases on the Arty bench
(`fpga-emul/tools/reg_fuzz.py`, results `fpga-emul/rf_results/reg_fuzz/summary.md`).
No write hung the chip, and every one recovered by the next packet. The rules:

| Register | Rule |
|---|---|
| §0 gated set | Write only under `RX_HOLD`; otherwise dropped and `CFG_WR_REJECTED` set. |
| `DBG_CTRL0/1` `0x04`/`0x06`, `SC_FORCE_LOCK` `0x19` | Dropped while `PACKET_ACTIVE` (flagged `CFG_WR_REJECTED`). |
| `REPLAY_DELAY` `0x77`/`0x78`, `REPLAY_BACKDATE` `0x7B`, `PSRAM_EN` `0x70[0]` | Dropped while `PACKET_ACTIVE`. The first two set `CFG_WR_REJECTED` (`0x1A[1]`), `PSRAM_EN` sets **no flag**: read back to confirm. After each packet end write `REPLAY_BACKDATE=0`, and 1 again `SC_HITS_REQ`+1.2 symbols later: this keeps the sample lost at the packet end (#77) out of the next replay. At SF7/250 kHz the first write must land within 1.5 ms. `REPLAY_DELAY` longer than the packet means the replay never starts and the packet is lost downstream. |
| W shadow `0x30`–`0x3F` | Dropped from commit until packet end (`W_WR_REJECTED`). Write W only after `TRAINING_DONE`, then commit once. A stray `W_COMMIT` any time from just before the preamble up to `TRAINING_DONE` locks out that packet's real weights. |
| `RX_HOLD` `0x1A` | Never assert while receiving: before training it loses the packet. Any pulse re-anchors the SC symbol grid (benign, ≤ 1 symbol). |
| `QSPI_OWNER` `0x70[3]` | Not gated. Mid-packet it destroys that packet's output; before lock it prevents lock. Bring-up only, with `RX_HOLD` set. |
| `PSRAM_RD_TRIM` `0x7A` | Dropped while `PACKET_ACTIVE` (flagged `CFG_WR_REJECTED`). Before lock a wrong value prevents lock. Set it with `RX_HOLD` set, 0 to 4 only (#77). |
| `PSRAM_DBG_CTRL` `0x75` triggers | Not gated before lock: a debug access during the preamble drops one captured sample (`SAMPLE_SKIP`): the lock can come one symbol later and the replay is one sample short from there on. Use only with `RX_HOLD` set. |
| `SC_FORCE_LOCK` `0x19` | In the gap it starts a fake packet that can overlap the next preamble. Bring-up only. |
| `TACC_NOISE_TRIG` `0x1F` | Rejected while training/active (`NOISE_TRIG_REJECTED`). Trigger only between packets. |
| `SC_THR` `0x0C`/`0x0D`, `COMB_CFG`, `MIMO_CTRL` | Not gated. A new `SC_THR` applies from the next evaluation: change it only with `RX_HOLD` set. |
| `TACC_FILT` `0x27[5]`, `BW_CFG` `0x0A` with `BLIND_EN` | Change only while `BLIND_EN` is 0 and ≥ 2 µs after clearing it, never in the write that sets or clears `BLIND_EN` (§3a). Timing requirement, not a bench finding: `RX_HOLD` does not stop the accumulator in blind mode. |

## 0b. PKT_TIMEOUT_SYMS per SF (Open Risks #14, bench-checked 2026-12-08)

The reset value (80) truncates SF7 payloads above ~26 B: the packet ends T symbols after `timing_ref` while the replay trails by ~9·M + 1516 samples, so a packet fits only if preamble + 4.25 + payload symbols + 9 + 1516/M ≤ T. Firmware must write `PKT_TIMEOUT_SYMS` with `SF_CFG`, using `asic_pkt_timeout_syms()` (`firmware/picorv32/asic_regs.h`):

| SF | BW125 | BW250 |
|---|---|---|
| 7 | 255 (≤152 B) | 255 (≤148 B) |
| 8 | 255 (≤174 B) | 255 (≤174 B) |
| 9 | 180 | 255 (≤197 B) |
| 10 | 100 | 255 (≤219 B) |
| 11 | 110 | 250 |
| 12 | 100 | 255 (≤220 B) |

Values cover the LoRaWAN EU868 max PHY payload (preamble 8, CR 4/5, CRC) with ~3 symbols margin, except where the 8-bit cap limits payloads to the sizes shown (SF7, SF8, and SF9, SF10 and SF12 at 250 kHz). Larger T lengthens the post-packet window in which no new packet can lock, so a deployment with known short payloads should size T down. Bench: synthetic SF7/BW250, SF7/BW125 and SF8/BW250 cut within ~1 symbol of the formula (conservative), and the 148/152/174 B limits pass at T=255; real Heltec SF7/BW250 packets (24/32/64 B) behaved as predicted at T=80 and T=255 (18/18). SF9–12: full-length packets pass in RTL simulation at every setting (`packet_host_long_payload_every_setting`), not on the bench.

## 1. Minimal Bring-Up Firmware

This is the first milestone and must be delivered before AGC or software weights.

### Required behavior
- boot from SPI-loaded image
- **clear `RX_HOLD` after writing the gated configuration** (§0) — without this
  the receiver never locks and every downstream milestone is untestable
- enter a stable main loop
- read and clear IRQs
- update firmware diagnostics registers
- avoid writes outside the intended SRAM/program footprint

### Acceptance criteria
- host can load the image and release `CPU_RESET`
- firmware stays alive and repeatedly services `IRQ_STATUS`
- writes to `COND_NUM`, `SNR_0`, and `NULL_QUALITY` are visible over the register map
- no reserved-bank corruption is observed in the CPU SRAM strategy defined by hardware

## 2. AGC and Noise Floor Estimation Firmware

This is the first tapeout-useful firmware feature.

### Required behavior
- trigger on `IRQ_CORR_LOCK` for AGC updates.
- periodically trigger noise measurement via `TACC_NOISE_TRIG` (0x1F) during idle windows (when `!PACKET_ACTIVE`).
- maintain per-branch `sigma2` estimate via EMA in DMEM.
- read `ENERGY_*` (at lock) and `ZDIAG_k` (after noise trig completion).
- decide whether to adjust gain per branch.
- handle gain-owner semantics cleanly when `CPU_RESET=0`.

### Required policy
- start from the thresholds and gain-step model in [blocks/PicoRV32 Integration](blocks/PicoRV32%20Integration.md).
- use BB gain for fine adjustment first.
- use LNA steps only when BB is at limit or saturation guard is crossed.
- mark any packet whose gain changed as unsuitable for EMA reuse.
- **Noise Measurement Path:** Estimation SHALL use the periodic Training Accumulator trigger mechanism (`TACC_NOISE_TRIG`) and SHALL NOT depend on the PSRAM replay path.

### Acceptance criteria
- gain changes are staged and applied externally (board-level SPI master); Trouper has no on-chip gain-shadow/commit register to observe.
- `sigma2` estimates converge in firmware memory during idle periods.
- AGC converges on a static channel within the planned packet budget.
- firmware never blocks the packet path waiting for AGC or noise measurement completion.

## 3. Software Weight Computation

This is the primary weight path in the current architecture.

### Required behavior
- trigger on `IRQ_TRAINING_DONE`
- read `Z_j` and `Z_SHIFT`
- apply calibration coefficients
- compute weights: the eigenvector method or `W_k = Z_0k` (not `conj(Z_0k)`;
  the combiner computes `Σ w_k·x_k`)
- scale the weights so the combiner output does not clip
- write `W` shadow bank
- pulse `W_COMMIT`
- handle missed-deadline behavior explicitly
- leave a defined fallback output when weights are late

### First supported modes
The assignee should implement in this order:
1. software MRC
2. software SC
3. software EGC
4. optional noise-weighted MRC when per-branch `σ²_ema` estimates are available

The Pi packet host (`pi_packet_host.py`, `eig4.c`) does noise-weighted MRC from the packet's own Z: `|h_k|²` follows from
the cross terms (`Z_kl·Z_lm·Z_mk / |Z_lm|²`, averaged over the pairs l,m), and the rest of `Z_kk` is that branch's noise.
It needs three working antennas; with fewer it only removes the common noise floor.
If the cross terms do not fit one transmitter (another packet on the air), it uses the plain eigenvector instead.

Full `NT=2` ALMMSE is out of scope — this is an NT=1 design. NT=1 noise-weighted
MRC is allowed as the diagonal-noise MMSE special case; it is not a multi-user detector.

### Acceptance criteria
- software-computed `W` matches the reference model for the supported modes within the agreed
fixed-point tolerance
- `W_COMMIT` arrives within the SF6 timing budget under the intended operating mode
- late-commit behavior is observable via `W_PENDING` / `W_MISSED_PACKET`
- fallback behavior on missed commit is defined and demonstrated
- the team can quantify the miss rate under expected operating conditions

## 3a. Blind block combining host loop (`BLIND_EN`, branch `feat/blind-combine`)

Bench-validated 2026-12-09 (`fpga-emul/TODO.md`, `fpga-emul/sw/main.c` `blind_service`):

0. **Config change order (timing rule, Open Risks #43).** `TACC_FILT` (0x27[5]) and `BW_CFG` (0x0A) feed the training-accumulator multiplier, which the signoff SDC times as a 3-cycle path (`training_operand`). `RX_HOLD` does not stop the accumulator while `BLIND_EN` is set, so under `RX_HOLD`: (a) clear `BLIND_EN` with `TACC_FILT` unchanged; (b) wait ≥ 2 µs (64 clocks; the accumulator drains in ≤ ~51); (c) write `TACC_FILT`/window, `BW_CFG`, `SF_CFG`; (d) set `BLIND_EN` with `TACC_FILT` unchanged. Never change `TACC_FILT` in the same write as `BLIND_EN`. Implemented in `fpga-emul/sw/main.c` `blind_set()` and `pi_blind_host.py` `blind_off()`; checked by `cocotb/tests/test_mcp_blind_operand_settle.py`.
1. Under `RX_HOLD`, write `REPLAY_DELAY` (0x77/0x78, units of 64 samples, a whole number of (W+1)-symbol periods) **before** setting `0x27[4]` — the offset is latched on entry.
2. On each `TRAINING_DONE` IRQ, read `N_ACC` + Z (0x40–0x6F) inside the 1-symbol gap (`TRAINING_STATUS[0]` is 1 only during the gap), then clear the IRQ.
3. Delay = 2 periods (pipelined): write the previous block's W first in the gap, compute the new W off-gap. Delay = 1 period requires read + compute + write in the gap (met on a 100 MHz MicroBlaze at SF7/BW250 with 113 samples spare; not assumed for an RPi).
4. W = principal eigenvector of the sum of the last K blocks' Z (K = 4 at SF7–8, K = 2 at SF9+: the window's length in time sets the Doppler tolerance; shorter blocks (W < 8) do not help), **noise-whitened** — the same SNR weighting as §3 item 4 / `planning/noise-weighted-mrc-2026-07.md` (`NW_MODE_SNRW`), but σ² comes from the block stream instead of `TACC_NOISE_TRIG` windows: per-antenna floor d_k = min of Z_kk over the last 64 good blocks (not the gated EMA: in blind mode its gate admits signal blocks, σ² runs high and the `compute_eigvec_snrw_fw` pedestal over-subtracts); eigenvector u of D^−1/2·S·D^−1/2 by power iteration on (that − min diag·I); W = conj(D^−1/2·u). Without whitening a 1–3 dB front-end noise spread makes blind combining worse than one antenna; K = 8 leaves a ~2–6 % SER floor on back-to-back packets (bench, Rayleigh SF7, RPi host). Unshifted 8-iteration power iteration loses ~5 dB at low SNR.
6. Output level: blind W is scale-free, so the host sets it. With full-scale W (max component 127, `COMB_POST_GAIN_SHIFT` 0) the combiner saturates once per-branch input rms ≳ 64 codes (−6 dBFS; 12–47 % of samples at high SNR) — this costs no measurable PER (gr-lora_sdr decode, `fpga-emul/tools/blind_clip_per.py`; LoRa is constant-envelope), so it is a level/AGC concern only — and weak inputs (rms 8) leave the output at −15 to −21 dBFS. Scale W down / raise the post-gain from the noise floor and Zdiag, changing it rarely. The CIFF3 re-modulator stayed stable even at 0 dBFS input (cycle model, `fpga-emul/tools/blind_remod_check.py`); keep `REMOD_BACKOFF_SHIFT` = 1.
5. Drop a block from the sum if `TRAINING_STATUS[0]` read after Z is 0 (read missed the gap) or `N_ACC` is not the full-block value.
5. Write W to 0x30–0x3F; no `W_COMMIT`.

## 4. TX Preparation / Restore — **OUT OF SCOPE**

This is an RX-only ASIC. There is no transmit path, no TDD sequencing, and no PA or T/R switch. This deliverable is permanently removed from scope.

## 5. Null-Steering / Noise-Window Extension

This is explicitly a stretch task.

### Required behavior
- use `IRQ_NOISE_READY`, with the check in `docs/A40 Silicon Errata.md` (#75): the flag alone can cover a spoilt window
- read noise-window `Z_j`
- derive and commit null weights if this path is enabled
- keep a null-quality figure in the host (no register on A40)

### Acceptance criteria
- firmware respects the sequencing documented in the register map
- null-steering mode does not suppress normal training for subsequent packets

## Recommended Phase Order

The assignee should work in this order:
1. bare-metal runtime + build
2. minimal bring-up firmware
3. AGC
4. software MRC
5. SC / EGC software modes
6. null steering

This order is deliberate:
- AGC is more tapeout-relevant than combining mode variants
- MRC should be proven before adding SC and EGC

## Explicit Non-Goals For First Assignment

The first firmware assignment should not include:
- full ALMMSE or any multi-transmitter (NT≥2) algorithm (NT=1 noise-weighted MRC is allowed)
- SIC or advanced multi-user detectors
- dynamic runtime switching among many algorithms
- generic C library integration
- JTAG debug stack development
- polished operator UX or GUI tooling

If these are needed later, they should be separate tasks.

## Handoff Inputs The Assignee Should Use

Primary references:
- [blocks/PicoRV32 Integration](blocks/PicoRV32%20Integration.md)
- [Register Map](Register%20Map.md)
- [DSP Flow](DSP%20Flow.md)
- [System Architecture](System%20Architecture.md)
- [Test Plan](Test%20Plan.md)

The assignee should treat [Register Map](Register%20Map.md) as the interface source of truth and
the PicoRV32 Integration note as the intended behavior source of truth, but should not assume a
hardware `weight_gen` block exists unless the RTL proves otherwise.

## Required Outputs From The Assignee

The firmware assignee should return:
- firmware source tree
- build instructions
- produced image artifacts format (`.elf`, `.bin`, map file)
- register-level description of what the firmware touches
- short timing note for each IRQ path
- test evidence against at least the minimal bring-up and AGC milestones
- test evidence that software weight computation meets or misses the packet deadline under
representative cases

## Definition Of Done

This workstream is done when:
1. the team can boot the PicoRV32 from the host loader reliably
2. the minimal diagnostics firmware is stable
3. AGC behavior is implemented and verified
4. software weight computation is implemented and validated for `NT=1`, or the team explicitly
accepts a non-MRC fallback tapeout mode
5. all remaining extensions are clearly marked as out-of-scope or follow-on

## Open Questions To Resolve Before Assignment

These are small but should be answered explicitly when handing off the work:
- Is `NT=1` software MRC required for tapeout, or is bypass / SC fallback acceptable as the
tapeout baseline?
- ~~Is TX prep/restore in scope for the first assignee, or should firmware stop at RX-only?~~ **Resolved: RX-only. TX is not supported.**
- Should the assignee own the host-side firmware loader, or only the CPU image itself?
- Is null-steering a real milestone or only a research branch?
- Is reuse of previous-packet weights allowed, or must late weights always fall back to bypass?

If these are unresolved, the safe default is:
- RX-only firmware
- AGC in scope
- software `NT=1` MRC in scope
- TX not supported (RX-only ASIC); null-steering/`NT=2` deferred
- late weights fall back to bypass
