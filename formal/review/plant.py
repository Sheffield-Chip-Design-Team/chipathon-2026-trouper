#!/usr/bin/env python3
"""Planted bugs for the arithmetic proofs: plant.py [name ...]. Each bug goes into a copy of src/ and its proof must fail.
Nothing in src/ is changed. Four at a time; about three minutes in all. Same tools as run.sh."""
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMB, DC, SC = "combiner/mrc_combiner.v", "frontend/dc_removal.v", "frontend/sc_detector.v"
TA, DE, RE = "combiner/training_acc.v", "decimator/sd_decimator_poly.v", "remod/sd_remod_multiplierless.v"
BUGS = {   # name: (proof, file, old, new)
    "comb_conj": ("combiner", COMB, "prod_i_r <= a_r - mul_i_next;\n                prod_q_r <= c_r + mul_q_next;\n                state <= 4'd9;",
                  "prod_i_r <= a_r + mul_i_next;\n                prod_q_r <= c_r + mul_q_next;\n                state <= 4'd9;"),
    "comb_swap": ("combiner", COMB, "w_r <= W_im2; xi_r <= xr_q[2]; xq_r <= xr_i[2];", "w_r <= W_im2; xi_r <= xr_i[2]; xq_r <= xr_q[2];"),
    "comb_weight": ("combiner", COMB, "w_r <= W_re3;", "w_r <= W_re2;"),
    "comb_sat": ("combiner", COMB, "(shifted_q_f < -19'sd128) ? -9'sd128", "(shifted_q_f < -19'sd128) ? 9'sd127"),
    "comb_shift": ("combiner", COMB, "4'd8 - {1'b0, post_gain_shift}", "4'd7 - {1'b0, post_gain_shift}"),
    "comb_bypass": ("combiner", COMB, "2'd1: begin bypass_i_r<=x_i1;", "2'd1: begin bypass_i_r<=x_i0;"),
    "comb_clear": ("combiner", COMB, "acc_i <= 19'sd0; acc_q <= 19'sd0;\n                w_r", "acc_i <= 19'sd0;\n                w_r"),
    "dc_round": ("dc_chan", DC, "dc_est = dc_est_acc[12:5]", "dc_est = dc_est_acc[12:5] + 8'sd1"),
    "dc_sat": ("dc_chan", DC, "(diff < -9'sd128) ? -8'sd128 : diff[7:0]", "diff[7:0]"),
    "dc_sign": ("dc_chan", DC, "{{4{diff[8]}}, diff}", "{4'd0, diff}"),
    "dc_wire": ("dc_wire", DC, "assign sample_q[2] = sample_q2;", "assign sample_q[2] = sample_q3;"),
    "tacc_conj": ("tacc_math", TA, "zq_add   = mulA_ext - mulB_ext", "zq_add   = mulB_ext - mulA_ext"),
    "tacc_pair": ("tacc_math", TA, "4'd3: begin tdm_pa = 2'd1; tdm_pb = 2'd2; end", "4'd3: begin tdm_pa = 2'd1; tdm_pb = 2'd3; end"),
    "tacc_sat": ("tacc_math", TA, "2'b10:   sadd32 = 32'sh80000000;", "2'b10:   sadd32 = 32'sh7FFFFFFF;"),
    "tacc_epoch": ("tacc_math", TA, "acc_active && active_cycle && (acc_epoch == win_epoch)", "acc_active && active_cycle"),
    "tacc_diag": ("tacc_math", TA, "wire [1:0] acc_diag_k = acc_pair[1:0] ^ 2'b10;", "wire [1:0] acc_diag_k = acc_pair[1:0];"),
    "tacc_box": ("tacc_math", TA, "else if (ss == 2'd2) opnd = v[9:2];", "else if (ss == 2'd2) opnd = v[8:1];"),
    "sc_corr": ("sc_math", SC, "4'd1:  begin tdm_a_r <= tlat_qi0; tdm_b_r <= tlat_di0; end", "4'd1:  begin tdm_a_r <= tlat_qi0; tdm_b_r <= tlat_dq0; end"),
    "sc_tref": ("sc_math", SC, "timing_ref <= eval_sample_mark - {15'd0, sc_off} + 32'd1;", "timing_ref <= eval_sample_mark - {15'd0, sc_off};"),
    "sc_hits": ("sc_math", SC, "if (hit_count == sc_hits_req) begin", "if (hit_count >= 2'd1) begin"),
    "sc_miss": ("sc_math", SC, "                end else begin\n                    hit_count <= 2'd0;", "                end else begin\n                    hit_count <= hit_count;"),
    "sc_thr": ("sc_math", SC, "eval_mul_b_sel = $signed(eval_e_acc[25:13]);", "eval_mul_b_sel = $signed(eval_e_acc[24:12]);"),
    "sc_clear": ("sc_math", SC, "                sym_cnt            <= 15'd0;\n                tdm_busy", "                tdm_busy"),
    "sc_mulstart": ("mul13", SC, "p       <= 26'sd0;\n", "\n"),
    "dec_tap": ("dec_math", DE, "h2a4=h2a_i[s2][4]; h2a5=h2a_i[s2][5];", "h2a4=h2a_i[s2][5]; h2a5=h2a_i[s2][4];"),
    "dec_snap": ("dec_math", DE, "h1a5=h1a_q[s1][5]; h1bc=h1bc_snap_q[s1];", "h1a5=h1a_q[s1][5]; h1bc=h1b_q[s1][2];"),
    "dec_swap": ("dec_math", DE, "q_sample = (c == 3) ? h1_result : hb1_hold_q[c];", "q_sample = (c == 3) ? hb1_hold_q[c] : hb1_hold_q[c];"),
    "dec_comb": ("dec_math", DE, "comb_q3_z[ch]<=cq2[ch];", "comb_q3_z[ch]<=cq1[ch];"),
    "dec_coef": ("dec_mac", DE, "20'sd321 * ($signed(a3)", "20'sd320 * ($signed(a3)"),
    "dec_round": ("dec_mac", DE, "scaled = (comb3 + 14'sd16) >>> 5", "scaled = comb3 >>> 5"),
    "remod_coef": ("remod_math", RE, "(s2_i_x3 <<< 3) + s2_i_w;", "(s2_i_x3 <<< 3);"),
    "remod_sat": ("remod_math", RE, "s3_q <= sat16(s3_q_next);", "s3_q <= s3_q_next[15:0];"),
    "remod_off": ("remod_math", RE, "                out_q <= 1'b0;\n            end else begin", "            end else begin"),
}


