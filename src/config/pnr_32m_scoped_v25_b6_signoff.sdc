# pnr_32m_scoped_v25_b6_signoff.sdc
# ============================================================================
# v34 (2026-12-10) -- TT-SIGNOFF TRIM.  The test chip signs off at nom/min/max
#   TT setup + hold at all corners (SS is context only, Open Risks #1).  Only
#   the six multicycle groups that TT single-cycle timing actually needs are
#   kept: paced_dsp, tacc_accumulate, timing_ref_hits, timing_ref_config,
#   training_operand, pcfsm_quasi_static.  The other ten (sc_quasi_static,
#   sc_prefilter, pcfsm_latched_timing_ref, pcfsm_mval, pcfsm_mval_write,
#   training_window, iq_samp_cnt, pcfsm_tick_decrement, psram_barrel_shift,
#   regbank_write) are commented out below with a "# TRIM-TT" prefix, so STA
#   now checks those paths single-cycle.  Evidence (9 corners, jobs 9835/9836):
#   P&R 9813 nom_tt +1.75, min_tt +2.67, max_tt +0.66 ns; P&R 9823 +3.68 /
#   +4.13 / +3.02 ns; no path < 0.5 ns at max_tt on either; hold identical to
#   the full set (worst +0.106 ns FF).  pcfsm_quasi_static was first dropped
#   (passed on 9813) and restored after 9823 failed TT by -1.86 ns on
#   rb_sf_cfg -> acq_cnt: the needed set is route-dependent.  The P&R
#   SDC (pnr_32m_scoped_v25_b6.sdc) still carries the full set -- it only
#   steers optimisation, and changing it re-rolls routing.  Re-check on every
#   promoted run: the margins are route-dependent.  Open Risks #43.
# SIGNOFF-ONLY SDC.  This is pnr_32m_scoped_v25_b6.sdc (the P&R SDC) plus the
# marked signoff-only additions v28..v33:
#   v28 (2026-08-27) -- the `tacc_accumulate` exception group.
#   v29 (2026-08-27) -- dcr_valid -> iq_samp_cnt[*] and (2026-09-03) PSRAM QPI
#        source-synchronous output timing (Open Risk #69): a PSRAM_SCK generated
#        clock + CE#/SIO output delays + read-data input delays, and exclusion
#        of those pads from the generic core-output rule.
#   v30 (2026-08-27) -- pcfsm B6 down-counter load + tick-decrement paced MCP.
#   v31 (2026-09-04) -- set_false_path on the two-pin digital debug-probe pad
#        paths (DBG0_OUT wholesale; the debug side of the shared IRQ_OUT/DBG1
#        pad), which the generic core-output rule otherwise leaves as the SS
#        worst path in the design.
#   v32 (2026-09-04) -- narrow the `paced_dsp` -through wildcard: exclude the six
#        u_dec.int_i1/i2/i3/q1/q2/q3 CIC integrator recurrences (updated every
#        clk_32m edge, real separation 1 cycle) from the 3-cycle budget. See the
#        block comment at the paced_nets definition below.
#   v33 (2026-09-05) -- narrow it again: exclude the Open Risk #68 window-epoch
#        control tags (u_tacc.win_epoch/tdm_epoch/acc_epoch) -- window-control
#        state, not multiply/accumulate state, so they stay single-cycle timed.
#        Post-route STA backstop: SGE job 5648, all six nets MET at MCP=1,
#        worst setup slack +15.73 ns.
# It is used as SIGNOFF_SDC_FILE only; PNR_SDC_FILE stays the plain
# pnr_32m_scoped_v25_b6.sdc so the placed/routed netlist is bit-for-bit the
# job-5105 flow (adding tacc_accumulate to the P&R SDC strands the IQ_CLK root
# clkbuf with no routing access point -- DRT-0073, job 5112; the PSRAM
# generated clock is kept out of the P&R SDC for the same class of reason
# until a routed run clears it).
# Keep everything except the marked v28..v33 blocks identical to the P&R SDC.
# ============================================================================
#
# pnr_32m_scoped_v25_b6.sdc
# v25_b6 = v20_baseline_minff adapted for the B6 packet_ctrl_fsm rewrite
#   (area roadmap 7/8): the three 32-bit absolute deadline registers
#   acq_timeout_q/wpend_timeout_q/pkt_end_q are now narrow DOWN-COUNTERS
#   acq_cnt[19:0]/wpend_cnt[19:0]/pkt_cnt[22:0], loaded once in ST_ACQ_SETUP
#   and decremented per captured sample (iq_tick).
#   SDC deltas vs v20_baseline_minff:
#     * pcfsm_timeout_regs re-pointed at the new counter register nets.
#     * The three -through exception blocks (qs_srcs / lat_timing_ref / M_val)
#       are KEPT: they now relax only the one-shot ST_ACQ_SETUP load arc.
#       The per-tick decrement path (cnt -> cnt-1 -> cnt) does NOT traverse
#       any -through net, so it stays honestly MCP=1; likewise the live
#       sample_count (elapsed-correction) operand into the load.
#   VERIFY after STA: no STA-0361/0472 on the u_pcfsm.*_cnt patterns (the
#   silent-no-op failure mode this file's history documents).
#
# pnr_32m_scoped_v20.sdc
# v24 = v23 + the RTL fix for Open Risk #39's write-arc dishonesty.
#   packet_ctrl_fsm.v previously computed acq_timeout_q/wpend_timeout_q/
#   pkt_end_q combinationally from the LIVE `timing_ref` input on the very
#   same edge as `sc_lock` -- a genuine single-cycle arc that the v20 blanket
#   relaxation (superseded by v21) had dishonestly budgeted at 3 cycles.
#   Once v21 narrowed the relaxation to only quasi-static rb_* sources, this
#   arc was left honestly single-cycle and STA correctly exposed it as a real
#   violation (`timing_ref[7] -> acq_timeout_q[31]`, -15.69 ns, job 3367).
#   FIX (RTL, not SDC): packet_ctrl_fsm.v now only latches `lat_timing_ref
#   <= timing_ref` on the sc_lock edge (a plain register copy), and computes
#   acq_timeout_q/wpend_timeout_q/pkt_end_q ONE CYCLE LATER, in a dedicated
#   `ST_ACQ_SETUP` state, from `lat_timing_ref` -- which does not change again
#   until the next sc_lock edge (thousands of cycles away). That makes the
#   `lat_timing_ref -> {acq_timeout_q, wpend_timeout_q, pkt_end_q}` arc
#   genuinely tolerant of a multicycle exception, same honest-quasi-static
#   justification as every other relaxation in this file -- not a blanket
#   `-to` over a fast-changing operand. See `src/control/packet_ctrl_fsm.v`.
#
# v23 = v22 + a fourth missed cone found while verifying v22 (job 3368,
#   RUN_2026-07-13_00-39-09): with the two v22 clusters (packet_active ->
#   u_sc.acc_ci0, rb_bw_sel -> u_sc.eval_step/mul_start) gone from the worst-
#   path position, the new worst SS path (-16.60 ns) is rb_bw_sel ->
#   u_sc.timing_ref[31] directly -- untouched by either v21 or v22.
#   sc_detector.v:449 computes `sc_off = n_hits_p1 << (sf + sample_shift)`,
#   which feeds `timing_ref` alongside eval_sample_mark. v21's
#   `timing_ref_reg` scoping only covered the `rb_sc_hits_req` source (the
#   n_hits_p1 operand); it never covered the `sf`/`sample_shift` operand of
#   the SAME shift expression, because that gap wasn't visible until v22
#   cleared the two bigger violators masking it -- same "-through wildcard
#   leaves an unscoped sibling arc" pattern as every entry in this file.
#   FIX: reuse the already-defined `timing_ref_reg` (v21, further below --
#   the executable set_multicycle_path commands for this cone live right
#   after that definition, not here, since Tcl requires $timing_ref_reg to
#   be `set` before it's referenced) and add rb_sf_cfg/rb_sample_shift/
#   rb_bw_sel as an additional quasi-static `-through` source, same honest
#   justification as every other rb_sf_cfg/rb_bw_sel scoping in this file
#   (write-gated to !packet_active, Open Risk #31/#32).
#
# v22 = v21 + two more missed cones inside sc_detector (u_sc), Open Risk #40.
#   Same "-through <hierarchy-wildcard> misses a cross-boundary/optimized-
#   away net" bug class as every entry in this file's history. Netlist
#   cross-check (job 3367, RUN_2026-07-12_21-56-16) traced the worst SS path
#   (-16.01 ns) as packet_active -> packet_done_pulse -> u_sc.acc_ci0[19]:
#   packet_active/packet_done_pulse are TOP-LEVEL nets (trouper_top.v,
#   sourced from packet_ctrl_fsm), not `u_sc.*`-prefixed, so the existing
#   `-through u_sc.*` paced_nets wildcard (below) never matches this path --
#   the destination register's own Q net happens to be named
#   u_sc.acc_ci0[19], but that's downstream of the violating arc, not part
#   of it. A second cluster (200 violators) is the same failure mode:
#   rb_bw_sel feeds sc_detector's M_val (case(sf)<<sample_shift,
#   sc_detector.v:141-149), which gates the symbol-boundary condition at
#   sc_detector.v:364 -- rb_bw_sel is also a top-level net, never
#   `u_sc.*`-prefixed.
#   Two genuinely quasi-static sources, two honest fixes:
#   (1) sc_clr (= packet_done_pulse, falling edge of packet_active) only
#       pulses once per packet re-arm (TRPR-SCD-014, Open Risk #2's fix).
#       The registers it resets (sc_detector.v:492-507) aren't touched again
#       until the next real correlation event -- Open Risk #27 item 4
#       measures a minimum ~256-sample (many-thousand-clock) SC hold-off
#       after del_rdy, so a 3-cycle setup budget is trivially safe, same
#       justification class as the v15 del_offset_r / v21 pcfsm fixes.
#   (2) rb_sf_cfg/rb_sample_shift/rb_bw_sel are packet-active write-gated
#       (Open Risk #31/#32) -- quasi-static, host (kHz) rate, the same
#       source class already scoped for pcfsm/tacc above. They drive M_val,
#       which gates the symbol-boundary snapshot/reset block
#       (sc_detector.v:364-385).
#   Scope = -through <quasi-static source net> -to <specific dff cells>,
#   never a bare `-to` or a hierarchy wildcard alone (same discipline as
#   v21). A fast/real path into any of these registers that does NOT route
#   through the named quasi-static source (e.g. eval_step's own mul_done-
#   driven increment at sc_detector.v:426) is untouched and stays honestly
#   single-cycle.
# v26 (2026-08-15): the sc_clear exception is WITHDRAWN, not narrowed.
#
# It was unsound in a way none of the other groups are: `packet_done_pulse` is
# a registered ONE-CYCLE pulse (trouper_top.v:594-596) into synchronous-clear
# registers that sample every cycle, so the capture is at t+1 and there was
# never a 3-cycle settling window to grant.  It also bought no timing -- with
# the exception removed the cone MEETS across all 148 endpoint cells:
#
#     max_ss_125C_3v00   +3.94 ns    (SGE job 4374)
#     max_ss_125C_4v50  +13.29 ns    (SGE job 4373)
#
# measured on job 3738's routed netlist under an MCP-free SDC
# (rtl-test/ol_trouper_top/sc_clr_slack.tcl).  A single pulse into clear
# enables has trivial logic depth despite the 107-flop-bit fanout, so this arc
# times honestly.  Deleting it removes risk for zero timing cost; the
# alternative considered and rejected was stretching the pulse to >=3 cycles,
# which would have needed a dedicated signal (packet_done_pulse also drives
# packet_end into u_psram and an IRQ set bit).  See Open Risks #43.

