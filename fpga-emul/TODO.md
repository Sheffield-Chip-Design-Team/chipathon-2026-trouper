# fpga-emul TODO

Open work for the Arty A7-100T LoRa-MIMO emulator, tracking the block-design and
firmware changes that the MISO front-end test PCB requires. The pin constraints
in `vivado/arty_dsp_emul.xdc` have already been re-pinned to the physical board
(see `miso_frontend_pcb_review_2026-07-08.md`, findings 6 & 7); the items
below are the parts that the XDC alone cannot express and still need BD/firmware
rework.

The MISO front-end test board (AFE) design is at
<https://gitlab.com/m0rtal/miso_frontend>.

## No-AFE measured-replay bring-up — validated 2026-09-06

The `BENCH_CLK=1` image is now a self-contained hardware path for measured
capture replay: Ethernet uploads a complex int8 window to BRAM, the FPGA
locally paces it at 500 ksample/s, `sd_remod` reconstructs the four 1-bit
32 MS/s inputs, and the unmodified `trouper_top` decimator/SC/PSRAM/combiner
path processes it.  The ordinary UDP sample-injection example is preserved;
this replay mode is an additive test path.

- [x] **Replay/channel emulator.** `rtl/axi_inj_ctrl.v` stores up to 16,384
  complex samples and applies per-branch Q1.15 gain/phase plus deterministic
  noise. `tools/run_replay_sweep.py` uploads a capture, configures a condition,
  starts replay, and writes post-run status CSV. The local pace was confirmed
  in hardware at exactly one `inj_valid` pulse per 64 DSP clocks (500 ksample/s).
- [x] **Two-pin trace.** `DBG0_OUT` and the shared IRQ/DBG1 pad are exported by
  `fpga_dsp_wrap` to a 4,096-sample, 32 MHz ILA. This is 128 us of trace and
  costs one RAMB36; a 16,384-sample ILA over-utilised the A7-100T by one RAMB36
  site. UDP control command 11 sets both debug selectors; the replay script
  exposes it as `--debug0`/`--debug1`. Confirmed on hardware with raw I/Q
  (`0x90`,`0x90`): both probe outputs toggle during replay.
- [x] **Firmware receive bring-up contract.** The initial Ethernet replay
  failed with no `sc_hit`/`sc_lock`. Root cause: `RX_HOLD` resets asserted and
  `PSRAM_EN` resets deasserted; `sw/main.c` configured neither, whereas the
  cocotb measured-capture flow explicitly enables/waits for PSRAM and clears
  `RX_HOLD`. Firmware now writes `PSRAM_CTRL.PSRAM_EN`, waits for
  `PSRAM_STATUS.INIT_DONE`, then writes `RX_HOLD=0` after static configuration.
- [x] **Hardware result.** On the attached Arty, replaying
  `lora_20260621_092907_SF7-BW250-Pre8.npy` (2 MS/s source, resampled to
  500 ksample/s; 8,192 samples; start index 138500; flat branches; seed 1)
  reports `SC_DBG_FLAGS=0x0D` (hit + lock), `IRQ_STATUS=0x01` (CORR_LOCK), and
  `PACKET_STATUS=0x77`. An ILA trigger on DBG0=SC-hit captured the pulse.
- [x] **Initial envelope result.** The 1,200-condition gain/phase/noise sweep
  (`3` gain mismatches × `4` phase offsets × `5` nominal SNR values × `20`
  deterministic seeds) completed with no replay timeouts. 1,199/1,200 trials
  asserted SC lock and entered the packet path. The only miss was 3 dB / 0° /
  0 dB / seed 7; replay completed normally but had no SC event. Raw rows:
  `replay_sf7_bw250_envelope_post_bringup.csv`. Treat the RTL noise scale as a
  deterministic stress knob, not calibrated RF SNR, until it is tied to a
  measured input-power reference. The exact purported miss was subsequently
  repeated 20/20 with lock (`replay_seed7_repeat.csv`), so it is not a
  reproducible channel/noise failure; treat the original row as a likely
  completion-status/re-arm reporting race pending a dedicated status-path test.
- [x] **Negative-noise extension.** `run_replay_sweep.py --snr-db` accepts an
  explicit comma-separated list, including negative values. The initial −5 dB
  (noise scale 57) and −10 dB (101) runs each locked 240/240 trials across the
  same gain/phase/seed envelope; rows are in
  `replay_sf7_bw250_negative_snr.csv`. Values below about −18 dB saturate the
  uint8 noise scale at 255, so they are not distinct stress points without a
  wider noise representation.

Reproduce the no-AFE test:

```bash
make -C fpga-emul bench_bitstream
make -C fpga-emul run_eth_fw
python3 fpga-emul/tools/run_replay_sweep.py \
  /srv/eda/shared/lora-mimo-captures/captures/lora_20260621_092907_SF7-BW250-Pre8.npy \
  --source-rate 2000000 --capture-start 138500 --samples 8192 \
  --max-conditions 1 --debug0 0xB0 --debug1 0xB0
```

`0xB0` selects SC group / antenna 0 / selector 0: DBG0 is `sc_hit`, DBG1 is
`sc_lock`. For the raw injected ΣΔ I/Q proof use `0x90` for both selectors.

## Mode A loop soak — validated 2026-12-07

Loops one BRAM capture in hardware (`axi_inj_ctrl` `LOOP_CTRL`/`GAP_LEN`,
0x54/0x58; one pass = capture + gap samples with no idle slot) while the
firmware streams one UDP record per IRQ (`CMD_LOOP_*` 16–18, `PKT_SOAK`).
`tools/run_loop_soak.py` needs no reference model: identical input every
pass means N_ACC/status must repeat and SC_LOCK_SNAP must not drift.
Injector loop TB: `make sim_inj_loop` (SGE job 9697 PASS).

- SC lock steps are not exactly L in general: `sc_clr` restarts the symbol
  grid at packet end, so locks land at end + n·M and slide a few samples per
  pass, wrapping back by M (sawtooth, mean exactly L). The checker requires
  bounded residual (< M) and constant step mod M; Z/W identity is checked only
  when the pass length is grid-locked (printed `--gap` hint).
