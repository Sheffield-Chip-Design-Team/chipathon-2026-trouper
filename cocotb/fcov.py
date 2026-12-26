#!/usr/bin/env python3
"""The functional coverage plan, and the comparison with what the suites reached: fcov.py <run directory>.

Each entry is a situation the tests should have reached at least once (bins of hdl/func_cov.sv). NOT_NEEDED lists the ones
left out on purpose, with the reason; if a test reaches one after all, the report says so."""
import sys
from collections import Counter
from pathlib import Path

RATES = [f"sf{s}_bw{b}" for s in range(7, 13) for b in (125, 250)]
WRITABLE = [4, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 24, 25, 26, 27, 30, 31, 39, *range(48, 64),
            112, 114, 115, 116, 117, 119, 120, 121, 122, 123, 3]
HOLD_ONLY = [9, 10, 11, 14, 16, 17, 24, 27, 39]          # refused unless RX_HOLD is set and no packet runs
IDLE_ONLY = [4, 6, 25, 112, 119, 120, 122, 123]          # refused during a packet
READABLE = [0, 1, 2, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 24, *range(26, 112), 112, 113, 114, 115, 116, 117, 118,
            119, 120, 122, 123]


def names(prefix, values):
    return [f"{prefix}{v}" for v in values]


PLAN = {
    "Receive settings at lock": names("lock.", RATES) + names("lock.ants_", range(1, 16)) + names("lock.detector_ant_", range(4))
        + names("lock.sc_filt_", (0, 1)) + names("lock.hits_req_", (0, 1, 2, 3)) + names("lock.backdate_", range(4))
        + names("lock.tacc_filt_", (0, 1)) + names("lock.window_", range(8, 16)) + ["lock.mode_mrc", "lock.mode_bypass"]
        + names("lock.timeout_", ("1_12", "13_79", "80", "81_254", "255")),
    "Lock source and timing": names("lock.", ("natural", "forced", "peer", "tells_peer", "first_chance_after_packet", "later_after_packet")),
    "Packet outcome": names("packet.", ("combined", "late_weights", "no_weights", "no_replay")) + names("phase.", (1, 2, 3)),
    "Combined packet at every rate": names("packet.combined_", RATES),
    "Bypassed packet at every rate": names("packet.bypassed_", RATES),
    "Combined packet with each antenna set": names("packet.combined_ants_", range(1, 16)),
    "Weight commit timing": names("commit.", ("idle", "idle_again", "before_training_done", "in_time", "after_deadline", "during_replay")),
    "Replay": names("replay.delay_", ("0", "1_1499", "1500", "longer")) + names("packet.trim_", range(5)),
    "PSRAM": names("psram.", ("sample_skip", "replay_missed", "overflow", "pointer_wrap", "debug_read", "debug_write", "debug_read_in_packet",
                              "debug_write_in_packet", "debug_meets_capture", "owner_idle", "owner_in_packet", "owner_in_replay")),
    "Noise window": names("noise.", ("started", "done", "refused_in_packet", "refused_busy", "cut_by_lock", "hit_in_window")),
    "Blind mode": ["blind.on", "blind.off", "blind.block", "write.weights_in_blind"] + names("blind.window_", range(8, 16))
        + names("blind.sf", range(7, 13)),
    "Register writes": names("write.", WRITABLE) + ["hold.written_idle", "hold.written_in_packet"],
    "Refused writes": names("refused.", HOLD_ONLY + IDLE_ONLY) + ["refused.weights"],
    "Register reads": names("read.", READABLE),
    "Interrupts": names("irq.set_", range(5)) + names("irq.clear_", range(5)) + ["irq.second_while_pending", "irq.set_and_clear_together"],
    "Detector": names("detector.", ("hit", "miss", "streak_broken", "no_energy")),
    "Accumulator": names("accumulator.", ("i_negative", "i_positive", "q_negative", "q_positive", "pair_clamp_high", "pair_clamp_low",
                                          "diagonal_clamp")),
    "Combiner": names("combiner.gain_", range(8)) + ["combiner.clip_high", "combiner.clip_low"] + names("combiner.bypass_ant_", range(4)),
    "DC removal limits": names("dc.clip_high_ant", range(4)) + names("dc.clip_low_ant", range(4)),
    "Re-modulator and test source": names("remod.backoff_", range(4)) + ["remod.silenced", "source.positive", "source.negative"]
        + names("source.mode_", range(4)),
    "Debug probes": names("debug.group_", range(8)),
    "Reset": names("reset.", ("any", "in_packet", "in_replay")),
}
NOT_NEEDED = {}


def main(out):
    hits, by, failed = Counter(), {}, []
    for f in sorted(Path(out).glob("*/bins")):
        try:                                             # what a failed run reached is no evidence
            result = f.with_name("results.xml").read_text()
        except OSError:
            result = "<failure"
        if "<failure" in result or "<error" in result:
            failed.append(f.parent.name)
            continue
        for line in f.read_text().splitlines():
            name, n = line.split()
            hits[name] += int(n)
            by.setdefault(name, set()).add(f.parent.name)
    planned = [b for bins in PLAN.values() for b in bins]
    assert len(planned) == len(set(planned)), "a bin is planned twice"
    total = reached = 0
    for group, bins in PLAN.items():
        need = [b for b in bins if b not in NOT_NEEDED]
        missing = [b for b in need if not hits[b]]
        total, reached = total + len(need), reached + len(need) - len(missing)
        print(f"{group}: {len(need) - len(missing)} of {len(need)}" + (f"; missing {', '.join(missing)}" if missing else ""))
    for b, why in NOT_NEEDED.items():
        print(f"left out: {b}: {why}" + (f" (but reached by {', '.join(sorted(by[b]))})" if hits[b] else ""))
    one = [b for b in planned if len(by.get(b, ())) == 1]
    print(f"TOTAL {reached} of {total} situations reached; {len(one)} of them by a single suite; "
          f"{len([b for b in hits if b not in planned])} other bins seen")
    if failed:
        print(f"not counted, the suite failed: {', '.join(failed)}")
    return reached != total or bool(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
