/* Packet views over the decoder's event list: RDM (E1.20), DMX512 and raw bytes.
 * Pure C, no firmware dependencies: builds for the scope and for the host tests (fw/test).
 * Text is produced one overlay line at a time into a small caller buffer, or streamed to a
 * putc callback for the serial port, so no large buffers are needed.
 * The list is read through ev_count / ev_type / ev_val (decoder.h) only: the short list of dec_t
 * and the long one give the same packets, and a packet may be as long as the list.
 */
#ifndef PACKETS_H
#define PACKETS_H

#include <stdint.h>
#include "decoder.h"

/* a packet = the bytes between two BREAKs (or before the first BREAK) */
typedef struct {
    uint16_t first;                /* index of the first byte event */
    uint16_t n;                    /* number of byte events */
    uint16_t errs;                 /* framing errors among them */
    uint16_t weak;                 /* bytes among them that a low-rate decoder flagged uncertain: shown with '?', never an error */
    uint8_t  brk;                  /* 1 = preceded by a BREAK */
    uint8_t  brk_bits;             /* BREAK length in bits (x 4 = us at 250 kbit/s), 255 = longer */
    uint8_t  mab_us;               /* mark after break in us at 250 kbit/s, 0 = not measured */
} pkt_t;

enum { VIEW_AUTO, VIEW_HEX, VIEW_RDM, VIEW_DMX,
       VIEW_LANE,                  /* the events as boxes under the waveform (decode_ui.c); packets as in VIEW_AUTO */
       VIEW_COUNT };
enum { PK_RAW, PK_RDM, PK_DMX, PK_DUB, PK_TEXT, PK_LIN, PK_I2C, PK_SPI, PK_CAN, PK_WS, PK_IR, PK_MODBUS };
/* hunt filters: which packet stops the hunt (or gets logged) */
enum { F_ANY, F_RDM, F_RESP, F_NACK, F_ERR, F_PID, F_UID, F_DMX, F_DISC, F_COUNT };

#define PKT_LINE 60                /* line buffer size for pkt_line() */
#define DMX_PER_LINE 10
#define DMX_PER_PAGE (DMX_PER_LINE * 3)
#define RAW_PER_LINE 12
#define RAW_PER_PAGE (RAW_PER_LINE * 3)
#define RDM_PD_FIRST 12            /* parameter data bytes on an RDM message's first page; the rest follows, RAW_PER_PAGE a page */

void     pkt_proto(int proto);                                  /* P_* (proto.h) of the event list */
unsigned pkt_count(const dec_t *d);
int      pkt_get(const dec_t *d, unsigned k, pkt_t *p);          /* 0 if there is no packet k */
/* (item 10) where packet k begins in the record: its BREAK's first sample, else its first byte's start bit; EV_NO_POS
 * without positions (the short list) or without packet k */
unsigned pkt_at(const dec_t *d, unsigned k);
int      pkt_kind(const dec_t *d, const pkt_t *p, int view);    /* PK_*, as shown in this view */
unsigned pkt_pages(const dec_t *d, const pkt_t *p, int view);
/* Overlay line `line` (0..3) of packet k, page `page`; 0 if the line is empty / absent. Line 0 says
 * where the page is in the packet: DMX "slots 241-270 of 512", RDM from its second page on
 * "RDM PD 13-48 of 231", every other packet of more than one page "p2/8". */
int      pkt_line(const dec_t *d, unsigned k, unsigned page, int view, unsigned line, char *buf);
#define PKT_HEAD 0xFFFFu           /* as `page` with line 0: the line for the whole packet, without a page in it
                                    * ("1/1 DMX  512 slots  brk 100 mab 12", "1/1 no BREAK, 2048 bytes") */
/* One summary line for packet k (no newline) streamed to put(). */
void     pkt_emit(const dec_t *d, unsigned k, void (*put)(int));
/* ---- a packet as the packet log keeps it (decode_ui.c): 8 bytes, and its two texts ------------- */
enum { LK_RAW, LK_DMX, LK_SC, LK_RDM, LK_RDM_RESP, LK_DUB, LK_OTHER };
#define LK_KIND   0x0F             /* plog_t.kind: LK_* */
#define LK_RESP   0x30             /* ... an RDM response's type: 0 ACK, 1 TIMER, 2 NACK, 3 OVERFLOW */
#define LK_CUT    0x40             /* ... an RDM message that the capture does not hold to its end */
#define LK_SUM    0x80             /* ... a checksum that does not fit (and no uncertain byte to blame) */
typedef struct {
    uint16_t n;                    /* bytes; DMX and other start codes: slots */
    uint16_t pid;                  /* RDM: the parameter */
    uint8_t  kind;                 /* LK_* and the flags above */
    uint8_t  b;                    /* DMX / SC: the start code; RDM: the command class; LK_OTHER: P_* */
    uint8_t  errs, weak;           /* framing errors and uncertain bytes among them, 255 = that or more */
} plog_t;
#define PLOG_TEXT 44               /* buffer for plog_summary */
#define PLOG_RES  12               /* buffer for plog_result */
int      pkt_log(const dec_t *d, unsigned k, plog_t *e);         /* 0 if there is no packet k */
/* "DMX 512 slots, start 00", "SC 17, 24 slots", "RDM GET DEVICE_INFO", "RDM ACK, 19 bytes",
 * "RDM discovery reply", "raw 12 bytes" (no BREAK in front), "UART 12 bytes" */
void     plog_summary(const plog_t *e, char *out);
/* "ok", "framing 3", "checksum", "cut", "unsure 2" (the first that applies); with `sep` ':' the count
 * is joined to its word: "framing:3". Returns 1 for a bad packet: framing errors or a wrong checksum. */
int      plog_result(const plog_t *e, char *out, char sep);
/* ---- for the lane under the waveform (decode_ui.c) -------------------------------------------- */
/* The packet that event `ev` belongs to (one of its bytes, or the BREAK / mark in front of them) into
 * *p; returns its number, -1 if there is none. */
int      pkt_of(const dec_t *d, unsigned ev, pkt_t *p);
#define PKT_FIELD 20               /* buffer for pkt_field */
/* The field of packet p that begins at its byte j: its short name into out ("start", "sub", "len 24",
 * "to 7FF2:00000045", "from ...", "tn", "port" / "ACK", "msgs", "subdev", "GET", "PID 0060", "pdl 2",
 * "data", "sum" for RDM; "sc" and the slot's number for DMX) and the number of bytes it has. 0 = no
 * field begins there (inside one, or a packet without named fields). */
unsigned pkt_field(const dec_t *d, const pkt_t *p, unsigned j, char *out);
const char *view_name(int view);
const char *filter_name(int filter);
int      pkt_rdm_cs(const dec_t *d, const pkt_t *p);             /* 1 OK, 0 bad, -1 incomplete */
/* 1 if packet k passes `filter` (pid / uid used by F_PID / F_UID) */
int      pkt_match(const dec_t *d, unsigned k, int filter, unsigned pid, const uint8_t uid[6]);
/* take PID and the device's UID from RDM packet k; 0 if it is not RDM */
int      pkt_learn(const dec_t *d, unsigned k, uint16_t *pid, uint8_t uid[6]);

#endif
