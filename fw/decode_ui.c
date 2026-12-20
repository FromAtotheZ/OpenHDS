/* Decode menu (firmware menu slot 6), Save-menu entry point, packet hunt, logger and overlay.
 *
 * Entry points (wired in by tools/build_patch.py):
 *   save_menu_enter/label/key   wrap the stock Save menu, page 1: soft key 4 becomes "Decode"
 *                               (seen with Menus = Stock; else the Save key opens the Save list of
 *                               fw/scope_lists.c, whose first row opens the Decode menu)
 *   decode_menu_enter/label/key the new menu 6
 *   overlay_flush               replaces the display task's framebuffer flush call (in multimeter
 *                               mode it puts the meter screen of fw/meter.c over the stock one)
 *   render_hook (strip_pixel.S) replaces the display task's call of the stock scope renderer
 *   sp_entry (strip_pixel.S)    replaces the first two instructions of the stock set_pixel
 *   decode_task                 replaces main's per-pass `bl FUN_08016048` (hunt + logger, the
 *                               actions the Save and Service lists leave for the main loop, and in
 *                               multimeter mode the statistics and keys of fw/meter.c)
 *   key_hook                    replaces the key task's `bl scope_key_handler` (the keys of the lists)
 *   dmm_key_hook                replaces the key task's `bl FUN_08035B7C` (the System lists in
 *                               multimeter mode)
 * The stock popups: with the lists on and none open, a one-line stock popup is shown as a line on
 * the bottom edge of the plot instead (fw/scope_lists.c: sm_tick takes it over, sm_frame draws it
 * at the end of overlay_flush, on the line above whatever the result block has there).
 *
 * Menu: a bar of actions - Run/Stop | Next | Learn | Settings - and, opened by Settings, a list of
 * every setting (fw/menu.c): Mode (DMX UART LIN I2C SPI CAN WS2812 IR, then the analysis modes Meas
 * Math FFT Mask of fw/analyze.c), Source, Baud, Format (UART) / Option (analysis), Stop on, View,
 * Result text, Log to file, Serial out, Menu style (side panel / full width), Theme (the colour
 * palette, fw/theme.c), Menus (List / Stock: whether the Trigger, CH, Hori, Measure, Save and
 * System keys open the list menus of fw/scope_lists.c or the stock soft-key menus). The last three
 * are kept in the firmware's own settings; the System list has them too. While the list is open
 * the up / down arrows move through it, right / left change the selected value forward / backward,
 * and Back closes it (key_hook).
 * I2C and SPI use both channels: CH1 = SCL / CLK, CH2 = SDA / MOSI.
 * Run while the scope runs = hunt: arm Single, decode each capture, until a packet passes the
 * filter. With Log On the hunt never stops: every passing packet is appended to 1:/DECODE.TXT
 * (and printed on USART0 with Serial On) until Stop.
 * Log On also logs the multimeter to 1:/DMM.TXT: one row per interval with the meter screen of
 * fw/meter.c, one reading per second with the stock screen.
 * For the PC the multimeter answers `:DECode? M` with everything in one line (below, at the commands).
 *
 * Decoding reads the stopped acquisition straight from the FPGA sample FIFO, once per pass
 * (threshold, baud rate, decode), so it needs no sample buffer and handles the full 4K / 8K depth.
 * Packet parsing and text: packets.c (host-tested in fw/test/show_packets.c).
 * The events of a decode: 232 of them in the state block, or, while strips draw the scope screen,
 * 2048 with their sample positions in the freed area behind the strip buffer ("the long event
 * list", below).
 *
 * RAM: everything lives in S, placed above the firmware's initial stack pointer (see link.ld).
 * That RAM is never initialised by the firmware, so S is set up on first use (magic check).
 */
#include <stddef.h>
#include <stdint.h>
#include "analyze.h"
#include "decoder.h"
#include "fw_api.h"
#include "keypad.h"
#include "menu.h"
#include "meter.h"
#include "packets.h"
#include "proto.h"
#include "ram2.h"
#include "reboot.h"
#include "strip.h"
#include "strips.h"
#include "scope_lists.h"
#include "sensor.h"
#include "theme.h"

#define MAGIC    0xDEC0DE09u       /* bump when S changes layout: S survives warm resets */
/* Safe mode: Back held down while switching on puts this in S.magic. The window for it is open until start_over():
 * at the latest SAFE_WINDOW_MS after the start, and as soon as nobody holds a key (step 65).
 * Until the RAM is lost at power-off, or a restart asked for over SCPI, every entry point then
 * behaves as the stock firmware; only `:DECode UPDATE` (-> MAGIC_SAFE_UPDATE until the main loop has
 * armed it, then MAGIC_SAFE_REBOOT until the restart), `:DECode REBOOT` and `:SNAP?` still work. */
#define MAGIC_SAFE        0x5AFE5AFEu
#define MAGIC_SAFE_UPDATE 0x5AFE5AFFu
#define MAGIC_SAFE_REBOOT 0x5AFE5B00u
#define SAFE_WINDOW_MS    10000u
#define SAFE_MIN_MS       500u     /* ... and not before this: the matrix has been read some 25 times by then */
#define UPDATE_DELAY_S    45u      /* `:DECode UPDATE`: seconds from arming to the restart (10..240) */
#ifndef BUILD_ID
#define BUILD_ID 0                 /* tools/build_patch.py: seconds since 2026-01-01, in the report */
#endif
#define STR_(x) #x
#define STR(x)  STR_(x)
#define PER_ROW  12
#define ROWS     3
#define PER_PAGE (PER_ROW * ROWS)
#define FONT     0
#define COLOUR0  1                 /* white, as the menu labels */
#define X0       8
#define Y_TOP    20                /* Result text = Top: the first line, just below the status bar */
#define Y_LAST   y_last()          /* Result text = Bottom: the last line, its 14 rows end just above the channel bar */
#define Y_LAST_BAR   174           /* ... with a soft-key bar on screen: the channel bar is at y ~190 */
#define Y_LAST_PLAIN 206           /* ... with none: the channel bar is 32 rows lower, at the screen's bottom */
#define DX       25
#define DY       14
#define PANEL    0x22              /* two pixels of colour index 2 (black): backing behind the text */
#define LOG_SYNC_MS 30000u         /* f_sync period while logging (bounds flash wear and data loss) */
#define DMM_LOG_MS  1000u          /* multimeter logging period */
#define MODE_DMM    2              /* FW_MODE */
#define DMM_LAST    S.sum[0]       /* FW_MS of the last DMM line (sum[] is only used by decodes) */

enum { ST_NONE, ST_OK, ST_HUNTING, ST_NO_LEVELS, ST_NO_BAUD,
       ST_NO_PACKET,               /* no two levels, but the line moves: alive, no packet in this capture */
       ST_LOST,                    /* there was a result, in the freed area, and the area has been taken since */
       ST_NO_AREA,                 /* DMX at 2 or 1 samples a bit needs the record in the freed area, which is not ours (strips off) */
       ST_LAST = ST_NO_AREA };
#define ALIVE_BINS 4               /* th_span from which a line without two levels counts as alive: its samples
                                    * reach over more than 12 codes, about half a division (a flat line with
                                    * noise stays within 3 bins; the user's idle bus with its ripple covers 5-6) */
enum { HUNT_OFF, HUNT_ARM, HUNT_WAIT,
       HUNT_UPDATE,                /* arm a firmware update next pass, then */
       HUNT_REBOOT };              /* restart through the bootloader at S.log_sync */
enum { SRC_CH1, SRC_CH2, SRC_DIFF, SRC_COUNT };           /* S.ch: what a single-line decode reads */
enum { W_CLIP = 1, W_AC = 2, W_OFF = 4,                   /* S.warn: warnings of the last run */
       };                                   /* (0x80 was the colour test, :DECode TEST: taken out 2026-12-04) */
#define SNAP_BLOCK_MS 50           /* :SNAP? wait per block: in DMM mode the ready flag alone is not enough */
enum { PLACE_BOTTOM, PLACE_TOP, PLACE_OFF, PLACE_COUNT };
enum { LOG_DECODE = 1, LOG_DMM };

#ifdef FW_STATE_RAM2               /* a stock image without room for the block above its stack (fw_port.h, tools/build_patch.py
                                    * TARGET_OPTIONS): the first object of RAM2, which the stock start-up code zeroes: nothing of
                                    * the block outlives a restart there, safe mode included */
