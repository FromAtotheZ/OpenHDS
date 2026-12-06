#include "decoder.h"

enum { ST_IDLE, ST_FRAME, ST_BREAK };

void dec_init(dec_t *d, int16_t thresh, uint16_t spb_q8, uint8_t data_bits, uint8_t stop_bits)
{
    uint8_t *p = (uint8_t *)d;
    for (unsigned i = 0; i < sizeof *d; i++)
        p[i] = 0;
    d->thresh = thresh;
    d->spb_q8 = spb_q8;
    d->data_bits = data_bits;
    d->stop_bits = stop_bits;
    d->hist = 7;                                   /* pretend the line was idle before */
}

void dec_long(dec_t *d, ev_t *mem, unsigned max, unsigned tag)
{
    d->ll.ev = mem;
    d->ll.n = 0;
    d->ll.max = (uint16_t)max;
    d->ll.lost = 0;
    d->ll.tag = (uint8_t)tag;
    d->use_ll = 1;
}

/* Append an event that began at sample `pos` of the decoder's input. */
static void emit(dec_t *d, unsigned type, unsigned value, unsigned pos)
{
    if (d->use_ll) {
        if (d->ll.n < d->ll.max) {
            ev_t *e = &d->ll.ev[d->ll.n++];
            e->pos = (uint16_t)(pos > d->lag ? pos - d->lag : 0);
            e->val = (uint8_t)value;
            e->type = (uint8_t)type;               /* (with EV_WEAK, if the decoder set it) */
        } else if (d->ll.lost < 0xFFFF) {
            d->ll.lost++;
        }
    } else if (d->nev < DEC_MAX_EVENTS) {
        unsigned i = d->nev++;
        d->val[i] = (uint8_t)value;
        d->typ[i >> 2] |= (uint8_t)((type & 3) << ((i & 3) * 2));   /* zeroed by dec_init */
    } else if (d->lost < 255) {
        d->lost++;
    }
}

void dec_emit(dec_t *d, uint8_t type, uint8_t value)
{
    emit(d, type, value, d->idx);
}

/* One bit decision at a bit centre. Returns 0 while the frame continues. */
static void bit_decided(dec_t *d, uint8_t level)
{
    uint8_t b = d->bit++;
    d->next_q8 += d->spb_q8;

    if (b == 0) {                                  /* start bit */
        if (level) {                               /* glitch, not a start bit */
            d->state = ST_IDLE;
            d->idle_run = 0;
            if (d->glitch < 255)
                d->glitch++;
        }
        return;
    }
    if (b <= d->data_bits) {                       /* data, LSB first */
        if (level) {
            d->value |= (uint8_t)(1u << (b - 1));
            d->all_low = 0;
        }
        return;
    }
    unsigned pb = d->parity ? 1u : 0u;
    if (pb && b == d->data_bits + 1u) {            /* parity bit */
        unsigned ones = level;
        for (unsigned v = d->value; v; v >>= 1)
            ones += v & 1u;
        if ((ones & 1u) != (d->parity == 2))       /* even: total even, odd: odd */
            d->need_idle |= DEC_PERR;
        if (level)
            d->all_low = 0;
        return;
    }
    if (!level) {                                  /* a stop bit reads as space */
        if (d->all_low && b == d->data_bits + pb + 1u) {
            d->state = ST_BREAK;                   /* low for a whole frame: BREAK */
            d->idle_run = 0;
            return;
        }
        emit(d, (uint8_t)(EV_BYTE_ERR | (d->need_idle & DEC_SYNCED ? 0 : EV_WEAK)), d->value, d->start);
        d->state = ST_IDLE;
        d->idle_run = 0;
        d->need_idle |= 1;
        return;
    }
    if (b == d->data_bits + pb + d->stop_bits) {   /* last stop bit: frame complete */
        emit(d, (uint8_t)((d->need_idle & DEC_PERR ? EV_BYTE_ERR : EV_BYTE) | (d->need_idle & DEC_SYNCED ? 0 : EV_WEAK)), d->value, d->start);
        d->state = ST_IDLE;
        d->idle_run = 0;
    }
}

