#include "proto.h"

/* ---- I2C (SCL, SDA) --------------------------------------------------------------------------- */

static void i2c_feed(proto_t *p, dec_t *d, uint8_t scl, uint8_t sda)
{
    if (scl && p->i2c.scl) {                       /* SCL high: SDA edges are START / STOP */
        if (p->i2c.sda && !sda) {
            dec_emit(d, EV_BREAK, p->i2c.inframe); /* 1 = repeated START */
            p->i2c.inframe = 1;
            p->i2c.bits = 0;
            p->i2c.byte = 0;
        } else if (!p->i2c.sda && sda && p->i2c.inframe) {
            if (p->i2c.bits > 1)                   /* one SCL rise always precedes a STOP */
                dec_emit(d, EV_BYTE_ERR, p->i2c.byte);
            dec_emit(d, EV_MAB, 0);
            p->i2c.inframe = 0;
        }
    } else if (scl && !p->i2c.scl && p->i2c.inframe) {    /* SCL rising: sample SDA */
        if (p->i2c.bits < 8) {
            p->i2c.byte = (uint8_t)(p->i2c.byte << 1 | sda);
            p->i2c.bits++;
        } else {                                   /* 9th clock: ACK (SDA low) / NACK */
            dec_emit(d, sda ? EV_BYTE_ERR : EV_BYTE, p->i2c.byte);
            p->i2c.bits = 0;
            p->i2c.byte = 0;
        }
    }
    p->i2c.scl = scl;
    p->i2c.sda = sda;
}

/* ---- SPI mode 0 (CLK, MOSI): sample on the rising edge, MSB first --------------------------- */

static void spi_feed(proto_t *p, dec_t *d, uint8_t clk, uint8_t mosi)
{
    p->spi.idle++;
    if (clk && !p->spi.clk) {
        if (!p->spi.started || (p->spi.period && p->spi.idle > 8 * p->spi.period)) {
            if (p->spi.bits)                       /* partial byte before the gap */
                dec_emit(d, EV_BYTE_ERR, p->spi.byte);
            dec_emit(d, EV_BREAK, 0);
            p->spi.bits = 0;
            p->spi.byte = 0;
            p->spi.started = 1;
        } else {
            p->spi.period = p->spi.idle;
        }
        p->spi.idle = 0;
        p->spi.byte = (uint8_t)(p->spi.byte << 1 | mosi);
        if (++p->spi.bits == 8) {
            dec_emit(d, EV_BYTE, p->spi.byte);
            p->spi.bits = 0;
            p->spi.byte = 0;
        }
    }
    p->spi.clk = clk;
}

/* ---- CAN (level 0 = dominant) --------------------------------------------------------------- */

enum { CF_SOF, CF_ID, CF_RTR1, CF_IDE, CF_IDEXT, CF_RTR2, CF_R1, CF_R0, CF_DLC, CF_DATA, CF_CRC,
       CF_CRCDEL, CF_ACK, CF_ACKDEL };

static void can_end(proto_t *p, dec_t *d, uint8_t status)
{
    uint32_t id = p->can.id;
    dec_emit(d, EV_BREAK, (uint8_t)(p->can.ext | p->can.rtr << 1));
    if (p->can.ext) {
        dec_emit(d, EV_BYTE, (uint8_t)(id >> 24));
        dec_emit(d, EV_BYTE, (uint8_t)(id >> 16));
    }
    dec_emit(d, EV_BYTE, (uint8_t)(id >> 8));
    dec_emit(d, EV_BYTE, (uint8_t)id);
    dec_emit(d, EV_BYTE, p->can.dlc);
    for (unsigned i = 0; i < p->can.nbytes; i++)
        dec_emit(d, EV_BYTE, p->can.data[i]);
    dec_emit(d, EV_MAB, status);
    p->can.state = 0;
    p->can.idle = 0;
}