static __attribute__((section(".bss.ram2.0state"))) struct {
#else
static struct {
#endif
    uint32_t magic;
    uint8_t  proto;                /* P_* (proto.h) */
    uint8_t  ch;                   /* SRC_*: CH1, CH2 or the pair CH1 - CH2 */
    uint8_t  page;                 /* hex view page */
    uint8_t  status;
    uint16_t spb_q8;
    int16_t  thresh;
    uint8_t  hunt;                 /* HUNT_* */
    uint8_t  baud;                 /* index into BAUDS, 0 = auto */
    uint16_t tries;
    union {                        /* only one of these is needed at a time */
        th_t th;
        ab_t ab;
        proto_t pr;
    } u;
    dec_t    dec;
    union {                        /* 12 bytes with two uses */
        uint32_t sum[3];           /* hash of the samples each pass read (tools/device_decode_test.py) */
        struct {
            uint32_t dmm_last;     /* sum[0]: DMM_LAST */
            uint16_t strip_t[4];   /* sum[1..2]: (the timing of `:DECode X 6 / 7`, taken out: the report's sf= / sp= read 0) */
        };
    };
    uint8_t  view;                 /* VIEW_* (packets.h) */
    uint8_t  place;                /* PLACE_* */
    uint8_t  uart;                 /* 1 = print each decode on USART0 */
    uint8_t  pkt;                  /* packet shown in the packet views */
    uint8_t  sub;                  /* page within that packet */
    uint8_t  filter;               /* F_*: what ends a hunt / gets logged */
    uint8_t  logging;              /* 1 = hunt forever, append passing packets to 1:/DECODE.TXT */
    uint8_t  mem_both;             /* 1 = :MEMory? sends CH1 and CH2 (:MEMory BOTH); in what was padding */
    uint16_t f_pid;                /* F_PID / F_UID targets (Learn) */
    uint8_t  f_uid[6];
    uint8_t  log_open;             /* LOG_DECODE / LOG_DMM: which file the FIL holds, 0 = none */
    uint8_t  log_err;              /* last FatFs error while logging */
    uint16_t logged;               /* packets written since Log On (saturates) */
    uint32_t log_sync;             /* FW_MS at the last f_sync */
    uint32_t log_sclust, log_dsect;/* FIL fields after our last write: detect foreign use of the FIL */
    uint32_t seen_ms;              /* FW_MS at the last decode_task: going backwards = the app restarted */
    int16_t  thresh2;              /* CH2 threshold (I2C SDA, SPI MOSI) */
    uint8_t  fmt;                  /* UART format index 0..5 (FMTS), + 6 = inverted line */
    uint8_t  aopt;                 /* option of the analysis mode (analyze.h ana_opt) */
    uint8_t  warn;                 /* W_* of the last run */
    menu_state_t menu;             /* the list on screen: open, layout, which one (SM_LIST, 0 = Decode), selected and first row */
} S;

/* analysis modes keep their state in the event arrays (unused while they run) */
#define ANA ((void *)S.dec.val)
_Static_assert(offsetof(dec_t, typ) + DEC_MAX_EVENTS / 4 - offsetof(dec_t, val) >= ANA_STATE_SIZE &&
               offsetof(__typeof__(S), dec) % 4 == 0 && offsetof(dec_t, val) % 4 == 0, "analysis state");

static const uint32_t BAUDS[] = {0, 9600, 19200, 38400, 57600, 115200, 125000, 250000, 500000, 1000000};
#define N_BAUDS (sizeof BAUDS / sizeof BAUDS[0])
static const char FMTS[6][4] = {"8N1", "8N2", "8E1", "8O1", "7E1", "7O1"};
/* sample rate (Sa/s) per FW_RATE_IDX, from the firmware's table 0x08047B50 (MSa/s) */
static const uint32_t RATES[] = {
    1000000000, 500000000, 250000000, 125000000, 100000000, 62500000, 50000000, 25000000, 12500000,
    10000000, 5000000, 2500000, 1250000, 1000000, 500000, 250000, 125000, 100000, 50000, 25000, 12500,
    10000, 5000, 2500, 1250, 1000, 500, 250, 125, 100, 50, 25, 12, 10, 5, 2, 1, 1};

/* The last samples of a record are not part of the capture. Measured on the scope on 2026-12-01
 * (the generator's sine at 250 samples a period, every time base from 2 ms to 1 us per division,
 * 4K and 8K, after Stop and as single shots, single and pair read): the 4000 or 8000 samples have
 * a seam 3 to 22 samples before their end, and what follows it is from somewhere else in the
 * FPGA's ring (analysis/step12_dev/device/seam_by_timebase.txt). So a decode or an analysis reads
 * record_len() samples: the depth less REC_TAIL. `:MEMory?` still sends the whole depth (the PC
 * side knows the same number); the stock CSV export is the stock firmware's. */
#define REC_TAIL 32u
static uint32_t record_len(void)
{
    return FW_DEPTH_TABLE[FW_DEPTH_IDX & 1] - REC_TAIL;
}

static uint32_t sample_rate(void)
{
    unsigned i = FW_RATE_IDX;
    return i < sizeof RATES / sizeof RATES[0] ? RATES[i] : 1;
}

/* (item 10) Each packet's time from the trigger. trig_note, at the start of every decode, keeps the trigger's index in the
 * record (analyze.c ana_trig_index: the rule measured on the scope, analysis/NOTES.md "Trigger position in the true
 * record") from the settings at that moment - the capture's, when the decode follows it (a hunt, Decode while running) -
 * and the rate's index + 1; 0 = not known (roll mode, under 1 kSa/s, a time base name it cannot read, an index past 16
 * bits). A later pan or zoom of the stopped capture does not move the times. In RAM2: written by a decode, read by the
 * report, the log and USART0, all after a user's or a USB command. */
static RAM2 struct {                              /* three small ones in one: in the padding before the next 4-byte object */
    uint8_t stream_x;                             /* (the bench instrument of step 20, below at STREAM_RUNNING) */
    uint8_t trig_rate;
    int16_t trig_at;
} few;                                            /* (apart, GCC put them where RAM2 overflowed by 4 bytes) */
#define stream_x  few.stream_x
#define trig_rate few.trig_rate
#define trig_at   few.trig_at
static char *put_str(char *p, const char *s);       /* (below) */
static char *put_uint(char *p, unsigned v);

static __attribute__((noinline)) void trig_note(void)
{
    unsigned i = FW_RATE_IDX, tb = FW_TB_IDX;
    int32_t at = ANA_NO_TRIG;
    if (!FW_ROLL && tb < FW_TB_COUNT && i < sizeof RATES / sizeof RATES[0] && RATES[i] >= 1000u)
        at = ana_trig_index(FW_DEPTH_TABLE[FW_DEPTH_IDX & 1], RATES[i], FW_TB_TEXT(tb), FW_HPOS);
    trig_rate = 0;
    if (at >= -32768 && at <= 32767) {
        trig_at = (int16_t)at;
        trig_rate = (uint8_t)(i + 1u);
    }
}

/* d samples at `rate` as "+184us" / "-60.416us": microseconds, with the nanoseconds as three decimals above 1 MSa/s (every
 * rate of RATES from 1 kSa/s up is a whole number of ns a sample) */
static char *trig_text(char *t, int32_t d, uint32_t rate)
{
    uint32_t ns = rate ? 1000000000u / rate : 0u, a = (uint32_t)(d < 0 ? -d : d);
    *t++ = d < 0 ? '-' : '+';
    if (ns < 1000u) {
        a *= ns;
        t = put_uint(t, a / 1000u);
        *t++ = '.';
        *t++ = (char)('0' + a / 100u % 10u);
        *t++ = (char)('0' + a / 10u % 10u);
        *t++ = (char)('0' + a % 10u);
    } else {
        t = put_uint(t, a * (ns / 1000u));
    }
    return put_str(t, "us");
}

/* "trig=<time> " for packet k, in front of its line; nothing when the time is not known */
static void put_trig(void (*put)(int), unsigned k)
{
    char t[28], *e;
    unsigned at = pkt_at(&S.dec, k);
    if (!trig_rate || at == EV_NO_POS)
        return;
    e = trig_text(put_str(t, "trig="), (int32_t)at - trig_at, RATES[trig_rate - 1u]);
    *e++ = ' ';
    *e = 0;
    for (e = t; *e; e++)
        put(*e);
}

/* tools/device_decode_test.py reads S over SWD with these offsets */
_Static_assert(offsetof(__typeof__(S), status) == 7, "S layout");
_Static_assert(offsetof(__typeof__(S), tries) == 14, "S layout");
_Static_assert(offsetof(__typeof__(S), dec) == 144, "S layout");
_Static_assert(offsetof(__typeof__(S), sum) == 144 + sizeof(dec_t), "S layout");
_Static_assert(offsetof(dec_t, nev) == 22 && offsetof(dec_t, val) == 24 &&
               offsetof(dec_t, typ) == 24 + DEC_MAX_EVENTS, "dec_t layout");
/* the RAM above the stock stack is full (link.ld): S must not grow */
_Static_assert(sizeof S == 520 && offsetof(__typeof__(S), f_pid) == 484, "S size");

static const char HEX[] = "0123456789ABCDEF";

void *memset(void *d, int c, unsigned n)
{
    uint8_t *p = d;
    while (n--)
        *p++ = (uint8_t)c;
    return d;
}

void *memcpy(void *d, const void *s, unsigned n)  /* (GCC calls it for a copy of a large struct: the meter's settings) */
{
    uint8_t *p = d;
    const uint8_t *q = s;
    while (n--)
        *p++ = *q++;
    return d;
}

static int safe_mode(void)
{
    return S.magic == MAGIC_SAFE || S.magic == MAGIC_SAFE_UPDATE || S.magic == MAGIC_SAFE_REBOOT;
}
int csv_safe(void)                                /* wave_csv.c: the stock export in safe mode */
{
    return safe_mode();
}

/* code that need not be near the rest goes to the fourth flash region (link.ld), which has room */
#ifdef __arm__
#define FAR __attribute__((noinline, section(".text4.far")))
#else
#define FAR
#endif

/* The safe-mode window is over, the patch may set itself up. Until step 65 that was 10 s after the start, whatever the
 * keys did, and the scope showed OWON's screens and menus until then (issue 10). The SysTick scan reads the key matrix
 * every 20 ms from the first moment of the program (0 = not read yet, 0x3FF = nothing down), so it is known at once
 * whether a key is held. One that is, Back or any other, keeps the window open; so does the power key, which is often
 * still down on the first passes: Back may be pressed beside it and the window must not close on that. */
#define SEEN_NEW ~0u                              /* S.seen_ms of a block just set up: no pass of decode_task has counted yet */
static int start_over(void)
{
    return FW_MS >= SAFE_WINDOW_MS || (FW_MS >= SAFE_MIN_MS && FW_KEY_RAW == 0x3FF && !FW_POWER_KEY);
}

/* 1 = S is ready to use; 0 = safe mode, the caller must act as the stock firmware would */
static int ensure_init(void)
{
    if (safe_mode())
        return 0;
    if (S.magic != MAGIC) {
        memset(&S, 0, sizeof S);
        S.magic = MAGIC;
        S.seen_ms = SEEN_NEW;                     /* (a command can come before decode_task has decided the start) */
        sm_reset();                               /* (the bottom line of scope_lists.c has its bytes outside S) */
        strip_reset();                            /* (and so has strip mode) */
    }
    return 1;
}

/* Theme and Menu style live in two spare bytes of the stock settings (fw_api.h), which the firmware
 * saves at power-off and loads at the start. A byte that holds anything else means Stock / Side. */
static unsigned theme(void)
{
    return theme_cur();                           /* (theme.c: the byte also holds the grid level) */
}

static void set_theme(unsigned n)                 /* 1..15: decode_task writes it from its next pass on */
{
    theme_set(n);
    if (!n)
        theme_write(0);                           /* back to the stock colours: written once, here */
}

static int style_full(void)                       /* (the lists are drawn in this layout by scope_lists.c: sm_draw, sm_draw_menu) */
{
    return sm_style() & STYLE_FULL;
}

static char *put_str(char *p, const char *s)
{
    while (*s)
        *p++ = *s++;
    return p;
}

static char *put_uint(char *p, unsigned v)
{
    char tmp[10];
    int n = 0;
    do {
        tmp[n++] = (char)('0' + v % 10);
        v /= 10;
    } while (v);
    while (n)
        *p++ = tmp[--n];
    return p;
}

static char *put_spb(char *p)
{
    unsigned spb100 = ((unsigned)S.spb_q8 * 100u) >> 8;
    p = put_uint(p, spb100 / 100);
    *p++ = '.';
    *p++ = (char)('0' + spb100 / 10 % 10);
    *p++ = (char)('0' + spb100 % 10);
    return p;
}

/* ---- the long event list (step 6) -----------------------------------------------------------
 * While strips draw the scope screen, the 28,734 bytes behind the strip buffer are ours (strips.h:
 * the freed area). A decode then keeps its events there, in the area's first EVL_MAX * 4 = 8192
 * bytes: EVL_MAX events with the sample each began at (decoder.h, the long list). The rest of the
 * area is not used. When the area is not ours (strips off, another mode, the first seconds after
 * the start) a decode fills the short list in S.dec, as it always did.
 * No RAM of its own: where the list is, how many events it holds and the area's generation lie in
 * the bytes of the short list, which a long decode does not use (dec_t.ll), the switch between the
 * two in a byte that was padding (dec_t.use_ll).
 * The area can be gone between any two of our calls: a change of mode, strips switched off, a
 * restart, a stock routine that used the framebuffer as scratch memory (strips.c). So whatever
 * reads the events asks result_check() first; a long list whose memory is not what it was is
 * dropped, and the screen says "decode again" instead of showing what the bytes hold now. */
#define EVL_MAX 2048u
/* Behind the list, for a decode of DMX at 2 samples a bit or 1 (decoder.h: lr_amp2, lr_mid1, which
 * look ahead and back in the record): the record itself, LR_MAX samples of the decode source, and
 * a byte per sample for the level search and the released-bus mask. 24,192 of the 28,734 bytes. */
#define LR_MAX  8000u
_Static_assert(EVL_MAX * sizeof(ev_t) + 2 * LR_MAX <= FA_BYTES, "the long event list and a record fit the freed area");

static void dec_clear(void)                       /* no events */
{
    S.dec.nev = S.dec.lost = S.dec.use_ll = 0;
}

/* Straight after dec_init: the long list if the freed area is ours right now. `lag` = by how many
 * samples the slicer in front delays every edge (its minimum run - 1), so that the positions are
 * samples of the record. */
static void dec_begin(unsigned lag)
{
    uint8_t gen;
    uint8_t *area = fa_claim(&gen);
    if (area)
        dec_long(&S.dec, (ev_t *)(void *)area, EVL_MAX, gen);
    S.dec.lag = (uint8_t)lag;
}

/* Before the events are read. 1 = they can be: the short list, or the long one in an area that is
 * still the one it was written to. A long list that is not: no events, and a result that was on
 * screen becomes "decode again" (a hunt that goes on keeps its own line). 0 = a short list with a
 * count that cannot be (the state block survives warm resets): nothing to show. */
static int result_check(void)
{
    uint8_t gen;
    uint8_t *area;
    if (!S.dec.use_ll)
        return S.dec.nev <= DEC_MAX_EVENTS;
    area = fa_claim(&gen);
    if (area && (uint8_t *)S.dec.ll.ev == area && S.dec.ll.tag == gen && S.dec.ll.max == EVL_MAX && S.dec.ll.n <= EVL_MAX &&
        S.proto < P_COUNT)
        return 1;
    dec_clear();
    if (S.status == ST_OK)
        S.status = S.hunt == HUNT_ARM || S.hunt == HUNT_WAIT ? ST_HUNTING : ST_LOST;
    return 1;
}

/* ---- reading the stored acquisition --------------------------------------------------- */

static void feed_th(void *c, int8_t s) { th_feed(c, s); }
static void feed_ab(void *c, int8_t s) { ab_feed(c, s); }
static void feed_dec(void *c, int8_t s) { dec_feed(c, s); }

/* One readout session: the register sequence of the firmware's own CSV export (FUN_080242C4 ->
 * FUN_080424BC / FUN_0803FE94), then the FIFOs stream all n samples from one request. The memory is
 * unchanged while stopped, so every pass sees the same samples.
 * Both FIFO registers are always popped in turn, CH1 first, and a sample that is not wanted is
 * dropped. Measured on the scope (analysis/NOTES.md, "Generator loopback"): only that readout
 * returns the true record. Popping one register alone returns that channel's record from sample
 * 312 on, followed by 312 samples that are not part of it, and its start varies by a sample. */
/* A readout lets the FPGA settle once it has been put into readout mode. Measured on the scope on
 * 2026-12-01, one stopped capture of a 100 Hz sine read hundreds of times over USB (analysis/
 * step15_dev/device/repeat_reads.txt, step16_dev/device/settle.txt): without this wait 25 of 1,400
 * reads came back as a read of one FIFO register alone gives the record - from sample 312 on, and
 * the last 312 samples no part of it - though both registers were popped in turn; with it 0 of
 * 1,100. (A wait after the sample request, and one before the first sample, changed nothing and
 * are not here. Neither did waiting after the stop, nor reading more slowly.) The stock wait
 * (fw_fpga_wait) polls its register at once and goes on when it reads 1: the 1 it sees right after
 * the mode is written can be the readout before's. In a hunt that end was a false find, in a
 * decode a wrong last byte and positions 312 samples off, in `:MEMory?` a capture the PC took for
 * good. What is left: about one read in seventy is one sample early or late as a whole (no wait
 * changes that; the record is whole). (`:DECode X 301` / `X 300`, a switch to leave the wait out for
 * the bench, were taken out 2026-12-04 to make room.) */
#define READ_SETTLE_MS 2

/* A bench instrument (step 20): the capture memory read while the scope RUNS, to find out whether
 * samples can be had as a stream. The stock screen query reads its decimated window through the
 * same window engine while running and without readout mode (read_samples 0x080400B0: 0x3A = 1,
 * wait 0x3B, pop), and in roll mode the record scrolls on. `:DECode X 400 + d`, one byte in RAM2
 * (none after a start):
 *   bit 0  `:MEMory?` and `:MEMory? W` answer while running too
 *   bit 1  a readout does not enter readout mode: no 0x39, no wait for 0x4E, 0x4D alone at its end
 *   bit 2  the display window is not put back after the read
 * `:DECode X 411` / `X 410` write the FPGA's roll flag (0x26) 1 / 0; the stock firmware writes it
 * only at 100 ms/div and slower and keeps its own copy, so the value stays until that changes. */
enum { STREAM_RUNNING = 1, STREAM_NO_MODE = 2, STREAM_NO_RESTORE = 4 };
/* (stream_x: one byte of `few`, above) */
/* Its high four bits: bench probes, `:DECode X 600 + d` (d 0 .. 15; none after a start): 1 :SNAP? reads the FPGA back in
 * multimeter mode too (the picture the display shows, not the framebuffer's: how the letter keyboard's bottom rows were
 * found wrong, 2026-12-06 - the FPGA keeps about 8192 colour runs a frame, analysis/NOTES.md). ui_probe: those bits. */
FAR unsigned ui_probe(void)
{
    return stream_x >> 4;
}
/* Step 21: the time base from which the stock firmware rolls (FW_ROLL_TB). Roll is its one
 * free-running mode, and reads of the record while it rolls continue each other bit for bit
 * (measured at 100 ms/div, 2.5 kSa/s: analysis/stream_dev). `:DECode X 500 + k` puts the byte k
 * time base steps lower than the firmware set it (k = 0 .. 12), so that its own roll mode runs at
 * faster time bases; X 500 puts it back. In RAM only: a start gives the stock value. */
static RAM2 uint8_t roll_tb0;                     /* the stock value, kept at the first change (0 = not changed yet) */

static void readout_open(int32_t start, uint32_t n)
{
    if (!(stream_x & STREAM_NO_MODE)) {
        fw_fpga_write(0x39, 1);                   /* enter memory-readout mode */
        fw_delay_ms(READ_SETTLE_MS);              /* (the SysTick countdown: one ms less at the worst) */
        fw_fpga_wait(0x4E);
    }
    fw_fpga_window((uint32_t)start, n);           /* first sample (two's complement), step 1, n samples */
    fw_fpga_write(0x3A, 1);                       /* request */
    fw_fpga_wait(0x3B);                           /* data ready */
    for (int k = 0; k < 2; k++) {                 /* throwaway reads, as the export does */
        (void)fw_fpga_read(FW_FIFO_REG[0]);
        (void)fw_fpga_read(FW_FIFO_REG[1]);
    }
}

static void readout_close(void)
{
    if (!(stream_x & STREAM_NO_MODE))
        fw_fpga_write(0x39, 0);                   /* leave readout mode */
    fw_fpga_write(0x4D, 1);
}

void key_sample(void);                            /* (the list keys while a long read runs: below, at key_turn) */

/* The first n samples of the record for a one-sample consumer. ch 0 / 1 = CH1 / CH2. ch 2 = the
 * pair CH1 - CH2 (RS-485 Data+ on CH1, Data- on CH2): the consumer gets decoder.h diff_sample().
 * Samples at the ADC limits are counted; more than a few set the clip warning. The returned hash
 * (h = h * 31 + byte) lets a pass be compared with another read of the same capture. */
uint32_t fifo_read(int ch, uint32_t n, feed_fn feed, void *ctx)
{
    uint32_t h = 0, clip = 0;
    int pair = ch >= SRC_DIFF, second = ch & 1;
    int za = FW_CH_POS(0), zb = FW_CH_POS(1), kb = pair ? ana_vratio_q8() : 0;
    readout_open(0, n);
    for (uint32_t i = 0; i < n; i++) {
        int a = (int8_t)fw_fpga_read(FW_FIFO_REG[0]), b = (int8_t)fw_fpga_read(FW_FIFO_REG[1]), s;
        if (pair) {
            clip += a == 127 || a == -128 || b == 127 || b == -128;
            s = diff_sample(a, b, za, zb, kb);
        } else {
            s = second ? b : a;
            clip += s == 127 || s == -128;
        }
        h = h * 31u + (uint8_t)s;
        feed(ctx, (int8_t)s);
        if (!(i & 1023u))
            key_sample();                         /* (a decode makes the pass long: the list keys meanwhile) */
    }
    readout_close();
    if (clip > n / 512)
        S.warn |= W_CLIP;
    return h;
}

/* The slicer (decoder.h) in front of a single-sample consumer, which then sees only -128 / 127 */
struct slice_ctx {
    slice_t s;
    feed_fn inner;
    void   *ctx;
};

static void feed_slice(void *c, int8_t v)
{
    struct slice_ctx *x = c;
    x->inner(x->ctx, slice_feed(&x->s, v) ? 127 : -128);
}

struct proto_ctx {
    proto_t *p;
    dec_t   *d;
    int16_t  th, th2;
    uint8_t  inv, pr;
};

static void feed_proto(void *c, int8_t s)
{
    struct proto_ctx *x = c;
    proto_feed1(x->p, x->pr, x->d, (uint8_t)((s > x->th) ^ x->inv));
}

/* I2C and SPI: each line through a slicer of its own (its band from its own swing), so ringing on a clock edge that
 * crosses the middle is no second edge (2026-12-06, from the OpenOSC comparison: before, both lines were compared
 * with their threshold sample by sample). */
struct slice2_ctx {
    slice_t a, b;
    struct proto_ctx *c;
};

static void feed_slice2(void *c, int8_t a, int8_t b)
{
    struct slice2_ctx *x = c;
    proto_feed2(x->c->p, x->c->pr, x->c->d, (uint8_t)(slice_feed(&x->a, a) ^ x->c->inv),
                (uint8_t)(slice_feed(&x->b, b) ^ x->c->inv));
}

/* The first n samples of the record, both channels (I2C, SPI, Math). */
uint32_t fifo_read2(uint32_t n, feed2_fn feed, void *ctx)
{
    uint32_t h = 0;
    readout_open(0, n);
    for (uint32_t i = 0; i < n; i++) {
        int8_t a = (int8_t)fw_fpga_read(FW_FIFO_REG[0]), b = (int8_t)fw_fpga_read(FW_FIFO_REG[1]);
        h = h * 31u + (uint8_t)a;
        feed(ctx, a, b);
        if (!(i & 1023u))
            key_sample();
    }
    readout_close();
    return h;
}

/* After reading the record: the readout window (0, 1, n) is still in the FPGA, and a stopped
 * screen is redrawn through it - showing the first samples of the record instead of the screen
 * window. Put the firmware's display window back (the firmware's own CSV export misses this). */
static void readout_done(void)
{
    if (stream_x & STREAM_NO_RESTORE)             /* (the bench instrument of step 20) */
        return;
    if (fw_is_stopped())
        fw_acq_apply(1);
    fw_redraw_wave();
}

static const char *mode_name(int m)
{
    return m < P_COUNT ? proto_name(m) : ana_name(m);
}

/* The decode pass for UART-type protocols with polarity `inv`, through the slicer. */
static void uart_pass(int pr, int ch, uint32_t n, unsigned inv, int band)
{
    unsigned fmt = S.fmt % 6, minrun = S.spb_q8 >> 10 > 2 ? S.spb_q8 >> 10 : 2;   /* a quarter bit */
    struct slice_ctx sc;
    int fmtd = pr == P_UART || pr == P_MODBUS;    /* the Format row's format (Modbus RTU: 8E1 by the standard) */
    if (fmtd)
        dec_init(&S.dec, S.thresh, S.spb_q8, fmt >= 4 ? 7 : 8, fmt == 1 ? 2 : 1);
    else
        dec_init(&S.dec, S.thresh, S.spb_q8, 8, pr == P_DMX ? 2 : 1);
    if (fmtd)
        S.dec.parity = (uint8_t)(fmt == 2 || fmt == 4 ? 1 : fmt == 3 || fmt == 5 ? 2 : 0);
    if (pr == P_MODBUS)
        S.dec.need_idle |= DEC_GAPS;              /* frames by silence */
    S.dec.invert = (uint8_t)inv;
    dec_begin(minrun - 1);
    slice_init(&sc.s, S.thresh, band, minrun);
    sc.inner = feed_dec;
    sc.ctx = &S.dec;
    S.sum[2] = fifo_read(ch, n, feed_slice, &sc);
    S.dec.glitch = (uint8_t)(S.dec.glitch + sc.s.drops > 255 ? 255 : S.dec.glitch + sc.s.drops);   /* (the decoder's and the slicer's) */
}

/* How good the decode in S.dec is, higher = better: fewer bytes with a framing or parity error
 * first, then more good bytes (there are at most EVL_MAX of either). Above 0 = good bytes and not
 * one bad. */
static int byte_score(void)
{
    int s = 0;
    for (unsigned k = 0; k < ev_count(&S.dec); k++) {
        unsigned ty = ev_type(&S.dec, k);
        s += ty == EV_BYTE ? 1 : ty == EV_BYTE_ERR ? -4096 : 0;
    }
    return s;
}

/* (step 55) The polarity's measure: the bytes framed after the decoder was in step - after an idle of a whole frame or a
 * BREAK (no EV_WEAK in the long list; the short list keeps no flag: after its first BREAK, or every byte when it has
 * none - a UART line has no BREAK, and read upside down its idle becomes one). A record that begins inside a frame has
 * framing errors before that in the right polarity too, and a DMX line read upside down can be rubbish without one
 * (the idle between frames becomes a long break): those first bytes say nothing about the polarity.
 * A decode that got in step beats one that did not; of two, fewer errors after it; neither: byte_score. */
static int sync_score(void)
{
    unsigned bad = 0, synced = 0, brk = 1;
    if (!S.dec.use_ll)
        for (unsigned k = 0; k < ev_count(&S.dec); k++)
            if (ev_type(&S.dec, k) == EV_BREAK) {
                brk = 0;                          /* in step from its first BREAK on */
                break;
            }
    for (unsigned k = 0; k < ev_count(&S.dec); k++) {
        unsigned ty = ev_type(&S.dec, k);
        if (ty == EV_BREAK)
            brk = 1;
        else if (ty <= EV_BYTE_ERR && (S.dec.use_ll ? !ev_weak(&S.dec, k) : brk)) {
            synced++;
            bad += ty == EV_BYTE_ERR;
        }
    }
    return synced ? (1 << 20) - (int)bad : byte_score();
}

static int decode_capture(int pr, int two, int ch, uint32_t n);

/* One decode of the other protocols (not UART-type) with polarity `inv`: I2C and SPI through a slicer per line, CAN with
 * a quarter-bit minimum pulse, the rest with the band only. */
static __attribute__((noinline)) void proto_pass(int pr, int two, int ch, uint32_t n, unsigned inv, int band, int band2, uint32_t rate)
{
    struct proto_ctx c = {&S.u.pr, &S.dec, S.thresh, S.thresh2, (uint8_t)inv, (uint8_t)pr};
    unsigned minrun = !two && pr == P_CAN && S.spb_q8 >> 10 > 1 ? S.spb_q8 >> 10 : 1;
    dec_init(&S.dec, S.thresh, S.spb_q8 ? S.spb_q8 : 0x100, 8, 1);
    S.dec.invert = (uint8_t)inv;
    dec_begin(minrun - 1);
    proto_init(&S.u.pr, pr, rate, S.spb_q8);
    if (two) {                                    /* I2C, SPI: a band on each line (feed_slice2) */
        struct slice2_ctx s2;
        slice_init(&s2.a, S.thresh, band, 1);
        slice_init(&s2.b, S.thresh2, band2, 1);
        s2.c = &c;
        S.sum[2] = fifo_read2(n, feed_slice2, &s2);
    } else {                                      /* CAN: quarter-bit minimum pulse; others: band only */
        struct slice_ctx sc;
        slice_init(&sc.s, S.thresh, band, minrun);
        sc.inner = feed_proto;
        sc.ctx = &c;
        S.sum[2] = fifo_read(ch, n, feed_slice, &sc);
    }
    proto_finish(&S.u.pr, pr, &S.dec);
}

static unsigned can_good(void)                    /* CAN frames with a right CRC and no stuff error in S.dec (proto.c can_end) */
{
    unsigned g = 0;
    for (unsigned k = 0; k < ev_count(&S.dec); k++)
        g += ev_type(&S.dec, k) == EV_MAB && (ev_val(&S.dec, k) & 5u) == 1u;
    return g;
}

/* ---- DMX / RDM at 1.0 ms/div and 2.0 ms/div: 2 samples a bit and 1 (step 6, stage B) --------------
 * The streaming decoder needs 2.5 samples a bit. At 500 kSa/s and 250 kSa/s a 250 kbit/s line is
 * decoded by lr_amp2 / lr_mid1 instead (decoder.h; what they can do: analysis/low_rate_decode.md).
 * They work on the record in memory, so they need the freed area (strips on): without it the status
 * says so. Bytes they flag as uncertain are shown with a '?' and counted; they are no errors.
 * Which decoder: lr_kind, after the bit-rate estimate. Every record the streaming decoder could
 * read before still goes to it (an estimate of 2.5 samples a bit or more = a slower line in DMX
 * mode) - except at 250 kSa/s when runs of a single sample are common: bits of one sample, which
 * the estimate does not count. */
static unsigned lr_kind(uint32_t rate)            /* 2 = lr_amp2, 1 = lr_mid1, 0 = the streaming decoder */
{
    if (rate == 500000u)
        return S.spb_q8 < 640 ? 2 : 0;
    if (rate == 250000u) {
        unsigned total = 0;
        for (unsigned l = 1; l < AB_MAX_RUN; l++)
            total += S.u.ab.hist[l];
        return S.spb_q8 < 640 || (S.u.ab.hist[1] >= 2 && S.u.ab.hist[1] * 16u >= total) ? 1 : 0;
    }
    return 0;
}

static void feed_store(void *c, int8_t s)
{
    int8_t **p = c;
    *(*p)++ = s;
}

/* One low-rate decode with polarity `inv`: the record into the area, levels, the released-bus mask,
 * the decoder. The caller has seen that the area is ours and that n <= LR_MAX. */
static void lr_pass(int ch, uint32_t n, unsigned kind, unsigned inv)
{
    uint8_t gen;
    int8_t *y = (int8_t *)fa_claim(&gen) + EVL_MAX * sizeof(ev_t), *w = y;
    uint8_t *rel = (uint8_t *)y + LR_MAX;
    lr_levels_t lv;
    S.sum[2] = fifo_read(ch, n, feed_store, &w);
    if (inv)
        lr_flip(y, n);
    dec_init(&S.dec, 0, (uint16_t)(kind << 8), 8, 2);
    S.dec.invert = (uint8_t)inv;
    dec_begin(0);
    if (!lr_levels(y, n, rel, &S.u.th, &lv))       /* (the histogram of the first pass is not needed any more) */
        return;
    S.thresh = lv.mark_thr;
    lr_released(y, n, &lv, rel);
    if (kind == 2)
        lr_amp2(&S.dec, y, rel, n, &lv);
    else
        lr_mid1(&S.dec, y, rel, n, &lv);
}

/* Decode the stopped acquisition into S.dec; S.status = ST_OK / ST_NO_LEVELS / ST_NO_PACKET / ST_NO_BAUD.
 * Analysis modes: analyse it instead (ANA); returns 1 when the hunt should stop (Mask fail).
 * The decoders run in decode_capture, so their locals are not on the stack under ana_run. */
static int run_decode(void)
{
    uint32_t n = record_len();
    S.page = S.pkt = S.sub = 0;
    trig_note();
    dec_clear();
    S.sum[0] = S.sum[1] = S.sum[2] = 0;
    S.warn = 0;

    int pr = S.proto < P_COUNT ? S.proto : P_DMX;
    int two = S.proto < P_COUNT && proto_channels(pr) == 2, ch = two ? 0 : S.ch < SRC_COUNT ? S.ch : 0;
    int both = two || ch == SRC_DIFF || (S.proto == M_MATH && S.aopt < 2);
    for (int c = 0; c < 2; c++)                   /* the channels this run reads */
        if (both || c == ch) {
            if (FW_CH_COUPLING(c))
                S.warn |= W_AC;
            if (!FW_CH_ON(c))
                S.warn |= W_OFF;
        }
    if (S.proto >= P_COUNT) {
        int stop = ana_run(ANA, S.proto, S.aopt, ch, n, sample_rate());
        S.status = ST_OK;
        readout_done();
        return stop;
    }
    return decode_capture(pr, two, ch, n);
}

static __attribute__((noinline)) int decode_capture(int pr, int two, int ch, uint32_t n)
{
    uint32_t rate = sample_rate(), baud = pr != P_DMX && S.baud < N_BAUDS ? BAUDS[S.baud] : 0;
    unsigned inv = S.fmt >= 6;
    int lo = 0, hi = 0, band = 0, band2 = 0;
    pkt_proto(pr);

    th_init(&S.u.th);
    S.sum[0] = fifo_read(ch, n, feed_th, &S.u.th);
    S.thresh = th_estimate(&S.u.th, (uint16_t)n);
    if (th_range(&S.u.th, (uint16_t)n, &lo, &hi))
        band = (hi - lo) / 16 > 2 ? (hi - lo) / 16 : 2;   /* hysteresis: +-1/16 of the swing */
    if (ch == SRC_DIFF && lo < -band && hi > band)
        S.thresh = 0;                             /* a pair is decided at 0 V, like a receiver */
    if (two && S.thresh != -32768) {
        th_init(&S.u.th);
        fifo_read(1, n, feed_th, &S.u.th);
        S.thresh2 = th_estimate(&S.u.th, (uint16_t)n);
        if (S.thresh2 == -32768)
            S.thresh = -32768;
        if (th_range(&S.u.th, (uint16_t)n, &lo, &hi))
            band2 = (hi - lo) / 16 > 2 ? (hi - lo) / 16 : 2;
    }
    if (S.thresh == -32768) {                     /* not two levels: a flat line, or one that is alive without a packet */
        S.status = th_span(&S.u.th) >= ALIVE_BINS ? ST_NO_PACKET : ST_NO_LEVELS;
        goto done;
    }
    S.spb_q8 = 0;
    if (pr <= P_LIN || pr == P_CAN || pr == P_MODBUS) {   /* bit-rate based: auto-baud or the set rate */
        if (baud) {
            S.spb_q8 = (uint16_t)((rate / baud) * 256u + (rate % baud) * 256u / baud);
        } else {
            struct slice_ctx sc;
            ab_init(&S.u.ab, S.thresh);
            slice_init(&sc.s, S.thresh, band, 1);
            sc.inner = feed_ab;
            sc.ctx = &S.u.ab;
            S.sum[1] = fifo_read(ch, n, feed_slice, &sc);
            S.spb_q8 = ab_estimate_q8(&S.u.ab);
        }
        unsigned lr = pr == P_DMX ? lr_kind(rate) : 0;
        if (lr) {                                 /* DMX at 2 samples a bit or 1: the record in the freed area */
            uint8_t gen;
            int first;
            if (n > LR_MAX || !fa_claim(&gen)) {
                S.status = ST_NO_AREA;
                goto done;
            }
            S.spb_q8 = (uint16_t)(lr << 8);
            lr_pass(ch, n, lr, inv);
            first = byte_score();
            if (first <= 0) {                     /* no good byte, or a bad one: the other polarity, the better stays */
                lr_pass(ch, n, lr, !inv);
                if (byte_score() <= first)
                    lr_pass(ch, n, lr, inv);
            }
            S.status = ST_OK;
            goto done;
        }
        if (S.spb_q8 < 640) {                     /* < 2.5 samples per bit: can't decode reliably */
            S.status = ST_NO_BAUD;
            goto done;
        }
    }
    if (pr == P_WS2812 && rate < 5000000u) {      /* WS2812 bits are 0.4 / 0.8 us pulses */
        S.status = ST_NO_BAUD;
        goto done;
    }
    if (pr <= P_LIN || pr == P_MODBUS) {          /* UART-type: the bytes through uart_pass */
        /* A pair wired the other way round (or the B line probed) reads as rubbish, and rubbish
         * can hold more good bytes than bad ones (the generator's frame upside down: 94 good, 80
         * bad). So when a pass that saw activity has any bad byte, or no good one, the other
         * polarity is decoded too, and the better result stays (sync_score, step 55: by the bytes
         * after the decoder got in step); a tie keeps the polarity that was set. */
        uart_pass(pr, ch, n, inv, band);
        if (ev_count(&S.dec) && byte_score() <= 0) {
            int first = sync_score();
            uart_pass(pr, ch, n, !inv, band);
            if (sync_score() <= first)
                uart_pass(pr, ch, n, inv, band);
        }
        /* The bit time from the signal is the shortest common run, and that can be two bits or three: a DMX universe
         * of zeros has no run of one bit (start bit and eight zeros, then two stop bits), and the estimate lands on
         * about twice the bit time. When the decode is not clean, DMX tries its nominal 250 kbit/s, UART and LIN half
         * and a third of the estimate, and the best decode stays (2026-12-06, from the OpenOSC comparison). */
        if (!baud && byte_score() <= 0) {         /* (each in both polarities: a wrong bit time can make either look better) */
            uint16_t est = S.spb_q8, best = est, c[2];
            int top = byte_score();
            unsigned bpol = S.dec.invert, last = 4;
            c[0] = pr == P_DMX ? (uint16_t)((rate / 250000u) * 256u + (rate % 250000u) * 256u / 250000u) : (uint16_t)(est / 2u);
            c[1] = pr == P_DMX ? 0 : (uint16_t)(est / 3u);
            for (unsigned k = 0; k < 4; k++) {
                if (c[k >> 1] < 640 || c[k >> 1] == est)
                    continue;
                S.spb_q8 = c[k >> 1];
                uart_pass(pr, ch, n, (k & 1) ^ inv, band);
                last = k;
                if (byte_score() > top) {
                    top = byte_score();
                    best = c[k >> 1];
                    bpol = (k & 1) ^ inv;
                }
            }
            if (last < 4 && (S.spb_q8 != best || S.dec.invert != bpol)) {
                S.spb_q8 = best;
                uart_pass(pr, ch, n, bpol, band);
            }
        }
    } else {
        proto_pass(pr, two, ch, n, inv, band, band2, rate);
        if (pr == P_CAN && !can_good()) {         /* (step 50) CANH - CANL: dominant is the high level there */
            proto_pass(pr, two, ch, n, !inv, band, band2, rate);
            if (!can_good())                      /* neither: the first, with its errors to see */
                proto_pass(pr, two, ch, n, inv, band, band2, rate);
        }
    }
    S.status = ST_OK;
done:
    readout_done();
    return 0;
}

/* ---- the packet log (step 9) ---------------------------------------------------------------
 * A ring of the PLOG_MAX most recent packets, across captures: what a manual Run decoded, and of a
 * hunt's or a logging run's captures the packets that pass the filter (the ones the file log
 * writes). An entry is 12 bytes: the time since the log was cleared (the firmware's ms tick) and
 * the packet as packets.h plog_t keeps it; the text of a row is made from that when it is shown.
 * It lives in RAM2 (ram2.h: zeroed at every start, 1,628 of its 3,016 bytes): it survives a change
 * of mode and the loss of the freed area, and is empty after a restart. The running number of the
 * newest entry is `total` (16 bits: after 65535 comes 0).
 * On the scope: the Decode list's last row "Packet log >" opens it as a full-width list, newest at
 * the bottom, "Clear log" below it; Back returns to the Decode list. For the PC: `:DECode? L`. */
#define PLOG_MAX FW_PLOG_MAX         /* 128; fewer where RAM2 also holds the state block (fw_port.h) */
#define ROW_PLOG_AT 12u            /* the Decode list's row "Packet log" (asserted where the rows are named) */
static RAM2 struct {
    uint32_t t0;                   /* FW_MS when the log was cleared (0: the start) */
    uint16_t total, bad;           /* packets logged since then (the running number: wraps), and the bad ones among them (stops at 65535) */
    uint8_t  head;                 /* where the next entry goes */
    uint8_t  count;                /* entries in the ring */
    uint8_t  open;                 /* 1 = the list is on screen in place of the Decode list */
    struct {
        uint32_t t_ms;
        plog_t   p;
    } e[PLOG_MAX];
    char     text[80];             /* the row being drawn, or the PC's line */
} L;

static void plog_clear(void)
{
    L.t0 = FW_MS;
    L.total = L.bad = 0;
    L.head = L.count = 0;
    if (L.open)
        S.menu.sel = S.menu.top = 0;
}

static void plog_add(unsigned k)                  /* packet k of the decode in S.dec */
{
    char res[PLOG_RES];
    unsigned newest = L.count ? L.count - 1u : 0;
    if (!pkt_log(&S.dec, k, &L.e[L.head].p))
        return;
    L.e[L.head].t_ms = FW_MS - L.t0;
    L.total++;
    if (plog_result(&L.e[L.head].p, res, ' ') && L.bad < 0xFFFF)
        L.bad++;
    L.head = (uint8_t)((L.head + 1u) % PLOG_MAX);
    if (L.count < PLOG_MAX)
        L.count++;
    if (L.open && S.menu.sel >= newest) {         /* the list is open at its end: it follows */
        S.menu.sel = (uint8_t)(S.menu.sel == newest ? L.count - 1u : L.count);
        S.menu.top = (uint8_t)(S.menu.sel >= MENU_VISIBLE_ROWS ? S.menu.sel - (MENU_VISIBLE_ROWS - 1) : 0);
    }
}

static void plog_run(void)                        /* after a manual Run: every packet it found */
{
    unsigned np = S.status == ST_OK && S.proto < P_COUNT ? pkt_count(&S.dec) : 0;
    for (unsigned k = 0; k < np; k++)
        plog_add(k);
}

static unsigned plog_at(unsigned row)             /* ring index of list row `row` (0 = the oldest entry) */
{
    return (L.head + PLOG_MAX - L.count + row) % PLOG_MAX;
}

/* "41 12.345 DMX 512 slots, start 00" (number, seconds, packet) into L.text; the result into res */
static void plog_row(unsigned row, char *res, char sep)
{
    unsigned i = plog_at(row);
    char *p = put_uint(L.text, (uint16_t)(L.total - (L.count - 1u - row)));
    uint32_t ms = L.e[i].t_ms;
    *p++ = ' ';
    p = put_uint(p, ms / 1000);
    *p++ = '.';
    *p++ = (char)('0' + ms / 100 % 10);
    *p++ = (char)('0' + ms / 10 % 10);
    *p++ = (char)('0' + ms % 10);
    *p++ = ' ';
    if (sep == ':') {                             /* the PC's line: the result is its third word */
        plog_result(&L.e[i].p, p, sep);
        while (*p)
            p++;
        *p++ = ' ';
    } else {
        plog_result(&L.e[i].p, res, sep);
    }
    plog_summary(&L.e[i].p, p);
}

static const char *plog_label(unsigned row)
{
    char res[PLOG_RES];
    if (row >= L.count)
        return "Clear log";
    plog_row(row, res, ' ');
    return L.text;
}

static int plog_value(unsigned row, char *out)
{
    if (row >= L.count)
        *put_str(out, ">") = 0;
    else
        plog_result(&L.e[plog_at(row)].p, out, ' ');
    return MV_TEXT;
}

static void plog_change(unsigned row, int dir)
{
    if (row >= L.count && dir > 0)
        plog_clear();
}

/* The list: a row per entry, oldest first, then "Clear log". Its title line has the totals. */
static void plog_def(menu_def_t *def, char *title)
{
    char *p = put_str(title, "LOG ");
    p = put_uint(p, L.total);
    p = put_str(p, L.total == 1 ? " packet, " : " packets, ");
    p = put_uint(p, L.bad);
    *put_str(p, " bad") = 0;
    def->title = title;
    def->nrows = (uint8_t)(L.count + 1u);
    def->label = plog_label;
    def->value = plog_value;
    def->change = plog_change;
}

static void plog_show(int on)                     /* open it (at its newest entry), or go back to the Decode list */
{
    L.open = (uint8_t)on;
    S.menu.sel = (uint8_t)(on ? (L.count ? L.count - 1u : 0) : ROW_PLOG_AT);
    S.menu.top = (uint8_t)(S.menu.sel >= MENU_VISIBLE_ROWS ? S.menu.sel - (MENU_VISIBLE_ROWS - 1) : 0);
}

static __attribute__((noinline)) void plog_draw(void *fb)
{
    menu_def_t def;
    char title[40];
    menu_state_t t = S.menu;
    t.flags = MENU_OPEN | MENU_FULL;              /* always the full width, for what its rows say */
    if (t.sel > L.count)                          /* (cleared, or the state block is older than the log) */
        t.sel = t.top = 0;
    plog_def(&def, title);
    menu_draw(&t, &def, fb);
}

static int plog_key(int key)                      /* a key while the list is open: 1 = used */
{
    menu_def_t def;
    char title[40];
    if (key == KEY_BACK) {
        plog_show(0);
        return 1;
    }
    plog_def(&def, title);
    if (S.menu.sel > L.count)
        S.menu.sel = S.menu.top = 0;
    return menu_key(&S.menu, &def, key);
}

/* ---- serial output and logger ------------------------------------------------------------ */

static void uart_str(const char *s)
{
    while (*s)
        fw_uart0_putc(*s++);
}

/* Serial On: a header line, then one line per packet (packets.c pkt_emit). */
static void emit_uart(void)
{
    if (!S.uart || !result_check() || S.status != ST_OK)
        return;
    char line[PKT_LINE], *p = line;
    if (S.proto >= P_COUNT) {                     /* analysis: its text lines */
        uart_str("# ");
        uart_str(ana_name(S.proto));
        fw_uart0_putc('\n');
        for (unsigned l = 0; l < ANA_LINES; l++)
            if (ana_line(ANA, S.proto, S.aopt, S.ch, l, line)) {
                uart_str(line);
                fw_uart0_putc('\n');
            }
        return;
    }
    unsigned np = pkt_count(&S.dec);
    pkt_proto(S.proto < P_COUNT ? S.proto : P_DMX);
    p = put_str(p, "# ");
    p = put_str(p, mode_name(S.proto));
    p = put_str(p, " spb=");
    p = put_spb(p);
    p = put_str(p, " events=");
    p = put_uint(p, ev_count(&S.dec));
    p = put_str(p, ev_lost(&S.dec) ? "+ packets=" : " packets=");
    p = put_uint(p, np);
    *p = 0;
    uart_str(line);
    fw_uart0_putc('\n');
    for (unsigned k = 0; k < np; k++) {
        put_trig(fw_uart0_putc, k);
        pkt_emit(&S.dec, k, fw_uart0_putc);
        fw_uart0_putc('\n');
    }
}

static void log_putc(int c)
{
    char ch = (char)c;
    unsigned bw;
    if (S.log_open && !S.log_err)
        S.log_err = (uint8_t)fw_f_write(FW_FIL, &ch, 1, &bw);
}

static void log_str(const char *s)
{
    while (*s)
        log_putc(*s++);
}

static void log_close(void)
{
    if (S.log_open && FW_FIL_U32(0) == FW_FATFS && FW_FIL_U32(16) == S.log_sclust &&
        FW_FIL_U32(28) == S.log_dsect)
        fw_f_close(FW_FIL);                       /* only if the FIL is still ours */
    S.log_open = 0;
}

/* Open 1:/DECODE.TXT (or 1:/DMM.TXT) for appending, or check that the open FIL is still ours (the
 * firmware uses the same object for its own saves; then reopen). Never while the drive is
 * exported over USB. */
static int log_ready(int which)
{
    if (FW_USB_HID != 1) {
        S.log_open = 0;
        return 0;
    }
    if (S.log_open == which && FW_FIL_U32(0) == FW_FATFS && (FW_FIL_FLAG & FA_WRITE) &&
        FW_FIL_U32(16) == S.log_sclust && FW_FIL_U32(28) == S.log_dsect)
        return 1;
    log_close();                                  /* the other file, if it is still ours */
    S.log_err = (uint8_t)fw_f_open(FW_FIL, which == LOG_DMM ? "1:/DMM.TXT" : "1:/DECODE.TXT",
                                   FA_OPEN_ALWAYS | FA_WRITE | FW_LSEEK_READS);
    if (S.log_err)
        return 0;
    S.log_err = (uint8_t)fw_f_lseek(FW_FIL, FW_FIL_U32(12));       /* append: seek to fsize */
    if (S.log_err)
        return 0;
    S.log_open = (uint8_t)which;
    S.log_sync = FW_MS;
    return 1;
}

static void log_time(void)
{
    char t[16], *p;
    uint32_t ms = FW_MS;
    p = put_str(t, "t=");
    p = put_uint(p, ms / 1000);
    *p++ = '.';
    *p++ = (char)('0' + ms / 100 % 10);
    *p++ = (char)('0' + ms / 10 % 10);
    *p++ = (char)('0' + ms % 10);
    *p++ = ' ';
    *p = 0;
    log_str(t);
}

/* After what was appended: the FIL as we left it (log_ready tells by it whether the file is still
 * ours), and the count the report shows. */
static void log_done(unsigned rows)
{
    S.log_sclust = FW_FIL_U32(16);
    S.log_dsect = FW_FIL_U32(28);
    if (S.logged < 0xFFFF)
        S.logged = (uint16_t)(S.logged + rows);
}

/* Append packet k: "t=<s since power-on> [trig=<time from the trigger> ]<packet line>" */
static void log_packet(unsigned k)
{
    if (!log_ready(LOG_DECODE))
        return;
    log_time();
    put_trig(log_putc, k);
    pkt_emit(&S.dec, k, log_putc);
    log_str("\r\n");
    log_done(1);
}

#ifndef FW_TARGET_C06                             /* (c06: the multimeter's log is not there: log_dmm) */
static void log_bounded(const char *s, unsigned max)    /* a firmware string; Omega -> "Ohm" */
{
    for (unsigned i = 0; i < max && s[i]; i++) {
        if ((uint8_t)s[i] == 0xCE && (uint8_t)s[i + 1] == 0xA9) {
            log_str("Ohm");
            i++;
        } else {
            log_putc(s[i]);
        }
    }
}

/* DMM mode with Log On and the stock multimeter screen (Meter screen = Stock): "t=12.345 DCV 1.2345 V"
 * once per second to 1:/DMM.TXT. With the meter screen of meter.c the file gets one row per interval
 * instead, through the six routines further down. Not on c06 (OWON's V6.1.0): the reading's bytes it reads are not
 * established for that program's meter (tools/targets/c06.py UNSURE; the end of meter.c), so nothing is logged in
 * multimeter mode there. */
static void log_dmm(void)
{
    static const char *const fn[] = {"?", "ACV", "DCV", "Diode", "C", "R", "ACA", "DCA", "Cont"};
    if (FW_MS - DMM_LAST < DMM_LOG_MS || !log_ready(LOG_DMM))
        return;
    DMM_LAST = FW_MS;
    log_time();
    log_str(fn[FW_DMM_FUNC <= 8 ? FW_DMM_FUNC : 0]);
    log_putc(' ');
    log_bounded(FW_DMM_VALUE, 10);
    log_bounded(FW_DMM_UNIT, 8);
    if (FW_DMM_HOLD)
        log_str(" hold");
    log_str("\r\n");
    log_done(1);
}
#endif

/* Analysis with Log On (Meas): one line per capture, its overlay lines joined with " | " */
static void log_analysis(void)
{
    char line[PKT_LINE];
    if (!log_ready(LOG_DECODE))
        return;
    log_time();
    for (unsigned l = 0, n = 0; l < ANA_LINES; l++)
        if (ana_line(ANA, S.proto, S.aopt, S.ch, l, line)) {
            if (n++)
                log_str(" | ");
            log_str(line);
        }
    log_str("\r\n");
    log_done(1);
}

static void log_toggled(void)                    /* Log On: count from 0; Log Off: close */
{
    if (S.logging) {
        S.logged = 0;
        S.log_err = 0;
    } else {
        log_close();
    }
}

/* The logger's file for the meter screen (meter.h) */
int dmm_log_on(void)
{
    return S.logging;
}

void dmm_log_switch(void)
{
    S.logging ^= 1;
    log_toggled();
}

int dmm_log_begin(void)
{
    int was = S.log_open == LOG_DMM;
    return log_ready(LOG_DMM) ? 2 - was : 0;
}

void dmm_log_str(const char *s)
{
    log_str(s);
}

void dmm_log_end(int rows)
{
    log_done((unsigned)rows);
}

int dmm_log_error(void)
{
    return S.log_err;
}

static void log_tick(void)
{
    if (S.log_open && FW_MS - S.log_sync > LOG_SYNC_MS && log_ready(S.log_open)) {
        S.log_err = (uint8_t)fw_f_sync(FW_FIL);
        S.log_sync = FW_MS;
        S.log_sclust = FW_FIL_U32(16);
        S.log_dsect = FW_FIL_U32(28);
    }
}

/* ---- packet hunt ------------------------------------------------------------------------- */

/* (step 52) 1 + the trigger sweep when the hunt began (0 Auto, 1 Normal, 2 Single), 0 = none: a hunt arms single shots,
 * and one stopped without a find (STOP, the Stop key, a new Mode) sets this sweep again - a find keeps Single, so that
 * its capture stays on the screen. Not when the hunt was given up because the scope left scope mode. */
static RAM2 uint8_t hunt_sweep;
static RAM2 uint16_t gen_at, gen_code;            /* (step 53) `:DECode GEN L`: the next table sample, the last run's code */

static int bode_ending(void);                     /* (below) */
static void hunt_cancel(void)                     /* after hunt_stop(), for a hunt stopped by hand */
{
    unsigned w = hunt_sweep;
    if (bode_ending())                            /* (a Bode sweep: bode_finish puts the sweep mode back, with the rest) */
        return;
    hunt_sweep = 0;
    if (w == 1 || w == 2)                         /* (Single before: nothing to put back) */
        if (FW_MODE == 0 && FW_TRIG_SWEEP == 2)
            fw_set_sweep(w == 1 ? FW_SWEEP_AUTO : "NORM");
}

/* (Bode) Start and Stop of the sweep as offsets from their defaults (analyze.h BODE_F0_DEFAULT: 100 Hz, 1 MHz), so that
 * the zeroes of a fresh start are the defaults. In RAM2: written by the settings list and `:DECode OPT`. */
static RAM2 uint8_t bode_f[2];                    /* bits 0 .. 4 the offset; bits 6, 7 of [0]: the plot screen (RAM2 has no byte to spare); */
#define BODE_END 0x20u                            /* of [0]: a sweep was stopped or has ended: decode_task puts the scope back (bode_work) */
#define BODE_GO  0x20u                            /* of [1]: start a sweep, from decode_task */
#define BODE_ASK 0x40u                            /* of [1]: "the generator output goes ON" is on the plot, the next Run starts */
#define BODE_YES 0x80u                            /* of [1]: it was answered since the screen was opened */
enum { PLOT_OFF, PLOT_FFT, PLOT_BODE };
static unsigned bode_set_idx(int stop)
{
    return ((stop ? BODE_F1_DEFAULT : BODE_F0_DEFAULT) + (bode_f[stop] & 31u)) % BODE_FREQS;
}
static void bode_set_put(int stop, unsigned idx)  /* Start or Stop to a frequency's index */
{
    bode_f[stop] = (uint8_t)((bode_f[stop] & 0xE0u) | (idx + BODE_FREQS - (stop ? BODE_F1_DEFAULT : BODE_F0_DEFAULT)) % BODE_FREQS);
}
static unsigned plot_mode(void)                   /* PLOT_*; the plot's marker is the sweep's (analyze.c) */
{
    return bode_f[0] >> 6;
}
static void plot_mode_set(unsigned m)
{
    bode_f[0] = (uint8_t)((bode_f[0] & 63u) | m << 6);
}
static int bode_ending(void)
{
    return (bode_f[0] & BODE_END) != 0;
}

/* ---- the plot screen (2026-12-12): Bode on a screen of its own, in place of the scope screen ------------------------
 * Chosen in the Horizontal list (scope_lists.c, the row that was "XY mode"). While it is on, draw_ours paints the
 * whole screen under the stock header (plot_draw: black over the FPGA's grid and traces, the plot by analyze.c, four
 * soft keys of ours), the soft keys and arrows are ours (plot_key), and the Decode list and the result list open over
 * it as they do over the scope screen with the Decode bar (bar_shown counts the plot as that bar). Back leaves it. */
#if defined(FW_TARGET_C11) || defined(FW_TARGET_C06)
/* OWON's own FFT and Wave Calc (V11.0.0 and V6.1.0 only, the c11 and c06 targets: settings +0x1E8 / +0x15A, which
 * fw_target.h names FW_STOCK_FFT_ON / FW_STOCK_WCALC_ON from tools/targets/c11.py / c06.py; analysis/firmware_compare/
 * c11_fft.md 6, c11_port.md 6; V6 has V11's FFT and Wave Calc: c06_port.md).
 * While either is on, the stock program reads the sample FIFOs on every pass of a running scope and draws its trace as
 * reference R1 (register 0x75 := 1). The patch keeps out of its way: the plot screen stands down as in XY mode
 * (plot_on), the Horizontal list's row says so and refuses (scope_lists.c), and no hunt starts or goes on (hunt_start,
 * hunt_tick: a hunt arms single shots and reads the FIFOs). A decode of a stopped capture and the one-shot reads of
 * commands stay: the stock FFT reads nothing while stopped, and everything runs in the one main loop, one after the
 * other. 1 = the FFT, 2 = Wave Calc, 0 = neither. */
int decode_stock_plot(void)
{
    return FW_STOCK_FFT_ON ? 1 : FW_STOCK_WCALC_ON ? 2 : 0;
}
#define STOCK_PLOT() decode_stock_plot()
#else
#define STOCK_PLOT() 0
#endif

static int plot_on(void)
{
    return S.magic == MAGIC && FW_MODE == 0 && plot_mode() != PLOT_OFF && !FW_XY && !STOCK_PLOT();
}

/* (Bode) The sweep sets the time base, and a stopped scope takes only the time bases of its record (it zooms): so the
 * scope runs (sweep Auto) while the first frequency is set, and again while everything is put back; then the sweep mode
 * it had, Single too (it is armed again). */
static void bode_finish(void)
{
    unsigned w = hunt_sweep;
    hunt_sweep = 0;
    if (FW_MODE == 0)
        fw_set_sweep(FW_SWEEP_AUTO);
    ana_bode_end(ANA);                            /* time base, V/div and the generator's frequency as they were */
    if (FW_MODE == 0 && w >= 2)
        fw_set_sweep(w == 2 ? "NORM" : "SING");
}

static void hunt_start(void)
{
    if (S.hunt >= HUNT_UPDATE)                    /* an update or restart is on its way */
        return;
#if defined(FW_TARGET_C11) || defined(FW_TARGET_C06)
    if (STOCK_PLOT())                             /* OWON's FFT or Wave Calc reads the FIFOs: no hunt of ours (above) */
        return;
#endif
    hunt_sweep = (uint8_t)(1u + (FW_TRIG_SWEEP < 3 ? FW_TRIG_SWEEP : 0u));
    if (S.proto == M_BODE) {
        fw_set_sweep(FW_SWEEP_AUTO);
        if (!ana_bode_begin(ANA, bode_set_idx(0), bode_set_idx(1), S.aopt)) {
            S.status = ST_OK;                     /* the line says why not */
            bode_finish();
            return;
        }
    }
    S.tries = 0;
    S.logged = 0;
    S.log_err = 0;
    S.status = ST_HUNTING;
    S.hunt = HUNT_ARM;
    if (S.proto >= P_COUNT && S.proto != M_BODE)
        ana_reset(ANA);                           /* fresh statistics / average for this run */
}

/* A Bode sweep's own work is done from the top of decode_task (bode_work, below) and nowhere else: the stock routines
 * for the time base, the V/div and the generator need some 400 bytes of stack themselves (measured in the emulator,
 * 2026-12-13: under a key's or the hunt's chain the 1024 bytes there are were used up to 4). A key, a list and a command
 * only leave a request: BODE_GO to start, BODE_END (hunt_stop) to put the scope back. */
static void hunt_stop(void)
{
    if (S.proto == M_BODE && (S.hunt == HUNT_ARM || S.hunt == HUNT_WAIT))
        bode_f[0] |= BODE_END;
    S.hunt = HUNT_OFF;
    log_close();
    FW_KEY_REDRAW(0) = 1;                         /* "Stop" -> "Run" */
}

static int list_open(void);                       /* the settings list (with the menu, below) */

static int bar_shown(void)                        /* the Decode soft-key bar is on screen, or the plot screen with its keys */
{
    return FW_MODE == 0 && ((FW_MENU_CUR == 6 && FW_MENU_VISIBLE == 1) || plot_on());
}

/* The restart time in S.log_sync has come. Restarts through the bootloader, which installs
 * 1:/Scope.upp first if an update was armed. No state block is left behind: the build that starts
 * next may lay it out differently, and a restart ends safe mode. */
static void restart_when_due(void)
{
    if (FW_MS - S.log_sync >= 0x80000000u)
        return;
    S.hunt = HUNT_OFF;
    S.magic = 0;
    patch_reboot();
}

static void hunt_tick(void);                      /* logger and packet hunt, below */
static void bode_work(void);
static void key_turn(void);                       /* the keys that wait while strips draw, below */

/* Replaces main's `bl FUN_08016048` (r0 = 2), once per main-loop pass: the same context as key
 * and SCPI handlers, so it may re-arm the acquisition like `:TRIGger:SWEep SINGle` does.
 * Its frame is kept small (the logger and the hunt are hunt_tick, a function of their own): an
 * action of the Save list runs the stock save routines from here (sm_run_pending), with less of
 * our stack under them than the stock key path has of its own (tools/stack_check.py prints it). */
static int theme_tick(void);
static void sen_file_tick(void);
static void sen_file_now(void)                    /* METER.TXT now if a change waits for it (before an update or a restart) */
{
#ifndef FW_TARGET_C06                             /* (c06: no sensors, no METER.TXT: meter.c, sen_file_tick) */
    if (sen_dirty) {
        sen_dirty = 2;
        sen_file_tick();
    }
#endif
}
void decode_task(int arg)
{
    fw_settle_tick(arg);
    /* (S.seen_ms ahead of the clock: a block from before this start, or set up by a command, and start_over not yet seen) */
    if (FW_MS < SAFE_WINDOW_MS && FW_KEY_LATCH == KEY_BACK && !safe_mode() && (S.magic != MAGIC || FW_MS < S.seen_ms)) {
        S.magic = MAGIC_SAFE;                     /* Back is held while switching on */
        /* ... and strip drawing (strips.c) is switched off for good, not only for this start: the
         * firmware saves the byte at power-off, so a scope that strips have upset does not come
         * back with them. Menus = Stock (1) goes back to List too (the user, 2026-12-04: the way
         * back as a last resort); List (0) stays, and so does a byte that is neither. */
        if (FW_SET_MENUS == 1 || FW_SET_MENUS == 2)
            FW_SET_MENUS = 0;
    }
    if (S.magic == MAGIC_SAFE_UPDATE) {           /* :DECode UPDATE in safe mode: arm, then restart */
        S.magic = MAGIC_SAFE_REBOOT;
        S.log_sync = FW_MS + S.tries * 1000u;
        fw_update_arm();
        return;
    }
    if (S.magic == MAGIC_SAFE_REBOOT) {
        restart_when_due();
        return;
    }
    /* A theme: its 13 palette registers on every pass, over whatever the firmware has loaded (it
     * writes its own palette at the start and on the Auto key, and there is no way to see that).
     * 13 bus writes, a few microseconds. Needs nothing of S, so it also works before the first
     * key or command has set S up; never in safe mode. */
    if (!safe_mode() && theme())
        theme_write(theme());
    if (!safe_mode() && theme_grid())             /* the grid brightness: one more register, the same way */
        theme_grid_write(theme_grid());
    /* Set-up by itself once the safe-mode window is over, so the list menus work from the first
     * key after switching on (until then, and in safe mode, everything is the stock firmware's). */
    if (S.magic != MAGIC && start_over())
        ensure_init();
    if (S.magic != MAGIC)
        return;
    /* The Decode list goes with its bar (Menu Time, another menu or mode); a list of a stock menu
     * when its time is over or the stock menu state has moved on (sm_shown). A System list in
     * multimeter mode whose time is over: the multimeter's own menu again, the way the stock Back
     * brings it back (left current, menu 5 would have the stock renderer draw its bar). */
    if ((S.menu.flags & MENU_OPEN) && !(SM_LIST(&S.menu) ? sm_shown(&S.menu) : bar_shown())) {
        int dmm = sm_dmm_list(&S.menu);
        S.menu.flags &= (uint8_t)~(MENU_OPEN | SM_BITS);
        S.menu.sel = S.menu.top = 0;              /* (with no list open the two bytes mean something else: scope_lists.h) */
        fw_redraw_wave();
        if (dmm)
            fw_dmm_key(KEY_BACK);
    }
    if (FW_MS < S.seen_ms && S.seen_ms != SEEN_NEW) {   /* restarted (S survives core resets): no hunt, */
        sm_reset();                               /* (first, so that nothing is kept in a register across it: the frame stays small) */
        strip_reset();
        S.hunt = HUNT_OFF;                        /* the FIL is gone, the settings were reloaded; */
        S.log_open = 0;                           /* no list, and no action of one left waiting */
        S.menu.flags &= (uint8_t)~(MENU_OPEN | SM_BITS);
        S.menu.sel = S.menu.top = 0;
        if (S.status == ST_HUNTING)
            S.status = ST_NONE;
    }
    if (FW_MS >= S.seen_ms || start_over())       /* (else the start is not decided: Back can still ask for safe mode) */
        S.seen_ms = FW_MS;
    key_turn();                                   /* a key that waited while strips drew a frame (strips.c) */
    if (S.hunt == HUNT_UPDATE) {                  /* :DECode UPDATE, outside the SCPI handler */
        S.hunt = HUNT_REBOOT;
        S.log_sync = FW_MS + S.tries * 1000u;     /* time for the PC to copy Scope.upp */
        S.logging = 0;
        sen_file_now();                           /* (a change of the meter's settings not yet in METER.TXT) */
        log_close();                              /* the drive goes to the PC */
        fw_settings_save();                       /* the settings as they are now, as the power key saves them: the */
        fw_update_arm();                          /* install brings them back (keepset), not those of the last power-off */
        return;
    }
    if (S.hunt == HUNT_REBOOT) {                  /* nothing else runs while it waits */
        sen_file_now();                           /* (:DECode REBOOT: still the command device - an update's wait is a drive) */
        restart_when_due();
        return;
    }
    if (sm_run_pending(&S.menu))                  /* an action row of the Save list on this pass: its stock routine, nothing else */
        return;
    sm_tick(&S.menu);                             /* no stock popup under a list */
    if (!theme_tick())                            /* the own themes' files: one read or write per pass; */
        sen_file_tick();                          /* ... and when they have nothing to do, the sensors' settings file (one action) */
    meter_count();                                /* the multimeter, either screen: one more reading of the chip? (`:DECode? M`) */
    if (meter_on())                               /* the meter screen: statistics, its keys, the rows of the log; called from here, */
        meter_tick();                             /* with 8 bytes of ours under it (not under hunt_tick's frame) */
    else {
        meter_away();                             /* (the meter screen's next frame is a whole one again) */
        meter_scope_tick();                       /* the multimeter's reading on the scope screen, if it is on (step 38) */
        if (plot_mode() != PLOT_OFF && S.proto != (plot_mode() == PLOT_BODE ? M_BODE : M_FFT)) {     /* another Mode was chosen in the list: the scope screen again */
            plot_mode_set(PLOT_OFF);
            fw_redraw_wave();
        }
    }
    hunt_tick();
    bode_work();
}

/* ---- the list keys during a long pass in scope mode ----------------------------------------------------------
 * The key task looks at the matrix once per pass. A decode or the hunt makes a pass about 0.2 s, and a list key tapped
 * inside one was never seen (the user 2026-12-05, in the multimeter: a missed step, the Menu Time running on from the
 * last key seen). key_sample() looks while the long work runs (the sample reads, the frame's push, each pass); Back or
 * an arrow seen down and up again before the key task saw it is kept and handed over as a remote key (key_turn). Strips
 * have their own (strips.c kb_poll); the meter screen its own (meter.c meter_keys_poll). */
static RAM2 uint8_t ks_kb, ks_tap, ks_on;        /* the key the last sample saw (0x80: the key task has not), the one kept,
                                                    sampling on (scope mode, no strips: set by key_turn once a pass) */

RAM2 uint8_t sm_since;                            /* scope_lists.c hold_tick's: here, where the area has a byte to spare */

void key_sample(void)                             /* (a leaf: it runs at the bottom of the decode's deepest stack) */
{
    uint32_t raw = FW_KEY_RAW;
    unsigned k = FW_KEY_CODE(KEY_BACK) == raw ? (unsigned)KEY_BACK : 0u, old = ks_kb & 31u;
    if (!ks_on)
        return;
    for (unsigned c = KEY_UP; c <= KEY_RIGHT; c++)
        if (FW_KEY_CODE(c) == raw)
            k = c;
    if (k == old) {
        if ((ks_kb & 0x80u) && FW_KEY_LATCH == k && (k == KEY_BACK || FW_KEY_FIRST))
            ks_kb = (uint8_t)k;                   /* the key task has it now: its release is no tap */
        return;
    }
    if ((ks_kb & 0x80u) && !k && !ks_tap)
        ks_tap = (uint8_t)old;                    /* down and up again before the key task looked */
    ks_kb = (uint8_t)(k && !(FW_KEY_LATCH == k && (k == KEY_BACK || FW_KEY_FIRST)) ? k | 0x80u : k);
}

#ifdef FW_KEY_REMOTE_LATE
/* A stock key task that keeps the remote key until its handler is done (fw_port.h; a08: the scan runs first, the
 * remote key takes its result's place, and the byte is cleared at the task's end). Its one early return - a stock
 * confirmation is waiting and the key is Back, which cancels it, or any key but the confirming one, which is dropped -
 * leaves the byte as it is: Back would be handled a second time on the next pass, by the mode's handler, and a
 * dropped key would be dropped again on every pass, in place of whatever the panel's scan finds: no key of the panel
 * would get through any more. So a remote key that is still there when the key task has had its pass is taken out
 * here, which is what a05's key task does with every remote key. kr_seen: the byte held this key at the end of the
 * last decode_task; remote_deliver (which a command also calls, after the key task and before decode_task) clears it. */
static RAM2 uint8_t kr_seen;
#endif
#ifdef FW_OLD_GEN
/* The old generation has no remote key (no KEYSET): this is ours. The build puts key_scan_hook in the place of the key task's call
 * of the key scan (tools/targets/o07.py SCAN_SITE): a key that waits comes instead of the scan's, once, as on a05. There the stock key
 * task goes on to light the soft key on the screen with every key it gets, where a05 does so for the scan's alone - and sm_list_key
 * tells a soft key of the panel by that light when a confirmation waits: so F1..F4 are not given to a waiting confirmation. */
volatile RAM2 uint8_t og_remote;
#define fw_key_scan ((int (*)(void))(FW_SCAN_FN | 1u))
int key_scan_hook(void)
{
    int k = og_remote;
    if (!k)
        return fw_key_scan();
    og_remote = 0;
    return k <= 4 && (FW_CONFIRM & 1) ? 0 : k;
}

/* `:TRIGger:SWEep` as a05's setter 0x0801C800 does it (FW_OG_SWEEP_*: each the counterpart of a call there; tools/targets OG_SWEEP) */
int og_set_sweep(const char *name)
{
    int r = ((int (*)(const char *))FW_OG_SWEEP_SET)(name);
    if (r)
        return r;
    ((void (*)(int))FW_OG_SWEEP_1)(1);            /* a05 0x08040598 */
    ((void (*)(void))FW_OG_SWEEP_2)();            /* a05 0x08040A3C */
    if (((int (*)(int))FW_OG_SWEEP_STATE)(1) == 4 && FW_TRIG_SWEEP == 2)
        ((void (*)(void))FW_OG_SWEEP_ARM)();      /* a05 0x08042520 */
    ((void (*)(int))FW_OG_SWEEP_RUN)(0);          /* a05 0x080421DC: run */
    return 0;
}

#ifdef FW_OG_LISTS
/* The old generation's keyword lookup (V7.1.1 FUN_0801E33C) runs through a list until a text matches or it reads "end", 50 entries at most.
 * Some of its lists have no "end" (the acquisition mode and the memory depth, the generator's waveform names, and on V1.5.1 / V2.0.4 the
 * time bases): a value that is not in the list makes it read on through whatever follows, into words that are no texts, and the scope stops
 * (the emulator: a fault at `:ACQuire:DEPMem 9K`, `:FUNCtion XX`; OWON's programs from V2.3.0 on are not affected). Those calls come here
 * (tools/targets OG_LOOKUPS): the same comparison over the list's own length (FW_OG_LISTS; the time bases: FW_TB_COUNT). */
static const struct { uint32_t at; uint8_t n; } og_lists[] = FW_OG_LISTS;
int og_lookup(const char *arg, const char *const *list)
{
    char a[20], s[20], l[20];
    unsigned n = 0, k, j;
    for (k = 0; k < sizeof og_lists / sizeof og_lists[0]; k++)
        if (og_lists[k].at == (uint32_t)list)
            n = og_lists[k].n ? og_lists[k].n : FW_TB_COUNT;
    for (k = 0; arg[k]; k++)
        if (k >= 19)
            return -1;
    for (k = 0; (a[k] = arg[k]) != 0; k++)
        if (a[k] >= 'a' && a[k] <= 'z')
            a[k] = (char)(a[k] - 32);
    for (k = 0; k < n && k < 50; k++) {
        const char *e = list[k];
        if (a[0] == e[0]) {
            for (j = 0; j < 20; j++) {           /* s: up to the first small letter (the short form); l: all of it in capitals */
                char c = e[j];
                s[j] = c >= 'a' && c <= 'z' ? 0 : c;
                l[j] = c >= 'a' && c <= 'z' ? (char)(c - 32) : c;
                if (!c)
                    break;
            }
            s[19] = l[19] = 0;
            for (j = 0; a[j] == s[j] && a[j]; j++)
                ;
            if (a[j] == s[j])
                return (int)k;
            for (j = 0; a[j] == l[j] && a[j]; j++)
                ;
            if (a[j] == l[j])
                return (int)k;
        }
    }
    return -1;
}
#endif
#ifdef FW_OG_D2IZ
/* V2.0.4 only: the room for this patch there is the generator's second growing / decaying waveform, AttALT. It is AmpALT's table read
 * backwards now, as in OWON's own V7.1.1. The upload's index is turned round in its own code (tools/targets/o20.py OG_PATCHES); this
 * is the preview's: in place of the stock double -> int, which the stock code calls for it. */
int og_att_index(uint64_t d)
{
    return 8191 - ((int (*)(uint64_t))FW_OG_D2IZ)(d);
}
#endif
#ifdef FW_OG_UPDATE_ARM
/* a05's FUN_08037594 (System held for 3.5 s): the USB byte to the drive, USB over to it, the install request into the parameter
 * page (word +8, behind the "upgraded" word that keepset.h names) */
void og_update_arm(void)
{
    FW_USB_HID = 0;
    fw_usb_apply();
    *(volatile uint32_t *)(FWA(0x200019EC) + 4) = 1;
    ((void (*)(void))(FWA(0x0804075C) | 1))();
}
#endif

/* f_lseek, forward only, for a file just opened (for reading too: FW_LSEEK_READS): it reads its way there, into the stock scratch
 * buffer (the only two uses: the end of a log before a line is added, and the place of a block in `:MEMory? D`). 0 = there. */
int og_f_lseek(void *fil, uint32_t at)
{
    uint8_t *buf = fw_get_buffer(1);
    while (at) {
        unsigned n = at > 512u ? 512u : at, got = 0;
        if (fw_f_read(fil, buf, n, &got) || got != n)
            return 1;
        at -= n;
    }
    return 0;
}
#endif
static void remote_deliver(int n);
static __attribute__((noinline)) void key_turn(void)
{
#ifdef FW_KEY_REMOTE_LATE
    if (FW_KEY_REMOTE && kr_seen)
        FW_KEY_REMOTE = 0;
#endif
    int k = strip_key_next();
    ks_on = (uint8_t)(S.magic == MAGIC && FW_MODE == 0 && !strip_on());
    if (ks_on) {
        key_sample();
        /* The pass ends here and the key task is next: a key that is down now is its to take, so its release is no tap.
         * Without this a press that went down after this pass's key task had run and was let go in the next pass, before
         * this point, counted twice - once by the key task, once as a tap (issue 7, 2026-12-14: two steps for one press
         * of an arrow unless it was held; with Screen memory = Full, in the lists and on the scope screen. Shown in the
         * emulator: analysis/csv_bug/emu_keys7b.py). strips.c kb_poll does the same at its pass end. */
        ks_kb &= (uint8_t)~0x80u;
    } else
        ks_kb = ks_tap = 0;                       /* (the multimeter and strips sample their own keys) */
    if (!k && ks_tap && !FW_KEY_REMOTE) {         /* a list key tapped inside the last long pass */
        k = ks_tap;
        ks_tap = 0;
    }
    if (k)
        remote_deliver(k);
#ifdef FW_KEY_REMOTE_LATE
    kr_seen = FW_KEY_REMOTE != 0;
#endif
}

static void emit_uart(void);
static __attribute__((noinline)) void bode_work(void)    /* a Bode sweep's requests and its next step, with little stack under them */
{
    if (bode_f[0] & BODE_END) {                   /* stopped or ended: the scope as it was */
        bode_f[0] &= (uint8_t)~BODE_END;
        bode_finish();
    } else if (bode_f[1] & BODE_GO) {
        bode_f[1] &= (uint8_t)~BODE_GO;
        if (!S.hunt && FW_MODE == 0 && S.proto == M_BODE) {
            hunt_start();
            if (S.hunt)
                ana_bode_tune(ANA);               /* the generator and the first frequency */
        }
    } else if (S.hunt && S.proto == M_BODE) {
        int r = ana_bode_step(ANA);
        if (r == 2) {
            ana_bode_tune(ANA);                   /* the next frequency */
        } else if (r) {
            emit_uart();
            hunt_stop();
        }
    }
}

static __attribute__((noinline)) void hunt_tick(void)
{
    log_tick();
    if (!meter_on()) {                            /* (the meter screen writes the rows of the log itself: meter_tick) */
#ifdef FW_TARGET_C06                              /* (c06: no log in multimeter mode, log_dmm) */
        if (S.log_open == LOG_DMM)
            log_close();
#else
        if (FW_MODE == MODE_DMM && S.logging)     /* the stock screen: a line per second, as before */
            log_dmm();
        else if (S.log_open == LOG_DMM)           /* left DMM mode or Log Off */
            log_close();
#endif
    }
    if (S.hunt == HUNT_OFF)
        return;
    if (FW_MODE != 0 || STOCK_PLOT()) {           /* left scope mode (c11: or OWON's FFT / Wave Calc came on): give up */
        hunt_stop();
        S.status = ST_NONE;
        return;
    }
    if (S.hunt == HUNT_ARM) {
        if (S.proto == M_BODE && !ana_bode_arm(ANA))  /* the circuit's settling time after the new frequency */
            return;
        if (S.proto == M_FFT && plot_on())
            ana_fft_wait(ANA, 1);
        fw_set_sweep("SING");
        S.tries++;
        S.hunt = HUNT_WAIT;
        fw_redraw_wave();                         /* overlay shows the try count */
        return;
    }
    if (!fw_is_stopped()) {                       /* waiting for the single shot */
        if (S.proto == M_BODE ? ana_bode_force(ANA) : S.proto == M_FFT && plot_on() && ana_fft_wait(ANA, 0))
            fw_trig_force(0);                     /* (the fit, and a spectrum, need no trigger point: any capture will do) */
        return;
    }
    if (S.proto >= P_COUNT) {                     /* analysis: every capture, Mask stops on a fail, Bode at its last point */
        int stop = run_decode();
        if (S.logging && S.proto == M_MEAS)
            log_analysis();
        if (S.proto != M_BODE || stop)
            emit_uart();
        if (stop) {
            hunt_stop();
            return;
        }
        S.hunt = HUNT_ARM;
        return;
    }
    run_decode();
    unsigned hits = 0, np = S.status == ST_OK ? pkt_count(&S.dec) : 0;
    for (unsigned k = 0; k < np; k++)
        if (pkt_match(&S.dec, k, S.filter, S.f_pid, S.f_uid)) {
            if (!hits)
                S.pkt = (uint8_t)(k < 255 ? k : 255);    /* show the first passing packet (the number is a byte) */
            hits++;
            plog_add(k);                          /* the packet log: what passes the filter, as the file log */
            if (S.logging)
                log_packet(k);
        }
    if (hits)
        emit_uart();
    if (hits && !S.logging) {
        hunt_stop();                              /* leave this capture on screen */
        return;
    }
    if (!S.logging || S.status != ST_OK)
        S.status = ST_HUNTING;                    /* logging keeps showing the last decode */
    S.hunt = HUNT_ARM;
}

/* ---- overlay --------------------------------------------------------------------------- */

static unsigned weak_count(void)                  /* events flagged uncertain */
{
    unsigned n = 0;
    for (unsigned k = 0; k < ev_count(&S.dec); k++)
        n += ev_weak(&S.dec, k);
    return n;
}

/* " 3 glitches" (step 46): pulses under half a bit that the last decode dropped (decoder.h dec_t.glitch); where it fits */
static char *glitch_text(char *p, const char *end)
{
    unsigned g = S.dec.glitch;
    if (g && end - p > 16) {
        p = put_uint(put_str(p, " "), g);
        p = put_str(p, g == 1 ? " glitch" : g == 255 ? "+ glitches" : " glitches");
    }
    return p;
}

/* Hex view: every event, 36 per page, with the decoder's parameters in the header: samples per bit,
 * threshold, events ("+": more than the list holds), the page, and with the long list the sample
 * at which the page's first event begins ("@1234"). */
static void draw_hex(void *fb, int y0)
{
    char line[56], *p = line;
    pkt_t pk;
    unsigned n = ev_count(&S.dec), first = 0;
    p = put_str(p, "spb ");
    p = put_spb(p);
    p = put_str(p, " thr ");
    if (S.thresh < 0)
        *p++ = '-';
    p = put_uint(p, (unsigned)(S.thresh < 0 ? -S.thresh : S.thresh));
    p = put_str(p, " ");
    p = put_uint(p, n);
    p = put_str(p, ev_lost(&S.dec) ? "+ ev" : " ev");
    if (weak_count()) {                           /* bytes a low-rate decode is not sure of: each has a '?' */
        *p++ = ' ';
        p = put_uint(p, weak_count());
        *p++ = '?';
    }
    p = glitch_text(p, line + sizeof line);
    if (pkt_get(&S.dec, 0, &pk) && pkt_kind(&S.dec, &pk, VIEW_AUTO) == PK_RDM) {
        int cs = pkt_rdm_cs(&S.dec, &pk);
        if (cs >= 0)
            p = put_str(p, cs ? " RDM OK" : " RDM BAD");
    }
    if (first < n && ev_pos(&S.dec, first) != EV_NO_POS) {
        p = put_str(p, " @");
        p = put_uint(p, ev_pos(&S.dec, first));
    }
    *p = 0;
    fw_draw_text(X0, y0, line, FONT, COLOUR0, 0, fb);
}

/* Black backing behind `lines` text lines starting at y0 (4 bpp, 160 bytes per row). */
static void panel(void *fb, int y0, int lines)
{
    int w0, w1;                                   /* the rows fb stands for: all, or one strip (strip.h) */
    uint8_t *f = strip_view(fb, &w0, &w1);
    strip_mix(fb, (uint32_t)y0, 0x50414E00u + (uint32_t)lines);
    for (int y = y0 - 1 < w0 ? w0 : y0 - 1; y < y0 + lines * DY - 1 && y < w1; y++)
        for (int x = 2; x < 158; x++)             /* pixels 4..315 */
            f[(y - w0) * 160 + x] = PANEL;
}

/* "Hunting (NACK) try 12" / "Log 57 pkt try 230 DECODE.TXT" */
static void hunt_line(char *line)
{
    char *p = line;
    if (S.proto >= P_COUNT) {
        p = put_str(p, S.logging && S.proto == M_MEAS ? "Logging, capture " : "Running, capture ");
        p = put_uint(p, S.tries);
        if (S.logging && S.proto == M_MEAS)
            p = put_str(p, !FW_USB_HID ? "  USB drive on!" : S.log_err ? "  file error" : "  DECODE.TXT");
        *p = 0;
        return;
    }
    if (S.logging) {
        p = put_str(p, "Log ");
        p = put_uint(p, S.logged);
        p = put_str(p, " pkt (");
    } else {
        p = put_str(p, "Hunting (");
    }
    p = put_str(p, filter_name(S.filter));
    p = put_str(p, ") try ");
    p = put_uint(p, S.tries);
    if (S.logging)
        p = put_str(p, !FW_USB_HID ? "  USB drive on!" : S.log_err ? "  file error" : "  DECODE.TXT");
    *p = 0;
}

/* Where the bottom block's last line goes. The channel bar stands on the soft-key bar when one is on screen (a stock
 * menu's, the Decode menu's, a plot screen's keys) and at the screen's bottom when none is: 32 rows lower. Until
 * 2026-12-14 the line was always where the first case wants it, so on the plain scope screen - and beside an open
 * list - it hung over the plot's last division (seen by the user on the scope with the names of F1..F4). In the
 * multimeter and the generator a bar is always there. */
static int y_last(void)
{
    return FW_MODE == 0 && FW_MENU_VISIBLE != 1 && !plot_on() ? Y_LAST_PLAIN : Y_LAST_BAR;
}

/* y of the first of `lines` lines of the result block. With Result text = Top the block hangs from
 * the status bar, with Bottom it stands on the channel bar and grows upward: a single line is at
 * the edge of the plot, never across its middle. */
static int block_y(int lines)
{
    return S.place == PLACE_TOP ? Y_TOP : Y_LAST - (lines - 1) * DY;
}

/* The line above whatever the overlay has on the bottom edge of the plot, y0 being its block: where
 * a stock message goes (scope_lists.c sm_frame), so that the two never share a line. With the block
 * at the top the bottom edge is free, unless the warning is there. */
static int over_y(int y0)
{
    return S.place != PLACE_TOP ? y0 - DY : S.warn ? Y_LAST - DY : Y_LAST;
}

/* Not inlined into overlay_flush (nor is draw_dmm_log): their text buffers must not sit in its frame
 * while a list is drawn, whose rows call the stock text routines. Returns over_y of its block. */
static __attribute__((noinline)) int draw_overlay(void *fb)
{
    static const char *const msg[] = {
        "", "", "", "No signal levels found", "No baud rate (try a faster timebase)", "No packet in this capture",
        "Result no longer in memory: decode again", "Slow timebase: needs Screen memory = Strips",
    };
    /* a line more while a hunt logs, or runs an analysis: its status, below the result */
    int extra = S.hunt != HUNT_OFF && (S.logging || (S.proto >= P_COUNT && S.proto != M_BODE)), lines, y0;   /* (Bode's own line counts its points) */
    if (S.warn) {                                 /* at the other edge */
        int yw = S.place == PLACE_TOP ? Y_LAST : Y_TOP;
        panel(fb, yw, 1);
        fw_draw_text(X0, yw, S.warn & W_OFF ? "A channel this needs is off: turn it on"
                             : S.warn & W_AC ? "Channel is AC coupled: set it to DC"
                             : "Signal clipped: use a larger V/div", FONT, COLOUR0, 0, fb);
    }
    pkt_proto(S.proto < P_COUNT ? S.proto : P_DMX);
    char line[PKT_LINE];

    if (S.status != ST_OK) {                      /* one line: the hunt's status, or why there is no result */
        if (S.status == ST_HUNTING)
            hunt_line(line);
        else
            *put_str(line, msg[S.status]) = 0;
        y0 = block_y(1);
        panel(fb, y0, 1);
        fw_draw_text(X0, y0, line, FONT, COLOUR0, 0, fb);
        return over_y(y0);
    }
    /* One line of a result, at the plot's edge: the hex view's header, or the first line the packet or
     * the analysis has. Everything else it has is the Details list (res_draw), so that a result never
     * lies across the waveform. */
    int hex = S.proto < P_COUNT && S.view == VIEW_HEX, none = S.proto < P_COUNT && !hex && !pkt_count(&S.dec);
    lines = 1;
    y0 = block_y(lines + extra);
    panel(fb, y0, lines + extra);
    if (extra) {
        hunt_line(line);
        fw_draw_text(X0, y0 + lines * DY, line, FONT, COLOUR0, 0, fb);
    }
    if (hex) {
        draw_hex(fb, y0);
    } else if (none) {
        fw_draw_text(X0, y0, "No bytes decoded (Hex view shows details)", FONT, COLOUR0, 0, fb);
    } else {
        for (unsigned l = 0; l < ANA_LINES; l++)          /* the first line that is there */
            if (S.proto >= P_COUNT ? ana_line(ANA, S.proto, S.aopt, S.ch, l, line) : pkt_line(&S.dec, S.pkt, PKT_HEAD, S.view, l, line)) {
                if (S.proto < P_COUNT && S.dec.glitch) {   /* "  3 glitches" behind the packet's line */
                    char *e = line;
                    while (*e)
                        e++;
                    *e = ' ';
                    *glitch_text(e + 1, line + sizeof line) = 0;
                }
                fw_draw_text(X0, y0, line, FONT, COLOUR0, 0, fb);
                break;
            }
    }
    return over_y(y0);
}

static const menu_def_t DECODE_MENU;              /* the settings list, defined with the menu below */

/* ---- the lane: the decoded events as boxes under the waveform (step 10; View = Lane) ----------
 * On a stopped capture with a result in the long list (which has every event's sample position):
 * a box per event - BREAK, the mark after it, each byte with its hex value, '!' for a framing
 * error, '?' for an uncertain byte - at the plot columns where the firmware shows those samples
 * (its window: first sample and samples per column, read through analyze.c ana_col16), so the boxes
 * stand under the trace. Under them the names of the fields that are on screen, where they fit
 * (packets.h pkt_field), and a foot line for the selected event.
 * Keys, while the Decode bar shows, the scope is stopped and no list is open: left / right select
 * the previous / next event, up / down zoom the time axis in / out. Both go through the stock
 * routines for the time base and the horizontal position (fw_tb_step, fw_hpos_step: status bar,
 * trigger marker and trace stay the stock firmware's), and the window is moved so that the
 * selected event is on screen. The selected event's number is kept in the two bytes the other
 * views page with (S.page, S.pkt).
 * With the short list (strips off) there are no positions: the lane says so and takes no key. */
#define LANE_X0   11               /* screen x of plot column 0 (the plot: 300 columns, x 11..310) */
#define LANE_COLS 300
#define LANE_EDGE 20               /* the selected event is kept this many columns inside the plot */

static int lane_view(void)
{
    return S.view == VIEW_LANE && S.proto < P_COUNT;
}

static unsigned lane_sel(void)                    /* the selected event */
{
    unsigned sel = S.page | (unsigned)S.pkt << 8, n = ev_count(&S.dec);
    return sel < n ? sel : n ? n - 1 : 0;
}

static void lane_set(unsigned sel)
{
    S.page = (uint8_t)sel;
    S.pkt = (uint8_t)(sel >> 8);
}

/* The samples event i takes: from *a up to, not with, *b. A byte: its frame; a BREAK: its length;
 * the mark after it: back from the start bit that ends it (the position the list has for it); the
 * other protocols' events (their position is the sample that completed them): from the event before. */
static void lane_span(unsigned i, int32_t *a, int32_t *b)
{
    unsigned type = ev_type(&S.dec, i), val = ev_val(&S.dec, i);
    int32_t pos = (int32_t)ev_pos(&S.dec, i), len;
    if (S.proto > P_LIN && S.proto != P_MODBUS) {
        *a = i ? (int32_t)ev_pos(&S.dec, i - 1) + 1 : pos;
        *b = pos + 1;
        return;
    }
    if (type == EV_MAB) {
        *a = pos - (int32_t)((val * (uint32_t)S.spb_q8) >> 10);     /* quarter bits */
        *b = pos;
        return;
    }
    len = (int32_t)(((type == EV_BREAK ? val : 1u + S.dec.data_bits + (S.dec.parity ? 1u : 0u) + S.dec.stop_bits) * (uint32_t)S.spb_q8) >> 8);
    *a = pos;
    *b = pos + (len > 0 ? len : 1);
    if (type != EV_BREAK && i + 1 < ev_count(&S.dec) && ev_type(&S.dec, i + 1) != EV_MAB && (int32_t)ev_pos(&S.dec, i + 1) < *b &&
        (int32_t)ev_pos(&S.dec, i + 1) > pos)
        *b = (int32_t)ev_pos(&S.dec, i + 1);      /* (the next byte began before this one's last stop bit was over) */
}

static int lane_col(int32_t sample)               /* its plot column; may lie outside 0..299 */
{
    int c = ana_col16(sample);
    return c == -32768 ? c : c >> 4;
}

/* Move the window so that the selected event is on screen: in the middle if `centre` is set (after
 * a zoom), else only when it has come within LANE_EDGE columns of an edge. A count of the stock
 * horizontal position is a column. */
static void lane_follow(int centre)
{
    for (int tries = 0; tries < 3; tries++) {
        int32_t a, b;
        int c;
        lane_span(lane_sel(), &a, &b);
        c = lane_col(a + (b - a) / 2);
        if (c == -32768 || c == LANE_COLS / 2 || (!centre && c >= LANE_EDGE && c < LANE_COLS - LANE_EDGE))
            return;
        fw_hpos_step(c - LANE_COLS / 2, 1);
        centre = 0;                               /* (again only if the stock limits left it off screen) */
    }
}

static int lane_on(void)                          /* the lane is showing and the arrows are its own */
{
    return bar_shown() && lane_view() && fw_is_stopped() && S.status == ST_OK && S.hunt == HUNT_OFF && S.place < PLACE_OFF &&
           result_check() && S.dec.use_ll && ev_count(&S.dec);
}

static void lane_key(int key)
{
    unsigned sel = lane_sel();
    if (key == KEY_LEFT || key == KEY_RIGHT) {
        if (key == KEY_LEFT ? sel > 0 : sel + 1 < ev_count(&S.dec))
            lane_set(key == KEY_LEFT ? sel - 1 : sel + 1);
        lane_follow(0);
    } else {
        fw_tb_step(key == KEY_UP ? -1 : 1);       /* (the stock routine: its limits, its "limit" message) */
        lane_follow(1);
    }
    fw_redraw_wave();
}

/* One box: plot columns xa up to, not with, xb; the text in it if it fits */
static void lane_box(void *fb, int y, int xa, int xb, unsigned i, int selected)
{
    unsigned type = ev_type(&S.dec, i), v = ev_val(&S.dec, i);
    int x0 = xa < 0 ? 0 : xa, x1 = xb > LANE_COLS ? LANE_COLS : xb, w = x1 - x0, tw;
    char t[4];
    if (w < 1)
        return;
    if (selected)
        menu_fill(fb, LANE_X0 + x0, y, w, DY - 1, 3);
    menu_fill(fb, LANE_X0 + x0, y, w, 1, 8);
    menu_fill(fb, LANE_X0 + x0, y + DY - 2, w, 1, 8);
    if (xa >= 0)
        menu_fill(fb, LANE_X0 + xa, y, 1, DY - 1, 8);
    if (type >= EV_BREAK) {
        t[0] = type == EV_BREAK ? 'B' : 'M';
        t[1] = type == EV_BREAK ? 'K' : 'B';
        t[2] = 0;
    } else {
        t[0] = HEX[v >> 4];
        t[1] = HEX[v & 15];
        t[2] = type == EV_BYTE_ERR ? '!' : ev_weak(&S.dec, i) ? '?' : 0;
        t[3] = 0;
    }
    tw = (int)fw_text_width(t, FONT);
    if (tw + 3 <= w)
        fw_draw_text(LANE_X0 + x0 + (w - tw + 1) / 2, y, t, FONT, COLOUR0, 0, fb);
}

/* Not inlined, and called by draw_ours itself (not under draw_overlay's frame): three lines on the
 * bottom edge (or the top one) in place of the result block. Returns over_y of its block. */
static __attribute__((noinline)) int draw_lane(void *fb)
{
    char t[PKT_LINE];
    pkt_t p;
    unsigned n = ev_count(&S.dec), sel = lane_sel(), type;
    int y0 = block_y(3), k, x;
    int32_t a, b;
    panel(fb, y0, 3);
    if (!S.dec.use_ll || !n) {
        fw_draw_text(X0, y0 + DY, n ? "Lane: needs Screen memory = Strips (positions)" : "No bytes decoded (Hex view shows details)", FONT, COLOUR0, 0, fb);
        return over_y(y0);
    }
    pkt_proto(S.proto);
    for (unsigned i = 0; i < n; i++) {            /* the boxes */
        int xa, xb;
        lane_span(i, &a, &b);
        xa = lane_col(a);
        xb = lane_col(b);
        if (xa == -32768 || xa >= LANE_COLS)
            break;                                /* (positions only go up) */
        if (xb > 0)
            lane_box(fb, y0, xa, xb, i, i == sel);
    }
    for (k = 0; pkt_get(&S.dec, (unsigned)k, &p); k++) {         /* the fields that begin on screen */
        lane_span(p.first, &a, &b);
        if (lane_col(a) >= LANE_COLS)
            break;
        lane_span(p.first + p.n - 1u, &a, &b);
        if (lane_col(b) <= 0)
            continue;
        for (unsigned j = 0, len; j < p.n; j += len ? len : 1) {
            int xa, xb;
            len = pkt_field(&S.dec, &p, j, t);
            if (!len || !t[0])
                continue;
            lane_span(p.first + j, &a, &b);
            xa = lane_col(a);
            if (xa >= LANE_COLS)
                break;
            lane_span(p.first + (j + len <= p.n ? j + len : p.n) - 1u, &a, &b);
            xb = lane_col(b);
            if (xa < 0)                           /* (a field that began left of the plot: named at the edge) */
                xa = 0;
            if ((int)fw_text_width(t, FONT) + 3 <= (xb > LANE_COLS ? LANE_COLS : xb) - xa)
                fw_draw_text(LANE_X0 + xa + 2, y0 + DY, t, FONT, COLOUR0, 0, fb);
        }
    }
    /* the foot line: which event is selected, and its packet's head line */
    k = pkt_of(&S.dec, sel, &p);
    type = ev_type(&S.dec, sel);
    if (type >= EV_BREAK) {
        char *q = put_str(t, type == EV_BREAK ? "BREAK " : "mark ");
        q = put_uint(q, type == EV_BREAK ? ev_val(&S.dec, sel) : ev_val(&S.dec, sel) / 4u);
        *put_str(q, " bits") = 0;
    } else if (k >= 0 && sel >= p.first) {
        char *q = put_str(t, "byte ");
        q = put_uint(q, sel - p.first + 1u);
        q = put_str(q, " of ");
        *put_uint(q, p.n) = 0;
    } else {
        t[0] = 0;
    }
    fw_draw_text(X0, y0 + 2 * DY, t, FONT, COLOUR0, 0, fb);
    x = X0 + (int)fw_text_width(t, FONT) + 12;
    if (k >= 0 && pkt_line(&S.dec, (unsigned)k, 0, VIEW_AUTO, 0, t))
        fw_draw_text(x, y0 + 2 * DY, t, FONT, COLOUR0, 0, fb);
    return over_y(y0);
}

#ifndef FW_TARGET_C06                             /* (c06: nothing is logged in multimeter mode: log_dmm) */
static __attribute__((noinline)) void draw_dmm_log(void *fb)      /* below the DMM header */
{
    char t[48], *p = put_str(t, "Log ");
    p = put_uint(p, S.logged);
    p = put_str(p, !FW_USB_HID ? " readings  USB drive on!" : S.log_err ? " readings  file error"
                                                            : " readings -> DMM.TXT");
    *p = 0;
    panel(fb, 44, 1);
    fw_draw_text(X0, 44, t, FONT, COLOUR0, 0, fb);
}
#endif

/* ---- Details: the result as a list (step 22) -------------------------------------------------
 * The plot keeps one line of a result (draw_overlay). What else the result has is this list, opened
 * and closed with the Decode menu's soft key 2 ("Details"; Back closes it too), drawn by the list
 * engine like the settings list and in its layout (Menu style):
 *   a packet        its bytes, RES_PER_ROW a row in hex ('!' a framing error, '?' an uncertain byte);
 *                   the row's name is the number of its first byte
 *   a DMX frame     RES_DMX_ROW values a row in decimal; byte 0 is the start code, byte k slot k
 *   an RDM message  a row per field (packets.h pkt_field), with the field's bytes where they are few
 *   the Hex view    every event of the capture, RES_PER_ROW a row (BK a break, MB the mark after it)
 *   an analysis     its further lines, one a row, at the full width
 * The engine counts rows in a byte: a result of more than RES_ROWS rows is listed in parts of that many,
 * and the title says which ("p2/3"). Left and right go to the part before and after, and from a
 * packet's last part to the next packet, from its first to the one before. The part's number is S.sub,
 * in the Hex view S.page. */
static RAM2 uint8_t res_open;                     /* the Details list is open */
static RAM2 char res_text[PKT_LINE];              /* a row's name */
static RAM2 char res_count[PKT_LINE];             /* (what counting the rows writes: never a name that is in use) */
#define RES_PER_ROW 5u                            /* 5 cells of up to 3 characters and 4 blanks: MENU_VALUE_MAX - 1 */
#define RES_DMX_ROW 4u
#define RES_ROWS    250u
enum { RES_NONE, RES_ANA, RES_HEX, RES_DMX, RES_RDM };

static int res_kind(pkt_t *p, unsigned *first, unsigned *n)
{
    *first = *n = 0;
    if (S.status != ST_OK || S.proto >= M_END)
        return RES_NONE;
    if (S.proto >= P_COUNT)
        return RES_ANA;
    pkt_proto(S.proto);
    if (S.view != VIEW_HEX && pkt_get(&S.dec, S.pkt, p)) {
        int k = pkt_kind(&S.dec, p, S.view);
        *first = p->first;
        *n = p->n;
        return k == PK_RDM ? RES_RDM : k == PK_DMX ? RES_DMX : RES_HEX;
    }
    *n = ev_count(&S.dec);
    return RES_HEX;
}

/* Field `row` of the RDM message p (n bytes): its name into `name`, its first byte into *at; the
 * number of bytes it has, 0 = there is no such row. row = ~0u counts: the number of fields. */
static unsigned res_field(const pkt_t *p, unsigned n, unsigned row, char *name, unsigned *at)
{
    unsigned r = 0;
    for (unsigned j = 0; j < n;) {
        unsigned nb = pkt_field(&S.dec, p, j, name);
        if (!nb) {
            j++;
            continue;
        }
        if (r++ == row) {
            *at = j;
            return nb;
        }
        j += nb;
    }
    *at = r;
    return 0;
}

static unsigned res_total(void)                   /* the rows the result has */
{
    pkt_t p;
    unsigned first, n, r = 0;
    switch (res_kind(&p, &first, &n)) {
    case RES_ANA:
        for (unsigned l = 1; l < ANA_LINES; l++)
            r += ana_has(ANA, S.proto, S.aopt, S.ch, l, res_count) != 0;
        break;
    case RES_HEX:
        r = (n + RES_PER_ROW - 1u) / RES_PER_ROW;
        break;
    case RES_DMX:
        r = (n + RES_DMX_ROW - 1u) / RES_DMX_ROW;
        break;
    case RES_RDM:
        res_field(&p, n, ~0u, res_count, &r);
        break;
    }
    return r;
}

static unsigned res_from(void)                    /* the first of them that the list shows: the part's first row */
{
    unsigned from = (S.proto >= P_COUNT ? 0u : S.view == VIEW_HEX ? S.page : S.sub) * RES_ROWS;
    return from < res_total() ? from : 0;
}

static unsigned res_parts(void)
{
    return (res_total() + RES_ROWS - 1u) / RES_ROWS;
}

static unsigned res_rows(void)                    /* the rows of the list */
{
    unsigned left = res_total() - res_from();
    return left > RES_ROWS ? RES_ROWS : left;
}

static const char *res_label(unsigned row)
{
    pkt_t p;
    unsigned first, n, at;
    row += res_from();
    switch (res_kind(&p, &first, &n)) {
    case RES_ANA:
        for (unsigned l = 1, k = 0; l < ANA_LINES; l++)
            if (ana_has(ANA, S.proto, S.aopt, S.ch, l, res_text) && k++ == row)
                return ana_line(ANA, S.proto, S.aopt, S.ch, l, res_text) ? res_text : "";
        break;
    case RES_RDM:
        if (res_field(&p, n, row, res_text, &at))
            return res_text;
        break;
    case RES_HEX:
        *put_uint(res_text, row * RES_PER_ROW) = 0;
        return res_text;
    case RES_DMX:
        *put_uint(res_text, row * RES_DMX_ROW) = 0;
        return res_text;
    }
    return "";
}

static char *res_cell(char *o, unsigned e)        /* event e as the Hex view writes it */
{
    unsigned type = ev_type(&S.dec, e), v = ev_val(&S.dec, e);
    if (type >= EV_BREAK) {
        *o++ = type == EV_BREAK ? 'B' : 'M';
        *o++ = type == EV_BREAK ? 'K' : 'B';
    } else {
        *o++ = HEX[v >> 4];
        *o++ = HEX[v & 15];
        if (type == EV_BYTE_ERR)
            *o++ = '!';
        else if (ev_weak(&S.dec, e))
            *o++ = '?';
    }
    return o;
}

static int res_value(unsigned row, char *out)     /* (out has MENU_VALUE_MAX characters) */
{
    pkt_t p;
    char name[PKT_FIELD], *o = out;
    unsigned first, n, at = 0, lo = 0, hi = 0, more = 0;
    int kind = res_kind(&p, &first, &n);
    row += res_from();
    if (kind == RES_HEX || kind == RES_DMX) {
        unsigned per = kind == RES_HEX ? RES_PER_ROW : RES_DMX_ROW;
        lo = row * per;
        hi = lo + per < n ? lo + per : n;
    } else if (kind == RES_RDM) {                 /* a field's bytes: all of up to five, the first five of more; */
        unsigned nb = res_field(&p, n, row, name, &at);   /* a device id is in the field's name already */
        if (nb && nb != 6) {
            lo = at;
            hi = at + (nb > RES_PER_ROW ? RES_PER_ROW : nb);
            more = nb > RES_PER_ROW;
        }
    }
    for (unsigned i = lo; i < hi; i++) {
        if (o != out)
            *o++ = ' ';
        o = kind == RES_DMX ? put_uint(o, ev_val(&S.dec, first + i)) : res_cell(o, first + i);
    }
    if (more)
        o = put_str(o, "..");
    *o = 0;
    return MV_TEXT;
}

static void res_change(unsigned row, int dir)     /* left / right: the part, then the packet, before / after */
{
    unsigned hex = S.view == VIEW_HEX, parts = res_parts(), part = res_from() / RES_ROWS;
    unsigned n = hex ? 0 : pkt_count(&S.dec);
    (void)row;
    if (S.proto >= P_COUNT)
        return;
    if (dir > 0 && part + 1u < parts) {
        part++;
    } else if (dir < 0 && part) {
        part--;
    } else if (n > 1) {
        S.pkt = (uint8_t)((S.pkt + (dir > 0 ? 1u : n - 1u)) % n);
        S.sub = 0;                                /* (res_parts is the new packet's now) */
        part = dir > 0 || !res_parts() ? 0 : res_parts() - 1u;
    } else if (parts > 1) {                       /* one packet, or the Hex view: round its parts */
        part = dir > 0 ? 0 : parts - 1u;
    } else {
        return;
    }
    if (hex)
        S.page = (uint8_t)part;
    else
        S.sub = (uint8_t)part;
    S.menu.sel = S.menu.top = 0;
}

/* (step 56) " <time>" behind the Details title of a packet: its time from the trigger as `trig=` has it ("PACKET 1/10
 * -3776us"); nothing when it is not known or would not fit the 24 characters of the title */
static char *res_trig(const char *title, char *t)
{
    char x[16], *e;
    unsigned at = pkt_at(&S.dec, S.pkt);
    if (!trig_rate || at == EV_NO_POS)
        return t;
    e = trig_text(x, (int32_t)at - trig_at, RATES[trig_rate - 1u]);
    if ((t - title) + 1 + (e - x) > 23)
        return t;
    *t++ = ' ';
    for (const char *s = x; s < e; s++)
        *t++ = *s;
    return t;
}

static void res_def(menu_def_t *def, char *title) /* (title: 24 characters) */
{
    char *t;
    if (S.proto >= P_COUNT) {
        t = put_str(title, "RESULT");
    } else if (S.view == VIEW_HEX) {
        t = put_uint(put_str(title, "EVENTS "), ev_count(&S.dec));
    } else {
        t = put_uint(put_str(title, "PACKET "), S.pkt + 1u);
        *t++ = '/';
        t = put_uint(t, pkt_count(&S.dec));
    }
    if (res_parts() > 1) {
        t = put_uint(put_str(t, " p"), res_from() / RES_ROWS + 1u);
        *t++ = '/';
        t = put_uint(t, res_parts());
    }
    if (S.proto < P_COUNT && S.view != VIEW_HEX)  /* (step 56) the packet's time from the trigger, where it fits */
        t = res_trig(title, t);
    *t = 0;
    def->title = title;
    def->nrows = (uint8_t)res_rows();
    def->label = res_label;
    def->value = res_value;
    def->change = res_change;
}

static void res_close(void)
{
    res_open = 0;
    S.menu.flags = 0;
    S.menu.sel = S.menu.top = 0;
}

static void res_toggle(void)                      /* soft key 2 */
{
    if (!list_open())
        res_open = 0;
    if (list_open() && res_open) {
        res_close();
    } else if (!list_open() && res_rows()) {      /* (not over the settings list; not without a result) */
        res_open = 1;
        L.open = 0;
        S.menu.flags = MENU_OPEN;
        S.menu.sel = S.menu.top = 0;
    }
}

static __attribute__((noinline)) void res_draw(void *fb)
{
    menu_def_t def;
    char title[24];
    menu_state_t t = S.menu;
    res_def(&def, title);
    if (!def.nrows)                               /* the result has gone since the list was opened */
        return;
    if (t.sel >= def.nrows)
        t.sel = t.top = 0;
    if (S.proto >= P_COUNT) {                     /* an analysis' lines are long: the full width */
        t.flags = MENU_OPEN | MENU_FULL;
        menu_draw(&t, &def, fb);
    } else {
        sm_draw_menu(&t, &def, fb);
    }
}

static int res_key(int key)                       /* a key while the list is open: 1 = used */
{
    menu_def_t def;
    char title[24];
    res_def(&def, title);
    if (key == KEY_BACK || !def.nrows) {
        res_close();
        return 1;
    }
    if (S.menu.sel >= def.nrows)
        S.menu.sel = S.menu.top = 0;
    return menu_key(&S.menu, &def, key);
}

/* Everything of ours that lies over the stock picture (S.magic == MAGIC), drawn with fb: the
 * framebuffer, or a strip of it (strip.h). Returns the line for a stock message: the bottom one,
 * or above our block. */
static __attribute__((noinline)) void plot_ask(uint8_t *fb)   /* the sweep switches the generator's output on: said once, before the first */
{
    char t[40], *p = put_str(t, "Sine ");
    *put_str(ana_gen_ampl_text(p), ". Run again to start") = 0;
    menu_fill(fb, 44, 76, 232, 40, 2);
    menu_fill(fb, 44, 76, 232, 1, 5);
    menu_fill(fb, 44, 115, 232, 1, 5);
    menu_fill(fb, 44, 76, 1, 40, 5);
    menu_fill(fb, 275, 76, 1, 40, 5);
    fw_draw_text(52, 80, "The generator output goes ON", 0, 5, 0, fb);
    fw_draw_text(52, 97, t, 0, 1, 0, fb);
}

static __attribute__((noinline)) void plot_keys(uint8_t *fb, int marker)
{
    static const char *const name[4] = {"Run", "Marker", "Details", "Settings"};
    for (int k = 0; k < 4; k++) {
        int x = 2 + 80 * k;
        menu_fill(fb, x, 212, 76, 28, 4);
        menu_fill(fb, x, 212, 76, 1, 11);
        menu_fill(fb, x, 212, 1, 28, 11);
        menu_fill(fb, x + 75, 212, 1, 28, 11);
        fw_draw_text(x + 8, 218, k == 0 && S.hunt ? "Stop" : name[k], 0, k == 1 && marker ? 5 : 1, 0, fb);
    }
}

/* (flat: each part a function of its own, so that no big frame of ours lies under the stock text routine's) */
static __attribute__((noinline)) void plot_draw(uint8_t *fb)
{
    int fft = plot_mode() == PLOT_FFT;
    menu_fill(fb, 0, 20, 320, 220, 2);            /* over the stock picture; opaque, so the FPGA draws no grid or trace */
    if (fft)
        ana_plot_fft(fb, ANA, S.aopt);
    else
        ana_plot_bode(fb, ANA, bode_set_idx(0), bode_set_idx(1));
    if (!fft && (bode_f[1] & BODE_ASK))
        plot_ask(fb);
    plot_keys(fb, fft ? ana_fft_marker(ANA, 0) != 0 : ana_bode_marker(ANA, 0) != 0);
}

static void set_mode(int m);
void decode_plot_set(int m)                       /* scope_lists.c: the screen, PLOT_OFF or PLOT_BODE */
{
    if (S.magic != MAGIC)
        return;
    if (S.hunt && S.proto == M_BODE) {            /* a sweep runs: it is stopped, and that is all this press does */
        hunt_stop();
        return;
    }
    if (bode_ending())
        return;                                   /* (its settings are not back yet: the next pass) */
    if (S.hunt) {
        hunt_stop();
        hunt_cancel();
    }
    if (m != PLOT_OFF && S.proto != (m == PLOT_BODE ? M_BODE : M_FFT))
        set_mode(m == PLOT_BODE ? M_BODE : M_FFT);
    if (m != PLOT_OFF && list_open())
        S.menu.flags = 0;
    plot_mode_set((unsigned)m);
    bode_f[1] &= 63u;                             /* (the question again at the next sweep from the screen) */
    fw_redraw_wave();
}

int decode_plot(void)
{
    return S.magic == MAGIC ? (int)plot_mode() : PLOT_OFF;
}

static void stop_or_clear(void);
static void res_toggle(void);
/* (not through decode_menu_key: its Run may decode a stopped capture, and that chain under our_key is too deep) */
static __attribute__((noinline)) int plot_key(int key)    /* 1 = the plot's: the soft keys, the arrows, Back */
{
    unsigned ask = bode_f[1] & BODE_ASK, fft = plot_mode() == PLOT_FFT;
    bode_f[1] &= (uint8_t)~BODE_ASK;              /* any key takes the question off; Run answers it */
    if (key == 1) {                               /* Run / Stop: the sweep; the FFT of every capture until Stop */
        if (S.hunt) {
            stop_or_clear();
        } else if (!fft && !ask && !(bode_f[1] & BODE_YES)) {
            bode_f[1] |= BODE_ASK;                /* the first sweep since the screen was opened: say what it switches on */
        } else if (fft) {
            hunt_start();
        } else {
            bode_f[1] |= BODE_YES | BODE_GO;      /* (the sweep starts from decode_task) */
        }
    } else if (key == 2) {                        /* Marker: on (Bode: the middle of what was swept; FFT: the highest column), off */
        if (fft)
            ana_fft_marker(ANA, 1);
        else
            ana_bode_marker(ANA, 1);
    } else if (key == 3) {                        /* Details: the result as a list */
        res_toggle();
    } else if (key == 4) {                        /* Settings: the Decode list */
        S.menu.flags = list_open() ? 0 : MENU_OPEN;
        S.menu.sel = S.menu.top = 0;
        L.open = 0;
        res_open = 0;
    } else if (key == KEY_LEFT || key == KEY_RIGHT) {
        if ((fft ? ana_fft_marker(ANA, 0) : ana_bode_marker(ANA, 0)) && arrow_step(key)) {
            if (fft)
                ana_fft_marker(ANA, key == KEY_RIGHT ? 2 : 3);
            else
                ana_bode_marker(ANA, key == KEY_RIGHT ? 2 : 3);
        }
    } else if (key == KEY_BACK) {
        decode_plot_set(PLOT_OFF);
    } else if (key == KEY_UP || key == KEY_DOWN) {    /* Bode: up = a sweep of the decade around the marker, down = Start .. Stop again; */
        if (!fft && !S.hunt && (bode_f[1] & BODE_YES) && (key == KEY_UP ? ana_bode_zoom(ANA) : ana_bode_zoomed(ANA)))
            bode_f[1] |= BODE_GO;                 /* (else nothing: not the channel's V/div behind the plot) */
    } else {
        return 0;
    }
    fw_redraw_wave();
    return 1;
}

FAR static int draw_ours(void *fb)
{
    int y = Y_LAST, side = 0, plot = FW_MODE != MODE_DMM && plot_on();
    if (plot)
        plot_draw(fb);
    /* (res_open is not touched here: the two keys that open a list put it right. Until 2026-12-12 the reason was
     * also that nothing of ours might touch RAM2 while the scope idles; that rule is gone, tools/targets/a05.py RAM2.) */
    /* S survives warm resets; never trust it further than the bounds draw_overlay relies on */
    if (FW_MODE == MODE_DMM) {                    /* the meter screen over the stock one, else the logger's line on the stock screen; */
#ifndef FW_TARGET_C06                             /* (c06: OWON's screen alone: no meter screen, no log; meter.c) */
        if (!meter_draw(fb) && S.logging)         /* over it a System list of ours (scope_lists.c sm_dmm_key) */
            draw_dmm_log(fb);
#endif
        if (sm_shown(&S.menu))
            sm_draw(&S.menu, fb);
    } else if (sm_shown(&S.menu)) {               /* the list of a stock menu (its rows read the firmware's own settings) */
        if (kp_where() == KP_SCOPE && sm_shown(&S.menu) != SM_METER)
            kp_close();                           /* (the pad belongs to the MULTIMETER list) */
        if (kp_where() == KP_SCOPE)               /* the pad in place of the MULTIMETER list (keypad.c) */
            kp_draw(fb, KP_TXT_TOP_SCOPE);
        else
            sm_draw(&S.menu, fb);
        side = sm_shown(&S.menu) == SM_SERVICE ? 2 : 1;   /* (Service: always the full width) */
    } else if (bar_shown() && list_open() && S.proto < M_END && S.ch < SRC_COUNT) {
        side = 1;
        if (L.open) {
            plog_draw(fb);
            side = 2;                             /* (the packet log: the full width) */
        } else if (res_open) {
            res_draw(fb);
        } else {
            sm_draw_menu(&S.menu, &DECODE_MENU, fb);
        }
    } else if (!plot && S.place < PLACE_OFF && S.view < VIEW_COUNT && S.filter < F_COUNT && S.proto < M_END && FW_MODE == 0 &&
               result_check() && S.status != ST_NONE && S.status <= ST_LAST &&
               (lane_view() || (unsigned)S.page * PER_PAGE < ev_room(&S.dec))) {
        /* (result_check first: it may turn the status into "decode again") */
        y = lane_view() && S.status == ST_OK ? draw_lane(fb) : draw_overlay(fb);
    }
    /* The multimeter's reading (step 38, meter.c): a line at the edge, above the decoder's; a stock message goes above
     * it. With a side list open the function and the reading left of the list; under a list of the full width none. */
    if (!plot && FW_MODE == 0 && (!side || (side == 1 && !(sm_style() & STYLE_FULL))) && meter_scope_draw(fb, y, side) && !side)
        y -= DY;
    return y;
}

/* ---- the start screen (step 65; issue 10, the user 2026-12-15: "a custom openHDS boot overlay while it initializes") ----
 * On the HDS2202S's board the stock display task aligns the ADC the second time it runs (FUN_0801858C -> FUN_080282B8,
 * factory block +07B): 4.5 s in which the main loop stands still behind the FPGA's progress bar, and the screen keeps the
 * one frame sent before it: a stock screen, with stock menus that are gone a moment later. That frame, and any other
 * before the patch has set itself up, is this one. It needs nothing of S and writes only the frame.
 * With a key held it is not drawn: Back (safe mode), the stock reset chord and whatever else is asked for while
 * switching on looks as it always did; so it does in safe mode. (0: the matrix has not been read yet; the power key
 * is no key of the matrix and is often still down.) The middle is left free for the progress bar. */
static int start_screen_on(void)
{
    return FW_MS < SAFE_WINDOW_MS && !safe_mode() && (S.magic != MAGIC || FW_MS < S.seen_ms) && (FW_KEY_RAW == 0x3FF || !FW_KEY_RAW);
}

#define LOGO_SCALE 4                              /* a pixel of font 1 is a square of this */
static __attribute__((noinline)) void start_screen(uint8_t *fb)
{
    static const char *const word[2] = {"Open", "HDS"};
    static const char build[] = "build " STR(BUILD_ID), hint[] = "Hold Back while switching on: OWON's own screens";
    int w0 = (int)fw_text_width(word[0], 1), w = w0 + (int)fw_text_width(word[1], 1), x0 = 160 - w * LOGO_SCALE / 2;
    menu_fill(fb, 0, 0, 320, 240, 2);
    fw_draw_text(0, 200, word[0], 1, 1, 0, fb);   /* the two words small, in the corner; each pixel then as a square */
    fw_draw_text(w0, 200, word[1], 1, 1, 0, fb);
    for (int y = 0; y < 24; y++)
        for (int x = 0; x < w; x++) {
            unsigned b = fb[(200 + y) * 160 + (x >> 1)];
            if (((x & 1) ? b & 15u : b >> 4) == 1)
                menu_fill(fb, x0 + x * LOGO_SCALE, 28 + y * LOGO_SCALE, LOGO_SCALE - 1, LOGO_SCALE - 1, x < w0 ? 1 : 5);
        }
    menu_fill(fb, 0, 200, 320, 40, 2);
    fw_draw_text(160 - (int)fw_text_width(build, 0) / 2, 176, build, 0, 1, 0, fb);
    fw_draw_text(160 - (int)fw_text_width(hint, 0) / 2, 218, hint, 0, 10, 0, fb);
}

/* Replaces `bl fw_flush` in the display task (FUN_0801858C); r0 = framebuffer. */
void overlay_flush(void *fb)
{
    if (start_screen_on()) {
        start_screen(fb);
        fw_flush(fb);
        FW_REDRAW_ALL = 1;                        /* the scope renderer repaints only what has changed: here the whole frame was painted over */
        return;
    }
    if (S.magic != MAGIC) {                       /* not set up, another build's block, safe mode: nothing of ours */
        fw_flush(fb);
        return;
    }
    if (strip_owns())                             /* strips (strips.c) have sent what there was to send */
        return;
    if (meter_quiet())                            /* the meter screen is on the display and nothing of it has changed: no frame */
        return;
    key_sample();
    if (!sm_frame(&S.menu, fb, draw_ours(fb))) {  /* (1: a frame the stock renderer drew a popup into that is ours now) */
        fw_flush(fb);
        meter_keys_poll();                        /* (sending the frame is long too: meter.c, and here) */
        key_sample();
    }
}

/* ---- what strip mode (strips.c) needs of this file ----------------------------------------- */
FAR int ui_magic(void)
{
    return S.magic == MAGIC;
}

FAR int ui_dmm_list(void)                         /* (meter.h) */
{
    return S.magic == MAGIC && sm_dmm_list(&S.menu);
}

FAR int ui_ready(void)                            /* ... and decode_task has passed in the last 2 s of this session */
{
    return S.magic == MAGIC && FW_MS - S.seen_ms < 2000u;
}

FAR void ui_draw(uint8_t *fb)
{
    /* The colours are FPGA registers, not pixels, so a change of theme changes no pixel call. The
     * theme is put into the frame hash (a new theme = a new frame), and its registers are written
     * on the pass that draws nothing, before any frame of this display pass is sent: decode_task
     * writes them once per main-loop pass, which may be after it, and the Auto key loads the
     * stock colours. (Whether the FPGA needs a new frame to show new colours is not known.) */
    unsigned t = theme();
    if (t && fb == FW_FB + STRIP_TAG_DRY)
        theme_write(t);
    strip_mix(fb, 0x54480000u + t, 0);
    sm_line(&S.menu, fb, draw_ours(fb));
}

FAR void ui_take(void)
{
    sm_take(&S.menu);
}

FAR uint16_t *ui_strip_t(void)
{
    return S.strip_t;
}

/* ---- menu 6: Decode ---------------------------------------------------------------------- */

static void label(void *fb, const char *s, int region)
{
    fw_draw_label(fb, s, STR_RAW, region, 0, 1, 0, 0, 1, 0);
}

static const char *src_name(unsigned ch)
{
    static const char *const n[] = {"CH1", "CH2", "CH1-CH2"};
    return n[ch < SRC_COUNT ? ch : 0];
}

void decode_menu_enter(int arg)
{
    (void)arg;
    if (!ensure_init())
        return;
    for (int k = 0; k < 4; k++)
        FW_KEY_ENABLED(k) = 1;
    FW_MENU_DIRTY = 1;                            /* (runs after every soft key too: the list stays as it is) */
}

void decode_menu_label(void *fb, int key)
{
    static const char *const keys[] = {"Run", "Next", "Learn", "Settings"};
    if (!ensure_init())
        return;
    label(fb, "Decode", REGION_TITLE);
    label(fb, key == 0 && S.hunt ? "Stop" : key == 1 && !lane_view() ? "Details" : keys[key & 3], REGION_KEY(key & 3));
}

/* The analysis modes after Meas (Math, FFT, Mask) draw their trace into reference slot R4
 * (analyze.c ref_show). While one of them is the Decode mode, R4 is theirs: the reference list of
 * the Save menu (scope_lists.c) shows this name in place of the R4 switch and saves no reference
 * into R4. 0 = R4 is the stock firmware's. */
const char *decode_r4_owner(void)
{
    return S.magic == MAGIC && S.proto > M_MEAS && S.proto < M_PULSE ? mode_name(S.proto) : 0;
}

/* new mode: stop a hunt, drop the old result, hide R4 if the old mode drew it */
static void set_mode(int m)
{
    if ((S.hunt && S.proto == M_BODE) || bode_ending()) {     /* a Bode sweep: stopped, and the scope put back by decode_task, */
        if (S.hunt)                               /* before anything else changes (its state is in the block a new mode clears): */
            hunt_stop();                          /* this press does only that */
        return;
    }
    if (S.hunt) {
        hunt_stop();
        hunt_cancel();
    }
    if (S.proto > M_MEAS && S.proto < M_PULSE)
        ana_ref_off();
    S.proto = (uint8_t)m;
    S.aopt = 0;
    dec_clear();
    S.status = ST_NONE;
    ana_reset(ANA);
}

/* Learn in Mask or Pulse mode, on the stopped capture: the envelope / the limits (analyze.c) */
static __attribute__((noinline)) void learn_capture(void)
{
    uint32_t n = record_len();
    if (S.proto == M_PULSE)
        ana_learn_pulse(ANA, S.ch < SRC_COUNT ? S.ch : 0, n, sample_rate());
    else
        ana_learn(ANA, S.aopt, S.ch, n);
    S.status = ST_OK;                             /* shows the counts, or why it failed */
    readout_done();
}

/* Next: the hex view's next page; in the packet views the packet's next page, then the next packet.
 * After the last one it starts again at the first. */
static void next_page(void)
{
    result_check();
    if (lane_view()) {                            /* the lane: the next packet's first byte */
        pkt_t q;
        int k = pkt_of(&S.dec, lane_sel(), &q);
        if (pkt_get(&S.dec, (unsigned)(k + 1), &q) || pkt_get(&S.dec, 0, &q))
            lane_set(q.first);
        if (lane_on())
            lane_follow(0);
        return;
    }
    if (S.view == VIEW_HEX) {
        S.page++;
        if ((unsigned)S.page * PER_PAGE >= ev_count(&S.dec))
            S.page = 0;
        return;
    }
    pkt_t p;
    if (pkt_get(&S.dec, S.pkt, &p) && ++S.sub < pkt_pages(&S.dec, &p, S.view))
        return;
    S.sub = 0;
    if (S.pkt == 255 || ++S.pkt >= pkt_count(&S.dec))     /* (the packet number is a byte) */
        S.pkt = 0;
}

/* ---- the settings list (fw/menu.c draws it and handles its keys) -------------------------- */

enum { ROW_MODE, ROW_SOURCE, ROW_BAUD, ROW_FORMAT, ROW_STOP, ROW_VIEW, ROW_PLACE, ROW_LOG, ROW_SERIAL,
       ROW_STYLE, ROW_THEME, ROW_MENUS, ROW_PLOG, ROW_COUNT };
_Static_assert(ROW_PLOG == ROW_PLOG_AT, "the Decode list's row that opens the packet log");

static int list_open(void)                        /* the Decode settings list (not a list of scope_lists.c) */
{
    return (S.menu.flags & (MENU_OPEN | SM_BITS)) == MENU_OPEN;
}

static const char *row_label(unsigned row)
{
    static const char *const n[ROW_COUNT] = {"Mode", "Source", "Baud", "Format", "Stop on", "View", "Result text",
                                             "Log to file", "Serial out", "Menu style", "Theme", "Menus", "Packet log"};
    if (S.proto == M_BODE && row >= ROW_SOURCE && row <= ROW_PLACE)    /* (Input: which channel has Gen Out and the circuit's input; the other is its output) */
        return row == ROW_SOURCE ? "Refine" : row == ROW_BAUD ? "Start" : row == ROW_FORMAT ? "Stop" : row == ROW_STOP ? "Points/decade"
                                 : row == ROW_VIEW ? "Amplitude" : "Input";
    if (S.proto == M_FFT && row >= ROW_BAUD && row <= ROW_STOP)       /* (the last two are the plot screen's) */
        return row == ROW_BAUD ? "Scale" : row == ROW_FORMAT ? "Window" : "Average";
    if (row == ROW_FORMAT && S.proto >= P_COUNT)
        return "Option";
    return n[row < ROW_COUNT ? row : 0];
}

static int row_text(unsigned row, char *out)
{
    static const char *const place[] = {"Bottom", "Top", "Off"};
    int ana = S.proto >= P_COUNT;
    char *p = out;
    switch (row) {
    case ROW_MODE:
        p = put_str(p, mode_name(S.proto));
        break;
    case ROW_SOURCE:
        if (S.proto == M_BODE)                    /* more points where the curve bends (analyze.c "Refine"; needs strips) */
            p = put_str(p, S.aopt & 4u ? "Auto" : "Off");
        else
            p = put_str(p, src_name(S.ch));
        break;
    case ROW_BAUD:
        if (S.proto == M_FFT)
            p = put_str(p, (S.aopt >> 2 & 3) == 1 ? "5dB/div" : (S.aopt >> 2 & 3) == 2 ? "20dB/div" : "10dB/div");
        else if (S.proto == M_BODE)
            p = ana_bode_ftext(p, bode_set_idx(0));
        else if (ana)
            p = put_str(p, "-");
        else if (S.baud && S.baud < N_BAUDS)
            p = put_uint(p, BAUDS[S.baud]);
        else
            p = put_str(p, "Auto");
        break;
    case ROW_FORMAT:
        if (S.proto == M_BODE)
            p = ana_bode_ftext(p, bode_set_idx(1));
        else if (ana)
            p = put_str(p, ana_opt(S.proto, S.aopt));
        else
            p = put_str(put_str(p, FMTS[S.fmt % 6]), S.fmt >= 6 ? " inv" : "");
        break;
    case ROW_STOP:
        if (S.proto == M_BODE) {
            p = put_str(p, ana_opt(M_BODE, S.aopt));
            break;
        }
        if (S.proto == M_FFT) {
            p = put_str(p, (S.aopt >> 4 & 3) == 1 ? "4" : (S.aopt >> 4 & 3) == 2 ? "16" : "Off");
            break;
        }
        if (S.filter == F_PID || S.filter == F_UID) {     /* "PID 0060" / "UID 8761" (last 4 digits) */
            unsigned v = S.filter == F_PID ? S.f_pid : (unsigned)S.f_uid[4] << 8 | S.f_uid[5];
            p = put_str(p, S.filter == F_PID ? "PID " : "UID ");
            for (int i = 3; i >= 0; i--)
                *p++ = HEX[(v >> (4 * i)) & 15];
        } else {
            p = put_str(p, filter_name(S.filter));
        }
        break;
    case ROW_VIEW:
        if (S.proto == M_BODE)                    /* the generator's own amplitude */
            p = ana_gen_ampl_text(p);
        else
            p = put_str(p, view_name(S.view));
        break;
    case ROW_PLACE:
        if (S.proto == M_BODE)                    /* the Input row (option bit 3) */
            p = put_str(p, S.aopt & 8u ? "CH2" : "CH1");
        else
            p = put_str(p, place[S.place < PLACE_COUNT ? S.place : 0]);
        break;
    case ROW_LOG:
        return S.logging ? MV_ON : MV_OFF;
    case ROW_SERIAL:
        return S.uart ? MV_ON : MV_OFF;
    case ROW_STYLE:
        p = put_str(p, style_full() ? "Full" : "Side");
        break;
    case ROW_THEME:
        p = put_str(p, theme_name(theme()));
        break;
    case ROW_PLOG:                                /* right arrow: the packet log as a list */
        p = put_str(p, ">");
        break;
    case ROW_MENUS:                               /* the Trigger / CH / Hori / Measure / Save keys: our lists, or the stock soft-key menus */
        p = put_str(p, FW_SET_MENUS == 1 ? "Stock" : "List");
        break;
    }
    *p = 0;
    return MV_TEXT;
}

static void step(uint8_t *v, int dir, unsigned count)    /* next / previous of `count` values */
{
    *v = (uint8_t)((*v + (dir > 0 ? 1u : count - 1u)) % count);
}

static void row_change(unsigned row, int dir)
{
    switch (row) {
    case ROW_MODE:
        set_mode((int)((S.proto + (dir > 0 ? 1u : M_END - 1u)) % M_END));
        break;
    case ROW_SOURCE:
        if (S.proto == M_BODE) {
            if (!S.hunt)
                S.aopt ^= 4u;
        } else {
            step(&S.ch, dir, SRC_COUNT);
        }
        break;
    case ROW_BAUD:
        if (S.proto == M_FFT)                     /* Scale: bits 2, 3 */
            S.aopt = (uint8_t)((S.aopt & ~0x0Cu) | ((S.aopt >> 2 & 3u) + (dir > 0 ? 1u : 2u)) % 3u << 2);
        else if (S.proto == M_BODE && !S.hunt)
            bode_set_put(0, (bode_set_idx(0) + (dir > 0 ? 1u : BODE_FREQS - 1u)) % BODE_FREQS);
        else if (S.proto < P_COUNT)
            step(&S.baud, dir, N_BAUDS);
        break;
    case ROW_FORMAT:
        if (S.proto == M_BODE) {
            if (!S.hunt)
                bode_set_put(1, (bode_set_idx(1) + (dir > 0 ? 1u : BODE_FREQS - 1u)) % BODE_FREQS);
        } else if (S.proto == M_FFT) {            /* Window: bits 0, 1 */
            S.aopt = (uint8_t)((S.aopt & ~3u) | ((S.aopt & 3u) + (dir > 0 ? 1u : 2u)) % 3u);
        } else if (S.proto >= P_COUNT) {
            step(&S.aopt, dir, (unsigned)ana_opts(S.proto));
        } else {
            step(&S.fmt, dir, 12);
        }
        break;
    case ROW_STOP:
        if (S.proto == M_BODE) {
            if (!S.hunt)                          /* (bits 0, 1; bit 2 is Refine) */
                S.aopt = (uint8_t)((S.aopt & ~3u) | ((S.aopt & 3u) + (dir > 0 ? 1u : 3u)) % 4u);
        } else if (S.proto == M_FFT) {            /* Average: bits 4, 5 (the average starts again) */
            S.aopt = (uint8_t)((S.aopt & ~0x30u) | ((S.aopt >> 4 & 3u) + (dir > 0 ? 1u : 2u)) % 3u << 4);
            ana_reset(ANA);
        } else {
            step(&S.filter, dir, F_COUNT);
        }
        break;
    case ROW_VIEW:
        if (S.proto == M_BODE) {
            if (!S.hunt)
                ana_gen_ampl_step(dir);
            break;
        }
        step(&S.view, dir, VIEW_COUNT);
        S.page = S.pkt = S.sub = 0;
        break;
    case ROW_PLACE:
        if (S.proto != M_BODE)
            step(&S.place, dir, PLACE_COUNT);
        else if (!S.hunt)
            S.aopt ^= 8u;
        break;
    case ROW_LOG:
        S.logging ^= 1;
        log_toggled();
        break;
    case ROW_SERIAL:
        S.uart ^= 1;
        emit_uart();                              /* print the current result right away */
        break;
    case ROW_STYLE:
        FW_SET_STYLE = (uint8_t)(sm_style() ^ STYLE_FULL);
        break;
    case ROW_THEME:
        set_theme(theme_step(theme(), dir));     /* the built-in ones, then the own slots that hold a theme */
        break;
    case ROW_PLOG:
        if (dir > 0)
            plog_show(1);
        break;
    case ROW_MENUS:                               /* kept in the stock settings: 1 = Stock, anything else = List */
        FW_SET_MENUS = FW_SET_MENUS != 1;
        break;
    }
    fw_redraw_wave();
}

static const menu_def_t DECODE_MENU = {"DECODE", ROW_COUNT, row_label, row_text, row_change};

/* Stop. A hunt ends (its "Hunting ..." line goes, a result it was showing stays). With no hunt
 * running, the result or status on screen is taken off, so that there is always a way to. */
static void stop_or_clear(void)
{
    if (S.hunt) {
        hunt_stop();
        hunt_cancel();
        if (S.status == ST_HUNTING)
            S.status = ST_NONE;
    } else {
        S.status = ST_NONE;
    }
}

void decode_menu_key(int key)
{
    if (!ensure_init())
        return;
    switch (key) {
    case 0:
        if (S.hunt) {                             /* Stop: cancel the hunt / logging */
            stop_or_clear();
        } else if (S.proto == M_BODE) {           /* Bode runs on its screen (the sweep switches the generator on: asked there) */
            if (FW_XY)
                fw_xy_mode(0);
            decode_plot_set(PLOT_BODE);
        } else if (fw_is_stopped() && !S.logging) {   /* decode the capture on screen */
            run_decode();
            plog_run();
            emit_uart();
        } else {                                  /* hunt for a packet (or log) */
            hunt_start();
        }
        break;
    case 1:                                       /* the lane: the next packet; else the result as a list */
        if (lane_view())
            next_page();
        else
            res_toggle();
        break;
    case 2:                                       /* Learn PID + UID from the shown packet */
        if (S.proto == M_MASK || S.proto == M_PULSE) {   /* Mask: envelope, Pulse: limits, from the capture on screen */
            if (fw_is_stopped() && !S.hunt)
                learn_capture();
            break;
        }
        result_check();
        if (pkt_learn(&S.dec, S.pkt, &S.f_pid, S.f_uid) && S.filter != F_UID)
            S.filter = F_PID;
        break;
    case 3:                                       /* Settings: open / close the list */
        S.menu.flags = list_open() ? 0 : MENU_OPEN;
        S.menu.sel = S.menu.top = 0;
        L.open = 0;                               /* (the Decode list, not the packet log) */
        res_open = 0;                             /* (nor the result's list) */
        break;
    }
    fw_redraw_wave();                             /* clear the old overlay */
    FW_KEY_REDRAW(key & 3) = 1;
}

/* Replaces `bl scope_key_handler` in the key task (0x08020476), scope mode only; r0 = key code.
 * Without a state block that is set up (cold start, another build's block, safe mode) the stock
 * handler gets the key and nothing else happens. Otherwise:
 * - while the Decode settings list is showing, the arrows and Back belong to it;
 * - while a list of a stock menu is showing (scope_lists.c), the arrows, Back and F1..F4 are its own;
 * - with no list, Back takes a result or status line off the screen (not during a hunt);
 * - Trigger / CH / Hori / Measure / Save / System with Menus = List run the stock handler from
 *   sm_menu_key, which then puts the list where the stock bar would be;
 * - an arrow or a two-arrow chord with the lists on and none open is the stock handler's, called
 *   from key_hook with its one small frame under it: straight after it sm_tick takes the value
 *   popup the handler raised to the bottom line, before the display task of this pass can draw it;
 * - every other key, and every key at any other time, is the stock handler's: it is reached by a
 *   jump at the end of key_hook, with no frame of ours left on the stack. That is also how the
 *   soft key that confirms a stock confirmation gets there (Default setting, the factory reset,
 *   the calibration): the stock routine runs on the stock stack.
 * A held arrow is paced by arrow_step (scope_lists.c). */
static __attribute__((noinline)) int our_key(int key)    /* 1 = dealt with; 2 = the stock handler, then sm_tick; 0 = the stock handler */
{
    int plot = plot_on() && !sm_shown(&S.menu) && !(FW_CONFIRM & 1);
    if (plot && key >= 1 && key <= 4)             /* the plot's soft keys, also with one of its lists open (no stock bar handles them) */
        return plot_key(key);
    if (bar_shown() && list_open()) {
        if (key >= KEY_UP && key <= KEY_RIGHT && !arrow_step(key))
            return 1;                             /* a held arrow between two steps */
        if (L.open ? plog_key(key) : res_open ? res_key(key) : menu_key(&S.menu, &DECODE_MENU, key)) {
            for (int k = 0; k < 4; k++)
                FW_KEY_REDRAW(k) = 1;
            fw_redraw_wave();
            return 1;
        }
    } else if (plot && plot_key(key)) {
        return 1;
    } else if (sm_list_key(&S.menu, key)) {
        return 1;
    } else if (key >= KEY_UP && key <= KEY_RIGHT && lane_on()) {   /* the lane: select, zoom */
        if (arrow_step(key))
            lane_key(key);
        return 1;
    } else if (key == KEY_BACK && S.hunt == HUNT_OFF && S.status != ST_NONE && S.place < PLACE_OFF) {
        S.status = ST_NONE;                       /* Back takes the result or status line off the screen, */
        fw_redraw_wave();                         /* with or without the menu bar; the next Back is the firmware's */
        return 1;
    }
    return sm_menu_key(&S.menu, key);
}

static __attribute__((noinline)) void key_done(void)     /* (a function of its own: key_hook then keeps only the key across the stock handler) */
{
    sm_tick(&S.menu);
}

void key_hook(int key)
{
    if (S.magic == MAGIC) {
        int r = our_key(key);
        if (r == 1)
            return;
        if (r) {
            fw_scope_key(key);
            key_done();
            return;
        }
    }
    fw_scope_key(key);
}

/* Replaces `bl FUN_08035B7C` in the key task (0x0802047E), multimeter mode only; r0 = key code. With
 * a state block that is set up the System lists may take the key (scope_lists.c sm_dmm_key: Menus =
 * List and the meter screen on the display); every other key, and every key without that block
 * (cold start, another build's block, safe mode), is the stock multimeter handler's, as before. */
void dmm_key_hook(int key)
{
    if (S.magic == MAGIC && sm_dmm_key(&S.menu, key))
        return;
    if (S.magic == MAGIC && meter_key_ours(key))  /* (the meter screen's keys go to it alone: meter.c) */
        return;
    fw_dmm_key(key);
}

/* ---- Save menu, page 1: soft key 4 opens the Decode menu --------------------------------- */

void save_menu_enter(int arg)
{
    fw_save_enter(arg);
    if (!safe_mode())
        FW_KEY_ENABLED(3) = 1;                    /* the original leaves key 4 disabled */
}

void save_menu_label(void *fb, int key)
{
    if (key != 3 || safe_mode()) {
        fw_save_label(fb, key);
        return;
    }
    fw_draw_label(fb, 0, STR_SAVE, REGION_TITLE, 0, 1, 0, 0, 1, 0);
    label(fb, "Decode", REGION_KEY(3));
}

void save_menu_key(int key)
{
    if (key != 3 || safe_mode()) {
        fw_save_key(key);
        return;
    }
    fw_menu_show(6);                              /* same sequence the key handler uses */
    fw_menu_open(6);
    fw_menu_redraw();
}

/* ---- SCPI commands on repurposed nodes (tools/build_patch.py SCPI_PATCHES) ------------------ *
 * Each handler is installed as both setter and query of its node; FW_SCPI_QUERY tells them apart.
 *   :DECode?                  "# status=... packets=N", one line per packet (same as Serial), then
 *                             the line "# end" (in safe mode: the safe-mode line, then "# end").
 *                             status: none ok hunting no-levels (a flat line) no-baud no-packet
 *                             (no two levels, but the line is alive) lost (the result was in the
 *                             freed area, which has been taken since: decode again); theme=<0..4>;
 *                             events=<n> lost=<events the list had no room for> list=short|long
 *                             (232 events in the state block / 2048 with positions in the freed
 *                             area, while strips draw the screen). weak=<bytes flagged uncertain>:
 *                             DMX at 500 kSa/s (spb=2.00) and 250 kSa/s (spb=1.00) is decoded from
 *                             2 samples a bit and from 1; a byte such a decode is not sure of has
 *                             a '?' behind its value in the packet's line, which counts them as
 *                             weak=<n>; they are no errors. status no-area: such a decode needs the
 *                             freed area (strips on).
 *                             A packet's line is sent in pieces of at most 240 characters, broken
 *                             at a blank where there is one from column 200 on; a line that starts
 *                             with '+' continues the line before it (to read: take out every line
 *                             break that is followed by '+', and that '+'). The packet lines of
 *                             one report are at most 4000 characters; where that ends the report
 *                             says "# cut at packet <k> of <n>" (packet k is incomplete, the ones
 *                             behind it are missing; the Hex and packet views on the scope have
 *                             everything). The whole reply is under 4400 characters. Over USB a
 *                             host that leaves a packet untaken (the stock send gives up after
 *                             about 92 ms) gets no more of the report
 *   :DECode? M                the multimeter in one line, then the line "# end" (step 5; for the PC:
 *                             the stock `:DMM:MEAS?` answers 0 for an overload, and every stock
 *                             query takes about 220 ms in multimeter mode):
 *                               # dmm fn=DCV range=2V auto=1 hold=0 rel=0 val=1.2340 unit=V ol=0
 *                               seq=17 scr=new n=12 min=1.233900 avg=1.234012 max=1.234100 su=V q=-
 *                               log=off rows=0
 *                             (one line; the words are explained at meter_reply in meter.c.) seq
 *                             counts the readings of the multimeter chip: the same number again =
 *                             the same reading again. log / rows: Log to file is off / on / err (a
 *                             file error), and the rows written since it was switched on.
 *                             Outside multimeter mode: "# dmm off mode=<0 scope, 1 generator>";
 *                             in safe mode the safe-mode line, as for `:DECode?`.
 *                             The form. For a query the stock lexer FUN_0801E538 copies what
 *                             follows "?" and one more character into the argument buffer
 *                             (fw_api.h FW_SCPI_ARG), which it has emptied at the start of the
 *                             command: `:DECode?` finds "" there and gives the report, as ever;
 *                             `:DECode? M` finds "M" (either case; only the first letter is
 *                             looked at, and any other text gives the report). It is the form of
 *                             `:MEMory? W <start> <count>`, a query with a text behind one blank,
 *                             which that handler has shown to be safe on the scope; the two nodes
 *                             are different ones, and neither looks at the other's letter.
 *   :DECode RUN|HUNT|STOP     decode the stopped capture / start a hunt (or log) / stop it. STOP
 *                             with no hunt running takes the result or status text off the screen
 *   :DECode CH1|CH2|DIFF      what to decode: a channel, or the pair CH1 - CH2 (RS-485: Data+ on
 *                             CH1, Data- on CH2, both DC); :MEMory CH1|CH2|DIFF sets the same
 *   :DECode COLour <n> <hhhh> palette test: framebuffer colour index n = 3..15 becomes the RGB565
 *                             value hhhh (exactly four hex digits) = FPGA register 0xC0 + n - 3;
 *                             n = 16 is register 0xCD. Nothing is kept: the firmware reloads its
 *                             palette at the start and on the Auto key, and a theme writes 3..15
 *                             again on the next pass. Anything else after COL writes nothing
 *   :DECode THEme <n>         0..7 the built-in themes (Stock, Matrix, Synthwave, Vaporwave, Game Boy, Amber,
 *                             Ice, High contrast), 8..15 the own slots 1..8; PUT / NAME / SAVE / DEL fill and
 *                             keep a slot (theme_command); the Theme row of the list; remembered by the firmware's own
 *                             settings file, so it is there again after a clean power-off
 *   :DECode GRId <n>          brightness of the plot's grid: 0 Normal, 1 Dim, 2 Off, 3 Bright (the Grid
 *                             row of the System list; kept with the theme in the settings)
 *   :DECode SENsor <w>        the multimeter's sensor (fw/sensor.c sen_command; the METER list's
 *                             Sensor rows): OFF | TC | CLAMP | TYPE <K|J|T|E|N> | CJ <0..50> |
 *                             UNIT <C|F|K> | MVA <0.1 .. 10000, 3 decimals>; kept in 1:/METER.TXT,
 *                             written on the next pass. `:DECode? S` answers "# sensor kind= type=
 *                             cj= tunit= mva= fits= val= vunit= file=" and "# end" (sensor_report)
 *   :DECode X <n>             strip drawing (strips.c): 1 = the scope screen is drawn in strips and
 *                             only when it has changed, 0 = as the stock firmware draws it (kept
 *                             with the settings; not with Menus = Stock). Scope mode, not in the first
 *                             10 s after the start. (6 / 7, timing runs, were taken out 2026-12-04: the
 *                             report's sf= / sp= stay 0/0.)
 *                             The same switch is the System list's row "Screen memory" (Strips =
 *                             value 2 of the Menus byte); Back held while switching on (safe mode)
 *                             sets it back to Full for good. The report's st= says what strips do:
 *                             1 while they draw / generation of the freed area / frames sent /
 *                             ms of the last frame / display passes
 *   :DECode KEY <n>           one press and release of key n = 1..18 except 9 (System): 1-4 soft
 *                             keys, 5 Mode, 6 CH, 7 Hori, 8 Back, 10 Save, 11 up, 12 down, 13 left,
 *                             14 right, 15 Measure, 16 Auto, 17 Trigger, 18 Run/Stop. It is handed
 *                             to the key task like `:PRACTISE:KEYSET`, so one key per main-loop
 *                             pass; an arrow is one step and leaves no held key behind
 *   :DECode UPDATE [s]        arm a firmware update (USB becomes the drive), restart after s seconds
 *                             (default 45, 10..240) so that the bootloader installs 1:/Scope.upp
 *   :DECode REBOOT            restart through the bootloader now; also ends safe mode
 *                             (UPDATE, REBOOT, COLour, KEY, THEme and SENsor need their first three
 *                             letters; all other words one)
 *   :DECode LOG ON|OFF        logger (hunt forever, append to 1:/DECODE.TXT)
 *   :DECode FILTER <name>     Any RDM Resp NACK Error PID UID DMX Disc (first 3 letters)
 *   :DECode PROTO <mode>      DMX UART LIN I2C SPI CAN WS2812 IR Meas Math FFT Mask (3 letters)
 *   :DECode OPT <n>           option n of the analysis mode (Math 0 1-2, 1 1+2, 2 Avg; FFT 0 Hann,
 *                             1 Rect; Mask tolerance 0..3 = 2/4/8/16 codes)
 *   :DECode LEARN             Mask: learn the envelope, Pulse: the limits, from the stopped capture
 *   :DECode GEN DMX|RDM|INV|OFF  generator plays a DMX frame (180 slots, slot k = k) / an RDM
 *                             DISC_UNIQUE_BRANCH request every 8.192 ms, idle high as on a bus /
 *                             the DMX frame with the levels swapped (to test the polarity
 *                             handling), or its own waveform again
 *   :MEMory BOTH              :MEMory? sends both channels of the capture, CH1 CH2 CH1 CH2 ..., until
 *                             :MEMory CH1|CH2|DIFF; the decoder's source is left alone
 *   :MEMory?                  u32 n + n signed 8-bit samples of the decode channel, or with BOTH
 *                             u32 2n + n pairs (USB only; n = 0 while running or hunting). The
 *                             length is a packet of its own. A host that leaves a packet untaken
 *                             for 100 ms, or needs more than 2 s in all, gets no more of it
 *   :MEMory? W <start> <count>  experimental: u32 2 * count + count pairs CH1 CH2 from the FPGA's
 *                             capture memory, from sample <start> on, counted from the first
 *                             sample of the normal record (-32768..32767, negative = before it),
 *                             <count> = 1..32768. The window is not limited to the record. Same
 *                             conditions and sender as :MEMory? (the whole transfer may take
 *                             bytes / 8 ms, at least 2 s, at most 4 s); anything else after W
 *                             answers with the length 0. Nothing is kept
 *   :SNAP?                    u32 153600 + 320x240 RGB565 little-endian, the composed screen
 *   :SERial                   disabled (was: overwrite the model string and write flash)        */

#define RBUF 64
#define REP_LINE_SOFT 200          /* a packet's line is broken before the first blank from this column on, */
#define REP_LINE_MAX  240          /* at this column at the latest; the line after a break starts with '+' */
#define REP_PACKETS   4000u        /* characters of packet lines that one report sends at most */
#define REP_DEAD_MS   80u          /* a packet the stock send needed this long for was not taken (it gives up after about 92 ms) */

struct reply {                                    /* a reply being written (on the handler's stack) */
    char     buf[RBUF];                           /* the packet being filled */
    uint16_t left;                                /* characters of packet lines that may still go out */
    uint8_t  col;                                 /* characters in the packet line being written */
    uint8_t  cut;                                 /* a character found nothing left */
    uint8_t  dead;                                /* the host does not read: nothing more is sent */
};
static struct reply *rep;
/* rlen is set by reply_begin before every reply and read only while a command's reply is written: what RAM2 may hold
 * (tools/targets/a05.py). A --trace build (FW_TRACE, tools/build_patch.py) puts it there where the state block S fills
 * RAM: that frees its byte and the 3 bytes of padding behind it for the tracer's word (fw/trace.c trace_magic; RAM is
 * 536 of 536 bytes on a05, and RAM2 has room for 1 byte in the padding before meter.c's block). The normal build keeps
 * it where it was. */
#if defined FW_TRACE && !defined FW_STATE_RAM2
static RAM2 uint8_t rlen;
#else
static uint8_t rlen;
#endif

static void reply_begin(struct reply *r)
{
    rep = r;
    rlen = 0;
    r->left = REP_PACKETS;
    r->col = r->cut = r->dead = 0;
}

static void reply_flush(void)
{
    if (rlen && !rep->dead) {
        uint32_t t0 = FW_MS;
        rep->buf[rlen] = 0;
        fw_scpi_reply(rep->buf, rlen);
        if (FW_SCPI_SRC_USB && FW_MS - t0 >= REP_DEAD_MS)
            rep->dead = 1;
    }
    rlen = 0;
}

static void reply_putc(int c)
{
    rep->buf[rlen++] = (char)c;
    if (rlen == RBUF - 1)
        reply_flush();
}

static void reply_counted(int c)                  /* a character of the packet lines, while there are any left */
{
    if (!rep->left) {
        rep->cut = 1;
        return;
    }
    rep->left--;
    rep->col = c == '\n' ? 0 : (uint8_t)(rep->col + 1);
    reply_putc(c);
}

/* A character of a packet's line (pkt_emit). The line is sent in pieces of at most REP_LINE_MAX
 * characters; a piece that continues the one before starts with '+'. */
static void reply_wrapped(int c)
{
    if (c != '\n' && (rep->col >= REP_LINE_MAX || (rep->col >= REP_LINE_SOFT && c == ' '))) {
        reply_counted('\n');
        reply_counted('+');
    }
    reply_counted(c);
}

static void reply_str(const char *s)
{
    while (*s)
        reply_putc(*s++);
}

/* The factory block's internal model name, what `:MODel?` answers ("HDS2202S_LS", "HDS2102SE_LS", "HDS242S_1" ...):
 * printable characters only, at most 19 and up to the first NUL; '?' for anything else and for an empty name. */
static char *put_model(char *p)
{
    const char *m = FW_MODEL;
    unsigned i = 0;
    for (; i < 19 && m[i]; i++)
        *p++ = m[i] > ' ' && m[i] < 0x7F ? m[i] : '?';
    if (!i)
        *p++ = '?';
    return p;
}

/* Not inlined: its buffers must not sit in scpi_decode's frame under the capture readout. */
static __attribute__((noinline)) void decode_report(void)
{
    static const char *const st[] = {"none", "ok", "hunting", "no-levels", "no-baud", "no-packet", "lost", "no-area"};
    struct reply r;
    char t[PKT_LINE];
    unsigned np, k;
    result_check();
    np = S.status == ST_OK ? pkt_count(&S.dec) : 0;
    reply_begin(&r);
    pkt_proto(S.proto < P_COUNT ? S.proto : P_DMX);
    reply_str("# proto=");
    reply_str(mode_name(S.proto));
    reply_str(" status=");
    reply_str(st[S.status <= ST_LAST ? S.status : 0]);
    reply_str(" spb=");
    *put_spb(t) = 0;
    reply_str(t);
    reply_str(" events=");
    *put_uint(t, ev_count(&S.dec)) = 0;
    reply_str(t);
    reply_str(" lost=");
    *put_uint(t, ev_lost(&S.dec)) = 0;
    reply_str(t);
    reply_str(" weak=");
    *put_uint(t, weak_count()) = 0;
    reply_str(t);
    reply_str(S.dec.use_ll ? " list=long packets=" : " list=short packets=");
    *put_uint(t, np) = 0;
    reply_str(t);
    reply_str(S.hunt ? " hunt=on tries=" : " hunt=off tries=");
    *put_uint(t, S.tries) = 0;
    reply_str(t);
    reply_str(" logged=");
    *put_uint(t, S.logged) = 0;
    reply_str(t);
    reply_str(" rate=");
    *put_uint(t, sample_rate()) = 0;
    reply_str(t);
    reply_str(" up=");
    *put_uint(t, FW_MS) = 0;
    reply_str(t);
    reply_str(" src=");
    reply_str(src_name(S.ch));
    reply_str(S.dec.invert ? " pol=inv warn=" : " pol=norm warn=");
    *put_uint(t, S.warn) = 0;
    reply_str(t);
    reply_str(" theme=");
    *put_uint(t, theme()) = 0;
    reply_str(t);
    /* step 24: " model=<the factory block's internal model>", what `:MODel?` answers ("HDS2202S_LS", "HDS2102SE_LS",
     * "HDS242S_1" ...): the PC can tell the models apart from the report alone. Printable characters only, at most 19
     * and up to the first NUL; '?' for anything else and for an empty name. */
    *put_model(put_str(t, " model=")) = 0;
    reply_str(t);
    /* `:DECode X 6 / 7`, ms: " sf=<last>/<largest> sp=<last>/<largest>"; strip mode (strips.h):
     * " st=<1 = strips draw>/<generation>/<frames sent>/<ms of the last frame>/<display passes>" */
    for (unsigned i = 0; i < 9; i++) {
        reply_str(i == 0 ? " sf=" : i == 2 ? " sp=" : i == 4 ? " st=" : "/");
        *put_uint(t, strip_figure(S.strip_t, i)) = 0;
        reply_str(t);
    }
    /* the bench instrument of step 20: " fp=<0x3C trigger status>/<0x3E acquisition stopped>/<0x3F samples
     * so far in roll>/<0x49 ready flag>", read now (the stock firmware reads each of them in its main loop) */
    for (unsigned i = 0; i < 6; i++) {            /* ... and behind them the roll threshold and the time base index (step 21) */
        static const uint8_t reg[4] = {0x3C, 0x3E, 0x3F, 0x49};
        reply_str(i ? "/" : " fp=");
        *put_uint(t, i < 4 ? (uint16_t)fw_fpga_read(reg[i]) : i == 4 ? FW_ROLL_TB : FW_TB_IDX) = 0;
        reply_str(t);
    }
    reply_str(" glitch=");
    *put_uint(t, S.dec.glitch) = 0;
    reply_str(t);
    reply_str(" build=" STR(BUILD_ID) "\n");
    for (k = 0; k < np && !r.cut; k++) {          /* the packets, while the report has room */
        put_trig(reply_wrapped, k);
        pkt_emit(&S.dec, k, reply_wrapped);
        reply_wrapped('\n');
    }
    if (r.cut) {                                  /* packet k (counted from 1) is not whole, the rest is missing */
        if (r.col)
            reply_putc('\n');
        reply_str("# cut at packet ");
        *put_uint(t, k) = 0;
        reply_str(t);
        reply_str(" of ");
        *put_uint(t, np) = 0;
        reply_str(t);
        reply_putc('\n');
    }
    if (S.proto >= P_COUNT && S.status == ST_OK)
        for (unsigned l = 0; l < ANA_LINES; l++)
            if (ana_line(ANA, S.proto, S.aopt, S.ch, l, t)) {
                reply_str(t);
                reply_putc('\n');
            }
    reply_str("# end\n");                         /* the host can stop reading here */
    reply_flush();
}

/* `:DECode? M`: the multimeter in one line (the words: meter.c meter_reply), then how the log is
 * doing. Not inlined, as decode_report. */
static __attribute__((noinline)) void meter_report(void)
{
    struct reply r;
    char t[32];
    reply_begin(&r);
    reply_str("# dmm");
    for (unsigned k = 0; meter_reply(k, t); k++) {
        reply_putc(' ');
        reply_str(t);
    }
#ifndef FW_TARGET_C06                             /* (c06: no log in multimeter mode: log_dmm) */
    if (FW_MODE == MODE_DMM) {
        reply_str(!S.logging ? " log=off rows=" : S.log_err ? " log=err rows=" : " log=on rows=");
        *put_uint(t, S.logged) = 0;
        reply_str(t);
    }
#endif
    reply_str("\n# end\n");
    reply_flush();
}

/* `:DECode? L`: the packet log for the PC. First line "# log packets=<logged since the log was
 * cleared> bad=<of them> kept=<in the ring> sent=<lines that follow>", then one line per entry,
 * oldest first: "<number> <seconds.milliseconds> <result> <packet>", result = ok | framing:<n> |
 * checksum | cut | unsure:<n>, packet = the text of the list's row ("DMX 512 slots, start 00"), then
 * "# end". The entry lines are at most PLOG_REPLY characters in all (no line is longer than 80):
 * when the ring holds more, the newest that fit are sent. The whole reply is under 4400 characters. */
#define PLOG_REPLY 4000u
static __attribute__((noinline)) void plog_report(void)
{
    struct reply r;
    char t[12];
    unsigned first = L.count, used = 0, len;
    reply_begin(&r);
    while (first) {                               /* from the newest back: as many as fit */
        plog_row(first - 1, t, ':');
        for (len = 1; L.text[len - 1]; len++)
            ;
        if (used + len > PLOG_REPLY)
            break;
        used += len;
        first--;
    }
    reply_str("# log packets=");
    *put_uint(t, L.total) = 0;
    reply_str(t);
    reply_str(" bad=");
    *put_uint(t, L.bad) = 0;
    reply_str(t);
    reply_str(" kept=");
    *put_uint(t, L.count) = 0;
    reply_str(t);
    reply_str(" sent=");
    *put_uint(t, L.count - first) = 0;
    reply_str(t);
    reply_putc('\n');
    for (; first < L.count; first++) {
        plog_row(first, t, ':');
        reply_str(L.text);
        reply_putc('\n');
    }
    reply_str("# end\n");
    reply_flush();
}

static const char *word2(const char *arg)       /* the argument's second word */
{
    while (*arg && *arg != ' ')
        arg++;
    while (*arg == ' ')
        arg++;
    return arg;
}

/* `:DECode UPDATE [s]`: seconds between arming the update and the restart */
static unsigned update_delay(const char *arg)
{
    const char *w = word2(arg);
    unsigned s = 0;
    if (*w < '0' || *w > '9')
        return UPDATE_DELAY_S;
    while (*w >= '0' && *w <= '9' && s < 1000)
        s = s * 10 + (unsigned)(*w++ - '0');
    return s < 10 ? 10 : s > 240 ? 240 : s;
}

/* The two commands that restart the scope need their first three letters (lower case in w):
 * `:DECode UART`, meant as PROTO UART, must not arm an update. */
static int word3(const char *arg, const char *w)
{
    for (int i = 0; i < 3; i++)
        if ((arg[i] | 0x20) != w[i])
            return 0;
    return 1;
}

/* A decimal number of one to `digits` digits at *w; -1 if there is none. *w is left behind it. */
static int arg_num(const char **w, int digits)
{
    const char *p = *w;
    int v = 0;
    while (*p >= '0' && *p <= '9' && p - *w < digits)
        v = v * 10 + (*p++ - '0');
    if (p == *w)
        return -1;
    *w = p;
    return v;
}

/* `:DECode KEY <n>`: one press and release of key n. The key goes to the key task the way
 * `:PRACTISE:KEYSET` hands it over (FW_KEY_REMOTE, taken on the next main-loop pass in place of
 * the scan). A KEYSET arrow turns into a held key, because the stock arrow handlers start their
 * hold pacing and only the scan's release ends it. So for an arrow:
 * - the pacing is cleared first, as the scan does on a release: the arrow is a new press, one step,
 *   in the stock handlers and in arrow_step, also straight after another remote arrow;
 * - the scan's latch gets the arrow's code if it is empty: on its next pass with no key down the
 *   scan then finds an arrow latched and does the release itself (0x0803A72E), in every mode.
 *   A latch that is not empty is left alone. If it holds an arrow (the last key was one), the scan
 *   releases just the same. If it holds another key, that key is down on the panel right now and
 *   keeps its own release; only then no release follows, and the pacing stays set until a real
 *   arrow is released or the next `:DECode KEY` arrow clears it.
 * System (9) is refused: its menu holds the factory reset, and its long press arms an update.
 * 106, 107 and 117 are CH, Hori and Trigger held down (step 68): the key opens its list. */
static void remote_deliver(int n)
{
    if (n > 100) {
        n -= 100;
        sm_hold_next(n);
    }
    if (n >= KEY_UP && n <= KEY_RIGHT) {
        FW_KEY_HOLD_MS = 0;
        FW_KEY_SLOT = 100;
        FW_KEY_FIRST = 0;
        if (!FW_KEY_LATCH)
            FW_KEY_LATCH = (uint8_t)n;
#ifdef FW_KEY_REMOTE_STEPS
        /* This stock image's arrow pacing routine answers a remote arrow with the step count of `:PRACTISE:KEYSET n,m`
         * (a byte, 0 after a start: the stock arrow handlers would make no step at all): one press, one step. */
        FW_KEY_REMOTE_STEPS = 1;
#endif
    }
#ifdef FW_KEY_REMOTE_LATE
    kr_seen = 0;                                  /* (a new key: the key task has not had it yet) */
#endif
    FW_KEY_REMOTE = (uint8_t)n;
    meter_key(n);                                 /* (multimeter mode with the meter screen: the arrows, Back and Save are its keys) */
}

/* While strips draw, a key that finds the key task's one slot taken waits its turn (strips.c): two
 * commands inside one long pass no longer cost a key. decode_task hands the waiting ones over. */
static void remote_key(const char *w)
{
    int n = arg_num(&w, 3);
    if (*w || n < 1 || n == 9 || (n > 18 && n != 106 && n != 107 && n != 117))
        return;
    if (!strip_key(n))
        remote_deliver(n);
}

/* `:DECode COLour <n> <hhhh>`: framebuffer colour index n = 3..15 shows the RGB565 value of FPGA
 * register 0xC0 + n - 3 (the stock palette loader FUN_0802FD38 writes 0xC0..0xCD the same way).
 * n = 16 is its last register, 0xCD, which is no framebuffer index (the grid, by its colour?). */
static void set_colour(const char *w)
{
    int n = arg_num(&w, 3);
    unsigned v = 0;
    if (n < 3 || n > 16 || *w != ' ')
        return;
    while (*w == ' ')
        w++;
    for (int i = 0; i < 4; i++) {                 /* exactly four hex digits, then the end */
        unsigned c = (uint8_t)w[i], d = c - '0';
        if (d > 9) {
            d = (c | 0x20) - 'a' + 10;
            if (d < 10 || d > 15)
                return;
        }
        v = v << 4 | d;
    }
    if (w[4])
        return;
    fw_fpga_write(0xC0 + n - 3, (int)v);
}

/* ---- own themes: the files 1:/THEME1.TXT .. THEME8.TXT (theme.c; analysis/theme_design.md) ----------
 * In RAM2, new at every start (zeroed by the start-up: the files are read again after it): the slots
 * read this session (a bit each), the slots to write and to empty (`:DECode THEme SAVE / DEL`), and the
 * text of one file. One file action per main-loop pass, from decode_task and never from a key or SCPI
 * handler, and only while the scope is the command device: as a USB drive the PC has the drive, and
 * afterwards the files are read again. The log shares the firmware's one FIL: closed first (it opens
 * again with its next row). */
static RAM2 uint8_t theme_loaded, theme_save, theme_del;
static RAM2 char theme_text[512];

static void theme_path(char *p, unsigned s)       /* "1:/THEMEn.TXT", n = s + 1 */
{
    static const char base[] = "1:/THEME1.TXT";
    for (unsigned i = 0; i < sizeof base; i++)
        p[i] = base[i];
    p[8] = (char)('1' + s);
}

static __attribute__((noinline)) unsigned theme_read(unsigned s)   /* the file's text into theme_text: its length, 0 = none */
{
    char path[16];
    unsigned n = 0;
    theme_path(path, s);
    memset(theme_text, 0, sizeof theme_text);
    if (fw_file_read(path, theme_text, sizeof theme_text - 1))
        return 0;
    while (n < sizeof theme_text - 1 && theme_text[n])
        n++;
    return n;
}

static __attribute__((noinline)) void theme_file_write(unsigned s, unsigned len)   /* the file anew: len bytes of theme_text */
{
    char path[16];
    unsigned bw;
    theme_path(path, s);
    if (fw_f_open(FW_FIL, path, FA_CREATE_ALWAYS | FA_WRITE))
        return;
    if (len)
        fw_f_write(FW_FIL, theme_text, len, &bw);
    fw_f_close(FW_FIL);
}

static unsigned low_bit(unsigned m)              /* the lowest of bits 0..7 that is set (7 if none) */
{
    unsigned s = 0;
    while (s < 7 && !(m >> s & 1u))
        s++;
    return s;
}

static int theme_tick(void)                       /* 1 if it read or wrote a file on this pass */
{
    unsigned s, n;
    if (FW_USB_HID != 1) {                        /* the PC has the drive: everything is read again afterwards */
        theme_loaded = 0;
        return 0;
    }
    if (theme_del || theme_save) {                /* a slot to empty (an empty file), else one to write */
        int del = theme_del != 0;
        s = low_bit(del ? theme_del : theme_save);
        if (del)
            theme_del &= (uint8_t)~(1u << s);
        else
            theme_save &= (uint8_t)~(1u << s);
        n = del || !theme_slot[s].used ? 0 : theme_json(&theme_slot[s], theme_text, sizeof theme_text);
        if (!del && !n)
            return 0;
        log_close();
        theme_file_write(s, n);
        return 1;
    }
    if (theme_loaded == 0xFF)
        return 0;
    s = low_bit(~theme_loaded & 0xFFu);
    theme_loaded |= (uint8_t)(1u << s);
    log_close();
    n = theme_read(s);
    if (n && theme_parse(theme_text, n, &theme_slot[s]))  /* (a file that is no theme leaves the slot untouched: emptied here) */
        theme_slot_named(s);
    else
        theme_slot[s].used = 0;
    return 1;
}

/* ---- the sensors' settings: the file 1:/METER.TXT (fw/sensor.c; analysis/meter_sensors_design.md) ------------
 * The same rules as the theme files, and the same text buffer: from the main loop, one action a pass (only when
 * the themes had none), only while the scope is the command device, the log closed first. A change waiting to be
 * written (sen_dirty: on the scope SEN_WRITE_MS after its last change, by a command on the next pass) goes first;
 * then, once after the start and after each time the scope was a USB drive, the file is read. No file: the
 * defaults (and the old Thermocouple K switch becomes the sensor, meter.c). */
#ifdef FW_TARGET_C06
static void sen_file_tick(void)                   /* c06: no sensors (sensor.c, the end of meter.c): the file is not read or written */
{
}
#else
static __attribute__((noinline)) void sen_file_tick(void)
{
    static const char path[] = "1:/METER.TXT";
    struct sen_set s;
    unsigned n = 0, bw;
    if (FW_USB_HID != 1) {
        sen_loaded = 0;
        return;
    }
    sen_ready();
    if (sen_dirty && (sen_dirty == 2 || FW_MS - sen_dirty_ms >= SEN_WRITE_MS)) {
        n = sen_text(&sen, theme_text, sizeof theme_text);
        sen_dirty = 0;
        sen_loaded = 1;
        log_close();
        if (fw_f_open(FW_FIL, path, FA_CREATE_ALWAYS | FA_WRITE))
            return;
        fw_f_write(FW_FIL, theme_text, n, &bw);
        fw_f_close(FW_FIL);
        sen_file = 1;
        return;
    }
    if (sen_loaded)
        return;
    sen_loaded = 1;
    log_close();
    memset(theme_text, 0, sizeof theme_text);
    if (!fw_file_read(path, theme_text, sizeof theme_text - 1))
        while (n < sizeof theme_text - 1 && theme_text[n])
            n++;
    if (n) {
        sen_file = (uint8_t)(sen_parse(theme_text, n, &s) ? 1 : 2);
    } else {                                      /* (none, or an empty one: the defaults) */
        sen_file = 0;
        sen_defaults(&s);
    }
    sen_set(&s, 0);                               /* (a new quantity: the meter's numbers start again) */
    if (!n)
        meter_sensor_migrate();
}
#endif

static int hex_digit(int c)                       /* 0..15, or -1 */
{
    return c >= '0' && c <= '9' ? c - '0' : (c | 0x20) >= 'a' && (c | 0x20) <= 'f' ? (c | 0x20) - 'a' + 10 : -1;
}

/* `:DECode THEme ...`, w = what follows THEme:
 *   <n>                      choose theme n = 0..15 (8..15: own slots 1..8)
 *   PUT <s> <e> <hhhh...>    own slot s = 1..8: colours from palette entry e = 3..15 on, 1 to 4 of four hex
 *                            digits with no blank between them, all inside e..15 (a command is at most 35
 *                            characters); an empty slot starts as the stock colours, "Own s"
 *   NAME <s> <text>          its name: the rest of the line, 15 characters kept, outside ASCII '?'
 *   SAVE <s> / DEL <s>       write the slot to 1:/THEMEs.TXT / empty it (an empty file): from the main loop
 * Anything malformed changes nothing. PUT and NAME mark the slot read, so that a file read still to
 * come does not undo them. */
static void theme_command(const char *w)
{
    int c = w[0] | 0x20, n;
    unsigned s, e, k = 0;
    uint16_t v[4];
    if (c >= '0' && c <= '9') {
        n = arg_num(&w, 2);
        if (n >= 0 && n < THEME_COUNT && !*w)
            set_theme((unsigned)n);
        return;
    }
    if (c != 'p' && c != 'n' && c != 's' && c != 'd')
        return;
    w = word2(w);
    n = arg_num(&w, 1);
    if (n < 1 || n > THEME_OWN)
        return;
    s = (unsigned)n - 1u;
    if (c == 's' || c == 'd') {
        if (*w)
            return;
        if (c == 'd') {
            theme_slot[s].used = 0;
            theme_save &= (uint8_t)~(1u << s);
            theme_del |= (uint8_t)(1u << s);
        } else if (theme_slot[s].used) {
            theme_save |= (uint8_t)(1u << s);
        }
        return;
    }
    if (*w != ' ')
        return;
    while (*w == ' ')
        w++;
    if (c == 'n') {
        char name[16];
        for (; w[k] && k < sizeof name - 1; k++)
            name[k] = w[k] >= 0x20 && w[k] <= 0x7E ? w[k] : '?';
        if (!k)
            return;
        if (!theme_slot[s].used)
            theme_slot_new(s);
        for (unsigned i = 0; i < sizeof name; i++)
            theme_slot[s].name[i] = i < k ? name[i] : 0;
    } else {                                      /* PUT */
        n = arg_num(&w, 2);
        if (n < 3 || n > 15 || *w != ' ')
            return;
        e = (unsigned)n;
        while (*w == ' ')
            w++;
        for (; w[0] && k < 4; k++, w += 4) {
            int d0 = hex_digit(w[0]), d1 = d0 < 0 ? -1 : hex_digit(w[1]), d2 = d1 < 0 ? -1 : hex_digit(w[2]), d3 = d2 < 0 ? -1 : hex_digit(w[3]);
            if (d3 < 0)
                return;
            v[k] = (uint16_t)(d0 << 12 | d1 << 8 | d2 << 4 | d3);
        }
        if (!k || *w || e + k - 1u > 15u)
            return;
        if (!theme_slot[s].used)
            theme_slot_new(s);
        for (unsigned i = 0; i < k; i++)
            theme_slot[s].c[e - 3u + i] = v[i];
    }
    theme_loaded |= (uint8_t)(1u << s);
}

/* `:DECode? T`: "# themes cur=<0..15>", then for each own slot "# own <s> used=0", or
 * "# own <s> used=1 c=<13 x hhhh, comma-separated> name=<name>" (the name last: it may hold blanks),
 * then "# end". */
static __attribute__((noinline)) void theme_report(void)
{
    static const char digits[] = "0123456789ABCDEF";
    struct reply r;
    char t[12];
    reply_begin(&r);
    reply_str("# themes cur=");
    *put_uint(t, theme_cur()) = 0;
    reply_str(t);
    for (unsigned s = 0; s < THEME_OWN; s++) {
        reply_str("\n# own ");
        *put_uint(t, s + 1u) = 0;
        reply_str(t);
        if (!theme_slot[s].used) {
            reply_str(" used=0");
            continue;
        }
        reply_str(" used=1 c=");
        for (unsigned k = 0; k < 13; k++) {
            unsigned v = theme_slot[s].c[k];
            for (int i = 0; i < 4; i++)
                t[i] = digits[v >> (12 - 4 * i) & 15u];
            t[4] = k < 12 ? ',' : 0;
            t[5] = 0;
            reply_str(t);
        }
        reply_str(" name=");
        for (unsigned i = 0; i < sizeof theme_slot[s].name - 1 && theme_slot[s].name[i]; i++)
            reply_putc(theme_slot[s].name[i]);
    }
    reply_str("\n# end\n");
    reply_flush();
}

/* `:DECode? S`: "# sensor kind=<off|tc|clamp> type=<K|J|T|E|N> cj=<0..50> tunit=<C|F|K> mva=<mV per A, 3 decimals>
 * fits=<1 if the multimeter is in the function the sensor needs> val=<the sensor's value as the screen shows it,
 * OL, or - > vunit=<C F K A mA, or - > file=<none|ok|bad|pending>", then "# end". */
#ifndef FW_TARGET_C06                             /* (c06: no sensors; `:DECode? S` is the report there: the end of meter.c) */
static __attribute__((noinline)) void sensor_report(void)
{
    static const char *const file[3] = {"none", "ok", "bad"};
    struct reply r;
    char *t = theme_text;                         /* (scratch: the files use it only within one call; the words are ~170 bytes) */
    reply_begin(&r);
    reply_str("# sensor ");
    sen_words(t);
    reply_str(t);
    meter_sensor_words(t);
    reply_str(t);
    reply_str(" file=");
    reply_str(sen_dirty ? "pending" : file[sen_file < 3 ? sen_file : 0]);
    reply_str("\n# end\n");
    reply_flush();
}
#endif

/* `:DECode? C` (step 47): what this build has, so that a client asks for a feature by name instead of comparing build
 * numbers. "# caps build=<N> model=<as in the report> modes=<the Mode row's choices> fft=<the FFT windows>
 * queries=<the letters :DECode? answers> has=<features>", then "# end". The features: strips (Screen memory), lane,
 * plog (the packet log), themes (16, own slots), sensors (METER.TXT, :DEC? S), scope (the meter's line on the scope
 * screen), meter (:DEC? M), hv (the high-voltage warning), keypad, guard (the stand-ins in the command table), glitch,
 * dmxtimes (len= b2b=), lowrate (DMX at 1 and 2 samples a bit), rows (:DEC? R), flash (:MEMory? F, step 49). A build before
 * this one answers C
 * with the report: no "# caps" line. */
/* (2026-12-13) "plot": the FFT and Bode screens; "bode": Mode = Bode (`:DECode PROTO BODE`), which is NOT in `modes=`:
 * a program that offers every mode of that list with a Run beside it would start a sweep, and the sweep switches the
 * generator's output on (over USB at once, without the screen's notice). */
#ifdef FW_TARGET_C06                              /* (c06: no meter, sensors, alarm or pad of ours, and no S query: the end of meter.c) */
#define CAPS_HAS "strips,lane,plog,themes,guard,glitch,dmxtimes,lowrate,rows,flash,plot,bode,files"
#define CAPS_QUERIES "C,L,M,R,T"
#else
#define CAPS_HAS "strips,lane,plog,themes,sensors,scope,meter,hv,keypad,guard,glitch,dmxtimes,lowrate,rows,flash,plot,bode,files"
#define CAPS_QUERIES "C,L,M,R,S,T"
#endif
static __attribute__((noinline)) void caps_report(void)
{
    struct reply r;
    char t[24];
    reply_begin(&r);
    reply_str("# caps build=" STR(BUILD_ID) " model=");
    *put_model(t) = 0;
    reply_str(t);
    for (int m = 0; m < M_BODE; m++) {            /* (without Bode: CAPS_HAS, above) */
        reply_str(m ? "," : " modes=");
        reply_str(mode_name(m));
    }
    for (int o = 0; o < ana_opts(M_FFT); o++) {
        reply_str(o ? "," : " fft=");
        reply_str(ana_opt(M_FFT, o));
    }
    reply_str(" queries=" CAPS_QUERIES " has=" CAPS_HAS "\n# end\n");
    reply_flush();
}

/* `:DECode? R <list>` (step 47): the rows of a list menu as the scope shows them. "# rows list=<name> n=<rows>
 * [ch=<1|2>] title=<its title>" (the title last: it may hold blanks), then a line per row "<row>|<label>|<value>",
 * with "|grey" behind it where the row does not apply now, then "# end". Channel and Items are the lists of the
 * selected channel (ch=): reading the other one would mean switching the selection. A value that is a switch is
 * "on" / "off"; the degree ring is "deg". The service list is not offered. Without a list, or with one not offered:
 * "# lists <the names>", "# end". Reading changes nothing: it calls what drawing the list calls. */
static const char *const LIST_NAME[12] = {"TRIGGER", "CH", "HORIZONTAL", "MEASURE", "ITEMS", "MULTIMETER", "SAVE",
                                          "REFERENCES", "SYSTEM", "ABOUT", "DECODE", "METER"};

static void reply_cell(const char *s)             /* a label or value: '|' and control characters would break the line */
{
    for (; *s; s++) {
        if (*s == 1)
            reply_str("deg");
        else
            reply_putc(*s == '|' ? '/' : (unsigned char)*s < 0x20 ? '?' : *s);
    }
}

static __attribute__((noinline)) void rows_report(const char *a)
{
    struct reply r;
    char v[MENU_VALUE_MAX], t[12];
    const menu_def_t *d;
    unsigned k = 0, len;
    while (*a == ' ')
        a++;
    for (len = 0; a[len] > ' '; len++)
        ;
    for (; len >= 2 && k < 12; k++) {             /* the first three letters count ("CH": two) */
        unsigned i = 0;
        while (i < 3 && LIST_NAME[k][i] && (a[i] | 0x20) == (LIST_NAME[k][i] | 0x20))
            i++;
        if (i == 3 || !LIST_NAME[k][i])
            break;
    }
    reply_begin(&r);
    if (len < 2 || k >= 12) {
        reply_str("# lists");
        for (k = 0; k < 12; k++) {
            reply_putc(' ');
            reply_str(LIST_NAME[k]);
        }
        reply_str("\n# end\n");
        reply_flush();
        return;
    }
    d = k == 10 ? &DECODE_MENU : k == 11 ? meter_menu() : sm_def(k + SM_TRIGGER);
    reply_str("# rows list=");
    reply_str(LIST_NAME[k]);
    reply_str(" n=");
    *put_uint(t, d->nrows) = 0;
    reply_str(t);
    if (k + SM_TRIGGER == SM_CHANNEL || k + SM_TRIGGER == SM_ITEMS)
        reply_str((k + SM_TRIGGER == SM_CHANNEL ? FW_SEL_CH : FW_MEAS_SRC) & 1 ? " ch=2" : " ch=1");
    reply_str(" title=");
    reply_cell(d->title);
    for (unsigned row = 0; row < d->nrows; row++) {
        int kv;
        v[0] = 0;
        kv = d->value(row, v);
        reply_putc('\n');
        *put_uint(t, row) = 0;
        reply_str(t);
        reply_putc('|');
        reply_cell(d->label(row));
        reply_putc('|');
        reply_cell((kv & MV_KIND) == MV_ON ? "on" : (kv & MV_KIND) == MV_OFF ? "off" : v);
        if (kv & MV_GREY)
            reply_str("|grey");
    }
    reply_str("\n# end\n");
    reply_flush();
}

int scpi_decode(const char *arg)
{
    if (!ensure_init()) {                         /* safe mode: say so; only UPDATE and REBOOT are accepted */
        static const char msg[] = "# safe mode: patch off until power-off build=" STR(BUILD_ID) "\n# end\n";
        if (FW_SCPI_QUERY == 1) {
            fw_scpi_reply(msg, sizeof msg - 1);
        } else if (word3(arg, "upd") && S.magic == MAGIC_SAFE) {
            S.tries = (uint16_t)update_delay(arg);    /* S is not set up: these two fields are free */
            S.magic = MAGIC_SAFE_UPDATE;
        } else if (word3(arg, "reb")) {
            S.log_sync = FW_MS;
            S.magic = MAGIC_SAFE_REBOOT;
        }
        return 0;
    }
    if (FW_SCPI_QUERY == 1) {                     /* (a query's text is in FW_SCPI_ARG; `arg` is not set for a query) */
        if ((FW_SCPI_ARG[0] | 0x20) == 'm')
            meter_report();
        else if ((FW_SCPI_ARG[0] | 0x20) == 'l')
            plog_report();
        else if ((FW_SCPI_ARG[0] | 0x20) == 't')
            theme_report();
#ifndef FW_TARGET_C06
        else if ((FW_SCPI_ARG[0] | 0x20) == 's')
            sensor_report();
#endif
        else if ((FW_SCPI_ARG[0] | 0x20) == 'c')
            caps_report();
        else if ((FW_SCPI_ARG[0] | 0x20) == 'r')
            rows_report(FW_SCPI_ARG + 1);
        else
            decode_report();
        return 0;
    }
    switch (arg[0] | 0x20) {
    case 'r':                                     /* RUN: decode the stopped capture */
        if (word3(arg, "reb")) {                  /* REBOOT: from the main loop, on its next pass */
            hunt_stop();
            S.logging = 0;
            S.log_sync = FW_MS;
            S.hunt = HUNT_REBOOT;
            break;
        }
        if (S.proto == M_BODE) {                  /* (Bode: RUN is the sweep, started from decode_task) */
            if (!S.hunt && FW_MODE == 0)
                bode_f[1] |= BODE_GO;
        } else if (fw_is_stopped() && !S.hunt && FW_MODE == 0) {
            run_decode();
            plog_run();
            emit_uart();
        }
        break;
    case 'h':                                     /* HUNT (logs too with Log On) */
        if (!S.hunt && FW_MODE == 0) {
            if (S.proto == M_BODE)
                bode_f[1] |= BODE_GO;             /* (a Bode sweep starts from decode_task) */
            else
                hunt_start();
        }
        break;
    case 'g': {                                   /* GRId <0..3>, else GEN DMX | RDM | INV | OFF */
        const char *w = word2(arg);
        int c = w[0] | 0x20;
        if (word3(arg, "gri")) {
            int n = arg_num(&w, 1);
            if (n >= 0 && n < GRID_COUNT && !*w)
                theme_grid_set((unsigned)n);
            break;
        }
        if (!fw_has_generator())                  /* step 24: a model without one (HDS2202, HDS2102, HDS242 ...) is left alone */
            break;
        if (word3(w, "cle")) {                    /* (step 53) CLEAR, L <code> <count>, PLAY <ns>: a waveform from the PC */
            gen_clear();
            gen_at = gen_code = 0;
        } else if (c == 'l' && w[1] == ' ') {
            int code, n;
            w += 2;
            code = arg_num(&w, 5);
            while (*w == ' ')
                w++;
            n = arg_num(&w, 4);
            if (code >= 0 && code <= 16383 && n >= 1 && !*w) {
                gen_at = (uint16_t)gen_run(gen_at, (unsigned)code, (unsigned)n);
                gen_code = (uint16_t)code;
            }
        } else if (word3(w, "pla")) {
            int ns;
            w = word2(w);
            ns = arg_num(&w, 7);
            if (ns >= 40 && ns <= 1000000 && !*w)
                gen_play(gen_at, gen_code, (uint32_t)ns);
        } else {
            gen_signal(c == 'd' ? GEN_DMX : c == 'r' ? GEN_RDM : c == 'i' ? GEN_INV : GEN_OFF);
        }
        break;
    }
    case 'o': {                                   /* OPT <n>; Bode: OPT <n> <start> <stop>, the frequencies' indexes (0 = 10 Hz .. 19 = 20 MHz) */
        const char *w = word2(arg);
        if (S.proto >= P_COUNT && *w >= '0' && *w <= '9') {
            const char *d = w;
            int v = arg_num(&d, 2);               /* (Bode: + 4 = Refine, + 8 = Input CH2: up to 15) */
            S.aopt = (uint8_t)(S.proto == M_BODE ? v & 15 : (*w - '0') % ana_opts(S.proto));
        }
        if (S.proto == M_BODE && !S.hunt)
            for (int k = 0; k < 2; k++) {
                w = word2(w);
                int v = arg_num(&w, 2);
                if (v >= 0 && v < BODE_FREQS)
                    bode_set_put(k, (unsigned)v);
            }
        break;
    }
    case 's':                                     /* SENsor ... (fw/sensor.c sen_command), else STOP */
        if (word3(arg, "sen")) {
#ifndef FW_TARGET_C06                             /* (c06: no sensors: taken, and nothing done) */
            sen_command(word2(arg));
#endif
            break;
        }
        stop_or_clear();
        break;
    case 'c':                                     /* COLour <n> <hhhh>, else CH1 / CH2 */
        if (word3(arg, "col")) {
            set_colour(word2(arg));
            break;
        }
        S.ch = arg[2] == '2';
        break;
    case 'k':                                     /* KEY <n> */
        if (word3(arg, "key"))
            remote_key(word2(arg));
        break;
    case 'x': {                                   /* X <n>: strip drawing (strips.c strip_command); 400 .. 411: the bench instrument of step 20 */
        const char *w = word2(arg);
        int n = arg_num(&w, 3);
        if (n >= 400 && n < 408 && !*w)
            stream_x = (uint8_t)((stream_x & 0xF0u) | (unsigned)(n - 400));    /* (the bench instrument at readout_open) */
        else if (n >= 600 && n < 616 && !*w)
            stream_x = (uint8_t)((stream_x & 7u) | (unsigned)(n - 600) << 4);  /* the probes (ui_probe) */
        else if ((n == 410 || n == 411) && !*w)
            fw_fpga_write(0x26, n - 410);         /* the FPGA's roll flag */
        else if (n >= 500 && n <= 512 && !*w) {   /* the time base from which the stock firmware rolls */
            if (!roll_tb0)
                roll_tb0 = FW_ROLL_TB;
            FW_ROLL_TB = (uint8_t)(roll_tb0 - (n - 500));
        }
        else if (n >= 0 && n < 10 && !*w)
            strip_command(n);
        break;
    }
    case 'd':                                     /* DIFF: CH1 - CH2 */
        S.ch = SRC_DIFF;
        break;
    case 't':                                     /* THEme <0..15> | PUT | NAME | SAVE | DEL (TEST, the colour swatches, was taken out) */
        if (word3(arg, "the"))
            theme_command(word2(arg));
        break;
    case 'u':                                     /* UPDATE [s] */
        if (!word3(arg, "upd") || S.hunt >= HUNT_UPDATE)   /* on its way already: the PC may be copying */
            break;
        if (S.hunt)
            hunt_stop();
        S.tries = (uint16_t)update_delay(arg);
        S.hunt = HUNT_UPDATE;
        break;
    case 'l': {                                   /* LOG ON / LOG OFF, LOG CLEAR (the packet log), LEARN */
        const char *e = arg;
        if ((arg[1] | 0x20) == 'o' && (word2(arg)[0] | 0x20) == 'c') {
            plog_clear();
            break;
        }
        if ((arg[1] | 0x20) == 'e') {
            if ((S.proto == M_MASK || S.proto == M_PULSE) && fw_is_stopped() && !S.hunt && FW_MODE == 0)
                learn_capture();
            break;
        }
        while (*e)
            e++;
        S.logging = e > arg && (e[-1] | 0x20) == 'n';
        log_toggled();
        break;
    }
    case 'p': {                                   /* PROTO <mode> (first 3 letters) */
        const char *w = word2(arg);
        for (int k = 0; k < M_END; k++) {
            const char *n = mode_name(k);
            int j = 0;
            while (j < 3 && n[j] && (w[j] | 0x20) == (n[j] | 0x20))
                j++;
            if (j == 3 || !n[j])
                set_mode(k);
        }
        break;
    }
    case 'b': {                                   /* BAUD <rate> | BAUD AUTO */
        const char *w = arg;
        uint32_t v = 0;
        while (*w && *w != ' ')
            w++;
        while (*w == ' ')
            w++;
        while (*w >= '0' && *w <= '9')
            v = v * 10 + (uint32_t)(*w++ - '0');
        S.baud = 0;
        for (unsigned k = 1; k < N_BAUDS; k++)
            if (BAUDS[k] == v)
                S.baud = (uint8_t)k;
        break;
    }
    case 'f': {                                   /* FILTER <..> / FORMAT <8N1|8N2|8E1|8O1|7E1|7O1>[I] */
        const char *w = arg;
        int format = (arg[1] | 0x20) == 'o';
        while (*w && *w != ' ')
            w++;
        while (*w == ' ')
            w++;
        if (format) {
            for (int k = 0; k < 6; k++)
                if (w[0] == FMTS[k][0] && (w[1] | 0x20) == (FMTS[k][1] | 0x20) && w[2] == FMTS[k][2])
                    S.fmt = (uint8_t)(k + ((w[3] | 0x20) == 'i' ? 6 : 0));
            break;
        }
        for (int f = 0; f < F_COUNT; f++) {
            const char *n = filter_name(f);
            if ((w[0] | 0x20) == (n[0] | 0x20) && (w[1] | 0x20) == (n[1] | 0x20) &&
                (w[2] | 0x20) == (n[2] | 0x20))
                S.filter = (uint8_t)f;
        }
        break;
    }
    }
    FW_KEY_REDRAW(0) = 1;
    FW_KEY_REDRAW(1) = 1;
    fw_redraw_wave();
    return 0;
}

/* ---- :MEMory? sender ----------------------------------------------------------------------
 * The stock send (fw_usb_send) hands one packet to the USB core and spins until the host has taken
 * it, so reading samples and sending never overlap, and the host, which finds no packet ready
 * after each one, asks again a microframe later (analysis/usb_speed.md). Here the two halves are
 * apart: usb_arm hands a packet over and returns (the core has copied it, see fw_api.h), the next
 * 64 samples are read from the FIFO while it is on the bus, and usb_taken then waits for the host
 * before the next arm. A packet is never armed while another is on its way.
 * Bounds: a packet the host has not taken after USB_WAIT_MS (the stock send waits about 92 ms)
 * ends the sending, as does a transfer that is not through after its total bound, USB_TOTAL_MS
 * or for the long window reads up to USB_TOTAL_MAX (the watchdog, 12.8 s at least, switches the
 * scope off). The rest of the record is then still read from the
 * FIFO, a few ms, but goes nowhere: the readout session ends exactly as after a full transfer. */
#define USB_WAIT_MS    500u                       /* (100 until step 66: a busy PC leaves gaps of 100 to 230 ms between two reads, and
                                                   * the picture ended there: issue 10. A host that has gone costs this once) */
