/* The wave file (Save > File > Wave: 1:/waveN.csv). Device only.
 *
 * The stock export FUN_08023CD4(unused, ch) clears all 38400 bytes of the framebuffer and builds
 * the text of 600 samples at a time in it (up to 11401 bytes) before it goes to the file. With
 * strips on, only the first 9600 bytes are a buffer; what lies behind them is memory of the patch
 * (strips.h). So its one call (FUN_080242C4, 0x0802433E; the stock Save menu and our Save list both
 * come through there) goes to csv_hook instead, and csv_stream below writes the file with never
 * more than 5701 bytes of text in the buffer (300 lines of at most 19 characters, and a NUL; with the
 * four decimals of a later stock image, FW_CSV_DECIMALS of fw_port.h, 21 characters and 6301 bytes).
 * It formats with the stock sprintf and the same arithmetic: the float product per sample inline (as
 * the stock code has it), every double operation through the stock firmware's own helper routines,
 * so nothing of libgcc is linked. Until step 59 it also read the FPGA exactly as the stock routine
 * does, and with strips off the stock routine itself ran (proof of that equality, by emulation:
 * experiments/ram/strips/phase2, README, "The stock users of the framebuffer").
 *
 * Step 59 (2026-12-13): the stock read is wrong, and csv_stream no longer copies it. The stock
 * routine reads pieces of 600 samples through FUN_0803FE94, which throws two samples away before
 * EVERY piece and pops the one channel's FIFO register alone. Measured on the scope (analysis/
 * csv_bug: a 25 kHz sine at 1 MSa/s, the file against `:MEMory?` of the same stopped capture): the
 * file's row i is the record's sample i + 2 up to row 599, i + 4 from row 600, i + 6 from 1200 ...
 * i + 28 from row 7800 (28 samples lost in an 8K file), and its last 43 rows are no part of the
 * capture (the record's last samples never are: decode_ui.c REC_TAIL; the 28 lost samples pull that
 * end forward). Reported for stock firmware V2.5.1 on the EEVblog forum (2026-11-10) with the same
 * numbers. Now: the one request the stock caller made is read as every other reader of the patch
 * reads the record (two throwaway pairs once, then both FIFO registers popped in turn, CH1 first),
 * and the file ends CSV_TAIL samples before the memory's end: 3968 or 7968 rows, each the sample
 * that follows the row before (row 0 is sample 2 of what `:MEMory?` sends; why the request is the
 * caller's: at the read, below). With strips off too; the stock routine runs only in safe mode (Back held at power-on).
 * Proof by emulation: tools/emu/tests/csv_rows.py.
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
int csv_safe(void);                                                   /* decode_ui.c: 1 = safe mode */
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
#define CSV_TAIL     32u                                              /* the memory's last samples are no part of the capture (decode_ui.c REC_TAIL) */

#ifndef FW_OLD_GEN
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
#endif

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
    const volatile uint8_t *r = (const volatile uint8_t *)(FWA(0x20001C70) + FW_CH_STRIDE * ch);
#ifdef FW_OLD_GEN                              /* the old generation's export (o07 0x08021CD8): whole numbers, millivolts, no current */
    float k = (float)FW_CH_VDIV_I(ch) * 0.001f;   /* mV per ADC value: 40000 = 1 V/div, 25 values a division */
#else
    double vdiv = *(const volatile double *)(const void *)(r + 0x18);
    float k;
#endif
    int32_t pos = *(const volatile int32_t *)(const void *)(r + 4);
    uint32_t depth = FW_DEPTH_TABLE[FW_DEPTH_IDX & 1] - CSV_TAIL, left = depth, idx = 0;
    int8_t *smp = (int8_t *)fw_get_buffer(1);
    unsigned wrote, i2;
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
#ifdef FW_OLD_GEN
    csv_sprintf(tmp, "%.2fmV", f2d((float)((const volatile int32_t *)FWA(0x200001D0))[ch] * k));
    p = csv_row(p, 5, tmp);
    p = csv_row(p, 6, CSV_PROBE_X[r[0x10]]);
    csv_sprintf(tmp, "%.2fmV", f2d(k));
    p = csv_row(p, 7, tmp);
