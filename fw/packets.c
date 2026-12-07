#include "packets.h"
#include "proto.h"

static uint8_t g_proto;                            /* protocol the event list came from */

void pkt_proto(int proto)
{
    g_proto = (uint8_t)proto;
}

/* ---- text output: into a line buffer or to a putc callback -------------------------------- */

typedef struct {
    char *p, *end;
    void (*put)(int);
} out_t;

static void oc(out_t *o, char c)
{
    if (o->put)
        o->put(c);
    else if (o->p < o->end)
        *o->p++ = c;
}

static void os(out_t *o, const char *s)
{
    while (*s)
        oc(o, *s++);
}

static void ohex(out_t *o, unsigned v, int digits)
{
    while (digits--)
        oc(o, "0123456789ABCDEF"[(v >> (4 * digits)) & 15]);
}

static void odec(out_t *o, unsigned v, int width)       /* right-aligned in `width` columns */
{
    char t[10];
    int n = 0;
    do {
        t[n++] = (char)('0' + v % 10);
        v /= 10;
    } while (v);
    while (width-- > n)
        oc(o, ' ');
    while (n)
        oc(o, t[--n]);
}

/* ---- packets -------------------------------------------------------------------------------- */

static unsigned b(const dec_t *d, const pkt_t *p, unsigned j)
{
    return ev_val(d, p->first + j);
}

/* One walk through the list: stops behind packet k with *p filled in and returns k + 1; with no
 * packet k it returns how many there are. */
static unsigned walk(const dec_t *d, unsigned k, pkt_t *p)
{
    unsigned i = 0, idx = 0, nev = ev_count(d) <= ev_room(d) ? ev_count(d) : ev_room(d);
    while (i < nev) {
        unsigned brk = 0, errs = 0, weak = 0, bits = 0, mab = 0;
        if (ev_type(d, i) == EV_BREAK) {
            brk = 1;
            bits = ev_val(d, i++);
        }
        if (i < nev && ev_type(d, i) == EV_MAB)
            mab = ev_val(d, i++);
        unsigned first = i;
        while (i < nev && ev_type(d, i) < EV_BREAK) {    /* bytes and error bytes */
            errs += ev_type(d, i) == EV_BYTE_ERR;
            weak += ev_weak(d, i);
            i++;
        }
        unsigned n = i - first;
        if (i < nev && ev_type(d, i) == EV_MAB)
            i++;                                   /* stray MAB after a glitch start: skip */
        if (!n)
            continue;                              /* BREAK with no bytes */
        if (idx++ == k) {
            p->first = (uint16_t)first;
            p->n = (uint16_t)n;
            p->errs = (uint16_t)errs;
            p->weak = (uint16_t)weak;
            p->brk = (uint8_t)brk;
            p->brk_bits = (uint8_t)bits;
            p->mab_us = (uint8_t)mab;
            break;
        }
    }
    return idx;
}

int pkt_get(const dec_t *d, unsigned k, pkt_t *p)
{
    return walk(d, k, p) > k;
}

unsigned pkt_at(const dec_t *d, unsigned k)
{
    pkt_t p;
    if (!pkt_get(d, k, &p))
        return EV_NO_POS;
    unsigned i = p.first;
    if (p.brk && i) {                              /* the BREAK, behind a MAB if there is one (as frame_times finds it) */
        unsigned j = i - 1u;
        if (ev_type(d, j) == EV_MAB && j)
            j--;
        if (ev_type(d, j) == EV_BREAK)
            i = j;
    }
    return ev_pos(d, i);
}

unsigned pkt_count(const dec_t *d)
{
    pkt_t p;
    return walk(d, ~0u, &p);
}

/* RDM discovery (DISC_UNIQUE_BRANCH) reply: no BREAK; up to 7 x 0xFE, 0xAA, then the 6-byte UID and
 * 2-byte checksum, each byte sent twice (| 0xAA, | 0x55). Returns the offset of the UID data. */
static int dub_start(const dec_t *d, const pkt_t *p)
{
    unsigned j = 0;
    while (j < p->n && j < 7 && b(d, p, j) == 0xFE)
        j++;
    if (j >= p->n || b(d, p, j) != 0xAA || p->n < j + 17)
        return -1;
    return (int)j + 1;
}

static int printable(const dec_t *d, const pkt_t *p)
{
    unsigned ok = 0;
    for (unsigned j = 0; j < p->n; j++) {
        unsigned c = b(d, p, j);
        ok += (c >= 0x20 && c < 0x7F) || c == '\r' || c == '\n' || c == '\t';
    }
    return ok * 5 >= p->n * 4;                     /* >= 80 % text */
}

int pkt_kind(const dec_t *d, const pkt_t *p, int view)
{
    if (view == VIEW_HEX)
        return PK_RAW;
    switch (g_proto) {
    case P_UART:   return printable(d, p) ? PK_TEXT : PK_RAW;
    case P_LIN:    return p->n >= 2 && b(d, p, 0) == 0x55 ? PK_LIN : PK_RAW;
    case P_I2C:    return PK_I2C;
    case P_SPI:    return PK_SPI;
    case P_CAN:    return PK_CAN;
    case P_WS2812: return PK_WS;
    case P_IR:     return PK_IR;
    case P_MODBUS: return PK_MODBUS;
    }
    if (view == VIEW_DMX)
        return p->brk ? PK_DMX : PK_RAW;
    if (p->brk && b(d, p, 0) == 0xCC)
        return PK_RDM;
    if (!p->brk && dub_start(d, p) >= 0)
        return PK_DUB;
    if (view == VIEW_AUTO && p->brk && b(d, p, 0) == 0x00)
        return PK_DMX;
    return PK_RAW;
}