static void can_bit(proto_t *p, dec_t *d, uint8_t bit)
{
    if (p->can.field < CF_CRCDEL) {                /* bit stuffing from SOF through the CRC */
        if (p->can.run == 5) {
            if (bit == p->can.last) {              /* six equal bits: stuff error */
                can_end(p, d, 4);
                return;
            }
            p->can.last = bit;
            p->can.run = 1;
            return;                                /* stuff bit: not part of the frame */
        }
        if (p->can.field == CF_SOF || bit != p->can.last) {
            p->can.last = bit;
            p->can.run = 1;
        } else {
            p->can.run++;
        }
        if (p->can.field < CF_CRC) {               /* CRC-15 over SOF .. data */
            unsigned nxt = bit ^ ((p->can.crc >> 14) & 1u);
            p->can.crc = (uint16_t)((p->can.crc << 1) & 0x7FFF);
            if (nxt)
                p->can.crc ^= 0x4599;
        }
    }
    switch (p->can.field) {
    case CF_SOF:
        p->can.field = CF_ID;
        break;
    case CF_ID:
        p->can.id = p->can.id << 1 | bit;
        if (++p->can.field_n == 11) {
            p->can.field = CF_RTR1;
            p->can.field_n = 0;
        }
        break;
    case CF_RTR1:
        p->can.rtr = bit;                          /* SRR if the frame turns out extended */
        p->can.field = CF_IDE;
        break;
    case CF_IDE:
        p->can.ext = bit;
        p->can.field = bit ? CF_IDEXT : CF_R0;
        break;
    case CF_IDEXT:
        p->can.id = p->can.id << 1 | bit;
        if (++p->can.field_n == 18) {
            p->can.field = CF_RTR2;
            p->can.field_n = 0;
        }
        break;
    case CF_RTR2:
        p->can.rtr = bit;
        p->can.field = CF_R1;
        break;
    case CF_R1:
        p->can.field = CF_R0;
        break;
    case CF_R0:
        p->can.field = CF_DLC;
        break;
    case CF_DLC:
        p->can.dlc = (uint8_t)(p->can.dlc << 1 | bit);
        if (++p->can.field_n == 4) {
            unsigned n = p->can.rtr ? 0 : (p->can.dlc > 8 ? 8 : p->can.dlc);
            p->can.nb = (uint8_t)n;
            p->can.field = n ? CF_DATA : CF_CRC;
            p->can.field_n = 0;
        }
        break;
    case CF_DATA:
        p->can.acc = p->can.acc << 1 | bit;
        if (++p->can.field_n % 8 == 0) {
            p->can.data[p->can.nbytes++] = (uint8_t)p->can.acc;
            if (p->can.nbytes == p->can.nb) {
                p->can.field = CF_CRC;
                p->can.field_n = 0;
            }
        }
        break;
    case CF_CRC:
        p->can.crc_rx = (uint16_t)(p->can.crc_rx << 1 | bit);
        if (++p->can.field_n == 15)
            p->can.field = CF_CRCDEL;
        break;
    case CF_CRCDEL:
        p->can.field = CF_ACK;
        break;
    case CF_ACK:
        p->can.ack = !bit;
        p->can.field = CF_ACKDEL;
        break;
    default:                                       /* ACK delimiter: frame complete */
        can_end(p, d, (uint8_t)((p->can.crc == p->can.crc_rx) | p->can.ack << 1));
        break;
    }
}

static void can_feed(proto_t *p, dec_t *d, uint8_t lvl)
{
    uint32_t i = p->can.i++;
    uint8_t edge = p->can.bitlvl && !lvl;          /* recessive -> dominant */
    p->can.bitlvl = lvl;
    if (!p->can.state) {                           /* bus idle: wait for SOF after >= 7 bits */
        if (lvl) {
            p->can.idle++;
            return;
        }
        if (edge && (p->can.idle << 8) >= 7u * p->can.spb_q8) {
            uint16_t spb = p->can.spb_q8;
            uint8_t *z = (uint8_t *)&p->can;
            for (unsigned k = 0; k < sizeof p->can; k++)
                z[k] = 0;
            p->can.spb_q8 = spb;
            p->can.i = i + 1;
            p->can.state = 1;
            p->can.next_q8 = (i << 8) - 128 + (spb >> 1) + (spb >> 2);
        } else {
            p->can.idle = 0;
            return;
        }
    } else if (edge) {                             /* resynchronise on every falling edge; the bit is sampled at 75 % of it (a
                                                    * recessive edge is slow and may cross the threshold late: 2026-12-06) */
        p->can.next_q8 = (i << 8) - 128 + (p->can.spb_q8 >> 1) + (p->can.spb_q8 >> 2);
    }
    if (i == (p->can.next_q8 + 128) >> 8) {
        p->can.next_q8 += p->can.spb_q8;
        can_bit(p, d, lvl);
    }
}

/* ---- WS2812 (high-pulse width: > 0.6 us = 1; a new frame after a reset gap of 50 us) ---------------------------------
 * A 0 is 0.25 .. 0.55 us high, a 1 0.65 .. 0.95 us: a high time between the two is neither, and its byte carries EV_WEAK
 * (the "?", long list only; 2026-12-06, from the OpenOSC comparison). */

static void ws_feed(proto_t *p, dec_t *d, uint8_t lvl)
{
    if (lvl == p->ws.lvl) {
        p->ws.run++;
        return;
    }
    if (lvl) {                                     /* rising: after a reset gap a new frame starts */
        if (!p->ws.started || p->ws.run >= p->ws.gap) {
            dec_emit(d, EV_BREAK, 0);
            p->ws.bits = 0;
            p->ws.byte = 0;
            p->ws.weak = 0;
            p->ws.started = 1;
        }
    } else if (p->ws.started) {                    /* falling: the high pulse was one bit */
        p->ws.byte = (uint8_t)(p->ws.byte << 1 | (p->ws.run >= p->ws.one_min));
        p->ws.weak |= (uint8_t)(p->ws.run > p->ws.amb_lo && p->ws.run < p->ws.amb_hi);
        if (++p->ws.bits == 8) {
            dec_emit(d, (uint8_t)(EV_BYTE | (p->ws.weak ? EV_WEAK : 0)), p->ws.byte);
            p->ws.bits = 0;
            p->ws.byte = 0;
            p->ws.weak = 0;
        }
    }
    p->ws.lvl = lvl;
    p->ws.run = 1;
}