#else
    p = csv_row(p, 5, csv_volt(d_div(d_mul(i2d(*(const volatile int32_t *)(FWA(0x200001D0) + 4 * ch)), vdiv), DBL(25.0)), (int8_t)ch));
    if (r[0x29]) {
        csv_sprintf(tmp, "%.6fV/A", f2d(*(const volatile float *)(const void *)(r + 0x14)));
        p = csv_row(p, 6, tmp);
    } else {
        p = csv_row(p, 6, CSV_PROBE_X[r[0x10]]);
    }
    p = csv_row(p, 7, csv_volt(d_div(vdiv, DBL(25.0)), (int8_t)ch));
#endif
    csv_sprintf(tmp, "%." FW_CSV_DECIMALS "f", f2d(d2f(d_div(DBL(1.0), f2d(CSV_RATES[FW_RATE_IDX])))));
    p = csv_put(p, CSV_LABELS[8]);
    p = csv_put(p, ",");
    p = csv_put(p, tmp);
    p = csv_put(p, "uS\r\n\r\nindex,");
#ifdef FW_OLD_GEN
    p = csv_put(p, CSV_LABELS[9 + ch]);
#else
    p = csv_put(p, CSV_LABELS[(r[0x29] ? 11 : 9) + ch]);
#endif
    p = csv_put(p, "\r\n");
    for (unsigned n = (unsigned)(p - fb), at = 0; n; n -= wrote, at += wrote)
        if (csv_write(fb + at, n, &wrote))
            goto fail;
    csv_progress(1, 10);
#ifndef FW_OLD_GEN
    k = d2f(d_div(vdiv, DBL(25.0)));
#endif
    /* The caller has entered readout mode and asked for the whole memory (0x39, window, 0x3A, 0x3B). That request is
     * read to its end and thrown away, as a complete read: cut off at once (0x39 = 0 right behind its 0x3B), the next
     * request gave the record from sample 312 on and 280 stale rows at the file's end, in 4 saves of 4 on the scope
     * (build 29973865). Then the record is asked for as decode_ui.c readout_open does it, settle time included: the
     * sequence of `:MEMory?`, measured right in 1,100 reads of 1,100. Costs 0.3 s at 8K. */
    /* The caller has entered readout mode and asked for the whole memory (0x39 = 1, wait 0x4E, window (0, depth),
     * 0x3A = 1, wait 0x3B): that request is the one read here, and the mode is not touched. Leaving readout mode and
     * entering it again from here (0x39 = 0, 0x4D = 1, 0x39 = 1, 2 ms, wait 0x4E, window, request - readout_open's
     * sequence, right for `:MEMory?`, where the mode was left long before) gave the record from sample 312 on and 280
     * stale rows at the file's end in every save of two builds (29973865, 29976416: 32 of 32, the second one with the
     * caller's request read to its end first), and a clean file in every save of three others that held the same
     * register sequence beside other code (29974917, 29975863, 29977074: 16 of 16); the bus traffic of a bad and a
     * good build is the same in the emulator (analysis/csv_bug/emu_trace.py). So whether the FPGA takes a re-entry
     * that follows the exit by microseconds hangs on a few instructions of timing. The caller's own entry has no
     * such neighbour, and reading its request was right in every build: 9 saves of 9 in those three. */
    for (i2 = 0; i2 < 2; i2++) {                  /* two throwaway pairs, once */
        (void)fw_fpga_read(FW_FIFO_REG[0]);
        (void)fw_fpga_read(FW_FIFO_REG[1]);
    }
    while (left) {
        unsigned cnt = left < 600 ? left : 600, i = 0;
        for (i2 = 0; i2 < cnt; i2++) {            /* both registers in turn, CH1 first: only that read gives the record */
            int a = fw_fpga_read(FW_FIFO_REG[0]), b = fw_fpga_read(FW_FIFO_REG[1]);
            smp[i2] = (int8_t)(ch ? b : a);
        }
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

/* In place of `bl FUN_08023CD4` at 0x0802433E (r0: unused by the stock routine, r1: the channel).
 * The stock routine only in safe mode, where nothing of the patch runs (and strips never draw). */
int csv_hook(int unused, int ch)
{
    if (csv_safe())
        return csv_stock(unused, ch);
    return csv_stream(ch != 0);
}