- Known-bad control (Open Risks #74 fix reverted, `arty_dsp_emul_loopsoak_bad.bit`)
  with replay held off (`REPLAY_DELAY` 0x77/0x78 = 0xFFFF): N_ACC fell 1278 →
  967, one per packet, and the lock residual drifted to −279 → FAIL. Current RTL
  (`arty_dsp_emul_loopsoak_good.bit`): N_ACC 1279 every packet → PASS.
- With the default replay delay, the reverted build also passes (311 packets,
  zero drift): packets end in `S_REPLAY` with SC delay reads paused, so no TDM
  burst is in flight at `sc_clr` and no count is lost. #74 only bit packets
  ending outside replay.
- Z jitter (±6 of 17383 per pass, grid-locked) came from the FPGA stimulus,
  not the chip: the injection `sd_remod` state does not repeat per pass.
  `--mod-sync` (`LOOP_CTRL[2]`, opt-in) clears those modulators for one clock
  on the last gap sample of every pass; the chip input stays uninterrupted.
  With it, 312 passes gave bit-identical Z, W, N_ACC and lock steps (PASS);
  same bitstream without it, 29 distinct Z. Bitstream:
  `arty_dsp_emul_loopsoak_sync.bit` (WNS +0.247 ns). Default stays free-running.

```bash
python3 fpga-emul/tools/run_loop_soak.py \
  /srv/eda/shared/lora-mimo-captures/captures/lora_20260621_092907_SF7-BW250-Pre8.npy \
  --source-rate 2000000 --capture-start 138500 --samples 8192 --gap 32770 --passes 300 --mod-sync
```

## Real-RF packets: Heltec V3 -> RTL-SDR V4 -> FPGA — first run 2026-12-08

`tools/rf_to_fpga.py` drives the Heltec (`lora-capture/firmware/lora_tx_ctl`,
silent at boot, serial `CFG`/`TX`/`STOP`), streams `rtl_sdr` continuously at
2 MS/s tuned 400 kHz low (DC spike out of channel), decimates to 500 kS/s,
energy-detects each burst (re-arms only after the burst ends), and replays
each window once through `trouper_top` (soak firmware, looping off). One CSV
row per real packet: lock, N_ACC, Zdiag, W, status. ~2.3 packets/s. Uses the
`rtl_sdr` pipe rather than pyrtlsdr: two librtlsdr copies are installed and
only the /usr/local RTL-SDR Blog fork supports the V4.

Bench: 60 dB conducted attenuation, Heltec -9 dBm (about -69 dBm at the
dongle). RTL-SDR gain matters as an NF knob: burst-to-floor 22.3 / 28.1 /
32.8 / 34.3 / 37.1 dB at 20.7 / 29.7 / 40.2 / 44.5 / 49.6 dB gain, no ADC
clipping even at 49.6 (raw ±86), so default gain is 49.6.

First results (SF7, Pre8, 8-byte payload, all four branches identical):
BW250 20/20 locks, BW125 20/20 (after fixing a tail re-trigger in the
detector), BW250 + injector noise 100/160/220/255 -> 20/20, 20/20, 18/20, 1/16.
Injector noise is in uncalibrated units on top of the real RF; the 255 run
also lost 4 packets to the script timeout. Limits: 16,384-sample window
(SF7/SF8 only until DDR replay), no real diversity (one receiver).

80 dB attenuation (2026-12-08, Heltec -9 dBm, about -89 dBm at the dongle),
in-band SNR estimate vs RTL-SDR gain: 49.6 -> 17.8 dB (500 kHz) / ~21 dB
(250 kHz); 29.7 -> 8.6 / 11.6; 20.7 -> 2.6 / 5.6; 12.5 -> -4.5 / -1.5; at 7.7
and below the bursts are undetectable. But the raw noise floor is only 2.3 ADC
counts rms at 49.6 and falls to 0.55-0.65 counts (quantization) at <= 20.7, so
low-gain SNR points are 8-bit quantization noise, not thermal. For
negative-SNR sweeps keep gain 49.6 and add calibrated AWGN on the host.

SC acquisition vs in-band SNR (2026-12-08, real Heltec packets at ~21 dB plus
calibrated host AWGN, `rf_to_fpga.py --snr`, SF7/BW250, default SC_THR 0x1CC):
-14..-4 dB 0/36 locks, -2 dB 2/5, 0..+12 dB 49/49. The default threshold is
|C|^2/E^2 > 2*460/8192 = 0.112, i.e. correlation coefficient > 0.335, about
-3 dB SNR, and it is the same value for every SF. LoRa demodulates to -7.5 dB
at SF7 and -20 dB at SF12, so MRC acquisition gives out well before the
demodulator does (the spec, TRPR-SCD-013, only asks for 0 dB). SC_THR is
firmware-writable: next is a per-SF threshold sweep, with noise-only replays
measuring the false-lock rate.

SC_THR sweep (same day, `tools/sc_thr_sweep.py`, 10 saved real packets per
point, identical noise across thresholds, SC_HITS_REQ=2, SF7/BW250):
50% lock at about -1 / -3.5 / -5 / -6.5 / -8 dB for SC_THR 460 / 230 / 115 / 82 / 58;
29 locks on noise everywhere. False locks on 16,000 noise-only symbols: 82 -> 0,
58 -> 0.85/s, 41 -> 7.9/s. 82 gives about 5 dB more sensitivity than the
default with no false locks seen. Threshold scales as rho^2, so a per-SF value
is about 82*256/M; at SF11/SF12 that is only 1-5 LSB of the 12-bit field
(coarse steps, rho_min = 0.0156 at SC_THR=1), so check SF9-SF12 on the bench
before fixing a table. Firmware `CMD_SET_SC_THR` silently drops payloads under
10 bytes. The injector's own noise (`approx_gauss`) has I == Q (byte-swapped
LFSR, same nibble sum) and is correlated sample to sample: it is not AWGN;
use host noise until it is fixed.

## DDR3 sample store (DDR_REPLAY=1) — 2026-12-08, hardware test pending