/* ---- NEC IR (receiver output: low = carrier burst) ------------------------------------------ */

enum { IR_WAIT, IR_LEADER, IR_DATA };

static int in(uint32_t v, uint32_t lo, uint32_t hi)
{
    return v >= lo && v <= hi;
}

static void ir_feed(proto_t *p, dec_t *d, uint8_t lvl)
{
    if (lvl == p->ir.lvl) {
        p->ir.run++;
        return;
    }
    uint32_t us = (p->ir.run * p->ir.us_q16) >> 8;  /* us_q16 holds us per sample in q8 */
    if (lvl) {                                     /* a burst (low) just ended */
        p->ir.low_us = us;
        if (in(us, 7000, 11000))
            p->ir.state = IR_LEADER;
        else if (p->ir.state == IR_DATA && !in(us, 350, 800))
            p->ir.state = IR_WAIT;
    } else if (p->ir.state == IR_LEADER) {         /* the space after the leader just ended */
        if (in(us, 3500, 5500)) {
            p->ir.state = IR_DATA;
            p->ir.bits = 0;
            p->ir.code = 0;
        } else {
            if (in(us, 1800, 2800)) {              /* repeat code */
                dec_emit(d, EV_BREAK, 1);
                dec_emit(d, EV_BYTE, 0);
            }
            p->ir.state = IR_WAIT;
        }
    } else if (p->ir.state == IR_DATA) {           /* a bit space just ended */
        if (in(us, 300, 800) || in(us, 1300, 2100)) {
            if (us > 1000)
                p->ir.code |= 1u << p->ir.bits;
            if (++p->ir.bits == 32) {
                dec_emit(d, EV_BREAK, 0);
                for (unsigned k = 0; k < 4; k++)
                    dec_emit(d, EV_BYTE, (uint8_t)(p->ir.code >> (8 * k)));
                p->ir.state = IR_WAIT;
            }
        } else {
            p->ir.state = IR_WAIT;
        }
    }
    p->ir.lvl = lvl;
    p->ir.run = 1;
}

/* ---- dispatch ---------------------------------------------------------------------------------- */

void proto_init(proto_t *p, int proto, uint32_t rate_hz, uint16_t spb_q8)
{
    uint8_t *z = (uint8_t *)p;
    for (unsigned k = 0; k < sizeof *p; k++)
        z[k] = 0;
    switch (proto) {
    case P_I2C:
        p->i2c.scl = p->i2c.sda = 1;
        break;
    case P_CAN:
        p->can.spb_q8 = spb_q8;
        p->can.bitlvl = 1;
        break;
    case P_WS2812:
        p->ws.one_min = rate_hz / 1666667u;                     /* 0.6 us */
        p->ws.gap = rate_hz / 20000u > 8 ? rate_hz / 20000u : 8; /* 50 us */
        p->ws.amb_lo = rate_hz / 1818182u;                      /* 0.55 us */
        p->ws.amb_hi = rate_hz / 1538462u;                      /* 0.65 us */
        break;
    case P_IR:
        p->ir.lvl = 1;
        p->ir.us_q16 = rate_hz ? 256000000u / rate_hz : 0;      /* us per sample, q8 */
        break;
    }
}

/* (d->idx counts the samples fed: dec_emit puts it into the events of a long list as their position) */
void proto_feed1(proto_t *p, int proto, dec_t *d, uint8_t level)
{
    if (proto == P_CAN)
        can_feed(p, d, level);
    else if (proto == P_WS2812)
        ws_feed(p, d, level);
    else if (proto == P_IR)
        ir_feed(p, d, level);
    if (d->idx < 0xFFFF)
        d->idx++;
}

void proto_feed2(proto_t *p, int proto, dec_t *d, uint8_t a, uint8_t b)
{
    if (proto == P_I2C)
        i2c_feed(p, d, a, b);
    else if (proto == P_SPI)
        spi_feed(p, d, a, b);
    if (d->idx < 0xFFFF)
        d->idx++;
}

void proto_finish(proto_t *p, int proto, dec_t *d)
{
    if (proto == P_SPI && p->spi.bits)
        dec_emit(d, EV_BYTE_ERR, p->spi.byte);
}

const char *proto_name(int proto)
{
    static const char *const n[] = {"DMX", "UART", "LIN", "I2C", "SPI", "CAN", "WS2812", "IR", "Modbus"};
    return proto >= 0 && proto < P_COUNT ? n[proto] : "?";
}

int proto_channels(int proto)
{
    return proto == P_I2C || proto == P_SPI ? 2 : 1;
}