#define USB_WAIT_SPINS 8000000u                   /* the same bound if the tick stood still: about 1 s */
#define USB_TOTAL_MS   2000u                      /* up to 16000 bytes; longer transfers bytes / 8 ms, */
#define USB_TOTAL_MAX  4000u                      /* at most this (65536 bytes take 0.17 s at 380 kB/s) */
#define SNAP_TOTAL_MS  10000u                     /* `:SNAP?`: 2.6 s on the scope (the 40 waits for the FPGA's read-back are 2 s of it), under the watchdog's 12.8 s */

struct usb_sink {
    uint8_t  b[64];
    uint8_t  k;                                   /* bytes in b */
    uint8_t  dead;                                /* the host stopped reading: nothing more is sent */
    uint16_t total_ms;                            /* the bound for the samples of this transfer */
    uint32_t t0;                                  /* FW_MS when the samples started */
};

static void usb_arm(const void *b, unsigned n)    /* n <= 64; returns at once */
{
    FW_USB_TX_BUSY = 2;
    fw_usb_ep_send(FW_USB_DEV, 0x81, b, n);
}

static int usb_taken(void)                        /* 1 = the host has the packet that was armed */
{
    uint32_t t0 = FW_MS;
    for (uint32_t spins = 0; FW_USB_TX_BUSY == 2; spins++)
        if (FW_MS - t0 >= USB_WAIT_MS || spins >= USB_WAIT_SPINS)
            return 0;
    return 1;
}