void dec_feed(dec_t *d, int8_t sample)
{
    uint16_t i = d->idx++;
    uint8_t level = (uint8_t)((sample > d->thresh) ^ d->invert);
    d->hist = (uint8_t)(((d->hist << 1) | level) & 7);

    switch (d->state) {
    case ST_IDLE:
    idle:
        if (level) {
            if (d->idle_run < 0xFFFF)
                d->idle_run++;
            return;
        }
        if (!(d->hist & 2))                        /* not a falling edge */
            return;
        if ((d->need_idle & 1) && ((uint32_t)d->idle_run << 8) < d->spb_q8)
            return;                                /* not enough idle to trust this edge */
        d->need_idle &= (uint8_t)~1u;
        if (((uint32_t)d->idle_run << 8) >= (uint32_t)(2u + d->data_bits + (d->parity ? 1u : 0u) + d->stop_bits) * d->spb_q8)
            d->need_idle |= DEC_SYNCED;            /* idle for a whole frame (and a bit): this edge is a start bit */
        if ((d->need_idle & DEC_GAPS) &&           /* Modbus: 3.5 characters of silence (x 2 / 7 = 1) begin a frame */
            ((uint32_t)d->idle_run << 9) >= 7u * (1u + d->data_bits + (d->parity ? 1u : 0u) + d->stop_bits) * d->spb_q8)
            emit(d, EV_BREAK, 0, i);
        if (d->after_brk) {                        /* mark after break, in quarter bits */
            uint32_t q = ((uint32_t)d->idle_run << 10) / d->spb_q8;
            emit(d, EV_MAB, q > 255 ? 255 : q, i);
            d->after_brk = 0;
        }
        d->state = ST_FRAME;
        d->need_idle &= (uint8_t)~DEC_PERR;
        d->start = i;
        d->bit = 0;
        d->value = 0;
        d->all_low = 1;
        /* the edge lies between samples i-1 and i; first centre half a bit later */
        d->next_q8 = ((int32_t)i << 8) - 128 + (d->spb_q8 >> 1);
        return;

    case ST_FRAME: {
        int32_t centre = (d->next_q8 + 128) >> 8; /* rounded centre sample */
        if (d->spb_q8 >= (4u << 8)) {              /* majority of centre-1, centre, centre+1 */
            if ((int32_t)i == centre + 1) {
                uint8_t h = d->hist;
                bit_decided(d, ((h & 1) + ((h >> 1) & 1) + ((h >> 2) & 1)) >= 2);
                if (d->state == ST_IDLE && !level)
                    goto idle;                     /* the frame ended on a mark majority, and this sample already starts the
                                                    * next one (a sender a little fast): it is that start bit's edge */
            }
        } else if ((int32_t)i == centre) {
            bit_decided(d, level);
        }
        return;
    }

    case ST_BREAK: {
        /* The break ends when the line has been high for half a bit (at least 2 samples): noise
         * spikes of a sample or two inside a BREAK must not split it (a real MAB is >= 2 bits). */
        unsigned need = d->spb_q8 >> 9 > 2 ? d->spb_q8 >> 9 : 2;
        if (!level) {
            d->idle_run = 0;
            return;
        }
        if (++d->idle_run < need)
            return;
        uint32_t bits = (((uint32_t)(i + 1 - d->idle_run - d->start)) << 8) / d->spb_q8;
        emit(d, EV_BREAK, bits > 255 ? 255 : bits, d->start);
        d->state = ST_IDLE;                        /* idle_run keeps counting the MAB */
        d->after_brk = 1;
        d->need_idle |= DEC_SYNCED;                /* (after a BREAK the next falling edge is a start bit) */
        return;
    }
    }
}

/* ---- low-rate decoders ---------------------------------------------------------------------- */

void lr_flip(int8_t *y, unsigned n)
{
    for (unsigned i = 0; i < n; i++)
        y[i] = (int8_t)(y[i] == -128 ? 127 : -y[i]);
}

/* Weighted mean of bin b and the two beside it, in codes, as the fraction num / den (den > 0) */
static void lr_centre(const uint16_t *h, int b, int32_t *num, int32_t *den)
{
    int32_t dot = 0, sum = 0;
    for (int j = b > 0 ? b - 1 : 0; j <= (b < 63 ? b + 1 : 63); j++) {
        dot += (int32_t)h[j] * j;
        sum += h[j];
    }
    *num = 4 * dot - 126 * sum;
    *den = sum;
}

