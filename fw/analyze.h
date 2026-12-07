/* Analysis modes on the stopped capture (fw/analyze.c). They follow the decoders in the Mode list
 * and run like a decode: once on the capture on screen, or on every capture while hunting.
 *   Meas  timing and shape of the decode channel (and the other one if it is on): frequency,
 *         period, duty, +width, rise / fall time, overshoot / preshoot, CH1 -> CH2 delay and
 *         phase, min..max over the captures of a run
 *   Math  CH1-CH2, CH1+CH2 or the average of the decode channel, drawn as reference trace R4
 *   FFT   spectrum of the decode channel (Hann or rectangular window), drawn as R4
 *   Mask  pass / fail of each capture against an envelope learnt from one capture (Learn key),
 *         drawn as R4; the hunt stops at the first failing capture (logs failures with Log On)
 *   Pulse the software pulse trigger: Learn takes the shortest and longest high and low time and
 *         the two levels from a good capture; the hunt then stops at the first capture with a time
 *         shorter or longer than that by more than an eighth (and 1.5 samples), or with a runt (a
 *         pulse that leaves one level by a quarter of the swing and comes back without reaching
 *         the other). Options: Any, Short, Long, Runt. Draws nothing into R4.
 * plus a DMX / RDM test signal for the built-in generator (SCPI :DECode GEN).
 *
 * State lives in a caller-provided block (the decoder's event arrays, unused meanwhile); larger
 * work buffers in the firmware's FIL sector buffer while no file is open.
 */
#ifndef ANALYZE_H
#define ANALYZE_H

#include <stdint.h>
#include "proto.h"

enum { M_MEAS = P_COUNT, M_MATH, M_FFT, M_MASK, M_PULSE, M_END };
#define ANA_STATE_SIZE 288           /* bytes the caller provides, 4-byte aligned */
#define ANA_LINES 8                  /* lines ana_line can have: 0 .. 7 (FFT: its five peaks from line 3 on) */

typedef void (*feed_fn)(void *ctx, int8_t s);
typedef void (*feed2_fn)(void *ctx, int8_t a, int8_t b);
/* decode_ui.c: one readout pass over the first n samples of the stopped acquisition */
uint32_t fifo_read(int ch, uint32_t n, feed_fn feed, void *ctx);
uint32_t fifo_read2(uint32_t n, feed2_fn feed, void *ctx);      /* CH1 and CH2 interleaved */

void        ana_reset(void *st);                                 /* clear results and statistics */
/* analyse the capture (n samples at rate Sa/s, decode channel ch); 1 = stop the hunt */
int         ana_run(void *st, int mode, int opt, int ch, uint32_t n, uint32_t rate);
/* overlay / report line 0..3 into out (PKT_LINE bytes); 0 = nothing on that line */
int         ana_line(const void *st, int mode, int opt, int ch, unsigned line, char *out);
int         ana_learn(void *st, int opt, int ch, uint32_t n);    /* Mask: envelope; 0 = failed */
int         ana_learn_pulse(void *st, int ch, uint32_t n, uint32_t rate);   /* Pulse: the limits; 0 = failed */
void        ana_ref_off(void);                                   /* hide R4 again */
const char *ana_name(int mode);
const char *ana_opt(int mode, int opt);                          /* option label */
int         ana_opts(int mode);                                  /* number of options (>= 1) */
void        gen_signal(int kind);                                /* GEN_* */
/* (step 53) a waveform from the PC: gen_clear, then gen_run per run (returns the new table position), then gen_play:
 * the rest of the table at `code`, one table sample per `ns` nanoseconds (the caller checks 40 .. 1000000) */
void        gen_clear(void);
unsigned    gen_run(unsigned at, unsigned code, unsigned n);
void        gen_play(unsigned at, unsigned code, uint32_t ns);
int         ana_vratio_q8(void);                                 /* CH2 V/div / CH1 V/div, x256 */
/* Where sample i of the record is on screen, in 1/16 of a plot column from the left edge of column
 * 0, by the firmware's window (first sample, samples per column); limited to +-32000. The plot has
 * columns 0..299. -32768 if the window's values are not usable. */
int         ana_col16(int32_t i);
/* (item 10) The trigger's sample index in the record: depth / 2 - K - offset x samples per division, K = 64 at 8K and
 * 48 at 4K (measured on an HDS2202S, 2026-12-06: analysis/NOTES.md "Trigger position in the true record"); offset =
 * hpos / 25 divisions (FW_HPOS), samples per division = rate x the time base named by `tb` ("500us", "1.0ms", "5.0ns",
 * "1.0s"). ANA_NO_TRIG for a name it cannot read, a rate of 0 or an index past +-2^31. */
#define ANA_NO_TRIG INT32_MIN
int32_t     ana_trig_index(uint32_t depth, uint32_t rate, const char *tb, int32_t hpos);

enum { GEN_OFF, GEN_DMX, GEN_RDM, GEN_INV };                     /* INV: the DMX frame upside down */

#endif