static void sink_send(struct usb_sink *u)         /* the buffer goes out once the packet before it has gone */
{
    if (!u->dead && FW_MS - u->t0 < u->total_ms && usb_taken())
        usb_arm(u->b, u->k);
    else
        u->dead = 1;
    u->k = 0;
}

static void feed_usb(void *c, int8_t s)
{
    struct usb_sink *u = c;
    u->b[u->k++] = (uint8_t)s;
    if (u->k == sizeof u->b)
        sink_send(u);
}

static void feed_usb2(struct usb_sink *u, int8_t a, int8_t b)
{
    u->b[u->k++] = (uint8_t)a;
    u->b[u->k++] = (uint8_t)b;
    if (u->k == sizeof u->b)
        sink_send(u);
}

static void send_len(uint32_t n)                  /* through the stock send (safe mode, :SNAP?) */
{
    uint8_t h[4] = {(uint8_t)n, (uint8_t)(n >> 8), (uint8_t)(n >> 16), (uint8_t)(n >> 24)};
    fw_usb_send(h, 4);
}

/* `:MEMory? W <start> <count>`: 1 = a window to read. <start> is a signed decimal sample index
 * relative to the record's first sample, <count> the number of pairs. The stock window routine
 * FUN_080424BC takes both as 32-bit values and does not clamp them: the start goes to FPGA 0x1C
 * (low half) and 0x1D (high half) as two's complement, the count to 0x20 / 0x21, the step 1 to
 * 0x1E / 0x1F, the phase 0 to 0x22 / 0x23, then 0x25 = 1 and, while stopped, 0x11 = 1. */