set sc_qs_srcs [get_nets -hierarchical {rb_sf_cfg* rb_sample_shift* rb_bw_sel* rb_sc_filt*}]
set sc_boundary_regs [get_cells -of_objects \
    [get_nets -hierarchical {u_sc.sym_cnt[*] \
        u_sc.eval_ci0[*] u_sc.eval_cq0[*] u_sc.eval_E0cur[*] u_sc.eval_E0del[*] \
        u_sc.eval_mag_acc[*] u_sc.eval_e_acc[*] u_sc.eval_step[*] \
        u_sc.eval_busy u_sc.mul_start u_sc.eval_sample_mark[*] \
        u_sc.acc_ci0[*] u_sc.acc_cq0[*] u_sc.acc_E0cur[*] u_sc.acc_E0del[*]}] \
    -filter {ref_name =~ *dff*}]
# TRIM-TT 2026-12-10: set_multicycle_path 3 -setup -through $sc_qs_srcs -to $sc_boundary_regs
# TRIM-TT 2026-12-10: set_multicycle_path 2 -hold  -through $sc_qs_srcs -to $sc_boundary_regs

# EXPLORATORY (2026-12-10, planning/sc-prefilter-study-2026-12-09.md): SC_FILT
# (0x1B[2]) channel prefilter. rb_sc_filt, like rb_sample_shift/rb_bw_sel, is
# written only under cfg_wr_ok (RX_HOLD && !packet_active), so it is the same
# honest quasi-static class as sc_qs_srcs. It selects the boxcar operand path
# into the TDM operand/latch registers and the box_* group accumulators, and
# the snapshot shift into eval_* (covered by adding it to sc_qs_srcs above).
set sc_filt_srcs [get_nets -hierarchical {rb_sc_filt* rb_sample_shift* rb_bw_sel*}]
set sc_filt_regs [get_cells -of_objects \
    [get_nets -hierarchical {u_sc.tlat_ci0[*] u_sc.tlat_qi0[*] u_sc.tlat_di0[*] u_sc.tlat_dq0[*] \
        u_sc.tdm_a_r[*] u_sc.tdm_b_r[*] \
        u_sc.box_ci[*] u_sc.box_cq[*] u_sc.box_di[*] u_sc.box_dq[*]}] \
    -filter {ref_name =~ *dff*}]
