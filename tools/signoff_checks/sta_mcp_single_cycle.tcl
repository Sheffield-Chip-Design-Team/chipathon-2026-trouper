# Paths that are single-cycle in the RTL but sit under the blanket
#   set_multicycle_path 3 -setup -through $paced_nets      (signoff SDC, "paced_dsp")
# Run twice: with the signoff SDC as-is, and with SDC=<copy with those two
# set_multicycle_path lines removed> (run.sh builds that copy). The second run shows the
# real slack. Arc A is the worst: the decimator's third CIC integrator changes every clock
# and feeds three chained subtracts into the half-band delay line in ONE clock; its net is
# also named u_dec.gen_cic_comb[*].u_cic_*.int3[*], which the u_dec.int_i3*/int_q3*
# exclusion in the SDC does not match.
source [file dirname [file normalize [info script]]]/sta_common.tcl
rpt A_dec_int3_to_any                 [drv {u_dec.gen_cic_comb*int3*}] ""
rpt B_sc_serial_mul_state_to_any      [concat [drv {u_sc.u_eval_mul.a_sh*}] [drv {u_sc.u_eval_mul.b_sh*}] [drv {u_sc.u_eval_mul.cnt*}] [drv {u_sc.u_eval_mul.running*}]] ""
rpt C_sc_eval_prod_to_any             [drv {u_sc.eval_prod*}] ""
rpt D_sc_sample_count_to_timing_ref   [drv {u_sc.sample_count*}] [drv {timing_ref[*]}]
rpt E_tacc_arm_to_trigger_regs        [concat [drv {u_tacc.acc_start*}] [drv {u_tacc.acc_len*}]] [concat [drv {u_tacc.last_samp*}] [drv {u_tacc.tdm_active*}] [drv {n_acc*}] [drv {u_tacc.raw_i0_s*}] [drv {u_tacc.tdm_pair*}]]
rpt F_dec_hb_wait_to_any              [concat [drv {u_dec.hb1_wait*}] [drv {u_dec.hb2_wait*}]] ""
rpt G_tacc_sample_count_to_blind_arm  [drv {u_tacc.sample_count*}] [concat [drv {Zdiag*}] [drv {u_tacc.blk_next*}] [drv {training_done}]]
rpt H_sc_del_r_to_any                 [concat [drv {u_sc.del_i0_r*}] [drv {u_sc.del_q0_r*}]] ""
exit