static int mem_window(const char *w, int32_t *start, uint32_t *count)
{
    w = word2(w);
    int neg = *w == '-';
    w += neg;
    int a = arg_num(&w, 5);
    if (a < 0 || a > 32767 + neg || *w != ' ')
        return 0;
    while (*w == ' ')
        w++;
    int c = arg_num(&w, 5);
    if (c < 1 || c > 32768 || *w)
        return 0;
    *start = neg ? -a : a;
    *count = (uint32_t)c;
    return 1;
}

/* `:MEMory? F <start> <count>` (step 49): a backup of the MCU's flash without a probe (the bootloader, the program, the
 * settings, the factory calibration). The length (u32), then <count> bytes of the internal flash from 0x08000000 +
 * <start>, decimal; 1 to 32768 bytes, all of them within the 512 KB, else the length 0 and nothing more. Plain loads from
 * the flash's memory window: nothing outside it can be read this way, and nothing is written. Any mode, running or
 * stopped (the capture is not touched); not in safe mode (scpi_memory answers 0 there first). */
static __attribute__((noinline)) void flash_send(const char *w)
{
    struct usb_sink u;
    int a, c;
    w = word2(w);
    a = arg_num(&w, 6);
    while (*w == ' ')
        w++;
    c = arg_num(&w, 5);
    uint32_t len = a >= 0 && c >= 1 && c <= 32768 && !*w && (uint32_t)a + (uint32_t)c <= FW_FLASH_SIZE ? (uint32_t)c : 0;
    const uint8_t *p = FW_FLASH + (len ? a : 0);
    for (int i = 0; i < 4; i++)                   /* the length, a packet of its own */
        u.b[i] = (uint8_t)(len >> (8 * i));
    usb_arm(u.b, 4);
    if (!usb_taken() || !len)
        return;
    u.k = u.dead = 0;
    u.total_ms = (uint16_t)(len / 8 < USB_TOTAL_MS ? USB_TOTAL_MS : len / 8 > USB_TOTAL_MAX ? USB_TOTAL_MAX : len / 8);
    u.t0 = FW_MS;
    for (uint32_t i = 0; i < len && !u.dead; i++)
        feed_usb(&u, (int8_t)p[i]);
    if (u.k)
        sink_send(&u);
    if (!u.dead)
        usb_taken();                              /* the last packet: gone before anything else is sent */
}