/* parameter data bytes of an RDM message that the capture holds (the message says how many it has) */
static unsigned rdm_pd(const dec_t *d, const pkt_t *p)
{
    unsigned pdl = p->n > 23 ? b(d, p, 23) : 0;
    return 24 + pdl > p->n ? (p->n > 24 ? p->n - 24u : 0) : pdl;
}

unsigned pkt_pages(const dec_t *d, const pkt_t *p, int view)
{
    switch (pkt_kind(d, p, view)) {
    case PK_DMX:
        return p->n > 1 ? (p->n - 1u + DMX_PER_PAGE - 1) / DMX_PER_PAGE : 1;
    case PK_RDM:                                   /* the summary, then the parameter data it has no room for */
        return rdm_pd(d, p) > RDM_PD_FIRST ? 1 + (rdm_pd(d, p) - RDM_PD_FIRST + RAW_PER_PAGE - 1) / RAW_PER_PAGE : 1;
    case PK_TEXT:
        return (p->n + 119u) / 120u;
    case PK_WS:
        return (p->n / 3u + 14u) / 15u ? (p->n / 3u + 14u) / 15u : 1;
    case PK_RAW:
    case PK_SPI:
    case PK_I2C:
    case PK_MODBUS:
        return (p->n + RAW_PER_PAGE - 1) / RAW_PER_PAGE;
    default:
        return 1;
    }
}

/* ---- RDM ----------------------------------------------------------------------------------- */

static const struct { uint16_t pid; const char *name; } PIDS[] = {
    {0x0001, "DISC_UNIQUE_BRANCH"}, {0x0002, "DISC_MUTE"}, {0x0003, "DISC_UN_MUTE"},
    {0x0010, "PROXIED_DEVICES"}, {0x0011, "PROXIED_DEVICE_COUNT"}, {0x0015, "COMMS_STATUS"},
    {0x0020, "QUEUED_MESSAGE"}, {0x0030, "STATUS_MESSAGES"}, {0x0031, "STATUS_ID_DESCRIPTION"},
    {0x0050, "SUPPORTED_PARAMETERS"}, {0x0051, "PARAMETER_DESCRIPTION"}, {0x0060, "DEVICE_INFO"},
    {0x0070, "PRODUCT_DETAIL_ID_LIST"}, {0x0080, "DEVICE_MODEL_DESCRIPTION"},
    {0x0081, "MANUFACTURER_LABEL"}, {0x0082, "DEVICE_LABEL"}, {0x0090, "FACTORY_DEFAULTS"},
    {0x00A0, "LANGUAGE_CAPABILITIES"}, {0x00B0, "LANGUAGE"}, {0x00C0, "SOFTWARE_VERSION_LABEL"},
    {0x00C1, "BOOT_SOFTWARE_VERSION_ID"}, {0x00E0, "DMX_PERSONALITY"},
    {0x00E1, "DMX_PERSONALITY_DESCRIPTION"}, {0x00F0, "DMX_START_ADDRESS"}, {0x0120, "SLOT_INFO"},
    {0x0121, "SLOT_DESCRIPTION"}, {0x0122, "DEFAULT_SLOT_VALUE"}, {0x0200, "SENSOR_DEFINITION"},
    {0x0201, "SENSOR_VALUE"}, {0x0202, "RECORD_SENSORS"}, {0x0400, "DEVICE_HOURS"},
    {0x0401, "LAMP_HOURS"}, {0x0402, "LAMP_STRIKES"}, {0x0403, "LAMP_STATE"}, {0x0404, "LAMP_ON_MODE"},
    {0x0405, "DEVICE_POWER_CYCLES"}, {0x0500, "DISPLAY_INVERT"}, {0x0501, "DISPLAY_LEVEL"},
    {0x0600, "PAN_INVERT"}, {0x0601, "TILT_INVERT"}, {0x0602, "PAN_TILT_SWAP"},
    {0x0603, "REAL_TIME_CLOCK"}, {0x1000, "IDENTIFY_DEVICE"}, {0x1001, "RESET_DEVICE"},
    {0x1010, "POWER_STATE"}, {0x1020, "PERFORM_SELFTEST"}, {0x1021, "SELF_TEST_DESCRIPTION"},
    {0x1030, "CAPTURE_PRESET"}, {0x1031, "PRESET_PLAYBACK"},
};

static const char *pid_name(unsigned pid)
{
    for (unsigned i = 0; i < sizeof PIDS / sizeof PIDS[0]; i++)
        if (PIDS[i].pid == pid)
            return PIDS[i].name;
    return pid >= 0x8000 ? "manufacturer" : "";
}

static const char *cc_name(unsigned cc)
{
    switch (cc) {
    case 0x10: return "DISC";
    case 0x11: return "DISC_RESP";
    case 0x20: return "GET";
    case 0x21: return "GET_RESP";
    case 0x30: return "SET";
    case 0x31: return "SET_RESP";
    default:   return "CC?";
    }
}

static const char *resp_name(unsigned r)
{
    static const char *const n[] = {"ACK", "TIMER", "NACK", "OVERFLOW"};
    return r < 4 ? n[r] : "RESP?";
}

static void uid(out_t *o, const dec_t *d, const pkt_t *p, unsigned j)
{
    ohex(o, b(d, p, j) << 8 | b(d, p, j + 1), 4);
    oc(o, ':');
    for (unsigned i = 2; i < 6; i++)
        ohex(o, b(d, p, j + i), 2);
}

/* checksum status: 1 OK, 0 bad, -1 message not complete in the capture */
int pkt_rdm_cs(const dec_t *d, const pkt_t *p)
{
    if (p->n < 3)
        return -1;
    unsigned len = b(d, p, 2), sum = 0;
    if (p->n < len + 2u || len < 24)
        return -1;
    for (unsigned j = 0; j < len; j++)
        sum += b(d, p, j);
    return (sum & 0xFFFF) == (b(d, p, len) << 8 | b(d, p, len + 1));
}