static int lr_round(int32_t num, int32_t den)      /* num / den to the nearest whole number, a half to the even one */
{
    int32_t q = num / den, r = num % den;
    if (r < 0) {
        q--;
        r += den;
    }
    if (2 * r > den || (2 * r == den && (q & 1)))
        q++;
    return (int)q;
}

static unsigned lr_smooth(const uint16_t *h, int b) /* 1 2 1 over the bins, 4 x the smoothed value */
{
    return (b > 0 ? h[b - 1] : 0u) + 2u * h[b] + (b < 63 ? h[b + 1] : 0u);
}

/* rel[i] bit 0 = sample i has the property; on return rel[i] = 1 where it has and lies in some
 * window of 16 samples of which at least `need` have it, else 0. */
static void lr_cover(uint8_t *rel, unsigned n, unsigned need)
{
    unsigned cnt = 0, since = 16;
    if (n < 16) {
        for (unsigned i = 0; i < n; i++)
            rel[i] = 0;
        return;
    }
    for (unsigned i = 0; i < 16; i++)
        cnt += rel[i] & 1u;
    for (unsigned w = 0; w + 16 <= n; w++) {       /* bit 1 of rel[w]: the window that starts at w is a good one */
        if (cnt >= need)
            rel[w] |= 2;
        if (w + 16 < n)
            cnt += (rel[w + 16] & 1u) - (rel[w] & 1u);
    }
    for (unsigned i = 0; i < n; i++) {
        since = rel[i] & 2 ? 0 : since + 1;
        rel[i] = (uint8_t)((rel[i] & 1) && since < 16);
    }
}

int lr_levels(const int8_t *y, unsigned n, uint8_t *rel, th_t *work, lr_levels_t *lv)
{
    uint16_t *h = work->bin;
    int first = -1, last = -1;
    int32_t nl, dl, nh, dh, nz, dz;
    unsigned nmid = 0;
    for (int b = 0; b < 64; b++)
        h[b] = 0;
    for (unsigned i = 0; i < n; i++)
        h[(y[i] + 128) >> 2]++;
    for (int b = 0; b < 64; b++) {                 /* peaks of the smoothed histogram that hold 1/64 of the samples */
        unsigned s = lr_smooth(h, b);
        if (s * 16u >= n && s >= 4 && s >= lr_smooth(h, b > 0 ? b - 1 : 0) && b < 63 && s > lr_smooth(h, b + 1)) {
            if (first < 0)
                first = b;
            last = b;
        }
    }
    if (first < 0 || first == last)
        return 0;
    lr_centre(h, first, &nl, &dl);
    lr_centre(h, last, &nh, &dh);
    /* the released level: among the samples that stay inside the middle 60 % of the swing for a while */
    for (unsigned i = 0; i < n; i++) {
        int64_t x = (int64_t)5 * y[i] * dl * dh, a = (int64_t)nl * dh, b = (int64_t)nh * dl;
        rel[i] = (uint8_t)(x > 4 * a + b && x < a + 4 * b);
    }
    if (n > 16)
        lr_cover(rel, n, 13);
    for (int b = 0; b < 64; b++)
        h[b] = 0;
    for (unsigned i = 0; n > 16 && i < n; i++)
        if (rel[i]) {
            h[(y[i] + 128) >> 2]++;
            nmid++;
        }
    lv->low = (int16_t)lr_round(nl, dl);
    lv->high = (int16_t)lr_round(nh, dh);
    lv->has_rel = 0;
    lv->released = lv->high;
    if (nmid >= 32) {
        int best = 0;
        for (int b = 1; b < 64; b++)
            if (lr_smooth(h, b) > lr_smooth(h, best))
                best = b;
        lr_centre(h, best, &nz, &dz);
        lv->released = (int16_t)lr_round(nz, dz);
        lv->has_rel = 1;
    }
    lv->mark_thr = (int16_t)((lv->low + lv->released) / 2);
    return 1;
}