/* `:MEMory? D <piece> <name>` (step 59): a file of the scope's drive without making the scope a drive (as one it takes
 * no commands). The length (u32), then the file's bytes from <piece> x 32768 on, at most 32768 of them: fewer in the
 * file's last piece; the length 0 when there is no such file, nothing that far in, or the request is malformed (a
 * file whose size is a multiple of 32768 ends with a piece of the length 0). Pieces and not bytes, because the stock
 * command queue drops a line of more than 35 characters. <name> is a plain 8.3 name (letters, digits, '_', one dot): no
 * path, no drive, no wildcard, so nothing but a file in the root of drive 1 is opened, and for reading only. Through
 * the stock firmware's one file object: not while a log holds it (S.log_open), not as a drive. Any mode, running or
 * stopped; not in safe mode (scpi_memory answers 0 there first). */
#define FILE_PIECE 32768u
static __attribute__((noinline)) void file_send(const char *w)
{
    struct usb_sink u;
    char path[16] = "1:/";
    unsigned got, k = 0, dot = 0, ext = 0;
    uint32_t len = 0;
    int a;
    w = word2(w);
    a = arg_num(&w, 3);
    if (a >= 0 && *w == ' ') {
        while (*w == ' ')
            w++;
        for (; w[k]; k++) {
            int ch = w[k] | 0x20;
            if (w[k] == '.' && !dot && k)
                dot = 1;
            else if (!((ch >= 'a' && ch <= 'z') || (w[k] >= '0' && w[k] <= '9') || w[k] == '_') || (dot ? ++ext > 3 : k >= 8))
                break;
            path[3 + k] = w[k];
        }
        path[3 + k] = 0;
        if (k && !w[k] && (!dot || ext) && !S.log_open && FW_USB_HID == 1 && !fw_f_open(FW_FIL, path, FA_READ)) {
            uint32_t size = FW_FIL_U32(12), at = (uint32_t)a * FILE_PIECE;
            if (at < size && !fw_f_lseek(FW_FIL, at))
                len = size - at < FILE_PIECE ? size - at : FILE_PIECE;
            dot = 2;                              /* (open: to be closed) */
        }
    }
    for (int i = 0; i < 4; i++)                   /* the length, a packet of its own */
        u.b[i] = (uint8_t)(len >> (8 * i));
    usb_arm(u.b, 4);
    if (usb_taken() && len) {
        u.dead = 0;
        u.total_ms = USB_TOTAL_MAX;
        u.t0 = FW_MS;
        while (len && !u.dead) {                  /* a packet at a time, read into the packet's own buffer */
            unsigned n = len < sizeof u.b ? len : sizeof u.b;
            if (fw_f_read(FW_FIL, u.b, n, &got) || got != n)
                break;                            /* (a read error: the host sees fewer bytes than the length) */
            u.k = (uint8_t)n;
            sink_send(&u);
            len -= n;
        }
        if (!u.dead)
            usb_taken();                          /* the last packet: gone before anything else is sent */
    }
    if (dot == 2)
        fw_f_close(FW_FIL);
}

