# Risk #84: measured acquisition degradation

**Finding:** the direct loss is one 2 µs sample instant, and the measured
acquisition penalty is concentrated in preambles already underway when the
previous packet ends. No additional missed SC locks were observed for packets
starting at or after re-arm in the tested sweeps. A weak overlapping preamble
can suffer a substantial loss of acquisition probability, especially if only
about three symbols remain. This study does not measure decoder packet error
rate or network throughput.

## Why the distinction matters

Let n=0 be the live capture aborted by the normal +3-clock packet-end pulse,
and M the symbol length at 500 kS/s. Both current RTL and the write-drain
prototype resume SC delay reads at n=1. The capture regression established:

| Post-end sample n | Clean delayed sample | Faulty delayed sample |
|---|---|---|
| 1 through M | x[n−M] | x[n−M−1] |
| M+1 onward | x[n−M] | x[n−M] |

`sc_clr` resets `sym_cnt` and the accumulators. Thus only the first
M-pair decision window after re-arm changes; all subsequent input pairs are
identical. The initial window cannot normally contain a complete pair of
repeated preamble symbols from a packet that starts at n≥0. By the time that
packet has a full repeated-symbol comparison, the gap has aged out.

If the incoming preamble was already underway, the initial window can be
useful. Replacing a period-M comparison with a period-(M+1) comparison reduces
coherence. For a noiseless centered LoRa upchirp, the normalized squared
correlation drops from 1 to approximately **0.4053 at BW250** (−3.92 dB), or
**0.8106 at BW125** (−0.91 dB). These are first-window metric losses, not
whole-receiver sensitivity losses. A lost first hit can delay a three-hit lock
or remove the final opportunity to lock before the preamble ends.

## Method and scope

The reproducible script is `sim/sims/risk84_degradation.py`. It uses the
observed PSRAM sample-ID mapping above and the RTL's integer SC arithmetic:
int8 samples, signed 13-bit snapshots after `sf+sample_shift+2`, exact energy
slice/threshold comparison, `SC_THR=0x1CC`, and three consecutive hits.
The decision arithmetic was checked against `sim/models/sc_rtl.py`.

The desired signal contains eight repeated, correctly oversampled centered
LoRa upchirps at 500 kS/s. AWGN SNR is measured at the selected SC antenna,
before quantization. The target has fixed unit channel gain; quantization
uses a fixed AGC normalization of 40 counts complex rms including noise
(and preceding-signal power when present). Each clean/fault pair uses exactly
the same signal and noise. The detector grid begins at re-arm; onset offsets
are specified relative to that grid, rather than randomized away.

The main sweep covers SF7, SF9 and SF12; both bandwidths; SNR −6, −4, −3, −2,
−1, 0, +2 and +6 dB; and preamble onsets −4.75, −2, −1, 0, +0.25 and +1
symbols relative to packet end. Each of 288 cells has 1,024 paired trials.
Negative onset means the detector was busy with the previous packet while
the incoming preamble had already started. The −4.75 case has 3.25 of its
eight preamble symbols remaining at re-arm.

Negative onsets do not require an RF collision. `packet_ctrl_fsm` ends a
packet only on its fixed `PKT_TIMEOUT_SYMS` timeout (80 symbols at reset),
regardless of the actual packet length, so a short packet leaves the receiver
deaf for the rest of that timeout. Any packet arriving in this dead tail
re-arms with its preamble already underway. The tail length and traffic rate,
not the collision rate, set how often the overlapping case occurs.

A second sweep includes an independent, random-symbol, same-SF LoRa payload
from the previous packet at equal target power, ending at n=0. It covers
SF7/SF12, both bandwidths, five SNRs and five onsets, with 512 paired trials
per cell. Cyclic shifts of the oversampled chirp keep these payload symbols
inside the intended bandwidth. Its 100 cells test whether the findings
depend on assuming only noise in the preceding history.

The endpoint is **SC lock before the eight-symbol preamble ends**. Acquisition
latency is compared only when both paths lock. This is not proof that the
remaining/replayed preamble is sufficient for SX1302 decoding or MRC training.

## Results

For packets starting at n=0, +0.25M or +M:

- Main sweep: no changed lock outcome or latency in 147,456 paired trials.
- Preceding-payload sweep: no changed lock outcome in 30,720 paired trials.
  Nine trials locked one symbol later and 19 one symbol earlier; the changed
  first-window correlation with the old payload can affect early hit runs.

These are observed counts over the specified parameter grid, not a bound on
all propagation conditions. In a single 1,024-trial cell, zero additional
misses corresponds to an approximate one-sided 95% upper bound of 0.29% on
that cell's additional-miss probability. Pooling different cells does not
establish a deployment-wide bound.

For preambles already underway, selected main-sweep results are:

