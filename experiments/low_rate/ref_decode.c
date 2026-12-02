/* Reference decode of a full-rate capture with the firmware's own decoder (fw/decoder.c), for the
 * low-rate experiment. Reads only; the firmware sources are compiled in unchanged.
 *
 *   gcc -O2 -Wall -I../../fw -o <scratch>/ref_decode ref_decode.c ../../fw/decoder.c
 *   ref_decode [-plain] [-inv] [-spb X] [-cut N] file.bin...
 *
 * Default: the path the scope takes (fw/decode_ui.c decode_capture / uart_pass): histogram
 * threshold, hysteresis band of 1/16 of the swing, auto-baud through the band-only slicer, then
 * the decoder behind the slicer with a minimum run of a quarter bit (at least 2 samples).
 * -plain: as fw/test/dump_events.c and show_packets.c do (no slicer).
 * -inv: idle-low line (dec_t.invert). -spb X: use X samples per bit instead of the auto-baud
 * estimate (the firmware refuses below 2.5; this shows what the unchanged decoder does there; the
 * slicer's minimum run is then 1). -cut N: ignore the last N samples of every file.
 *
 * Output, one line per file then one per event:
 *   F <file> n=<samples> thr=<counts> lo=<counts> hi=<counts> band=<counts> spb=<x.xxx> lost=<n>
 *   E <type> <value> <start> <end>
 * type: B byte, X byte with framing error, K break, M mark-after-break. value in hex for bytes,
 * decimal bits for K, quarter bits for M. start = sample index where the frame / break began
 * (falling edge, as the decoder saw it: behind the slicer that is minrun - 1 samples late),
 * end = sample index at which the event was emitted.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "decoder.h"

static int8_t buf[65536];
static th_t t;
static ab_t a;
static dec_t d;
static slice_t sl;

int main(int argc, char **argv)
{
    int plain = 0, inv = 0, cut = 0;
    double force = 0;
    for (int f = 1; f < argc; f++) {
        if (!strcmp(argv[f], "-plain")) {
            plain = 1;
            continue;
        }
        if (!strcmp(argv[f], "-inv")) {
            inv = 1;
            continue;
        }
        if (!strcmp(argv[f], "-spb") && f + 1 < argc) {
            force = atof(argv[++f]);
            continue;
        }
        if (!strcmp(argv[f], "-cut") && f + 1 < argc) {
            cut = atoi(argv[++f]);
            continue;
        }
        FILE *fp = fopen(argv[f], "rb");
        if (!fp) {
            perror(argv[f]);
            return 2;
        }
        int n = (int)fread(buf, 1, sizeof buf, fp) - cut;
        fclose(fp);

        int lo = 0, hi = 0, band = 0;
        th_init(&t);
        for (int i = 0; i < n; i++)
            th_feed(&t, buf[i]);
        int16_t th = th_estimate(&t, (uint16_t)n);
        if (th_range(&t, (uint16_t)n, &lo, &hi))
            band = (hi - lo) / 16 > 2 ? (hi - lo) / 16 : 2;
        if (th == -32768) {
            printf("F %s n=%d NO_LEVELS\n", argv[f], n);
            continue;
        }
        ab_init(&a, th);
        slice_init(&sl, th, band, 1);
        for (int i = 0; i < n; i++)
            ab_feed(&a, plain ? buf[i] : (int8_t)(slice_feed(&sl, buf[i]) ? 127 : -128));
        uint16_t spb = force > 0 ? (uint16_t)(force * 256 + 0.5) : ab_estimate_q8(&a);
        if (!spb) {
            printf("F %s n=%d thr=%d NO_BAUD\n", argv[f], n, th);
            continue;
        }
        unsigned minrun = force > 0 ? 1 : spb >> 10 > 2 ? spb >> 10 : 2;
        dec_init(&d, th, spb, 8, 2);
        d.invert = (uint8_t)inv;
        slice_init(&sl, th, band, minrun);

        static char line[DEC_MAX_EVENTS + 8][48];
        int nl = 0;
        for (int i = 0; i < n; i++) {
            unsigned before = d.nev;
            dec_feed(&d, plain ? buf[i] : (int8_t)(slice_feed(&sl, buf[i]) ? 127 : -128));
            for (unsigned e = before; e < d.nev; e++) {
                unsigned ty = dec_type(&d, e);
                if (ty == EV_BREAK)
                    sprintf(line[nl++], "E K %u %u %d", d.val[e], d.start, i);
                else if (ty == EV_MAB)
                    sprintf(line[nl++], "E M %u %d %d", d.val[e], i, i);
                else
                    sprintf(line[nl++], "E %c %02X %u %d", ty == EV_BYTE ? 'B' : 'X', d.val[e], d.start, i);
            }
        }
        printf("F %s n=%d thr=%d lo=%d hi=%d band=%d spb=%.3f lost=%d minrun=%u\n", argv[f], n, th, lo, hi,
               band, spb / 256.0, d.lost, plain ? 1 : minrun);
        for (int i = 0; i < nl; i++)
            puts(line[i]);
    }
    return 0;
}