int scpi_memory(const char *arg)
{
    if (!ensure_init()) {                         /* safe mode: no samples (a query still gets its length) */
        if (FW_SCPI_QUERY == 1 && FW_SCPI_SRC_USB)
            send_len(0);
        return 0;
    }
    if (FW_SCPI_QUERY != 1) {
        int c = arg[0] | 0x20;
        if (c == 'b') {                           /* BOTH: for :MEMory? only, S.ch stays */
            S.mem_both = 1;
        } else if (c == 'c' || c == 'd') {
            S.ch = (uint8_t)(c == 'd' ? SRC_DIFF : arg[2] == '2');
            S.mem_both = 0;
        }
        return 0;
    }
    if (!FW_SCPI_SRC_USB)
        return 0;
    if ((FW_SCPI_ARG[0] | 0x20) == 'f') {         /* F <start> <count>: the internal flash */
        flash_send(FW_SCPI_ARG);
        return 0;
    }
    if ((FW_SCPI_ARG[0] | 0x20) == 'd') {         /* D <piece> <name>: a file of the drive */
        file_send(FW_SCPI_ARG);
        return 0;
    }
    /* n: samples of the record, 0 = no capture to read. pairs: CH1 / CH2 pairs to send from
     * `start` on (BOTH: the record; W: the window asked for), 0 = the decode channel alone.
     * A query's text is in FW_SCPI_ARG; `arg` is not set for a query. */
    uint32_t n = (fw_is_stopped() || (stream_x & STREAM_RUNNING)) && FW_MODE == 0 && !S.hunt ? FW_DEPTH_TABLE[FW_DEPTH_IDX & 1] : 0;
    uint32_t pairs = S.mem_both ? n : 0;
    int32_t start = 0;
    if ((FW_SCPI_ARG[0] | 0x20) == 'w' && !(n && mem_window(FW_SCPI_ARG, &start, &pairs)))
        n = pairs = 0;                            /* W, but not a window that can be read: length 0 */
    uint32_t len = pairs ? 2 * pairs : n;
    struct usb_sink u;
    for (int i = 0; i < 4; i++)                   /* the length, a packet of its own */
        u.b[i] = (uint8_t)(len >> (8 * i));
    usb_arm(u.b, 4);
    if (!usb_taken() || !len)                     /* nobody reads: the capture is not touched */
        return 0;
    u.k = u.dead = 0;
    u.total_ms = (uint16_t)(len / 8 < USB_TOTAL_MS ? USB_TOTAL_MS : len / 8 > USB_TOTAL_MAX ? USB_TOTAL_MAX : len / 8);
    u.t0 = FW_MS;
    if (pairs) {
        readout_open(start, pairs);
        for (uint32_t i = 0; i < pairs; i++) {
            int a = fw_fpga_read(FW_FIFO_REG[0]), b = fw_fpga_read(FW_FIFO_REG[1]);
            feed_usb2(&u, (int8_t)a, (int8_t)b);
        }
        readout_close();
    } else {
        fifo_read(S.ch, n, feed_usb, &u);
    }
    if (u.k)
        sink_send(&u);
    if (!u.dead)
        usb_taken();                              /* the last packet: gone before anything else is sent */
    readout_done();
    return 0;
}

