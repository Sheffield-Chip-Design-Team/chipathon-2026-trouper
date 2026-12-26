# Register Map

Internal registers are accessible through a single control path:

1.  **Trouper Host SPI Slave:** the sole register master — external host access (RPi SPI1 CE0; it cannot share a bus, A40 erratum #71).

The second path, the **Grouper Register Bus (`GRP_*`)**, was removed on
2026-09-01 along with the AHB-Lite endpoint and `IRQ_GROUPER`: Grouper is not
taping out. Nothing in the map below changes — the same 7-bit space with the
same semantics is now reached over SPI only, with no arbitration or priority
rule.

This file is the authoritative register-map source for the non-FFT LoRa-MIMO architecture. All addresses below are final for the current planning set. There are no legacy aliases or compatibility mappings.

## Addressing constraint — 7-bit register space

The host SPI frame carries the register address in a single command byte: **bit [7] = R/W# (1 = read, 0 = write), bits [6:0] = register address**. The entire register map therefore lives in `0x00`–`0x7F` (128 slots). This is a hard constraint — new registers must fit in the reserved slots listed below; there is no bank-select or extended-address mechanism.

- All registers are 8-bit. Multi-byte values are big-endian (MSB at lower address).
- Addresses not listed here return `0x00` on read and ignore writes.
- **`0x7F` is permanently reserved** and must never be implemented as a register: the command byte `0x7F` (a write to `0x7F`) is held back as a future protocol-escape code.
- **Burst access:** while `HOST_CS` stays low after the data byte, each additional data byte accesses the next consecutive address (auto-increment, wrapping modulo 128). Exception: the PSRAM debug data ports `PSRAM_DBG_DATA` (`0x76`, read) and `PSRAM_DBG_WDATA` (`0x79`, write) do not auto-increment — repeated bytes re-access the same port (`0x76` re-reads the fetched window byte-by-byte; `0x79` pushes successive bytes into the write shadow).

---

## Host SPI read coherency — firmware contract

`SPI_SCK` is asynchronous to the 32 MHz core clock. `spi_slave` loads the MISO
byte by **directly sampling** the combinational `reg_bank` read tap on the
falling `SPI_SCK` edge that precedes each data byte (`src/control/spi_slave.v`,
MISO load; TRPR-SPS-009) — there is **no synchroniser on the read path**. A
register field whose value can change in the 32 MHz domain may therefore
transition inside that sampling aperture, so a single SPI read of such a field
can return a torn byte, and any bit can go momentarily metastable.

**This is a probabilistic mitigation, not a hardware coherency guarantee.**
The rules below reduce the probability of *accepting* a bad byte; they do not
make the crossing coherent and do not eliminate metastability. Residual CDC
risk remains and is carried under Open Risk #38 ("Route 2" — accepted for this
revision). An on-chip core-domain read snapshot ("Route 1") that would give a
real hardware guarantee is a post-tapeout option. Consequently:

- Do not use a volatile field as the sole input to a safety- or
  correctness-critical decision. Where possible, poll for a **stable
  condition** (a level that, once reached, does not change until firmware acts
  — e.g. `TRAINING_DONE`, `DBG_BUSY` clear) rather than sampling a transient.
- A **frozen** register (below) read with a stable address after its
  completion flag is genuinely coherent — nothing in the core domain is
  changing, so there is no CDC hazard on that read. The probabilistic caveat
  applies only to the **volatile** class.