void lr_released(const int8_t *y, unsigned n, const lr_levels_t *lv, uint8_t *rel)
{
    int sw = lv->high - lv->low;
    if (!lv->has_rel || n < 16) {
        for (unsigned i = 0; i < n; i++)
            rel[i] = 0;
        return;
    }
    for (unsigned i = 0; i < n; i++) {             /* within max(4, 15 % of the swing) of the released level */
        int d = y[i] - lv->released;
        if (d < 0)
            d = -d;
        rel[i] = (uint8_t)(d <= 4 || 20 * d <= 3 * sw);
    }
    lr_cover(rel, n, 12);
}

static void lr_set_val(dec_t *d, unsigned i, unsigned v)   /* correct the value of byte event i */
{
    if (i >= ev_count(d) || ev_type(d, i) >= EV_BREAK)
        return;
    if (d->use_ll)
        d->ll.ev[i].val = (uint8_t)v;
    else
        d->val[i] = (uint8_t)v;
}

static int lr_any(const uint8_t *rel, unsigned from, unsigned count, unsigned n)
{
    for (unsigned i = from; i < from + count && i < n; i++)
        if (rel[i])
            return 1;
    return 0;
}

/* 2 samples per bit: decoders.py amp2_decode, line for line */
void lr_amp2(dec_t *d, const int8_t *y, const uint8_t *rel, unsigned n, const lr_levels_t *lv)
{
    int L = lv->low, H = lv->high, Z = lv->released, T0 = lv->mark_thr, sw = H - L, Tm2 = L + H;
    int base = H, drift = 0, spacing = 0, steady = 0;
    long after_brk = -1, last_start = -1, pend = -1;
    unsigned pend_early = 0, pend_late = 0, i = 0;
    while (i + 2 < n) {
        int a = y[i], b = y[i + 1], c = y[i + 2], begun, wa, wb, da, db, prev = 0, open = 0, weak = 0, stop1;
        unsigned val = 0, v_early = 0, v_late = 0, j;
        if (rel[i]) {
            base = Z;
            last_start = -1;
            i++;
            continue;
        }
        if (base == H) {
            if (2 * a < Tm2)
                begun = a + b < Tm2;
            else if (5 * a < 5 * H - sw)
                begun = a + b < Tm2 && !(b + c < Tm2);
            else
                begun = 0;
        } else {
            begun = a < T0 && b < T0;
        }
        if (begun && i + 21 < n && lr_any(rel, i, 21, n))
            begun = 0;                             /* the driver let go */
        if (!begun) {
            if (lv->has_rel && 2 * a > Z + H)
                base = H;
            i++;
            continue;
        }
        if (i + 21 >= n)
            break;                                 /* the record ends in this slot */
        if (last_start >= 0) {                     /* slot spacing: settles a slot left open, and the drift direction */
            int dd = (int)((long)i - last_start);
            if (steady >= 3 && (dd - spacing == 1 || spacing - dd == 1)) {
                drift = dd > spacing ? 1 : -1;
                if (pend >= 0)
                    lr_set_val(d, (unsigned)pend, drift > 0 ? pend_early : pend_late);
            } else if (dd == spacing) {
                steady++;
            } else {
                spacing = dd;
                steady = 0;
            }
        }
        pend = -1;
        last_start = (long)i;
        da = H - a > 0 ? H - a : 0;
        db = H - b > 0 ? H - b : 0;
        wa = wb = 1;
        if (da + db > 0 && 20 * da > 13 * (da + db)) {
            wa = 3;
        } else if (da + db > 0 && 20 * da < 7 * (da + db)) {
            wb = 3;
        }
        for (unsigned k = 1; k <= 8; k++) {
            int m, bit, be, bl;
            a = y[i + 2 * k];
            b = y[i + 2 * k + 1];
            m = wa * (2 * a - Tm2) + wb * (2 * b - Tm2);
            bit = be = bl = m > 0;
            if (wa == wb && 5 * (a > b ? a - b : b - a) > 3 * sw) {   /* the pair straddles a bit boundary */
                weak = 1;
                bl = 2 * a > Tm2;                  /* late grid: the 1st sample is the bit */
                be = 1 - bl;                       /* early grid: the 2nd sample is */
                if (bl != prev)
                    drift = -1;
                if (drift == 0)
                    open = 1;
                bit = drift < 0 ? bl : be;
            }
            val |= (unsigned)bit << (k - 1);
            v_early |= (unsigned)be << (k - 1);
            v_late |= (unsigned)bl << (k - 1);
            prev = bit;
        }
        a = y[i + 18];
        b = y[i + 19];
        c = y[i + 20];
        d->idx = (uint16_t)i;
        if (after_brk >= 0) {
            long us = ((long)i - after_brk) * 2;
            dec_emit(d, EV_MAB, (uint8_t)(us > 255 ? 255 : us));
            after_brk = -1;
        }
        stop1 = wa * a + wb * b > (wa + wb) * T0;
        if (stop1 && prev == 0 && a < T0 && T0 < b) {
            drift = 1;                             /* tail of data bit 7 in the stop bit: the grid is early */
            if (open)
                val = v_early;
            open = 0;
        }
        if (stop1 && c > T0) {
            if (open) {
                pend = (long)ev_count(d);
                pend_early = v_early;
                pend_late = v_late;
            }
            dec_emit(d, (uint8_t)(EV_BYTE | (weak ? EV_WEAK : 0)), (uint8_t)val);
            i += 21;
            base = H;
            continue;
        }
        if (val == 0 && !stop1) {                  /* break: until two samples are high */
            j = i + 18;
            while (j + 1 < n && !(2 * y[j] > Tm2 && 2 * y[j + 1] > Tm2) && !rel[j])
                j++;
            if (j + 1 >= n)
                break;
            last_start = -1;
            if (rel[j]) {                          /* ... or the bus was released */
                i = j;
                continue;
            }
            dec_emit(d, EV_BREAK, (uint8_t)((j - i) / 2 > 255 ? 255 : (j - i) / 2));
            after_brk = (long)j;
            i = j + 1;
            base = H;
            continue;
        }
        if (stop1) {                               /* 2nd stop bit low: the next start came early */
            drift = -1;
            dec_emit(d, (uint8_t)(EV_BYTE_ERR | (weak ? EV_WEAK : 0)), (uint8_t)(weak ? v_late : val));
            i += 20;
            base = H;
            continue;
        }
        dec_emit(d, (uint8_t)(EV_BYTE_ERR | (weak ? EV_WEAK : 0)), (uint8_t)val);
        i += 18;
        while (i < n && y[i] <= T0)                /* wait for a mark */
            i++;
        base = H;
    }
}