| SF / BW | SNR | Preamble remaining at re-arm | Clean lock | Faulty lock |
|---|---|---|---|---|
| SF7 / 250 kHz | −2 dB | 7 symbols | 1003/1024 (98.0%) | 963/1024 (94.0%) |
| SF7 / 250 kHz | −2 dB | 3.25 symbols | 904/1024 (88.3%) | 9/1024 (0.9%) |
| SF7 / 125 kHz | −2 dB | 3.25 symbols | 992/1024 (96.9%) | 759/1024 (74.1%) |
| SF12 / 250 kHz | −2 dB | 3.25 symbols | 1024/1024 (100%) | 0/1024 (0%) |
| SF7 / 250 kHz | +6 dB | 3.25 symbols | 1024/1024 (100%) | 1024/1024 (100%) |

The 3.25-symbol rows are a deadline cliff rather than a sensitivity curve:
with that onset only three complete windows fit before the preamble ends
(`windows = (end−1)//m` in the script), exactly the three consecutive hits
needed, so any first-window miss is fatal. At SF12 the low metric variance
makes the degraded first window fall below threshold almost deterministically
at −2 dB (clean ≈ 0.15 vs faulty ≈ 0.06 against ≈ 0.112), hence 100% → 0%.
Do not read these rows as typical losses.

The effect persists with a preceding payload: SF7/BW250, −2 dB and 3.25
symbols remaining gave 238/512 clean locks versus 3/512 faulty locks.
Overlapping cases with a longer remaining preamble often recovered with a
one-symbol delay; near threshold, some still missed the preamble deadline.

![Paired SC acquisition probability, with pointwise 95% Wilson bands for the overlapping case](../reports/risk84-degradation/main/detection.png)

`cocotb/tests/test_risk84_degradation.py` independently drove the actual
`src/frontend/sc_detector.v` with 32 clean/fault streams at production
64-clock sample cadence: SF7, both bandwidths, four onset offsets, and SNR
−2/+6 dB. **All lock decisions and timing references matched the integer
study.** This differential check injects the already-traced PSRAM pairs; it
does not resimulate a complete two-radio collision through the full chip.

## Replay path (not simulated)

The study measures SC acquisition only. Code inspection of
`psram_buf_ctrl.v` shows a second, downstream effect on the same overlapping
packets. After the abort, sample n (n ≥ 1) is stored one slot early, while
`iq_sample_cnt` still counts sample 0. For a preamble already underway, the
detector windows start at re-arm, so `timing_ref` ≥ 1 (typically 1 for a lock
in windows 0–2). With the default `REPLAY_BACKDATE_SYMS` = 1, `buf_base`
moves one symbol back across n = 0. The replay then starts one sample early
and skips sample 0, so the SX1302 receives a replayed preamble with one
sample missing: a 2 µs step (half a chip at BW250). This applies even to
overlapping packets that do achieve SC lock. For packets starting at n ≥ 0
the missing sample precedes the preamble and is harmless. Whether the SX1302
tolerates the step is not measured.

## Decision

For traffic that starts after the receiver becomes available, the evidence
supports a small acquisition impact under these conditions. The earlier
statement that any packet starting during the next symbol might suffer
sensitivity loss was too broad: the first useful repeated-symbol comparison
normally occurs after the gap has aged out.

For reception that relies on recovering preambles already underway when the
receiver re-arms, the impact can be material. Preserve the write at the next
planned RTL/P&R revision if that behavior matters. This strengthens the case
for the repair, but does not quantify overall throughput or overturn the
existing accepted-risk decision by itself. A frozen-GDS decision should use
the expected frequency of such overlaps and the system's recovery goals.

Production RTL and the unapplied prototype patch are unchanged. Missing
extensions are CFO, multipath/fading, AGC transients, decimator/DC-removal
transients, other SF/BW collision combinations, alternative firmware SC
thresholds/hit counts, actual traffic statistics (including the timeout dead
tail above), the replayed-preamble sample gap above, and downstream decoding.

## Reproduction and artifacts

```bash
OPENBLAS_NUM_THREADS=1 python3 -m sim.sims.risk84_degradation \
  --output reports/risk84-degradation/main --trials 1024
OPENBLAS_NUM_THREADS=1 python3 -m sim.sims.risk84_degradation \
  --output reports/risk84-degradation/prior-payload --sfs 7 12 \
  --snrs -4 -3 -2 0 6 --onsets -4.75 -1 0 0.25 1 --prior-db 0 --trials 512
MPLCONFIGDIR=/tmp/risk84-mpl python3 -m sim.sims.plot_risk84_degradation \
  reports/risk84-degradation/main
```

Each output directory contains the seed/config metadata and per-cell JSON/CSV
counts. The main plot is also exported as PDF. For the RTL check, inside the
`chipathon26` image, run the existing `cocotb/sc_timing_golden` Makefile with
`SIM=icarus COCOTB_TEST_MODULES=test_risk84_degradation EXTRA_ARGS=`. The
compact log and result XML are saved as
`reports/risk84-degradation/rtl-check.log` and
`reports/risk84-degradation/rtl-check-results.xml`.
