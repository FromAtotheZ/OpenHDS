/* The wave file (Save > File > Wave: 1:/waveN.csv) while strips draw the screen. Device only.
 *
 * The stock export FUN_08023CD4(unused, ch) clears all 38400 bytes of the framebuffer and builds
 * the text of 600 samples at a time in it (up to 11401 bytes) before it goes to the file. With
 * strips on, only the first 9600 bytes are a buffer; what lies behind them is memory of the patch
 * (strips.h). So its one call (FUN_080242C4, 0x0802433E; the stock Save menu and our Save list both
 * come through there) goes to csv_hook instead:
 *   - strips off: the stock routine, called with the same arguments, untouched;
 *   - strips on: csv_stream below, which writes the same file byte for byte and never has more
 *     than 5701 bytes of text in the buffer (300 lines of at most 19 characters, and a NUL; with the
 *     four decimals of a later stock image, FW_CSV_DECIMALS of fw_port.h, 21 characters and 6301 bytes).
 * csv_stream reads the FPGA exactly as the stock routine does (FUN_0803FE94(ch, index, <= 600) per
 * piece of 600 samples: two discarded FIFO reads, then the samples into scratch buffer 1), formats
 * with the stock sprintf and the same arithmetic: the float product per sample inline (as the stock
 * code has it), every double operation through the stock firmware's own helper routines, so
 * nothing of libgcc is linked. Proof: tools-side, by emulation - experiments/ram/strips/phase2
 * (README, "The stock users of the framebuffer"): file, FIFO read sequence and the whole drive
 * equal to the stock routine's in six cases.
 *
 * Built like analyze.c (-mfloat-abi=softfp: FPU instructions, integer calling convention). The
 * stock firmware is hard-float: its routines called here take and return only integers, pointers
 * and (the helpers, which follow the base ABI) doubles in r0-r3; the one that takes a double in d0
 * has a veneer. They may change s0-s15, which this code does not rely on across a call, and keep
 * s16-s31, as this code does for its caller.
 */
#include <stdint.h>
#include "fw_api.h"
#include "strips.h"

#define csv_stock    FW_FN(0x08023CD4, int (*)(int, int))
#define csv_progress FW_FN(0x08033B40, void (*)(int, int))            /* the FPGA's progress bar: (1, percent), (0, 0) = off */
#define csv_name     FW_FN(0x0803B264, const char *(*)(void))         /* "wave1".. for the index byte 0x200002F6 */
#define csv_sprintf  FW_FN(0x08024A94, int (*)(char *, const char *, ...))
#define csv_create   FW_FN(0x0803E4B0, int (*)(const char *))         /* f_open(the stock FIL, path, CREATE_ALWAYS | WRITE) */
#define csv_write    FW_FN(0x080473F8, int (*)(const void *, unsigned, unsigned *))   /* f_write, then f_sync */
#define csv_close    FW_FN(0x0802FCEC, void (*)(void))
#define csv_meas     FW_FN(0x08039674, void (*)(int, int, char *))    /* measurement k of channel ch as text */
#define csv_piece    FW_FN(0x0803FE94, void (*)(int, int, unsigned))  /* 2 discarded reads, n samples to scratch buffer 1 */
#define d_mul        FW_FN(0x0800D01C, double (*)(double, double))
#define d_div        FW_FN(0x0800D100, double (*)(double, double))
#define i2d          FW_FN(0x0800D20A, double (*)(int))
#define f2d          FW_FN(0x0800D36A, double (*)(float))
#define d2f          FW_FN(0x0800D3F0, float (*)(double))
#define DBL(x)       ((double)x##f)                                   /* (the build makes plain constants single precision) */

#define CSV_LABELS   ((const char *const *)FWA(0x08048268))                /* 9 header labels, 2 voltage names, 2 current names */
#define CSV_CH_NAMES ((const char *const *)FWA(0x08047568))
#define CSV_PROBE_X  ((const char *const *)FWA(0x08047EA0))
#define CSV_RATES    ((const float *)FWA(0x08047B50))
#define CSV_LINES    300u                                             /* lines formatted per write */

/* FUN_0803B694(value in d0, ch in r0): a voltage as text in a static buffer. From integer-ABI code:
 * the double arrives in r0:r1, ch in r2 (vmov d0, r0, r1 = EC41 0B10). */
