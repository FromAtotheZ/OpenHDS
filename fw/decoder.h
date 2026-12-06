/* Streaming UART / RS485 / DMX decoder for the HDS2202S firmware patch.
 *
 * Fed one signed 8-bit ADC sample at a time (as read from the FPGA sample FIFO), so it needs
 * no sample buffer. Pure C, no firmware dependencies: the same file builds for the scope and
 * for the host unit test (fw/test).
 */
#ifndef DECODER_H
#define DECODER_H

#include <stddef.h>
#include <stdint.h>

#define DEC_MAX_EVENTS 232         /* the short list: 8000 samples hold <= 242 frames at 3 samples/bit (more are counted as lost); multiple of 4 */

enum { EV_BYTE = 0, EV_BYTE_ERR = 1, EV_BREAK = 2, EV_MAB = 3 };
/* EV_BREAK value = length in bits; EV_MAB value = mark-after-break in quarter bits (= us at
 * 250 kbit/s), emitted just before the first frame after a BREAK; both saturate at 255. */

/* ---- the event list of a decode: two stores, one way to read them -----------------------------
 * The short list is part of dec_t: DEC_MAX_EVENTS events, packed, without positions. It is what a
 * decode fills unless the caller lends memory for the long list (dec_long, after dec_init): events
 * of 4 bytes, each with the sample it began at:
 *   byte            the first sample of its start bit
 *   EV_BREAK        its first sample
 *   EV_MAB          the first sample of the start bit that ends the mark
 *   other protocols (proto.c)  the sample that completed the event
 * Readers use ev_count / ev_type / ev_val / ev_pos / ev_lost / ev_room and nothing else, so they
 * work on either. The lender answers for the memory: when it is gone the list must not be read
 * (decode_ui.c checks before every use). */
typedef struct {
    uint16_t pos;                  /* sample index in the record */
    uint8_t  val;
    uint8_t  type;                 /* EV_* in bits 0-1; bit 2 = EV_WEAK; the other bits are 0 */
} ev_t;
#define EV_WEAK 4u                 /* a byte a low-rate decoder decided on weak evidence: its value may be wrong (long list only) */
#define EV_NO_POS 0xFFFFu          /* ev_pos of an event of the short list */
#define DEC_SYNCED 2u               /* dec_t.need_idle bit 1 */
#define DEC_PERR 4u                 /* dec_t.need_idle bit 2: a parity error in the current frame */
#define DEC_GAPS 8u                 /* dec_t.need_idle bit 3, set after dec_init (Modbus RTU, step 51): a start bit after a
                                     * silence of 3.5 characters or more begins a frame - an EV_BREAK of value 0 in front */

typedef struct __attribute__((packed)) {    /* (packed: it lies over the short list's bytes and must not move them) */
    ev_t    *ev;
    uint16_t n;                    /* events in the list */
    uint16_t max;                  /* events it has room for */
    uint16_t lost;                 /* events dropped because it was full (saturates) */
    uint8_t  tag;                  /* the lender's: decode_ui.c keeps the generation of the freed area here */
} ev_long_t;

typedef struct {
    /* configuration */
    int16_t  thresh;               /* sample > thresh reads as mark (1) */
    uint16_t spb_q8;               /* samples per bit, 8.8 fixed point */
    uint8_t  data_bits;            /* usually 8 */
    uint8_t  stop_bits;            /* DMX/RDM: 2 */
    /* state */
    uint16_t idx;                  /* index of the next sample to arrive */
    uint16_t idle_run;             /* consecutive mark samples while idle */
    uint16_t start;                /* start sample of the current frame / break */
    int32_t  next_q8;              /* position of the next bit centre, 8.8 fixed point */
    uint8_t  hist;                 /* last 3 levels, bit 0 = newest */
    uint8_t  state;
    uint8_t  bit;                  /* bit number within the frame, 0 = start bit */
    uint8_t  value;
    uint8_t  all_low;
    uint8_t  need_idle;            /* bit 0: after an error, wait for a full idle bit before a start; bit 1 (DEC_SYNCED):
                                    * the line has been idle for a whole frame, or a BREAK was seen - before that a
                                    * byte may be framed on a data edge and carries EV_WEAK (the long list); bit 2
                                    * (DEC_PERR): a parity error in the current frame */
    uint8_t  nev;                  /* events in the short list */
    uint8_t  lost;                 /* events dropped because the short list was full (saturates) */
    union {
        /* the short list, packed: value = byte value, or for EV_BREAK the length in bits (max 255);
         * type = 2 bits per event (EV_*), event i in bits 2*(i%4) of typ[i/4] */
        struct {
            uint8_t val[DEC_MAX_EVENTS];
            uint8_t typ[DEC_MAX_EVENTS / 4];
        };
        ev_long_t ll;              /* the long list, while use_ll is set */
    };
    uint8_t  after_brk;            /* a BREAK ended and no frame has started since */
    uint8_t  parity;               /* 0 none, 1 even, 2 odd (set after dec_init) */
    uint8_t  invert;               /* 1 = idle low (inverted line) */
    uint8_t  glitch;               /* glitches: starts that were no start bit at their middle, and (uart_pass adds them) the
                                    * slicer's dropped pulses; saturates at 255. (Was the parity flag: now DEC_PERR) */
    uint8_t  use_ll;               /* 1 = the events are in the long list (dec_long) */
    uint8_t  lag;                  /* samples the input is late (a slicer in front): taken off the positions (set after dec_init) */
} dec_t;

