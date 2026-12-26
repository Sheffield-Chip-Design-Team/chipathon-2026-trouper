/* C version of eigen_weights() in pi_packet_host.py (Python takes ~0.45 ms on a
 * Pi 3B, too slow for the SF7 commit deadline). Keep the two in step.
 *   raw: registers 0x40-0x6F (6 complex s24 pairs, then 4 u24 diagonals)
 *   w:   registers 0x30-0x3F (4 x big-endian int16 re, im)
 * Returns 0 for an empty or saturated matrix. */
#include <complex.h>
#include <math.h>
#include <stdint.h>

static int32_t u24(const uint8_t *p) { return p[0] << 16 | p[1] << 8 | p[2]; }

/* 7 steps of power iteration from column `best` */
static void iterate(double complex a[4][4], double complex *v, int best)
{
    double complex n[4];
    int i, j;

    for (i = 0; i < 4; i++) v[i] = a[i][best];
    for (j = 0; j < 7; j++) {
        for (i = 0; i < 4; i++)
            n[i] = a[i][0]*v[0] + a[i][1]*v[1] + a[i][2]*v[2] + a[i][3]*v[3];
        for (i = 0; i < 4; i++) v[i] = n[i];
    }
}

int eig4_weights(const uint8_t *raw, uint8_t *w)
{
    static const int pair[6][2] = {{0,1},{0,2},{0,3},{1,2},{1,3},{2,3}};
    double complex a[4][4], v[4];
    double sig[4], sum = 0, lam = 0, size = 0, misfit = 0, error = 0;
    int32_t diag[4], lo, hi = 0;
    int i, k, l, m, best = 0;

    for (k = 0; k < 6; k++) {
        int32_t part[2];
        for (i = 0; i < 2; i++) {
            part[i] = u24(raw + 6*k + 3*i);
            if (part[i] == 0x7FFFFF || part[i] == 0x800000) return 0;   /* corrupted read */
            if (part[i] & 0x800000) part[i] -= 0x1000000;
        }
        a[pair[k][0]][pair[k][1]] = part[0] + part[1] * I;
        a[pair[k][1]][pair[k][0]] = part[0] - part[1] * I;
    }
    for (k = 0; k < 4; k++) {
        diag[k] = u24(raw + 36 + 3*k);
        if (diag[k] >= 0x7FFFFF) return 0;   /* a cross term may have clamped */
        if (diag[k] > hi) hi = diag[k];
        sum += diag[k];
    }
    if (!hi) return 0;
    lo = hi;
    for (k = 0; k < 4; k++) if (diag[k] < lo) lo = diag[k];
    /* Each antenna's signal energy, from the cross terms alone: they carry no noise power. See eigen_weights(). */
    for (k = 0; k < 4; k++) {
        double num = 0, den = sum * sum * 1e-6, prior = den;
        for (l = 0; l < 4; l++)
            for (m = l + 1; m < 4; m++) {
                if (l == k || m == k) continue;
                num += creal(a[k][l] * a[l][m] * a[m][k]);
                den += creal(a[l][m] * a[m][l]) + (double)diag[l] * diag[m] / 256;
                prior += (double)diag[l] * diag[m] / 256;
            }
        sig[k] = fmin(fmax((num + prior * (diag[k] - lo)) / den, 0), diag[k]);
        if (sig[k] > sig[best]) best = k;
    }
    for (k = 0; k < 4; k++) a[k][k] = sig[k];
    iterate(a, v, best);                         /* start on the strongest antenna's column */
    /* do the cross terms fit one transmitter? See eigen_weights() */
    for (k = 0; k < 4; k++) {
        size += creal(v[k] * conj(v[k]));
        for (l = 0; l < 4; l++) lam += creal(conj(v[k]) * a[k][l] * v[l]);
    }
    lam = size > 0 ? lam / (size * size) : 0;
    for (k = 0; k < 4; k++)
        for (l = k + 1; l < 4; l++) {
            double complex r = a[k][l] - lam * v[k] * conj(v[l]);
            misfit += creal(r * conj(r));
            error += (double)diag[k] * diag[l] - fmin(lam * creal(v[k] * conj(v[k])), diag[k])
                                               * fmin(lam * creal(v[l] * conj(v[l])), diag[l]);
        }
    if (misfit > error / 320 + sum * sum * 4e-9) {
        for (best = k = 0; k < 4; k++) {
            a[k][k] = diag[k] - lo;
            if (diag[k] > diag[best]) best = k;
        }
        iterate(a, v, best);                     /* plain eigenvector */
    } else
        for (k = 0; k < 4; k++) v[k] /= fmax(diag[k] - sig[k], sum / 64);   /* weight by 1/noise */
    /* same scaling as pi_blind_host._to_w */
    double peak = 1e-30, norm = 1e-30;
    for (k = 0; k < 4; k++) {
        double re = fabs(creal(v[k])), im = fabs(cimag(v[k]));
        if (re > peak) peak = re;
        if (im > peak) peak = im;
        norm += re + im;
    }
    double gain = fmin(32767 / peak, 246 * 256 / norm);
    for (k = 0; k < 4; k++) {
        long part[2] = { lrint(creal(v[k]) * gain), lrint(-cimag(v[k]) * gain) };
        for (i = 0; i < 2; i++) {
            w[4*k + 2*i] = (part[i] >> 8) & 0xFF;
            w[4*k + 2*i + 1] = part[i] & 0xFF;
        }
    }
    return 1;
}