/* " 3?": three bytes of the packet are uncertain (a low-rate decode); their values carry a '?' */
static void weak_text(out_t *o, const pkt_t *p)
{
    if (p->weak) {
        oc(o, ' ');
        odec(o, p->weak, 0);
        oc(o, '?');
    }
}

static void cs_text(out_t *o, int cs, const pkt_t *p)
{
    os(o, cs > 0 ? "OK" : cs < 0 ? "cut" : p->weak ? "?" : "BAD");   /* (a sum over an uncertain byte that does not fit: not known) */
    if (p->errs)
        os(o, " err");
    weak_text(o, p);
}

static int dub_uid(const dec_t *d, const pkt_t *p, uint8_t u[6])
{
    unsigned s = (unsigned)dub_start(d, p), sum = 0;
    for (unsigned i = 0; i < 12; i++)
        sum += b(d, p, s + i);
    for (unsigned i = 0; i < 6; i++)
        u[i] = (uint8_t)(b(d, p, s + 2 * i) & b(d, p, s + 2 * i + 1));
    unsigned cs = (b(d, p, s + 12) & b(d, p, s + 13)) << 8 | (b(d, p, s + 14) & b(d, p, s + 15));
    return (sum & 0xFFFF) == cs;
}

/* BREAK / MAB times (us at 250 kbit/s) with '!' outside the limits: DMX512-A receiver
 * (BREAK >= 88, MAB >= 8), RDM controller request (176-352 / 12-88), RDM responder (88-352 / 8-88). */
static void timing(out_t *o, const dec_t *d, const pkt_t *p, int serial)
{
    if (!p->brk)
        return;
    unsigned brk = p->brk_bits * 4u, mab = p->mab_us, lo_b = 88, hi_b = 0xFFFF, lo_m = 8, hi_m = 0xFFFF;
    if (p->n > 20 && b(d, p, 0) == 0xCC) {
        int resp = b(d, p, 20) & 1;
        lo_b = resp ? 88 : 176;
        hi_b = 352;
        lo_m = resp ? 8 : 12;
        hi_m = 88;
    }
    os(o, serial ? " brk=" : "  brk ");
    odec(o, brk, 0);
    if (p->brk_bits == 255)
        oc(o, '+');
    if (serial)
        os(o, "us");
    if (brk < lo_b || brk > hi_b)
        oc(o, '!');
    if (!mab)
        return;
    os(o, serial ? " mab=" : " mab ");
    odec(o, mab, 0);
    if (mab == 255)
        oc(o, '+');
    if (serial)
        os(o, "us");
    if (mab < lo_m || mab > hi_m)
        oc(o, '!');
}

/* A DMX frame's times (step 46), from the long list's positions (the short list has none), in us at 250 kbit/s (a bit is
 * 4 us, as for brk / mab): *len from its BREAK to the end of its last slot (11 bits after that slot's start), when
 * something follows the slots or all 512 are there; *b2b from its BREAK to the BREAK of the next frame with the same
 * start code (E1.11: at least 1196 us). 0 = not known. */
#define B2B_MIN 1196u
static __attribute__((noinline)) void frame_times(const dec_t *d, const pkt_t *p, unsigned *len, unsigned *b2b)
{
    unsigned nev = ev_count(d) <= ev_room(d) ? ev_count(d) : ev_room(d), k = p->first - 1u, end = p->first + p->n, b0;
    *len = *b2b = 0;
    if (!p->brk || !d->spb_q8 || ev_pos(d, p->first) == EV_NO_POS)
        return;
    if (ev_type(d, k) == EV_MAB)
        k--;
    if (ev_type(d, k) != EV_BREAK)
        return;
    b0 = ev_pos(d, k);
    if (end < nev || p->n > 512)
        *len = (unsigned)(((uint32_t)(ev_pos(d, end - 1u) - b0) << 10) / d->spb_q8) + 44u;
    for (unsigned i = end; i + 1u < nev; i++) {
        unsigned j = i + 1u + (ev_type(d, i + 1u) == EV_MAB);
        if (ev_type(d, i) == EV_BREAK && j < nev && ev_type(d, j) < EV_BREAK && ev_val(d, j) == b(d, p, 0)) {
            *b2b = (unsigned)(((uint32_t)(ev_pos(d, i) - b0) << 10) / d->spb_q8);
            return;
        }
    }
}

static void rdm_line(out_t *o, const dec_t *d, const pkt_t *p, unsigned line)
{
    unsigned n = p->n, cc = n > 20 ? b(d, p, 20) : 0;
    switch (line) {
    case 0:
        os(o, "RDM ");
        os(o, n > 20 ? cc_name(cc) : "");
        if (n > 16 && (cc & 1)) {                 /* responses carry a response type */
            oc(o, ' ');
            os(o, resp_name(b(d, p, 16)));
        }
        os(o, " cs ");
        cs_text(o, pkt_rdm_cs(d, p), p);
        timing(o, d, p, 0);
        break;
    case 1:
        if (n < 15)
            break;
        uid(o, d, p, 9);                          /* source */
        os(o, " > ");
        uid(o, d, p, 3);                          /* destination */
        if (n > 15) {
            os(o, "  tn ");
            ohex(o, b(d, p, 15), 2);
        }
        break;
    case 2:
        if (n < 23)
            break;
        os(o, "PID ");
        ohex(o, b(d, p, 21) << 8 | b(d, p, 22), 4);
        oc(o, ' ');
        os(o, pid_name(b(d, p, 21) << 8 | b(d, p, 22)));
        os(o, (cc & 1) ? "  msgs " : "  port ");
        odec(o, b(d, p, 17 - !(cc & 1)), 0);       /* requests: port id (16), responses: msg count (17) */
        os(o, "  sub ");
        odec(o, b(d, p, 18) << 8 | b(d, p, 19), 0);
        break;
    case 3: {
        if (n < 24)
            break;
        unsigned pdl = b(d, p, 23), shown = 0;
        os(o, "PD ");
        odec(o, pdl, 0);
        oc(o, ':');
        for (unsigned j = 24; j < 24 + pdl && j < n && shown < RDM_PD_FIRST; j++, shown++) {
            oc(o, ' ');
            ohex(o, b(d, p, j), 2);
        }
        if (shown < pdl)
            os(o, " ...");
        break;
    }
    }
}

