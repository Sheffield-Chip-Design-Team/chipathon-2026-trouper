"""Tests that document a known limit of the taped-out chip.

expect_fail=True accepts any failure, so an unrelated bug hides behind it. These pass only if the test fails with
the message recorded for the known limit. Any other failure, and an unexpected pass, fail the suite.
"""
import functools
import re

import cocotb


def known_issue(signature, every=False):
    """every: the message is "N failures: a | b | ...", and each item must match."""
    def wrap(func):
        @functools.wraps(func)
        async def test(dut):
            try:
                await func(dut)
            except AssertionError as error:
                text = " ".join(str(error).split())
                items = re.sub(r"^\d+ failures: ", "", text).split(" | ") if every else [text]
                if all(re.search(signature, item) for item in items):
                    dut._log.info(f"known issue reproduced: {text[:200]}")
                    return
                raise AssertionError(f"failed, but not as the known issue ({signature!r}): {text}") from error
            raise AssertionError(f"known issue no longer reproduces ({signature!r})")
        return cocotb.test()(test)
    return wrap
