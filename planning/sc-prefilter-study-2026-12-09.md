# SC detector channel prefilter — model study (2026-12-09)

`sc_detector` correlates the raw 500 kS/s stream (D = 2 / 4 × channel noise at BW250 / BW125), so it tracks full-band SNR. Model: `sim/sims/sc_prefilter_study.py` (vectorised RTL path, self-checked against `sim/models/sc_rtl.py`); HQE jobs 9766 / 9767; logs in `sim/results/sc_prefilter/`.

Variants: **rtl** (as deployed); **box** (TACC_FILT-style integrate-and-dump of D samples on cur and del, chip-rate correlator, shift sf+2); **ideal** (brick-wall ±BW/2, upper bound). Each gets the SC_THR giving noise-only per-window hit probability 1e-2 (matched false alarm). SNR in-channel (SX1302 convention). 50 % lock point, AWGN / Rayleigh:

| Mode | rtl | box | ideal | box gain | ideal gain |
|---|---|---|---|---|---|
| SF7/BW250 | −5.0 / −3.3 | −5.3 / −3.5 | −5.9 / −4.2 | +0.3 / +0.2 | +0.9 / +0.9 |
| SF7/BW125 | −3.7 / −2.1 | −5.8 / −4.2 | −6.7 / −5.3 | +2.1 / +2.1 | +3.0 / +3.2 |
| SF9/BW250 | −8.1 / −6.6 | −8.6 / −6.9 | −9.5 / −8.2 | +0.5 / +0.3 | +1.4 / +1.6 |
| SF9/BW125 | −6.7 / −5.2 | −8.7 / −7.0 | −9.8 / −8.1 | +2.0 / +1.8 | +3.1 / +2.9 |
| SF10/BW125 | −8.3 / −6.9 | −10.1 / −9.0 | −11.3 / −9.8 | +1.8 / +2.1 | +3.0 / +2.9 |
| SF12/BW125 | −11.7 / −9.5 * | −12.6 / −11.1 | −13.7 / −12.4 | +0.9 / +1.6 * | +2.0 / +2.9 * |

\* SF12 rtl cannot reach the matched false-alarm rate: SC_THR = 1 is the finest step and still hits noise at 2.7e-2 (vs 9e-3 for box at SC_THR 7), so its row is flattered.

Findings:
- Gains follow the square-law estimate (½·10·log10 D: 1.5 / 3 dB). With the box filter, BW125 and BW250 lock at the same in-channel SNR, so the BW dependence goes away.
- At BW125 the boxcar captures ~2 of the ~3 dB available. At BW250, a 2-tap boxcar is too weak (+0.3 dB); a short half-band would be needed to reach the ~1 dB.
- The prefilter also coarsens SC_THR scaling ~2–5× and gives SF12 a usable threshold range. The correlator does M/D products per window.
- The reset SC_THR 0x1CC sits far above every matched threshold (noise hit probability 0 in all variants), so it is conservative regardless of filtering.

Not decided, and would be an RTL change: two complex integrate-and-dump stages (cur, and del after the PSRAM read) plus window-shift/SC_THR rescale; replay content is untouched. Open: false-alarm target choice, timing_ref effect (grid unchanged), area.

## Ideal SC_THR (2026-12-10, `sim/sims/sc_thr_ideal.py`, HQE jobs 9773–9775)

Budget: at most 1 false lock per hour on AWGN noise (SC_HITS_REQ 2, i.e. 3 consecutive hits; rate = p_hit³ × windows/s, product law checked against counted runs to within ~30 %). The 1/day value is in brackets. Lock points are in-channel SNR at that threshold (AWGN 50 % / Rayleigh 50 %, one antenna). Logs are in `sim/results/sc_thr_ideal/`.

| SF/BW | rtl SC_THR | rtl lock 50 % | SC_FILT SC_THR | SC_FILT lock 50 % | gain | SX1302 limit | bench-tuned (rtl) |
|---|---|---|---|---|---|---|---|
| SF7/BW250 | 85 (103) | -4.7 / -3.6 | 191 (226) | -5.0 / -3.4 | +0.3 | -7.5 | 82 |
| SF7/BW125 | 42 (50) | -3.4 / -1.6 | 203 (243) | -5.5 / -3.5 | +2.1 | -7.5 | 41 |
| SF8/BW250 | 41 (50) | -6.5 / -5.2 | 92 (110) | -6.8 / -5.5 | +0.2 | -10.0 | — |
| SF8/BW125 | 21 (25) | -5.2 / -3.5 | 99 (117) | -7.0 / -5.6 | +1.9 | -10.0 | 20 |
| SF9/BW250 | 20 (25) | -8.2 / -6.4 | 46 (57) | -8.4 / -7.0 | +0.2 | -12.5 | — |
| SF9/BW125 | 10 (12) | -6.7 / -5.8 | 46 (59) | -8.8 / -6.6 | +2.0 | -12.5 | 10 |
| SF10/BW250 | 10 (12) | -9.7 / -8.2 | 22 (27) | -10.1 / -8.7 | +0.4 | -15.0 | — |
| SF10/BW125 | 5 (6) | -8.2 / -7.1 | 21 (27) | -10.4 / -8.4 | +2.3 | -15.0 | 5 |
| SF11/BW250 | 5 (6) | -11.2 / -9.6 | 11 (14) | -11.5 / -10.5 | +0.3 | -17.5 | — |
| SF11/BW125 | 3 (3) | -9.3 / -7.8 | 13 (15) | -11.7 / -9.4 | +2.4 | -17.5 | 3 |
| SF12/BW250 | 3 (3) | -12.5 / -10.8 | 6 (7) | -12.9 / -12.2 | +0.4 | -20.0 | — |
| SF12/BW125 | 2 (2) | -10.2 / -9.2 | 7 (9) | -12.8 / -11.0 | +2.6 | -20.0 | 1 |

- **The model reproduces the bench.** Ideal unfiltered thresholds (85, 42, 21, 10, 5, 3) match the bench-tuned SC_THR at every point that was tuned. At SF12/BW125 the ideal is 2; the bench used 1 and saw false locks there.
- **With SC_FILT, the threshold depends only on SF:** SC_THR ≈ 200 · 2^(7−SF) for both bandwidths (191/203, 92/99, 46/46, 22/21, 11/13, 6/7). Firmware would need a 6-entry table instead of 12.
- **Granularity.** Unfiltered SF11–12 thresholds are 2–3, so one LSB changes p_hit about 1.5–2× and the 1/h and 1/day values collapse together. With SC_FILT they stay at 6–13.
- **Reset value.** The reset SC_THR 0x1CC (460) sits far above every ideal value. Reset mode is SF7/BW250, whose ideal is 85 without SC_FILT and 191 with it.
- **The detector is still the sensitivity bottleneck.** Even filtered, the 50 % lock point trails the SX1302 limit by 2.0 dB (SF7) to 7.2 dB (SF12).
