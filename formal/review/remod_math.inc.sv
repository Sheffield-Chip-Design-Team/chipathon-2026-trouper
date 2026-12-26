    // Loop filter v = 256e + 334 s1 + 89 s2 + 10 s3 without overflow, integrators saturate, output is the sign of v.
    initial assume (!rst_n);
    reg f_past, f_en; initial f_past = 0;
    function signed [31:0] fclip; input signed [31:0] v, lim; fclip = v > lim-1 ? lim-1 : v < -lim ? -lim : v; endfunction
    wire signed [31:0] fei = $signed(in_i_lat) - (out_i ? 508 : -508), feq = $signed(in_q_lat) - (out_q ? 508 : -508);
    wire signed [31:0] fvi = 256*fei + 334*$signed(s1_i) + 89*$signed(s2_i) + 10*$signed(s3_i);
    wire signed [31:0] fvq = 256*feq + 334*$signed(s1_q) + 89*$signed(s2_q) + 10*$signed(s3_q);
    reg signed [31:0] n1i, n2i, n3i, n1q, n2q, n3q; reg noi, noq, f_inv; reg signed [9:0] fxi, fxq;
    always @(posedge clk_32m) begin
        f_past <= rst_n; f_en <= en;
        n1i <= fclip(s1_i + fei, 4096); n2i <= fclip(s2_i + s1_i, 8192); n3i <= fclip(s3_i + s2_i, 32768); noi <= fvi >= 0;
        n1q <= fclip(s1_q + feq, 4096); n2q <= fclip(s2_q + s1_q, 8192); n3q <= fclip(s3_q + s2_q, 32768); noq <= fvq >= 0;
        fxi <= !rst_n ? 0 : in_valid ? in_i : in_i_lat; fxq <= !rst_n ? 0 : in_valid ? in_q : in_q_lat;
        if (rst_n) r_v: assert (v_i == fvi && v_q == fvq);
        if (rst_n && f_past) begin
            r_input: assert (in_i_lat == fxi && in_q_lat == fxq);
            if (f_en) r_i: assert (s1_i == n1i && s2_i == n2i && s3_i == n3i && out_i == noi);
            if (f_en) r_q: assert (s1_q == n1q && s2_q == n2q && s3_q == n3q && out_q == noq);
            if (!f_en) r_off: assert ({s1_i, s2_i, s3_i, s1_q, s2_q, s3_q, out_i, out_q} == 0);
        end
    end
