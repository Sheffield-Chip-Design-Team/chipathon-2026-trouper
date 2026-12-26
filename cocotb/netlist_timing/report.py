"""Sum up the logs of tb_win.v: report.py <window list> <log> ... Exit code 1 unless every window matches."""
import re
import sys
from pathlib import Path


# DBG_STATUS returns the live level of the debug pins, unsynchronised (#79). In this window the pins change on nearly every
# clock while it is read, so a read may return the value of the clock before or after. Exactly these clocks may differ,
# on SPI_MISO only: they carry bits 0 and 1 of three DBG_STATUS reads, the two live bits (shown by spi_bits.py).
LIVE_READ = "source_and_probes.34.win", "10000", {*range(200, 204), *range(776, 784), *range(1356, 1360)}


# In the same window the host switches DBG0 to another signal (HOST_CS rises at clock 2031), and the pin flickers once.
SWITCH = "source_and_probes.34.win", "GLITCH pin 2 changes 2 times in clock 2033"

# RESETB falls while the memory is being written. With real delays the last clock pulse to the memory is not the one of
# the zero-delay recording, and the memory, still in QPI mode, is then sent its SPI start-up commands (errata, "Reset
# while running"). The pins are the same from the next clock on, only the count of memory clocks stays different, and all
# flip-flops end as recorded.
# Only PSRAM_SCK (mask 08000) may differ, or no pin at all.
# At the slow corner RESETB also falls right before a clock edge of _70054_, which takes it through its data pin.
RESET, RESET_FLOP = "blindreset.166.win", "u_dut._70054_ "


def main(listed, *logs):
    want = {Path(x).name for x in Path(listed).read_text().split()}
    reset = []
    seen, bad, live, clocks, checks, memory, states, low = set(), [], [], 0, 0, 0, 0, {}
    for log in logs:
        inside, here, viol, where, changed, switched = None, 0, 0, set(), set(), False
        for line in open(log, errors="replace"):
            if line.startswith("WINDOW "):
                inside, here, viol, where, changed, switched = Path(line.split()[1]).name, 0, 0, set(), set(), False
            elif inside and "[566]" in line:
                here += not (inside == RESET and RESET_FLOP in line)
            elif line.startswith("GLITCH "):
                switched |= (inside, line.strip()) == SWITCH
            elif line.startswith("DIFF "):
                at, _, got, _, exp = line.split()[1:6]
                where.add(int(at))
                if got != exp:
                    changed.add(int(at))
            elif line.startswith("MEMORY "):
                f = dict(x.split("=") for x in line.split()[2:])
                viol = int(f["violations"])
                memory += int(f["reads"]) + int(f["writes"])
                for k in ("tSP", "tHD", "tCSP", "tCHD", "tCPH", "tCH", "tCL"):
                    low[k] = min(low.get(k, 99999), int(f[k]))
            elif line.startswith("RESULT "):
                f = dict(re.findall(r"(\w+)=\s*(\S+)", line))
                seen.add(inside)
                clocks += int(f["clocks"])
                checks += here
                states += int(f["states"])
                clean = not int(f["flops_wrong"]) and not int(f["load_errors"]) and int(f["glitches"]) == switched and not here
                if (inside, f["pins"]) == LIVE_READ[:2] and where and where <= LIVE_READ[2] and len(where) == int(
                        f["pins_wrong"]) and clean and not viol:
                    live.append(inside)
                elif inside == RESET and clean and f["pins"] in ("00000", "08000") and f["first"] == "305" and viol == 27 and len(changed) <= 1:
                    reset.append(inside)
                elif int(f["pins_wrong"]) or viol or not clean:
                    bad.append(f"{inside}: pins wrong on {f['pins_wrong']} clocks, first {f['first']}, mask {f['pins']}; "
                               f"{f['flops_wrong']} flip-flops; {f['glitches']} glitches; {here} timing messages; {viol} memory violations")
                inside = None
    for x in bad[:40]:
        print("BAD", x)
    for x in live:
        print("UNSYNCHRONISED READ, expected with delays (#79):", x)
    for x in reset:
        print("RESET WHILE RUNNING, expected with delays:", x)
    for x in sorted(Path(p) for p in Path(listed).read_text().split() if Path(p).name in seen):
        with open(x) as f:
            f.readline()
            if f.readline().split()[4] == "0":
                print("PINS ONLY, the recording ends here so there is no end state for the flip-flops:", x.name)
    for x in sorted(want - seen):
        print("NOT RUN", x)
    print(f"{len(seen)} of {len(want)} windows run, {len(seen) - len(bad) - len(live) - len(reset)} clean, {clocks} clocks, "
          f"flip-flops compared {states} times, "
          f"{checks} timing-check messages, {memory} memory transfers; smallest margins seen by the memory (ps): {low}")
    return bool(bad or want - seen)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