/* ---- other protocols ------------------------------------------------------------------------ */

static unsigned ev_after(const dec_t *d, const pkt_t *p, unsigned *val)   /* event after the bytes */
{
    unsigned i = p->first + p->n;
    if (i >= ev_count(d))
        return 0xFF;
    *val = ev_val(d, i);
    return ev_type(d, i);
}

static void hex_bytes(out_t *o, const dec_t *d, const pkt_t *p, unsigned from, unsigned count)
{
    for (unsigned j = from; j < from + count && j < p->n; j++) {
        ohex(o, b(d, p, j), 2);
        oc(o, ev_type(d, p->first + j) == EV_BYTE_ERR ? '!' : ev_weak(d, p->first + j) ? '?' : ' ');
    }
}

/* An RDM message's pages after the first: its parameter data from byte RDM_PD_FIRST on */
static void rdm_pd_line(out_t *o, const dec_t *d, const pkt_t *p, unsigned page, unsigned line)
{
    unsigned have = rdm_pd(d, p), from = RDM_PD_FIRST + (page - 1) * RAW_PER_PAGE;
    if (!line) {
        os(o, "RDM PD ");
        odec(o, from + 1, 0);
        oc(o, '-');
        odec(o, from + RAW_PER_PAGE < have ? from + RAW_PER_PAGE : have, 0);
        os(o, " of ");
        odec(o, b(d, p, 23), 0);
        return;
    }
    from += (line - 1) * RAW_PER_LINE;
    if (from < have)
        hex_bytes(o, d, p, 24 + from, have - from < RAW_PER_LINE ? have - from : RAW_PER_LINE);
}

static unsigned lin_sum(const dec_t *d, const pkt_t *p, unsigned from, unsigned to)
{
    unsigned s = 0;
    for (unsigned j = from; j < to; j++) {
        s += b(d, p, j);
        if (s > 255)
            s -= 255;
    }
    return ~s & 0xFFu;
}

/* line 0 header of a non-DMX packet (after the "k/n " prefix) and its detail lines */
/* ---- Modbus RTU (step 51): a frame = the bytes after a silence of 3.5 characters (decoder.h DEC_GAPS), its last two
 * the CRC-16 (polynomial 0xA001 reflected, start 0xFFFF) low byte first ----------------------------------------------- */
static int mb_crc_ok(const dec_t *d, const pkt_t *p)
{
    unsigned c = 0xFFFF;
    if (p->n < 4)
        return 0;
    for (unsigned j = 0; j + 2 < p->n; j++) {
        c ^= b(d, p, j);
        for (int k = 0; k < 8; k++)
            c = c & 1 ? c >> 1 ^ 0xA001 : c >> 1;
    }
    return c == (b(d, p, p->n - 2) | b(d, p, p->n - 1) << 8);
}

static const char *mb_fn_name(unsigned f)
{
    static const struct { uint8_t f; const char *n; } F[] = {
        {1, "Read Coils"}, {2, "Read Discrete Inputs"}, {3, "Read Holding Registers"}, {4, "Read Input Registers"},
        {5, "Write Single Coil"}, {6, "Write Single Register"}, {7, "Read Exception Status"}, {8, "Diagnostics"},
        {11, "Get Comm Event Counter"}, {15, "Write Multiple Coils"}, {16, "Write Multiple Registers"},
        {17, "Report Server ID"}, {22, "Mask Write Register"}, {23, "Read/Write Registers"}, {43, "Device Identification"},
    };
    for (unsigned k = 0; k < sizeof F / sizeof F[0]; k++)
        if (F[k].f == f)
            return F[k].n;
    return "";
}

static const char *mb_exc_name(unsigned e)
{
    static const char *const E[12] = {"", "Illegal Function", "Illegal Data Address", "Illegal Data Value", "Server Device Failure",
                                      "Acknowledge", "Server Device Busy", "", "Memory Parity Error", "", "Gateway Path Unavailable",
                                      "Gateway Target Failed"};
    return e < 12 ? E[e] : "";
}