/* :SNAP? in multimeter mode: the screen is the MCU's own picture there (no traces), and the FPGA's read-back of it is
 * not reliable in that mode (whole blocks of an older block or of one value: NOTES 2026-11-30, and the user's pictures
 * of 2026-12-06), so the picture comes from the framebuffer, in the colours of the theme (theme.c theme_palette). */
static __attribute__((noinline)) void snap_fb(struct usb_sink *u)
{
    uint16_t pal[16];
    theme_palette(S.magic == MAGIC ? theme() : 0u, pal);
    for (unsigned i = 0; i < 38400u; i++) {
        uint8_t b = FW_FB[i];
        for (unsigned h = 0; h < 2; h++) {        /* the high nibble is the even x (menu.c) */
            unsigned v = pal[h ? b & 15u : b >> 4];
            u->b[u->k++] = (uint8_t)v;
            u->b[u->k++] = (uint8_t)(v >> 8);
            if (u->k == sizeof u->b)
                sink_send(u);
        }
        if (u->dead)                              /* (the host reads no more: scpi_snap) */
            return;
    }
}

int scpi_snap(const char *arg)
{
    (void)arg;
    if (FW_SCPI_QUERY != 1 || !FW_SCPI_SRC_USB)
        return 0;
    /* The picture goes out as `:MEMory?` sends its samples (usb_arm / usb_taken): a packet the host has not taken after
     * USB_WAIT_MS ends the sending. Until 2026-12-14 it went through the stock send, which waits about 92 ms for every
     * packet and goes on: a host that asked and then read no more (a program that ended, a read that timed out) held
     * this pass for 2400 x 92 ms, and the watchdog (12.8 s) switched the scope off. Found on the scope that way. */
    struct usb_sink u;
    send_len(320u * 240u * 2u);
    u.k = u.dead = 0;
    u.total_ms = SNAP_TOTAL_MS;
    u.t0 = FW_MS;
    if (FW_MODE == MODE_DMM && !(ui_probe() & 1u)) {
        snap_fb(&u);
        if (!u.dead)
            usb_taken();
        return 0;
    }
    fw_fpga_write(0xA5, 1);                       /* screen readback on, as FUN_080410A0 */
    fw_delay_ms(100);
    for (unsigned c = 0; c < 40 && !u.dead; c++) {   /* 40 chunks of 1920 pixels (6 lines) */
        fw_fpga_write32(0xA1, c * 1920u);
        fw_fpga_write(0xA0, 1);
        fw_delay_ms(SNAP_BLOCK_MS);
        for (unsigned t = 0; t < 200000 && !fw_fpga_read(0xA4); t++)
            ;
        for (unsigned i = 0; i < 1920 && !u.dead; i++) {
            unsigned v = (uint16_t)fw_fpga_read(0xA3);
            u.b[u.k++] = (uint8_t)v;
            u.b[u.k++] = (uint8_t)(v >> 8);
            if (u.k == sizeof u.b)
                sink_send(&u);
        }
    }
    if (!u.dead)
        usb_taken();                              /* the last packet: gone before anything else is sent */
    fw_fpga_write(0xA5, 0);
    fw_redraw_wave();
    return 0;
}

int scpi_noop(const char *arg)
{
    (void)arg;
    return 0;
}

/* The handlers the stock SCPI tree lacks: a set on a node without a setter, a query on one without a query, either on a
 * pure branch. The stock dispatcher (FUN_08019F80) calls the missing one at address 0: a HardFault, and the scope
 * switches off (analysis/device/scpi.md 1.7; the old `:MEAS?` crash). tools/build_patch.py (step 8b) puts these into
 * every empty place of the command table in flash, so such a command is refused like an unknown node (status 2) and a
 * query sends nothing. They are part of the table, so they work in safe mode too (2026-12-06, from the OpenOSC
 * comparison: their parser checks what it is sent). */
int scpi_no_set(const char *arg)
{
    (void)arg;
    return 2;
}

const char *scpi_no_query(void)
{
    return 0;
}
