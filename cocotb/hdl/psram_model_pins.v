// Pin-accurate APS6404L reviewer model. Same name/ports/mem as cocotb/hdl/psram_model.v
// but driven ONLY by SCK/CE#/SIO at the pads, ns timing from datasheet Table 10.
`timescale 1ns/1ps
`default_nettype none
module psram_model #(parameter ADDR_BITS=23, parameter RD_LAUNCH_SKIP=5, parameter CE_HOLD_CYCLES=1)(
  input wire clk_32m, input wire rst_n, input wire ce_n, input wire [3:0] sio_out, input wire [3:0] sio_oe,
  output reg [3:0] sio_in, input wire sck, input wire sck_en);
  localparam NADDR=ADDR_BITS+1;
  reg [3:0] mem [0:(1<<NADDR)-1];
  real TACLK, TKOH, DIN; // ACLK selectable; DIN = extra round-trip delay
  localparam real TSP=2.0, THD=2.0, TCSP=2.5, TCHD=3.0, TCPH=18.0, THZ=5.5, TCEM=4000.0;
  // Pins the ASIC does not drive float. +SIOFLOAT=0..15 fixes the level seen there (board pulls);
  // 16 = a new random level on every rising SCK. Default 0. Matters when a chip-only reset leaves the
  // device in QPI: the start-up commands then drive SIO0 only and the device decodes all four pins.
  integer flt; reg [3:0] fv;
  initial begin if (!$value$plusargs("SIOFLOAT=%d",flt)) flt=0; fv=(flt>15)?4'h0:flt[3:0]; end
  always @(negedge sck) if (flt>15) fv=$urandom;
  wire [3:0] sio_bus = (sio_out & sio_oe) | (fv & ~sio_oe);
  reg qpi; reg rsten; reg ready; integer cold, startqpi, nnotready, nreset; reg [7:0] cmd; reg [22:0] addr; integer n; // n = rising edges seen this CE# low
  reg rd, wr, drv; reg [NADDR-1:0] na; reg [3:0] nxt;
  real t_rise, t_fall, t_cefall, t_cerise, t_sio, t_oe_off, t_drv_off;
  integer viol, nrd, nwr, ninit, ntrunc; real min_chd, min_last, max_cem, min_cph, min_csp, min_sp, min_hd, min_gap;
  real t_lastdata_cap; integer tr;
  // the pad flop captures the bus on every falling core clock while a read is driving
  initial begin
    if (!$value$plusargs("TACLK=%f",TACLK)) TACLK=5.5;
    if (!$value$plusargs("DIN=%f",DIN)) DIN=0.0;
    TKOH=1.5; rsten=0; nnotready=0; nreset=0;
    // classify/io additions (datasheet section 7 + 12): COLD=1 -> device has just powered up and has NOT
    // completed self-initialisation until a full RSTEN(66)+RST(99) pair is seen; until then data ops are refused.
    // START_QPI=1 -> device was left in QPI mode by a chip-only reset.
    if (!$value$plusargs("COLD=%d",cold)) cold=1;
    if (!$value$plusargs("START_QPI=%d",startqpi)) startqpi=0;
    ready=(cold==0); qpi=(startqpi!=0); n=0; rd=0; wr=0; drv=0; sio_in=4'h0;
    t_rise=-1000;t_fall=-1000;t_cefall=-1000;t_cerise=-1000;t_sio=-1000;t_drv_off=-1000;t_oe_off=-1000;
    viol=0;nrd=0;nwr=0;ninit=0;ntrunc=0;min_chd=1e9;min_last=1e9;max_cem=0;min_cph=1e9;min_csp=1e9;min_sp=1e9;min_hd=1e9;min_gap=1e9;
    if (!$value$plusargs("TRACE=%d",tr)) tr=0;
  end
  task v(input [8*40-1:0] s, input real x); begin viol=viol+1; if (viol<40) $display("PINVIOL %0s %f @%t",s,x,$realtime); end endtask
  always @(sio_out or sio_oe) begin
    if (rst_n===1'b1 && !ce_n && !drv) begin
      if ($realtime-t_rise < min_hd) min_hd=$realtime-t_rise;
      if ($realtime-t_rise < THD) v("tHD",$realtime-t_rise);
    end
    if (|sio_oe && drv) v("CONTENTION asic drives while psram drives",0.0);
    if (|sio_oe && ($realtime-t_drv_off < THZ)) v("CONTENTION inside tHZ",$realtime-t_drv_off);
    t_sio=$realtime;
  end
  always @(negedge ce_n) begin
    if (rst_n===1'b1) begin
      if (sck) v("CE fall with SCK high",0.0);
      if (t_cerise>0 && $realtime-t_cerise<min_cph) min_cph=$realtime-t_cerise;
      if (t_cerise>0 && $realtime-t_cerise<TCPH) v("tCPH",$realtime-t_cerise);
    end
    t_cefall=$realtime; n=0; rd=0; wr=0; cmd=0; addr=0;
  end
  always @(posedge sck) if (!ce_n) begin
    if (n==0) begin if ($realtime-t_cefall<min_csp) min_csp=$realtime-t_cefall; if ($realtime-t_cefall<TCSP) v("tCSP",$realtime-t_cefall); end
    if (|sio_oe) begin if ($realtime-t_sio<min_sp) min_sp=$realtime-t_sio; if ($realtime-t_sio<TSP) v("tSP",$realtime-t_sio); end
    if (!qpi) begin if (n<8) cmd={cmd[6:0],sio_bus[0]}; end
    else begin
      if (n<2) cmd={cmd[3:0],sio_bus};
      else if (n<8) addr={addr[18:0],sio_bus};
      if (n==1) begin wr=(cmd==8'h02); rd=(cmd==8'hEB); if (cmd!=8'h02&&cmd!=8'hEB&&cmd!=8'hF5&&cmd!=8'h66&&cmd!=8'h99) v("bad QPI cmd",cmd); end
      if (n<8 && sio_oe!=4'hF) v("OE off in cmd/addr",n);
      if (n==7) na={addr[ADDR_BITS-1:0],1'b0};
      if (wr && n>=8) begin if (ready) mem[na]=sio_bus; na=na+1; if (sio_oe!=4'hF) v("OE off in wdata",n); end
    end
    n=n+1; t_rise=$realtime;
  end
  // data: 2 cmd + 6 addr + 6 wait = 14 rising edges, first nibble after falling edge of the 14th
  always @(negedge sck) if (!ce_n) begin
    t_fall=$realtime;
    if (qpi && rd && n>=14) begin
      drv=1; nxt=ready ? mem[na] : 4'hx; if (!ready) nxt=4'h6; na=na+1;
      sio_in <= #(TKOH+DIN) ~nxt;     // old data invalid after tKOH: garbage
      sio_in <= #(TACLK+DIN) nxt;
    end
  end
  always @(posedge ce_n) begin
    if (rst_n===1'b1 && t_cefall>0) begin
      if (sck) v("CE rise with SCK high",0.0);
      if ($realtime-t_rise<min_chd) min_chd=$realtime-t_rise;
      if ($realtime-t_rise<TCHD) v("tCHD",$realtime-t_rise);
      if ($realtime-t_cefall>max_cem) max_cem=$realtime-t_cefall;
      if ($realtime-t_cefall>TCEM) v("tCEM",$realtime-t_cefall);
      if (tr) $display("CE# rise @%t cmd=%h addr=%h n=%0d low=%f tCHD=%f",$realtime,cmd,addr,n,$realtime-t_cefall,$realtime-t_rise);
      if (qpi && n==2 && cmd==8'hF5) begin qpi=0; ninit=ninit+1; rsten=0; end
      else if (qpi && n==2 && cmd==8'h66) begin rsten=1; ninit=ninit+1; end
      else if (qpi && n==2 && cmd==8'h99) begin ninit=ninit+1; if (rsten) begin qpi=0; ready=1; nreset=nreset+1; end rsten=0; end
      else if (!qpi && n==8) begin
        ninit=ninit+1;
        if (cmd==8'h66) rsten=1; else begin if (cmd==8'h99 && rsten) begin qpi=0; ready=1; nreset=nreset+1; end if (cmd==8'h35) qpi=1; rsten=0; end
      end else if (qpi) begin
        if (rd) nrd=nrd+1; if (wr) nwr=nwr+1; if ((rd||wr) && !ready) nnotready=nnotready+1; rsten=0;
        if ((wr && n!=24) || (rd && n<18) || n<8) begin ntrunc=ntrunc+1; if (ntrunc<20) $display("TRUNC burst cmd=%h n=%0d @%t",cmd,n,$realtime); end
      end
    end
    if (drv) begin t_drv_off=$realtime; sio_in <= #(TKOH) 4'h5; end
    drv=0; t_cerise=$realtime;
  end
  final $display("PINSUM ready=%0d nreset=%0d notready_ops=%0d viol=%0d nrd=%0d nwr=%0d init=%0d trunc=%0d qpi=%0d min_tCHD=%.2f max_tCEM=%.1f min_tCPH=%.2f min_tCSP=%.2f min_tSP=%.2f min_tHD=%.2f",
     ready,nreset,nnotready,viol,nrd,nwr,ninit,ntrunc,qpi,min_chd,max_cem,min_cph,min_csp,min_sp,min_hd);
endmodule
`default_nettype wire