# TRIM-TT 2026-12-10: set_multicycle_path 3 -setup -through $sc_filt_srcs -to $sc_filt_regs
# TRIM-TT 2026-12-10: set_multicycle_path 2 -hold  -through $sc_filt_srcs -to $sc_filt_regs
#
# v21 = v20 + three missed rb_* -> derived-register cones scoped (Open Risk
#   #39), plus the pcfsm timeout-register relaxation narrowed from a blanket
#   `-to` (which silently also covered the timing_ref-driven operand) to
#   `-from <quasi-static rb_* srcs> -to <regs>`.
#   BUG: the v20 blanket `-to pcfsm_timeout_regs` MCP=3 relaxes ALL paths
#   landing on acq_timeout_q/wpend_timeout_q, including the operand that
#   begins at `timing_ref` (sc_detector.v:441/450, set on the SAME edge as
#   sc_lock). packet_ctrl_fsm latches these timeout regs on the very next
#   edge (`sc_lock && !sc_lock_prev`, 1 cycle after sc_detector's write) -- so
#   the timing_ref -> adder -> {acq_timeout_q, wpend_timeout_q, pkt_end_q} arc
#   has only 1 REAL cycle of margin, not the 3 the blanket relaxation grants
#   it. Silicon could latch a corrupt per-packet timeout if the adder's
#   physical delay lands between 1 and 3 clock periods.
#   Separately, `pkt_end_q` (same always-block, same edge, same
#   timing_ref-plus-quasi-static-shift arithmetic as acq_timeout_q/
#   wpend_timeout_q) was simply omitted from the v20 `get_nets` list below --
#   its rb_sf_cfg-sourced worst path (-20.4 ns, current SS floor) never got
#   scoped at all.
#   Same class of miss on two more cones: `rb_sc_hits_req -> timing_ref`
#   (inside u_sc; the destination net keeps its top-level name `timing_ref`,
#   not `u_sc.timing_ref`, because it wires straight through to a top-level
#   net of the same name -- the `u_sc.*` wildcard further below never matches
#   it) and `rb_tacc_window_syms -> u_tacc.acc_end`/`acc_start` (the arriving
#   cone is fully anonymized by synthesis, so `-through [get_nets
#   -hierarchical u_tacc.*]` never sees it either -- same failure mode as the
#   v20 pcfsm bug this header describes).
#   FIX: scope all four cones by `-from <the specific quasi-static reg_bank
#   net(s)> -to <the specific destination register(s)>`, never by a blanket
#   `-to` alone. This is deliberately narrower than the superseded v20 pcfsm
#   fix below: it relaxes only the timing arcs that actually originate at a
#   quasi-static rb_* source (host-writable, kHz-rate, long-settled by the
#   time any hit/lock event samples it) and leaves every path from a
#   fast-changing operand (timing_ref, eval_sample_mark, sample_count) at
#   honest single-cycle, where STA will now correctly flag it if it is a real
#   violation instead of hiding it under someone else's multicycle budget.
# NOTE: OpenSTA's set_multicycle_path -from only accepts clock/instance/pin
# objects, not Net objects ("unsupported object type Net" at STA time, caught
# in the v21 job-3365 signoff attempt) -- unlike -through, which does accept
# nets (see the dbg_nets/rb_write_bus/paced_nets precedent below). So the
# quasi-static-source scoping below uses -through, not -from, for the source
# side; -to stays on the destination register cells as before. A path is only
# relaxed if it both routes through the quasi-static net AND lands on the
# scoped register, so a timing_ref/sample_count-only path (never touching the
# quasi-static net) is untouched and stays honestly single-cycle.
# rb_bw_sel is included alongside rb_sample_shift because synthesis merged
# the `rb_sample_shift = rb_bw_sel ? 2'd2 : 2'd1` ternary straight into
# rb_bw_sel's fanout -- rb_sample_shift never survives as its own net on the
# worst path (confirmed: job 3366 signoff, the -27.19 ns SS violator's
# post-register net is literally named `rb_bw_sel`, not `rb_sample_shift`),
# so -through rb_sample_shift* alone silently missed it, the same failure
# mode as every other bug documented in this file's history.
set pcfsm_qs_srcs [get_nets -hierarchical {rb_sf_cfg* rb_sample_shift* rb_bw_sel* \
    rb_pkt_timeout_syms* rb_tacc_window_syms*}]
set pcfsm_timeout_regs [get_cells -of_objects \
    [get_nets -hierarchical {u_pcfsm.acq_cnt[*] u_pcfsm.wpend_cnt[*] \
                              u_pcfsm.pkt_cnt[*]}] \
    -filter {ref_name =~ *dff*}]
set_multicycle_path 3 -setup -through $pcfsm_qs_srcs -to $pcfsm_timeout_regs
set_multicycle_path 2 -hold  -through $pcfsm_qs_srcs -to $pcfsm_timeout_regs

# v24: lat_timing_ref -> {acq_timeout_q, wpend_timeout_q, pkt_end_q} (Open Risk
# #39 write-arc fix, see v24 header at top of file). packet_ctrl_fsm.v now
# computes these three registers from lat_timing_ref one cycle after it is
# latched, in ST_ACQ_SETUP, instead of combinationally from the live
# timing_ref input on the same edge as sc_lock. lat_timing_ref is stable from
# the moment it's latched until the next sc_lock edge (thousands of cycles
# later), so -- unlike the superseded v20 blanket relaxation this replaces --
# this exception is honest: the source genuinely cannot arrive with a
# different value mid-relaxation-window.
set pcfsm_lat_timing_ref [get_nets -hierarchical {u_pcfsm.lat_timing_ref[*]}]
# TRIM-TT 2026-12-10: set_multicycle_path 3 -setup -through $pcfsm_lat_timing_ref -to $pcfsm_timeout_regs
# TRIM-TT 2026-12-10: set_multicycle_path 2 -hold  -through $pcfsm_lat_timing_ref -to $pcfsm_timeout_regs

# v24: u_pcfsm.M_val -> {acq_timeout_q, wpend_timeout_q} (Open Risk #40's
# "M_val not itself explicitly scoped" residual, confirmed as the new worst
# path (-5.15 ns) once the lat_timing_ref fix above closed the write arc).
# packet_ctrl_fsm.v:46-49 has its OWN M_val register (`M_val <= 1 <<
# (sf+sample_shift)`), separate from sc_detector's, recomputed every cycle
# from sf/sample_shift -- but sf/sample_shift are themselves rb_sf_cfg/
# rb_bw_sel-derived and write-gated to !packet_active (Open Risk #31/#32), so
# M_val only actually changes at host rate, same quasi-static class as every
# other exception in this file. M_val's own registered Q net is the source of
# this cone (not rb_sf_cfg directly -- the path never touches the rb_*  nets,
# only M_val's), which is why the existing $pcfsm_qs_srcs -through list (rb_*
# nets) never matched it.
set pcfsm_mval [get_nets -hierarchical {u_pcfsm.M_val[*]}]
# TRIM-TT 2026-12-10: set_multicycle_path 3 -setup -through $pcfsm_mval -to $pcfsm_timeout_regs
# TRIM-TT 2026-12-10: set_multicycle_path 2 -hold  -through $pcfsm_mval -to $pcfsm_timeout_regs

# v27: rb_sf_cfg -> u_pcfsm.M_val itself (Open Risk #46/1117sq-margin follow-up,
# job 4501: SS worst path -22.25 ns, `rb_sf_cfg[3]` -> clkinv/nand4/nand2/nor4
# -> `u_pcfsm.M_val[3]` D pin -- i.e. the WRITE arc into M_val, not the read
# arc out of it that $pcfsm_mval above already covers). This is the converse
# gap from the one the v24 block above closed: $pcfsm_qs_srcs's -through list
# already includes rb_sf_cfg*/rb_sample_shift*/rb_bw_sel*, so it DOES match
# this path -- but its -to list is $pcfsm_timeout_regs (acq_cnt/wpend_cnt/
# pkt_cnt), which M_val's own register is not a member of. The path was never
# excepted by either block: $pcfsm_qs_srcs matches-through-but-not-to, $pcfsm_mval
# matches-to-but-not-through (M_val is that group's SOURCE, not its destination).
# Same justification as both: M_val is combinationally recomputed every cycle
# from sf/sample_shift (packet_ctrl_fsm.v:46-49, `M_val <= 1 << (sf+sample_shift)`,
# no load enable), but sf/sample_shift only change at host write rate and are
# write-gated to !packet_active (Open Risk #31/#32) -- M_val genuinely differs
# from its previous value only in the handful of cycles after a legitimate
# config write, same quasi-static class as every exception in this file.
# cocotb/tests/test_mcp_pcfsm_settle.py's SettleMonitor already includes M_val
# in its monitored source set and asserts it (like sf/sample_shift) is stable
# for >=3 cycles before the ST_ACQ_SETUP capture -- that is the architectural
# half of this exception's proof (nothing downstream needs a correct M_val
# before 3 settled cycles have passed); this SDC change is what makes STA
# actually check the physical implementation meets that same budget on the
# write side. Not yet re-run post-change -- see mcp_audit_manifest.json entry.
set pcfsm_mval_regs [get_cells -of_objects \
    [get_nets -hierarchical {u_pcfsm.M_val[*]}] -filter {ref_name =~ *dff*}]
