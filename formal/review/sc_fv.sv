`default_nettype none
module sc_fv (input wire clk, rst_n, input wire [7:0] ci, cq, di, dq, input wire dv, input wire [3:0] sf, input wire bw, filt_en,
              input wire [15:0] thr, input wire [1:0] hits, input wire clr, force_l, sync_l);
    initial assume (!rst_n);
    (* anyconst *) reg [5:0] ph0; (* anyconst *) reg [5:0] dph;
    reg [5:0] ph; always @(posedge clk or negedge rst_n) if (!rst_n) ph <= ph0; else ph <= ph + 6'd1;
    wire iqv = rst_n && ph == 6'd0;
    reg past; initial past = 0; always @(posedge clk) past <= 1;
    always @(posedge clk) begin
        assume (sf >= 7 && sf <= 12);
        if (dv) assume (ph == dph);              // one cur/del pair per sample period at most
        if (past) assume ($stable(sf) && $stable(bw) && $stable(filt_en));
    end
    sc_detector dut (.clk(clk), .rst_n(rst_n), .iq_valid(iqv), .cur_i0(ci), .cur_q0(cq), .del_i0(di), .del_q0(dq), .delayed_valid(dv),
        .sf(sf), .sample_shift(bw ? 2'd2 : 2'd1), .filt_en(filt_en), .sc_thr(thr), .sc_hits_req(hits), .sc_clr(clr),
        .sc_lock_force(force_l), .sc_lock_sync(sync_l));
endmodule