`BENCH_CLK=1 DDR_REPLAY=1` adds the MIG (Digilent Arty A7-100 `mig.prj`, copied
from realtime-fpga/eth-ddr as `vivado/mig_arty_a7_100.prj`), a second MMCM
cascaded off clk_out1 for 166.666/200 MHz, and `rtl/ddr_sample_reader.v`: an
AXI4 read master on ctrl_clk feeding axi_inj_ctrl as plain wires. Builds without
the flag are unchanged (the injector's `ddr_*` inputs tie to 0).

- Injector registers 0x64-0x7C (`DDR_BASE/LENGTH/CTRL/STATUS/RING/LIMIT/FETCHED`,
  see the axi_inj_ctrl header). `DDR_SRC` swaps the BRAM for DDR; length is
  32-bit; gap/loop/MOD_SYNC unchanged. `ARM` flushes and prefetches; firmware
  arms automatically in REPLAY_START / LOOP_START. Underrun -> zero sample +
  sticky `DDR_STATUS[1]`.
- Firmware: `CMD_DDR_WRITE/CONFIG/READ/STATUS` (19-22), every one acked on 5006
  (`PKT_DDR_ACK`), so uploads are stop-and-wait with retry. DDR at 0x80000000.
- Host: `tools/ddr_io.py`; `run_loop_soak.py --ddr` uploads, spot-verifies
  readback, and reports DDR underrun/AXI error after the run.
- `tb/tb_ddr_replay.v` (`make sim_ddr_replay`): random AR/R stalls and 0-40
  cycle latency; odd length, 4 KB crossings, loop+gap, 3001-sample one-shot at
  4 clk/sample, abort/re-arm mid-burst, stream-mode limit and underrun. PASS
  (SGE job 9704, with sim_inj_loop/replay/spi_reg).
- Next: live streaming via `STREAM` + `DDR_LIMIT` (ring buffer the CPU fills
  from UDP while the reader drains it; the RTL/TB side is already in place).

## Output symbol check (full loop) — validated on hardware 2026-12-08

`rtl/out_capture.v` inside axi_inj_ctrl (registers 0x80-0x94) captures
`trouper_top`'s remod output, CIC-3 decimated by 64 to 500 kS/s, 16,384
samples from replay start. Firmware `CMD_OUT_ARM` / `CMD_OUT_READ` (23/24).
`tools/out_symbol_check.py` replays saved packets and compares LoRa symbols
(`tools/lora_sym.py`) from input and lag-aligned output; it also reports gain
and residual SNR after a complex-gain fit.

- Demodulator check on 10 real windows: 23 symbols each, same explicit header
  every time (±1 bin from fractional CFO). Hence gross = > 1 bin.
- Synthetic check: exact lag on a delayed copy, 0 mismatches; blanking 3
  symbols gives 3 gross mismatches.
- `make sim_out_capture` PASS (SGE job 9705, with the DDR/loop/replay/SPI TBs).
- Only valid in BENCH_CLK builds (capture clock = DSP clock).
- Hardware (`arty_dsp_emul_outcap.bit`, WNS +0.92 ns, 84 BRAM). Symbol
  errors vs the clean packet, input / output:
  - clean, 30 packets: lock, replay, lag 3820 samples, 0 / 0;
  - +3 dB, 12 packets: same, 0 / 0;
  - -3 dB and -6 dB, 12 packets each: no lock, bypass at lag 14, 0 / 0 and 1 / 0.

  So the chip adds no symbol errors on either path.
- Output timeline with a lock: live bypass up to `sc_lock` (about 3 preamble
  symbols go out), then `psram_silence` zeros for about 4 ms, then the full
  replayed packet (preamble backdated plus all 23 payload symbols). This is
  intended RTL; how the SX1302 reacts to it is unmeasured (noted under Open
  Risk #81).
- Residual SNR after the gain fit is about 13 dB clean, of which about -11 dB
  sits within +-60 kHz of DC (most likely the DC-removal high-pass phase).
  With host AWGN it falls to about 6 dB, because the chip correctly strips the
  out-of-band noise; use symbol errors, not residual, at low SNR.
- First ~100 output samples: CIC warm-up plus an I=Q transient from the input
  switching from the idle pins to the injector at replay start (stimulus only).
- Packets whose replayed copy lands past sample 16,384 are flagged TRUNC; use
  `--out-delay` (SF8+).

## 3 h soak with #87 wrap steering — run 2026-12-08

`tools/long_soak.py <window.npy> --hours 3` (BENCH_CLK image with per-pass
output capture). One window is looped (12288 samples + 32770 gap) and every
pass is checked: the lock against its prediction from the programmed pass
lengths, N_ACC, and Z/W hashes. Every `--out-every` passes the chip output is
captured and symbol-checked. Near the 32-bit wrap it stretches one gap so a
training window straddles 2^32 (Open Risk #87). Log: `rf_results/soak3h.jsonl`.

- [x] 119,845 passes, 180 min. Lock residual 0 on 119,844 passes, N_ACC 1279
  and W bit-identical on every trained pass, Z identical except pass 1.
  599 output checks: 0 symbol errors, lag 3817 throughout.
- [x] #87 reproduced: pass 93,064 (timing_ref 2^32-590) got no TRAINING_DONE
  and W_MISSED. The next packet trained normally.
- [x] The one-time -1 sample lock shift after the W_MISSED packet is #84: a
  packet that ends during replay drops its in-flight capture, so that sample
  never reaches the SC symbol grid (`sym_cnt` counts `del_valid`). A packet
  with no replay at its end (no training) keeps the sample, so the grid
  starts one sample earlier and stays there. Confirmed with
  `tools/replay_grid_ab.py` (REPLAY_DELAY 0xFFFF = replay held off: resid -1
  every pass, 0 with replay running). Z is only weakly sensitive to a grid
  shift (the same hash recurs at many offsets).
- [ ] Re-run after the #87 fix to show the straddling pass trains.

## Register-write fuzzing — run 2026-12-08

Firmware `CMD_TIMED_OPS` (25) queues up to 12 register writes/reads, each fired
when `INJ_SAMPLE_CNT` reaches its target (an all-zero-target batch runs at once
and leaves the queue alone). `tools/reg_fuzz.py` writes 50 register/value pairs
at 9 packet phases on the looped window. Per case it captures and decodes the
output of the perturbed pass and the next pass, checks the next pass's records
and sticky flags, and reads PACKET_STATUS straight after the write as ground
truth for gate checks.

- [x] 450 cases: no hang, no gate leak, every case recovered by the next packet.
  The rules are in Firmware Spec §0a; results are in `rf_results/reg_fuzz/summary.md`.
- [x] Harness lessons: PACKET_DONE record positions jitter by up to ~240
  samples (firmware service time), so phase landmarks are taken from the
  latest pass and gate checks use the PACKET_STATUS readback. An `RX_HOLD`
  pulse or PSRAM toggle re-anchors the SC grid, so lock residuals up to ±M are
  benign.
- [x] Z vs SC grid offset (`tools/z_grid_spread.py`, all 256 offsets): Z moves
  by median 0.08 % and at most 0.9 %; firmware W is bit-identical and the
  gain loss is 0.000 dB. The bench channel is rank-1 (one waveform on all four
  branches), so this is a lower bound on W sensitivity.
- [ ] Not covered: SPI CDC (BENCH_CLK has one clock), multi-byte bursts,
  random multi-write sequences, real PSRAM timing for RD_TRIM.

## Automatic MRC benchmark (WIP 2026-07-11)

- [x] Enable MicroBlaze hardware MUL, DIV, and barrel shift; keep FPU/caches off.
- [x] Add the 100 MHz `axi_timer_0` benchmark counter at `0x41C0_0000`.
- [x] Port the current 8-iteration fixed-point eigenvector kernel to `sw/main.c`.
- [x] On `IRQ_TRAINING_DONE`, read the 48-byte matrix over the real internal SPI
  path, compute, write Q1.15 weights, commit, clear the IRQ, and calculate
  compute-only plus end-to-end cycle counts.
- [x] Rebuild/P&R: all constraints met (overall WNS +1.341 ns, WHS +0.051 ns),
  bitstream and 28,192-byte ELF generated and programmed successfully.
- [x] Fix the regenerated build's UARTLite AXI stall. Root cause was FPGA AXI
  helper slaves clocked from absent-at-boot SX1257 `CLK_OUT`, which deadlocked
  shared SmartConnect traffic. They now use free-running MMCM `clk_out2`.
  Follow-up hardware tracing found a second cause: the 100 MHz AXI resets had
  been tied permanently inactive, so UART/SPI/Ethernet IP never received a
  configuration-time reset and powered up indeterminately. They are restored to
  `rst_100m/peripheral_aresetn`; firmware also resets the UART FIFOs before boot
  text so MDM-only processor resets remain deterministic.
- [x] Trigger training and capture the first measured `compute` and `total`
  latency figures. Self-trigger benchmark on the Arty reports
  `n_acc=1024`, `compute=3768 cyc`, `total=3792 cyc` at 100 MHz
  (`37.68 us` / `37.92 us`); result added to the SF timing note.

## Block design / firmware re-pin (from PCB review 2026-07-08)

- [x] **External APS6404L PSRAM.** DONE. `fpga_dsp_wrap` gained a
  `USE_EXT_PSRAM` parameter (default 0 = internal BRAM model for sims; the BD
  sets 1). When 1, four IOBUFs bridge trouper_top's SIO_OUT/OE/IN to the
  bidirectional `psram_sio[3:0]`, and `psram_sck`/`psram_ce_n` become output
  pins. BD creates the ports; XDC constrains JA:
  `psram_sck=D12, psram_ce_n=D13, SIO0=A11, SIO1=G13, SIO2=B11, SIO3=K16`.
- [x] **CLK_OUT sampling clock.** DONE. The DSP domain is now clocked from the
  SX1257 CLK_OUT (matching silicon, where IQ_CLK *is* CLK_OUT), not the MMCM.
  `sx_clk_out` port (**F4, CLK_OUT_2**) → BUFG → `dsp_clk`, feeding
  `fpga_dsp_wrap` and `rst_32m`. XDC has the 32 MHz `create_clock` + async
  `set_clock_groups` vs the MMCM domain. MMCM `clk_out2` clocks the FPGA-only
  AXI control helpers so the bus remains usable before `CLK_OUT` starts.
  - [ ] Add/audit explicit CDC for `axi_inj_ctrl` outputs crossing from MMCM
    `clk_out2` into the SX1257-driven DSP domain.
  - Design intent: the ASIC needs only ONE clock. The board exposes all four
    CLK_OUTs so the other three can be measured against this one to prove they
    are phase-locked before committing the single-clock design to silicon. A
    shared TCXO guarantees *frequency* lock (no drift); static inter-chip *phase*
    skew and RX pipeline latency are open questions. The SX1257 datasheet does
    not guarantee that synchronized RFFE_RST aligns internal divider state,
    sampling-clock phase, ADC latency, or RF PLL phase. See
    `SX1257_CLOCK_RESET_SYNCHRONIZATION.md` and the "Clock-sync measurement
    harness" item below.
  - Pin choice: F4 is the ONLY one of the four CLK_OUTs on a P-side MRCC pin, so
    it is the only one the FPGA accepts as a single-ended clock. A single-ended
    clock is legal only on the P (master) pin — the dedicated low-skew route to
    the clock buffers is bonded to P; an N pin reaches the clock tree only via
    the differential input buffer, so the placer rejects it (Place 30-876). The
    review's preferred C15 (0 Ω) is N-side and electrically unusable as a clock.
    F4 has 200 Ω series (measure the edge). Pairing (Vivado-verified on this part):
    | CLK_OUT | pin | P/N | P-partner | partner status |
    |---|---|---|---|---|
    | 1 | F3 | N | F4 | = CLK_OUT_2 (our clock) |
    | 2 | **F4** | **P** | F3 | **USE THIS** |
    | 3 | D3 | N | E3 | = Arty 100 MHz oscillator — dead end |
    | 4 | C15 | N | D15 | = JB pin 3, n/c — respin target |
  - **BOARD RESPIN FIX**: move the CLK_OUT_4 net one pin, C15 → D15 (JB pin 3),
    the P-partner of the same L12_15 pair — a P-side MRCC on the 0 Ω JB header,
    so it is both clock-legal *and* clean-edged. (CLK_OUT_3 can't be rescued:
    its P partner E3 is the onboard oscillator, not on a header.)
  - [x] **Clock-sync measurement harness** (de-risks the single-clock ASIC).
    DONE at RTL/BD/FW level. `rtl/axi_clk_sync_mon.v`: AXI4-Lite peripheral on
    dsp_clk that samples the other three CLK_OUTs (F3/D3/C15 as ordinary inputs
    via `clk_meas[2:0]`, 2-FF synced) and counts toggles over a 2^W window —
    ~0 ⇒ frequency-locked, large ⇒ not locked; captured LEVEL is a coarse phase
    bit. BD instantiates it at **0x0002_0000** (dsp_clk AXI automation); XDC
    constrains F3/D3/C15 (respin: C15→D15) with `set_false_path`. Firmware
    `clk_sync_measure()` in `sw/main.c` arms/polls/prints over UART at startup
    (2^20 window). Verified in xsim: `make sim_clksync` (TB PASS — classifies
    locked=0 vs unlocked toggles correctly).
    - Firmware change needs a Vitis rebuild against a regenerated `.xsa` (the new
      BD adds the peripheral); until then the ELF won't see 0x0002_0000.
    - Fine phase magnitude (IDELAY ~78 ps/tap or MMCM fine phase sweep) is a
      future extension; this block gives lock/no-lock + coarse phase only.
    - Found while writing the tb: `axi_inj_ctrl.v`'s AXI read channel asserts
      `rvalid` one cycle before `rdata` is valid (registered-on-do_read mux), so
      reads return the *previous* transaction's data. `axi_clk_sync_mon.v` uses a
      combinational read mux to avoid it. Worth auditing axi_inj_ctrl reads.
- [x] **remod_i / remod_q.** DONE. Dropped from the BD (no top-level port, no
  constraint); the wrapper still exposes them as unconnected cell pins. Re-add
  a port + pin if a TX/remod path is ever added to the board.
- [x] **External host-SPI slave (real RPi path).** DONE. trouper_top's host SPI
  slave + IRQ_OUT are now selectable between the internal axi_quad_spi master
  (CI) and real external pins via `spi_sel` (Arty SW0=A8). `fpga_dsp_wrap` muxes
  the three slave inputs before spi_slave (so the external SCK pin need not be
  clock-capable — the BUFG sits on the fabric mux output). Pins (ChipKit header,
  from Arty-A7-100-Master.xdc): ext_host_cs=C1, ext_spi_sck=F1, ext_spi_mosi=H1,
  ext_spi_miso=G1, ext_irq=R11(ck_io30). XDC has a 10 MHz async `create_clock`
  on ext_spi_sck. Full P&R clean: all timing met, ext_spi_sck +39.4 ns setup /
  +0.143 hold (0 failing/80), IOB 50/210. (The 2 `Place 30-73` critical warnings
  are PRE-EXISTING axi_quad_spi_1 IOB-packing artifacts, not from this change.)
  - GRP bus: was an on-die inter-project bus (never bond pads) tied idle here,
    and was removed from trouper_top.v entirely on 2026-09-01 since Grouper is
    not taping out. Host SPI is the only register master.
  - `tb_fpga_spi_reg.v` ties spi_sel=0 + ext_* inputs low (internal path). When
    spi_sel=1 the internal master is muxed out; firmware SPI is then a no-op.
- [x] **NSS decoder enable (1E-bar), FPGA side.** DONE 2026-08-19. The board
  side of PCB review finding 4 was fixed 2026-07-12 (1G139 → 139A, has a
  per-decoder enable) and 2026-07-13 (1E routed to a spare header pin, PCB
  J7.10 = Arty J15) — confirmed by netlist export against miso_frontend
  commit `97d4322`. That fix had no FPGA-side counterpart until now: added
  `axi_gpio_nss_en_0` (1-bit output, default HIGH = all-deselected) exposed
  as BD port `rffe_nss_en`, constrained to J15 in `arty_dsp_emul.xdc`.
  Firmware `rffe_nss_enable()` in `sw/main.c` drives it low once before the
  SX1257 init loop and leaves it enabled (the 2-bit address already keeps
  exactly one decoder output asserted per transaction). Needs a BD/XSA
  rebuild (`gen_xsa.tcl` + BSP) before firmware picks up
  `XPAR_AXI_GPIO_NSS_EN_0_BASEADDR`; falls back to `0x00030000` until then.
  **This is a narrower fix than the I2C-expander plan below** — it only
  restores all-deselect capability on the existing 139A decoder, using the
  board's actual current hardware. The I2C-expander item remains open/undone
  if 4 fully discrete NSS lines are still wanted later.
- [ ] **NSS + RFFE_RST via I2C IO expander (DECIDED 2026-07-09; supersedes the
  2-bit-encoded-NSS plan; NOT built on the board that shipped — see the 1E-bar
  fix above for what's actually on hardware).** Replace the on-board SN74LVC1G139 decoder with an
  I2C IO expander (TCA-family, e.g. TCA9535 16-bit) on the daughterboard, driving
  **four discrete active-low NSS lines** plus **RFFE_RST** (and spare bits for RX
  enables). Rationale — all-deselect is essential on a shared-MISO multi-drop SPI
  bus (clean idle, correct NSS-rising frame termination, matches the ASIC host's
  ability to deselect); the 1G139 (no enable) can never deselect all radios
  (review finding 4). Bonus: the expander lives next to the SX1257s, so RFFE_RST
  gets a short daughterboard trace — this **retires the PMOD reset-pin crosstalk
  hunt** (no need for the J15 dedicated pin).
  - Board respin: drop the 1G139; add the expander (SDA/SCL to 2 FPGA pins via a
    PMOD + 4.7k pull-ups; address straps; its own RESET tied high/to board rst).
    Expander push-pull outputs: 4× NSS (active-low), 1× RFFE_RST, spares. The
    RFFE SPI *data* path (MOSI/SCK/MISO) stays FPGA-driven; only chip-select and
    reset move to I2C. **Frees A18/B18** (old NSS_A0/A1).
  - Crosstalk: I2C is slow open-drain and **idle during I/Q capture** (all of
    NSS/reset is config-time), so SDA/SCL are non-aggressors — they may even use
    the JC diff-pair pins that were rejected for a floating reset. Keep the bus
    idle while sampling.
  - RESET sequence (satisfies both datasheet §6.2 and crosstalk): expander POR =
    Hi-Z ⇒ RFFE_RST floats at power-on (datasheet-compliant, safe — nothing is
    switching yet). Firmware then drives it HIGH >100 us (reset pulse), waits
    5 ms, then drives it **LOW** for the whole capture (actively deasserted ⇒
    crosstalk-immune, not floating). Shared net ⇒ all four resets are inherently
    simultaneous, which the clock-sync experiment needs.
  - FPGA/BD rework: add an AXI IIC master (2 pins). axi_quad_spi_0 SS no longer
    goes to pins (hardware auto-SS is lost) — chip-select becomes firmware-
    sequenced: I2C select chip N → SPI frame → I2C all-deselect. Slower per
    access but SX1257 config is one-time, so fine. Set/leave axi_quad_spi_0
    C_NUM_SS_BITS minimal/unused.
  - Expander choice matters: use a TCA-type whose POR state is inputs/Hi-Z (float
    at POR); a PCF8574 powers up outputs weakly HIGH → would assert RFFE_RST at
    POR. Confirm push-pull drive for the RESET-low-during-capture step.

## Validation

- [x] **BD builds + validates.** `make vivado_project` (Vivado 2025.2) runs clean:
  `validate_bd_design` passes, 0 errors, 0 critical warnings. The `util_ds_buf`
  BUFG, the `USE_EXT_PSRAM=1` param, the inout `psram_sio` port, and the
  `axi_inj_ctrl` AXI-CDC automation (Clk_slave `/clk_wiz_0/clk_out2 (32 MHz)`)
  all resolved without error. Remaining warnings are pre-existing/benign.
- [x] **Synthesis + timing.** DONE. `make vivado_synth` (Vivado 2025.2) runs
  synth → impl → bitstream clean, **all timing met**. Sample clock `sx_clk_out`
  (32 MHz on F4): intra-clock setup WNS **+9.98 ns**, hold WHS **+0.022 ns**
  (thin but positive), 0 failing / 13,331 endpoints. `clk_out1` 100 MHz WNS
  +1.37 ns. Util comfortable (LUT 15%, FF 8%, BRAM 15%, DSP 10%, IOB 41/210).
  BUFG on F4 (`system_sx_clk_bufg_0`) + external PSRAM IOBUFs confirmed mapped.
  Bitstream written to `fpga-emul/arty_dsp_emul.bit`.
  - (First impl attempt failed on the C15 N-side clock-pin error; fixed by
    moving the sample clock to the P-side F4 pin, as documented above.)
  - Re-run WITH the axi_clk_sync_mon peripheral + clk_meas[2:0] inputs also
    passes: all timing met, sx_clk_out setup WNS +9.94 ns / hold +0.034 ns,
    overall WNS +1.03 ns, IOB 44/210, LUT 15.7% / FF 8.2%. clk_meas false-paths
    honored (3 new IOBs, no clock created).
- [ ] **Reset/bring-up ordering.** rst_32m now releases the DSP domain only once
  CLK_OUT is toggling. Confirm firmware configures the SX1257 (over RFFE SPI,
  100 MHz domain) to start CLK_OUT before expecting any DSP-domain activity.
  RFFE_RST is now driven from the I2C IO expander (see the NSS+RFFE_RST item
  above), not a dedicated FPGA pin: float (Hi-Z) at POR, pulse high >100 us,
  wait >=5 ms, then drive low for capture. Shared net ⇒ inherently simultaneous
  across the four devices — but this gives repeatable init, NOT phase alignment;
  prove alignment with the measurement harness.
- [ ] **Scope CLK_OUT_2 edge quality** at F4 (200 Ω) at 32 MHz before trusting
  captures — the 200 Ω series may soften the edge. A board respin to a P-side
  0 Ω pin (D15, see above) would remove this concern.
- [~] Pin map + control-plane wiring documented in `HARDWARE_SETUP.md` §6 (MISO
  board map, CLK_OUT monitor, external-RPi host-SPI wiring + RPi pinout). Mark
  fully done once verified against a physical board (pins/switch/RPi link).

## Risk #85 mid-packet RX_HOLD release — run 2026-12-08

- [x] `tools/risk85_test.py` (log `rf_results/risk85_hits2.jsonl`): re-lock reproduced for release ≤256–512 samples after hold; packet runs W_MISSED/bypass, next packet recovers. Open Risks #85 updated.
- [ ] Optional: repeat with `--hits 1` and at SF9+ (longer symbols widen the re-lock window).

## Synthetic SF x BW x preamble sweep — run 2026-12-08

`tools/synth_sweep.py` (ideal LoRa packets + 20 dB AWGN, `--grid-jitter` random 0..M-1 arrival offset, `--ddr` stitches the 16k out_capture over repeated passes). DDR replay validated on HW for the first time (`arty_dsp_emul_ddr2.bit`, WNS +1.27, SF7 DDR == BRAM, no underrun).
- [x] SF7/BW250, SF7/BW125, SF8/BW250 x Pre 4-16 (+72 grid-jittered): all lock/train/status 0x30, 0 output symbol errors, lag 9M+1516 (`rf_results/synth_sweep*.csv`, `synth_grid_jitter.csv`).
- [x] SF8/BW125..SF12/BW125 x Pre 6/8/12 via DDR: all lock, TD exactly 5M after lock, status 0x30, payload 0 errors (`rf_results/synth_ddr_hisf.csv`, IQ in `synth_ddr_iq/`).
- **Bench limit:** BENCH_CLK uses `psram_model` ADDR_BITS=16 = 64 KB = 8192 samples. Replay distance 9M+1500 > 8192 for M >= 1024 wraps (measured lag-1516 = 9M mod 8192), so the replayed output loses its front (preamble) on the bench; SC delay line (M samples) also wraps at SF12/BW125. Not a chip issue (ASIC PSRAM is 8 MB, 23-bit pointers). Full-packet replay at M >= 1024 is unverified on the bench.
- [x] psram_model ADDR_BITS=18 (256 KB) in `fpga_dsp_wrap.v`: 6 FPGA TBs PASS (job 9733), `arty_dsp_emul_ddr3.bit` WNS +1.27, BRAM 132/135 (no headroom left). Bench lag now 9M+1516 at M=1024 (10732) and 2048 (19948): full replay valid up to SF9/BW125, SF10/BW250; SC delay line valid at every SF. SF10/BW125+ replay still wraps (needs ext PSRAM or a DDR-backed model).
- PKT_TIMEOUT_SYMS (Risk #14) measured: PACKET_DONE = lock + (T-3)·M; replay output ends ~T - lag/M symbols after preamble start (≈T-15 at SF7/BW250). Default 80 cuts SF7 payloads > ~26 bytes; 8-bit max 255 can't cover 255-byte packets at any SF.
- [x] Per-SF PKT_TIMEOUT_SYMS check (DDR, SF7/BW250): T=80 keeps 26 B, cuts 30 B at sym 54; T=255 keeps 148 B, cuts 160 B at sym 229 (`rf_results/t_check_T*.csv`). Table in `asic_regs.h` `asic_pkt_timeout_syms()` + Firmware Spec §0b.
- [x] T table rows SF7/BW125 + SF8/BW250 (synthetic, DDR): T=80 cut from sym 57 (pred ~55.75), T=255 cut from 232 (pred ~230.75); 152 B / 174 B pass at T=255 (`rf_results/t_check_sf*`).
- [x] Real Heltec SF7/BW250 24/32/64 B (`tools/real_len_check.py`, `rf_results/real_len/`): 18/18 as predicted; demod symbol counts 48/58/103 = Semtech formula; T=80 cuts 32/64 B from sym 53-54, T=255 keeps all.
- [ ] Still open: SF9-12 rows (formula only; bench PSRAM model wraps), SX1302 decode of the output, host scripts writing 0x0B.
- [x] Lock vs SNR SF7–12 (`tools/sc_lock_snr.py`, `rf_results/sc_lock_snr.csv`): reset SC_THR locks only ≈0..+2 dB at every SF; scaled thresholds −5.5 (SF7) … −10.5 (SF11) / −17 (SF12, false-locking) vs SX1302 −7.5 … −20; gap 2→7 dB. Open Risks #88 + sc-threshold doc updated.
- [ ] Longer false-lock runs at SF10–12 before fixing a per-SF SC_THR table. Note fw CMD_SET_SC_THR writes 0x0E without RX_HOLD (rejected, sets CFG_WR_REJECTED).
- [x] SC_THR × SC_HITS_REQ sweep, SF7/BW250 (`tools/sc_hits_sweep.py`, 2026-12-08): at ~1 false lock/10 min, hits_req 2–3 best (−5.6 dB), 1 → −5.0, 0 → −3.9. Keep reset hits_req 2. RTL averaging options modelled in `planning/sc-threshold-sensitivity-2026-12-08.md`.

## Blind block combining (BLIND_EN) — 2026-12-09, Stage 1 bench

Branch `feat/blind-combine` RTL on the no-AFE `BENCH_CLK=1` image (internal
256 KB PSRAM model). Firmware `CMD_BLIND_CONFIG/START/STOP` (26-28) plays the
host: per block IRQ it reads Z over the chip's host SPI, sums the last K
blocks, runs the existing eigenvector and writes W without `W_COMMIT`; one
`PKT_BLIND` record per block. `lag 1`: delay = 1 period, read+compute+write
in the 1-symbol gap; `lag 2`: delay = 2 periods, write last period's W then
read Z in the gap (compute gets a whole period). `TRAINING_STATUS.DONE` is 1
exactly during the gap, so the firmware reads it after the critical SPI work
as an exact deadline check. Host: `tools/blind_bench.py` (per-antenna
complex gains via CHn_COEFF; checks gap deadline, IRQ grid, N_ACC, weight
coherence vs conj(h), optional `--out-check` symbol compare).

- [x] Bitstream `arty_dsp_emul_bench.bit` (BENCH_CLK, WNS +0.51 ns). First
  run 2026-12-09, `rf_results/blind_bench/`: SF7/250, SF7/125, SF8/250, lag 1
  and 2, filter on/off, 10 s each. 0 gap misses (Z read done 84-107 samples
  after the IRQ; lag-1 W write 143 of 256 samples at SF7/250), IRQ grid
  exact (poll jitter only), N_ACC constant (1024/2048 as expected), weight
  coherence vs conj(h) 1.000 on every packet block, output symbols 0 errors at
  the predicted lag (D + 14). MicroBlaze eigenvector ~39 us.
- [x] Found on the bench: the PSRAM latches the replay offset when BLIND_EN
  rises; firmware wrote 0x77/0x78 after 0x27 and got the stale 1500-unit
  default. Fixed in firmware; Register Map now says to write the delay first.
  The RTL test (BLIND-1) wrote it first, so it never saw this.
- [x] 30 min soak, SF7/250 lag 1 (`soak30m_sf7_lag1.json`): 390,627 blocks,
  0 UDP lost, 0 gap misses (Z read 82-84, W write 134-143 of 256 samples),
  grid exact, N_ACC 1024 throughout, coherence 1.000 on 204,477 packet
  blocks, output captured at minute 30: 20 symbols, 0 errors, lag D+14.
  The MicroBlaze timer fields (t_crit/t_compute) read constant/zero in the
  records — use the sample-count timing, which is exact.
- Bench SF limit (2026-12-09): the 256 KB PSRAM model holds 32,768 samples
  and the blind delay must fit in it (W=8: lag 1 = 9M, lag 2 = 18M samples).
  lag 2 OK up to SF8/BW125 and SF9/BW250 (M <= 1024); SF9/BW125 and SF10/BW250
  (M = 2048) only with lag 1; M >= 4096 not at all. BRAM is full (132/135),
  so higher SF needs the external PSRAM board or a DDR-backed model. Not a
  chip limit (8 MB PSRAM).
- [x] Stage 2 (2026-12-09): injector QUAD mode (DDR_CTRL[3], four
  antenna-interleaved streams) + OUT_AT capture trigger (OUT_CTRL[1], 0x98)
  for back-to-back captures; TB T5 (job 9757). Image
  `arty_dsp_emul_ddr_quad.bit` (DDR_REPLAY, WNS +1.27 ns, BRAM 132/135).
  `tools/blind_snr_sweep.py`: per-packet channel + independent per-antenna
  AWGN made on the host, blind vs single (bypass ant0, RX_HOLD), plus host
  ant0 / genie-MRC references on the same int8 streams and a split of errors
  for symbols spanning a W switch. SF7/BW250 Rayleigh, 40 pkt x 16 sym:
  chip single == host ant0 (path transparent); SER 0.1 at -1.9 dB single,
  -8.3 dB blind (firmware 8 plain power iterations), -13.0 dB blind with the
  min-diag shift, -15.3 dB genie MRC -> +11.1 dB gain, 2.3 dB blind loss;
  PER 10 %: +0.5 vs -11.0 dB. W-switch symbols: 0 errors in 413 at >= -4 dB,
  no excess at low SNR (frame discontinuity not visible). DDR never underran.
- [x] More sweeps (shifted eigvec): SF7/BW250 static channel: SER 0.1 at
  -10.7 single vs -14.7 blind (+4.0 dB; PER 10 % +5.8 dB; 4-antenna ceiling
  6 dB). SF8/BW250 Rayleigh (30 pkt): -6.7 single, -15.5 blind, -17.6 genie
  MRC (+8.8 dB, 2.1 dB blind loss). No W-switch excess errors anywhere.
- [x] Found: 8 unshifted power iterations barely move off e0 when noise
  dominates Z (`tools/blind_host_emul.py`: SER 0.105 vs 0.008 exact at
  -10 dB); subtracting min(Zdiag) first matches the exact eigenvector. Bench
  firmware blind path shifts by default (flags bit1 = NO_SHIFT).

### RPi as blind host — runbook (prepared 2026-12-09)

Image `arty_dsp_emul_ddr_quad.bit` (= current `arty_dsp_emul.bit`) + firmware
with `CMD_STIM_START` (29). Wiring and SW0: HARDWARE_SETUP.md §6.3 (CE0/SCLK/
MOSI/MISO to the ChipKit SPI header, GPIO25 (pin 22) <- R11 IRQ, GND).

1. Arty: `make run_eth_fw` with **SW0 down** (firmware enables PSRAM, sets defaults).
2. Flip **SW0 up** (Pi owns the chip SPI; MicroBlaze SPI writes become no-ops).
3. Pi (`raspi-config` SPI on; `pip install numpy spidev`, `apt install python3-libgpiod`):
   `python3 pi_blind_host.py --target arty --sf 7 --bw 250 --lag 2` — checks CHIP_ID 0xA7,
   configures blind mode, then services every block IRQ and prints deadline
   misses + p50/p99/max IRQ-to-Z-read latency vs the gap every 10 s.
   `--poll spi` if the IRQ wire is not connected; `--lag 1` for the hard case.
4. PC: `python3 tools/blind_snr_sweep.py --ext-host --sf 7 --bw 250 --channel rayleigh
   --snrs=-16,-14,-12,-10,-8 --out rf_results/blind_snr/pi_sf7.json` (same seeds as the
   MicroBlaze sweep, so results compare directly with `sf7_bw250_rayleigh_shift.json`).
   Without step 4 the stimulus is idle, but the IRQs (and the deadline test) still run.
5. Questions it answers: does Linux user space hold the 512 us gap at SF7/BW250
   (lag 2: Z read only) and at lag 1 (read+compute+write)? p99.9 matters more than p50.

### RPi host results (2026-12-09, Pi 3B, stock 6.18 PREEMPT kernel, Python)
- spidev @8 MHz per call: 49-B Z read p50 148 us, 17-B W write 54 us; compute
  (plain-Python shifted power iteration) 0.63 ms -> lag 2 only; lag 1 needs ~1.4 ms
  in the gap (100 % misses at SF7/BW250).
- SF7/BW250 (512 us gap), lag 2: GPIO IRQ (gpiod) wake adds ~150-200 us -> 60 %
  misses (21 % with SCHED_FIFO). SPI-polled IRQ_STATUS + SCHED_FIFO: 0.08 %;
  + isolcpus=3 + docker/pihole stopped: 1 in 13k blocks (5 min). SF8+ (1 ms gap)
  fine on the GPIO IRQ.
- Late reads are detectable (TRAINING_STATUS[0] after the Z read, partial N_ACC):
  pi_blind_host.py drops those blocks from the K-window. No RTL change needed.
- SER sweep with the Pi as host (blind_snr_sweep.py --ext-host, same seeds):
  SER 0.1 at -13.3 dB vs -13.0 MicroBlaze, genie -15.3 -> Pi host matches firmware.
- W-switch check with the Pi as host (fw CMD_STIM_START now stamps chip-IRQ edges from
  axi_gpio_irq, no SPI; sweep --ext-w-offset): SF7/BW250 Rayleigh straddling symbols
  fail no more than the rest (-16 dB +1.0 sd, -14 -0.6, -12 +0.3, -10 +0.1); no
  mid-packet W-change penalty. Pi W write lands ~75 us after IRQ seen.
- Unequal noise + dense traffic (host emul, then bench with Pi host; pi3_*.json):
  0/2/4/6 dB noise spread: plain eigvec worse than 1 antenna (SER 0.73 vs 0.30 @-10);
  whitened (min Z_kk over 64 blocks) K=4: 0.055 (genie 0.020). Spacing 5 sym:
  K=8 0.122 -> K=4 whitened 0.030 @-10. Even a 1 dB step spread breaks unwhitened.
  pi_blind_host.py --method wshift8 --k 4 is the new default to use. Bench MicroBlaze
  firmware (blind_service) still K=8 unwhitened -- port if MicroBlaze-host runs resume.
- Noise-floor estimator comparison (host emul, K=4, host_nf_estimators.txt): min-of-64-blocks
  = gated EMA (packet-mode NoiseFloorEstimator policy) = genie for float whitening (ratios
  within ~0.1 dB). Bit-accurate eigvec_fw.compute_eigvec_snrw_fw matches float with the min
  estimate; with EMA it degrades (equal noise, 5-sym spacing, -12 dB: 0.127 vs 0.058) --
  the 1.25x gate admits signal blocks, sigma2 runs high, pedestal over-subtracts. Use min.
- Interference (host emul, host_interference.txt): blind steers to the strongest source.
  Weaker same-SF packet <= one antenna (worse when >=6 dB down); a stronger different-SF
  neighbour (SF8 +6/+10 dB on SF7) makes blind worse than one antenna (0.38/0.63 vs
  0.33/0.41). Bench confirmation not yet run.
- Doppler (host emul, host_doppler*.txt): window length in time is the limit. SF7 K=4
  fine to ~10 Hz; SF9/BW125 loses ~half the gain at 4 Hz (best W=8,K=2), near one antenna
  by 40 Hz. Shorter W does not help. Use K=4 SF7-8, K=2 SF9+. Inter-front-end LO offset
  would look like Doppler -> the four SX1257 must share a reference (confirmed: shared on the test board).
- Blind output -> sd_remod (cycle model, tools/blind_remod_check.py, remod_check.txt): no
  remod instability in any case incl. 0 dBFS input / 76 % of samples over -3 dBFS
  (CIFF3 saturating integrators); backoff 1 vs 0 only matters under overdrive. Real issue
  is gain staging: full-scale blind W saturates the combiner at input rms >= 64 codes,
  weak inputs sit at -15..-21 dBFS -> host must set W scale / post-gain (Firmware Spec 3a.6).
  SQNR metric is a relative (interpolator-limited) check for collapse, not a noise figure.
- Clipping cost in PER (tools/blind_clip_per.py + tools/grlora.py, gr-lora_sdr coded SF7/BW250
  CR4/5+CRC, 60 pkts/point, rf_results/blind_snr/clip_per.txt): NONE measurable. Chip (sat8)
  PER == float ideal within 1 packet at every point, incl. 29 % input clipping + 49 % combiner
  saturation (rms 127, +10 dB -> PER 0). LoRa is constant-envelope + FFT-demod, so hard
  limiting keeps the phase. Gain staging only matters for the downstream SX1302's AGC.
  Remod 'beating' ideal explained: (1) gr-lora_sdr frame_sync decimates by fs/bw with no
  filter, so out-of-channel noise aliased in (~3 dB); decode now channel-filters to +-BW/2
  first (old run kept as clip_per_nofilt.txt). (2) Residual gap is alignment: the same float
  output delayed 0/0.25/0.5/0.75/1 sample gives PER 0.58/0.50/0.45/0.43/0.38 at -12 dB, so
  gr-lora's low-SNR sync is sample-alignment sensitive by ~+-0.1 PER and the remod delay just
  lands on a better phase. Compare paths only at matched alignment / many packets.
- SNR-convention audit (2026-12-09). LoRa/SX1302 convention = signal over noise in the channel BW.
  Consistent: rf_to_fpga.add_awgn (sc_lock_snr, sc_thr_sweep, sc_hits_sweep, synth_sweep),
  blind_snr_sweep.make_stream / blind_host_emul, sim/tests/run_ber (chip rate). Own demod
  (lora_sym.to_chip_rate) low-passes at 0.55*BW before decimating, so blind SER results stand.
  Full-band at 500 kS/s (in-channel = label +3 dB BW250, +6 dB BW125): cocotb sc_timing_golden,
  sc_sample_count, test_remod_lora THRESH_DB (both BWs ~ -12 dB in-channel at SF7, which is
  why BW125 looked 3 dB 'better'), sim/sims/risk84_degradation.py (stated in its doc; paired
  comparisons unaffected). Full-band at 32 MS/s (+21 dB BW250 / +24 dB BW125): cocotb
  iq_capture.fan_out_branches (SNR_DB env; default off, no documented results use it).
  FPGA injector noise (axi_inj_ctrl CHn_NOISE) is NOT AWGN: Q == I exactly (byte-swap sums the
  same nibbles), 1-bit LFSR step per sample -> coloured (lag-1 rho 0.57, lag-4 0.75), in-channel
  power +2.0 dB (BW250) / +4.1 dB (BW125) vs white. run_replay_sweep 'snr_db' label is ~14 dB
  off (nominal 0 dB = 13.8 dB full-band). Only used for functional/health runs so far.
  FIXED 2026-12-09: 32-bit LFSR (x^32+x^22+x^2+x+1) stepped 32x/sample, I = nibble-sum of
  [15:0], Q of [31:16] -> white, I/Q independent (model: lag-1 rho 0.001, I/Q corr -0.002,
  in-band fraction 0.250/0.501). tb_axi_inj_loop has a bit-exact golden; job 9764 4/4 inj sims
  PASS. Bitstream arty_dsp_emul_ddr_quad_noisefix.bit. Scale unchanged: per-component rms
  9.22*scale/32 LSB. Convention notes added to the cocotb/sim docstrings + backdate doc.
  Consequence: the SC detector correlates raw 500 kS/s samples (no channel filter), so it
  tracks FULL-BAND SNR. Bench (in-channel) confirms: reset SC_THR 460 locks SF7/BW250 at
  0 dB but SF7/BW125 not until +2 dB; tuned thresholds differ 2x (82 vs 41). A channel
  prefilter on the SC path (cf. TACC_FILT boxcar) could buy ~+1.5 dB (BW250) / ~+3 dB (BW125)
  (square-law estimate) -> MODELLED: planning/sc-prefilter-study-2026-12-09.md (box +2 dB at
  BW125, +0.3 at BW250; ideal +3 / +1). Bench bitstream rebuilt: arty_dsp_emul_ddr_quad_noisefix.bit
  (WNS +1.27 ns), not yet loaded.