# TRIM-TT 2026-12-10: set_multicycle_path 3 -setup -through $pcfsm_qs_srcs -to $pcfsm_mval_regs
# TRIM-TT 2026-12-10: set_multicycle_path 2 -hold  -through $pcfsm_qs_srcs -to $pcfsm_mval_regs

# v21: rb_tacc_window_syms -> u_tacc.acc_start/acc_end. Same arithmetic shape
# as the pcfsm block above (a fast operand -- timing_ref or sample_count --
# plus a quasi-static shifted window width), same narrow -through/-to scope so
# the timing_ref/sample_count-sourced paths stay honestly single-cycle.
# 2026-12-10: + u_tacc.blk_next (blind block re-arm: sample_count + ((window+1) << (sf+ss)),
# same shape as acc_end; SS -10.7 ns in jobs 9762/9771 was this uncovered arc).
set tacc_qs_srcs [get_nets -hierarchical {rb_tacc_window_syms* rb_sf_cfg* rb_sample_shift* rb_bw_sel*}]
set tacc_window_regs [get_cells -of_objects \
    [get_nets -hierarchical {u_tacc.acc_start[*] u_tacc.acc_len[*] u_tacc.blk_next[*]}] \
    -filter {ref_name =~ *dff*}]
# TRIM-TT 2026-12-10: set_multicycle_path 3 -setup -through $tacc_qs_srcs -to $tacc_window_regs
# TRIM-TT 2026-12-10: set_multicycle_path 2 -hold  -through $tacc_qs_srcs -to $tacc_window_regs

# v25_b6 + blind (2026-12-09, job 9758): quasi-static config -> training_acc
# operand registers. rb_tacc_filt / rb_blind_en (0x27[5]/[4], new with blind
# mode) and rb_bw_sel / rb_sample_shift select the boxcar operand path
# (training_acc opnd(): filt_on, sample_shift) feeding mulA_ext/mulB_ext and the
# raw_*_s group sums. RX_HOLD alone does NOT make this honest: it does not stop
# the accumulator while BLIND_EN is set. The 3-cycle budget rests on the host
# rule in Firmware Spec 3a item 0 -- change TACC_FILT/BW only with BLIND_EN off
# and drained (>= 2 us), never in the write that toggles BLIND_EN (main.c
# blind_set, pi_blind_host.py blind_off) -- checked by
# cocotb/tests/test_mcp_blind_operand_settle.py, which also shows the old
# combined write violating it (PR #63 review P1).
# Job 9758 showed the paced_nets -through u_tacc.* blanket silently missing
# these arcs once synthesis left no named u_tacc net on them (TT -12 ns,
# SS -63 ns, false), so they get their own -through/-to scope.
set tacc_opnd_srcs [get_nets -hierarchical {rb_tacc_filt* rb_blind_en* rb_bw_sel* rb_sample_shift*}]
set tacc_opnd_regs [get_cells -of_objects \
    [get_nets -hierarchical {u_tacc.mulA_ext[*] u_tacc.mulB_ext[*] u_tacc.raw_i*_s[*] u_tacc.raw_q*_s[*]}] \
    -filter {ref_name =~ *dff*}]
set_multicycle_path 3 -setup -through $tacc_opnd_srcs -to $tacc_opnd_regs
set_multicycle_path 2 -hold  -through $tacc_opnd_srcs -to $tacc_opnd_regs

# ==== v28 (2026-08-27) -- SIGNOFF-ONLY, present in this file, absent in the P&R SDC ====
# training_acc Zpair_i*/Zpair_q*/Zdiag_* accumulate recurrence.
# training_acc's 32-bit accumulator outputs are wired straight through to
# trouper_top's `Zpair_i/Zpair_q [0:5]` / `Zdiag [0:3]` wire arrays
# (trouper_top.v:329-332) for reg_bank readback, so post-synthesis the driving
# flops' Q nets keep the TOP-LEVEL names `Zpair_q[3][10]` etc. -- never
# `u_tacc.Zpair_q3`. The `paced_nets` `-through [get_nets -hierarchical u_tacc.*]`
# wildcard further below is meant to cover this cone but never matches it: same
# "output net keeps its top-level name, the u_*-wildcard misses it" failure mode
# as v21 (timing_ref), v22 (acc_ci0), v27 (M_val write arc). Job 5105's SS WNS
# worst path (-15.71 ns) is exactly `Zpair_q[3][10]` -> aoi222/aoi21/xor3/... ->
# a sibling Zpair register, reported single-cycle.
# NOT a new relaxation class: the MAC into these accumulators is the same
# TDM_WAIT=2 pacing -- one pipeline advance per 3 clocks, 16 steps per 64-clock
# iq_valid sample (training_acc.v:40,89-97) -- that `paced_dsp` already covers
# and cocotb/tests/test_mcp_tacc_settle.py already proves (SGE job 4083, 8/8).
# Every functional write to Zpair_i*/Zpair_q*/Zdiag_* is either that paced
# accumulate (guarded by `acc_active && active_cycle`, training_acc.v:298) or
# the constant zero-load at arm (training_acc.v:250-256) -- no fast operand --
# so a bare `-to` endpoint scope is honest, same as the v18 bshift_regs
# precedent. Pattern: these are 2-D wire arrays flattened to escaped names like
# `Zpair_q[3][10]`; a `[*]` bus glob is unreliable against a doubly-subscripted
# name, so use a plain trailing `*` (no other net shares these prefixes).
# SIGNOFF-ONLY because adding it to the P&R SDC perturbs the post-GRT resizer
# into stranding the IQ_CLK root clkbuf (DRT-0073, job 5112); the P&R netlist
# stays the conservative job-5105 build with these paths at single-cycle.
set tacc_acc_regs [get_cells -of_objects \
    [get_nets -hierarchical {Zpair_i* Zpair_q* Zdiag*}] \
    -filter {ref_name =~ *dff*}]
set_multicycle_path 3 -setup -to $tacc_acc_regs
set_multicycle_path 2 -hold  -to $tacc_acc_regs
# ==== end v28 signoff-only block ====

