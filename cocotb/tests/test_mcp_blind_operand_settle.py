"""
test_mcp_blind_operand_settle.py -- Open Risks #43, `training_operand` MCP
group (signoff SDC v34), blind-mode leg. PR #63 review P1.

The signoff SDC gives rb_tacc_filt / rb_blind_en / rb_bw_sel /
rb_sample_shift -> u_tacc.{mul_out, mulB_out, raw_*_s} a 3-cycle setup
budget. RX_HOLD does not make that honest in blind mode: with BLIND_EN set
the training accumulator keeps re-arming and walking its multiplier while
RX_HOLD is high. The budget therefore rests on the host rule in Firmware Spec
§3a item 0: change TACC_FILT / BW_CFG only with BLIND_EN cleared and the
accumulator drained (>= 2 us), and never in the write that sets or clears
BLIND_EN.

Monitor (u_dut.u_tacc): a config change seen after edge E (filt_en or
sample_shift differs from the previous cycle) must not be followed by an
operand-register load at edge E+1 or E+2. Loads counted conservatively:
  * multiplier: active_cycle = (tdm_active | acc_active) & tdm_wait == 2;
  * raw_*_s:   iq_valid & armed & !tdm_active (superset of the trigger).

  test_blind_cfg_rule_clean    the §3a sequence (main.c blind_set /
      pi_blind_host.py blind_off), swept over 24 start phases with a BW and
      filter change each time: zero violations; non-vacuous (walks ran,
      changes were seen).
  test_blind_cfg_combined_write_violates   negative control: the old single
      write that toggles BLIND_EN and TACC_FILT together, same phase sweep:
      the monitor must flag at least one violation.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

from test_trouper_top import CLK_NS, assert_rx_hold, release_rx_hold, spi_read, spi_write
from test_bypass_e2e import sdm_driver_multi

SF = 7
WIN = 8
PHASES = 24
PHASE_STEP_CLKS = 7          # 24 x 7 = 168 clocks > one BW250 filter dump (128)
RUN_CLKS = 900               # blind running between entry and exit


class OperandMonitor:
    def __init__(self, dut):
        self.t = dut.u_dut.u_tacc
        self.cycle = 0
        self.last_change = -100
        self.prev = None
        self.changes = 0
        self.mul_loads = 0
        self.raw_loads = 0
        self.violations = []

    def start(self, dut):
        cocotb.start_soon(self._run(dut))

    async def _run(self, dut):
        t = self.t
        while True:
            await RisingEdge(dut.IQ_CLK)
            await ReadOnly()
            self.cycle += 1
            cfg = (int(t.filt_en.value), int(t.sample_shift.value))
            if self.prev is not None and cfg != self.prev:
                self.last_change = self.cycle
                self.changes += 1
            self.prev = cfg
            pipe = int(t.tdm_active.value) or int(t.acc_active.value)
            mul_next = pipe and int(t.tdm_wait.value) == 2
            raw_next = (int(t.iq_valid.value) and int(t.armed.value)
                        and not int(t.tdm_active.value))
            self.mul_loads += bool(mul_next)
            self.raw_loads += bool(raw_next)
            gap = self.cycle - self.last_change      # capture at edge cycle+1
            if (mul_next or raw_next) and gap <= 1:
                self.violations.append((self.cycle, gap + 1,
                                        "mul" if mul_next else "raw", cfg))


async def _setup(dut):
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    dut.HOST_CS.value = 1
    dut.SPI_MOSI.value = 0
    dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = 0
    dut.IQ_DATA_Q.value = 0
    dut.RESETB.value = 0
    await Timer(4 * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(8 * CLK_NS, unit="ns")
    cocotb.start_soon(sdm_driver_multi(dut))
    assert await spi_read(dut, 0x00) == 0xA7
    await spi_write(dut, 0x09, SF)          # RX_HOLD is set out of reset
    await spi_write(dut, 0x0A, 0)
    await spi_write(dut, 0x27, WIN)
    await release_rx_hold(dut)
    mon = OperandMonitor(dut)
    mon.start(dut)
    return mon


async def _clks(dut, n):
    if n:
        await Timer(n * CLK_NS, unit="ns")


async def _rule_enter(dut, filt, bw):
    """§3a: BLIND_EN off alone, drain, change filter/BW, BLIND_EN on alone."""
    await assert_rx_hold(dut)
    cfg = await spi_read(dut, 0x27)
    await spi_write(dut, 0x27, cfg & ~0x10)
    await Timer(2000, unit="ns")
    await spi_write(dut, 0x27, WIN | filt)
    await spi_write(dut, 0x0A, bw)
    await spi_write(dut, 0x27, WIN | filt | 0x10)
    await release_rx_hold(dut)


async def _rule_exit(dut):
    await assert_rx_hold(dut)
    cfg = await spi_read(dut, 0x27)
    await spi_write(dut, 0x27, cfg & ~0x10)
    await Timer(2000, unit="ns")
    await spi_write(dut, 0x27, WIN)          # filter off only after drain
    await release_rx_hold(dut)


async def _old_enter(dut, filt, bw):
    """Pre-fix sequence: BW, then BLIND_EN and TACC_FILT in one write."""
    await assert_rx_hold(dut)
    await spi_write(dut, 0x27, WIN)
    await spi_write(dut, 0x0A, bw)
    await spi_write(dut, 0x27, WIN | filt | 0x10)
    await release_rx_hold(dut)


async def _old_exit(dut):
    await assert_rx_hold(dut)
    await spi_write(dut, 0x27, WIN)          # clears BLIND_EN and TACC_FILT together
    await release_rx_hold(dut)


async def _sweep(dut, mon, enter, exit_):
    walks0 = mon.mul_loads
    for k in range(PHASES):
        await _clks(dut, k * PHASE_STEP_CLKS)
        bw = k & 1                           # alternate BW250 / BW125 (sample_shift 1/2)
        await enter(dut, 0x20, bw)
        await _clks(dut, RUN_CLKS)
        await exit_(dut)
    return mon.mul_loads - walks0


@cocotb.test()
async def test_blind_cfg_rule_clean(dut):
    mon = await _setup(dut)
    walks = await _sweep(dut, mon, _rule_enter, _rule_exit)
    dut._log.info(f"rule: {mon.changes} config changes, {walks} multiplier loads, "
                  f"{mon.raw_loads} raw loads, violations {mon.violations[:5]}")
    assert walks > 100, f"vacuous: only {walks} multiplier loads in blind mode"
    assert mon.changes >= 2 * PHASES, f"vacuous: only {mon.changes} config changes seen"
    assert not mon.violations, (
        f"{len(mon.violations)} operand loads < 3 cycles after a config change "
        f"under the Firmware Spec 3a sequence: {mon.violations[:5]}")


@cocotb.test()
async def test_blind_cfg_combined_write_violates(dut):
    mon = await _setup(dut)
    walks = await _sweep(dut, mon, _old_enter, _old_exit)
    dut._log.info(f"combined write: {mon.changes} config changes, {walks} multiplier loads, "
                  f"violations {len(mon.violations)}: {mon.violations[:5]}")
    assert walks > 100, f"vacuous: only {walks} multiplier loads in blind mode"
    assert mon.violations, (
        "negative control: the combined BLIND_EN+TACC_FILT write never landed an "
        "operand load within 2 cycles -- the monitor cannot see the hazard")