/* the two new bytes are what was padding: the short list and everything before it stay where they were */
_Static_assert(sizeof(dec_t) == 320 && offsetof(dec_t, val) == 24 && offsetof(dec_t, typ) == 24 + DEC_MAX_EVENTS &&
               offsetof(dec_t, after_brk) == 24 + DEC_MAX_EVENTS + DEC_MAX_EVENTS / 4 && sizeof(ev_t) == 4, "dec_t layout");

static inline unsigned dec_type(const dec_t *d, unsigned i)     /* (the short list) */
{
    return (d->typ[i >> 2] >> ((i & 3) * 2)) & 3;
}

static inline unsigned ev_count(const dec_t *d)
{
    return d->use_ll ? d->ll.n : d->nev;
}

static inline unsigned ev_type(const dec_t *d, unsigned i)     /* EV_* */
{
    return d->use_ll ? d->ll.ev[i].type & 3u : dec_type(d, i);
}

static inline unsigned ev_weak(const dec_t *d, unsigned i)     /* 1 = flagged uncertain (the short list has no such flag) */
{
    return d->use_ll ? (d->ll.ev[i].type >> 2) & 1u : 0;
}

static inline unsigned ev_val(const dec_t *d, unsigned i)
{
    return d->use_ll ? d->ll.ev[i].val : d->val[i];
}

static inline unsigned ev_pos(const dec_t *d, unsigned i)      /* sample index, EV_NO_POS if the list has none */
{
    return d->use_ll ? d->ll.ev[i].pos : EV_NO_POS;
}

static inline unsigned ev_lost(const dec_t *d)                 /* events that found the list full */
{
    return d->use_ll ? d->ll.lost : d->lost;
}

static inline unsigned ev_room(const dec_t *d)                 /* events the list can hold */
{
    return d->use_ll ? d->ll.max : DEC_MAX_EVENTS;
}

/* Auto-baud: histogram of run lengths (samples between level changes). */
#define AB_MAX_RUN 64

typedef struct {
    int16_t  thresh;
    uint8_t  last;
    uint16_t run;
    uint8_t  hist[AB_MAX_RUN];
} ab_t;

/* Threshold finder: coarse histogram of sample values (4 counts per bin). The threshold is
 * midway between the lowest level cluster (space) and the next one above it, which is idle on
 * an RS485 bus whose released line floats mid-way, or mark on a plain UART. 128 bytes; can
 * share memory with dec_t.ev since it's only needed before decoding. */
#define TH_BINS 64

typedef struct {
    uint16_t bin[TH_BINS];
} th_t;

void     th_init(th_t *t);
void     th_feed(th_t *t, int8_t sample);
int16_t  th_estimate(const th_t *t, uint16_t nsamples);   /* -32768 if no second level found */
/* lowest and highest level cluster (counts); 0 if there are not two */
int      th_range(const th_t *t, uint16_t nsamples, int *lo, int *hi);
/* how far the samples spread: bins (4 counts each) from the lowest to the highest one that holds
 * at least two samples, both included; 0 if there is none. A flat line with noise covers 1 to 3. */
unsigned th_span(const th_t *t);