static void other_line(out_t *o, const dec_t *d, const pkt_t *p, int kind, unsigned page, unsigned line)
{
    unsigned n = p->n, v = 0;
    switch (kind) {
    case PK_TEXT:
        if (!line) {
            os(o, "UART ");
            odec(o, n, 0);
            os(o, p->errs ? " bytes err" : " bytes");
        } else {
            for (unsigned j = page * 120 + (line - 1) * 40, k = 0; j < n && k < 40; j++, k++) {
                unsigned c = b(d, p, j);
                oc(o, c >= 0x20 && c < 0x7F ? (char)c : '.');
            }
        }
        return;
    case PK_LIN: {
        unsigned pid = b(d, p, 1), id = pid & 0x3F;
        unsigned p0 = (id ^ id >> 1 ^ id >> 2 ^ id >> 4) & 1, p1 = ~(id >> 1 ^ id >> 3 ^ id >> 4 ^ id >> 5) & 1;
        if (!line) {
            os(o, "LIN ID ");
            ohex(o, id, 2);
            if ((pid >> 6) != (p0 | p1 << 1))
                os(o, " parity!");
            if (n >= 4) {
                unsigned cs = b(d, p, n - 1);
                os(o, cs == lin_sum(d, p, 2, n - 1) ? "  cs OK classic"
                      : cs == lin_sum(d, p, 1, n - 1) ? "  cs OK enhanced" : "  cs BAD");
            }
        } else if (line == 1 && n > 3) {
            hex_bytes(o, d, p, 2, n - 3);
        }
        return;
    }
    case PK_I2C:
        if (!line) {
            unsigned a = b(d, p, 0);
            os(o, p->brk_bits ? "I2C Sr " : "I2C ");
            os(o, a & 1 ? "R " : "W ");
            ohex(o, a >> 1, 2);
            os(o, ev_type(d, p->first) == EV_BYTE_ERR ? " NACK" : " ACK");
            if (ev_after(d, p, &v) == EV_MAB)
                os(o, " STOP");
            os(o, "  ");
            odec(o, n - 1, 0);
            os(o, " data");
        } else {
            hex_bytes(o, d, p, 1 + page * RAW_PER_PAGE + (line - 1) * RAW_PER_LINE, RAW_PER_LINE);
        }
        return;
    case PK_SPI:
        if (!line) {
            os(o, "SPI ");
            odec(o, n, 0);
            os(o, p->errs ? " bytes, partial" : " bytes");
        } else {
            hex_bytes(o, d, p, page * RAW_PER_PAGE + (line - 1) * RAW_PER_LINE, RAW_PER_LINE);
        }
        return;
    case PK_CAN: {
        unsigned ext = p->brk_bits & 1, idn = ext ? 4 : 2, st = 0;
        if (ev_after(d, p, &st) != EV_MAB)
            st = 4;
        if (!line) {
            uint32_t id = 0;
            for (unsigned j = 0; j < idn && j < n; j++)
                id = id << 8 | b(d, p, j);
            os(o, "CAN ");
            ohex(o, id, ext ? 8 : 3);
            if (ext)
                oc(o, 'x');
            if (n > idn) {
                os(o, " [");
                odec(o, b(d, p, idn), 0);
                oc(o, ']');
            }
            if (p->brk_bits & 2)
                os(o, " RTR");
            os(o, st & 4 ? " error" : st & 1 ? " CRC OK" : " CRC BAD");
            os(o, st & 2 ? " ACK" : " no ACK");
        } else if (line == 1 && n > idn + 1) {
            hex_bytes(o, d, p, idn + 1, 8);
        }
        return;
    }
    case PK_WS:
        if (!line) {
            os(o, "WS2812 ");
            odec(o, n / 3, 0);
            os(o, " LEDs (RGB)");
        } else {
            for (unsigned k = page * 15 + (line - 1) * 5, c = 0; c < 5 && 3 * k + 2 < n; k++, c++) {
                odec(o, k + 1, 0);
                oc(o, ':');
                ohex(o, b(d, p, 3 * k + 1), 2);   /* G R B on the wire */
                ohex(o, b(d, p, 3 * k), 2);
                ohex(o, b(d, p, 3 * k + 2), 2);
                oc(o, ' ');
            }
        }
        return;
    case PK_IR:
        if (line)
            return;
        if (p->brk_bits == 1) {
            os(o, "NEC repeat");
        } else if (n >= 4) {
            os(o, "NEC addr ");
            if ((b(d, p, 1) ^ b(d, p, 0)) == 0xFF)
                ohex(o, b(d, p, 0), 2);
            else
                ohex(o, b(d, p, 1) << 8 | b(d, p, 0), 4);   /* extended NEC: 16-bit address */
            os(o, " cmd ");
            ohex(o, b(d, p, 2), 2);
            os(o, (b(d, p, 3) ^ b(d, p, 2)) == 0xFF ? " OK" : " BAD");
        }
        return;
    case PK_MODBUS:
        if (line) {
            hex_bytes(o, d, p, page * RAW_PER_PAGE + (line - 1) * RAW_PER_LINE, RAW_PER_LINE);
            return;
        }
        os(o, "Modbus ");
        if (!p->brk || n < 4) {                    /* no silence before it: the record does not show where it began */
            os(o, p->brk ? "short, " : "cut, ");
            odec(o, n, 0);
            os(o, " bytes");
            return;
        }
        odec(o, b(d, p, 0), 0);
        v = b(d, p, 1);
        if (v & 0x80) {                            /* an exception reply: the function | 0x80, then the code */
            os(o, " exception ");
            odec(o, b(d, p, 2), 0);
            oc(o, ' ');
            os(o, mb_exc_name(b(d, p, 2)));
        } else if (*mb_fn_name(v)) {
            oc(o, ' ');
            os(o, mb_fn_name(v));
        } else {
            os(o, " function ");
            odec(o, v, 0);
        }
        os(o, mb_crc_ok(d, p) ? " CRC OK" : " CRC BAD");
        return;
    }
}

/* ---- line and summary output ---------------------------------------------------------------- */