/* 1 sample per bit: decoders.py mid1_decode, line for line. An excursion e = p / sw is kept as its
 * numerator p; `hit` says whether it counts. */
void lr_mid1(dec_t *d, const int8_t *y, const uint8_t *rel, unsigned n, const lr_levels_t *lv)
{
    int L = lv->low, H = lv->high, Z = lv->released, sw = H - L, base = H;
    long after_brk = -1;
    unsigned i = 0;
    while (i < n) {
        int s = y[i], p, hit;
        if (rel[i]) {
            base = Z;
            i++;
            continue;
        }
        if (base == H) {
            p = H - s;
            hit = 2 * p > sw;
        } else {
            if (2 * s > Z + H) {
                base = H;
                i++;
                continue;
            }
            p = sw;
            hit = 10 * (Z - s) > 7 * (Z - L);
        }
        if (!hit) {
            i++;
            continue;
        }
        if (i + 10 >= n)
            break;                                 /* the record ends in this slot */
        for (;;) {                                 /* a slot: sample i is the start edge */
            unsigned start = i, val = 0, j, k;
            int prev = 0, weak = 5 * p < 4 * sw, ok = 1, nxt = 0, np = 0;
            if (lr_any(rel, start, 11, n)) {       /* the driver let go: no slot, no break */
                while (!rel[i])
                    i++;
                base = Z;
                break;
            }
            for (k = 1; k <= 10; k++) {
                int e2;
                s = y[start + k];
                if (k == 10 && prev) {             /* 2nd stop bit: may already be the next start edge */
                    np = H - s;
                    nxt = 2 * np > sw;
                    if (nxt)
                        break;
                }
                e2 = prev ? H - s : s - L;
                if (25 * (2 * e2 > sw ? 2 * e2 - sw : sw - 2 * e2) < 6 * sw)
                    weak = 1;
                if (2 * e2 > sw)                   /* past the middle: the level has changed */
                    prev ^= 1;
                if (k <= 8) {
                    val |= (unsigned)prev << (k - 1);
                } else if (k == 9 && !prev) {
                    ok = 0;
                    break;
                }
            }
            base = H;
            d->idx = (uint16_t)start;
            if (!ok && val == 0) {                 /* break: until two samples are clearly high */
                j = start + 9;
                while (j < n && !rel[j] && !(2 * y[j] > L + H && (j + 1 >= n || 2 * y[j + 1] > L + H)))
                    j++;
                if (j >= n) {
                    i = n;
                    break;
                }
                if (rel[j]) {                      /* ... or the bus was released */
                    i = j;
                    base = Z;
                    break;
                }
                dec_emit(d, EV_BREAK, (uint8_t)(j - start > 255 ? 255 : j - start));
                after_brk = (long)j;
                i = j + 1;
                break;
            }
            if (after_brk >= 0) {
                long us = ((long)start - after_brk) * 4;
                dec_emit(d, EV_MAB, (uint8_t)(us > 255 ? 255 : us));
                after_brk = -1;
            }
            if (ok && !nxt) {                      /* 1st stop bit high, 2nd not a start */
                dec_emit(d, (uint8_t)((prev ? EV_BYTE : EV_BYTE_ERR) | (weak ? EV_WEAK : 0)), (uint8_t)val);
                i = start + 11;
                if (!prev)
                    while (i < n && 2 * y[i] <= L + H && !rel[i])   /* wait for a mark */
                        i++;
                break;
            }
            dec_emit(d, (uint8_t)(EV_BYTE_ERR | (weak ? EV_WEAK : 0)), (uint8_t)val);
            if (ok) {                              /* the 2nd stop bit is the next start edge: the next slot from there */
                i = start + 10;
                p = np;
                if (i + 10 >= n) {
                    i = n;
                    break;
                }
                continue;
            }
            i = start + 9;
            while (i < n && 2 * y[i] <= L + H && !rel[i])           /* wait for a mark */
                i++;
            break;
        }
    }
}

