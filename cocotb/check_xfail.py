#!/usr/bin/env python3
"""Check that an xfail bench failed the way its open risk predicts.

Usage: check_xfail.py <suite> <results.xml>

Exit 0 only if the suite ran the expected number of tests, exactly the listed
tests failed, and each failure message matches. Anything else (a broken bench,
a crash, a fix that lands, a new failure) exits 1 and says what differed.
Open Risk numbers are from planning/Open Risks.md.
"""
import re
import sys
import xml.etree.ElementTree as ET

# suite -> (number of tests, {failing test name: regex its message must match})
EXPECTED = {
    "pkt_timeout_states": (3, {  # Open Risk #64
        "test_preamble_acq_timeout_is_ignored": r"asserted for 2562 ticks.*not acted on in ST_PREAMBLE_ACQ.*Open Risk #64",
        "test_wpending_timeout_is_ignored": r"asserted for 3330 ticks.*ignored in ST_W_PENDING.*Open Risk #64",
    }),
    "dbg_qpi_busy": (1, {  # Open Risk #67
        "test_qpi_busy_probe_stuck_after_init": r"never read 0 over 40000 cycles while the real qpi_busy was low on 1\d{4} of them.*Open Risk #67",
    }),
    "packet_end_capture": (64, {  # Open Risk #84: offsets 0-26 lose a capture
        f"test_capture_continuity/pe_offset={n}":
            rf"^packet_end \+{n}: sample \d+: wr_ptr advanced 0,"
        for n in range(27)
    }),
}


def short(message):
    return " ".join(message.split())[:120]


def check(suite, path):
    """Return a list of differences from the expected result (empty = as expected)."""
    total, expected = EXPECTED[suite]
    cases = list(ET.parse(path).getroot().iter("testcase"))
    failed, diffs = {}, []
    for name in sorted({case.get("name") for case in cases if sum(c.get("name") == case.get("name") for c in cases) > 1}):
        diffs.append(f"{name} reported more than once")
    for case in cases:
        bad = case.findall("failure") + case.findall("error")
        if bad:
            failed[case.get("name")] = bad[0].get("error_msg") or bad[0].get("message") or ""
        for extra in bad[1:]:
            diffs.append(f"{case.get('name')} has a second error: "
                         f"{short(extra.get('error_msg') or extra.get('message') or '')}")

    if len(cases) != total:
        diffs.append(f"ran {len(cases)} tests, expected {total}")
    skipped = sum(case.find("skipped") is not None for case in cases)
    if skipped:
        diffs.append(f"{skipped} tests skipped")
    for name in sorted(set(expected) - set(failed)):
        diffs.append(f"{name} did not fail (risk fixed, or test no longer reaches it)")
    for name in sorted(set(failed) - set(expected)):
        diffs.append(f"{name} failed unexpectedly: {short(failed[name])}")
    for name in sorted(set(failed) & set(expected)):
        if not re.search(expected[name], failed[name], re.S):
            diffs.append(f"{name} failed for another reason: {short(failed[name])}")
    return diffs


def main():
    suite, path = sys.argv[1:]
    try:
        diffs = check(suite, path)
    except (KeyError, OSError, ET.ParseError) as exc:
        diffs = [f"cannot check: {exc!r}"]
    for line in diffs[:6]:
        print(f"    xfail check: {line}")
    if len(diffs) > 6:
        print(f"    xfail check: ... {len(diffs) - 6} more")
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