int pkt_line(const dec_t *d, unsigned k, unsigned page, int view, unsigned line, char *buf)
{
    pkt_t p;
    out_t o = {buf, buf + PKT_LINE - 1, 0};
    if (!pkt_get(d, k, &p) || line > 3) {
        *buf = 0;
        return 0;
    }
    int kind = pkt_kind(d, &p, view);
    int head = page == PKT_HEAD;                  /* line 0 for the whole packet: no page in it */
    if (head)
        page = 0;
    if (line == 0) {                              /* "2/5 " prefix */
        odec(&o, k + 1, 0);
        oc(&o, '/');
        odec(&o, pkt_count(d), 0);
        oc(&o, ' ');
    }
    switch (kind) {
    case PK_TEXT:
    case PK_LIN:
    case PK_I2C:
    case PK_SPI:
    case PK_CAN:
    case PK_WS:
    case PK_IR:
    case PK_MODBUS:
        other_line(&o, d, &p, kind, page, line);
        break;
    case PK_RDM:
        if (page)
            rdm_pd_line(&o, d, &p, page, line);
        else
            rdm_line(&o, d, &p, line);
        break;
    case PK_DUB: {
        uint8_t u[6];
        int ok = dub_uid(d, &p, u);
        if (line == 0) {
            os(&o, "RDM discovery reply  cs ");
            os(&o, ok ? "OK" : "BAD (collision?)");
        } else if (line == 1) {
            os(&o, "UID ");
            ohex(&o, u[0] << 8 | u[1], 4);
            oc(&o, ':');
            for (int i = 2; i < 6; i++)
                ohex(&o, u[i], 2);
        }
        break;
    }
    case PK_DMX: {
        unsigned slots = p.n - 1u, from = page * DMX_PER_PAGE;
        if (line == 0) {
            os(&o, b(d, &p, 0) ? "SC " : "DMX");
            if (b(d, &p, 0))
                ohex(&o, b(d, &p, 0), 2);
            if (head) {                           /* "DMX  512 slots" */
                os(&o, "  ");
                odec(&o, slots, 0);
                os(&o, " slots");
            } else {
                os(&o, "  slots ");
                odec(&o, from + 1, 0);
                oc(&o, '-');
                odec(&o, from + DMX_PER_PAGE < slots ? from + DMX_PER_PAGE : slots, 0);
                os(&o, " of ");
                odec(&o, slots, 0);
            }
            if (slots > 512)                      /* (DMX512 has 512 at most) */
                oc(&o, '!');
            if (p.errs)
                os(&o, " err");
            weak_text(&o, &p);
            timing(&o, d, &p, 0);
            if (head) {                           /* the refresh rate: "  44.1Hz", '!' for a BREAK-to-BREAK under 1196 us */
                unsigned len, b2b;
                frame_times(d, &p, &len, &b2b);
                if (b2b) {
                    unsigned hz10 = 10000000u / b2b;
                    os(&o, "  ");
                    odec(&o, hz10 / 10u, 0);
                    oc(&o, '.');
                    odec(&o, hz10 % 10u, 0);
                    os(&o, b2b < B2B_MIN ? "Hz!" : "Hz");
                }
            }
            break;
        }
        unsigned s0 = from + (line - 1) * DMX_PER_LINE;
        if (s0 >= slots)
            break;
        odec(&o, s0 + 1, 3);
        oc(&o, ':');
        for (unsigned s = s0; s < s0 + DMX_PER_LINE && s < slots; s++) {
            oc(&o, ' ');
            odec(&o, b(d, &p, s + 1), 3);
            if (ev_type(d, p.first + s + 1) == EV_BYTE_ERR)
                oc(&o, '!');
            else if (ev_weak(d, p.first + s + 1))
                oc(&o, '?');
        }
        break;
    }
    default: {
        unsigned from = page * RAW_PER_PAGE;
        if (line == 0) {
            os(&o, p.brk ? "BREAK + " : "no BREAK, ");
            odec(&o, p.n, 0);
            os(&o, " bytes");
            if (p.errs)
                os(&o, " err");
            weak_text(&o, &p);
            break;
        }
        hex_bytes(&o, d, &p, from + (line - 1) * RAW_PER_LINE, RAW_PER_LINE);
        break;
    }
    }
    if (line == 0 && !head && kind != PK_DMX && kind != PK_RDM) {   /* (those two say it in their own words) */
        unsigned pages = pkt_pages(d, &p, view);
        if (pages > 1) {
            os(&o, "  p");
            odec(&o, page + 1, 0);
            oc(&o, '/');
            odec(&o, pages, 0);
        }
    }
    *o.p = 0;
    return o.p != buf;
}

void pkt_emit(const dec_t *d, unsigned k, void (*put)(int))
{
    pkt_t p;
    out_t o = {0, 0, put};
    if (!pkt_get(d, k, &p))
        return;
    int kind = pkt_kind(d, &p, VIEW_AUTO);
    if (kind >= PK_TEXT) {                         /* other protocols: header, then all bytes */
        char line[PKT_LINE];
        out_t lo = {line, line + PKT_LINE - 1, 0};
        other_line(&lo, d, &p, kind, 0, 0);
        *lo.p = 0;
        os(&o, line);
        os(&o, " :");
        for (unsigned j = 0; j < p.n; j++) {
            oc(&o, ' ');
            ohex(&o, b(d, &p, j), 2);
            if (ev_type(d, p.first + j) == EV_BYTE_ERR)
                oc(&o, '!');
        }
        return;
    }
    if (kind == PK_RDM) {
        unsigned n = p.n;
        os(&o, "RDM ");
        os(&o, n > 20 ? cc_name(b(d, &p, 20)) : "?");
        if (n >= 15) {
            oc(&o, ' ');
            uid(&o, d, &p, 9);
            oc(&o, '>');
            uid(&o, d, &p, 3);
        }
        if (n >= 23) {
            os(&o, " tn=");
            ohex(&o, b(d, &p, 15), 2);
            os(&o, " port/resp=");
            odec(&o, b(d, &p, 16), 0);
            os(&o, " sub=");
            odec(&o, b(d, &p, 18) << 8 | b(d, &p, 19), 0);
            os(&o, " pid=");
            ohex(&o, b(d, &p, 21) << 8 | b(d, &p, 22), 4);
            const char *nm = pid_name(b(d, &p, 21) << 8 | b(d, &p, 22));
            if (*nm) {
                oc(&o, '(');
                os(&o, nm);
                oc(&o, ')');
            }
        }
        if (n >= 24) {
            os(&o, " pd=");
            for (unsigned j = 24; j < 24u + b(d, &p, 23) && j < n; j++)
                ohex(&o, b(d, &p, j), 2);
        }
        os(&o, " cs=");
        cs_text(&o, pkt_rdm_cs(d, &p), &p);
        timing(&o, d, &p, 1);
        return;
    }
    if (kind == PK_DUB) {
        uint8_t u[6];
        int ok = dub_uid(d, &p, u);
        os(&o, "RDM DISC_REPLY uid=");
        ohex(&o, u[0] << 8 | u[1], 4);
        oc(&o, ':');
        for (int i = 2; i < 6; i++)
            ohex(&o, u[i], 2);
        os(&o, ok ? " cs=OK" : " cs=BAD");
        return;
    }
    os(&o, kind == PK_DMX ? "DMX n=" : g_proto != P_DMX ? proto_name(g_proto) : p.brk ? "SC n=" : "RAW n=");
    if (kind != PK_DMX && g_proto != P_DMX)
        os(&o, " n=");
    odec(&o, kind == PK_DMX ? p.n - 1u : p.n, 0);
    if (kind == PK_DMX && p.n > 513)
        oc(&o, '!');
    if (p.errs) {
        os(&o, " err=");
        odec(&o, p.errs, 0);
    }
    if (p.weak) {                                  /* uncertain bytes: counted here, a '?' behind each */
        os(&o, " weak=");
        odec(&o, p.weak, 0);
    }
    timing(&o, d, &p, 1);
    if (kind == PK_DMX) {                          /* " len=22684us b2b=22750us" (the long list only) */
        unsigned len, b2b;
        frame_times(d, &p, &len, &b2b);
        if (len) {
            os(&o, " len=");
            odec(&o, len, 0);
            os(&o, "us");
        }
        if (b2b) {
            os(&o, " b2b=");
            odec(&o, b2b, 0);
            os(&o, b2b < B2B_MIN ? "us!" : "us");
        }
    }
    oc(&o, ':');
    for (unsigned j = kind == PK_DMX; j < p.n; j++) {
        oc(&o, ' ');
        if (kind == PK_DMX)
            odec(&o, b(d, &p, j), 0);
        else
            ohex(&o, b(d, &p, j), 2);
        if (ev_weak(d, p.first + j))
            oc(&o, '?');
    }
}

