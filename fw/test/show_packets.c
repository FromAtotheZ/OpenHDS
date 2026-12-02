/* Run fw/packets.c over a capture on the host: overlay lines for every packet/page in a view,
 * and the serial summary lines.   show_packets file.bin [auto|hex|rdm|dmx] */
#include <stdio.h>
#include <string.h>
#include "packets.h"

static int8_t buf[16384];
static th_t t;
static ab_t a;
static dec_t d;

static void put(int c) { putchar(c); }

int main(int argc, char **argv)
{
    FILE *fp = argc > 1 ? fopen(argv[1], "rb") : NULL;
    if (!fp)
        return 2;
    int n = (int)fread(buf, 1, sizeof buf, fp), view = VIEW_AUTO;
    fclose(fp);
    for (int v = 0; argc > 2 && v < VIEW_COUNT; v++)
        if (!strcmp(argv[2], (const char *[]){"auto", "hex", "rdm", "dmx"}[v]))
            view = v;
    th_init(&t);
    for (int i = 0; i < n; i++)
        th_feed(&t, buf[i]);
    int16_t th = th_estimate(&t, (uint16_t)n);
    ab_init(&a, th);
    for (int i = 0; i < n; i++)
        ab_feed(&a, buf[i]);
    dec_init(&d, th, ab_estimate_q8(&a), 8, 2);
    for (int i = 0; i < n; i++)
        dec_feed(&d, buf[i]);
    unsigned np = pkt_count(&d);
    printf("%s: %d events, %u packets, view %s\n", argv[1], d.nev, np, view_name(view));
    for (unsigned k = 0; k < np; k++) {
        pkt_t p;
        pkt_get(&d, k, &p);
        for (unsigned pg = 0; pg < pkt_pages(&d, &p, view); pg++) {
            printf("  -- packet %u page %u\n", k + 1, pg + 1);
            for (unsigned l = 0; l < 4; l++) {
                char line[PKT_LINE];
                if (pkt_line(&d, k, pg, view, l, line))
                    printf("  | %-56s| %u chars\n", line, (unsigned)strlen(line));
            }
        }
    }
    printf("serial:\n");
    for (unsigned k = 0; k < np; k++) {
        pkt_emit(&d, k, put);
        putchar('\n');
    }
    return 0;
}
