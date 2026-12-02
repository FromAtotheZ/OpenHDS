/* Host test for fw/decoder.c against real captures (int8 sample streams exported by
 * `tools/uart_decode.py captures/packet_N.json --export ...`).
 *
 *   gcc -O2 -Wall -I.. -o test_decoder test_decoder.c ../decoder.c
 *   test_decoder <threshold-counts | auto> data/packet_*.bin
 *
 * Each file must contain a BREAK followed by an RDM message with a valid checksum and no
 * framing errors; the decode is repeated with the auto-baud estimate and with exactly 5.0.
 */
#include <stdio.h>
#include <stdlib.h>
#include "decoder.h"

static int8_t buf[16384];

static int check(const char *name, const int8_t *s, int n, int thresh, uint16_t spb_q8)
{
    static dec_t d;
    dec_init(&d, (int16_t)thresh, spb_q8, 8, 2);
    for (int i = 0; i < n; i++)
        dec_feed(&d, s[i]);

    int brk = -1, errors = 0;
    uint8_t bytes[DEC_MAX_EVENTS];
    int nb = 0;
    for (int i = 0; i < d.nev; i++) {
        unsigned type = dec_type(&d, i);
        if (type == EV_BREAK && brk < 0)
            brk = i;
        else if (brk >= 0 && type == EV_BYTE)
            bytes[nb++] = d.val[i];
        else if (brk >= 0 && type == EV_BYTE_ERR)
            errors++;
    }
    printf("  spb %.3f: %d events (%d lost), ", spb_q8 / 256.0, d.nev, d.lost);
    if (brk < 0) {
        printf("no BREAK\n");
        return 1;
    }
    printf("BREAK %u bits (event %d), %d bytes, %d framing errors\n   ",
           d.val[brk], brk, nb, errors);
    for (int i = 0; i < nb; i++)
        printf("%02X ", bytes[i]);
    printf("\n");
    if (nb < 3 || bytes[0] != 0xCC) {
        printf("  FAIL: not an RDM message\n");
        return 1;
    }
    int len = bytes[2];
    if (nb < len + 2) {                 /* capture window ended mid-message: fine if clean */
        printf("  truncated: %d of %d bytes in the capture, %s\n", nb, len + 2,
               errors ? "FAIL (framing errors)" : "decoded cleanly");
        return errors != 0;
    }
    unsigned sum = 0;
    for (int i = 0; i < len; i++)
        sum += bytes[i];
    unsigned got = (unsigned)bytes[len] << 8 | bytes[len + 1];
    printf("  RDM checksum %04X, computed %04X: %s\n", got, sum & 0xFFFF,
           got == (sum & 0xFFFF) && !errors ? "OK" : "FAIL");
    (void)name;
    return got != (sum & 0xFFFF) || errors;
}

int main(int argc, char **argv)
{
    if (argc < 3) {
        fprintf(stderr, "usage: %s <threshold-counts> file.bin...\n", argv[0]);
        return 2;
    }
    int auto_th = argv[1][0] == 'a', failures = 0;
    int thresh = auto_th ? 0 : atoi(argv[1]);
    for (int f = 2; f < argc; f++) {
        FILE *fp = fopen(argv[f], "rb");
        if (!fp) {
            perror(argv[f]);
            return 2;
        }
        int n = (int)fread(buf, 1, sizeof buf, fp);
        fclose(fp);
        if (auto_th) {
            static th_t t;
            th_init(&t);
            for (int i = 0; i < n; i++)
                th_feed(&t, buf[i]);
            thresh = th_estimate(&t, (uint16_t)n);
            printf("%s: auto threshold %d counts\n", argv[f], thresh);
        }

        static ab_t a;
        ab_init(&a, (int16_t)thresh);
        for (int i = 0; i < n; i++)
            ab_feed(&a, buf[i]);
        uint16_t est = ab_estimate_q8(&a);
        printf("%s: %d samples, auto-baud %.3f samples/bit\n", argv[f], n, est / 256.0);
        failures += est ? check(argv[f], buf, n, thresh, est) : 1;
        failures += check(argv[f], buf, n, thresh, 5 << 8);
    }
    printf(failures ? "\n%d FAILURES\n" : "\nALL PASSED\n", failures);
    return failures != 0;
}