/* ---- hunt filters ------------------------------------------------------------------------- */

static int uid_eq(const dec_t *d, const pkt_t *p, unsigned j, const uint8_t u[6])
{
    for (unsigned i = 0; i < 6; i++)
        if (b(d, p, j + i) != u[i])
            return 0;
    return 1;
}

int pkt_match(const dec_t *d, unsigned k, int filter, unsigned pid, const uint8_t uid[6])
{
    pkt_t p;
    if (!pkt_get(d, k, &p))
        return 0;
    int kind = pkt_kind(d, &p, VIEW_AUTO), cs = kind == PK_RDM ? pkt_rdm_cs(d, &p) : -1;
    if (g_proto != P_DMX) {                        /* other protocols: Any / Error only */
        unsigned st = 1, v = 0;
        if (kind == PK_CAN)
            st = ev_after(d, &p, &v) == EV_MAB ? (v & 5) == 1 : 0;
        else if (kind == PK_MODBUS)                /* a frame the record holds from its start, its CRC right */
            st = p.brk && mb_crc_ok(d, &p);
        if (filter == F_ANY)
            return !p.errs && st;
        return filter == F_ERR && (p.errs || !st);
    }
    int clean3 = p.n >= 3;
    for (unsigned j = 0; j < 3 && j < p.n; j++)
        clean3 &= ev_type(d, p.first + j) == EV_BYTE;
    int resp = kind == PK_RDM && p.n > 20 && (b(d, &p, 20) & 1);
    switch (filter) {
    case F_ANY:  return p.brk && clean3;
    case F_RDM:  return kind == PK_RDM && cs == 1;
    case F_RESP: return cs == 1 && resp;
    case F_NACK: return cs == 1 && resp && b(d, &p, 16) == 2;
    case F_ERR:  return (p.brk && p.errs) || (cs == 0 && !p.weak);    /* (a checksum over an uncertain byte is no bus error) */
    case F_PID:  return cs == 1 && (b(d, &p, 21) << 8 | b(d, &p, 22)) == pid;
    case F_UID:  return cs == 1 && (uid_eq(d, &p, 3, uid) || uid_eq(d, &p, 9, uid));
    case F_DMX:  return kind == PK_DMX && p.n >= 4;
    case F_DISC: return kind == PK_DUB;
    default:     return 0;
    }
}

int pkt_learn(const dec_t *d, unsigned k, uint16_t *pid, uint8_t uid[6])
{
    pkt_t p;
    if (!pkt_get(d, k, &p) || pkt_kind(d, &p, VIEW_AUTO) != PK_RDM || p.n < 23)
        return 0;
    *pid = (uint16_t)(b(d, &p, 21) << 8 | b(d, &p, 22));
    unsigned j = (b(d, &p, 20) & 1) ? 9 : 3;      /* the device: source of a response, else destination */
    for (unsigned i = 0; i < 6; i++)
        uid[i] = (uint8_t)b(d, &p, j + i);
    return 1;
}

/* ---- the lane's helpers ------------------------------------------------------------------------ */

int pkt_of(const dec_t *d, unsigned ev, pkt_t *p)
{
    for (unsigned k = 0; pkt_get(d, k, p); k++)
        if (ev < (unsigned)p->first + p->n)
            return (int)k;
    return -1;
}

