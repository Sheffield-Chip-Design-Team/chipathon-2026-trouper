// All operand pairs of serial_mul13 on the RTL: mul13_all <part> <parts>. Built by run.sh with Verilator.
#include "Vserial_mul13.h"
#include "verilated.h"
#include <cstdio>
#include <cstdlib>
int main(int, char **v) {
    int part = atoi(v[1]), parts = atoi(v[2]); long n = 0, bad = 0;
    Vserial_mul13 d; auto clk = [&] { d.clk = 1; d.eval(); d.clk = 0; d.eval(); };
    d.rst_n = 1; d.eval(); d.rst_n = 0; d.start = 0; clk(); d.rst_n = 1;
    for (int a = -4096 + part; a < 4096; a += parts) for (int b = -4096; b < 4096; b++, n++) {
        d.a = a & 0x1fff; d.b = b & 0x1fff; d.start = 1; clk(); d.start = 0; d.a = 0x155; d.b = 0xaaa;
        int t = 0; while (!d.done && t < 40) { clk(); t++; }
        if (t != 13 || ((int)(d.p << 6) >> 6) != a * b) bad++;
    }
    printf("%ld products, %ld wrong\n", n, bad); return bad != 0;
}
