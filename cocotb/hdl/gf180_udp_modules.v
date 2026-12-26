// The four sequential tables of the GF180MCU cell library (primitives.v) as plain modules, for simulators without
// sequential UDPs. Same names and ports; the notifier (timing checks only) is ignored. Used with the PDK's own cell
// file, which is unchanged. C sets Q to 0 and P sets Q to 1: the cells feed inverted data.
module gf180mcu_fd_sc_mcu7t5v0__udp_n_iq_ff (output reg Q, input C, P, CK, D, N);
    always @(posedge CK or posedge C or posedge P)
        if (P) Q <= 1'b1; else if (C) Q <= 1'b0; else Q <= D;
endmodule
module gf180mcu_fd_sc_mcu7t5v0__udp_hn_iq_ff (output reg Q, input C, P, CK, D, N);
    always @(posedge CK or posedge C or posedge P)
        if (P) Q <= 1'b1; else if (C) Q <= 1'b0; else Q <= D;
endmodule
module gf180mcu_fd_sc_mcu7t5v0__udp_n_iq_latch (output reg Q, input C, P, CK, D, N);
    always @* if (P) Q = 1'b1; else if (C) Q = 1'b0; else if (CK) Q = D;
endmodule
module gf180mcu_fd_sc_mcu7t5v0__udp_hn_iq_latch (output reg Q, input C, P, CK, D, N);
    always @* if (P) Q = 1'b1; else if (C) Q = 1'b0; else if (CK) Q = D;
endmodule