/* Slicer in front of the bit decoders: a hysteresis band around the threshold and a minimum pulse length.
 * A level changes after `minrun` samples in a row on the other side of the threshold, at least one of
 * them past the band (since step 48: before, all of them had to be past the band, and a sample in the
 * band cancelled the change); a shorter run past the band is dropped (a glitch, counted), one that
 * stays in the band is noise. The output lags the input by minrun - 1 samples on every edge alike, so
 * pulse widths are kept. */
typedef struct {
    int16_t  lo, hi;               /* 1 -> 0 at or below lo, 0 -> 1 at or above hi */
    uint16_t pend;                 /* samples the other level has lasted */
    uint8_t  minrun;
    uint8_t  level;                /* 0 / 1; 2 = no sample yet */
    uint8_t  drops;                /* pulses dropped for being shorter than minrun (glitches), saturates at 255 */
    uint8_t  far;                  /* a sample of the pending run was past the band */
} slice_t;

void     slice_init(slice_t *s, int thresh, int half_band, unsigned minrun);
int      slice_feed(slice_t *s, int sample);              /* the cleaned level, 0 or 1 */

/* Differential sample CH1 - CH2 in CH1 codes around 0 V: each channel relative to its zero line,
 * CH2 scaled by its V/div over CH1's (kb_q8 = ratio * 256); saturates like an ADC code. */
static inline int diff_sample(int a, int b, int za, int zb, int kb_q8)
{
    int d = ((a - za) * 256 - (b - zb) * kb_q8) / 256;
    return d > 127 ? 127 : d < -128 ? -128 : d;
}

void     dec_init(dec_t *d, int16_t thresh, uint16_t spb_q8, uint8_t data_bits, uint8_t stop_bits);
void     dec_feed(dec_t *d, int8_t sample);
/* Right after dec_init: the events of this decode go to mem[0 .. max) instead of the short list */
void     dec_long(dec_t *d, ev_t *mem, unsigned max, unsigned tag);
/* append an event at the sample being fed (other protocols: proto.c counts the samples in d->idx) */
void     dec_emit(dec_t *d, uint8_t type, uint8_t value);

/* ---- 250 kbit/s (DMX512 / RDM: 8 data bits, 2 stop bits) from 2 samples per bit and from 1 ----
 * Ports of amp2_decode and mid1_decode of desktop/scopedecode/decoders.py (experiments/low_rate/
 * lowrate.py; what each can and cannot do: analysis/low_rate_decode.md), with their level search
 * (levels.py peak_levels, released_mask). Whole numbers only, compared as the reference compares its
 * floating-point values; fw/test/test_lowrate.c holds them to the reference's events on the captures.
 * They work on the record in memory: y[0 .. n) are the samples with mark high (an inverted line
 * flipped first: lr_flip), rel[0 .. n) is a byte per sample for lr_levels and lr_released to work in.
 * Events go to d (after dec_init, and dec_long for positions and the uncertain flag): the same types
 * as dec_feed's, EV_BREAK in bits, EV_MAB in microseconds; a byte decided on weak evidence carries
 * EV_WEAK. Nothing is emitted for a slot or a break that the record ends in. */
typedef struct {
    int16_t low, high;             /* the driven levels: space, mark */
    int16_t released;              /* a released RS-485 bus, between the two (has_rel) */
    int16_t mark_thr;              /* above it a stop bit or a resting line is a mark */
    uint8_t has_rel;
} lr_levels_t;

void     lr_flip(int8_t *y, unsigned n);                                                 /* y = min(-y, 127) */
int      lr_levels(const int8_t *y, unsigned n, uint8_t *rel, th_t *work, lr_levels_t *lv);   /* 0 = no two levels; work: a histogram to count in */
void     lr_released(const int8_t *y, unsigned n, const lr_levels_t *lv, uint8_t *rel);  /* rel[i] = 1: nobody drives the bus */
void     lr_amp2(dec_t *d, const int8_t *y, const uint8_t *rel, unsigned n, const lr_levels_t *lv);
void     lr_mid1(dec_t *d, const int8_t *y, const uint8_t *rel, unsigned n, const lr_levels_t *lv);

void     ab_init(ab_t *a, int16_t thresh);
void     ab_feed(ab_t *a, int8_t sample);
uint16_t ab_estimate_q8(const ab_t *a);   /* samples per bit (8.8), 0 if not enough edges */

#endif