# ==== v29 (2026-08-27) -- SIGNOFF-ONLY, present in this file, absent in the P&R SDC ====
# dcr_valid -> iq_samp_cnt[*] (top-level 32-bit sample counter, trouper_top.v:171
# `if (dcr_valid) iq_samp_cnt <= iq_samp_cnt + 32'd1`). Post-DRV/v28 this cone is
# the SS worst path (job 5118: `_63606_/dcr_valid` -> xor2/oai/... -> `_63751_`,
# WNS -15.51 ns), reported single-cycle. It is genuinely idle-bound, same class
# as paced_dsp: `dcr_valid` is a 1-clock pulse once per HB2 output frame
# (sd_decimator_poly.v:348 sets iq_valid<=4'hf on hb2_stream_last only, zeroed
# every other cycle; dc_removal.v:110 is a 1-cycle registered passthrough), so
# the increment recurrence has ~63 idle IQ_CLK cycles between launches. Its
# consumers (u_psram circular write ptr, u_pcfsm per-sample deadline counters)
# only sample iq_samp_cnt on that same dcr_valid/iq_tick cadence, so the value
# is fully settled before any read. iq_samp_cnt is a top-level net (not u_dec.*)
# so paced_dsp's `-through u_dec.*` wildcard never covered it.
# PROOF: cocotb/tests/test_mcp_iq_samp_cnt_settle.py (top-level trouper_top),
# SGE job 5120, 3/3 PASS -- (1) dcr_valid never high on two consecutive IQ_CLK
# edges (~40 pulses, min spacing 64), (2) iq_samp_cnt only ever +1, always
# post-dcr_valid, min gap 64 cycles (21x the 3-cycle budget), (3) reset-mid-
# stream clears to 0 and re-arms under the same discipline. With no adjacent
# launch edge the 2-hold reference edge carries identical data, so hold is safe.
# Only writes to iq_samp_cnt are the async reset and the +1 -> bare `-to` scope
# is honest (v18 bshift_regs / v28 tacc_acc_regs precedent).
# SIGNOFF-ONLY for the same reason as v28: keep the P&R netlist bit-identical to
# job 5105 (adding paced MCPs to the P&R SDC perturbs the resizer -> DRT-0073).
set iq_samp_cnt_regs [get_cells -of_objects \
    [get_nets -hierarchical {iq_samp_cnt[*]}] \
    -filter {ref_name =~ *dff*}]
# TRIM-TT 2026-12-10: set_multicycle_path 3 -setup -to $iq_samp_cnt_regs
# TRIM-TT 2026-12-10: set_multicycle_path 2 -hold  -to $iq_samp_cnt_regs
# ==== end v29 signoff-only block ====

# ==== v30 (2026-08-27) -- SIGNOFF-ONLY, present in this file, absent in the P&R SDC ====
# packet_ctrl_fsm B6 per-sample down-counters acq_cnt/wpend_cnt/pkt_cnt
# ($pcfsm_timeout_regs, defined above at v21). Post-v28/v29 this cone is the SS
# worst-path cluster (job 5121: `_63606_/dcr_valid` -> ... -> `u_pcfsm.pkt_cnt[10]`
# and ~130 sibling bits across pkt_cnt/wpend_cnt/acq_cnt, WNS -15.51 ns),
# reported single-cycle. Two write arcs land here; the v21/v24 -through blocks
# cover the quasi-static operands of the LOAD arc but NOT these two:
#
#  (A) LOAD, sample_count operand (ST_ACQ_SETUP, packet_ctrl_fsm.v:223-225):
#      cnt <= clamp(span + 1 - elapsed_c - iq_tick),
#      elapsed_c = sample_count[19:0] - lat_timing_ref[19:0] (v:114).
#      span/M_val/lat_timing_ref are already MCP=3 (pcfsm_quasi_static /
#      pcfsm_mval / pcfsm_latched_timing_ref). The ST_ACQ_SETUP dwell
#      (setup_cnt 0->3, capture at 3; v:205-227) was added specifically to give
#      this cone 3 settled edges (Open Risks #43), and the `- iq_tick` term
#      (v:115-117) corrects a tick landing in the dwell -- so MCP=3 on the whole
#      load arc, sample_count included, matches the RTL's own design intent.
#
#  (B) DECREMENT recurrence (ST_PREAMBLE_ACQ/ST_W_PENDING/ST_PAYLOAD_ACTIVE,
#      v:166-170): `if (iq_tick) cnt <= cnt - 1`. Fires only on iq_tick ==
#      dcr_valid, proven a 1-clock pulse with >=64-cycle spacing
#      (test_mcp_iq_samp_cnt_settle.py::test_dcr_valid_single_cycle, SGE job
#      5120) -> ~63 idle IQ_CLK cycles between launches, same idle-bound class
#      as paced_dsp / iq_samp_cnt. No adjacent launch edge -> the 2-hold
#      reference edge carries identical data.
#
# The v25_b6 header left both at MCP=1 only because no -through matched them and
# there was then no proof iq_tick is sparse; job 5120 supplies that proof.
# The only writes to these regs are the load, the decrement, and the async
# reset (v:135-137) -> a bare `-to` is honest (v18 bshift_regs / v28/v29
# precedent). SIGNOFF-ONLY for the same reason as v28/v29: the P&R netlist
# stays the job-5105 build with these paths conservatively single-cycle.
# TRIM-TT 2026-12-10: set_multicycle_path 3 -setup -to $pcfsm_timeout_regs
# TRIM-TT 2026-12-10: set_multicycle_path 2 -hold  -to $pcfsm_timeout_regs
# ==== end v30 signoff-only block ====

# v21: rb_sc_hits_req -> timing_ref (inside u_sc, but the destination net
# survives synthesis under its top-level name -- see bug note above -- so
# match both forms). sc_hits_req only feeds the small (<=4x M) offset
# subtracted from eval_sample_mark; eval_sample_mark's own path into
# timing_ref is NOT in this -through list and stays honestly single-cycle.
set timing_ref_reg [get_cells -of_objects \
    [get_nets -hierarchical {timing_ref[*]}] \
    -filter {ref_name =~ *dff*}]
set timing_ref_hits_srcs [get_nets -hierarchical {rb_sc_hits_req*}]
set_multicycle_path 3 -setup -through $timing_ref_hits_srcs -to $timing_ref_reg
set_multicycle_path 2 -hold  -through $timing_ref_hits_srcs -to $timing_ref_reg