def run(name):
    proof, file, old, new = BUGS[name]
    with tempfile.TemporaryDirectory() as tmp:
        fix = Path(tmp) / "fix.py"
        fix.write_text(f"f='src/{file}'; s=open(f).read(); a={old!r}; assert s.count(a) == 1, s.count(a); "
                       f"open(f, 'w').write(s.replace(a, {new!r}))\n")
        env = dict(os.environ, RUN_DIR=tmp, PATCH=f"python3 {fix}", VERILATOR="true", TASK="prove")
        out = subprocess.run([HERE / "run.sh", proof], env=env, capture_output=True, text=True).stdout
        log = Path(tmp) / "formal_review/formal/review" / f"{proof}.log"
        text = log.read_text() if log.exists() else ""
        hit = sorted({line.rsplit(" ", 1)[-1] for line in text.splitlines() if "Assert failed" in line})
        ok = f"{proof}: FAIL" in out and hit and "ERROR" not in text.replace("DONE (ERROR", "")
        print(f"{'caught' if ok else 'NOT CAUGHT'} {name:12} {proof}: {', '.join(hit) or out.strip()[-160:]}", flush=True)
        return ok


with ThreadPoolExecutor(int(os.environ.get("JOBS", 4))) as pool:
    results = list(pool.map(run, sys.argv[1:] or BUGS))
print(f"{sum(results)} of {len(results)} planted bugs caught")
sys.exit(not all(results))