The write path is **not** affected — completed writes cross into the core on a
persistent toggle + bundled-data mailbox (Open Risk #15, closed) — and neither
is `PSRAM_DBG_DATA` (`0x76`), a handshaked FIFO pop gated by `DBG_BUSY`.

### Which reads are safe as-is

| Class | Registers | Rule |
| --- | --- | --- |
| **Static** — value only changes when the host itself writes it | Fixed IDs `0x00`/`0x01`; the *storage* bits of the `R/W` config registers (`0x04`–`0x0F`, `0x18`, `0x1B`, `0x27`, `0x30`–`0x3F`, `0x70[0]`/`0x70[3]`, `0x72`–`0x74`, `0x77`–`0x78`) | Single read is coherent. **Excludes the self-clearing W1P bits** `SC_FORCE_LOCK` 0x19[0], `WGT_CTRL.W_COMMIT` 0x1E[0], `TACC_NOISE_TRIG` 0x1F[0], `PSRAM_CTRL.PSRAM_CLR_ERR` 0x70[1], `PSRAM_DBG_CTRL.RD_TRIG`/`WR_TRIG` 0x75[0]/[2] — hardware drives these back to 0 one CE period after the write, so a readback is meaningless, not a data source. |
| **Frozen result** — hardware writes the value once, then holds it | `Z_kl` / `ZDIAG_k` (`0x40`–`0x6F`); **final** `N_ACC` (`0x21`–`0x23`); `SC_FIRST_HIT` (`0x28`–`0x2B`); `SC_LOCK_SNAP` (`0x2C`–`0x2F`) | Single read is coherent **only after** the matching completion flag has been *confirm-read* set — `PACKET_STATUS.TRAINING_DONE` 0x1C[4] (or `IRQ_STATUS.NOISE_READY`) for the `Z`/`Zdiag`/`N_ACC` set, `sc_lock`/`SC_FIRST_HIT` non-zero for the SC snapshots. The training accumulator stops at window close and holds until the next arm (`sc_lock` or a `TACC_NOISE_TRIG` write); the SC snapshots hold until the next lock/first-hit. Complete the read within that gap. |
| **Volatile** — a hardware event can change the field between any two SCK edges | `IRQ_STATUS` (`0x02`); `PACKET_STATUS` (`0x1C`); `ACTIVE_STATUS` (`0x1D`); `WGT_CTRL` RO bits (`0x1E[5:1]`); `TRAINING_STATUS` (`0x20`); `SC_STAT` (`0x24`–`0x25`) and `SC_DBG_FLAGS` (`0x26`) — re-assigned from live detector state; do not assume frozen after lock; `TACC_NOISE_TRIG` status (`0x1F[1]`); `PSRAM_STATUS` (`0x71`); `PSRAM_DBG_CTRL.DBG_BUSY` (`0x75[7]`) | Confirm-read, see below. |
| **Not recoverable mid-window (diagnostic only)** | `N_ACC` (`0x21`–`0x23`) *while a training window is running* | `n_acc` increments per accepted `iq_valid` (up to 500 kS/s), i.e. ~8 counts per 3-byte read at 2 MHz — two snapshots will essentially never agree before the window closes. Do **not** confirm-read it mid-window; treat any mid-window value as an approximate progress indicator only. The meaningful read is the frozen final value after `TRAINING_DONE` (row above). |

### Rules for volatile reads (host firmware SHALL)

1. **Never act on a single sample.** Make a control decision (issuing
   `W_COMMIT`, starting a `Z` read, gating on `DBG_BUSY`, …) only after **two
   independent reads of the same address return the same byte**.
2. **"Two independent reads" means two complete command-plus-data
   transactions.** `HOST_CS` SHALL be deasserted between them. Do *not* rely on
   two consecutive bytes of one CS-low burst — burst mode auto-increments the
   address after every data byte, so consecutive bytes normally read
   *different* registers.
3. **Multi-byte volatile values** (e.g. `SC_STAT`) SHALL be read in full in
   each of the two transactions and used only when the two complete copies are
   byte-identical. A value that changes faster than a read takes will never
   confirm — see the *not recoverable mid-window* class (`N_ACC` during a
   training window): do not retry it, treat it as diagnostic only.
4. **Bound the retry.** If N attempts (recommended cap: 4) fail to produce two
   agreeing copies, treat it as a bus error, not as data — do not spin past a
   `W_COMMIT` deadline (TRPR-WGN-004) waiting for convergence.
5. **Frozen banks:** read `Z_kl`/`ZDIAG_k` (`0x40`–`0x6F`) and the final
   `N_ACC` (`0x21`–`0x23`) only after `TRAINING_DONE` has been confirm-read set
   (rules 1–2), completing the burst before the next `sc_lock`/`TACC_NOISE_TRIG`
   re-arms the window; read `SC_FIRST_HIT` (`0x28`–`0x2B`) / `SC_LOCK_SNAP`
   (`0x2C`–`0x2F`) after the corresponding lock/first-hit and before the next
   one. Within that gap a single burst read of the frozen bank is coherent
   (frozen data, stable address — no CDC hazard); e.g. the 49-byte
   `0x40`–`0x6F` `Z`/`Zdiag` burst.
6. **Bursts** that span a mix of static and volatile addresses inherit the
   volatile rule for the whole transaction.

**Cost.** One register read = command byte + data byte = 16 SCK cycles ≈ **8 µs
at 2 MHz** (plus `HOST_CS` setup/hold and the inter-transaction gap). A
confirmed volatile read is a second full transaction, so **≈ +8 µs per
confirmed field** (≈ 16 µs total), not one extra byte. Over the handful of
status polls in a weight-transfer sequence this is on the order of tens of µs —
still negligible against the eigenvector kernel (~2.08–2.28 ms, TRPR-WGN-004)
plus ~0.4 ms of `Z` read + `W` write traffic — and it applies equally at every
SF (the SF7/SF8 replay-delay margin already dominates, TRPR-WGN-004). The
frozen `Z`/`Zdiag` bulk read is a single transaction (rule 5), unaffected.

---

## Address map

| Address | Name | R/W | Reset | Block | Description |
| --- | --- | --- | --- | --- | --- |
| **Global / IRQ / Debug** (`0x00`–`0x07`) | | | | | |
| `0x00` | `CHIP_ID` | R | `0xA7` | — | Chip identification byte |
| `0x01` | `CHIP_REV` | R | `0x01` | — | Silicon revision |
| `0x02` | `IRQ_STATUS` | R | `0x00` | IRQ | Sticky interrupt source bits |
| `0x03` | `IRQ_CLEAR` | W | `0x00` | IRQ | Write 1 to clear matching `IRQ_STATUS` bits |
| `0x04` | `DBG_CTRL0` | R/W | `0x00` | Debug probe | Selector for the dedicated `DBG0_OUT` pad (d0 column of the mux table). [7] `EN`; [6:4] `GROUP`; [3:2] `ANT`; [1:0] `SEL`. Reserved encodings are stored verbatim (**not** clamped) but drive the pad low. Write ignored while `PACKET_ACTIVE`; a rejected write sets `RX_HOLD.CFG_WR_REJECTED`. See `planning/two-pin-digital-debug-plan.md` |
| `0x05` | `DBG_STATUS` | R | `0x00` | Debug probe | [0] `DBG0_PAD_VALUE`; [1] `DBG1_PAD_VALUE` (= the shared `IRQ_OUT` pad); [7:2] 0. Post-mux, post-enable readback — a connectivity check, not a sampled trace |
| `0x06` | `DBG_CTRL1` | R/W | `0x00` | Debug probe | Selector for the shared `IRQ_OUT`/`DBG1` pad (d1 column). Same layout as `DBG_CTRL0`. While `EN=0` the pad carries the sticky interrupt; `EN=1` drives the selected debug source instead. Same `!PACKET_ACTIVE` write gate and `CFG_WR_REJECTED` behaviour. |
| `0x07` | — | — | `0x00` | — | Reserved (former `GPIO_IN`; GPIO removed) |
| **RX / Modem Configuration** (`0x08`–`0x0F`) | | | | | |
| `0x08` | `MIMO_CTRL` | R/W | `0xF0` | Control | [0] `MODE` (0=MRC, 1=passthrough); [7:4] `ANTENNA_EN` |
| `0x09` | `SF_CFG` | R/W | `0x07` | Packet timing | [3:0] spreading factor, direct-coded (7–12, firmware-enforced — not clamped in HW); write ignored unless `RX_HOLD`=1 and `PACKET_ACTIVE`=0 |
| `0x0A` | `BW_CFG` | R/W | `0x00` | ΣΔ Decimator | [0] `bw_sel` LoRa bandwidth (0 = 250 kHz, 1 = 125 kHz); [7:1] reserved; write gated by `RX_HOLD` + `!PACKET_ACTIVE` |
| `0x0B` | `PKT_TIMEOUT_SYMS` | R/W | `0x50` | Packet Control FSM | Packet length limit in LoRa symbols, counted from `timing_ref` through all phases (see 0x0B detail); write ignored unless `RX_HOLD`=1 and `PACKET_ACTIVE`=0 |
| `0x0C` | `SC_THR_HI` | R/W | `0x01` | Schmidl-Cox | Detection threshold [15:8]. RTL consumes bits [11:0] only — values ≥ `0x1000` are unsupported. |
| `0x0D` | `SC_THR_LO` | R/W | `0x00` | Schmidl-Cox | Detection threshold [7:0] |
| `0x0E` | `SC_HITS_REQ` | R/W | `0x02` | Schmidl-Cox | Locks after encoded value + 1 hits. Values 1–3 are normal operation (2–4 hits); 0 is diagnostic-only one-hit mode. Write ignored unless `RX_HOLD`=1 and `PACKET_ACTIVE`=0 |
| `0x0F` | `COMB_CFG` | R/W | `0x10` | MRC Combiner / Re-mod | [2:0] `COMB_POST_GAIN_SHIFT`; [5:4] `REMOD_BACKOFF_SHIFT` (reset 1); [3], [7:6] reserved |
| **Bring-up source** (`0x10`–`0x11`) | | | | | |
| `0x10` | `BRINGUP_CTRL` | R/W | `0x00` | Bring-up source | [0] `EN`: arm the deterministic test source at the **re-modulator input**; [2:1] `MODE` (0 = zero, 1 = signed DC, 2 = fs/4 complex tone, 3 = PRBS); [7:3] 0. **Resets to 0** — the normal datapath is selected out of reset. Gated: write ignored unless `RX_HOLD=1` and `PACKET_ACTIVE=0`, rejection latched in `RX_HOLD.CFG_WR_REJECTED`. The qualified enable also drops continuously if `RX_HOLD` is released. See `planning/foundational-block-bringup-plan.md` (Open Risks #59) |
| `0x11` | `BRINGUP_AMPL` | R/W | `0x00` | Bring-up source | [7:0] signed sample amplitude. The magnitude is clamped to `±64` in hardware — `sd_remod`'s 3rd-order NTF is permanently unstable on input wrap-around, so the bound is functional, not advisory. Same gate as `0x10` |
| **Reserved** (`0x12`–`0x17`) | | | | | |
| `0x12`–`0x17` | — | — | `0x00` | — | Reserved (former `RX_GAIN_SHADOW`/`RX_GAIN_ACTIVE`/`RX_GAIN_CTRL` block; Trouper has no SX1257 SPI/control outputs, so these registers only mirrored software-written values internally — removed, see "Removed registers" below. `0x10`/`0x11` in this former block are now `BRINGUP_CTRL`/`BRINGUP_AMPL`; `0x18`, the last slot, is `ARRAY_SYNC_CTRL`) |
| `0x18` | `ARRAY_SYNC_CTRL` | R/W | `0x00` | Array acquisition sync | [0] `ARRAY_SYNC_EN`: arm the shared `ARRAY_ACQ_N` link. **Resets to 0** — the pin is inert in both directions until firmware opts in, so an unused/unpopulated pad cannot start the receiver. [7:1] reserved. Gated: write ignored unless `RX_HOLD=1` and `PACKET_ACTIVE=0`. See `planning/array-acquisition-sync.md` |
| `0x19` | `SC_FORCE_LOCK` | W | `0x00` | Schmidl-Cox | [0] W1P: manually assert `sc_lock`, bypassing the correlator's hit-count logic. Write ignored while `PACKET_ACTIVE`. Needs `RX_HOLD`=0: with `RX_HOLD`=1 it does nothing and sets no flag |
| `0x1A` | `RX_HOLD` | R/W | `0x01` | Schmidl-Cox / config interlock | [0] `RX_HOLD` (level): 1 = SC detector held disabled (ORed into `sc_clr`) and the gated config registers are writable; 0 = detector may lock and those writes are refused. **Set out of reset — firmware must configure, then clear it to receive.** [1] `CFG_WR_REJECTED` RO sticky, W1C: a gated config write was dropped (includes `0x77`/`0x78`/`0x7A`/`0x7B` written while `PACKET_ACTIVE`, from 2026-12-10) |
| `0x1B` | `SC_ANT_SEL` | R/W | `0x00` | Schmidl-Cox | [1:0] `sc_ant_sel` SC correlator source antenna (0-3); [2] `SC_FILT` SC channel prefilter (integrate-and-dump over 2^sample_shift samples; EXPLORATORY, `planning/sc-prefilter-study-2026-12-09.md`); [7:3] reserved; write gated by `RX_HOLD` + `!PACKET_ACTIVE` |
| **Packet / Weight-Path / Training Control** (`0x1C`–`0x23`) | | | | | |
| `0x1C` | `PACKET_STATUS` | R | `0x00` | Packet Control FSM | [0] `PACKET_ACTIVE`; [3:1] `PACKET_PHASE`; [4] `TRAINING_DONE`; [5] `W_PENDING`; [6] `W_VALID`; [7] `W_MISSED_PACKET` |
| `0x1D` | `ACTIVE_STATUS` | R | `0x10` | Packet Control FSM | [1:0] `ACTIVE_MODE` latched at packet-safe boundary; [7:4] `ACTIVE_ANTENNA_EN`; [3:2] reserved. Reset = FSM defaults (mode 0, antenna_en 0x1) until the first lock latches the shadow |
| `0x1E` | `WGT_CTRL` | R/W | `0x00` | Combiner weight path | [0] `W_COMMIT` (W1P); [1] `W_VALID` (RO); [2] `W_PENDING` (RO); [3] `W_MISSED_PACKET` (RO); [4] `W_COMMIT_LATE` (RO); [5] `W_WR_REJECTED` (RO sticky, W1C); [7:6] reserved |
| `0x1F` | `TACC_NOISE_TRIG` | R/W | `0x00` | Training Accumulator | [0] W1P: arm accumulator for firmware-triggered noise measurement (ignores `sc_lock`); [1] `NOISE_TRIG_REJECTED` (RO sticky, W1C): trigger arrived while `TRAINING_ARMED=1` **or** `PACKET_ACTIVE=1` |
| `0x20` | `TRAINING_STATUS` | R | `0x00` | Training Accumulator | [0] `TRAINING_DONE`; [1] `TRAINING_ARMED`; [7:2] reserved |
| `0x21` | `N_ACC_HI` | R | `0x00` | Training Accumulator | Samples accumulated [17:16] (bits [1:0]; [7:2] read 0) |
| `0x22` | `N_ACC_MID` | R | `0x00` | Training Accumulator | Samples accumulated [15:8] |
| `0x23` | `N_ACC_LO` | R | `0x00` | Training Accumulator | Samples accumulated [7:0] |
| **SC Status / Bring-Up Debug** (`0x24`–`0x2F`) | | | | | |
| `0x24` | `SC_STAT_HI` | R | `0x00` | Schmidl-Cox | Current SC metric numerator `\|C[s]\|^2` telemetry [15:8] |
| `0x25` | `SC_STAT_LO` | R | `0x00` | Schmidl-Cox | Current SC metric numerator `\|C[s]\|^2` telemetry [7:0] |
| `0x26` | `SC_DBG_FLAGS` | R | `0x00` | Schmidl-Cox | [0] `SC_HIT` (hit decision of the most recent symbol evaluation, held until the next one; cleared on re-arm); [2:1] hit counter; [3] `SC_LOCK`; [7:4] reserved |
| `0x27` | `TACC_WINDOW_SYMS` | R/W | `0x08` | Training Accumulator | [3:0] accumulation endpoint in symbols from `timing_ref` (blind mode: block length W); writes below 8 clamp to 8; [4] `BLIND_EN` continuous blind block combining; [5] `TACC_FILT` covariance-path accumulate-and-dump over 2^`sample_shift` samples; [7:6] read 0 |
| `0x28`–`0x2B` | `SC_FIRST_HIT` | R | `0x00` | Schmidl-Cox | First-hit sample-count snapshot [31:0], big-endian ([31:24] at `0x28`) |
| `0x2C`–`0x2F` | `SC_LOCK_SNAP` | R | `0x00` | Schmidl-Cox | Lock sample-count snapshot [31:0], big-endian ([31:24] at `0x2C`) |
| **W Shadow Bank** (`0x30`–`0x3F`) | | | | | |
| `0x30` | `W_0_RE_HI` | R/W | `0x00` | MRC Combiner | Branch 0 real [15:8], int16 Q1.15 |
| `0x31` | `W_0_RE_LO` | R/W | `0x00` | MRC Combiner | Branch 0 real [7:0] |
| `0x32` | `W_0_IM_HI` | R/W | `0x00` | MRC Combiner | Branch 0 imag [15:8] |
| `0x33` | `W_0_IM_LO` | R/W | `0x00` | MRC Combiner | Branch 0 imag [7:0] |
| `0x34` | `W_1_RE_HI` | R/W | `0x00` | MRC Combiner | Branch 1 real [15:8] |
| `0x35` | `W_1_RE_LO` | R/W | `0x00` | MRC Combiner | Branch 1 real [7:0] |
| `0x36` | `W_1_IM_HI` | R/W | `0x00` | MRC Combiner | Branch 1 imag [15:8] |
| `0x37` | `W_1_IM_LO` | R/W | `0x00` | MRC Combiner | Branch 1 imag [7:0] |
| `0x38` | `W_2_RE_HI` | R/W | `0x00` | MRC Combiner | Branch 2 real [15:8] |
| `0x39` | `W_2_RE_LO` | R/W | `0x00` | MRC Combiner | Branch 2 real [7:0] |
| `0x3A` | `W_2_IM_HI` | R/W | `0x00` | MRC Combiner | Branch 2 imag [15:8] |
| `0x3B` | `W_2_IM_LO` | R/W | `0x00` | MRC Combiner | Branch 2 imag [7:0] |
| `0x3C` | `W_3_RE_HI` | R/W | `0x00` | MRC Combiner | Branch 3 real [15:8] |
| `0x3D` | `W_3_RE_LO` | R/W | `0x00` | MRC Combiner | Branch 3 real [7:0] |
| `0x3E` | `W_3_IM_HI` | R/W | `0x00` | MRC Combiner | Branch 3 imag [15:8] |
| `0x3F` | `W_3_IM_LO` | R/W | `0x00` | MRC Combiner | Branch 3 imag [7:0] |
| **Z_kl Pair Readback — 24-bit** (`0x40`–`0x63`) | | | | | |
| `0x40`–`0x45` | `Z_01` | R | `0x00` | Training Accumulator | Pair (0,1): I[31:8] at `0x40`–`0x42`, Q[31:8] at `0x43`–`0x45` |
| `0x46`–`0x4B` | `Z_02` | R | `0x00` | Training Accumulator | Pair (0,2): I[31:8] at `0x46`–`0x48`, Q[31:8] at `0x49`–`0x4B` |
| `0x4C`–`0x51` | `Z_03` | R | `0x00` | Training Accumulator | Pair (0,3): I[31:8] at `0x4C`–`0x4E`, Q[31:8] at `0x4F`–`0x51` |
| `0x52`–`0x57` | `Z_12` | R | `0x00` | Training Accumulator | Pair (1,2): I[31:8] at `0x52`–`0x54`, Q[31:8] at `0x55`–`0x57` |
| `0x58`–`0x5D` | `Z_13` | R | `0x00` | Training Accumulator | Pair (1,3): I[31:8] at `0x58`–`0x5A`, Q[31:8] at `0x5B`–`0x5D` |
| `0x5E`–`0x63` | `Z_23` | R | `0x00` | Training Accumulator | Pair (2,3): I[31:8] at `0x5E`–`0x60`, Q[31:8] at `0x61`–`0x63` |
| **Z_kk Diagonal — 24-bit** (`0x64`–`0x6F`) | | | | | |
| `0x64`–`0x66` | `ZDIAG_0` | R | `0x00` | Training Accumulator | Branch 0 diagonal Σ\|raw_0\|² top 24 bits [31:8]. In noise mode: ≈ σ²_0 · n_acc. Same scale as the Z_kl pairs above. |
| `0x67`–`0x69` | `ZDIAG_1` | R | `0x00` | Training Accumulator | Branch 1 diagonal [31:8] |
| `0x6A`–`0x6C` | `ZDIAG_2` | R | `0x00` | Training Accumulator | Branch 2 diagonal [31:8] |
| `0x6D`–`0x6F` | `ZDIAG_3` | R | `0x00` | Training Accumulator | Branch 3 diagonal [31:8] |
| **External Memory (PSRAM)** (`0x70`–`0x7B`) | | | | | |
| `0x70` | `PSRAM_CTRL` | R/W | `0x00` | PSRAM Buffer | [0] `PSRAM_EN`; [1] `PSRAM_CLR_ERR` (W1P); [2] reserved (inert); [3] `QSPI_OWNER`; [7:4] reserved |
| `0x71` | `PSRAM_STATUS` | R | `0x00` | PSRAM Buffer | [1:0] state; [2] `SAMPLE_SKIP`; [3] `INIT_DONE`; [4] `REPLAY_ACTIVE`; [5] `REPLAY_MISSED`; [6] `OVERFLOW`; [7] `BUF_ACTIVE` |
| `0x72` | `PSRAM_DBG_ADDR_LO` | R/W | `0x00` | PSRAM Buffer | Debug byte address [7:0] (shared by the read fetch and the write commit) |
| `0x73` | `PSRAM_DBG_ADDR_MID` | R/W | `0x00` | PSRAM Buffer | Debug byte address [15:8] |
| `0x74` | `PSRAM_DBG_ADDR_HI` | R/W | `0x00` | PSRAM Buffer | Debug byte address [22:16] (bit [7] reserved) |
| `0x75` | `PSRAM_DBG_CTRL` | R/W | `0x80` | PSRAM Buffer | [0] `RD_TRIG` (strobe, self-clears); [1] `AUTO_INC` (re-arm read fetch after 8-byte drain; **read only** — no effect on `WR_TRIG`); [2] `WR_TRIG` (strobe, self-clears — commit the `PSRAM_DBG_WDATA` shadow to PSRAM at `PSRAM_DBG_ADDR`); [7] `DBG_BUSY` (R only — held during a fetch **or a commit**, while `packet_active=1` or `QSPI_OWNER=1`, and before `qe_init_done`; reads `1` at power-on since PSRAM init has not run yet) |
| `0x76` | `PSRAM_DBG_DATA` | R | `0x00` | PSRAM Buffer | Byte window into last fetched 8-byte IQ sample; 8 consecutive reads drain one sample (byte order: i0,q0,i1,q1,i2,q2,i3,q3); address advances by 8 after the eighth read when `AUTO_INC=1`. Never auto-increments the SPI burst address. |
| `0x77` | `REPLAY_DELAY_LO` | R/W | `0xDC` | PSRAM Buffer | `REPLAY_DELAY_SAMPLES[7:0]` — samples to wait after `TRAINING_DONE` before the delay-line replay starts; write-gated `!packet_active`. Default 1500 (`0x05DC`) ≈ 3 ms covers the measured Grouper rv32emc 8-iteration weight compute plus readout/IRQ overhead |
| `0x78` | `REPLAY_DELAY_HI` | R/W | `0x05` | PSRAM Buffer | `REPLAY_DELAY_SAMPLES[15:8]`; write-gated `!packet_active`. In blind mode (`0x27[4]`) `0x77`–`0x78`[13:0] is the fixed replay delay in units of 64 samples |
| `0x79` | `PSRAM_DBG_WDATA` | W | `0x00` | PSRAM Buffer | Debug **write** byte port (bring-up only). Each SPI write pushes one byte into an 8-byte shadow; 8 writes fill one line, same byte order as `0x76` drains (i0,q0,i1,q1,i2,q2,i3,q3). Does **not** auto-increment the SPI burst address (command byte `0x79` + 8 data bytes = 8 pushes). Reads `0x00`. Commit via `PSRAM_DBG_CTRL.WR_TRIG` (`0x75[2]`). Gated by the same `DBG_BUSY` conditions as reads; no write auto-increment — re-write `0x72`–`0x74` per line. |
| `0x7A` | `PSRAM_RD_TRIM` | R/W | `0x00` | PSRAM Buffer | [3:0] extra wait cycles (0–15) inserted before the first QPI read capture, on all three read sub-FSMs (debug read, del-read, replay `cur_rd` read). Default 0 = datasheet-exact 6-cycle timing, unchanged. Bring-up trim for real board/cable round-trip delay beyond the APS6404L's own `tACLK` (2–5.5 ns) — added 2026-09-13 after FPGA bring-up measured the datasheet's cycle count alone doesn't cover cable propagation delay; see `psram_buf_ctrl.v` `rd_wait_trim` port comment. Unsigned/extra-only by design — the chip's 6-cycle minimum is a hard floor, so no "sample earlier" direction is meaningful. Write ignored while `PACKET_ACTIVE` (rejection sets `RX_HOLD.CFG_WR_REJECTED`, Open Risks #77); use 0–4 for replay: 5 and above overrun the 64-clock sample slot, so keep them for capture-only/debug-read bring-up. [7:4] reserved |
| `0x7B` | `REPLAY_BACKDATE_SYMS` | R/W | `0x01` | PSRAM Buffer | [1:0] whole LoRa symbols (0–3) to start the same-packet replay *before* `timing_ref`: replay base = `timing_ref − n·M`. `sc_detector` evaluates on a free-running symbol grid, so `timing_ref` is never early: it is ≈0.6 symbol late on average at high SNR (≤ ~1.9) and several symbols late at low SNR. Without backdating, the SX1302 gets a shortened preamble (Open Risks #81). Default 1 covers the high-SNR offset, but reaches across the sample lost at a packet end when the next packet locks at once: write 0 at each packet end and 1 again after `SC_HITS_REQ`+1.2 symbols (#77). Does **not** move the training window (still anchored on `timing_ref`). Write-gated `!packet_active`; snapshotted at the `sc_lock` edge. [7:2] reserved |
| **Reserved** (`0x7C`–`0x7F`) | | | | | |
| `0x7C`–`0x7E` | — | — | — | — | Reserved for future growth |
| `0x7F` | — | — | — | — | **Permanently reserved** — the `0x7F` command byte is held back as a future SPI protocol-escape code |

**Occupancy:** 117 implemented + 11 reserved = 128. (Updated 2026-10-03: `REPLAY_BACKDATE_SYMS` implemented at `0x7B` (Open Risks #81), so the reserved slots are now `0x07`, `0x12`–`0x17`, `0x7C`–`0x7E`, `0x7F`. Updated 2026-09-13: `PSRAM_RD_TRIM` implemented at `0x7A` — QPI read-capture bring-up trim, moving one address from reserved to implemented; reserved slots now `0x07`, `0x12`–`0x17`, `0x7B`–`0x7E`, `0x7F`. Updated 2026-09-04: `BRINGUP_CTRL`/`BRINGUP_AMPL` implemented at `0x10`/`0x11` (Open Risks #59) — relocated from `0x06`/`0x07` on the rebase onto `main`, because `0x06` is now `DBG_CTRL1` and `0x07` stays reserved; two addresses moved from the former `RX_GAIN` reserved block to implemented, so the reserved slots are now `0x07`, `0x12`–`0x17`, `0x7A`–`0x7E` and `0x7F`. Updated 2026-09-03: `DBG_CTRL1` `0x06` implemented — the second selector for the split-selector debug mux after `DBG1` was merged onto the `IRQ_OUT` pad (27-pad budget). Updated 2026-08-30: `DBG_CTRL` (now `DBG_CTRL0`) `0x04` and `DBG_STATUS` `0x05` implemented for the two-pin debug probe, reclaiming two of the former `DEBUG_CTRL`/GPIO slots. Also 2026-08-30, two registers added in the same session from opposite directions — both had independently claimed `0x1B`: `SC_ANT_SEL` at `0x1B`, moved out of `BW_CFG[2:1]` because correlator branch routing is not a bandwidth setting; and `ARRAY_SYNC_CTRL` at `0x18`, the last slot of the former `RX_GAIN` block, arming the shared `ARRAY_ACQ_N` link. This line also previously listed `0x1A` as reserved; it is `RX_HOLD`, a real R/W register, so the reserved count was overstated by one and the implemented count understated by one — the real split before those changes was 108 + 20, not the stated 107 + 21. Updated 2026-08-27: `PSRAM_DBG_WDATA` at `0x79` implemented — the debug-write byte port. Updated 2026-07-28: `RX_GAIN_SHADOW_0..3`/`RX_GAIN_ACTIVE_0..3`/`RX_GAIN_CTRL` at `0x10`–`0x18` removed, moving 9 addresses from implemented to reserved. Previously 115 implemented + 13 reserved, corrected 2026-07-26, audit item 24 — that line read "110 implemented + 18 reserved"; both terms were wrong and only their sum happened to be right. (Reserved-slot list as of 2026-09-04: `0x07`, `0x12`–`0x17`, `0x7A`–`0x7E`, `0x7F` — 13 slots.))

---

## Register details

### `0x00` — CHIP_ID (read-only)

Fixed identification value. First register read during bring-up to confirm SPI communication.

| Bits | Field | Description |
| --- | --- | --- |
| [7:0] | `ID` | Always `0xA7` |

---

### `0x01` — CHIP_REV (read-only)

Silicon revision.

| Bits | Field | Description |
| --- | --- | --- |
| [7:0] | `REV` | `0x01` for first tapeout |

---

### `0x02` — IRQ_STATUS (read-only)

Sticky interrupt source bits.

| Bit | Field | Meaning |
| --- | --- | --- |
| [0] | `CORR_LOCK` | Schmidl-Cox detected preamble; Packet Control FSM entered `PREAMBLE_ACQ` |
| [1] | `TRAINING_DONE` | Training accumulator complete; software path may inspect `Z_kl` |
| [2] | `W_MISSED_PACKET` | W was not committed before safe switch; current packet remains bypass |
| [3] | `PACKET_DONE` | Packet Control FSM returned to `IDLE` |
| [4] | `NOISE_READY` | Noise-window accumulation complete. On A40 a packet can still have overwritten the result: clear `IRQ_STATUS` before the trigger, read `N_ACC` and Z, then discard them if `CORR_LOCK` ([0]) is set (erratum #75) |
| [7:5] | — | Reserved |

### `0x03` — IRQ_CLEAR (write-only)

Write 1s to clear corresponding `IRQ_STATUS` bits. Writing 0 leaves a bit unchanged. An event landing on the same clock as the clear wins: the bit stays set.

---

### `0x06` — `DBG_CTRL1` (former GPIO_OUT); `0x07` — Reserved (former GPIO_IN)

`0x04`/`0x05` were reclaimed 2026-08-30 as `DBG_CTRL`/`DBG_STATUS` for the digital debug
probe. `0x06` was reclaimed 2026-09-03 as `DBG_CTRL1`, the second independent selector,
after `DBG1` was merged onto the `IRQ_OUT` pad to hold the pin count at 27 — see
`planning/two-pin-digital-debug-plan.md`. `DBG_CTRL` is now `DBG_CTRL0`. `0x07` stays
reserved.

### `0x10`–`0x11` — BRINGUP_CTRL / BRINGUP_AMPL (former `RX_GAIN` block)

Reclaimed 2026-09-04 for `BRINGUP_SRC`, the deterministic first-silicon sample source (Open Risks #59) — see `planning/foundational-block-bringup-plan.md`. The feature was originally at `0x06`/`0x07` on branch `feat/bringup-src`; it moved to `0x10`/`0x11` (first two slots of the former `RX_GAIN` reserved block) when rebased onto `main`, where `0x06` is `DBG_CTRL1` and `0x07` stays reserved.

`BRINGUP_SRC` injects a known 500 kS/s complex sample stream at the **re-modulator input** so that `sd_remod` can be proven without a working frontend, Schmidl-Cox acquisition, PSRAM replay path, or combiner. A bad 1-bit output stream is then unambiguously `sd_remod`'s fault.

The insertion point is the re-modulator input, not the combiner input: the combiner point had been chosen so one generator would prove both blocks, but MRC mode turned out to be unreachable while the source is armed — `W_valid` is held only during a packet and the armed source requires there be none — leaving the bypass passthrough, a wire, as the entire combiner surface on offer. See `planning/foundational-block-bringup-plan.md` for the full argument and the routing cost that is still open.

**What the source can and cannot reach.** Everything upstream of the injection point is bypassed: the decimator, DC removal, Schmidl-Cox, `training_acc`, PSRAM and `mrc_combiner` are *not* stimulated by it and keep their own independent evidence paths. The armed source takes absolute priority at the mux, ahead of `psram_silence`, `REMOD_BACKOFF_SHIFT` and the `comb_use_mrc` bypass select — a buffer state must never be able to produce silence at the pads (indistinguishable from a dead re-modulator), and the pad signature must be the value written to `BRINGUP_AMPL`, not that value scaled by `COMB_CFG` / `W_valid`. Skipping the backoff is safe because the ±64 clamp already sits inside `sd_remod`'s −3 dBFS stability bound.

The two-pin debug probe's COMB group taps the same node (`remod_in_i/q`), so an armed source is also visible on `DBG0`/`DBG1` — a second, byte-level view of the stimulus with no radio attached.

The generator owns its own 64-clock valid cadence — the whole point is to run with the IQ pads dead — and restarts deterministically from reset in every mode, so a captured stream can be compared against a precomputed reference.

**Board procedure:** set `RX_HOLD` (`0x1A[0]`, already set out of reset), write `BRINGUP_AMPL` (`0x11`) then `BRINGUP_CTRL` (`0x10`), capture `REMOD_A_I`/`REMOD_A_Q` against the shared `IQ_CLK` reference, decimate externally and compare with the known signature, then clear `BRINGUP_CTRL` before releasing `RX_HOLD`.

Two signatures, in increasing order of what they prove:

- **DC** (`MODE=1`): the mean of the ±1 output stream is `BRINGUP_AMPL / 127`, times the interpolator's DC gain (not unity: 516/512 on the filtered phase and 1 on the copied phase). Needs no filter and no phase alignment — computable from a bit count on a logic-analyser capture. Checks I and Q independently.
- **fs/4 tone** (`MODE=2`): decimate by 64 and fit against `A/127·exp(+jπn/2)`. Check the **rotation direction**, not just the magnitude: a swapped or inverted rail leaves both per-rail densities untouched and shows up only as the conjugate tone. This is the check that tests I and Q together.

`MODE=3` (PRBS) is long-run switching stress only; a failed PRBS transfer is hard to diagnose and does not establish modulation fidelity, so DC and tone remain the primary diagnostics. Both are regression-checked against the RTL in `cocotb/tests/test_bringup_src.py`.

JTAG and GPIO were removed from Trouper. There is no JTAG TAP in the RTL, and the
former GPIO direction/output/input path was never wired out of the macro boundary.
The remaining former JTAG/GPIO addresses are unimplemented: reads return `0x00`, writes are ignored.

The four pads formerly described as `TCK_IRQ`/`TMS_GPIO0`/`TDI_GPIO1`/`TDO_GPIO2`
now carry only `PSRAM_SIO[3:0]` on four dedicated pads; `IRQ_OUT` has its own
dedicated pad. See TRPR-PHY-003 and TRPR-IRQ.

---

### `0x08` — MIMO_CTRL (read/write)

| Bits | Field | Description |
| --- | --- | --- |
| [0] | `MODE` | 0 = MRC NR=4 (default); 1 = passthrough |
| [3:1] | — | Reserved, write 0 |
| [7:4] | `ANTENNA_EN` | One bit per antenna; default `0xF` (all enabled) |

`MODE=1` bypasses the MRC path and routes the lowest-numbered enabled antenna directly to the output path. Writes to `MODE` and `ANTENNA_EN` update shadow configuration during an active packet; hardware latches `ACTIVE_MODE` and `ACTIVE_ANTENNA_EN` only when the receiver is idle between packets.

---

### Runtime reconfiguration without reset

Trouper supports configuration changes between packets without a chip reset.
The safe transaction is: (1) wait until `PACKET_STATUS.PACKET_ACTIVE=0`,
(2) write `RX_HOLD=1`, (3) update all structural configuration, check and
clear `RX_HOLD.CFG_WR_REJECTED`, then (4) write `RX_HOLD=0`. `RX_HOLD` blocks
new SC locks but does not abort an active packet, so it is not a substitute for
step 1.

| Register(s) | Mid-packet policy | Result / firmware rule |
| --- | --- | --- |
| `MIMO_CTRL` `0x08` | Accepted into shadow | Mode and antenna mask are latched at the next packet lock; the active packet is unchanged. |
| `SF_CFG`, `BW_CFG`, `PKT_TIMEOUT_SYMS`, `SC_HITS_REQ`, `ARRAY_SYNC_CTRL`, `SC_ANT_SEL`, `TACC_WINDOW_SYMS`, `BRINGUP_CTRL`, `BRINGUP_AMPL` (`0x09`, `0x0A`, `0x0B`, `0x0E`, `0x18`, `0x1B`, `0x27`, `0x10`, `0x11`) | Rejected unless `RX_HOLD=1` and `PACKET_ACTIVE=0` | Structural timing stays coherent; inspect `CFG_WR_REJECTED` after an attempted update. |
| `PSRAM_EN`, `REPLAY_DELAY_SAMPLES`, `REPLAY_BACKDATE_SYMS` (`0x70[0]`, `0x77–0x78`, `0x7B`) | Rejected while active | Change only between packets. |
| W shadow / `W_COMMIT` (`0x30–0x3F`, `0x1E`) | Shadow writes rejected while `W_VALID=1`; commit is defined during a packet | A late commit gives a defined bypass prefix then MRC, never a replay-pointer reset. |
| `SC_THR` / `COMB_CFG` (`0x0C–0x0D`, `0x0F`) | Live, not shadowed | No control-state corruption, but a threshold change can alter acquisition and gain/backoff changes cause output amplitude steps. Change `SC_THR` only with `RX_HOLD`=1 and no packet active, the others while idle; never reduce re-modulator backoff without respecting the input-amplitude limit. |
| `TACC_NOISE_TRIG` (`0x1F`) | Rejected while training or packet-active | Idle-only; `NOISE_TRIG_REJECTED` records an unsafe request. |
| `QSPI_OWNER` / PSRAM debug (`0x70[3]`, `0x72–0x79`) | Ownership defers to a QPI burst boundary; debug requests are serviced only idle | Service/bring-up operations, not live receive reconfiguration. |

---

### `0x09` — SF_CFG (read/write)

Spreading-factor selection for the non-FFT receive path. Direct-coded: the register holds the SF value itself.

| Bits | Field | Description |
| --- | --- | --- |
| [3:0] | `SF` | Spreading factor, valid range 7–12. **Not range-clamped in hardware** — `reg_bank` stores the raw 4-bit write (gated on `RX_HOLD`=1 and `PACKET_ACTIVE`=0 like the other settings). Keeping SF in 7–12 is a firmware responsibility: 0–6 shortens the SC delay depth `M = 2^(SF+sample_shift)` below its intended 256 minimum, and 13–15 pushes `SF+sample_shift` past 15, where `psram_buf_ctrl`'s 15-bit delay-depth term truncates to zero. Deliberate — no clamp is planned (decision 2026-07-26). |
| [7:4] | — | Reserved, write 0 |

This configures `M = 2^SF` for the PSRAM delay line, SC detector, training accumulator, and packet-control timing arithmetic. Like `BW_CFG`, writes are accepted only with `RX_HOLD=1` and `PACKET_ACTIVE=0` — an SF change mid-packet would desynchronize the SC detector's and training accumulator's symbol-length arithmetic (neither has a re-arm mechanism for a live SF change), unlike the PSRAM delay line which explicitly re-arms its warm-up counter on any `sf`/`sample_shift` change.

---

### `0x0A` — BW_CFG (read/write)

| Bits | Field | Description |
| --- | --- | --- |
| [0] | `bw_sel` | LoRa bandwidth select: 0 = 250 kHz (2× oversample, `sample_shift=1`), 1 = 125 kHz (4× oversample, `sample_shift=2`) |
| [7:1] | — | Reserved, write 0 |

The decimator is a fixed R=64 half-band chain (500 kS/s output); bandwidth is **not**
a decimation-ratio change. `bw_sel` selects only `sample_shift`, which sets the
symbol period `M = 1 << (SF + sample_shift)` used by every symbol-domain block (SC
detector, training accumulator, packet-control FSM, PSRAM delay). Writes are ignored
unless `RX_HOLD = 1` and `PACKET_ACTIVE = 0`; a BW (or SF) change re-arms decimator/delay warm-up.

### `0x0B` — PKT_TIMEOUT_SYMS (read/write)

Length of the whole packet in LoRa symbols, counted from `timing_ref` (the estimated
start of the preamble) through every phase. When it runs out the Packet Control FSM
returns to `IDLE` and asserts the `PACKET_DONE` IRQ. Size it for preamble, header and
payload together, plus the replay delay: see "Payload size and dead time" in the
[errata](../docs/A40%20Silicon%20Errata.md).

A false lock lasts as long as a real packet: the value cannot be changed while
`PACKET_ACTIVE` is 1. (Open Risks #64.)

### `0x0C`–`0x0D` — SC_THR (read/write)

Schmidl-Cox detection threshold, big-endian. Reset is `0x0100`: the smallest power of two that keeps the noise false-lock rate ≤ ~1/day in every SF/BW/`SC_FILT` mode (`planning/sc-prefilter-study-2026-12-09.md`). It was `0x01CC`, the legacy `0x7333 / 64`. Firmware should still write the per-mode value. The RTL consumes bits [11:0] only; software must program a value in the range `0x0000`–`0x0FFF`. Bits [15:12] are stored and read back but do not affect detection.

### `0x0E` — SC_HITS_REQ (read/write)

The detector locks after `SC_HITS_REQ + 1` consecutive symbol-hit decisions. Firmware
shall use values 1–3 in normal reception, corresponding to 2–4 required hits. Raw
value 0 is not clamped by hardware and selects a diagnostic-only one-hit mode; it is
for controlled bring-up/characterisation only and must be restored to 1–3 before
normal reception because false-lock immunity is substantially reduced.

### `0x0F` — COMB_CFG (read/write)

Combined post-combiner gain and re-modulator backoff control. Reset `0x10` (`POST_GAIN_SHIFT=0`, `REMOD_BACKOFF_SHIFT=1`).

| Bits | Field | Description |
| --- | --- | --- |
| [2:0] | `COMB_POST_GAIN_SHIFT` | 0-7 bit left shift applied after the combiner's fixed guard divide-by-2 |
| [3] | — | Reserved, write 0 |
| [5:4] | `REMOD_BACKOFF_SHIFT` | Right shift applied before the ΣΔ re-modulator to maintain < −3 dBFS input |
| [7:6] | — | Reserved, write 0 |

Reset values are conservative. Firmware/host may adjust after observing output headroom.

---

### `0x10`–`0x18` — reserved (former RX gain shadow/active/commit control)

Formerly `RX_GAIN_SHADOW_0..3` / `RX_GAIN_ACTIVE_0..3` / `RX_GAIN_CTRL`. Trouper has no SX1257 SPI/control outputs — gain programming is performed externally by board-controller logic, and these registers only mirrored software-written values internally, with no hardware consumer. Grouper is not taped out alongside Trouper. Removed; see "Removed registers" below. All eight addresses now read `0x00` and ignore writes.

**AGC policy (software-owned):** After `IRQ_TRAINING_DONE`, controlling software reads per-antenna preamble power from `ZDIAG_k` (`0x64`–`0x6F`) divided by `n_acc` and compares against its own gain-down / saturation thresholds (external board-controller constants — there are no on-chip AGC threshold registers). One SX1257 LNA gain step per packet, per antenna independently.

**Noise EMA (separate from AGC):** Between packets (`PACKET_ACTIVE=0`), software arms a noise accumulation window via `TACC_NOISE_TRIG` (`0x1F`[0]=1). After `IRQ_TRAINING_DONE` fires in noise mode, `ZDIAG_k ≈ σ²_k × n_acc`. Software maintains σ²_ema[k] ← (1−α)·σ²_ema[k] + α·(ZDIAG_k/n_acc); this supplies optional noise-weighted MRC, which scales each conventional MRC weight by `1/σ²_ema[k]`. For NT=1 diagonal noise, this is the diagonal-MMSE special case—not a full ALMMSE/multi-user detector.

---

### `0x19` — SC_FORCE_LOCK (write-only, W1P)

| Bits | Field | Description |
| --- | --- | --- |
| [0] | `SC_FORCE_LOCK` | W1P: asserts `sc_lock` directly in `sc_detector`, bypassing the correlator's hit-count logic. Ignored while `PACKET_ACTIVE=1`. |

**Purpose:** a bring-up / catastrophic-detector-failure escape hatch, not a packet-recovery mechanism. `sc_detector` has no other firmware-triggerable path into `ST_PREAMBLE_ACQ` — only a genuine hit-count-qualified correlator lock reaches it otherwise. If the correlator itself is suspected non-functional on silicon (as opposed to a merely faded antenna — see `SC_ANT_SEL`, `0x1B`), this proves the rest of the chain (`packet_ctrl_fsm` → PSRAM buffering → combiner → IRQ) is alive without depending on the correlator.

**Not a valid timing reference.** A forced lock latches `timing_ref` from the free-running `sample_count` at the moment of the write, not a symbol-boundary-corrected value derived from a real preamble edge. MRC training off a forced lock is not meaningful — treat the resulting `Z` values as noise, not a channel estimate.

**Register-only; the pin variant was built differently.** This is the SPI/GRP half of the OR-lock scheme sketched for the NR2/3 multi-ASIC cascade (`planning/NR2-multi-ASIC-cascade.md`, `sc_lock_in`/`sc_lock_out` pins) — that scheme's `effective_lock = sc_lock_detected || sc_lock_in` is the same shape as this register's OR into `sc_lock`.

**2026-08-30:** the pad was allocated, as `ARRAY_ACQ_N` (one bidirectional wired-AND pin rather than two unidirectional ones; `planning/array-acquisition-sync.md`). It deliberately does **not** OR into `sc_lock_force`: a peer event enters `sc_detector` on the separate `sc_lock_sync` port, which is idle-gated and reconstructs `timing_ref` with the normal hit-run back-calculation. `SC_FORCE_LOCK` is excluded from the array protocol on purpose — it is a diagnostic override that proves no timing reference was established, so propagating it across chips would set an invalid shared time origin. Keep them separate.

---

### `0x1B` — SC_ANT_SEL (read/write)

| Bits | Field | Description |
| --- | --- | --- |
| [1:0] | `sc_ant_sel` | Which antenna branch (0-3) feeds the SC correlator's `cur_i0/cur_q0`/`del_i0/del_q0` delay-line taps in `psram_buf_ctrl`. Reset 0 (antenna 0, the original fixed behaviour). |
| [7:2] | — | Reserved, write 0 |

Lets firmware route the SC correlator to a different antenna at packet idle time
(e.g. after a noise-mode `Z_kk` energy scan flags antenna 0 as faded). It does
**not** implement the spec's `Σ_j` incoherent 4-branch combine (Open Risk #9) —
the correlator still evaluates exactly one antenna at a time, so acquisition still
fails if the *currently selected* antenna is in a deep fade.

Writes are gated by `RX_HOLD=1` **and** `PACKET_ACTIVE=0`, the same interlock as
`SF_CFG`/`BW_CFG`: `psram_buf_ctrl`'s delay-line addressing must not change
mid-packet.

**History:** this field lived at `BW_CFG[2:1]` (`0x0A`) from its introduction
(2026-07-11) until 2026-08-30. It was moved here because it is Schmidl-Cox
correlator routing, not a bandwidth or decimation setting, and `BW_CFG` merely
happened to have spare bits under the same write gate. `BW_CFG` now carries
`bw_sel` alone.

---

### `0x1C` — PACKET_STATUS (read-only)

**Volatile** — every field here can change on any 32 MHz edge. Apply the
confirm-read rule from *Host SPI read coherency — firmware contract* before
acting on it (e.g. gating a `W_COMMIT` decision on `PACKET_PHASE`/`W_PENDING`).

| Bits | Field | Description |
| --- | --- | --- |
| [0] | `PACKET_ACTIVE` | Packet FSM is not idle |
| [3:1] | `PACKET_PHASE` | 0=IDLE, 1=PREAMBLE_ACQ, 2=W_PENDING, 3=PAYLOAD_ACTIVE |
| [4] | `TRAINING_DONE` | Training accumulator complete this packet |
| [5] | `W_PENDING` | Training is done and W commit is pending |
| [6] | `W_VALID` | Active W bank is valid. Cleared at the packet timeout or reset; a commit applied in IDLE stays set into the next packet and keeps the W shadow locked (issue #73) |
| [7] | `W_MISSED_PACKET` | W missed the current packet safe-switch point. Sticky: held through IDLE (readable after `PACKET_DONE`), cleared at the next packet start |

### `0x1D` — ACTIVE_STATUS (read-only)

| Bits | Field | Description |
| --- | --- | --- |
| [1:0] | `ACTIVE_MODE` | Active mode latched at packet-safe boundary from `MIMO_CTRL.MODE` (0 = MRC, 1 = passthrough) |
| [3:2] | — | Reserved |
| [7:4] | `ACTIVE_ANTENNA_EN` | Latched active antenna mask for the current packet |

### `0x1E` — WGT_CTRL (read/write)

Weight-path commit control and status. Firmware is the sole weight source (there is no hardware weight-generation block).

`W_COMMIT` is pulsed by software after writing the `0x30`–`0x3F` W shadow bank.

| Bits | Field | Description |
| --- | --- | --- |
| [0] | `W_COMMIT` | Write-1 pulse after W shadow writes complete |
| [1] | `W_VALID` | Read-only: active W bank is valid; same persistence as `PACKET_STATUS[6]` |
| [2] | `W_PENDING` | Read-only: training done but W commit not yet received |
| [3] | `W_MISSED_PACKET` | Read-only: W was not committed before safe-switch; current packet stayed bypass. Sticky: held through IDLE, cleared at the next packet start |
| [4] | `W_COMMIT_LATE` | Read-only: `W_COMMIT` arrived after the PSRAM delay-line replay had already started, so a prefix of the packet was combined in bypass before the mid-stream MRC upgrade (partial diversity loss, not a whole-packet miss). Sticky: held through IDLE, cleared at the next packet start or by `PSRAM_CLR_ERR` |
| [5] | `W_WR_REJECTED` | Read-only sticky: a `0x30`–`0x3F` write was dropped by the W-shadow write-lock (writes are blocked while `W_VALID` is high — the combiner reads the shadow live). W1C: write `WGT_CTRL` with bit 5 set to clear |
| [7:6] | — | Reserved |

### `0x1F` — TACC_NOISE_TRIG (W1P + busy rejection status)

Firmware-triggered noise measurement. Writing bit 0 = 1 arms the training accumulator without waiting for `sc_lock`. The accumulator resets all internal state and immediately begins accumulating the next `TACC_WINDOW_SYMS × M` samples. `TRAINING_DONE` fires on completion.

The trigger is an **idle-only** operation. If it arrives while
`TRAINING_ARMED=1` or `PACKET_ACTIVE=1`, it is **rejected** rather than
overwriting an active window or a completed packet's Z snapshot.
`NOISE_TRIG_REJECTED` (bit 1) latches high; clear it by writing `0x02` to
this address. Firmware must retry only after packet completion.

In noise mode (no signal): off-diagonal `Z_kl ≈ 0` (uncorrelated noise); diagonal `ZDIAG_k ≈ σ²_k · n_acc`.

Software EMA flow:
1. Write `0x1F ← 0x01` during idle (no packet in progress)
2. Poll `TRAINING_STATUS.TRAINING_DONE` (or wait for `IRQ_STATUS.NOISE_READY`)
3. Read `ZDIAG_k` at `0x64`–`0x6F` (top 24 bits) for all branches
4. Update per-branch EMA: `sigma2_k ← (1-α)·sigma2_k + α · ZDIAG_k[31:8] / n_acc`

### `0x20`–`0x23` — TRAINING_STATUS / N_ACC (read-only)

Training-window bookkeeping: arm/done flags and the accumulated sample count `n_acc`
(full **18-bit** unsigned, big-endian across `0x21`–`0x23`: `0x21`[1:0] = `[17:16]`,
`0x22` = `[15:8]`, `0x23` = `[7:0]`). The training window is controlled by
`TACC_WINDOW_SYMS` (`0x27`) and spans from `sc_lock` until `timing_ref + TACC_WINDOW_SYMS × M - 1` in live mode. With the 4-bit maximum of 15 symbols, the SF12/BW125 maximum is `15 × 2^(12+2) = 245760` samples, which still fits in 18 bits.

> **Read coherency:** `TRAINING_STATUS` (`0x20`) is **volatile** (confirm-read).
> `N_ACC` (`0x21`–`0x23`) is **frozen and single-read-coherent only after
> `TRAINING_DONE`**; *during* a window it increments per `iq_valid` (up to
> 500 kS/s), far faster than a 3-byte read completes, so a mid-window value
> cannot be confirmed by re-reading — treat it as an approximate progress
> indicator only, never as data. See *Host SPI read coherency — firmware
> contract*.

---

### `0x24`–`0x25` — SC_STAT (read-only)

Current Schmidl-Cox metric numerator telemetry from the detector. This is the exposed `|C[s]|^2` snapshot (`sym_mag_sc[27:13]` plus a zero LSB), not a normalised `Lambda^2[s]` value.

> **Read coherency:** treat as **volatile**, not frozen. `sc_stat` is
> re-assigned continuously from the live detector metric (`sc_detector.v`);
> whether that metric keeps moving after `sc_lock` depends on detector state,
> so firmware SHALL NOT assume it is frozen post-lock. Confirm-read (two
> independent transactions) if a value is needed; see *Host SPI read coherency
> — firmware contract*.

### `0x27` — TACC_WINDOW_SYMS (read/write)

Controls the training accumulator endpoint in whole LoRa symbols from `timing_ref`. Reset is 8. Writes below 8 store 8 to avoid too-short/empty post-lock training windows. Values above the actual transmitted preamble length can include non-preamble symbols and degrade the channel estimate; firmware should set this consistently with the packet preamble profile. The packet-control FSM derives acquisition and W-pending timeouts from the same value.

**[4] `BLIND_EN`** (reset 0, same `RX_HOLD` gate): continuous blind block combining (`planning/blind-combining-direction-2026-12-09.md`). `sc_lock`/`TACC_NOISE_TRIG` are ignored; the accumulator runs a free-running grid of (W+1)-symbol periods (W = [3:0]): W symbols accumulated, `TRAINING_DONE` + IRQ, then a 1-symbol gap in which the host SHALL read Z before the next period re-zeroes it. PSRAM replays continuously at `REPLAY_DELAY`×64 samples behind live (set to a whole number of periods so replay block edges land on the IRQ grid); the combiner is forced to MRC and the W shadow (`0x30`–`0x3F`) stays writable — the host writes W for each output block right after the block IRQ, no `W_COMMIT`. The packet FSM stays idle (`TRAINING_DONE` never reaches it) and the SC detector is held cleared (no lock, including `SC_FORCE_LOCK` and `ARRAY_ACQ` peer requests), so packet mode is unavailable while set. `REPLAY_DELAY` must be non-zero and written before `BLIND_EN` is set: the offset is latched on entry, so later writes take effect only at the next entry.

**[5] `TACC_FILT`** (reset 0, same gate): per-branch accumulate-and-dump over D = 2^`sample_shift` samples (2 at BW250, 4 at BW125) ahead of the correlator; Z is accumulated once per dump on the rounded group mean and `N_ACC` counts dumps. A last, incomplete group is still divided by D and counted, so `Zdiag`/`N_ACC` can read up to one group low (0.12 % at SF7/BW125, less at higher SF). Spatial covariance is unchanged; out-of-band noise is removed. Also usable in packet mode, but `Zdiag`/`N_ACC` then estimate σ²/D, not σ².

### `0x26`, `0x28`–`0x2F` — SC Bring-Up Debug (read-only)

Optional Schmidl-Cox debug visibility intended primarily for FPGA and first-silicon bring-up.

- `SC_DBG_FLAGS` (`0x26`)
  current raw threshold result, hit-counter state, and current `SC_LOCK`
- `SC_FIRST_HIT` (`0x28`–`0x2B`)
  32-bit free-running `iq_valid` sample-count snapshot taken at the first qualifying hit of the eventual lock sequence
- `SC_LOCK_SNAP` (`0x2C`–`0x2F`)
  32-bit free-running `iq_valid` sample-count snapshot taken when `sc_lock` asserts

These registers are debug aids, not part of the normal packet-processing control path.

> **Read coherency:** `SC_DBG_FLAGS` (`0x26`) is **volatile** — it mirrors
> current/pulsed detector state (`sc_lock_dbg`, hit counter, held `sc_hit_dbg`).
> `SC_FIRST_HIT` (`0x28`–`0x2B`) and `SC_LOCK_SNAP` (`0x2C`–`0x2F`) are
> **frozen** once their capture event (first qualifying hit / `sc_lock`) has
> occurred, and hold until the next such event — a single 4-byte burst read of
> either, taken after `sc_lock`, is coherent. See *Host SPI read coherency —
> firmware contract*.

---

### `0x30`–`0x3F` — W vector (read/write)

MRC weight vector `w` (4 complex coefficients, int16 Q1.15). Written by software after computing weights from the Z_kl pairs. The combiner reads this bank directly (no separate active copy); it consumes weights only while `W_VALID` is high, and the bank is **write-locked while `W_VALID` is high** — locked-out writes are dropped and flagged sticky in `WGT_CTRL[5] W_WR_REJECTED`. Sequence: write `0x30`–`0x3F`, then pulse `W_COMMIT`; a late commit after a W-pending timeout upgrades the packet from bypass to MRC at the next combiner burst boundary.

A 17-byte SPI burst (command byte + 16 data bytes starting at `0x30`) loads the full bank in one transaction.

**Precision note:** `mrc_combiner.v` takes `signed [7:0]` weight inputs — only the HI byte of each Q1.15 pair (e.g. `W_0_RE_HI` at `0x30`) actually reaches the combiner; the corresponding LO byte (`0x31`, etc.) is stored and reads back, but the combiner ignores it. Effective weight precision is Q0.7 (int8, ±127), not the full Q1.15 the shadow bank register names imply. Firmware should quantize weights to int8 before committing. Confirmed by `rtl-test/tb/test_weight_gen_spi_flow.py` (SGE job 3286, bit-exact vs. oracle).

---

### `0x40`–`0x63` — Z_kl pair readback, 24-bit (read-only)

All C(4,2)=6 branch-pair cross-correlations from the training accumulator. Each value exposes the **top 24 bits `[31:8]` of the signed int32 accumulator**, big-endian, 3 bytes per component (I then Q), 6 bytes per pair.

> **Read coherency:** a single burst read of `0x40`–`0x6F` is coherent **only
> after** `PACKET_STATUS.TRAINING_DONE` (0x1C[4]) — or `IRQ_STATUS.NOISE_READY`
> for a noise window — has been *confirm-read* set (two independent
> command+data transactions to that address, `HOST_CS` toggled between,
> returning the same byte). The
> accumulators stop at window close and hold until the next `sc_lock` /
> `TACC_NOISE_TRIG`; complete the burst before that re-arm. Reading mid-window
> is undefined. See *Host SPI read coherency — firmware contract*.

> **Precision note:** bits [7:0] of each accumulator are not readable. At realistic operating points the discarded byte is below the statistical noise of the Z estimate itself (training windows of 1k–32k samples); firmware treats the 24-bit value as `Z_kl >> 8`. This cut saves 12 register slots versus full 32-bit readback under the 128-register constraint.

> **External debug access note:** the `Z_kl`/`ZDIAG_k` accumulator flops in `training_acc` have no reset (area optimisation — they are zeroed at every arm event instead; see `planning/blocks/Training Accumulator.md`). Between power-on and the *first* arm (a real `sc_lock` or a `TACC_NOISE_TRIG` write, `0x1F`), these registers hold undefined power-on silicon state, not `0`. Shipped firmware never hits this — it only reads `0x40`–`0x6F` from `handle_training_done()`, gated on `IRQ_TRAINING_DONE` — but an external SPI/AHB debug master reading this range directly (e.g. bring-up scripts, bench tooling) before the first arm will see garbage, not zero. Issue a `TACC_NOISE_TRIG` write first if a deterministic zero is needed before a real packet arrives.

| Addresses | Name | Description |
| --- | --- | --- |
| `0x40`–`0x42` | `Z_01_I` | Pair (0,1) real part Σ raw_0·conj(raw_1), bits [31:8] |
| `0x43`–`0x45` | `Z_01_Q` | Pair (0,1) imaginary part [31:8] |
| `0x46`–`0x48` | `Z_02_I` | Pair (0,2) real part [31:8] |
| `0x49`–`0x4B` | `Z_02_Q` | Pair (0,2) imaginary part [31:8] |
| `0x4C`–`0x4E` | `Z_03_I` | Pair (0,3) real part [31:8] |
| `0x4F`–`0x51` | `Z_03_Q` | Pair (0,3) imaginary part [31:8] |
| `0x52`–`0x54` | `Z_12_I` | Pair (1,2) real part [31:8] |
| `0x55`–`0x57` | `Z_12_Q` | Pair (1,2) imaginary part [31:8] |
| `0x58`–`0x5A` | `Z_13_I` | Pair (1,3) real part [31:8] |
| `0x5B`–`0x5D` | `Z_13_Q` | Pair (1,3) imaginary part [31:8] |
| `0x5E`–`0x60` | `Z_23_I` | Pair (2,3) real part [31:8] |
| `0x61`–`0x63` | `Z_23_Q` | Pair (2,3) imaginary part [31:8] |

Firmware eigenvector path: read all 6 Z_kl pairs, build the 4×4 Hermitian matrix `Z` (the conjugate `Z_lk = conj(Z_kl)` is implied by Hermitian symmetry; diagonals from `ZDIAG_k`), take the principal eigenvector `eigh(Z)[:,-1]` as the MRC weight direction. This achieves near-ideal diversity gain.

A single 49-byte SPI burst (command byte + 48 data bytes starting at `0x40`) reads all pairs plus diagonals (`0x40`–`0x6F`) in one transaction.

---

### `0x64`–`0x6F` — Z_kk diagonal autocorrelation, 24-bit (read-only)

Per-branch `ZDIAG_k = Σ|raw_k[n]|²` over the training window. Top 24 bits `[31:8]` of the 32-bit accumulator — the same scale as the Z_kl off-diagonal pairs above (widened from an earlier 16-bit `[31:16]` readback; see `planning/blocks/Training Accumulator.md`). Matching the off-diagonal scale removes a separate scale-alignment step in the firmware eigenvector solve, and closes a measured ≈0.9 dB combining-gain loss that the 16-bit truncation introduced (see `sim/notebooks/11_training_accumulator.ipynb`).

| Addresses | Field | Description |
| --- | --- | --- |
| `0x64`–`0x66` | `ZDIAG_0` | Branch 0 Σ\|raw_0\|² [31:8] |
| `0x67`–`0x69` | `ZDIAG_1` | Branch 1 Σ\|raw_1\|² [31:8] |
| `0x6A`–`0x6C` | `ZDIAG_2` | Branch 2 Σ\|raw_2\|² [31:8] |
| `0x6D`–`0x6F` | `ZDIAG_3` | Branch 3 Σ\|raw_3\|² [31:8] |

In normal signal mode: `ZDIAG_k ≈ (|h_k|² + σ²_k) · n_acc`.
In noise mode (triggered by `TACC_NOISE_TRIG`): `ZDIAG_k ≈ σ²_k · n_acc`.

---

### `0x70` — PSRAM_CTRL (read/write)

> **Read coherency:** bits [0] `PSRAM_EN` and [3] `QSPI_OWNER` are stable
> host-written storage (single read coherent). Bit [1] `PSRAM_CLR_ERR` is a
> self-clearing W1P — hardware drives it back to 0 one CE period after the
> write, so its readback is not a data source (see the Static-class caveat in
> *Host SPI read coherency — firmware contract*).

| Bits | Field | Description |
| --- | --- | --- |
| [0] | `PSRAM_EN` | 0 = disabled (default); 1 = enable same-packet PSRAM buffering/replay. The **device is mandatory on the board** — "optional" applies to this register default only, never to the hardware; reset-default 0 exists so firmware can own the ≥150 µs power-up delay before enabling. Normal operation sets it to 1 after tPU (policy stated in full at TRPR-PSR-009). Write ignored while `PACKET_ACTIVE` — like `SF_CFG`/`BW_CFG`, toggling this mid-packet would leave `psram_buf_ctrl`'s `buf_active` set with `psram_en` now 0, an inconsistent state its own logic assumes can't happen. |
| [1] | `PSRAM_CLR_ERR` | Write 1 to clear the four sticky PSRAM error flags — `OVERFLOW` and `REPLAY_MISSED` (0x71[6]/[5]), `SAMPLE_SKIP` (0x71[2]) and `W_COMMIT_LATE` (0x1E[4]); self-clears. (Corrected 2026-07-26: this row listed only the first two.) |
| [2] | — | **Reserved, write 0.** Writes are ignored and readback is always zero. Storage is fixed at 8 bytes/sample (int8 I/Q × 4 branches) per TRPR-PSR-005. |
| [3] | `QSPI_OWNER` | 0 = Trouper `psram_buf_ctrl` owns the APS6404L pads for capture/replay (default); 1 = ownership transferred away from the replay controller for a future firmware-managed external-memory mode. Ownership changes take effect only when the PSRAM controller is idle. |
| [7:4] | — | Reserved |

### `0x71` — PSRAM_STATUS (read-only)

Only meaningful when `PSRAM_CTRL.QSPI_OWNER=0` and `PSRAM_CTRL.PSRAM_EN=1`. Exposes the same-packet replay controller state. When `QSPI_OWNER=1`, BUFFERING/REPLAY is suspended and the off-chip memory interface is reserved for a future firmware-managed access mode.

| Bits | Field | Description |
| --- | --- | --- |
| [1:0] | `STATE` | Controller state (0 = UNINIT, 1 = QE_INIT, 2 = WRITE, 3 = REPLAY; see `psram_buf_ctrl.v` `state_dbg`). **There is no IDLE encoding** — do not gate anything on one. For debug readback poll `DBG_BUSY` (0x75[7]) instead; it already folds in `QSPI_OWNER`, `packet_active`, an in-flight fetch or commit, and `!INIT_DONE`. |
| [2] | `SAMPLE_SKIP` | Sticky: an `iq_valid` arrived while the QPI engine was busy and a sample was not captured. Capture and replay alone never set it at 125/250 kHz. A debug access (`0x75`) made while the receiver is capturing sets it and costs one sample. Samples lost while `QSPI_OWNER=1` do **not** set it: do not take the bus during a packet. Clear via `PSRAM_CLR_ERR` (0x70[1]) |
| [3] | `INIT_DONE` | QE init sequence complete |
| [4] | `REPLAY_ACTIVE` | Replay in progress |
| [5] | `REPLAY_MISSED` | Sticky: `packet_end` arrived before replay started |
| [6] | `OVERFLOW` | Sticky: write pointer lapped read pointer |
| [7] | `BUF_ACTIVE` | Same-packet capture window active |

### `0x72`–`0x76`, `0x79` — PSRAM Debug Access Registers

Available when `PSRAM_DBG_CTRL.DBG_BUSY=0` (0x75[7]) — the single gate, which folds in `QSPI_OWNER`, `packet_active`, an in-flight fetch **or commit**, and `!INIT_DONE`. (There is no `STATE=IDLE`; this line said so until 2026-07-26.) Provides host SPI access to arbitrary PSRAM addresses without requiring Grouper firmware — useful for bring-up and post-capture IQ inspection.

**Read (fetch) sequence:**
1. Write 23-bit target byte address to `PSRAM_DBG_ADDR_LO` (`0x72`), `PSRAM_DBG_ADDR_MID` (`0x73`), `PSRAM_DBG_ADDR_HI[6:0]` (`0x74`).
2. Write `0x01` to `PSRAM_DBG_CTRL` (`0x75`) to strobe `RD_TRIG`. `DBG_BUSY` (bit 7) asserts immediately.
3. Poll `PSRAM_DBG_CTRL[7]` until clear (~1 µs at 32 MHz).
4. Read `PSRAM_DBG_DATA` (`0x76`) eight times. Bytes arrive in sample order: i0, q0, i1, q1, i2, q2, i3, q3.
5. To stream further samples: set `AUTO_INC` (`0x75`[1]=1) before triggering — the address advances by 8 after the eighth read and a new fetch begins automatically.

**Write (commit) sequence — bring-up only:**
1. Write the 23-bit target byte address to `0x72`–`0x74` (same registers as the read path).
2. Write the 8 payload bytes to `PSRAM_DBG_WDATA` (`0x79`), in order i0, q0, i1, q1, i2, q2, i3, q3. `0x79` is burst-exempt, so a single command byte `0x79` followed by 8 data bytes fills the line; the port ignores any 9th+ byte until the next commit.
3. Write `0x04` to `PSRAM_DBG_CTRL` (`0x75`) to strobe `WR_TRIG`. `DBG_BUSY` asserts immediately.
4. Poll `PSRAM_DBG_CTRL[7]` until clear (~1 µs at 32 MHz). The 8 bytes are now in PSRAM.
5. There is no write auto-increment: to write the next line, repeat from step 1 with a new address. `AUTO_INC` (`0x75[1]`) affects the read fetch only.

Typical bring-up use: write an address-encoded pattern (each 8-byte line carries its own address as payload), then read every line back and compare — a single sweep that catches stuck `SIO` bits, quad-line shorts, and address aliasing with the decimator/RF path switched off.

`DBG_BUSY` is held (and reads of `0x76` return 0x00) while `packet_active=1` or `QSPI_OWNER=1`. Debug reads and writes are serviced in spare sub-cycles from the `S_WRITE` idle slot (capture writes take priority; a pending fetch is serviced before a pending commit; see TRPR-PSR-017). They are refused during a packet, but outside one each access, and each `AUTO_INC` refetch, drops the next captured sample and sets `SAMPLE_SKIP` (Open Risks #30). If that sample belongs to a preamble, the lock can come one symbol later and the replayed packet is one sample short from there on. Use the debug port with `RX_HOLD` set.

`PSRAM_DBG_DATA` (`0x76`) and `PSRAM_DBG_WDATA` (`0x79`) are exempt from SPI burst address auto-increment: repeated data bytes in a burst re-access the same port, with the port's own internal byte index advancing through the 8-byte line.

---

## Removed registers

The following registers existed in earlier revisions of this map (which spanned `0x00`–`0xEF`) and were **removed** to fit the 7-bit SPI address constraint. None of them had live hardware behind them in the current `trouper_top` integration, with one exception noted below.

| Former address(es) | Name | Reason removed |
| --- | --- | --- |
| `0x10`–`0x13`, `0x14`–`0x17`, `0x18`[0] | `RX_GAIN_SHADOW_0..3`, `RX_GAIN_ACTIVE_0..3`, `RX_GAIN_CTRL.RX_GAIN_COMMIT` | Removed 2026-07-28: Trouper has no SX1257 SPI/control outputs — gain programming is performed externally by board-controller logic, and these registers only mirrored software-written values internally (shadow→active latch in `trouper_top.v`, no SX1257-facing consumer). Grouper is not taped out alongside Trouper. This is the one exception above: these *did* have live `reg_bank`/`trouper_top` hardware before removal, unlike the rest of this table. |
| `0x02`, `0x07`–`0x08` | `CPU_RESET`, `CPU_SRAM_CTRL/STATUS` | No PicoRV32 / CPU SRAM in Trouper |
| `0x0A` | `LOW_BAT_THR` | No hardware; never implemented in RTL. Address `0x0A` is now reused for `BW_CFG` (see active map). |
| `0x13`–`0x15` | `FRONTEND_CFG/STATUS`, `BUF_WR_PTR` | frontend_buf_ctrl and on-chip frontend SRAMs removed (PSRAM delay line replaces them) |
| `0x17`–`0x18`, `0x1C` | `ENERGY_THR`, `SC_CFG.ENERGY_GATE_EN` | Energy gating removed with `noise_est.v` |
| `0x2B`–`0x2E` | `AGC_THR_HI`, `AGC_THR_SAT` | AGC comparison is software-owned; thresholds live host-side, never implemented in RTL |
| `0x35`[7:4] | `WGT_SRC`, `WGT_AUTO_COMMIT`, `WGT_MODE` | Hardware weight_gen removed; firmware is sole weight source |
| `0x48`–`0x4F` | `CORR_MAG_0..3` | Former allocation; reallocated to live `Z_02`/`Z_03` readback. No SC magnitude readback is implemented. |
| `0x52`–`0x57` | `COND_NUM`, `SNR_0`, `NULL_QUALITY` | Firmware scratch diagnostics; no CPU on chip — host keeps its own diagnostics |
| `0x63`–`0x69` | `Z_SHIFT`, `C_POOL`, `CFO_DIAG` | Former allocation; reallocated to live `Z_23`/`ZDIAG` readback. No common shift, pooled phasor, or CFO diagnostic register is implemented. |
| `0x6A`–`0x6B` | `NOISE_WIN_CTRL`, `TACC_REF_SEL` | Legacy single-ref/noise-enable path; superseded by `TACC_NOISE_TRIG` |
| `0xB2`–`0xB4` | `PSRAM_PKT_BYTES`, `PSRAM_RD_OFFSET` | Hardwired 0; pointer telemetry never wired |
| `0xCA`–`0xCD` | `SRAM_DUMP_*` | Frontend SRAMs removed; PSRAM debug access (`0x72`–`0x76` read, `0x79` write) replaces this |
| `0x70`–`0x8F`, `0xD4`–`0xDB`, `0xE0`–`0xE7` low bytes | `Z_kl` bits [7:0] | Z readback narrowed to 24-bit under the 128-register constraint |
| — | SPI extended frame (`0x7F` escape, firmware load) | No CPU SRAM to load; `0x7F` command byte re-reserved for future protocol escape |
| `0x04`–`0x07` | `DEBUG_CTRL`/`JTAG_EN`, `GPIO_DIR`/`OUT`/`IN` | JTAG/GPIO removed. `0x04`/`0x05`/`0x06` now `DBG_CTRL0`/`DBG_STATUS`/`DBG_CTRL1` (debug probe); `0x07` reserved |

If a future revision reinstates any of these features, allocate addresses from the reserved slots (`0x07`, `0x12`–`0x17`, `0x7C`–`0x7F`; corrected 2026-10-03). Corrected 2026-09-02: this line previously listed `0x18` and `0x1A`–`0x1B`, all three of which are live (`ARRAY_SYNC_CTRL`, `RX_HOLD`, `SC_ANT_SEL`), and omitted `0x7F`. Note `0x6C`–`0x6F` — formerly reserved for training-derived metrics — was consumed by the ZDIAG 16-bit→24-bit widening (see active map above).

---

## Address range reservations

| Range | Block |
| --- | --- |
| `0x00`–`0x07` | Global / IRQ (`0x04`–`0x06` debug probe; `0x07` reserved) |
| `0x08`–`0x0F` | RX / modem configuration |
| `0x10`–`0x1B` | `0x10`–`0x17` reserved (former gain/AGC/SX1257 live RX control, removed); `0x18` is `ARRAY_SYNC_CTRL`; `0x19` is `SC_FORCE_LOCK`, Schmidl-Cox; `0x1A` is `RX_HOLD`; `0x1B` is `SC_ANT_SEL` |
| `0x1C`–`0x23` | Packet / weight-path / training control |
| `0x24`–`0x2F` | SC status, `TACC_WINDOW_SYMS`, and bring-up debug |
| `0x30`–`0x3F` | W shadow bank |
| `0x40`–`0x63` | Z_kl pair readback (24-bit) |
| `0x64`–`0x6F` | Z_kk diagonal (24-bit) |
| `0x70`–`0x7B` | External memory (PSRAM) control, debug read/write, replay margin, QPI read-capture trim, and replay backdate |
| `0x7C`–`0x7E` | Reserved (future growth) |
| `0x7F` | Permanently reserved (SPI protocol escape) |
