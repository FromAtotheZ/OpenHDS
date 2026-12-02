/* Host test for the low-rate decoders of fw/decoder.c (lr_levels, lr_released, lr_amp2, lr_mid1)
 * against the Python reference (desktop/scopedecode, the tested port of experiments/low_rate/lowrate.py).
 *
 *   gcc -O2 -Wall -I.. -o test_lowrate test_lowrate.c ../decoder.c
 *   test_lowrate                 (run from fw/test; -v names every case)
 *
 * data/lowrate_expected.txt holds what the reference gives for every case (written by gen_lowrate.py,
 * which says what the cases are): the levels, and every event with its value, its start sample and
 * its uncertain flag. The C decoders must give exactly that: the same levels, the same number of
 * events, each event equal. Capture files are looked for in data/ and in the low-rate experiment's
 * device folder; a file that is not there fails the case.
 * Then the figures of analysis/low_rate_decode.md for the generator captures without their last 32
 * samples: every byte behind a break is the frame's byte (start code 0, slot k = k) and none is
 * flagged: 1240 of them at 500 kSa/s, 3583 at 250 kSa/s.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "decoder.h"

static int8_t raw[70000], y[70000];
static uint8_t rel[70000];
static ev_t mem[4096];
static dec_t d;
static th_t work;

static unsigned load(const char *name, int8_t *out, unsigned max)
{
    static const char *const dirs[] = {"data/", "../../../../low_rate/device/", "../../experiments/low_rate/device/"};
    for (unsigned k = 0; k < 3; k++) {
        char path[300];
        snprintf(path, sizeof path, "%s%s", dirs[k], name);
        FILE *fp = fopen(path, "rb");
        if (fp) {
            unsigned n = (unsigned)fread(out, 1, max, fp);
            fclose(fp);
            return n;
        }
    }
    return 0;
}

int main(int argc, char **argv)
{
    FILE *fp = fopen("data/lowrate_expected.txt", "r");
    char line[400], name[200], zs[32];
    int verbose = argc > 1, failures = 0, cases = 0, exact = 0, events = 0, weak = 0;
    unsigned framed[3] = {0, 0, 0}, framed_bad[3] = {0, 0, 0};
    if (!fp) {
        printf("data/lowrate_expected.txt missing (gen_lowrate.py writes it)\n");
        return 2;
    }
    while (fgets(line, sizeof line, fp)) {
        unsigned step, phase, cut, inv, spb, nraw, n = 0, bad = 0, nev = 0;
        int lo = 0, hi = 0, t0 = 0, cut_at = 0, none, got;
        lr_levels_t lv;
        if (strncmp(line, "case ", 5))
            continue;
        cases++;
        none = strstr(line, " none") != 0;
        if (sscanf(line, "case %199s %u %u %u %u %u %d %d %31s %d %u %d", name, &step, &phase, &cut, &inv, &spb, &lo, &hi, zs, &t0, &nev, &cut_at) <
            (none ? 6 : 12)) {
            printf("FAIL unreadable case line: %s", line);
            failures++;
            continue;
        }
        nraw = load(name, raw, sizeof raw);
        if (nraw <= cut) {
            printf("FAIL %s: capture file missing\n", name);
            failures++;
            continue;
        }
        nraw -= cut;
        if (inv)
            lr_flip(raw, nraw);
        for (unsigned i = phase; i < nraw; i += step)
            y[n++] = raw[i];
        got = lr_levels(y, n, rel, &work, &lv);
        if (none || !got) {
            if (none != !got) {
                printf("FAIL %s step %u phase %u: levels %s, the reference %s\n", name, step, phase, got ? "found" : "not found", none ? "finds none" : "finds some");
                failures++;
            } else {
                exact++;
            }
            continue;
        }
        if (lv.low != lo || lv.high != hi || lv.mark_thr != t0 || lv.has_rel != (zs[0] != 'x') || (lv.has_rel && lv.released != atoi(zs))) {
            printf("FAIL %s step %u phase %u cut %u: levels %d %d %s%d thr %d, the reference has %d %d %s thr %d\n", name, step, phase, cut, lv.low, lv.high,
                   lv.has_rel ? "" : "(none) ", lv.released, lv.mark_thr, lo, hi, zs, t0);
            bad++;
        }
        lr_released(y, n, &lv, rel);
        dec_init(&d, lv.mark_thr, (uint16_t)(spb << 8), 8, 2);
        dec_long(&d, mem, 4096, 0);
        if (spb == 2)
            lr_amp2(&d, y, rel, n, &lv);
        else
            lr_mid1(&d, y, rel, n, &lv);
        if (ev_count(&d) != nev) {
            printf("FAIL %s step %u phase %u cut %u: %u events, the reference has %u\n", name, step, phase, cut, ev_count(&d), nev);
            bad++;
        }
        for (unsigned k = 0; k < nev; k++) {
            char kind;
            unsigned val, start, w, type;
            if (!fgets(line, sizeof line, fp) || sscanf(line, "%c %u %u %u", &kind, &val, &start, &w) != 4) {
                printf("FAIL %s: the expected events end early\n", name);
                bad++;
                break;
            }
            type = kind == 'B' ? EV_BYTE : kind == 'X' ? EV_BYTE_ERR : kind == 'K' ? EV_BREAK : EV_MAB;
            if (k < ev_count(&d) && (ev_type(&d, k) != type || ev_val(&d, k) != val || ev_pos(&d, k) != start || ev_weak(&d, k) != w)) {
                if (bad < 4)
                    printf("FAIL %s step %u phase %u cut %u: event %u is type %u value %u at %u flag %u, the reference has %c %u at %u flag %u\n", name, step,
                           phase, cut, k, ev_type(&d, k), ev_val(&d, k), ev_pos(&d, k), ev_weak(&d, k), kind, val, start, w);
                bad++;
            }
        }
        events += (int)nev;
        for (unsigned k = 0; k < ev_count(&d); k++)
            weak += (int)ev_weak(&d, k);
        if (bad)
            failures++;
        else
            exact++;
        if (verbose)
            printf("%s %s step %u phase %u cut %u: %u events, levels %d %d %s\n", bad ? "DIFFERS" : "exact  ", name, step, phase, cut, nev, lo, hi, zs);
        /* the write-up's count: bytes behind a break that are the generator's frame, unflagged */
        if (!strncmp(name, "gen_dmx_inverted_", 17) && step == 1 && cut == 32) {
            unsigned slot = 999;
            for (unsigned k = 0; k < ev_count(&d); k++) {
                unsigned type = ev_type(&d, k);
                if (type == EV_BREAK)
                    slot = 0;
                else if (type != EV_MAB && slot != 999) {
                    if (type == EV_BYTE && !ev_weak(&d, k) && ev_val(&d, k) == slot && slot <= 180)
                        framed[spb]++;
                    else
                        framed_bad[spb]++;
                    slot++;
                }
            }
        }
    }
    fclose(fp);
    printf("%d cases, %d exactly the reference's (%d events, %d of them flagged uncertain)\n", cases, exact, events, weak);
    printf("generator captures, bytes behind a break right and unflagged: %u at 500 kSa/s (amp2), %u at 250 kSa/s (mid1); wrong or flagged: %u, %u\n",
           framed[2], framed[1], framed_bad[2], framed_bad[1]);
    if (framed[2] != 1240 || framed[1] != 3583 || framed_bad[1] || framed_bad[2]) {
        printf("FAIL the figures of analysis/low_rate_decode.md are 1240 and 3583\n");
        failures++;
    }
    if (cases < 60) {                                    /* (the recordings of a real bus, 168 more cases, are not published) */
        printf("FAIL only %d cases\n", cases);
        failures++;
    }
    printf(failures ? "%d FAILURES\n" : "all passed\n", failures);
    return failures != 0;
}
