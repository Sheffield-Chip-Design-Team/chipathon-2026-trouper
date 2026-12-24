/* C version of eigen_weights() in pi_packet_host.py (Python takes ~0.35 ms on a
 * Pi 3B, too slow for the SF7 commit deadline). Keep the two in step.
 *   raw: registers 0x40-0x6F (6 complex s24 pairs, then 4 u24 diagonals)
 *   w:   registers 0x30-0x3F (4 x big-endian int16 re, im)
 * Returns 0 for an empty or saturated matrix. */
#include <complex.h>
#include <math.h>
#include <stdint.h>

static int32_t u24(const uint8_t *p) { return p[0] << 16 | p[1] << 8 | p[2]; }

int eig4_weights(const uint8_t *raw, uint8_t *w)
{
    static const int pair[6][2] = {{0,1},{0,2},{0,3},{1,2},{1,3},{2,3}};
    double complex a[4][4], v[4], n[4];
    int32_t diag[4], lo, hi = 0;
    int i, j, k, best = 0;

    for (k = 0; k < 6; k++) {
        int32_t part[2];
        for (i = 0; i < 2; i++) {
            part[i] = u24(raw + 6*k + 3*i);
            if (part[i] == 0x7FFFFF || part[i] == 0x800000) return 0;
            if (part[i] & 0x800000) part[i] -= 0x1000000;
        }
        a[pair[k][0]][pair[k][1]] = part[0] + part[1] * I;
        a[pair[k][1]][pair[k][0]] = part[0] - part[1] * I;
    }
    for (k = 0; k < 4; k++) {
        diag[k] = u24(raw + 36 + 3*k);
        if (diag[k] == 0xFFFFFF) return 0;
        if (diag[k] > hi) { hi = diag[k]; best = k; }
    }
    if (!hi) return 0;
    lo = hi;
    for (k = 0; k < 4; k++) { a[k][k] = diag[k]; if (diag[k] < lo) lo = diag[k]; }
    for (k = 0; k < 4; k++) v[k] = a[k][best];   /* strongest antenna's column */
    for (k = 0; k < 4; k++) a[k][k] = diag[k] - lo;
    for (j = 0; j < 7; j++) {
        for (i = 0; i < 4; i++)
            n[i] = a[i][0]*v[0] + a[i][1]*v[1] + a[i][2]*v[2] + a[i][3]*v[3];
        for (i = 0; i < 4; i++) v[i] = n[i];
    }
    /* same scaling as pi_blind_host._to_w */
    double m = 1e-30, norm = 1e-30;
    for (k = 0; k < 4; k++) {
        double re = fabs(creal(v[k])), im = fabs(cimag(v[k]));
        if (re > m) m = re;
        if (im > m) m = im;
        norm += re + im;
    }
    double gain = fmin(32767 / m, 246 * 256 / norm);
    for (k = 0; k < 4; k++) {
        long part[2] = { lrint(creal(v[k]) * gain), lrint(-cimag(v[k]) * gain) };
        for (i = 0; i < 2; i++) {
            w[4*k + 2*i] = (part[i] >> 8) & 0xFF;
            w[4*k + 2*i + 1] = part[i] & 0xFF;
        }
    }
    return 1;
}
