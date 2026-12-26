// APS6404L as seen through the pads and the board, for tb_win.v. Timing in ps, datasheet rev 2.3 table 10.
// It hears only the chip's delayed pins and answers with its own delays; nothing is taken from the recording.
// Pad delays are the PDK's for the pads used (SCK on bi_24t, CE# and SIO on bi_t at full drive, 20 pF).
`timescale 1ps/1ps
module mem_live (input wire start, cold, input wire [31:0] late, input wire sck_c, ce_c, input wire [3:0] out_c, oe_c,
                 output reg [3:0] in_c);
    integer ckr, ckf, dr, df, pi, board, taclk, tkoh;
    initial begin
        if (!$value$plusargs("CKR=%d", ckr)) ckr = 3450;      // chip SCK to pad, rising and falling
        if (!$value$plusargs("CKF=%d", ckf)) ckf = 3530;
        if (!$value$plusargs("DR=%d", dr)) dr = 3650;         // chip CE#, SIO to pad
        if (!$value$plusargs("DF=%d", df)) df = 3770;
        if (!$value$plusargs("PI=%d", pi)) pi = 1660;         // pad to chip
        if (!$value$plusargs("BOARD=%d", board)) board = 500; // one way, the same for every line
        if (!$value$plusargs("TACLK=%d", taclk)) taclk = 5500;
        tkoh = 1500;
    end
    reg       sck, ce, live, drv, qpi, rsten, isrst, ready, rd, wr;
    reg [3:0] out, oe, pad;
    reg [3:0] mem [0:16777215];
    reg [23:0] na;
    reg [22:0] addr;
    reg [7:0]  cmd;
    integer   n, k, viol, nrd, nwr, m_sp, m_hd, m_csp, m_chd, m_cph, m_ch, m_cl;
    time      t_rise, t_ce, t_sio, t_off, t_cerise, t_up, t_down;
    initial begin
        sck = 0; ce = 1; live = 0; drv = 0; pad = 5; in_c = 5; qpi = 1; ready = 1; rsten = 0; rd = 0; wr = 0; n = 0;
    end
    // out to the device
    always @(posedge sck_c) sck <= #(ckr + board) 1'b1;
    always @(negedge sck_c) sck <= #(ckf + board) 1'b0;
    always @(posedge ce_c) ce <= #(dr + board) 1'b1;
    always @(negedge ce_c) ce <= #(df + board) 1'b0;
    genvar g;
    generate for (g = 0; g < 4; g = g + 1) begin : l
        always @(posedge out_c[g]) out[g] <= #(dr + board) 1'b1;
        always @(negedge out_c[g]) out[g] <= #(df + board) 1'b0;
        always @(oe_c[g]) oe[g] <= #(dr + board) oe_c[g];
    end endgenerate
    // and back
    always @(pad) in_c <= #(board + pi) pad;

    task v; input [8*24:1] what; input integer x; begin
        viol = viol + 1;
        if (viol <= 5) $display("MEMVIOL %0s %0d ps at %0t", what, x, $time);
    end endtask
    always @(posedge start) begin
        out = out_c; oe = oe_c; ce = ce_c; sck = sck_c;
        live = cold; qpi = !cold; ready = !cold; rsten = 0; drv = 0; rd = 0; wr = 0; n = 0; pad = 5; in_c = 5;
        viol = 0; nrd = 0; nwr = 0; m_sp = 99999; m_hd = 99999; m_csp = 99999; m_chd = 99999; m_cph = 99999; m_ch = 99999; m_cl = 99999;
        isrst = 0; t_rise = 0; t_ce = 0; t_sio = 0; t_off = 0; t_cerise = 0; t_up = 0; t_down = 0;
    end
    // the narrowest clock pulse while selected: tCH and tCL are at least 0.45 of the shortest period (11.9 ns)
    always @(posedge sck) if (start) begin
        if (!ce && t_down > t_ce) begin
            if ($time - t_down < m_cl) m_cl = $time - t_down;
            if ($time - t_down < 5355) v("tCL", $time - t_down);
        end
        t_up = $time;
    end
    always @(negedge sck) if (start) begin
        if (!ce && t_up != 0) begin
            if ($time - t_up < m_ch) m_ch = $time - t_up;
            if ($time - t_up < 5355) v("tCH", $time - t_up);
        end
        t_down = $time;
    end
    wire [3:0] bus = out & oe;
    always @(out or oe) if (start && live) begin
        if (!ce && !drv && n > 0) begin
            if ($time - t_rise < m_hd) m_hd = $time - t_rise;
            if ($time - t_rise < 2000) v("tHD", $time - t_rise);
        end
        if (oe != 0 && (drv || (t_off != 0 && $time - t_off < 5500))) v("contention", $time - t_off);
        t_sio = $time;
    end
    always @(negedge ce) if (start) begin
        live = 1; n = 0; rd = 0; wr = 0; cmd = 0; addr = 0; t_ce = $time;
        if (sck) v("CE# falls, SCK high", 0);
        if (t_cerise != 0) begin
            if ($time - t_cerise < m_cph) m_cph = $time - t_cerise;
            if ($time - t_cerise < 18000) v("tCPH", $time - t_cerise);
            if (isrst && $time - t_cerise < 50000) v("tRST", $time - t_cerise);
        end
    end
    always @(posedge sck) if (start && live && !ce) begin
        if (n == 0) begin
            if ($time - t_ce < m_csp) m_csp = $time - t_ce;
            if ($time - t_ce < 2500) v("tCSP", $time - t_ce);
        end
        if (oe != 0) begin
            if ($time - t_sio < m_sp) m_sp = $time - t_sio;
            if ($time - t_sio < 2000) v("tSP", $time - t_sio);
        end
        if (!qpi) begin if (n < 8) cmd = {cmd[6:0], bus[0]}; end
        else begin
            if (n < 2) cmd = {cmd[3:0], bus};
            else if (n < 8) addr = {addr[18:0], bus};
            if (n == 1) begin
                wr = cmd == 8'h02; rd = cmd == 8'hEB;
                if (!wr && !rd && cmd != 8'hF5 && cmd != 8'h66 && cmd != 8'h99) v("bad command", cmd);
            end
            if (n < 8 && oe != 4'hF) v("SIO not driven", n);
            if (n == 7) na = {addr, 1'b0};
            if (wr && n >= 8) begin if (ready) mem[na] = bus; na = na + 1; end
        end
        if (n > 0 && $time - t_rise < 12000) v("SCK period", $time - t_rise);   // 84 MHz
        n = n + 1; t_rise = $time;
    end
    // 2 command, 6 address and 6 wait clocks, then a nibble after every falling edge
    always @(negedge sck) if (start && live && !ce && qpi && rd && n >= 14) begin
        if (!drv && oe != 0) v("contention, SIO still driven", oe);
        drv = 1;
        pad <= #(tkoh + late) ~mem[na];
        pad <= #(taclk + late) mem[na];
        na = na + 1;
    end
    always @(posedge ce) if (start && live) begin
        if (sck) v("CE# rises, SCK high", 0);
        if ($time - t_rise < m_chd) m_chd = $time - t_rise;
        if ($time - t_rise < 3000) v("tCHD", $time - t_rise);
        if ($time - t_ce > 4000000) v("tCEM", $time - t_ce);
        if (!qpi && n == 8) begin
            if (cmd == 8'h66) rsten = 1;
            else begin
                if (cmd == 8'h99 && rsten) ready = 1;
                if (cmd == 8'h35) qpi = 1;
                rsten = 0;
            end
        end else if (qpi && n == 2) begin
            if (cmd == 8'hF5 || (cmd == 8'h99 && rsten)) qpi = 0;
            rsten = cmd == 8'h66;
        end else if (qpi) begin if (rd) nrd = nrd + 1; if (wr) nwr = nwr + 1; end
        if (drv) begin t_off = $time; pad <= #(tkoh) 4'h5; end
        isrst = cmd == 8'h99 && (n == 8 || n == 2);
        drv = 0; t_cerise = $time;
    end
endmodule
