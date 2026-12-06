/* Decoders for protocols other than UART/DMX, writing the same event list as decoder.c.
 * Fed digital levels (thresholded and polarity-corrected by the caller). Pure C, host-testable.
 *
 * Event conventions (decoder.h types, packets.c views):
 *   I2C     EV_BREAK 0 = START, 1 = repeated START; EV_BYTE / EV_BYTE_ERR = byte ACKed / NACKed;
 *           EV_MAB 0 = STOP
 *   SPI     EV_BREAK 0 = first clock after an idle gap; EV_BYTE; EV_BYTE_ERR = partial byte at a gap
 *   CAN     EV_BREAK flags (bit0 extended, bit1 RTR) at SOF; bytes: ID (2 or 4, big-endian), DLC,
 *           data; then EV_MAB status (bit0 CRC OK, bit1 ACKed, bit2 stuff/form error)
 *   WS2812  EV_BREAK 0 after a reset gap; EV_BYTE = G, R, B, G, R, B ... (MSB first)
 *   NEC IR  EV_BREAK 0 = frame (4 bytes: address, ~address, command, ~command, LSB first),
 *           EV_BREAK 1 + one EV_BYTE 0 = repeat code
 */
#ifndef PROTO_H
#define PROTO_H

#include <stdint.h>
#include "decoder.h"

enum { P_DMX, P_UART, P_LIN, P_I2C, P_SPI, P_CAN, P_WS2812, P_IR, P_MODBUS, P_COUNT };   /* (P_MODBUS: step 51; UART bytes, frames by silence) */

typedef union {
    struct { uint8_t scl, sda, bits, byte, inframe; } i2c;
    struct { uint8_t clk, bits, byte, started; uint32_t idle, period; } spi;
    struct {
        uint8_t  state, last, run, bitlvl, ext, rtr, nb, dlc, stuff_err, nbytes;
        uint16_t crc, crc_rx;
        uint32_t idle, acc, id, next_q8, i;
        uint16_t spb_q8, field_n;
        uint8_t  field, ack;
        uint8_t  data[8];
    } can;
    struct { uint8_t lvl, bits, byte, started, weak; uint32_t run, one_min, gap, amb_lo, amb_hi; } ws;   /* weak: the byte has a
                                                                                               * high time in the ambiguous band */
    struct { uint8_t lvl, state, bits; uint32_t run, code, low_us, us_q16; } ir;
} proto_t;

/* rate_hz: sample rate; spb_q8: samples per bit (CAN), 0 = unknown */
void        proto_init(proto_t *p, int proto, uint32_t rate_hz, uint16_t spb_q8);
void        proto_feed1(proto_t *p, int proto, dec_t *d, uint8_t level);              /* CAN WS2812 IR */
void        proto_feed2(proto_t *p, int proto, dec_t *d, uint8_t a, uint8_t b);       /* I2C: SCL SDA; SPI: CLK MOSI */
void        proto_finish(proto_t *p, int proto, dec_t *d);                            /* end of the record */
const char *proto_name(int proto);
int         proto_channels(int proto);                                                /* 1 or 2 */

#endif