# v23: rb_sf_cfg/rb_sample_shift/rb_bw_sel -> timing_ref (see v23 header at
# top of file). Same $timing_ref_reg endpoint as the v21 rb_sc_hits_req fix
# immediately above -- this is the OTHER operand of sc_detector.v:449's
# `sc_off = n_hits_p1 << (sf + sample_shift)` shift, missed by v21/v22.
set timing_ref_cfg_srcs [get_nets -hierarchical {rb_sf_cfg* rb_sample_shift* rb_bw_sel*}]
set_multicycle_path 3 -setup -through $timing_ref_cfg_srcs -to $timing_ref_reg
set_multicycle_path 2 -hold  -through $timing_ref_cfg_srcs -to $timing_ref_reg
#
# v20 = v19 with the packet_ctrl_fsm MCP scope CORRECTED (same class of bug as
#   the v15 barrel-shift no-op below). (SUPERSEDED BY v21 ABOVE -- header kept
#   for the v19 bug history; the active set_multicycle_path commands for this
#   cone now live in the v21 block above.)
#   BUG in v19: scoped via `-through [get_nets -hierarchical {... u_pcfsm.*}]`.
#   u_pcfsm.acq_timeout_q[*]/wpend_timeout_q[*] DO exist as named nets post-
#   synthesis (verified: 855/173 occurrences in the post-CTS netlist), so the
#   wildcard was not literally empty — but the actual violating combinational
#   cone (the tacc_window_syms-driven barrel-shift + 32-bit adder computing
#   acq_timeout_next/wpend_timeout_next) is entirely anonymized to flat _NNNNN_
#   net names by synthesis; only the FF Q-side net keeps the hierarchical name,
#   and that net is never `-through` the arriving setup path. Result: WNS
#   -23.0809475842601 in job 3183, byte-identical to the unfixed job 3182 —
#   a silent no-op, confirmed (no STA-0361/STA-0472, no compile warnings; the
#   pattern just matched the wrong nets).
#   FIX: scope by the REGISTERED ENDPOINTS (acq_timeout_q/wpend_timeout_q,
#   which do survive synthesis) via `-to` the dff cells, exactly like the v18
#   psram_buf_ctrl fix below. Same quasi-static justification as u_tacc/rb_sf_cfg:
#   the source (rb_tacc_window_syms, reg_bank 0x27) is firmware-writable and
#   changes at host rate; timing_ref updates once per sc_lock event, not every
#   cycle. Relaxing the derived timeout compute to 3 cycles does not risk
#   latching a half-settled value because the FSM only reads acq_timeout_q/
#   wpend_timeout_q well after the sc_lock edge that seeds timing_ref.
#   CORRECTION (v21, Open Risk #39): that last sentence was wrong for the
#   timing_ref operand specifically -- the FSM reads/re-derives from
#   timing_ref on the very next cycle (see v21 header above), so a blanket
#   `-to` here was dishonest. The active commands for this cone now live in
#   the v21 `-from $pcfsm_qs_srcs -to $pcfsm_timeout_regs` block above; no
#   set_multicycle_path is issued here to avoid a conflicting/duplicate
#   (and wider) constraint on the same endpoints.
#
# v19 = v18 + u_pcfsm added to the scoped-MCP=3 wildcard. (SUPERSEDED — see above)
#
# v18 = v15 with the barrel-shift MCP=2 scope CORRECTED.
#   BUG in v15: scoped via `-through [get_nets {u_psram.del_n_c[*]
#   u_psram.del_offset_c[*]}]`.  Those are COMBINATIONAL barrel-shifter outputs;
#   synthesis optimizes them away, so the nets do not survive and STA reported
#   `STA-0361 net not found` + `STA-0472 no valid objects for -through` — the
#   MCP=2 was a SILENT NO-OP (SS WNS stayed at the unrelaxed ~-16 ns).
#   FIX: the REGISTERED endpoints del_n_r[*]/del_offset_r[*] DO survive synthesis
#   (verified in the post-route netlist).  Scope the cone by its register
#   endpoints with `-to`, filtering to the dff cells driving those nets.
# --- original v15 rationale (still valid) ---
# v15 = v14 + honest MCP=2 on the registered barrel-shift cone.
#   The rb_sf_cfg → '8<<(sf+shift)' / '1<<(sf+shift)' barrel shifter (~20 gates,
#   high-fanout weak-driven sf nets, terrible slew) was the routed worst path
#   (v12 -16.4, v14 -16.25 — registering del_offset_r/del_n_r only MOVED its
#   endpoint, it is still a 1-cycle compute from rb_sf_cfg into those FFs; the
#   whole top of the v14 violator list is rb_sf_cfg[0]→del_n_r[*]/del_offset_r[*],
#   TNS -6876).
#   This path is genuinely quasi-static: sf/sample_shift are write-locked during
#   a packet and only change at host (kHz) rate in IDLE, and del_offset_r/del_n_r
#   are re-read no sooner than the next iq_valid (>=64 clocks).  psram_buf_ctrl
#   now loads del_offset_r/del_n_r ONLY when sf==sf_prev (stable), giving the
#   shifter a >=2-cycle settle window before capture — so MCP=2 is HONEST (the
#   FF cannot latch a half-settled value on the config boundary), not the
#   blanket-MCP sin.  Scope = the del_n_r/del_offset_r REGISTER ENDPOINTS (which
#   survive synthesis), via `-to` the dff cells driving those nets.
set bshift_regs [get_cells -of_objects \
    [get_nets -hierarchical {u_psram.del_n_r[*] u_psram.del_offset_r[*]}] \
    -filter {ref_name =~ *dff*}]
# TRIM-TT 2026-12-10: set_multicycle_path 2 -setup -to $bshift_regs
# TRIM-TT 2026-12-10: set_multicycle_path 1 -hold  -to $bshift_regs
#
# SCOPED honest multicycle — v10 (adds paced u_comb).
#
# v8 BUG: scoped via `get_cells -hierarchical {*u_dec*}`.  Yosys flattens the
#   register CELLS to anonymous names (_62705_), so that pattern matched NOTHING
#   and the MCP=3 was a no-op → the whole design ran at honest single-cycle and
#   the decimator HB2 MAC surfaced at SS WNS -39.97 ns (job 2156).
#
# v9 FIX: hierarchy survives on NET names (e.g. `u_dec.hb2_stream[1]`), so scope
#   with `-through [get_nets ...]`.  v9 left u_comb at single-cycle and it
#   violated (its state machine has an 8x8 multiply + subtract in one state, ~50
#   ns at SS) — a real path the blanket v6 MCP=3 was masking.
#
# v10: u_comb is now PACED too (mrc_combiner.v: states 1..10 hold MAC_WAIT+1 = 3
#   clocks; 1 + 10x3 = 31 of the 64-clock window — idle-bound, fits).  So MCP=3
#   is honest for all four DSP blocks and u_comb.* is added to the scope.  Every
#   path OUTSIDE these (reg bank, SPI, IRQ, JTAG) still meets single-cycle.

create_clock -name IQ_CLK -period 31.25 [get_ports IQ_CLK]
set_clock_uncertainty 0.5 [get_clocks IQ_CLK]

# Host SPI is a separate 2 MHz Mode-0 clock domain.  SPI_MOSI is synchronous
# to SPI_SCK, never IQ_CLK; SPI_SCK and IQ_CLK communicate only through the
# explicit toggle/mailbox CDC in spi_slave.v.
create_clock -name SPI_SCK -period 500.0 [get_ports SPI_SCK]
set_clock_groups -asynchronous -group [get_clocks IQ_CLK] -group [get_clocks SPI_SCK]

# Zero board-delay baseline: this checks the ASIC's SPI-clocked logic but is
# NOT pad-interface signoff.  Replace these with the selected RPi's launch/
# sample requirements and measured PCB flight-time before tapeout.
set_input_delay -max 0.0 -clock SPI_SCK [get_ports SPI_MOSI]
set_input_delay -min 0.0 -clock SPI_SCK [get_ports SPI_MOSI]
set_output_delay -max 0.0 -clock SPI_SCK [get_ports SPI_MISO_OUT]
set_output_delay -min 0.0 -clock SPI_SCK [get_ports SPI_MISO_OUT]

# --- PSRAM QPI source-synchronous output timing (Open Risk #69) --------------
# SIGNOFF-ONLY divergence #2 (v29).  trouper_top gates a copy of IQ_CLK onto
# PSRAM_SCK_OUT and relaunches CE#/SIO on the FALLING core-clock edge at the
# pad boundary (Open Risk #69 pad-boundary relaunch), so a real APS6404L
# samples the bus on the SCK rising edge with ~half a core period of setup.
# The plain P&R SDC still
# constrains these pads to IQ_CLK (generic core-output rule) -- migrating this
# generated clock into the P&R SDC needs its own routed run to rule out a
# clock-tree / DRT-0073 perturbation on the SCK path, so it is checked here
# only.
create_generated_clock -name PSRAM_SCK -source [get_ports IQ_CLK] \
    -divide_by 1 [get_ports PSRAM_SCK_OUT]
# SIO data and CE# have DIFFERENT setup/hold at the PSRAM (datasheet p.23):
#   SIO : setup 2.0 ns / hold 2.0 ns   -> -max 2.0  / -min -2.0
#   CE# : setup 2.5 ns / hold 3.0 ns   -> -max 2.5  / -min -3.0
# All are zero-PCB-flight / zero pad-delay baselines -- these ports are still
# on the core side of the A40 pad interface, so add pad + measured trace delay
# before tapeout.
set psram_sio_out_ports [get_ports {PSRAM_SIO_0_OUT PSRAM_SIO_1_OUT \
                                    PSRAM_SIO_2_OUT PSRAM_SIO_3_OUT}]