void th_init(th_t *t)
{
    for (unsigned i = 0; i < TH_BINS; i++)
        t->bin[i] = 0;
}

void th_feed(th_t *t, int8_t sample)
{
    uint8_t b = (uint8_t)((sample + 128) >> 2);
    if (t->bin[b] < 0xFFFF)
        t->bin[b]++;
}

#define NO_CLUSTER (-32768)       /* centres span -126..126 counts; levels below 0 V are normal */

/* Centre (in counts) of the populated cluster starting at bin *from; advances *from past it. */
static int cluster(const th_t *t, unsigned *from, uint16_t min)
{
    unsigned b = *from;
    while (b < TH_BINS && t->bin[b] < min)
        b++;
    if (b >= TH_BINS)
        return NO_CLUSTER;
    unsigned peak = b;
    while (b < TH_BINS && t->bin[b] >= min) {     /* contiguous populated bins = one level */
        if (t->bin[b] > t->bin[peak])
            peak = b;
        b++;
    }
    *from = b;
    return (int)peak * 4 + 2 - 128;
}

int16_t th_estimate(const th_t *t, uint16_t nsamples)
{
    uint16_t min = nsamples / 64 ? nsamples / 64 : 1;   /* a level holds >= ~1.5% of samples */
    unsigned b = 0;
    int lo = cluster(t, &b, min);
    int hi = cluster(t, &b, min);
    if (lo == NO_CLUSTER || hi == NO_CLUSTER)
        return -32768;
    return (int16_t)((lo + hi) / 2);
}

int th_range(const th_t *t, uint16_t nsamples, int *lo, int *hi)
{
    uint16_t min = nsamples / 64 ? nsamples / 64 : 1;
    unsigned b = 0;
    int c = cluster(t, &b, min), last = c;
    *lo = c;
    while ((c = cluster(t, &b, min)) != NO_CLUSTER)
        last = c;
    *hi = last;
    return *lo != NO_CLUSTER && last != *lo;
}

