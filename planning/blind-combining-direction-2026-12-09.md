# Blind Frame Combining: Direction (2026-12-09)

**Status:** direction agreed in discussion 2026-12-08/09; modelling in progress; no RTL designed. Supersedes the SC-gated MRC flow as the route to a measurable array gain. The 4-branch SC sum (Risk #88 options) is now a fallback, not the plan.
**Model:** `sim/sims/blind_combine.py` (+ `blind_combine_summary.py`); results `fpga-emul/rf_results/blind/`.
**Related:** Open Risks #9, #88; `planning/sc-threshold-sensitivity-2026-12-08.md`; `planning/psram-replay-continuous-delay-redesign.md`.

## 1. Why the SC-gated flow cannot show a gain

MRC only engages after `sc_lock`. The Schmidl-Cox detector (one antenna, lag-M autocorrelation) needs 2–7 dB more SNR than the SX1302's dechirp/FFT matched filter (SF7→SF11; bench + model, Risk #88). With no lock the chip falls back to single-branch bypass. So the chip only combines packets the SX1302 would decode anyway.

- **AWGN:** about 0 dB gain over one receiver.
- **Rayleigh fading:** about 0 dB, because the detector sees antenna 0's fade.
- **No firmware lever left:** threshold × `SC_HITS_REQ` is already at its optimum (bench, 2026-12-08).
- **4-branch SC sum (est. +8–12 k µm²):** reaches only about the single-branch limit at SF7 and stays above it at SF9+.

The architecture is inverted: the weak detector gates the strong one.

## 2. Direction: combine blindly, let the SX1302 detect

Keep combining all the time and drop the dependency on `sc_lock`.

1. Capture the 4 branches into PSRAM continuously (as now).
2. Accumulate the 4×4 covariance Z over fixed frames of W symbols (`training_acc`), with no lock needed.
3. At each frame end, the host reads Z and computes the principal eigenvector (`sim/models/eigvec_fw.py`). It normalises the phase (w₀ real, so there are no common-phase jumps between frames), writes W and commits.
4. Replay the same frame from PSRAM through the combiner with its own weights. Output is a fixed one-frame delay line into the remod and the SX1302.

What this buys and costs:

- **Weights for every sample:** each sample, preamble included, is combined with weights estimated from the frame that contains it. There's no convergence transient, unlike slowly refined (LMS-style) weights.
- **Estimate uses the whole frame:** preamble and payload both feed it. Lag-M autocorrelation can only use the repeated preamble.
- **No signal costs nothing:** unit-norm weights keep noise at single-branch level, so the output is never worse than one antenna on average.
- **Equal weights would be a bad fallback:** with random branch phases they average about one antenna and sometimes null.

### Comparison with 4 independent receivers (selection)

| Channel | Selection | Ideal MRC |
|---|---|---|
| Static / line of sight | ≈ 0 dB | ≈ 6 dB |
| Rayleigh fading | most of the diversity gain | ≈ 3 dB more than selection |

Combining's case is static channels (fixed nodes, open terrain, single-gateway sites), plus needing one demodulator instead of four.

## 3. Scope and framing

- **What the project claims:** a demonstrator of pre-detection array combining transparent to an unmodified SX1302, with measured gain. It doesn't claim more range than commercial gateways.
- **Why not range:** commercial 8-channel gateways, LoRaWAN macro-diversity (several sites, network-server dedup) and ADR cover range and resilience in dense networks.
- **Single channel:** Trouper is a single-channel gateway (500 kS/s output).
- **Where the gain is real:** single-gateway sites. A 6 dB gain lets nodes drop about 2 SF steps, giving 4–5× less airtime.
- **Assumptions:** shared reference clock across the four SX1257s; branches coherent over a frame.

## 4. Model results

Model:

- NR=4, block channel per packet, all at 500 kS/s, noise band-limited to ±180 kHz.
- Ideal genie-timed dechirp/FFT decoder, no FEC. It is about 2.6 dB more sensitive than the SX1302 datasheet, so read the gaps between schemes, not the absolute levels.
- A packet counts as received if ≥ 6/8 preamble symbols are correct and the payload has no errors.
- `chip` = SC lock on ant0 → 5-symbol covariance → MRC, else bypass.

Baseline SF7–SF12, BW125: local sweep 2026-12-09, 300 trials per point, static block channel. CSV/JSON: `fpga-emul/rf_results/blind/`. Per-branch SNR in dB; brackets = gain over one antenna.

AWGN / static, 50 % received:

| Scheme | SF7 | SF9 | SF11 | SF12 |
|---|---|---|---|---|
| 1 receiver | −10.2 | −15.5 | −20.8 | −23.5 |
| 4 receivers, selection | −10.8 (+0.6) | −16.3 (+0.8) | −22.0 (+1.1) | −24.8 (+1.3) |
| Chip as built | +0.0 | +0.0 | +0.0 | +0.0 |
| Blind, 16-symbol frames | −14.1 (+3.9) | −18.3 (+2.8) | −22.3 (+1.5) | −24.6 (+1.0) |
| Blind, 64-symbol frames | −14.3 (+4.1) | −18.8 (+3.4) | −23.1 (+2.2) | −25.5 (+1.9) |
| Genie MRC | −16.2 (+6.0) | −21.5 (+6.0) | −26.8 (+6.0) | −29.5 (+6.0) |

Rayleigh block fading, 90 % received:

| Scheme | SF7 | SF9 | SF11 | SF12 |
|---|---|---|---|---|
| 1 receiver | −0.6 | −5.0 | −11.8 | −13.1 |
| 4 receivers, selection | −9.1 (+8.5) | −14.7 (+9.7) | −20.1 (+8.3) | −22.5 (+9.4) |
| Chip + 4-branch SC sum | −5.0 (+4.4) | −9.1 (+4.0) | −13.9 (+2.1) | −15.4 (+2.3) |
| Blind, 64-symbol frames | −9.9 (+9.2) | −13.7 (+8.7) | −18.0 (+6.2) | −20.4 (+7.3) |
| Genie MRC | −12.0 (+11.4) | −17.2 (+12.2) | −23.0 (+11.2) | −26.1 (+13.0) |

What the tables show:

- **Blind beats one receiver at every SF:** +1.9 to +4.1 dB static, +6 to +9 dB fading.
- **The estimation loss grows with SF.** Blind loses 1.9 dB to genie MRC at SF7, 2.7 at SF9, 3.7 at SF11 and 4.1 at SF12. Per-sample SNR falls about 5 dB per two SF steps while frames gain only 3 dB of samples.
- **Against four receivers:**
  - static: blind wins at every SF, by +3.5 dB at SF7 shrinking to +0.7 dB at SF12;
  - fading (indoor): blind wins only at SF7 (+0.8 dB) and loses 1–2 dB at SF9–12.
- **99 % points:** from 300 trials these are unreliable. Job 9741 reruns them with 1000 trials.
- **Hybrid** (SC-held weights): equal to blind 64 at SF7.
- **Possible cheap improvement:** the covariance currently sees ±180 kHz of noise for a ±62.5 kHz signal (BW125). A channel filter before `training_acc` would raise the estimation SNR by about 4.6 dB at BW125 (1.6 dB at BW250). Not modelled yet.

**Indoor study + covariance filter (HQE jobs 9745 DONE, 9746 FAILED after 5 h 15 min with no exit code, 120/136 points; missing all SF7 Doppler and the three highest-SNR SF7 fading points).** Results: `fpga-emul/rf_results/blind_indoor/`, `fpga-emul/rf_results/blind_covfilt/`. Best scheme = ideal ±BW/2 filter on the covariance path + sliding window (8-symbol blocks, 32–64-symbol window, host-summed).

Gain in dB, over one receiver / over 4-receiver selection:

| Best scheme (`slideF`) | SF7 | SF9 | SF11 | SF12 |
|---|---|---|---|---|
| Static AWGN, 50 % | +5.4 / +4.8 | +4.4 / +3.8 | +3.9 / +2.6 | +3.5 / +2.3 |
| Static Rayleigh, 90 % | +10.8 / +2.4 | +9.6 / +1.6 | +9.6 / +0.5 | +8.7 / −0.2 |
| Static Rayleigh, 99 %, vs selection | +2.0 | +1.8 | +0.7 to +1.4 | +0.4 to +0.7 |
| 3 Hz Doppler, 90 %, vs selection | +1.7 (unfiltered) | +1.3 to +2.6 | −5 to −7 | fails |

- **Filter:** worth +0.7 to +1.6 dB on its own.
- **Sliding vs fixed frames:** sliding beats fixed frames by 0.3 to 1.5 dB. With fixed frames, 42–90 % of packets straddle a boundary, and split packets succeed 6–14 points less often (all-SNR average).
- **Hybrid (SC-held weights):** equals blind 64 everywhere, so it adds nothing.
- **Frame length:** 128 symbols does no better than 64.
- **Static channels:** the filtered sliding scheme beats selection at every SF except a tie at SF12/90 %. It reaches about 1–2.5 dB of genie MRC.
- **Fast fading at high SF:** with 3 Hz Doppler at SF11/12 the 32–64-symbol windows (0.5–2 s) outlast the ~0.14 s coherence time and the weights go stale. Selection wins there.
- **Doppler caveat:** the model has no FEC or interleaving, so any mid-packet fade loses the packet. That makes the Doppler cases pessimistic for every scheme. 3 Hz is also an upper bound for indoor motion.


**Cheap filter (HQE job 9747).** The RTL filter is an accumulate-and-dump over the oversampling factor (`--cov-filter box`), not a brickwall. Gain over one receiver, dB:

| Case | Sliding, no filter | + ideal filter | + box (RTL) | Genie MRC |
|---|---|---|---|---|
| Static AWGN 50 %, SF7/9/12 BW125 | +4.5 / +3.8 / +1.8 | +5.1 / +4.5 / +3.1 | +4.8 / +4.2 / +2.5 | +6.0 |
| Static Rayleigh 90 %, SF7/9/12 BW125 | +10.5 / +10.1 / +8.6 | +11.4 / +10.8 / +10.0 | +11.1 / +10.4 / +9.7 | +11.8 / +12.3 / +13.5 |
| SF9 BW250, AWGN 50 % / Rayleigh 90 % | +4.4 / +11.0 | +4.6 / +11.5 | +4.4 / +11.2 | +6.1 / +12.8 |

The box keeps most of the ideal filter's gain (0.2–0.7 dB short). At BW250 there is little out-of-band noise, so neither filter matters. Results: `fpga-emul/rf_results/blind_boxfilt/`.

## 5. RTL implementation (branch `feat/blind-combine`, unmerged)

Implemented as a mode beside the SC-gated flow; `BLIND_EN=0` (reset) is the existing chip.

| Block | Change |
|---|---|
| `training_acc` | `BLIND_EN` (0x27[4]): free-running (W+1)-symbol grid, W accumulated, `TRAINING_DONE`/IRQ per block, 1-symbol gap for the host Z read (no snapshot registers). `TACC_FILT` (0x27[5]): accumulate-and-dump over 2^`sample_shift` in the operand latches |
| `psram_buf_ctrl` | continuous replay at `REPLAY_DELAY`×64 samples, never exits while `BLIND_EN`; lock edges ignored |
| `sc_detector` | held cleared by `BLIND_EN` (no lock, incl. force/peer) |
| Combiner / `reg_bank` | forced MRC; W shadow writable without `W_COMMIT` |
| `packet_ctrl_fsm` | untouched; stays idle |
| Host | per block IRQ: read Z within 1 symbol, sum the window, eigenvector, write W (no commit); delay = whole blocks so W lands on the replay block edge |

**Cost (job 9749, A40 config vs signed-off 8671):** +26.9k µm² std-cell, util 72.5 → 74.0 %, DRC/LVS/antenna/XOR 0; TT/FF timing met; SS WNS −15.9 → −16.9 ns (worst path in `u_remod`, untouched). The P&R predates the SC-clear fix (~2 gates).

**Verification:** `cocotb/blind_mode` 6/6 and full core regression 61/61 (job 9754); `training_acc` unit bench bit-exact (job 9752); `formal/psram_buf_ctrl_blind.sby` k-induction PASS (job 9755), which found a lock-edge/blind-entry race now fixed; packet-mode proofs unchanged and passing. Traceability TRPR-TAC-012/013, PSR-026, MRC-012.

**FPGA bench (no AFE, 2026-12-09, `fpga-emul/TODO.md`):** Stage 1 (bench firmware as host): 30 min soak, 390k blocks, 0 gap-deadline misses, weights coherent with conj(h), 0 output symbol errors. Stage 2 (four independent noisy streams from DDR), SF7/BW250 Rayleigh: SER 0.1 at −1.9 dB one antenna, −13.0 dB blind, −15.3 dB genie MRC (**+11.1 dB**, 2.3 dB blind loss); no extra errors on symbols spanning a W switch. Required the min-diag shift before the firmware power iteration (unshifted: +6.4 dB). Bench limit SF ≤ 9 (PSRAM model size).

**Smarter host weights (host emulation on the bench streams, `fpga-emul/tools/blind_host_emul.py`):** exact eigenvector = shifted power iteration (no further gain); a window centred on the output block (needs ~K/2 more blocks of delay) gains ~0.3–0.5 dB; gating blocks by their own eigenvalue spread gains nothing (hurts at low thresholds). The ~2 dB left to genie MRC is estimation noise from per-block Z alone. A Raspberry Pi host's real value is noise whitening for unequal front-end noise (not testable here) — its risk is the 1-symbol Z-read deadline (0.5 ms at SF7/BW250) under Linux.

**Owed:** P&R rerun on the final RTL; stale `rtl-test/tb` equivalence benches and `rtl-test/rtl/` mirror (pre-existing).

**Unequal noise + dense traffic (2026-12-09, bench, RPi host, SF7/BW250 Rayleigh, SER):** a 0/2/4/6 dB front-end noise spread breaks the plain eigenvector (−10 dB: 0.73 vs one antenna 0.30); per-antenna noise whitening — the existing packet-mode SNR weighting (`noise-weighted-mrc-2026-07.md`), not yet carried into the blind path; σ² here = min Z_kk over 64 blocks — + K = 4 restores it (0.055, genie 0.020). Back-to-back packets (5-symbol gaps): K = 8 0.12 → K = 4 whitened 0.030 at −10 dB. Host loop changed accordingly (Firmware Spec §3a).

**Overlapping packets (2026-12-09, host emulation, SF7/BW250 Rayleigh, whitened K=4, SER; `fpga-emul/rf_results/blind_snr/host_interference.txt`):** one combiner output → one W per block, so blind steers to the strongest source. Same SF, −6 dB SNR: the stronger packet always beats one antenna (interferer 3 dB weaker: 0.097 vs 0.295); the weaker is no better than one antenna and worse once ≥6 dB down (0.686 vs 0.573), while genie MMSE gets 0.027. Equal power: both ~0.2 (genie 0.005). A stronger different-SF neighbour (SF8 on SF7) is the worst case: +6/+10 dB → 0.384/0.631 vs one antenna 0.327/0.405 (genie 0.000) — blind gives up the SF orthogonality margin to a transmitter the SX1302 is not even decoding on this SF. Claim gains for the strongest in-band transmitter only.

**Two outputs, eigenvectors 1 and 2 (2026-12-13, host emulation only, not in RTL; `blind_host_emul.py --two-eig`, job 9859, `fpga-emul/rf_results/blind_snr/host_two_eig.txt`):** same overlapping-packet case, 200 packet pairs, SF7/BW250 Rayleigh, whitened K=4, −6 dB SNR, uncoded SER. "Either" takes the better stream for each packet, i.e. assumes a receiver that decodes both and keeps the CRC-good one.

| Packet (relative to the other) | One antenna | Eigenvector 1 | Either of 1 and 2 | Ideal unmixing in the 1/2 subspace | Genie MMSE |
|---|---|---|---|---|---|
| Equal power | 0.26–0.31 | 0.21 | 0.023–0.029 | 0.004–0.007 | 0.002–0.004 |
| 3 dB weaker | 0.42 | 0.46 | 0.065 | 0.020 | 0.011 |
| 6 dB weaker | 0.62 | 0.71 | 0.16 | 0.072 | 0.031 |
| 10 dB weaker | 0.83 | 0.89 | 0.47 | 0.38 | 0.22 |

- **Against a single receiver** the second stream is a large gain: equal-power error-free packets rise from 0.55–0.63 (eigenvector 1) to 0.85–0.90, and a 6 dB weaker packet goes from 0.05 to 0.46.
- At equal power neither eigenvector belongs to one transmitter; the mix changes packet to packet, so identity comes from the payload. With unequal power, 1 follows the stronger and 2 roughly nulls it.
- With no interferer stream 2 is noise (SER 0.96) and stream 1 is unaffected. At −10 dB the gain for weak packets is smaller (6 dB down: 0.76 → 0.49).
- **Cost, not designed:** a second combiner output, a second re-modulator and two pins (order 130k µm² if both blocks are simply duplicated, estimated from earlier synthesis figures), plus the SX1302's second radio input (same-frequency demodulation on both inputs not checked). The host only computes one more eigenvector.

**Doppler / time-varying channel (2026-12-09, host emulation, Jakes Rayleigh, whitened, 64-symbol payload, SER; `host_doppler*.txt`):** the limit is the weight window's length in time (K × 9 symbols). SF7/BW250 −12 dB: K = 4 holds to ~10 Hz (0.015 → 0.038), 40 Hz (car) 0.176 (K = 2: 0.061; one antenna 0.41). SF9/BW125 −18 dB: static 0.030, 4 Hz (walking) 0.139 at best (W = 8, K = 2), 10 Hz ~0.25, vs one antenna ~0.45–0.5 and genie ≤ 0.03 — about half the gain gone at walking speed; shorter blocks do not help. SF10–12 will be worse. Common carrier offset cancels in Z; a frequency offset *between* the four front-ends would act as Doppler of that size, so they must share one reference (they do on the test board, per user 2026-12-09).

## 6. Open questions

1. **Frame length vs SNR at SF11/12.** The PSRAM holds about 1M samples (2 s) for 4 branches. A 64-symbol frame at SF12/BW125 is about 1M samples, so SF12 is limited to roughly 16–32-symbol frames.
2. **Residual loss at high SNR.** About 1 % of packets are lost even at high SNR. It's probably frame-boundary weight changes inside a packet; overlapping frames or weight interpolation may fix it.
3. **Concurrent packets.** One weight vector per frame steers to the strongest signal. A weaker overlapping packet (another SF) sees random weights, which act like extra fading.
4. **Timestamps.** The SX1302 sees everything one frame late. Class A downlink timing (RX1 at +1 s) needs the constant delay subtracted in the packet forwarder. A fixed delay is easier than the current packet-triggered replay.
5. **Firmware-only demo on today's RTL.** Learn W once from a strong packet, then hold it for a fixed node. This needs checking: does W stay applied across packets, or fall back to bypass each packet (`packet_ctrl_fsm`, `W_COMMIT` gating)?
6. **RTL appetite vs schedule.** Implemented as a mode (§5); merge for this tapeout is the open decision.