set_output_delay -max 2.0  -clock PSRAM_SCK $psram_sio_out_ports
set_output_delay -min -2.0 -clock PSRAM_SCK $psram_sio_out_ports
set_output_delay -max 2.5  -clock PSRAM_SCK [get_ports PSRAM_CE_N_OUT]
set_output_delay -min -3.0 -clock PSRAM_SCK [get_ports PSRAM_CE_N_OUT]
# Read data: the APS6404L launches read data 2.0-5.5 ns after the FALLING SCK
# edge; trouper_top's psram_sio_in_q captures it on the core FALLING edge
# (the edge SCK falls on), i.e. one full cycle after launch for setup, and the
# -min 2.0 is the same-edge hold race (Open Risks #79).  Reference to
# -clock_fall.  6 dummy cycles precede the first data nibble.
# Zero pad/PCB baseline -- add flight time before tapeout.
set psram_in_ports [get_ports {PSRAM_SIO_0_IN PSRAM_SIO_1_IN \
                               PSRAM_SIO_2_IN PSRAM_SIO_3_IN}]
set_input_delay -clock_fall -max 5.5 -clock PSRAM_SCK $psram_in_ports
set_input_delay -clock_fall -min 2.0 -clock PSRAM_SCK $psram_in_ports

# IQ vectors are reassembled inside trouper_top; the physical top-level ports
# are scalar per antenna.  Constrain the actual pad ports, not the internal
# IQ_DATA_I/Q vector nets (which get_ports cannot see).
#
# Open Risk #70: the SX1257 presents its 1-bit I/Q streams valid around the
# FALLING edge of the shared clock, so trouper_top samples these pads on
# `negedge IQ_CLK` (mid data-eye) and retimes onto `posedge IQ_CLK` before the
# datapath consumes them.  This constraint is the pad -> negedge-FF half-period
# input path: data launches on the SX1257's rising IQ_CLK edge, -max 6.0 is a
# baseline covering SX1257 clock-to-data + PCB flight (replace with the
# datasheet tCK-to-data and measured flight time before tapeout), and it is
# checked against the falling capture edge ~15.6 ns later.
set iq_input_ports [get_ports {IQ_DATA_I_0 IQ_DATA_I_1 IQ_DATA_I_2 IQ_DATA_I_3 \
                               IQ_DATA_Q_0 IQ_DATA_Q_1 IQ_DATA_Q_2 IQ_DATA_Q_3}]
set_input_delay  -max 6.0 -clock IQ_CLK $iq_input_ports
set_input_delay  -min 0.0 -clock IQ_CLK $iq_input_ports
# SPI_MISO_OUT is constrained to SPI_SCK above, so it must be excluded here.
# OpenSTA has no remove_from_collection (Synopsys-only; it errors out with
# "invalid command name" and kills pre-PNR STA -- probed on the chipathon26
# image, job 5211).  OpenSTA collections are plain Tcl lists and get_full_name
# works on a port, so filter by name instead.
# PSRAM_SCK_OUT (a generated-clock source) and the PSRAM CE#/SIO outputs are
# constrained to PSRAM_SCK above (Open Risk #69) -- also excluded here.
set psram_sync_outs {PSRAM_SCK_OUT PSRAM_CE_N_OUT PSRAM_SIO_0_OUT \
                     PSRAM_SIO_1_OUT PSRAM_SIO_2_OUT PSRAM_SIO_3_OUT}
set core_output_ports {}
foreach p [all_outputs] {
    if {[get_full_name $p] ne "SPI_MISO_OUT"
        && [lsearch -exact $psram_sync_outs [get_full_name $p]] < 0} {
        lappend core_output_ports $p
    }
}
set_output_delay -max 2.0 -clock IQ_CLK $core_output_ports
set_output_delay -min 0.0 -clock IQ_CLK $core_output_ports

set_false_path -from [get_ports RESETB]
set_false_path -from [get_ports HOST_CS]

# ARRAY_ACQ_N_IN: asynchronous open-drain array-sync wire, 2-FF synchronised in
# u_array_acq_sync (acq_meta -> acq_sync). No timing relationship to IQ_CLK.
set_false_path -from [get_ports ARRAY_ACQ_N_IN]

# --- Scoped multicycle: ONLY the four paced DSP blocks get 3 cycles ----------
# Net names retain hierarchy ('.' separator) after flatten; cell names do not.
# packet_ctrl_fsm (u_pcfsm) is scoped separately above via -from/-to registered
# endpoints (v21 fix) — it does not belong in this -through wildcard because
# its violating cone doesn't survive synthesis as a named net (see v21 header).
# Same reason u_tacc.acc_start/acc_end and u_sc's timing_ref write arc get
# their own -from/-to blocks above instead of relying on this wildcard.
#
# v32 (2026-09-04): the blanket `u_dec.*` member of this wildcard is NOT honest
# for the whole submodule -- it also swept up the CIC integrator recurrence
# (sd_decimator_poly.v:286-289):
#   int_i1[ch]<=int_i1[ch]+/-1; int_i2[ch]<=int_i2[ch]+int_i1[ch]; int_i3[ch]<=...
#   int_q1/q2/q3 mirror the I path.
# Unlike the HB1/HB2 MAC states (gated by hb1_busy/hb2_busy/hb1_wait/hb2_wait,
# genuinely held for 3 clocks -- the v9/v10 "honest for all four DSP blocks"
# claim above) these six accumulators update UNCONDITIONALLY every clk_32m
# edge with no busy/wait gate, so the real launch->capture separation on that
# arc is ONE cycle. Handing it a 3-cycle setup budget under the same wildcard
# that legitimately paces the HB MACs can mask a real single-cycle SS
# violation on the integrator recurrence itself. test_mcp_decimator_settle.py
# (mcp_audit_manifest.json "paced_dsp" proof, SGE job 4083) exercises the HB
# MAC settle behaviour, not this recurrence, so it was never actually proven
# honest for these six nets.
#
# Fix: exclude int_i1/i2/i3/q1/q2/q3 from the u_dec.* member so they stay at
# the default single-cycle budget, matching what they actually are. OpenSTA
# has no remove_from_collection (see the core_output_ports filter above), so
# subtract by name the same way. u_sc.*/u_tacc.*/u_comb.* are unaffected --
# sc_detector's TDM/eval engines (tdm_wait==TDM_WAIT gate, sc_detector.v:402-
# 481) and mrc_combiner's MAC_WAIT states are genuinely held every cycle they
# touch, so no equivalent always-running recurrence was found there. This was
# narrowed again in v33 below: `u_tacc.*` also contains the Open Risk #68
# window-epoch control tags, which are not multiply/accumulate state and must
# not inherit a three-cycle budget merely because they sit in this module.
set paced_nets_raw [get_nets -hierarchical {u_dec.* u_sc.* u_tacc.* u_comb.*}]
set dec_integrator_pats {u_dec.int_i1* u_dec.int_i2* u_dec.int_i3* \
                         u_dec.int_q1* u_dec.int_q2* u_dec.int_q3*}
set tacc_epoch_pats {u_tacc.win_epoch* u_tacc.tdm_epoch* u_tacc.acc_epoch*}
set paced_nets {}
foreach n $paced_nets_raw {
    set full [get_full_name $n]
    set is_integrator 0
    foreach pat $dec_integrator_pats {
        if {[string match $pat $full]} { set is_integrator 1; break }
    }
    set is_epoch_control 0
    foreach pat $tacc_epoch_pats {
        if {[string match $pat $full]} { set is_epoch_control 1; break }
    }
    if {!$is_integrator && !$is_epoch_control} { lappend paced_nets $n }
}

set_multicycle_path 3 -setup -through $paced_nets
set_multicycle_path 2 -hold  -through $paced_nets