unsigned th_span(const th_t *t)
{
    int lo = -1, hi = -1;
    for (int b = 0; b < TH_BINS; b++)
        if (t->bin[b] >= 2) {
            if (lo < 0)
                lo = b;
            hi = b;
        }
    return lo < 0 ? 0 : (unsigned)(hi - lo + 1);
}

void slice_init(slice_t *s, int thresh, int half_band, unsigned minrun)
{
    s->lo = (int16_t)(thresh - half_band);
    s->hi = (int16_t)(thresh + half_band + 1);    /* half_band 0: same as "sample > thresh" */
    s->pend = 0;
    s->minrun = (uint8_t)(minrun ? minrun : 1);
    s->level = 2;
    s->drops = 0;
    s->far = 0;
}

int slice_feed(slice_t *s, int sample)
{
    if (s->level > 1) {                            /* first sample: nearest side of the band */
        s->level = (uint8_t)(sample * 2 > s->lo + s->hi);
        return s->level;
    }
    /* (step 48) the samples past the threshold count, and one of them must be past the band: a sample in the band on the
     * new side neither cancels the change nor makes it alone. (Before, only samples past the band counted and one in
     * the band cancelled: a weak transmitter's start bit with one noisy sample was found late.) */
    int thr2 = s->lo + s->hi;                      /* twice the threshold, plus one */
    int past = s->level ? sample * 2 < thr2 : sample * 2 > thr2;
    if (!past) {
        if (s->pend && s->far && s->drops < 255)   /* a pulse past the band, shorter than minrun: dropped, a glitch */
            s->drops++;
        s->pend = 0;
        s->far = 0;
    } else {
        s->far |= (uint8_t)(s->level ? sample <= s->lo : sample >= s->hi);
        if (++s->pend >= s->minrun && s->far) {
            s->level ^= 1;
            s->pend = 0;
            s->far = 0;
        }
    }
    return s->level;
}

void ab_init(ab_t *a, int16_t thresh)
{
    uint8_t *p = (uint8_t *)a;
    for (unsigned i = 0; i < sizeof *a; i++)
        p[i] = 0;
    a->thresh = thresh;
    a->last = 2;                                   /* unknown: the first run is partial */
}

void ab_feed(ab_t *a, int8_t sample)
{
    uint8_t level = sample > a->thresh;
    if (level == a->last) {
        if (a->run < 0xFFFF)
            a->run++;
        return;
    }
    if (a->last != 2 && a->run < AB_MAX_RUN && a->hist[a->run] < 255)
        a->hist[a->run]++;
    a->last = level;
    a->run = 1;
}

/* The shortest run seen at least twice is about one bit. Refine by finding the period near it
 * that makes every run length closest to a whole number of bits. */
uint16_t ab_estimate_q8(const ab_t *a)
{
    /* Shortest common run = about one bit. Runs of 1 sample are glitches, and on a noisy idle
     * bus a few 2-3 sample runs appear too, so a candidate must hold >= 1/16 of all runs. */
    uint32_t total = 0;
    for (unsigned L = 2; L < AB_MAX_RUN; L++)
        total += a->hist[L];
    unsigned need = total / 16 > 2 ? total / 16 : 2;
    unsigned m = 0;
    for (unsigned L = 2; L < AB_MAX_RUN; L++)
        if (a->hist[L] >= need) {
            m = L;
            break;
        }
    if (!m)
        return 0;

    uint32_t best_cost = 0xFFFFFFFF;
    uint16_t best = 0;
    /* up to 1.5 m: jitter can make m one sample short; 2 m (a harmonic) stays out of reach */
    for (uint32_t p = (m << 8) * 3 / 4; p <= (m << 8) * 3 / 2; p += 4) {
        uint32_t cost = 0;
        for (unsigned L = 2; L < AB_MAX_RUN; L++) {
            if (!a->hist[L])
                continue;
            uint32_t r = ((uint32_t)L << 16) / p;  /* run length in bits, 8.8 */
            uint32_t frac = r & 0xFF;
            uint32_t err = frac < 128 ? frac : 256 - frac;
            cost += err * a->hist[L];
        }
        if (cost < best_cost) {
            best_cost = cost;
            best = (uint16_t)p;
        }
    }
    return best;
}
