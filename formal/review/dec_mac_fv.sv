// The decimator's two filters and its CIC rounding, against their formulas in 32-bit arithmetic.
module dec_mac_fv (input wire signed [7:0] a0, a1, a2, a3, a4, a5, a6, a7, c, input wire signed [13:0] i3, z1, z2, z3);
    wire signed [7:0] r1, r2, r3; wire signed [13:0] c1, c2;
    function signed [7:0] clip; input signed [31:0] v; clip = v > 127 ? 8'sd127 : v < -128 ? -8'sd128 : v[7:0]; endfunction
    sd_decimator_poly_hb1_mac u1 (a0, a1, a2, a3, a4, a5, c, r1);
    sd_decimator_poly_hb2_mac u2 (a0, a1, a2, a3, a4, a5, a6, a7, c, r2);
    sd_decimator_poly_cic_comb u3 (i3, z1, z2, z3, c1, c2, r3);
    wire signed [31:0] s1 = 19*(a0 + a5) - 73*(a1 + a4) + 312*(a2 + a3) + 512*c;
    wire signed [31:0] s2 = -27*(a0 + a7) + 45*(a1 + a6) - 96*(a2 + a5) + 321*(a3 + a4) + 512*c;
    wire signed [13:0] d = i3 - z1 - z2 - z3; wire signed [31:0] dw = d;
    always @(*) begin
        x_hb1: assert (r1 == clip((s1 + 512) >>> 10));
        x_hb2: assert (r2 == clip((s2 + 512) >>> 10));
        if (dw <= 8175) x_cic: assert (r3 == clip((dw + 16) >>> 5));       // the CIC's own range is +-4096
    end
endmodule