# --- 16 MHz clock-enable domain: reg_bank write decode (MCP=2) ----------------
# reg_bank is gated by ce_16m (updates every other cycle) and the bus (rb_we/
# rb_addr/rb_wdata) is CE-latched in the same phase, so the write-decode path is
# a GENUINE 2-cycle path (62.5 ns) — honest MCP=2, not optimistic.  reg_we is 2
# cycles wide so reg_bank writes exactly once per CE edge.  Scope = paths through
# the CE-latched bus nets (precisely the write decode into u_rb; does NOT touch
# u_rb's quasi-static config outputs, which stay single-cycle).
set rb_write_bus [get_nets {rb_we rb_addr[*] rb_wdata[*]}]
# TRIM-TT 2026-12-10: set_multicycle_path 2 -setup -through $rb_write_bus
# TRIM-TT 2026-12-10: set_multicycle_path 1 -hold  -through $rb_write_bus

# MCP audit contract.  mcp_audit.tcl sources this SDC and reads these named
# collections; do not make a new set_multicycle_path without adding its group
# to mcp_audit_manifest.json and this table.
# v34 (2026-12-10): table cut to the six groups kept for TT signoff. Removed
# groups are listed in mcp_audit_manifest.json "removed_groups" (rows cannot be
# commented out here: "#" is not a comment inside a braced Tcl list).
set mcp_audit_groups {
    {pcfsm_quasi_static       3 2 pcfsm_qs_srcs        pcfsm_timeout_regs}
    {training_operand         3 2 tacc_opnd_srcs       tacc_opnd_regs}
    {tacc_accumulate          3 2 {}                   tacc_acc_regs}
    {timing_ref_hits          3 2 timing_ref_hits_srcs timing_ref_reg}
    {timing_ref_config        3 2 timing_ref_cfg_srcs  timing_ref_reg}
    {paced_dsp                3 2 paced_nets           {}}
}

# SPI master, IRQ controller, JTAG TAP stay at MCP=1.

# --- PSRAM debug readback: quasi-static, false_path -----------------------------
# u_psram.dbg_* is the host PSRAM debug-dump path (regs 0x72-0x76): reads happen
# at SPI speed (kHz) and are HARD-GATED to idle only (dbg_busy blocks them while
# packet_active=1, during pad handover, and before init).  Never a real-time
# path, so it has no business being a 31.25 ns single-cycle constraint.  This
# does NOT touch u_psram.state/sub — the LIVE QSPI engine, which stays MCP=1.
set dbg_nets [get_nets -hierarchical {u_psram.dbg_addr_cur[*] u_psram.dbg_buf[*] \
              u_psram.dbg_idx[*] u_psram.dbg_fetch_busy u_psram.dbg_mode u_psram.dbg_pend}]
set_false_path -through $dbg_nets

# ==== v31 (2026-09-04) -- SIGNOFF-ONLY: two-pin digital debug-probe pads =========
# u_dbg (debug_probe_mux) is feed-forward observability ONLY: it drives DBG0_OUT
# and -- while DBG_CTRL1.EN=1 -- the shared IRQ_OUT/DBG1 pad, from taps that are
# already registered upstream, selected by the quasi-static rb_dbg_ctrl0/1 config
# bytes (0x04 / 0x06).  Nothing on-chip reads either pad and the off-chip
# consumer is a logic analyser, so no path depends on them meeting the 31.25 ns
# IQ_CLK budget the generic core-output rule (core_output_ports, above) pins them
# to.  Post-DRV the SS worst path in the ENTIRE design is
#   rb_remod_backoff_shift[1] -> u_dbg group-110 combiner tap -> IRQ_OUT_OUT
#   (-14.44 ns, job 5527, main@78b4a33),
# with a -6.31 ns sibling into DBG0_OUT -- both debug-only.  See
# planning/drv-margin-sweep-2026-09-03.md (2026-09-04 re-verification section).
#
# DBG0_OUT is a dedicated debug pad -- false-path it wholesale.
set_false_path -to [get_ports DBG0_OUT]
#
# IRQ_OUT_OUT also carries the functional rb_irq_out_sticky level interrupt, so
# scope the exception to the DEBUG side only and anchor it at the port: the
# sticky arc (rb_irq_out_sticky -> IRQ_OUT_OUT, no debug net on it) stays timed.
# rb_irq_out_sticky / dbg1_en_w / sc_tdm_busy_dbg do NOT survive synthesis as
# named nets (job 5527 netlist), so the surviving quasi-static handles
# rb_dbg_ctrl1* (the DBG1 pad selector) and rb_remod_backoff_shift* (the config
# operand on the current worst debug arc) are used instead -- same "scope by
# what survives" discipline as v21 / v28.  A path through rb_remod_backoff_shift*
# that does NOT end at IRQ_OUT_OUT (e.g. the real comb_y >>> shift into sd_remod)
# is untouched by the -to anchor.
#
# 2026-09-04 update: BRINGUP_SRC (Open Risk #59) merged in and sits at the
# re-modulator input, upstream of u_dbg's group-110 comb_i/comb_q tap -- so
# its config registers now also reach the shared pad through the debug mux.
# Confirmed the new worst path (job 5539, post-merge P&R): rb_bringup_ctrl[0]
# -> u_dbg -> IRQ_OUT_OUT, -12.24 ns. rb_bringup_ctrl*/rb_bringup_ampl* added
# to the same -through list, same justification (quasi-static reg_bank config,
# survives synthesis) and same -to IRQ_OUT_OUT anchor, so the real
# rb_bringup_* -> sd_remod input arc stays timed.
#
# 2026-09-04, second pass: rb_rx_hold gates BRINGUP_SRC's own enable
# (bringup_en_q = BRINGUP_CTRL[0] && RX_HOLD && !PACKET_ACTIVE), so it also
# reaches the debug mux the same way. Recurred as the worst IRQ_OUT_OUT path
# on two different netlists (job 5541 canonical, -10.96 ns; job 5547 with
# SYNTH_STRATEGY DELAY 2, -13.02 ns -- the actual design-wide SS worst path
# there). Same quasi-static reg_bank justification and -to anchor as the
# other three; RX_HOLD's real functional uses elsewhere (SC hold, W-commit
# gating, etc.) are untouched since the anchor only silences paths that also
# end at IRQ_OUT_OUT.
#
# 2026-09-04, third pass -- SUPERSEDED the scoped -through list above with a
# wholesale false-path. Job 5550 (DELAY 2 + the rb_rx_hold-extended scope)
# immediately surfaced a SIXTH distinct debug-mux source as the new worst
# IRQ_OUT_OUT path: psram_buf_active (-11.34 ns) -- a group-101 PSRAM tap,
# not even reg_bank config-register class like the other five. u_dbg fans in
# ~30 signals across 8 groups (raw RX, decimated IQ, SC, packet/weights,
# PSRAM, combiner, IRQ status, bringup) with no register between the final
# mux and the pad, so enumerating sources one at a time is provably unbounded
# -- confirmed by finding a new one on 3 different netlists in one session
# (rb_dbg_ctrl1/rb_remod_backoff_shift -> rb_bringup_ctrl/rb_bringup_ampl ->
# rb_rx_hold -> psram_buf_active). The scoped list above is KEPT for the
# mechanism history but is no longer the active constraint.
#
# Falling back to the wholesale path is the correct call on its own merits,
# not just as a way to stop the chase: IRQ_OUT_OUT is a STICKY LEVEL signal
# (irq_out sticky bit, cleared by an explicit host write, trouper_top.v/
# reg_bank.v) read by the host's interrupt controller or polled over SPI --
# there is no synchronous IQ_CLK capture on the other end of this pad, so the
# 31.25 ns core-output budget was never a real requirement for the functional
# side either, only an artifact of the generic core_output_ports rule.
set_false_path -to [get_ports IRQ_OUT_OUT]
# ==== end v31 signoff-only block ================================================
