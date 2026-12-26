// Routed netlist with SDF delays against the zero-delay recording, one short window after another.
// Every window: stop the clock, load the recorded flip-flops, then run at speed with the recorded inputs, 3 ns (+OFF=<ps>)
// after the clock edge that starts their half-cycle. All 18 functional pins are compared before every rising edge, and
// all flip-flops at the end, so a wrong value that has not reached a pin yet still counts.
// Longer windows are compared at every recorded state (2048 clocks) on the way too.
// +WIN=<list of window files>, +SDF=<file> on Icarus; optional +HALF=<ps> for a slower clock. +RAND=<seed>: a window
// that starts in reset gets random values in the flip-flops that have no reset; the pins must stay as recorded.
`timescale 1ps/1ps
`include "flop_n.vh"
module tb_win;
    reg         clk = 0;
    reg  [16:0] in = 17'h08000;
    wire [18:0] out;
    integer     half = 15625, off = 3000;
    // memory: the recorded answers, or with +LIVE a memory that reacts to the chip's delayed pins (mem_live.v). In a
    // window that starts inside a transfer it takes over at the next one.
    reg         use_live, start = 0, cold = 0;
    reg  [31:0] late = 0;
    wire [3:0]  sio_live;
    wire [3:0]  sio = use_live && u_mem.live ? sio_live : in[11:8];
    initial use_live = $test$plusargs("LIVE");
    mem_live u_mem (.start(start), .cold(cold), .late(late), .sck_c(out[9]), .ce_c(out[10]), .out_c(out[7:4]),
                    .oe_c(out[3:0]), .in_c(sio_live));
    trouper_top u_dut (.IQ_CLK(clk), .RESETB(in[16]), .HOST_CS(in[15]), .SPI_SCK(in[14]), .SPI_MOSI(in[13]),
        .ARRAY_ACQ_N_IN(in[12]),
        .PSRAM_SIO_3_IN(sio[3]), .PSRAM_SIO_2_IN(sio[2]), .PSRAM_SIO_1_IN(sio[1]), .PSRAM_SIO_0_IN(sio[0]),
        .IQ_DATA_I_3(in[7]), .IQ_DATA_I_2(in[6]), .IQ_DATA_I_1(in[5]), .IQ_DATA_I_0(in[4]),
        .IQ_DATA_Q_3(in[3]), .IQ_DATA_Q_2(in[2]), .IQ_DATA_Q_1(in[1]), .IQ_DATA_Q_0(in[0]),
        .DBG0_IN(1'b0), .IRQ_OUT_IN(1'b0), .PSRAM_CE_N_IN(1'b0), .PSRAM_SCK_IN(1'b0), .REMOD_A_I_IN(1'b0),
        .REMOD_A_Q_IN(1'b0), .SPI_MISO_IN(1'b0),
        .REMOD_A_I_OUT(out[18]), .REMOD_A_Q_OUT(out[17]), .SPI_MISO_OUT(out[16]), .IRQ_OUT_OUT(out[15]),
        .ARRAY_ACQ_N_OUT(out[14]), .ARRAY_ACQ_N_OE(out[13]), .DBG0_OUT(out[12]), .DBG0_OE(out[11]),
        .PSRAM_CE_N_OUT(out[10]), .PSRAM_SCK_OUT(out[9]),
        .PSRAM_SIO_3_OUT(out[7]), .PSRAM_SIO_2_OUT(out[6]), .PSRAM_SIO_1_OUT(out[5]), .PSRAM_SIO_0_OUT(out[4]),
        .PSRAM_SIO_3_OE(out[3]), .PSRAM_SIO_2_OE(out[2]), .PSRAM_SIO_1_OE(out[1]), .PSRAM_SIO_0_OE(out[0]));
    assign out[8] = 1'b0;

    reg  [`NFLOP-1:0] s, q, st0, st1;
`include "flop_norst.vh"
    task read; begin
`include "flop_read.vh"
    end endtask
    task load; begin
`include "flop_load.vh"
    end endtask

    reg  [12:0] sck = 0, sck0;
    always @(posedge out[9]) sck = sck + 1;

    reg  [2047:0] list, name;
    // level pins that a host or another chip may take an edge from: more than one change in a clock is a glitch
    integer glitches, moves [0:2];
    always @(out[15]) moves[0] = moves[0] + 1;               // IRQ_OUT
    always @(out[13]) moves[1] = moves[1] + 1;               // ARRAY_ACQ_N_OE
    always @(out[12]) moves[2] = moves[2] + 1;               // DBG0

    integer nsnap, hasend, seed, randomise;
    task states; input [31:0] at; begin                      // all flip-flops against the recorded state st1
        read;
        for (k = 0; k < `NFLOP; k = k + 1)
            if (q[k] !== st1[k] && !(use_live && `BUSFLOP(k)) && !(randomise && cold && norst[k] && q[k] === s[k])) begin
                badq = badq + 1;
                if (badq <= 5) $display("FLOP %0d got %b want %b after %0d clocks", k, q[k], st1[k], at);
            end
    end endtask
    integer fl, fw, r, k, i, n, bad, badq, badload, first, last, tick;
    reg  [31:0] lo, hi, o, want0;
    reg  [18:0] diff;
    reg  [3:0]  bus0, bus1;
    initial begin
        if (!$value$plusargs("WIN=%s", list)) begin $display("no +WIN"); $finish; end
        if (!$value$plusargs("HALF=%d", half)) half = 15625;
        if (!$value$plusargs("OFF=%d", off)) off = 3000;
        randomise = $value$plusargs("RAND=%d", seed);
`ifdef __ICARUS__                                             // CVC takes +sdf_annotate <file>+tb_win.u_dut instead
        if ($value$plusargs("SDF=%s", name)) $sdf_annotate(name, u_dut);
`endif
        fl = $fopen(list, "r");
        while ($fscanf(fl, "%s", name) == 1) begin
            fw = $fopen(name, "r");
            r = $fscanf(fw, "%d %h", n, st0);
            r = $fscanf(fw, "%d %d %d %d %d", late, cold, k, nsnap, hasend);  // read latency trim, memory just powered up, preload, states
            late = late * 2 * half;
            for (i = 0; i < k; i = i + 1) begin r = $fscanf(fw, "%h %h", lo, hi); u_mem.mem[lo[23:0]] = hi[3:0]; end
            r = $fscanf(fw, "%h %h %h", lo, hi, o);
            want0 = o;
            in = lo[16:0];
            s = st0;
            if (randomise && cold) for (k = 0; k < `NFLOP; k = k + 1) if (norst[k]) s[k] = $random(seed);
            #300000 load; #300000 load; #300000;              // twice: the first may still be under an old reset
            badload = 0; read; start = 1;
            for (k = 0; k < `NFLOP; k = k + 1) if (q[k] !== s[k]) badload = badload + 1;
            sck0 = sck;
            glitches = 0; bad = 0; badq = 0; first = -1; last = -1; diff = 0;
            $display("WINDOW %0s load_errors=%0d", name, badload);
            for (i = 0; i < n; i = i + 1) begin
                moves[0] = 0; moves[1] = 0; moves[2] = 0;
                clk = 1; #(off) in = hi[16:0]; #(half - off);
                clk = 0;
                bus0 = sio;
                r = $fscanf(fw, "%h %h %h", lo, hi, o);
                #(off) in = lo[16:0]; #(half - off - 3000) bus1 = sio; #2000;
                if (out !== o[18:0] || sck - sck0 !== {o[31:19] - want0[31:19]}) begin
                    bad = bad + 1; diff = diff | (out ^ o[18:0]);
                    if (first < 0) first = i; last = i;
                    if (bad <= 50) $display("DIFF %0d got %h want %h inputs %h", i, out, o[18:0], in);
                end
                for (k = 0; k < 3; k = k + 1) if (i > 0 && moves[k] > 1) begin
                    glitches = glitches + 1;
                    if (glitches <= 5) $display("GLITCH pin %0d changes %0d times in clock %0d", k, moves[k], i);
                end
                if ((i + 1) % 2048 == 0 && (i + 1) / 2048 <= nsnap || i == n - 1 && hasend) begin
                    r = $fscanf(fw, "%h", st1);
                    if (r != 1 || ^st1 === 1'bx) begin $display("BAD WINDOW FILE %0s", name); $finish; end
                    states(i + 1);
                end
                if (i == n - 1) read;
                // between transfers the live memory leaves another value on the bus than the recording did, so the four
                // registers that sample it are held against the bus itself, unless it was just changing
                if (i == n - 1 && use_live && bus0 === bus1 && `BUSQ !== bus1) begin
                    badq = badq + 1; $display("BUS registers %b, bus %b", `BUSQ, bus1);
                end
                #1000;
            end
            $fclose(fw);
            if (use_live) $display("MEMORY %0s reads=%0d writes=%0d violations=%0d tSP=%0d tHD=%0d tCSP=%0d tCHD=%0d tCPH=%0d tCH=%0d tCL=%0d",
                name, u_mem.nrd, u_mem.nwr, u_mem.viol, u_mem.m_sp, u_mem.m_hd, u_mem.m_csp, u_mem.m_chd, u_mem.m_cph, u_mem.m_ch, u_mem.m_cl);
            start = 0;
            $display("RESULT %0s clocks=%0d pins_wrong=%0d first=%0d last=%0d pins=%h flops_wrong=%0d load_errors=%0d states=%0d glitches=%0d", name, n, bad,
                     first, last, diff, badq, badload, nsnap + hasend, glitches);
            $fflush;
        end
        $display("ALLDONE");
        $finish;
    end
endmodule