__attribute__((naked, noinline)) static const char *csv_volt(double value, int ch)
{
    __asm__(".inst.w 0xEC410B10\n"
            "mov r0, r2\n"
            "ldr r3, =" FWA_TEXT(0x0803B695) "\n"
            "bx r3\n"
            ".ltorg");
    (void)value;
    (void)ch;
}

static char *csv_put(char *p, const char *s)
{
    while (*s)
        *p++ = *s++;
    *p = 0;
    return p;
}

static char *csv_row(char *p, int k, const char *value)
{
    p = csv_put(p, CSV_LABELS[k]);
    p = csv_put(p, ",");
    p = csv_put(p, value);
    return csv_put(p, "\r\n");
}

static int csv_stream(int ch)
{
    char *fb = (char *)fw_get_buffer(0), *p = fb;
    const int8_t *smp = (const int8_t *)fw_get_buffer(1);
    const volatile uint8_t *r = (const volatile uint8_t *)(FWA(0x20001C70) + 0x30 * ch);
    double vdiv = *(const volatile double *)(const void *)(r + 0x18);
    int32_t pos = *(const volatile int32_t *)(const void *)(r + 4);
    uint32_t depth = FW_DEPTH_TABLE[FW_DEPTH_IDX], left = depth, idx = 0;
    unsigned wrote;
    float k;
    char tmp[52];

    csv_progress(1, 1);
    csv_sprintf(tmp, "1:/%s.csv", csv_name());
    if (csv_create(tmp))
        return -1;
    p = csv_row(p, 0, CSV_CH_NAMES[ch]);
    csv_meas(ch, 0, tmp);
    p = csv_row(p, 1, tmp);
    csv_meas(ch, 1, tmp);
    p = csv_row(p, 2, tmp);
    csv_meas(ch, 5, tmp);
    p = csv_row(p, 3, tmp);
    csv_meas(ch, 6, tmp);
    p = csv_row(p, 4, tmp);
    p = csv_row(p, 5, csv_volt(d_div(d_mul(i2d(*(const volatile int32_t *)(FWA(0x200001D0) + 4 * ch)), vdiv), DBL(25.0)), (int8_t)ch));
    if (r[0x29]) {
        csv_sprintf(tmp, "%.6fV/A", f2d(*(const volatile float *)(const void *)(r + 0x14)));
        p = csv_row(p, 6, tmp);
    } else {
        p = csv_row(p, 6, CSV_PROBE_X[r[0x10]]);
    }
    p = csv_row(p, 7, csv_volt(d_div(vdiv, DBL(25.0)), (int8_t)ch));
    csv_sprintf(tmp, "%." FW_CSV_DECIMALS "f", f2d(d2f(d_div(DBL(1.0), f2d(CSV_RATES[FW_RATE_IDX])))));
    p = csv_put(p, CSV_LABELS[8]);
    p = csv_put(p, ",");
    p = csv_put(p, tmp);
    p = csv_put(p, "uS\r\n\r\nindex,");
    p = csv_put(p, CSV_LABELS[(r[0x29] ? 11 : 9) + ch]);
    p = csv_put(p, "\r\n");
    for (unsigned n = (unsigned)(p - fb), at = 0; n; n -= wrote, at += wrote)
        if (csv_write(fb + at, n, &wrote))
            goto fail;
    csv_progress(1, 10);
    k = d2f(d_div(vdiv, DBL(25.0)));
    while (left) {
        unsigned cnt = left < 600 ? left : 600, i = 0;
        csv_piece(ch, (int)idx, cnt);
        while (i < cnt) {
            p = fb;
            for (unsigned j = 0; j < CSV_LINES && i < cnt; j++, i++) {
                float v = (float)(smp[i] - pos) * k;
                p += csv_sprintf(p, "%d,%." FW_CSV_DECIMALS "f", (int)(idx + i), f2d(v));
                p = csv_put(p, "\r\n");
            }
            for (unsigned n = (unsigned)(p - fb), at = 0; n; n -= wrote, at += wrote)
                if (csv_write(fb + at, n, &wrote))
                    goto fail;
            csv_progress(1, (int)(10 + (idx + i) * 90 / depth));
        }
        idx += cnt;
        left -= cnt;
    }
    csv_close();
    return 1;
fail:
    csv_close();
    return -1;
}

/* In place of `bl FUN_08023CD4` at 0x0802433E (r0: unused by the stock routine, r1: the channel). */
int csv_hook(int unused, int ch)
{
    if (!strip_on())
        return csv_stock(unused, ch);
    return csv_stream(ch);
}
