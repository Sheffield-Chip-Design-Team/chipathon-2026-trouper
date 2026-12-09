# SC_THR sets MRC acquisition sensitivity — bench measurement 2026-12-08

Open Risk #88. Measured on the Arty bench (BENCH_CLK, BRAM PSRAM model,
current `src/`), SF7 / BW250, `SC_HITS_REQ` = 2.

## Setup

- Real LoRa packets: Heltec V3 (`lora_tx_ctl`, -9 dBm, Pre8, 8-byte payload)
  through 80 dB of conducted attenuation into an RTL-SDR V4 at gain 49.6.
  About 20-21 dB in-band SNR, receiver thermal noise about 2.3 ADC counts rms.
- 30 windows saved by `fpga-emul/tools/rf_to_fpga.py --save-iq`.
- `fpga-emul/tools/sc_thr_sweep.py` adds calibrated white Gaussian noise on the
  host to a target in-band SNR (signal power over noise power in BW). The
  calibration is within 0.1 dB on a synthetic chirp. Each packet gets the same
  noise for every threshold, and is requantised to int8 and replayed once
  through `trouper_top`. A lock earlier than the burst counts as early, not a
  hit.
- False locks: noise-only windows at the same int8 level, 16,000 SF7 symbols
  (8.2 s) per threshold.
- Do not use the FPGA injector's own noise (`approx_gauss`): I equals Q and the
  samples are correlated, so it is not AWGN.

## Results

Lock probability, 10 real packets per point (CSV:
`fpga-emul/rf_results/sc_thr_sweep_sf7_bw250.csv`, `sc_thr_82_sf7_bw250.csv`):

| SC_THR | corr. threshold | 50 % lock | false locks |
|---|---|---|---|
| 460 (reset) | 0.335 | ≈ −1 dB | 0 / 960 sym |
| 230 | 0.237 | ≈ −3.5 dB | 0 / 960 sym |
| 115 | 0.168 | ≈ −5 dB | 0 / 960 sym |
| 82 | 0.141 | ≈ −6.5 dB (100 % at −4) | 0 / 16,000 sym |
| 58 | 0.119 | ≈ −8 dB | 0.85 /s |
| 41 | 0.100 | — | 7.9 /s |
| 29 | 0.084 | locks on noise | ≈ 18 /s |

The correlation threshold is √(2·SC_THR/8192) (`eval_mag_acc[27:1]` against
`thr · eval_e_acc[25:13]`). Each halving of SC_THR buys about 2.3 dB.

## Meaning

- At the reset value MRC only engages above about −1 dB per branch. LoRa
  demodulates to −7.5 dB at SF7 and −20 dB at SF12, so the range where
  diversity matters most gets no combining. TRPR-SCD-013 only asks for 0 dB,
  so no requirement fails.
- SC_THR 82 gains about 5 dB at SF7 with no false lock seen.
- The noise-only correlation spread falls as 1/√M, so the right threshold
  scales as 1/M: about 82·256/M. At SF11/SF12 that is 1-5 LSB of the 12-bit
  field. Resolution is coarse there (SC_THR = 1 gives corr. 0.0156), and SF9+
  is unmeasured.

## Next

1. Repeat at SF9-SF12 (needs DDR replay for full packets; lock-only fits BRAM
   up to SF9).
2. Firmware per-SF SC_THR table; raise TRPR-SCD-013 from 0 dB.
3. Decide whether the 12-bit/8192 scaling needs more fractional resolution
   before tapeout.

## SF7–SF12 (BW125) — 2026-12-08, DDR replay

`fpga-emul/tools/sc_lock_snr.py` (synthetic packets, host AWGN, random arrival offset, `SC_HITS_REQ` 2, 256 KB PSRAM model so the SC delay line is exact at every SF). 8 packets per point, 4 s of noise per threshold. CSV: `fpga-emul/rf_results/sc_lock_snr.csv`.

| Config | M | Reset 460: lock from | Scaled SC_THR | Scaled 50 % lock | SX1302 limit | Gap | False locks (4 s) |
|---|---|---|---|---|---|---|---|
| SF7/BW250 | 256 | ≈ 0 dB | 82 | ≈ −5.5 dB | −7.5 | 2 | 0 |
| SF7/BW125 | 512 | > +0.5 | 41 | ≈ −5.5 | −7.5 | 2 | 0 |
| SF8/BW125 | 1024 | ≈ +1 | 20 | ≈ −6.5 | −10 | 3.5 | 0 |
| SF9/BW125 | 2048 | ≈ +2 | 10 | ≈ −8 | −12.5 | 4.5 | 0 |
| SF10/BW125 | 4096 | > +1 | 5 | ≈ −9 | −15 | 6 | 0 |
| SF11/BW125 | 8192 | > +0.5 | 3 | ≈ −10.5 | −17.5 | 7 | 0 |
| SF12/BW125 | 16384 | ≈ +1 | 1 | ≈ −17 (noisy) | −20 | 3 | 2 |