unsigned pkt_field(const dec_t *d, const pkt_t *p, unsigned j, char *out)
{
    out_t o = {out, out + PKT_FIELD - 1, 0};
    unsigned len = 1, pdl;
    int kind = pkt_kind(d, p, VIEW_AUTO);
    *out = 0;
    if (kind == PK_DMX) {
        if (j)
            odec(&o, j, 0);
        else
            os(&o, "sc");
    } else if (kind == PK_RDM) {
        pdl = p->n > 23 ? b(d, p, 23) : 0;
        switch (j) {
        case 0:  os(&o, "start"); break;
        case 1:  os(&o, "sub"); break;
        case 2:  os(&o, "len "); odec(&o, b(d, p, 2), 0); break;
        case 3:
        case 9:
            len = 6;
            if (p->n >= j + 6) {
                os(&o, j == 3 ? "to " : "from ");
                uid(&o, d, p, j);
            }
            break;
        case 15: os(&o, "tn"); break;
        case 16: os(&o, p->n > 20 && (b(d, p, 20) & 1) ? resp_name(b(d, p, 16)) : "port"); break;
        case 17: os(&o, "msgs"); break;
        case 18: os(&o, "subdev"); len = 2; break;
        case 20: os(&o, cc_name(b(d, p, 20))); break;
        case 21:
            len = 2;
            if (p->n >= 23) {
                os(&o, "PID ");
                ohex(&o, b(d, p, 21) << 8 | b(d, p, 22), 4);
            }
            break;
        case 23: os(&o, "pdl "); odec(&o, pdl, 0); break;
        default:
            if (j == 24 && pdl) {
                os(&o, "data");
                len = pdl;
            } else if (j == 24 + pdl && j > 23) {
                os(&o, "sum");
                len = 2;
            } else {
                len = 0;
            }
        }
    } else {
        len = 0;
    }
    *o.p = 0;
    return len;
}

/* ---- the packet log's entry and texts ------------------------------------------------------- */

int pkt_log(const dec_t *d, unsigned k, plog_t *e)
{
    pkt_t p;
    int kind, cs;
    if (!pkt_get(d, k, &p))
        return 0;
    kind = pkt_kind(d, &p, VIEW_AUTO);
    e->n = p.n;
    e->pid = 0;
    e->b = g_proto;
    e->errs = (uint8_t)(p.errs > 255 ? 255 : p.errs);
    e->weak = (uint8_t)(p.weak > 255 ? 255 : p.weak);
    e->kind = LK_OTHER;
    if (kind == PK_RDM) {
        cs = pkt_rdm_cs(d, &p);
        e->b = (uint8_t)(p.n > 20 ? b(d, &p, 20) : 0);
        e->kind = (uint8_t)((e->b & 1 ? LK_RDM_RESP : LK_RDM) | (p.n > 16 ? (b(d, &p, 16) & 3) << 4 : 0) | (cs < 0 ? LK_CUT : 0) |
                            (cs == 0 && !p.weak ? LK_SUM : 0));
        if (p.n >= 23)
            e->pid = (uint16_t)(b(d, &p, 21) << 8 | b(d, &p, 22));
    } else if (kind == PK_MODBUS) {
        e->kind = (uint8_t)(LK_OTHER | (p.brk ? (mb_crc_ok(d, &p) ? 0 : LK_SUM) : LK_CUT));
    } else if (kind == PK_DUB) {
        uint8_t u[6];
        e->kind = (uint8_t)(LK_DUB | (dub_uid(d, &p, u) ? 0 : LK_SUM));
    } else if (kind == PK_DMX || (kind == PK_RAW && g_proto == P_DMX)) {
        e->kind = (uint8_t)(kind == PK_DMX ? LK_DMX : p.brk ? LK_SC : LK_RAW);
        e->b = (uint8_t)b(d, &p, 0);
        if (p.brk)
            e->n = (uint16_t)(p.n - 1u);
    }
    return 1;
}

void plog_summary(const plog_t *e, char *out)
{
    out_t o = {out, out + PLOG_TEXT - 1, 0};
    unsigned kind = e->kind & LK_KIND;
    switch (kind) {
    case LK_DMX:
        os(&o, "DMX ");
        odec(&o, e->n, 0);
        os(&o, " slots, start ");
        ohex(&o, e->b, 2);
        break;
    case LK_SC:
        os(&o, "SC ");
        ohex(&o, e->b, 2);
        os(&o, ", ");
        odec(&o, e->n, 0);
        os(&o, " slots");
        break;
    case LK_RDM: {
        const char *nm = e->pid < 0x8000 ? pid_name(e->pid) : "";
        os(&o, "RDM ");
        os(&o, cc_name(e->b));
        oc(&o, ' ');
        if (*nm) {
            os(&o, nm);
        } else {
            os(&o, "PID ");
            ohex(&o, e->pid, 4);
        }
        break;
    }
    case LK_RDM_RESP:
        os(&o, "RDM ");
        os(&o, resp_name((e->kind & LK_RESP) >> 4));
        os(&o, ", ");
        odec(&o, e->n, 0);
        os(&o, " bytes");
        break;
    case LK_DUB:
        os(&o, "RDM discovery reply");
        break;
    default:
        os(&o, kind == LK_RAW ? "raw" : proto_name(e->b));
        oc(&o, ' ');
        odec(&o, e->n, 0);
        os(&o, " bytes");
        break;
    }
    *o.p = 0;
}

int plog_result(const plog_t *e, char *out, char sep)
{
    out_t o = {out, out + PLOG_RES - 1, 0};
    unsigned count = e->errs ? e->errs : e->weak;
    os(&o, e->errs ? "framing" : e->kind & LK_SUM ? "checksum" : e->kind & LK_CUT ? "cut" : e->weak ? "unsure" : "ok");
    if (e->errs || (!(e->kind & (LK_SUM | LK_CUT)) && e->weak)) {
        oc(&o, sep);
        odec(&o, count, 0);
    }
    *o.p = 0;
    return e->errs || (e->kind & LK_SUM);
}

const char *filter_name(int filter)
{
    static const char *const n[] = {"Any", "RDM", "Resp", "NACK", "Error", "PID", "UID", "DMX", "Disc"};
    return filter >= 0 && filter < F_COUNT ? n[filter] : "?";
}

const char *view_name(int view)
{
    static const char *const n[] = {"Auto", "Hex", "RDM", "DMX", "Lane"};
    return view >= 0 && view < VIEW_COUNT ? n[view] : "?";
}
