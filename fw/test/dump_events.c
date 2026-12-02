/* Print every event the decoder produces for a capture, in the on-scope overlay's notation.
 *   dump_events file.bin       (auto threshold and baud, as the scope does) */
#include <stdio.h>
#include <stdlib.h>
#include "decoder.h"

static int8_t buf[16384];
static th_t t;
static ab_t a;
static dec_t d;

int main(int argc, char **argv)
{
    FILE *fp = argc > 1 ? fopen(argv[1], "rb") : NULL;
    if (!fp)
        return 2;
    int n = (int)fread(buf, 1, sizeof buf, fp);
    fclose(fp);
    th_init(&t);
    for (int i = 0; i < n; i++)
        th_feed(&t, buf[i]);
    int16_t th = th_estimate(&t, (uint16_t)n);
    ab_init(&a, th);
    for (int i = 0; i < n; i++)
        ab_feed(&a, buf[i]);
    uint16_t spb = ab_estimate_q8(&a);
    dec_init(&d, th, spb, 8, 2);
    for (int i = 0; i < n; i++) {
        unsigned before = d.nev;
        dec_feed(&d, buf[i]);
        if (d.nev != before && getenv("POS"))
            printf("event %u complete at sample %d\n", before, i);
    }
    printf("thr %d spb %.3f, %d events (%d lost)\n", th, spb / 256.0, d.nev, d.lost);
    for (int i = 0; i < d.nev; i++) {
        unsigned ty = dec_type(&d, i);
        if (ty == EV_BREAK)
            printf("BRK(%u) ", d.val[i]);
        else if (ty == EV_MAB)
            printf("MAB(%u) ", d.val[i]);
        else
            printf("%02X%s ", d.val[i], ty == EV_BYTE_ERR ? "!" : "");
    }
    printf("\n");
    return 0;
}