- The reset threshold is a fixed correlation level, so it locks only near 0 dB at every SF.
- Scaled thresholds gain ~1–1.5 dB per M doubling (autocorrelation noise falls as 1/√M), LoRa's limit 2.5 dB per SF, so the gap grows with SF. SF12 looks closer only because SC_THR 1 is already at the false-lock edge (2 in 4 s).
- 4 s of noise is only 122–488 symbols at SF10–12; thresholds there need longer false-lock runs before a table is fixed.
- Levers: firmware per-SF table (now); `SC_HITS_REQ` 1; more fractional threshold bits (SF12); averaging the metric over several preamble symbols or across branches (RTL).

## Firmware ceiling and RTL options — 2026-12-08

**Bench, SF7/BW250, threshold × `SC_HITS_REQ`** (`fpga-emul/tools/sc_hits_sweep.py`; 0x0E written under `RX_HOLD` and read back; 30 s of DDR noise per setting, same noise for all; 16 packets per SNR). CSVs: `rf_results/sc_hits_noise.csv`, `rf_results/sc_hits_lock.csv`.

| `SC_HITS_REQ` (hits) | `SC_THR` for ~1 false lock / 10 min | 50 % lock |
|---|---|---|
| 0 (1) | 340 | ≈ −3.9 dB |
| 1 (2) | 175 | ≈ −5.0 dB |
| 2 (3, reset) | 108 | ≈ −5.6 dB |
| 3 (4) | 82 | ≈ −5.6 dB |

Fewer hits need a higher threshold for the same false-alarm rate and lose overall; the reset `SC_HITS_REQ` is already optimal. Firmware's only lever is the per-SF threshold.

**Model** (`sim/sims/sc_detect_variants.py`): float ρ² detector on synthetic preambles with noise low-passed to 180 kHz (the decimator/remod shaping; reproduces the bench false-lock rates at `SC_THR` 41–58 and the 50 % lock points to within ~1 dB). Thresholds are set for 1 false lock per 10 min. Logs: `rf_results/sc_variants_awgn.log`, `sc_variants_fade.log`.

| Variant (AWGN, BW125, 50 % lock) | SF7 | SF9 | SF11 |
|---|---|---|---|
| RTL now (1 window, ant0, 3 hits) | −4.4 | −8.2 | −11.5 |
| 2-symbol window, 2 hits | −5.3 | −8.6 | −12.4 |
| 4-branch sum, 3 hits | −7.5 | −11.2 | −14.6 |
| 4-branch sum, 2-symbol window, 2 hits | −8.3 | −12.0 | −15.1 |
| SX1302 single-branch limit | −7.5 | −12.5 | −17.5 |

| Rayleigh block fading, P(lock) at limit +6 dB per branch | SF7 | SF9 | SF11 |
|---|---|---|---|
| RTL now | 0.69 | 0.48 | 0.40 |
| 4-branch sum | 1.00 | 0.96 | 0.81 |

Longer windows run out of preamble (8 symbols, random grid phase), so they gain little. A cross-branch sum adds samples without needing more preamble, and it gives detection the diversity that MRC already has (also closes Risk #9).

**Area (estimates, unsynthesised; sc_detector is 547 flops today):**

- 2-symbol window: `sym_cnt` +1 bit, `snap_sh` +1, a mode bit; accumulators have headroom except at SF12/BW125 (cap K there). Under 0.5 k µm².
- Finer `SC_THR`: shift `eval_mag_acc` left 0–3 by an SF-dependent amount before the compare (28-bit 4:1 mux). About 1 k µm². Needed at SF11/12 whatever else is done.
- 4-branch sum, shared accumulators: Σ_k cur_k·del_k* and Σ_k energies go into the existing `acc_*`. Needs +96 input flops for branches 1–3. It also needs more TDM cycles: 32 products × 3 clk = 96 > 64 per sample. Fit it by:
  - deriving E_del from the previous window's E_cur (same PSRAM samples, lag = window = M), which drops `acc_E0del` (−32 flops) and 2 steps per branch, giving 24 steps;
  - adding a second 8×8 multiplier, so each lane takes 12 steps × 3 clk = 36 clk.

  Total about +8–12 k µm², against +20 k µm² for the per-branch-accumulator design rejected for #9. The E_del = previous E_cur identity needs checking at window 0 after `sc_clr` and around #84 dropped samples.
