/* The stock menus Trigger (0), Channel (1), Hori / Acquire (3) (step 2a of the UI rework),
 * Measure / Cursor (2), Save (4) (step 2b) and System (5) (step 2c) as lists, and the stock popups
 * as a line on the bottom edge of the plot (step 2c). fw/menu.c draws a list and moves through it;
 * this file says what the rows are and what the keys do. Inventory of the stock menus, with the
 * routine behind every setting: analysis/stock_menus.md. Host test: fw/test/test_ui.c sections 24
 * to 27.
 *
 * How a list gets on screen. The Trigger, CH, Hori, Measure, Save and System keys still run the stock key
 * handler (sm_menu_key), so everything a stock press does has happened: the arrow focus, the
 * popup, the current menu, CH pressed again = the other channel. If the handler leaves its menu
 * current with its soft-key bar "visible", the bar is hidden again with the stock routine before
 * the display task can draw it (the key task runs first in the main loop, and none of these
 * handlers draws), and the list is opened in its place. While a list is open the stock bar is
 * therefore hidden; for the menu keys the stock "visible" flag is set just for the handler's
 * call, because the list stands in for the bar: the stock code then takes the branches it takes
 * with its menu showing (the same key again hides it = our list closes; CH swaps the channel).
 *
 * A list is over (sm_shown) when Back or its own key closes it, when the stock Menu Time countdown
 * runs out, and whenever the stock menu state no longer fits (another menu, another mode, the stock
 * bar showing). With "Menus" = Stock in the Decode list (FW_SET_MENUS), in the factory key mode and
 * with the factory menu unlocked nothing here does anything: every key is the stock firmware's.
 * decode_ui.c calls in only when its state block is set up, so the same holds in safe mode.
 *
 * Rows change through the routine the stock menu or arrow key uses for that setting ("direct" in
 * the inventory), so the stock limits apply. A row the stock firmware would refuse right now is
 * greyed and does nothing. Left / right do what the stock arrow pair of that quantity does: right
 * = the stock up or right arrow, left = the stock down or left arrow; an action runs on right.
 *
 * Second lists. "Multimeter >" (meter.c: the meter's reading on the scope screen, step 38), "Items CH1 >" /
 * "Items CH2 >" of Measure and "References >" of Save open another list on the right arrow; Back there returns to
 * the first list, on the row it came from.
 *
 * Stock popups. They are drawn centred on the plot, which is where the list is, so none may stay
 * up while a list is open: whatever raises one (the menu key, a stock routine a row calls, a chord,
 * anything else in the firmware) it is taken off (sm_popups), and if it is a message it becomes
 * the list's notice: a banner in the title line until the next key. A greyed row gives its reason
 * the same way when left / right is pressed on it. The arrow legends and value popups are only
 * taken off: the rows show the values.
 *
 * Actions of the Save list (file save, setup save / recall, reference save) write to the drive
 * and draw frames of their own. They close the list and are left for the main loop (sm_run_pending,
 * called by decode_task on the same pass): the stock routine then runs with less of our stack
 * under it than the stock key path has, with no list on screen, and its popups ("Saving
 * waveform...", "Image saved", "Recall successful" ...) show as they always did.
 *
 * The System list has every setting of the stock System menu of this model (Display: brightness,
 * backlight time, menu time; System: shutdown time; the USB mode), our own settings that the
 * firmware remembers (Menu style, Theme, Menus and, as its last rows, Meter screen: the multimeter
 * screen of meter.c or the stock one; Screen memory: Full, or Strips = the scope screen drawn in
 * strips, strips.c, which is value 2 of the Menus byte and so greyed with Menus = Stock; choosing
 * Strips puts what it gives and costs into the title line), and two second lists: About (the four stock lines,
 * our build, the language, the time since switching on) and Service. Language is not a setting any
 * more: every language table of the patched image is the English one, so it is a line in About.
 * The buzzer key of the stock page exists in generator mode only, where the stock menu is kept.
 *
 * Service holds the four actions that cannot be undone: Default setting, Factory reset (the stock
 * label is "Default"), Auto calibration, Upgrade. Each needs
 * - a key of the scope itself, at every step. A key that came over USB (`:PRACTISE:KEYSET`,
 *   `:DECode KEY`) is told from one that is held down by the key matrix (key_real); the latch of
 *   the key scan alone would not do: `:DECode KEY` sets it, and an earlier press leaves it set;
 * - two presses of the right arrow on the row, the second between 0.3 s and 4 s after the first
 *   was let go, with no other key in between (the title line says "Press right again to ...");
 * - and then, for the three the stock menu confirms, the stock confirmation itself: the list
 *   closes, the stock System bar comes up on the page that has the action (through the stock
 *   System key), and the soft key of the action is pressed once through the stock key handler.
 *   That raises the stock popup ("Press <F3> ...", "Disconnect all inputs" for the calibration)
 *   and leaves the stock firmware waiting for that soft key: Back cancels, as in the stock menu,
 *   and the routine itself is only ever entered by the stock handler, on the stock stack. The
 *   confirming soft key must be pressed on the scope too (only the key scan draws it pressed),
 *   and a confirmation whose bar has timed out is cancelled. When the confirmation is over the
 *   stock bar is hidden again. Upgrade has no stock confirmation: after the two presses it does
 *   what holding System for 3.5 s does (fw_update_arm) and shows the stock message.
 * None of the three stock routines is called from here, nor is its address in this file.
 *
 * The line on the bottom edge. A stock popup is drawn in the middle of the plot by FUN_0801B044,
 * on every display pass while its countdown runs; nothing but taking the popup off (FUN_0802FCFC)
 * stops that. So with the lists on and none open, a popup that is a single line - a message, a
 * value popup of the arrows, an arrow legend - is taken off as soon as it is seen and shown as a
 * line of our own instead, in the place and style of the status line of the result block, until
 * the time the stock countdown had left is over, or until the next key if it had none. It is seen
 * right after the stock handler of an arrow key (sm_menu_key 2), after an action of ours, and once
 * per main-loop pass; a popup that the stock renderer has already drawn into a frame is taken off
 * at the end of that frame, which is then not flushed (sm_frame). Confirmations, what the guarded
 * actions report, About and the popups of the other modes are left exactly as they are.
 *
 * State: which list is open, its notice and a waiting action are in the menu_state_t of the caller
 * (scope_lists.h); the line on the bottom edge has 4 bytes of its own (P).
 */
#include <stdint.h>
#include "fw_api.h"
#include "fw_port.h"
#include "keypad.h"
#include "menu.h"
#include "meter.h"
#include "scope_lists.h"
#include "strips.h"
#include "theme.h"

#ifndef BUILD_ID
#define BUILD_ID 0                                /* tools/build_patch.py: the number `:DECode?` reports as build= */
#endif
#define SM_STR_(x) #x
#define SM_STR(x)  SM_STR_(x)

#define KEY_MODE    5                             /* (in multimeter mode: the next mode; an open System list goes first) */
#define KEY_CH      6
#define KEY_HORI    7
#define KEY_SYSTEM  9                             /* (held 3.5 s: USB drive + upgrade flag, from the key scan, not from here) */
#define KEY_SAVE    10                            /* (held 3.5 s: the stock screenshot, from the key scan, not from here) */
#define KEY_MEASURE 15
#define KEY_TRIGGER 17
#define KEY_RUN     18                            /* Run/Stop: the stock handler leaves the menu alone */
#define KEY_CHORD_H 19                            /* left + right: horizontal position 0 */
#define KEY_CHORD_V 20                            /* up + down: channel position 0 */

/* the stock menu a list stands in for */
/* ---- the first press of Hori, CH and Trigger (step 68; issue 8; the user 2026-12-16, mockup A) ----------------------
 * "Typically you will be changing the position / scale / time maybe 100 times per day": a tap of one of these keys gives
 * the arrows to the trace, with the plot in full view, and the bottom line says for QUICK_MS what they do, with the
 * values (popup_draw). The list comes second:
 * - Hori or Trigger tapped when the arrows are already there (FW_FOCUS, the box the stock screen shows lit) opens its
 *   list; CH tapped then goes to the other channel;
 * - any of the three held for HOLD_MS opens its list at once, CH that of the channel the arrows have. The stock scan hands
 *   a key on when it is let go, so a tap is no slower for it. The hold is put into the key task's remote slot
 *   (hold_tick), which brings it here with everything the stock key task does for a key (the Menu Time, the
 *   backlight); the release that follows is swallowed (sm_list_key).
 * - from another list the tap closes that list and gives the arrows; in its own list a key does what it always did.
 * On a plot screen (FFT, Bode) the arrows are the plot's, so there the first tap opens the list. The rows that are on the
 * arrows stand last in these three lists (row_of). The setting Menu keys = "List first" (System list, STYLE_LIST) is the
 * way it was: the list on the first press, its old order, and no hold. */
#define HOLD_MS 512u
/* What it remembers is in P (the state of the bottom line: four bits that were free) and sm_since: both RAM areas of the
 * patch are full. P.key: the key the scan's latch held at the last look (hold_tick), as its list, SM_TRIGGER, SM_CHANNEL or
 * SM_HORI = 1..3, 0 = none of the three. P.held: */
enum { HOLD_NO, HOLD_OPEN, HOLD_DONE };           /* nothing yet; its next arrival at sm_menu_key opens its list; it has: the release is no press */

unsigned sm_style(void)
{
    unsigned v = FW_SET_STYLE;
    return v < 4 ? v : 0;
}

/* the row of the code below (T_*, C_*, H_*: the order with List first) that stands at `row` of the list on screen */
static unsigned row_of(unsigned id, unsigned row)
{
    static const uint8_t arrows_last[3][10] = {
        {0, 3, 2, 4, 5, 6, 1, 7, 8, 9},           /* Sweep, Source, Set level to 50 %, Slope, Coupling, Force trigger, Level */
        {9, 2, 3, 8, 4, 5, 6, 7, 0, 1},           /* Channel, Position to 0, Coupling, Bandwidth, the four of the probe, V/div, Position */
        {2, 3, 4, 5, 6, 7, 0, 1, 8, 9}};          /* Position to centre ... Counter, Timebase, Position */
    return row > 9 || (sm_style() & STYLE_LIST) ? row : arrows_last[id - SM_TRIGGER][row];
}

static const uint8_t LIST_MENU[16] = {0xFF, 0, 1, 3, 2, 2, 2, 4, 4, 5, 5, 5, 0xFF, 0xFF, 0xFF, 0xFF};

static unsigned key_list(int key)
{
    return key == KEY_TRIGGER ? SM_TRIGGER : key == KEY_CH ? SM_CHANNEL : key == KEY_HORI ? SM_HORI :
           key == KEY_MEASURE ? SM_MEASURE : key == KEY_SAVE ? SM_SAVE : key == KEY_SYSTEM ? SM_SYSTEM : SM_NONE;
}

/* The notices. A value routine adds WHY(n) in place of MV_GREY to say why its row does not apply
 * (bits 4..6 of its result; menu.h); a stock popup is turned into one by sm_popups. */
enum { N_NONE, N_LIMIT, N_STOPPED, N_XY, N_CH1_OFF, N_CH2_OFF, N_R4, N_IMAGE };
#define WHY(n) (MV_GREY | (n) << 4)

static void set_note(menu_state_t *st, unsigned n)
{
    st->flags = (uint8_t)((st->flags & 0x1Fu) | n << 5);
}

/* The System lists have notices of their own (no stock message becomes one there): a row of the
 * Service list has had its first press (N_ARMING) and may now have its second (N_ARMED, from 0.3 s
 * after the first was let go; both read the same); a row that needs a key of the scope got one that
 * was injected (N_KEYPAD); a row of the Service list in multimeter mode (N_SCOPE). */
enum { N_ARMING = 1, N_ARMED, N_KEYPAD, N_STRIPS, N_NEEDLIST, N_SCOPE };

static const char *note_text(unsigned id, unsigned note, unsigned row)
{
    static const char *const t[8] = {"", "Limit reached", "Not while stopped", "Not in XY mode", "CH1 is off", "CH2 is off",
                                     "R4 is used by Decode", "Image saved"};
    static const char *const again[4] = {"Press right again to reset all settings", "Press right again to erase everything",
                                         "Press right again to calibrate", "Press right again to arm the upgrade"};
    if (id == SM_METER)                           /* (a greyed row's reason: meter.c) */
        return meter_scope_note(note);
    if (id >= SM_SYSTEM)                          /* (N_STRIPS: what "Screen memory" = Strips gives and costs, said when it is chosen) */
        return note == N_KEYPAD ? "Front-panel keys only" : note == N_ARMING || note == N_ARMED ? again[row & 3u] :
               note == N_STRIPS ? "Frees 28 KB; redraws 0.2 s" : note == N_NEEDLIST ? "Needs Menus = List" :
               note == N_SCOPE ? "Scope mode only" : "";
    if (id == SM_CHANNEL && note == N_CH1_OFF)    /* the list of a channel that is off: the way to the other one */
        return "CH1 off - CH key: CH2";
    if (id == SM_CHANNEL && note == N_CH2_OFF)
        return "CH2 off - CH key: CH1";
    if (id == SM_ITEMS && note == N_LIMIT)
        return "Limit: 10 items in all";
    return t[note & 7u];
}

/* The lists are in use: Menus = List, scope mode, and the stock firmware is not in one of its
 * factory states (where scope_key_handler sends every key elsewhere, or the arrows calibrate). */
static int sm_on(void)
{
    return FW_SET_MENUS != 1 && FW_MODE == 0 && !FW_FACTORY_KEYS && !FW_FACTORY_MENU;
}

/* The key is down on the scope right now: the key scan holds it, and the key matrix, as the SysTick
 * scan last read it, shows this key. A key injected over USB has neither (`:PRACTISE:KEYSET`), or
 * only the latch (`:DECode KEY` sets it for an arrow, and the scan leaves the code of the last
 * arrow there after its release). For the rows that only a hand on the scope may use. */
static int key_real(int key)
{
    return FW_KEY_LATCH == key && FW_KEY_RAW == FW_KEY_CODE(key);
}

/* The System lists in scope mode whatever Menus says: Menus = Stock gives the other menus back to the
 * stock firmware, but the System list holds the Menus row, so it stays (the user, 2026-12-04: with
 * the stock System menu there was no way back). Not in the factory states. */
static int sm_sys(void)
{
    return FW_MODE == 0 && !FW_FACTORY_KEYS && !FW_FACTORY_MENU;
}

/* The System lists in multimeter mode: not the factory key mode, not the factory menu. With either meter
 * screen: over OWON's (Meter screen = Stock) the list is drawn as over the stock scope screen, and its
 * Meter screen row is the way back to the new one (the user, 2026-12-04: there was none in this mode).
 * F1..F4 are swallowed while it is open (sm_list_key), whatever the stock bar under it shows. Menus =
 * Stock does not matter, as in scope mode. */
static int sm_dmm(void)
{
    return !FW_FACTORY_KEYS && FW_MODE == 2 && !FW_FACTORY_MENU;
}

int sm_shown(const menu_state_t *st)
{
    unsigned id = SM_LIST(st);
    if (!(st->flags & MENU_OPEN) || !id)
        return 0;
    if (FW_MODE == 2)                             /* multimeter mode: a System list, menu 5 current. The meter screen is drawn */
        return id >= SM_SYSTEM && sm_dmm() && FW_MENU_CUR == 5 && FW_MENU_TIMER ? (int)id : 0;   /* under it, over whatever bar */
    if (!(id >= SM_SYSTEM ? sm_sys() : sm_on()))
        return 0;
    if (FW_MENU_VISIBLE || FW_MENU_CUR != LIST_MENU[id] || !FW_MENU_TIMER)
        return 0;
    return (int)id;
}

int sm_dmm_list(const menu_state_t *st)
{
    return (st->flags & MENU_OPEN) && SM_LIST(st) >= SM_SYSTEM && sm_dmm() && FW_MENU_CUR == 5;
}

/* An arrow event while a list is open. A held arrow arrives on every main-loop pass. The stock
 * handlers pace that with FUN_0803A5CC, whose first step also hides the menu, so its bookkeeping is
 * done here on the same variables: one step at once, then one per 100 ms once the key has been down
 * for 0.6 s; the scan resets them on release. An arrow that is not the key the scan holds came from
 * `:PRACTISE:KEYSET` or `:DECode KEY`: one event per command. A `:DECode KEY` arrow can also be the
 * latched key (remote_key latches it): its pacing was cleared with the command, so it is one step
 * in the paced branch too. */
int arrow_step(int key)
{
    uint32_t slot;
    if (FW_KEY_LATCH != key)
        return 1;
    if (!FW_KEY_FIRST) {
        FW_KEY_FIRST = 1;
        FW_KEY_HOLD_MS = 1;
        FW_KEY_SLOT = 0;
        strip_stepped();
        return 1;
    }
    if (strip_unseen())                           /* strips: the last step is not on the screen yet (a frame is 0.25 .. 0.37 s); */
        return 0;                                 /* the first repeat counts from when the first step was seen (strips.c) */
    slot = FW_KEY_HOLD_MS / 100;
    if (slot == FW_KEY_SLOT)
        return 0;
    FW_KEY_SLOT = slot;
    if (slot <= 5)
        return 0;
    strip_stepped();
    return 2;
}

/* ---- row texts --------------------------------------------------------------------------- */

static int sm_textn(char *out, const char *s, unsigned max)   /* the value s, at most max characters of it */
{
    unsigned i = 0;
    for (; i < max && i < MENU_VALUE_MAX - 1 && s[i]; i++)
        out[i] = s[i];
    out[i] = 0;
    return MV_TEXT;
}

static int sm_text(char *out, const char *s)
{
    return sm_textn(out, s, MENU_VALUE_MAX - 1);
}

static char *sm_put(char *p, const char *s)       /* the start of a value (a few characters); returns where it goes on */
{
    while (*s)
        *p++ = *s++;
    return p;
}

/* A vertical position as the stock popup shows it, "-1.24 div": 25 counts are one division. */
static int sm_divisions(char *out, int counts)
{
    unsigned v = (unsigned)(counts < 0 ? -counts : counts) * 4u, whole = v / 100u, n = 0;   /* v: hundredths */
    char digits[6], *p = out;
    if (counts < 0)
        *p++ = '-';
    do
        digits[n++] = (char)('0' + whole % 10u);
    while ((whole /= 10u) && n < sizeof digits);
    while (n)
        *p++ = digits[--n];
    *p++ = '.';
    *p++ = (char)('0' + v / 10u % 10u);
    *p++ = (char)('0' + v % 10u);
    return sm_text(p, " div");
}

/* (the three lists of the arrow keys: every row number from outside goes through row_of) */

/* ---- Trigger (stock menu 0: Source, Coupling, Type on page 1; Slope, Trigger center, Force on
 * page 2; the sweep sub-page; the level on the arrows) --------------------------------------- */

enum { T_SWEEP, T_LEVEL, T_HALF, T_SOURCE, T_SLOPE, T_COUPLING, T_FORCE, T_ROWS };   /* Sweep first since step 64 (issue 8): the row changed most often */

static const char *trig_label(unsigned row)
{
    static const char *const n[T_ROWS] = {"Sweep", "Level", "Set level to 50 %", "Source", "Slope", "Coupling", "Force trigger"};
    row = row_of(SM_TRIGGER, row);
    return row < T_ROWS ? n[row] : "";
}

static int trig_value(unsigned row, char *out)
{
    static const char *const sweep[] = {"Auto", "Normal", "Single"};
    unsigned v;
    switch (row_of(SM_TRIGGER, row)) {
    case T_LEVEL:
        return sm_text(out, fw_trig_level_text());
    case T_HALF:
        return sm_text(out, ">");
    case T_SOURCE:
        return sm_text(out, FW_TRIG_SRC ? "CH2" : "CH1");
    case T_SLOPE:
        return sm_text(out, FW_TRIG_SLOPE ? "Falling" : "Rising");
    case T_SWEEP:
        v = FW_TRIG_SWEEP;
        return sm_text(out, sweep[v < 3 ? v : 0]);
    case T_COUPLING:
        return sm_text(out, FW_TRIG_COUPLING ? "AC" : "DC");
    case T_FORCE:                                 /* the stock routine only acts while running */
        return sm_text(out, ">") | (fw_is_stopped() ? WHY(N_STOPPED) : 0);
    }
    return sm_text(out, "");
}

/* Source, slope and coupling: the byte, then the calls of the stock menu handler menu0_sub0_key
 * (0x08042CE0). The SCPI setter of the slope is not used: it leaves the threshold pair as it was. */
static void trig_change(unsigned row, int dir)
{
    unsigned v;
    switch (row_of(SM_TRIGGER, row)) {            /* (row 0 is Sweep in both orders: quick_key) */
    case T_LEVEL:                                 /* the stock up / down arrows: +-n counts, clamped by the routine */
        fw_trig_level_step(dir);
        fw_popup_clear();                         /* its value popup: the row shows the level */
        break;
    case T_HALF:
        if (dir > 0)
            fw_trig_centre();
        break;
    case T_SOURCE:
        FW_TRIG_SRC = FW_TRIG_SRC == 0;
        fw_trig_apply();
        fw_trig_redraw(1);
        break;
    case T_SLOPE:
        FW_TRIG_SLOPE = FW_TRIG_SLOPE == 0;
        fw_trig_thresh(FW_TRIG_SRC ? 1 : 0);
        fw_trig_apply();
        break;
    case T_SWEEP:                                 /* the `:TRIGger:SWEep` setter = the stock sweep page; it forces RUN */
        v = FW_TRIG_SWEEP;
        v = ((v < 3 ? v : 0) + (dir > 0 ? 1u : 2u)) % 3u;
        fw_set_sweep(v == 0 ? FW_SWEEP_AUTO : v == 1 ? "NORM" : "SING");
        break;
    case T_COUPLING:
        FW_TRIG_COUPLING = FW_TRIG_COUPLING != 1;
        fw_trig_thresh(FW_TRIG_SRC ? 1 : 0);
        fw_trig_apply();
        break;
    case T_FORCE:
        if (dir > 0 && !fw_is_stopped())
            fw_trig_force(0);
        break;
    }
}

/* ---- Channel (stock menu 1 of the selected channel: Switch, Coupling, Probe, Bandwidth; the
 * probe page Unit, Ratio, User; V/div and position on the arrows, position 0 on up + down) ---- */

enum { C_VDIV, C_POS, C_ZERO, C_COUPLING, C_UNIT, C_RATIO, C_USER, C_DIGIT, C_BW, C_ON, C_ROWS };

static const char *ch_label(unsigned row)
{
    static const char *const n[C_ROWS] = {"V/div", "Position", "Position to 0", "Coupling", "Probe unit", "Probe ratio",
                                          "User ratio", "User digit", "Bandwidth limit", "Channel"};
    row = row_of(SM_CHANNEL, row);
    return row < C_ROWS ? n[row] : "";
}

static int ch_sel(void)
{
    return FW_SEL_CH & 1;
}

/* The channel cannot be switched now: the stock routine refuses in XY mode, and while stopped for
 * a channel that is not in the capture. 0, or the greyed mark with its reason. */
static int ch_fixed(int ch)
{
    return FW_XY ? WHY(N_XY) : fw_is_stopped() == 1 && !FW_CH_CAPTURED(ch) ? WHY(N_STOPPED) : 0;
}

#ifndef FW_OLD_GEN
static int user_digit(void)                       /* the digit of the user ratio that the User ratio row changes, 0..5 */
{
    int d = FW_PROBE_DIGIT;
    return d < 0 ? 0 : d > 5 ? 5 : d;
}
#endif

static int ch_value(unsigned row, char *out)
{
    static const char *const coupling[] = {"DC", "AC", "GND"};
#if FW_PROBE_V_RATIOS == 6 && FW_PROBE_A_RATIOS == 4      /* the stock tables with 20X and 0.05 V/A (a08) */
    static const char *const volts[] = {"1X", "10X", "20X", "100X", "1000X", "10000X"};
    static const char *const amps_r[] = {"1.0V/A", "0.1V/A", "0.05V/A", "0.01V/A"};
#else
    static const char *const volts[] = {"1X", "10X", "100X", "1000X", "10000X"};
    static const char *const amps_r[] = {"1.0V/A", "0.1V/A", "0.01V/A"};
#endif
#ifdef FW_OLD_GEN                              /* (no current probe there) */
    _Static_assert(sizeof volts / sizeof volts[0] == FW_PROBE_V_RATIOS, "the names of the stock probe ratios");
    (void)amps_r;
#else
    _Static_assert(sizeof volts / sizeof volts[0] == FW_PROBE_V_RATIOS && sizeof amps_r / sizeof amps_r[0] == FW_PROBE_A_RATIOS,
                   "the names of the stock probe ratios");
#endif
    int ch = ch_sel(), off = FW_CH_ON(ch) ? 0 : WHY(N_CH1_OFF + ch), amps = FW_CH_UNIT(ch) != 0;
    unsigned v;
    switch (row_of(SM_CHANNEL, row)) {
    case C_VDIV:                                  /* off: the stock arrows only say so */
        return sm_text(out, fw_ch_vdiv_text(ch)) | off;
    case C_POS:
        return sm_divisions(out, FW_CH_POS(ch)) | off;
    case C_ZERO:
        return sm_text(out, ">") | off;
    case C_COUPLING:
        v = FW_CH_COUPLING(ch);
        return sm_text(out, coupling[v < 3 ? v : 0]);
    case C_UNIT:
#ifdef FW_OLD_GEN
        return sm_text(out, "V") | MV_GREY;
#else
        return sm_text(out, amps ? "A" : "V");
#endif
    case C_RATIO:
#ifndef FW_OLD_GEN
        if (amps) {
            v = (uint8_t)FW_CH_PROBE_A(ch);
            return sm_text(out, amps_r[v < FW_PROBE_A_RATIOS ? v : 0]);
        }
#endif
        v = FW_CH_PROBE_V(ch);
        return sm_text(out, volts[v < FW_PROBE_V_RATIOS ? v : 0]);
#ifdef FW_OLD_GEN
    case C_USER:
    case C_DIGIT:
        (void)amps;
        return sm_text(out, "-") | MV_GREY;
#else
    case C_USER:                                  /* the free ratio of a current probe: the stock text "1.00000V/A" */
        return amps ? sm_textn(out, FW_PROBE_USER(ch), 14) : sm_text(out, "-") | MV_GREY;
    case C_DIGIT:
        if (!amps)
            return sm_text(out, "-") | MV_GREY;
        out[0] = (char)('1' + user_digit());
        out[1] = 0;
        return MV_TEXT;
#endif
    case C_BW:
        return sm_text(out, FW_CH_BW(ch) ? "20MHz" : "Full");
    case C_ON:
        return (FW_CH_ON(ch) ? MV_ON : MV_OFF) | ch_fixed(ch);
    }
    return sm_text(out, "");
}

/* The user-ratio text from the factor, the way the stock probe page makes it when its edit starts
 * (FUN_0802F1F8 key 2; the text routine itself takes a float). The editor is left off and its
 * digit where it was. */
#ifndef FW_OLD_GEN
static void user_text_sync(int ch)
{
    int d = user_digit();
    fw_ch_probe_key(ch, 2);
    FW_PROBE_DIGIT = (int8_t)d;
    FW_PROBE_EDIT = 2;
}
#endif

static void ch_change(unsigned row, int dir)
{
    int ch = ch_sel(), on = FW_CH_ON(ch) != 0;
#ifndef FW_OLD_GEN
    int amps = FW_CH_UNIT(ch) != 0, d;
#else
    enum { amps = 0 };
#endif
    unsigned v, n;
    switch (row_of(SM_CHANNEL, row)) {
    case C_VDIV:                                  /* right = the stock right arrow (14): the next smaller range */
        if (!on)
            break;
        fw_ch_vdiv_step(ch, dir > 0 ? -1 : 1, 1);
        fw_ch_vdiv_done(ch);
        break;
    case C_POS:                                   /* right = the stock up arrow */
        if (on)
            fw_ch_pos_step(ch, dir);
        break;
    case C_ZERO:                                  /* the stock up + down chord */
        if (on && dir > 0) {
            fw_ch_pos_set(ch, 0);
            fw_popup_clear();                     /* its value popup: the row above shows the position */
        }
        break;
    case C_COUPLING:
        v = FW_CH_COUPLING(ch);
        fw_ch_coupling(ch, (int)(((v < 3 ? v : 0) + (dir > 0 ? 1u : 2u)) % 3u));
        break;
#ifndef FW_OLD_GEN
    case C_UNIT:                                  /* the stock probe-page key: the other unit, the factor from its ratio */
        d = user_digit();
        fw_ch_probe_key(ch, 0);
        FW_PROBE_DIGIT = (int8_t)d;               /* (the routine ends an edit first, which rewinds the digit) */
        if (FW_CH_UNIT(ch))
            user_text_sync(ch);
        break;
#endif
    case C_RATIO:
        n = amps ? FW_PROBE_A_RATIOS : FW_PROBE_V_RATIOS;
        v = amps ? (uint8_t)FW_CH_PROBE_A(ch) : FW_CH_PROBE_V(ch);
        fw_ch_probe_ratio(ch, (int)(((v < n ? v : 0) + (dir > 0 ? 1u : n - 1u)) % n));
#ifndef FW_OLD_GEN
        if (amps)
            user_text_sync(ch);
        break;
    case C_USER:                                  /* one step of the stock editor on the chosen digit, the editor off again at once */
        if (!amps)
            break;
        d = user_digit();
        fw_ch_probe_key(ch, 2);                   /* text from the factor, edit on, first digit */
        FW_PROBE_DIGIT = (int8_t)d;
        fw_ch_user_digit(ch, dir);
        FW_PROBE_EDIT = 2;
        break;
    case C_DIGIT:
        if (!amps)
            break;
        d = user_digit() + (dir > 0 ? 1 : -1);
        FW_PROBE_DIGIT = (int8_t)(d < 0 ? 0 : d > 5 ? 5 : d);
#endif
        break;
    case C_BW:
        fw_ch_bw(ch, !FW_CH_BW(ch));
        break;
    case C_ON:                                    /* off while the other channel is on: stock selects that one, and the list follows */
        if (!ch_fixed(ch))
            fw_ch_onoff(ch, !on);
        break;
    }
}

/* ---- Horizontal (stock menu 3: Acqu Mode, Length, XY Mode on page 1; Refresh, Hor center, Counter
 * on page 2; time base and position on the arrows) ------------------------------------------- */

enum { H_TIME, H_POS, H_CENTRE, H_ACQ, H_DEPTH, H_XY, H_REFRESH, H_COUNTER, H_ROWS };

static const char *hori_label(unsigned row)
{
    static const char *const n[H_ROWS] = {"Timebase", "Position", "Position to centre", "Acquire", "Memory depth", "XY mode",
                                          "Refresh rate", "Counter"};
    row = row_of(SM_HORI, row);
    if (row == H_XY)                              /* (2026-12-12) the row names what it offers: the Bode screen needs the generator */
        return fw_has_generator() ? "XY / FFT / Bode" : "XY / FFT";
    return row < H_ROWS ? n[row] : "";
}

/* Roll mode holds the position while the scope runs: the stock routine ignores a change then. */
static int hpos_held(void)
{
    return FW_ROLL == 1 && !fw_is_stopped() ? MV_GREY : 0;
}

static int hori_value(unsigned row, char *out)
{
    const char *s;
    unsigned v;
    switch (row_of(SM_HORI, row)) {
    case H_TIME:
        v = FW_TB_IDX;
        s = v < FW_TB_COUNT ? FW_TB_TEXT(v) : 0;
        return sm_text(out, s ? s : "-");
    case H_POS:                                   /* the stock text "T:1.200ms" without its "T:" */
        s = fw_hpos_text();
        if (s[0] == 'T' && s[1] == ':')
            s += 2;
        return sm_text(out, s) | hpos_held();
    case H_CENTRE:
        return sm_text(out, ">") | hpos_held();
    case H_ACQ:
        return sm_text(out, FW_ACQ_MODE ? "Peak detect" : "Sample");
    case H_DEPTH:                                 /* stock refuses a change while stopped */
        return sm_text(out, FW_DEPTH_IDX ? "8K" : "4K") | (fw_is_stopped() == 1 ? WHY(N_STOPPED) : 0);
    case H_XY:
#if defined(FW_TARGET_C11) || defined(FW_TARGET_C06)
        if (decode_stock_plot())                  /* OWON's FFT or Wave Calc is on (V11, V6): its screen; the row is refused */
            return sm_text(out, decode_stock_plot() == 1 ? "Stock FFT" : "Wave Calc") | MV_GREY;
#endif
        return sm_text(out, FW_XY ? "XY" : decode_plot() == 2 ? "Bode" : decode_plot() == 1 ? "FFT" : "Off");
    case H_REFRESH:
        return sm_text(out, FW_REFRESH ? "Low" : "High");
    case H_COUNTER:
        return FW_COUNTER ? MV_ON : MV_OFF;
    }
    return sm_text(out, "");
}

static void hori_change(unsigned row, int dir)
{
    switch (row_of(SM_HORI, row)) {
    case H_TIME:                                  /* right = the stock up arrow (11): one step, also when held */
        fw_tb_step(dir > 0 ? 1 : -1);
        break;
    case H_POS:                                   /* right = the stock right arrow (14) */
        if (!hpos_held())
            fw_hpos_step(-dir, 1);
        break;
    case H_CENTRE:                                /* the stock "Hor center" key */
        if (dir > 0 && !hpos_held())
            fw_hpos_step(-FW_HPOS, 1);
        break;
    case H_ACQ:
        fw_acq_mode(!FW_ACQ_MODE);
        break;
    case H_DEPTH:
        if (fw_is_stopped() != 1)
            fw_acq_depth(!FW_DEPTH_IDX);
        break;
    case H_XY: {                                  /* the menu routine, not the SCPI setter (which stores the byte too early) */
#if defined(FW_TARGET_C11) || defined(FW_TARGET_C06)
        if (decode_stock_plot())                  /* (V11, V6: not while OWON's FFT or Wave Calc is on, see its value above) */
            break;
#endif
        unsigned v = FW_XY ? 1u : decode_plot() ? 1u + (unsigned)decode_plot() : 0u, n = fw_has_generator() ? 4u : 3u;
        v = (v + (dir > 0 ? 1u : n - 1u)) % n;    /* Off, XY, FFT, Bode (the last two: screens of ours, decode_ui.c) */
        if (FW_XY && v != 1u)
            fw_xy_mode(0);
        decode_plot_set(v >= 2u ? (int)v - 1 : 0);
        if (v == 1u)
            fw_xy_mode(1);
        break;
    }
    case H_REFRESH:
        fw_refresh(!FW_REFRESH);
        break;
    case H_COUNTER:                               /* the stock key only toggles the variable; the display task does the rest */
        FW_COUNTER = !FW_COUNTER;
        fw_redraw_status();
        break;
    }
}

/* ---- Measure / Cursor (stock menu 2: the Measure page with the panel switch, Source and the
 * Add / Del item list; the Cursor page with Type, A, B, AB and the cursor arrows) ------------- */

enum { M_METER, M_PANEL, M_ITEMS1, M_ITEMS2, M_CTYPE, M_CSEL, M_CA, M_CB, M_CAB, M_ROWS };
enum { I_ROWS = 12 };                             /* the items of one channel, in the stock order = the stock item numbers */

static const char *meas_label(unsigned row)
{
    static const char *const n[M_ROWS] = {"Multimeter", "Measurements", "Items CH1", "Items CH2", "Cursor", "Active cursor", "Cursor A",
                                          "Cursor B", "Both (delta)"};
    return row < M_ROWS ? n[row] : "";
}

/* Items the stock limit counts: on is 1 there, for both channels together (FUN_0800FF30). */
static unsigned items_counted(void)
{
    unsigned n = 0;
    for (int ch = 0; ch < 2; ch++)
        for (unsigned i = 0; i < I_ROWS; i++)
            n += FW_MEAS_ITEM(ch, i) == 1;
    return n;
}

/* What the cursors measure: 0 voltage, 1 time, 2 nothing (type None, or bytes that do not fit) */
static unsigned cur_kind(void)
{
    return FW_CUR_TYPE > 2 || FW_CUR_MODE > 1 ? 2u : FW_CUR_MODE;
}

static int meas_value(unsigned row, char *out)
{
    static const char *const type[] = {"CH1 voltage", "CH2 voltage", "Time", "None"}, *const sel[] = {"A", "B", "A+B"};
    int xy = FW_XY ? WHY(N_XY) : 0;               /* stock refuses the panel and the cursor page in XY mode */
    unsigned v, k = cur_kind();
    char *p = out;
    switch (row) {
    case M_METER:                                 /* the multimeter's reading on the scope screen, and its list (meter.c) */
#ifdef FW_TARGET_C06
        return sm_text(out, "n/a") | MV_GREY;     /* (c06: no meter of ours, the end of meter.c; the row opens nothing: sm_enter) */
#else
        return sm_text(out, meter_scope_show() ? "On >" : "Off >");
#endif
    case M_PANEL:                                 /* as the stock label: on is 1, and never in XY mode */
        return (FW_MEAS_PANEL == 1 && !xy ? MV_ON : MV_OFF) | xy;
    case M_ITEMS1:
    case M_ITEMS2:                                /* "3 >": how many are on, and that the row opens a list */
        v = 0;
        for (unsigned i = 0; i < I_ROWS; i++)
            v += FW_MEAS_ITEM(row - M_ITEMS1, i) != 0;
        if (v >= 10)
            *p++ = '1';
        *p++ = (char)('0' + v % 10u);
        return sm_text(p, " >");
    case M_CTYPE:
        v = FW_CUR_TYPE;
        return sm_text(out, type[v < 4 ? v : 3]) | xy;
    case M_CSEL:
        v = FW_CUR_SEL;
        return sm_text(out, sel[v < 3 ? v : 0]) | (xy ? xy : k == 2 ? MV_GREY : 0);
    case M_CA:
    case M_CB:
    case M_CAB:                                   /* the read-outs of the stock A / B / AB keys, made by the stock text routines */
        if (xy || k == 2)
            return sm_text(out, "-") | (xy ? xy : MV_GREY);
        v = row - M_CA;
        return sm_text(out, k ? fw_cursor_time_text(FW_CUR_TIME(v)) : fw_cursor_volt_text(FW_CUR_VOLT(v), FW_CUR_CH & 1));
    }
    return sm_text(out, "");
}

/* The arrows go to the cursors when the list is closed, as after the stock Cursor key (FUN_080412E8(2),
 * FUN_08039350): with the list over the right half of the plot, that is how a cursor is placed by eye. */
#if defined(FW_TARGET_C11) || defined(FW_TARGET_C06)
/* V11 (and V6, the same code): with the focus on the cursors, the stock arrow handler steps OWON's FFT when the last key
 * of the Measure menu's first page was its FFT key (2), Wave Calc when it was Wave Calc (3); the stock Cursor key leaves
 * 1 there. So does the patch wherever it gives the arrows to the cursors (tools/targets/c11.py / c06.py
 * STOCK_MEASURE_KEY0; c11_port.md 6). */
static void cursor_key0(void)
{
    if (FW_STOCK_MEASURE_KEY0 == 2 || FW_STOCK_MEASURE_KEY0 == 3)
        FW_STOCK_MEASURE_KEY0 = 1;
}
#else
#define cursor_key0() ((void)0)
#endif

static void cursor_focus(void)
{
    cursor_key0();
    FW_FOCUS = 2;
    fw_redraw_focus();
}

static void meas_change(unsigned row, int dir)
{
    unsigned v, k = cur_kind();
    if (FW_XY)                                    /* every row that changes something is refused in XY mode */
        return;
    switch (row) {
    case M_PANEL:                                 /* the stock key: on unless it is on */
        fw_meas_panel(FW_MEAS_PANEL != 1);
        fw_redraw_status();
        break;
    case M_CTYPE:                                 /* the stock type list (menu2_sub2_key); a voltage cursor only for a channel that is on */
        v = FW_CUR_TYPE;
        if (v > 3)
            v = 3;
        do
            v = (v + (dir > 0 ? 1u : 3u)) & 3u;
        while (v < 2 && !FW_CH_ON(v));
        FW_CUR_TYPE = (uint8_t)v;
        FW_CUR_MODE = (uint8_t)(v < 2 ? 0 : v - 1);
        if (v < 2) {
            FW_CUR_CH = (uint8_t)v;
            fw_cursor_rows(0);                    /* the values for that channel */
        }
        fw_redraw_status();
        if (v != 3)
            cursor_focus();
        break;
    case M_CSEL:                                  /* the stock A / B / AB keys: the cursor the arrows move */
        if (k == 2)
            break;
        v = FW_CUR_SEL;
        FW_CUR_SEL = (uint8_t)(((v < 3 ? v : 0) + (dir > 0 ? 1u : 2u)) % 3u);
        fw_redraw_status();
        cursor_focus();
        break;
    case M_CA:
    case M_CB:
    case M_CAB:                                   /* that cursor becomes the active one and moves: right = the stock up arrow (11) */
        if (k == 2)                               /* for the voltage lines, the stock right arrow (14) for the time lines */
            break;
        FW_CUR_SEL = (uint8_t)(row - M_CA);
        if (k)
            fw_cursor_cols(dir);
        else
            fw_cursor_rows(-dir);
        fw_redraw_status();
        cursor_focus();
        break;
    }
}

static const char *item_label(unsigned row)
{
    static const char *const n[I_ROWS] = {"Frequency", "Period", "Amplitude", "Minimum", "Maximum", "Peak-peak", "Mean", "RMS",
                                          "Rise time", "Fall time", "+ Pulse width", "- Pulse width"};
    return row < I_ROWS ? n[row] : "";
}

/* An item that is off cannot be switched on while 10 are (stock: "Limit Reached"). */
static int item_value(unsigned row, char *out)
{
    if (row >= I_ROWS)
        return sm_text(out, "");
    if (FW_MEAS_ITEM(FW_MEAS_SRC & 1, row))
        return MV_ON;
    return MV_OFF | (items_counted() >= 10 ? WHY(N_LIMIT) : 0);
}

static void item_change(unsigned row, int dir)
{
    int ch = FW_MEAS_SRC & 1;
    (void)dir;
    if (row >= I_ROWS || (!FW_MEAS_ITEM(ch, row) && items_counted() >= 10))
        return;
    FW_MEAS_SRC = (uint8_t)ch;                    /* the stock routine toggles the item of this channel */
    fw_meas_item((int)row);
    fw_redraw_status();
}

/* ---- Save (stock menu 4: Configure with Object, Save, Recall; Ref wave with Source, Object,
 * Display, Save; File with Type, File name, Source, Save; and on its first page our Decode menu) -- */

enum { S_DECODE, S_FTYPE, S_FNAME, S_FSRC, S_FSAVE, S_REFS, S_SLOT, S_SSAVE, S_RECALL, S_ROWS };
enum { R_SRC, R_SLOT, R_SAVE, R_SHOW1, R_ROWS = R_SHOW1 + 4 };
/* the actions left for the main loop (SM_ACT | action): of the Save list, and of the rows of the Service list */
enum { A_FILE = 1, A_SETUP, A_RECALL, A_REF, A_DEFAULTS, A_FACTORY, A_CAL, A_UPGRADE };

static unsigned pick4(int v)                      /* a selection byte with four choices; anything else is the first */
{
    return v >= 0 && v < 4 ? (unsigned)v : 0;
}

static unsigned step4(int v, int dir)
{
    return (pick4(v) + (dir > 0 ? 1u : 3u)) & 3u;
}

static int file_image(void)                       /* the file to save is an image (stock: 1), else a wave */
{
    return FW_FILE_TYPE == 1;
}

static const char *save_label(unsigned row)
{
    static const char *const n[S_ROWS] = {"Decode menu", "File type", "File name", "Wave source", "Save file", "References", "Setup slot",
                                          "Save setup", "Recall setup"};
    return row < S_ROWS ? n[row] : "";
}

static int save_value(unsigned row, char *out)
{
    int image = file_image();
    char *p = out;
    switch (row) {
    case S_DECODE:
    case S_FSAVE:
    case S_REFS:
    case S_SSAVE:
    case S_RECALL:
        return sm_text(out, ">");
    case S_FTYPE:
        return sm_text(out, image ? "Image" : "Wave");
    case S_FNAME:                                 /* the file on the drive: wave<n>.csv / image<n>.bmp */
        p = sm_put(p, image ? "image" : "wave");
        *p++ = (char)('1' + pick4(image ? FW_IMAGE_NAME : FW_WAVE_NAME));
        return sm_text(p, image ? ".bmp" : ".csv");
    case S_FSRC:                                  /* an image is the whole screen */
        return image ? sm_text(out, "-") | MV_GREY : sm_text(out, FW_WAVE_SRC == 1 ? "CH2" : "CH1");
    case S_SLOT:
        *p++ = 'S';
        *p++ = (char)('1' + pick4(FW_SETUP_SLOT));
        *p = 0;
        return MV_TEXT;
    }
    return sm_text(out, "");
}

/* The choices: the bytes the stock keys cycle. The rows with ">" are sm_enter's. */
static void save_change(unsigned row, int dir)
{
    switch (row) {
    case S_FTYPE:
        FW_FILE_TYPE = !file_image();
        break;
    case S_FNAME:
        if (file_image())
            FW_IMAGE_NAME = (uint8_t)step4(FW_IMAGE_NAME, dir);
        else
            FW_WAVE_NAME = (int8_t)step4(FW_WAVE_NAME, dir);
        break;
    case S_FSRC:
        if (!file_image())
            FW_WAVE_SRC = FW_WAVE_SRC != 1;
        break;
    case S_SLOT:
        FW_SETUP_SLOT = (uint8_t)step4(FW_SETUP_SLOT, dir);
        break;
    }
}

static const char *refs_label(unsigned row)
{
    static const char *const n[R_ROWS] = {"Source", "Slot", "Save reference", "Show R1", "Show R2", "Show R3", "Show R4"};
    return row < R_ROWS ? n[row] : "";
}

/* Why no reference can be saved right now (0 = it can): slot R4 holds the trace of an analysis
 * mode (see decode_r4_owner), or the channel to capture is off (stock: "Channel n is off"). */
static int ref_save_fixed(void)
{
    int src = FW_REF_SRC == 1;
    return pick4(FW_REF_SLOT) == 3 && decode_r4_owner() ? WHY(N_R4) : !FW_CH_ON(src) ? WHY(N_CH1_OFF + src) : 0;
}

static int refs_value(unsigned row, char *out)
{
    unsigned i = row - R_SHOW1;
    const char *owner;
    switch (row) {
    case R_SRC:
        return sm_text(out, FW_REF_SRC == 1 ? "CH2" : "CH1");
    case R_SLOT:
        out[0] = 'R';
        out[1] = (char)('1' + pick4(FW_REF_SLOT));
        out[2] = 0;
        return MV_TEXT;
    case R_SAVE:
        return sm_text(out, ">") | ref_save_fixed();
    }
    if (row >= R_ROWS)
        return sm_text(out, "");
    if (i == 3 && (owner = decode_r4_owner()) != 0)   /* R4 is the trace of that analysis mode */
        return sm_text(out, owner) | WHY(N_R4);
    if (FW_REF_VALID(i) != 1)                     /* nothing saved in the slot: nothing to show */
        return sm_text(out, "empty") | MV_GREY;
    return FW_REF_SHOWN(i) == 1 ? MV_ON : MV_OFF;
}

static void refs_change(unsigned row, int dir)
{
    unsigned i = row - R_SHOW1, v;
    switch (row) {
    case R_SRC:
        FW_REF_SRC = FW_REF_SRC != 1;
        return;
    case R_SLOT:                                  /* the stock key: the slot, and the firmware's own line about it */
        v = step4(FW_REF_SLOT, dir);
        FW_REF_SLOT = (int8_t)v;
        fw_ref_info((int)v);
        return;
    case R_SAVE:
        return;
    }
    if (row >= R_ROWS || (i == 3 && decode_r4_owner()) || FW_REF_VALID(i) != 1)
        return;
    FW_REF_SHOWN(i) = FW_REF_SHOWN(i) == 0;       /* the stock Display key, for this slot (the selected slot stays) */
    fw_ref_mask_update();
    fw_ref_redraw();
    fw_ref_info((int)pick4(FW_REF_SLOT));
}

/* ---- System (stock menu 5: Display, System, Default setting on page 1/2; USB, Default, Auto
 * Calibration on page 2/2; the Display page with Brightness, Backlight time, Menu Time, Turned on;
 * the System page with Language, Shutdown Time and, on its second page, About and Upgrade) -------- */

enum { SY_BRIGHT, SY_BACKLIGHT, SY_MENUTIME, SY_SHUTDOWN, SY_USB, SY_KEYS, SY_STYLE, SY_THEME, SY_MENUS, SY_ABOUT, SY_SERVICE, SY_METER, SY_STRIPS,
       SY_GRID, SY_ROWS };
enum { B_MODEL, B_SN, B_VER, B_SUM, B_BUILD, B_LANG, B_UPTIME, B_ROWS };
enum { V_DEFAULTS, V_FACTORY, V_CAL, V_UPGRADE, V_ROWS };     /* in the order of A_DEFAULTS .. A_UPGRADE */

static unsigned pick(unsigned v, unsigned count)  /* a setting byte with `count` choices; anything else is the first */
{
    return v < count ? v : 0;
}

static unsigned sys_theme(void)
{
    return theme_cur();
}

static char *sm_num(char *p, unsigned v, unsigned digits)     /* v in decimal, with at least `digits` digits */
{
    char t[10];
    unsigned n = 0;
    do
        t[n++] = (char)('0' + v % 10u);
    while ((v /= 10u) || n < digits);
    while (n)
        *p++ = t[--n];
    return p;
}

static const char *sys_label(unsigned row)
{
    static const char *const n[SY_ROWS] = {"Brightness", "Backlight", "Menu time", "Shutdown time", "USB", "Menu keys", "Menu style", "Theme", "Menus",
                                          "About", "Service", "Meter screen", "Screen memory", "Grid"};
    return row < SY_ROWS ? n[row] : "";
}

static int sys_value(unsigned row, char *out)
{
    static const char *const backlight[] = {"30s", "60s", "120s", "Unlimited"}, *const menutime[] = {"5s", "10s", "20s", "30s", "60s"};
    static const char *const shutdown[] = {"10 min", "30 min", "60 min", "Unlimited"};
    unsigned v;
    switch (row) {
    case SY_BRIGHT:
        v = FW_SET_BRIGHT;
        return sm_text(sm_num(out, ((v < 9 ? v : 9) + 1u) * 10u, 1), "%");
    case SY_BACKLIGHT:
        return sm_text(out, backlight[pick(FW_SET_BACKLIGHT, 4)]);
    case SY_MENUTIME:
        return sm_text(out, menutime[pick(FW_SET_MENUTIME, 5)]);
    case SY_SHUTDOWN:
        return sm_text(out, shutdown[pick(FW_SET_SHUTDOWN, 4)]);
    case SY_USB:                                   /* as a drive the scope takes no commands over USB: the row says so */
        return sm_text(out, FW_USB_HID == 1 ? "HID: commands" : "MSC: no commands");
    case SY_KEYS:                                  /* what the first press of Hori, CH and Trigger does (step 68) */
        return sm_text(out, sm_style() & STYLE_LIST ? "List first" : "Arrows first") | (FW_SET_MENUS == 1 ? WHY(N_NEEDLIST) : 0);
    case SY_STYLE:
        return sm_text(out, sm_style() & STYLE_FULL ? "Full" : "Side");
    case SY_THEME:
        return sm_text(out, theme_name(sys_theme()));
    case SY_GRID:
        return sm_text(out, theme_grid_name(theme_grid()));
    case SY_MENUS:
        return sm_text(out, FW_SET_MENUS == 1 ? "Stock" : "List");
    case SY_ABOUT:
    case SY_SERVICE:
        return sm_text(out, ">");
    case SY_METER:                                 /* the multimeter: the screen of meter.c, or the stock one */
#ifdef FW_TARGET_C06
        return sm_text(out, "Stock") | MV_GREY;    /* (c06: the stock one only, the end of meter.c; the row changes nothing) */
#else
        return sm_text(out, FW_SET_METER == 1 ? "Stock" : "New");
#endif
    case SY_STRIPS:                                /* the scope screen drawn in strips (strips.c): value 2 of the Menus byte */
        return sm_text(out, FW_SET_MENUS == 2 ? "Strips" : "Full") | (FW_SET_MENUS == 1 ? WHY(N_NEEDLIST) : 0);
    }
    return sm_text(out, "");
}

static unsigned step_of(unsigned v, int dir, unsigned count)
{
    return (pick(v, count) + (dir > 0 ? 1u : count - 1u)) % count;
}

/* The byte the stock key cycles, then the routine the stock handler calls for it (menu5_sub1_key
 * 0x08022604, menu5_sub0_key 0x080224DC); the index bytes are in range before a stock routine reads
 * its table with them. The rows About and Service are sm_enter's. */
static void sys_change(unsigned row, int dir)
{
    unsigned v;
    switch (row) {
    case SY_BRIGHT:                                /* in steps of 10 % between the stock ends (the stock key runs round) */
        v = FW_SET_BRIGHT;
        if (v > 9)
            v = 9;
        if (dir > 0 ? v >= 9 : v == 0)
            break;
        v = dir > 0 ? v + 1u : v - 1u;
        FW_SET_BRIGHT = (uint8_t)v;
        fw_brightness((v + 1u) * 10u);
        break;
    case SY_BACKLIGHT:
        FW_SET_BACKLIGHT = (uint8_t)step_of(FW_SET_BACKLIGHT, dir, 4);
        fw_backlight_load();
        break;
    case SY_MENUTIME:
        FW_SET_MENUTIME = (uint8_t)step_of(FW_SET_MENUTIME, dir, 5);
        fw_menutime_load();
        break;
    case SY_SHUTDOWN:
        FW_SET_SHUTDOWN = (uint8_t)step_of(FW_SET_SHUTDOWN, dir, 4);
        fw_shutdown_load();
        break;
    case SY_USB:                                   /* (to the drive: only by a key of the scope, sm_list_key) */
        FW_USB_HID = FW_USB_HID != 1;
        fw_usb_apply();
        break;
    case SY_KEYS:
        FW_SET_STYLE = (uint8_t)(sm_style() ^ STYLE_LIST);
        break;
    case SY_STYLE:                                 /* our own three: the bytes the Decode list has too (decode_ui.c) */
        FW_SET_STYLE = (uint8_t)(sm_style() ^ STYLE_FULL);
        break;
    case SY_THEME:
        v = theme_step(sys_theme(), dir);         /* the built-in ones, then the own slots that hold a theme */
        theme_set(v);
        if (!v)
            theme_write(0);                       /* back to the stock colours: written once, here */
        break;
    case SY_GRID:                                  /* the plot's grid: Normal / Dim / Off / Bright (theme.c) */
        theme_grid_set((theme_grid() + (dir > 0 ? 1u : GRID_COUNT - 1u)) % GRID_COUNT);
        break;
    case SY_MENUS:
        FW_SET_MENUS = FW_SET_MENUS != 1;
        break;
    case SY_METER:                                 /* kept in the stock settings: 1 = Stock, anything else = New (0: its options at their defaults) */
#ifndef FW_TARGET_C06                              /* (c06: no meter screen of ours: the byte is left as it is) */
        FW_SET_METER = FW_SET_METER != 1;
#endif
        break;
    case SY_STRIPS:                                /* Full <-> Strips; with Menus = Stock (1) the row is greyed and the byte stays */
        if (FW_SET_MENUS != 1)
            FW_SET_MENUS = FW_SET_MENUS == 2 ? 0 : 2;
        break;
    }
}

static const char *about_label(unsigned row)
{
    static const char *const n[B_ROWS] = {"Model", "SN", "Ver", "Checksum", "Build", "Language", "Turned on"};
    return row < B_ROWS ? n[row] : "";
}

/* The four lines of the stock About popup, read where FUN_080276A4 reads them; our build (the
 * build= of `:DECode?`); the language, which is no setting any more; and the stock "Turned on"
 * read-out of the Display page, "%02dh:%02dm" of the tick (FUN_08042A28). */
static int about_value(unsigned row, char *out)
{
    const char *s;
    char *p = out;
    uint32_t v;
    switch (row) {
    case B_MODEL:
        return sm_text(out, FW_ABOUT_MODEL);
    case B_SN:
        return sm_text(out, FW_ABOUT_SN);
    case B_VER:
        return sm_text(out, FW_ABOUT_VER);
    case B_SUM:
        s = FW_ABOUT_SUM_TEXT;
        if (s)
            return sm_text(out, s);
        v = FW_ABOUT_SUM;
        for (int i = 28; i >= 0; i -= 4)
            *p++ = "0123456789abcdef"[v >> i & 15u];
        *p = 0;
        return MV_TEXT;
    case B_BUILD:
        return sm_text(out, SM_STR(BUILD_ID));
    case B_LANG:
        return sm_text(out, "English");
    case B_UPTIME:
        v = FW_MS / 1000u;
        p = sm_num(p, v / 3600u, 2);
        *p++ = 'h';
        *p++ = ':';
        p = sm_num(p, v % 3600u / 60u, 2);
        *p++ = 'm';
        *p = 0;
        return MV_TEXT;
    }
    return sm_text(out, "");
}

/* What each action costs is in its row; the key handling is all in sm_list_key (svc_step). */
static const char *svc_label(unsigned row)
{
    static const char *const n[V_ROWS] = {"Default setting: resets all settings", "Factory reset: drive, calibration lost",
                                          "Auto calibration: replaces calibration", "Upgrade: USB off, installs at restart"};
    return row < V_ROWS ? n[row] : "";
}

static int svc_value(unsigned row, char *out)
{
    /* In multimeter mode none of the four: the three stock confirmations are reached through the
     * scope's key handler (act_confirm), and the stock bar would have to stay hidden for Upgrade while
     * the meter screen hands the passes back. Holding System still arms an update there. */
    return sm_text(out, row < V_ROWS ? ">" : "") | (FW_MODE != 0 && row < V_ROWS ? WHY(N_SCOPE) : 0);
}

static void no_change(unsigned row, int dir)      /* About: nothing to change. Service: never through here */
{
    (void)row;
    (void)dir;
}

/* ---- the line on the bottom edge that stands in for a stock popup (see the top of the file) ---- */

enum { PM_NONE, PM_TIMED, PM_KEY };               /* P.mode: no message; one that ends at P.until; one that waits for a key */
#define P_MAX16 190u                              /* the most a message can have left, in 16 ms: the 3 s of FUN_0801AFE4 and a little */
/* Four bytes outside the state block of decode_ui.c, which is full. They are not zeroed at
 * power-on: decode_ui.c calls sm_reset when it sets its block up, and popup_poll drops whatever
 * this file cannot have written. */
static struct {
    uint16_t until;                               /* FW_MS / 16 at which a timed message ends */
    uint8_t  id;                                  /* the stock popup it stands in for */
    uint8_t  mode : 2;
    uint8_t  skips : 2;                           /* frames in a row that were not flushed (sm_frame) */
    uint8_t  key : 2;                             /* a menu key that is held down (hold_tick) */
    uint8_t  held : 2;                            /* HOLD_* */
} P;

/* Which stock popups go on the line: their one string (stock_menus.md 1.6, FUN_0801B044), or
 * POP_LEGEND for the three arrow legends, which have a text of ours; for a value popup 0x20..0x24
 * the name of the quantity. 0 = this popup stays the stock firmware's: the confirmations 1, 4, 6
 * and what the guarded actions report (2, 3, 5, 7), About (0x11), the popups of the other modes
 * and of the power key, and any id that is none. */
#define POP_LEGEND 1
#define POP_QUICK  2                              /* the four names of F1..F4 with no list open (quick_key): P.id = POP_QUICK_ID, no stock popup */
#define POP_QUICK_ID 0x7Eu
#define QUICK_MS 3000u                            /* how long they show (the longest a message on the line can last: P_MAX16) */
static unsigned popup_kind(unsigned id)
{
    if (id == POP_QUICK_ID)
        return POP_QUICK;
    /* (ids and string numbers as a05 has them: FW_POP gives this image's id, FW_STR its string; fw_port.h) */
#define POP_(id, sid) [FW_POP(id)] = sid
    static const uint8_t str[FW_POP(0x27) + 1] = {
        POP_(0x00, 0x89), POP_(0x08, 0x95), POP_(0x0A, 0x96), POP_(0x0B, 0x9B), POP_(0x0C, 0x9C), POP_(0x0D, 0x9D), POP_(0x0E, 0x9E), POP_(0x0F, 0x9F),
        POP_(0x10, 0xA0), POP_(0x14, 0x18), POP_(0x15, 0xA5), POP_(0x16, 0xA6), [0x17] = POP_LEGEND, [0x18] = POP_LEGEND, [0x19] = POP_LEGEND,
        POP_(0x1C, 0xB3), POP_(0x1D, 0xB5), POP_(0x20, 0xAA), POP_(0x21, 0xA9), POP_(0x22, 0xAC), POP_(0x23, 0xAB), POP_(0x24, 0xAE), POP_(0x25, 0x97),
        POP_(0x26, 0x9A), POP_(0x27, 0x99)};
#undef POP_
    return id < sizeof str ? str[id] : 0;
}

static uint16_t now16(void)
{
    return (uint16_t)(FW_MS >> 4);
}

/* Stock popups go on the line: the lists are on and none is open, of ours or the Decode list. */
static int popup_on(const menu_state_t *st)
{
    return sm_on() && !(st->flags & MENU_OPEN);
}

static void popup_end(void)
{
    if (P.mode) {
        P.mode = PM_NONE;
        fw_redraw_wave();
    }
}

/* The stock popup that is up becomes the message on the line, for the time its countdown had left
 * (a popup that waits for a key has 10000000 ms), and is taken off: nothing else keeps the stock
 * renderer from drawing it. */
static void popup_take(void)
{
    uint32_t ms = FW_POPUP_MS;
    P.id = FW_POPUP_ID;
    P.mode = ms > 3000u ? PM_KEY : PM_TIMED;
    P.until = (uint16_t)(now16() + ms / 16u + 1u);
    fw_popup_clear();
    fw_redraw_wave();
}

static void popup_poll(const menu_state_t *st)
{
    if (!popup_on(st)) {                          /* a list has opened (its notice does the talking), the lists are off, another mode */
        popup_end();
        return;
    }
    if (FW_POPUP_ON == 1 && popup_kind(FW_POPUP_ID)) {
        popup_take();
        return;
    }
    /* over when its time is; and so is anything in the four bytes that was not put there by popup_take */
    if (P.mode > PM_KEY || (P.mode && !popup_kind(P.id)) || (P.mode == PM_TIMED && (uint16_t)(P.until - now16() - 1u) >= P_MAX16))
        popup_end();
}

/* After a stock routine that an action of ours has called, with no list open: what it had to say
 * goes on the line. Needs nothing of the caller, and returns 1, so that sm_run_pending can end in a
 * jump to it and keeps nothing on the stack while the stock routine runs. */
static __attribute__((noipa)) int popup_after(void)
{
    if (sm_on() && FW_POPUP_ON == 1 && popup_kind(FW_POPUP_ID))
        popup_take();
    return 1;
}

static char *line_put(char *p, const char *end, const char *s)   /* as much of s as fits */
{
    while (*s && p < end)
        *p++ = *s++;
    return p;
}

/* ---- F1..F4 with no list open (step 62; issues 8 and 9; the keys as the user chose them 2026-12-14) ----
 * The soft keys did nothing on the plain scope screen, and the way to the time base or a cursor was a menu key, a list
 * over the plot, and Back. Now:
 *   F1  the cursor type, as the Measure list's Cursor row steps it: off, CH1 voltage, CH2 voltage, time. With cursors
 *       on the arrows move them (FW_FOCUS = 2); switched off, the arrows go back to the time base.
 *   F2  Time: the arrows change the time base and the horizontal position (the stock focus byte FW_FOCUS = 3; the
 *       channels have the CH key for this, the trigger level the Trigger key).
 *   F3  nothing.
 *   F4  the trigger sweep, stepped as the Trigger list's Sweep row steps it: Auto, Normal, Single, Auto (step 67, issue
 *       8: "the most common trigger types are Auto and Normal"; first it was Single and back to Auto). Single arms one
 *       capture; Run/Stop arms the next one, as always in that sweep. The name is the sweep as it is.
 * The four names show on the bottom edge line for QUICK_MS, with what the arrows act on marked (Time, or the cursor);
 * an arrow's value then takes the line, as after any arrow. Not in XY mode (the stock firmware refuses cursors and the
 * panel there).
 *
 * Step 64 (issue 8, the answer to step 62: "a big reason for using cursors is seeing the actual voltage/time values";
 * the keys as the user chose them 2026-12-14, mockup A): while cursors are on, the line holds the cursor bar instead
 * (cbar_draw): the type and the three readings A, B and their difference, each above the key that belongs to it, and
 * it stays. The keys are then the bar's:
 *   F1  the cursor type, stepped (CH1, CH2, time, off). At off the four names above show for QUICK_MS, as before.
 *   F2 / F3 / F4  the arrows move cursor A / cursor B / both; the one they move is marked on the bar.
 * A message on the line (an arrow's value, a stock message) covers the bar while it lasts.
 *
 * Step 71 (issue 8, 2026-12-17): the cursor type is F1's with cursors off too. In steps 62 to 70 it was on F2 there and
 * Time on F1, so that stepping from CH2 to CH1 was F1, F1, F2. And Back with cursors on and no list open (sm_menu_key)
 * switches them off whatever their type; F1 then brings that type back (sm_cur; RAM2, so nothing is remembered over a
 * restart). Switched off by F1 itself they start with CH1 again. */
static int cbar_on(void)
{
    return FW_MODE == 0 && !FW_XY && cur_kind() != 2;
}

static __attribute__((noinline)) void cbar_draw(uint8_t *fb, int y)
{
    static const char tag[3] = {'A', 'B', 'd'};
    unsigned k = cur_kind(), on = FW_FOCUS == 2 && FW_CUR_SEL < 3 ? FW_CUR_SEL + 1u : 9u;
    char cell[14];
    menu_fill(fb, 4, y - 1, 312, 14, 2);
    fw_draw_text(8, y, k ? "Cur Time" : (FW_CUR_CH & 1) ? "Cur CH2" : "Cur CH1", 0, 1, 0, fb);
    for (unsigned i = 0; i < 3; i++) {
        const char *v = k ? fw_cursor_time_text(FW_CUR_TIME(i)) : fw_cursor_volt_text(FW_CUR_VOLT(i), FW_CUR_CH & 1);
        cell[0] = tag[i];
        cell[1] = ':';
        *line_put(cell + 2, cell + sizeof cell - 1, v) = 0;
        if (i + 1 == on)
            menu_fill(fb, 82 + 78 * (int)i, y - 1, 77, 14, 1);
        fw_draw_text(84 + 78 * (int)i, y, cell, 0, i + 1 == on ? 2 : 1, 0, fb);
    }
}

static void quick_draw(uint8_t *fb, int y)
{
    static const char *const sweep[3] = {"Trg Auto", "Trg Normal", "Trg Single"};
    const char *name[4] = {"Cur. off", "Time", "-", sweep[FW_TRIG_SWEEP < 3 ? FW_TRIG_SWEEP : 0]};
    unsigned on = FW_FOCUS == 3 ? 1u : 9u;        /* (with cursors on the line has their bar: these names are never up then) */
    menu_fill(fb, 4, y - 1, 312, 14, 2);
    for (unsigned k = 0; k < 4; k++) {
        if (k == on)
            menu_fill(fb, 4 + 78 * (int)k, y - 1, 77, 14, 1);
        fw_draw_text(8 + 78 * (int)k, y, name[k], 0, k == on ? 2 : 1, 0, fb);
    }
}

static void quick_key(int key)                    /* F1..F4; KEY_BACK only with cursors on */
{
    int cursors = cbar_on();                      /* the bar is up: the keys are its four parts */
    if (key == 1 || key == KEY_BACK) {            /* the cursor type (meas_change gives the arrows to the cursors when it switches them on) */
        unsigned was = sm_cur;
        sm_cur = 0;
        if (key != 1) {
            sm_cur = (uint8_t)(FW_CUR_TYPE + 1u);
            FW_CUR_TYPE = 2;                      /* (time: the step from there is off) */
        } else if (!cursors && was) {
            FW_CUR_TYPE = (uint8_t)((was - 2u) & 3u);   /* (the type before it: the step from there is the one that was on, or the next if its channel is off now) */
        }
        meas_change(M_CTYPE, 1);
        if (cur_kind() == 2)
            FW_FOCUS = 3;
        else if (cursors) {
            cursor_key0();                        /* (V11 and V6 only: see cursor_key0) */
            FW_FOCUS = 2;
        }
    } else if (cursors) {                         /* F2 / F3 / F4: cursor A, cursor B, both */
        FW_CUR_SEL = (uint8_t)(key - 2);
        cursor_key0();
        FW_FOCUS = 2;
    } else if (key == 2) {
        FW_FOCUS = 3;
    } else if (key == 4) {
        trig_change(T_SWEEP, 1);
    }
    fw_redraw_focus();
    fw_redraw_status();
    if (cbar_on()) {                              /* the bar says it all, and stays */
        if (P.mode && P.id == POP_QUICK_ID)
            P.mode = PM_NONE;
    } else {
        P.id = POP_QUICK_ID;
        P.mode = PM_TIMED;
        P.until = (uint16_t)(now16() + QUICK_MS / 16u);
    }
    fw_redraw_wave();
}

/* The message, as one line: the stock string; for a value popup and for the arrow legend of Hori, CH and Trigger the
 * same line (step 68): what is on the arrows, with the values from the stock text routines the rows of the lists use,
 * and which arrows change it when they are its own right now (a chord changes a position whoever has the arrows);
 * the two lines of "Restart the machine / to start
 * the upgrade" joined. On the black backing of the status line of decode_ui.c (rows y - 1 .. y + 12,
 * pixels 4 .. 315), in its font and colour. */
static __attribute__((noinline)) void popup_draw(uint8_t *fb, int y)
{
    char line[56], *p = line;
    const char *end = line + sizeof line - 1, *v;
    unsigned id = P.id, sid = popup_kind(id), i;
    if (sid == POP_QUICK) {
        quick_draw(fb, y);
        return;
    }
    switch (id) {
    default:
        p = line_put(p, end, FW_STR(sid));
        break;
    case FW_POP(0x1C):
        p = line_put(line_put(line_put(p, end, FW_STR(sid)), end, " "), end, FW_STR(0xB4));
        break;
    case 0x17:                                    /* the selected channel: its position, and V/div */
    case FW_POP(0x20):
    case FW_POP(0x21):
        p = line_put(p, end, ch_sel() ? "CH2" : "CH1");
        if (!FW_CH_ON(ch_sel())) {                /* (only after a tap of CH: menu_tap) */
            p = line_put(p, end, " is off   hold CH: its list");
            break;
        }
        p = line_put(p, end, FW_FOCUS == 1 ? "  ^v Position " : "  Position ");
        sm_divisions(p, FW_CH_POS(ch_sel()));     /* (written in place: at most MENU_VALUE_MAX, and the line is empty but for the name) */
        while (*p)
            p++;
        p = line_put(line_put(p, end, FW_FOCUS == 1 ? "   <> V/div " : "   V/div "), end, fw_ch_vdiv_text(ch_sel()));
        break;
    case 0x18:                                    /* the time base and the horizontal position ("T:1.200ms" without its "T:") */
    case FW_POP(0x22):
    case FW_POP(0x23):
        i = FW_TB_IDX;
        v = i < FW_TB_COUNT ? FW_TB_TEXT(i) : 0;
        p = line_put(line_put(p, end, FW_FOCUS == 3 ? "^v Timebase " : "Timebase "), end, v ? v : "-");
        v = fw_hpos_text();
        if (v[0] == 'T' && v[1] == ':')
            v += 2;
        p = line_put(line_put(p, end, FW_FOCUS == 3 ? "   <> Position " : "   Position "), end, v);
        break;
    case 0x19:
    case FW_POP(0x24):
        p = line_put(line_put(p, end, FW_FOCUS == 0 ? "^v Trigger level " : "Trigger level "), end, fw_trig_level_text());
        break;
    }
    *p = 0;
    menu_fill(fb, 4, y - 1, 312, 14, 2);
    fw_draw_text(8, y, line, 0, 1, 0, fb);
}

int sm_frame(const menu_state_t *st, uint8_t *fb, int y)
{
    int on = popup_on(st);
    if (on && FW_POPUP_ON == 1 && popup_kind(FW_POPUP_ID)) {
        /* The stock renderer has drawn this popup into the frame that is about to be flushed
         * (raised after our last look and before the display task, or by a stock routine that
         * draws a frame itself). It is taken over here; this frame is not shown, and the next one
         * - the plot is flagged for redraw - has the line instead. At most three frames in a row
         * are held back, whatever raises popups: the screen never stands still. */
        popup_take();
        if (P.skips < 3) {
            P.skips++;
            return 1;
        }
    }
    P.skips = 0;
    if (on && P.mode && P.mode <= PM_KEY && popup_kind(P.id))
        popup_draw(fb, y);
    else if (on && cbar_on())
        cbar_draw(fb, y);
    return 0;
}

/* sm_frame for strips, in two steps. There the stock renderer runs after us: a stock popup is taken
 * over before it is drawn (no frame has to be held back), and the line is drawn into every strip. */
void sm_take(const menu_state_t *st)
{
    if (popup_on(st) && FW_POPUP_ON == 1 && popup_kind(FW_POPUP_ID))
        popup_take();
    P.skips = 0;
}

void sm_line(const menu_state_t *st, uint8_t *fb, int y)
{
    if (!popup_on(st))
        return;
    if (P.mode && P.mode <= PM_KEY && popup_kind(P.id))
        popup_draw(fb, y);
    else if (cbar_on())
        cbar_draw(fb, y);
}

void sm_reset(void)
{
    P.mode = PM_NONE;
    P.skips = 0;
    P.key = P.held = 0;
}

/* ---- the actions of the Save list and the Service list, run from the main loop --------------- */

/* Save file, an image: the stock sequence of menu4_sub1_key (0x0801CAB0..): a frame without the
 * menu, the screen to the file, "Image saved", a frame. */
static __attribute__((noinline)) void act_image(void)
{
    /* The name is made here and handed to the stock writer. The stock wrapper FUN_0803C3B0(n) makes "1:/image<n>.bmp"
     * in a 16-byte buffer and then appends another 16-byte buffer of its stack that nothing has set (strcat). In the
     * stock menu's call that buffer happens to start with a 0; reached from here it does not: the writer got
     * "1:/image1.bmp\xD2+" (emulator, analysis/csv_bug/emu_image2.py), no file was written, and "Image saved"
     * followed all the same. Found on the scope 2026-12-14: no image1.bmp after a save from the Save list. */
    static const char name[] = "1:/image1.bmp";
    char path[sizeof name];
    for (unsigned i = 0; i < sizeof name; i++)
        path[i] = name[i];
    path[8] = (char)('1' + pick4(FW_IMAGE_NAME));
    fw_menu_showhide(0);
    strip_force();                                /* with strips: this frame, without the list, really goes to the screen */
    fw_display(1);
    fw_image_write(path);
    fw_popup(FW_POP(10), 1);
    popup_after();                                /* (on the bottom line in the frame that follows) */
    fw_display(1);
}

/* Recall setup: the stock recall FUN_080403A4 step for step - the file into the scratch buffer,
 * "No saved setting" if there is none, the checksum, the block copied over the settings, the four
 * routines that apply it, the menu off, "Recall successful", a full redraw - except for its last
 * branch. With a file that cannot be read or has a wrong checksum the stock routine resets every
 * setting to its default (FUN_08030468) before it says "Recall failed"; here only the message
 * follows and nothing is changed. That is why the stock routine itself is not called. */
static __attribute__((noinline)) void act_recall(void)
{
    static const char name[] = "1:/system/S1.bin";
    char path[sizeof name];
    uint8_t *buf = fw_get_buffer(0);
    int r;
    for (unsigned i = 0; i < sizeof name; i++)
        path[i] = name[i];
    path[11] = (char)('1' + pick4(FW_SETUP_SLOT));
    r = fw_file_read(path, buf, FW_SETTINGS_N);
    if (r == 4) {
        fw_popup(FW_POP(0x0F), 1);
        return;
    }
    if (r == 0) {
        const uint8_t *c = buf + FW_SETTINGS_N - 4;       /* (the buffer is not word aligned) */
        uint32_t sum = c[0] | (uint32_t)c[1] << 8 | (uint32_t)c[2] << 16 | (uint32_t)c[3] << 24;
        if (fw_crc16(buf, FW_SETTINGS_N - 4) == sum) {
            for (unsigned i = 0; i < FW_SETTINGS_N; i++)
                FW_SETTINGS[i] = buf[i];
            fw_recall_chan();
            fw_recall_hori();
            fw_recall_trig();
            fw_recall_meas();
            fw_menu_showhide(0);
            fw_popup(FW_POP(0x0D), 1);
            fw_redraw_wave();
            return;
        }
    }
    fw_popup(FW_POP(0x0C), 1);
}

/* The actions of the Service list: what the second press of the right arrow asked for.
 * Default setting, Factory reset, Auto calibration: the STOCK confirmation, started the stock way.
 * The stock System menu is put on its first sub-page and on the page that has the action
 * (FUN_080412F4 / FUN_08041318, which the stock keys use), the stock System key shows its bar
 * (scope_key_handler case 9: FUN_0801067C(5), menu_open(5), so the soft keys are enabled), and the
 * soft key of the action is pressed once through the stock handler: menu5_sub0_key raises the
 * popup and stores the confirmation it now waits for. That is all: the routine runs when the stock
 * key task gets that soft key again (sm_list_key lets only a key of the scope through), or never.
 * Upgrade (in sm_run_pending, so that the stock routine has the least of our stack under it): what
 * holding System for 3.5 s does, and the message of the stock Upgrade key.
 * All four only with the System menu current, its bar hidden and no confirmation waiting, as the
 * list left it (svc_ready). */
static int svc_ready(void)
{
    return FW_MENU_CUR == 5 && !FW_MENU_VISIBLE && !(FW_CONFIRM & 1);
}

static __attribute__((noinline)) void act_confirm(unsigned act)
{
    fw_menu_page(0);
    fw_menu_subpage(0);
    fw_menu_page(act != A_DEFAULTS);              /* 1/2: Default setting on F3; 2/2: Default on F2, Auto Calibration on F3 */
    fw_scope_key(KEY_SYSTEM);
    /* (with a confirmation already waiting the same soft key would be its second press) */
    if (FW_MENU_CUR == 5 && FW_MENU_VISIBLE == 1 && !(FW_CONFIRM & 1))
        fw_scope_key(act == A_FACTORY ? 2 : 3);
}

/* The selection bytes are put in range first: the stock routines index their name tables with them. */
int sm_run_pending(menu_state_t *st)
{
    unsigned act = st->sel;
    if ((st->flags & MENU_OPEN) || !(act & SM_ACT))
        return 0;
    st->sel = 0;                                  /* once, whatever becomes of it */
    if (st->top != SM_HELD || !((act & 0x7Fu) >= A_DEFAULTS ? sm_sys() : sm_on()))   /* not left by an action row, or the lists are off by now */
        return 0;
    switch (act & 0x7Fu) {
    case A_FILE:
        if (file_image()) {
            act_image();
            break;
        }
        FW_WAVE_NAME = (int8_t)pick4(FW_WAVE_NAME);
        /* The stock routine raises "Saving waveform..." and draws a frame itself, which sm_frame
         * holds back: so the message is put on the line, and that shown, before it starts. */
        P.id = 8;
        P.mode = PM_KEY;
        fw_display(1);
        fw_wave_save(FW_WAVE_NAME, FW_WAVE_SRC == 1);
        /* The save read the whole record and, stopped, the stock routine leaves that read's window in the FPGA: the
         * stopped screen then shows the record's first samples. Put the display window back, as decode_ui.c
         * readout_done does (step 59). A running scope was re-armed by the stock routine. */
        if (fw_is_stopped()) {
            fw_acq_apply(1);
            fw_redraw_wave();
        }
        break;
    case A_SETUP:
        FW_SETUP_SLOT = (uint8_t)pick4(FW_SETUP_SLOT);
        fw_setup_save();
        break;
    case A_RECALL:
        act_recall();
        break;
    case A_REF:
        if (ref_save_fixed())
            return 0;
        FW_REF_SRC = FW_REF_SRC == 1;
        FW_REF_SLOT = (int8_t)pick4(FW_REF_SLOT);
        fw_ref_save();
        fw_ref_redraw();                          /* (as the stock handler does after it) */
        break;
    case A_DEFAULTS:
    case A_FACTORY:
    case A_CAL:
        if (!svc_ready())
            return 0;
        act_confirm(act & 0x7Fu);
        break;
    case A_UPGRADE:
        if (!svc_ready())
            return 0;
        fw_update_arm();
        fw_popup(FW_POP(0x1C), 1);
        break;
    default:
        return 0;
    }
    return popup_after();                         /* what the stock routine had to say: on the bottom line from the next frame on */
}

/* ---- the lists and their keys -------------------------------------------------------------- */

static const menu_def_t LISTS[12] = {
    {"TRIGGER", T_ROWS, trig_label, trig_value, trig_change},
    {"CH1", C_ROWS, ch_label, ch_value, ch_change},
    {"CH2", C_ROWS, ch_label, ch_value, ch_change},
    {"HORIZONTAL", H_ROWS, hori_label, hori_value, hori_change},
    {"MEASURE", M_ROWS, meas_label, meas_value, meas_change},
    {"ITEMS CH1", I_ROWS, item_label, item_value, item_change},
    {"ITEMS CH2", I_ROWS, item_label, item_value, item_change},
    {"SAVE", S_ROWS, save_label, save_value, save_change},
    {"REFERENCES", R_ROWS, refs_label, refs_value, refs_change},
    {"SYSTEM", SY_ROWS, sys_label, sys_value, sys_change},
    {"ABOUT", B_ROWS, about_label, about_value, no_change},
    {"SERVICE", V_ROWS, svc_label, svc_value, no_change},
};

const menu_def_t *sm_def(unsigned list)
{
    static const uint8_t first[16] = {0, 0, 1, 3, 4, 5, 0, 7, 8, 9, 10, 11, 0, 0, 0, 0};
    unsigned i = first[list & 15u];
    if (list == SM_METER)
        return meter_scope_menu();             /* (its rows follow the sensor and the alarm: meter.c) */
    if (list == SM_CHANNEL)
        i += (unsigned)ch_sel();
    else if (list == SM_ITEMS)
        i += FW_MEAS_SRC & 1u;
    return &LISTS[i];
}

/* A held left / right arrow repeats on the rows whose quantity repeats on the stock arrows: level,
 * the positions and the cursors (accelerating), the time base, the user ratio's digit. Everywhere
 * else - a choice, a switch, an action, V/div (stock: no repeat) - a press is one step however long. */
static int row_repeats(unsigned id, unsigned row)
{
    switch (id) {
    case SM_TRIGGER:
        return row_of(id, row) == T_LEVEL;
    case SM_CHANNEL:
        row = row_of(id, row);
        return row == C_POS || row == C_USER;
    case SM_HORI:
        row = row_of(id, row);
        return row == H_TIME || row == H_POS;
    case SM_MEASURE:
        return row >= M_CA && row <= M_CAB;
    }
    return 0;
}

/* The list goes. Its two row bytes go to 0 with it: while no list is open they mean something else
 * (scope_lists.h), which only sm_enter may set. */
static void sm_close(menu_state_t *st)
{
    st->flags &= (uint8_t)~(MENU_OPEN | SM_BITS);
    st->sel = st->top = 0;
    fw_redraw_wave();
}

static void sm_goto(menu_state_t *st, unsigned list, unsigned row)    /* another list in place of the open one, row in view */
{
    st->flags = (uint8_t)(MENU_OPEN | list << SM_SHIFT);
    st->sel = (uint8_t)row;
    st->top = (uint8_t)(row >= MENU_VISIBLE_ROWS ? row - (MENU_VISIBLE_ROWS - 1) : 0);
}

/* A stock popup is up while a list is shown: off with it, and its message into the title line.
 * The arrow legends (0x17..0x19), the value popups (0x20..0x24) and anything else are only taken
 * off. */
static void sm_popups(menu_state_t *st)
{
    unsigned id, n;
    if (FW_POPUP_ON != 1 || !sm_shown(st) || FW_MODE != 0)   /* (multimeter mode: its popups are the meter screen's banners) */
        return;
    id = FW_POPUP_ID;
    n = SM_LIST(st) >= SM_SYSTEM || SM_LIST(st) == SM_METER ? N_NONE :     /* (the System lists and MULTIMETER have notices of their own) */
        id == FW_POP(0) ? N_LIMIT : id == FW_POP(0x10) ? N_STOPPED : id == FW_POP(0x14) || id == FW_POP(0x1D) ? N_XY :
        id == FW_POP(0x15) ? N_CH1_OFF : id == FW_POP(0x16) ? N_CH2_OFF : id == FW_POP(10) ? N_IMAGE : N_NONE;
    fw_popup_clear();
    if (n)
        set_note(st, n);
    fw_redraw_wave();
}

/* A row of the Service list that has had its first press: after ARM_MIN_MS without a key it may
 * have the second, after ARM_MAX_MS it is as it was. The time since the last key is what the stock
 * Menu Time countdown has lost: the key task reloads it on every key - on every pass while an arrow
 * is held down, so the count starts when the first press is let go. A second press that comes
 * sooner (a contact that bounces, a double press of one push) is a first press again. */
#define ARM_MIN_MS 300u
#define ARM_MAX_MS 4000u
static void svc_tick(menu_state_t *st)
{
    unsigned note = SM_NOTE(st);
    uint32_t idle;
    if (sm_shown(st) != SM_SERVICE || (note != N_ARMING && note != N_ARMED))
        return;
    idle = FW_MENU_RELOAD - FW_MENU_TIMER;
    if (idle >= ARM_MAX_MS) {
        set_note(st, N_NONE);
        fw_redraw_wave();
    } else if (idle >= ARM_MIN_MS) {
        set_note(st, N_ARMED);
    }
}

/* 1 = a tap of this list's key gives the arrows to the trace (see HOLD_MS above) */
static int arrows_first(unsigned list)
{
    return list - SM_TRIGGER <= SM_HORI - SM_TRIGGER && !(sm_style() & STYLE_LIST);
}

static unsigned hold_list(int key)                /* the list of one of the three keys, 0 = another key */
{
    unsigned list = key_list(key);
    return list <= SM_HORI ? list : 0;
}

void sm_hold_next(int key)
{
    if (hold_list(key) && sm_on() && !(FW_CONFIRM & 1)) {
        P.key = hold_list(key) & 3u;
        P.held = HOLD_OPEN;
    }
}

/* Main loop, every pass: a menu key that has been down for HOLD_MS. The latch holds it from the first scan that sees it to
 * the one that hands it on, and is empty for a pass between two presses. */
static void hold_tick(const menu_state_t *st)
{
    int k = FW_KEY_LATCH;
    unsigned list = hold_list(k);
    uint8_t now = (uint8_t)(FW_MS >> 5);
    if (P.held == HOLD_OPEN && FW_KEY_REMOTE)     /* on its way to the key task */
        return;
    if (list != P.key) {
        P.key = list & 3u;
        P.held = HOLD_NO;
        sm_since = now;
        return;
    }
    if (P.held || !arrows_first(list) || !sm_on() || (uint8_t)(now - sm_since) < HOLD_MS / 32u || !key_real(k) ||
        (unsigned)sm_shown(st) == list || (FW_CONFIRM & 1) || FW_KEY_REMOTE)
        return;
    P.held = HOLD_OPEN;
    FW_KEY_REMOTE = (uint8_t)k;
}

void sm_tick(menu_state_t *st)
{
    hold_tick(st);
    /* the arrow that closed a list has been let go (the scan cleared its pacing): forget it */
    if (!(st->flags & MENU_OPEN) && st->top == SM_HELD && !(FW_KEY_LATCH == KEY_RIGHT && FW_KEY_FIRST))
        st->top = 0;
    sm_popups(st);
    if (sm_sys()) {                               /* (the System list exists whatever Menus says) */
        /* With the lists on the stock System bar is on screen for one thing only: a confirmation
         * that the Service list has started (act_confirm). A confirmation whose bar has gone (Menu
         * Time) is cancelled the way Back cancels it (key task 0x08020430): the stock firmware
         * would leave it waiting, unseen, for the next press of its soft key. And when no
         * confirmation waits any more - cancelled, or the action has run - the bar goes, and the
         * stock menu is back on its first page. */
        if ((FW_CONFIRM & 1) && !FW_MENU_VISIBLE) {
            FW_CONFIRM = 0;
            fw_popup_clear();
        } else if (FW_MENU_CUR == 5 && FW_MENU_VISIBLE == 1 && !(FW_CONFIRM & 1)) {
            fw_menu_page(0);
            fw_menu_showhide(0);
        }
        svc_tick(st);
    }
    popup_poll(st);
}

/* What a row is right now (its value routine's result), without its text. */
static __attribute__((noinline)) int row_kind(unsigned id, unsigned row)
{
    char t[MENU_VALUE_MAX];
    return sm_def(id)->value(row, t);
}

/* The right arrow on a row that leads somewhere: a second list, our Decode menu, or an action
 * that is left for the main loop. 1 = it was such a row. The last two close the list. */
static int sm_enter(menu_state_t *st, unsigned id)
{
    unsigned row = st->sel, act = 0;
    if (id == SM_MEASURE && row == M_METER) {
#ifndef FW_TARGET_C06                             /* (c06: refused, the row is greyed: meas_value) */
        sm_goto(st, SM_METER, 0);
#endif
        return 1;
    }
    if (id == SM_MEASURE && (row == M_ITEMS1 || row == M_ITEMS2)) {
        FW_MEAS_SRC = (uint8_t)(row - M_ITEMS1);  /* the stock "Source" key: whose items */
        sm_goto(st, SM_ITEMS, 0);
        return 1;
    }
    if (id == SM_SAVE && row == S_REFS) {
        sm_goto(st, SM_REFS, 0);
        return 1;
    }
    if (id == SM_SYSTEM && (row == SY_ABOUT || row == SY_SERVICE)) {
        sm_goto(st, row == SY_ABOUT ? SM_ABOUT : SM_SERVICE, 0);
        return 1;
    }
    if (id == SM_SAVE)
        act = row == S_FSAVE ? A_FILE : row == S_SSAVE ? A_SETUP : row == S_RECALL ? A_RECALL : 0;
    else if (id == SM_REFS && row == R_SAVE)
        act = A_REF;
    if (!act && !(id == SM_SAVE && row == S_DECODE))
        return 0;
    st->flags &= (uint8_t)~(MENU_OPEN | SM_BITS);
    st->top = SM_HELD;                            /* this arrow is not the stock firmware's while it stays down */
    st->sel = (uint8_t)(act ? SM_ACT | act : 0);
    if (!act) {                                   /* our Decode menu, as soft key 4 of the stock Save menu opens it (save_menu_key) */
        fw_menu_show(6);
        fw_menu_open(6);
        fw_menu_redraw();
    }
    return 1;
}

/* The rows that only a key of the scope itself may use: everything in the Service list, and USB
 * while it is the command device (as a drive the scope takes no more commands, so a key that came
 * over that link must not choose it). */
static int needs_hand(unsigned id, unsigned row)
{
    return id == SM_SERVICE || (id == SM_SYSTEM && row == SY_USB && FW_USB_HID == 1);
}

/* Left / right on a row of the Service list, by a key of the scope. Left takes the arming back.
 * The first right arms the row (the title line then says what a second press will do), and so does
 * one that comes before the row may have its second press (svc_tick). The second right closes the
 * list and leaves the action for the main loop (act_confirm). */
static void svc_step(menu_state_t *st, int key)
{
    unsigned row = st->sel;
    if (key != KEY_RIGHT || row >= V_ROWS) {
        set_note(st, N_NONE);
        return;
    }
    if (SM_NOTE(st) != N_ARMED) {
        set_note(st, N_ARMING);
        return;
    }
    st->flags &= (uint8_t)~(MENU_OPEN | SM_BITS);
    st->top = SM_HELD;                            /* this arrow is not the stock firmware's while it stays down */
    st->sel = (uint8_t)(SM_ACT | (A_DEFAULTS + row));
}

int sm_list_key(menu_state_t *st, int key)
{
    unsigned id = (unsigned)sm_shown(st);
    int soft = key >= 1 && key <= 4;
    if (P.held == HOLD_DONE && hold_list(key) == P.key) {   /* the release of a key that was held and has opened its list */
        P.held = HOLD_NO;
        return 1;
    }
    if (kp_where() == KP_SCOPE) {                 /* the pad over the MULTIMETER list (keypad.c): the arrows, Back and Save are its */
        if (id == SM_METER && FW_MODE == 0) {
            if (soft)
                return 1;
            if (key == KEY_BACK || key == KEY_SAVE || (key >= KEY_UP && key <= KEY_RIGHT)) {
                if (key < KEY_UP || key > KEY_RIGHT || arrow_step(key))
                    kp_key(key);
                fw_redraw_wave();
                return 1;
            }
        }
        kp_close();                               /* any other key: no change, and the key does what it does */
    }
    if (id == SM_METER && key == KEY_SAVE && meter_scope_edit(st->sel)) {   /* Save on a row with a pad: the pad, not the Save list */
        set_note(st, N_NONE);
        fw_redraw_wave();
        return 1;
    }
    if (!id) {
        /* The right arrow that closed a list is still down: after 0.6 s the stock arrow handler
         * would start to adjust the trace with it. The scan clears the pacing on the release, so
         * the next press is a new one; so is any other key. */
        if (!(st->flags & MENU_OPEN) && st->top == SM_HELD) {
            if (key == KEY_RIGHT && FW_KEY_LATCH == key && FW_KEY_FIRST)
                return 1;
            st->top = 0;
        }
        if (!sm_on() && !sm_sys())
            return 0;
        /* any key but an arrow or a chord: the message on the bottom line has been read (the
         * stock handlers of these keys start by taking the stock popup off, FUN_0802FCFC) */
        if (key < KEY_UP || (key > KEY_RIGHT && key < KEY_CHORD_H))
            popup_end();
        /* A stock confirmation waits (the key task then lets only Back and the confirming soft
         * key through): that soft key must have been pressed on the scope. The key scan draws it
         * pressed while it is down (FUN_0802E830); a key that came over USB never is. */
        if (soft && (FW_CONFIRM & 1) && FW_KEY_HILITE(key - 1) != 1)
            return 1;
        /* no list: F1..F4 must not wake the stock bar of a menu that has one (with Menus = Stock: System only). With
         * the lists on, in scope mode, they choose what the arrows act on (quick_key). */
        if (!(soft && !FW_MENU_VISIBLE && (sm_on() ? FW_MENU_CUR <= 5 : FW_MENU_CUR == 5)))
            return 0;
        if (sm_on() && FW_MODE == 0 && !FW_XY && !(FW_CONFIRM & 1))
            quick_key(key);
        return 1;
    }
    if (soft) {                                   /* no function while a list is open; an armed row is armed no longer */
        if (id == SM_SERVICE && SM_NOTE(st)) {
            set_note(st, N_NONE);
            fw_redraw_wave();
        }
        return 1;
    }
    if (key >= KEY_UP && key <= KEY_RIGHT) {
        int step = arrow_step(key), n = 1;
        if (!step)
            return 1;                             /* a held arrow between two steps */
        if (key >= KEY_LEFT) {                    /* left / right: the row's change, by 1 or by the stock acceleration */
            int kind;
            if (step == 2) {
                uint32_t slot = FW_KEY_SLOT;      /* 100 ms slots the key has been down (FUN_0803A5CC: 3 after 0.9 s, 5 after 1.3 s) */
                if (!row_repeats(id, st->sel))
                    return 1;
                n = slot > 12 ? 5 : slot > 8 ? 3 : 1;
            }
            kind = row_kind(id, st->sel);
            if (kind & MV_GREY) {                 /* the row does not apply: nothing but its reason, if it has one */
                set_note(st, (unsigned)kind >> 4 & 7u);
            } else if (needs_hand(id, st->sel) && !key_real(key)) {
                set_note(st, N_KEYPAD);           /* not by a key that came over USB; and an armed row is armed no longer */
            } else if (id == SM_SERVICE) {
                svc_step(st, key);
            } else {
                set_note(st, N_NONE);
                if (!(key == KEY_RIGHT && sm_enter(st, id))) {
                    sm_def(id)->change(st->sel, key == KEY_RIGHT ? n : -n);
                    sm_popups(st);                /* what the stock routine had to say */
                    if (id == SM_SYSTEM && st->sel == SY_STRIPS && FW_SET_MENUS == 2)
                        set_note(st, N_STRIPS);
                }
            }
            fw_redraw_wave();
            return 1;
        }
    }
    set_note(st, N_NONE);                         /* any other key: the notice has been read */
    if (key == KEY_BACK && (id == SM_ITEMS || id == SM_METER || id == SM_REFS || id == SM_ABOUT || id == SM_SERVICE)) {
        if (id == SM_ITEMS)                       /* a second list: back to the first, on the row it came from */
            sm_goto(st, SM_MEASURE, M_ITEMS1 + (FW_MEAS_SRC & 1u));
        else if (id == SM_METER)
            sm_goto(st, SM_MEASURE, M_METER);
        else if (id == SM_REFS)
            sm_goto(st, SM_SAVE, S_REFS);
        else
            sm_goto(st, SM_SYSTEM, id == SM_ABOUT ? SY_ABOUT : SY_SERVICE);
        fw_redraw_wave();
        return 1;
    }
    if (!menu_key(st, sm_def(id), key))           /* up, down, Back */
        return 0;
    if (!(st->flags & MENU_OPEN))                 /* Back */
        sm_close(st);
    else
        fw_redraw_wave();
    return 1;
}

int sm_dmm_key(menu_state_t *st, int key)
{
    unsigned id;
    if (!sm_dmm())
        return 0;
    id = (unsigned)sm_shown(st);
    if (!id) {
        if (key != KEY_SYSTEM)
            return 0;
        fw_dmm_key(key);                          /* the stock System key: the popup off, menu 5 current, its bar showing */
        if (FW_MENU_CUR == 5) {
            fw_menu_showhide(0);                  /* (the meter screen covers it; hidden, the stock F1..F4 do nothing) */
            sm_goto(st, SM_SYSTEM, 0);
        }
        return 1;
    }
    if (key == KEY_SYSTEM || key == KEY_MODE || (key == KEY_BACK && id == SM_SYSTEM)) {
        sm_close(st);
        if (key != KEY_SYSTEM)
            return 0;                             /* Back: the stock one brings the multimeter's menu back; Mode: the next mode */
        fw_dmm_key(KEY_BACK);                     /* System: as Back (the stock System key would leave menu 5 current) */
        return 1;
    }
    return sm_list_key(st, key);                  /* the arrows, F1..F4, Back in About / Service; any other key is the stock handler's */
}

/* Hori, CH or Trigger tapped with Menu keys = Arrows first: the stock handler (the arrow focus, the menu, CH again = the other
 * channel), its bar hidden before anything draws it, and the line. The stock CH key changes the channel only with its menu
 * current and its bar showing: if another menu was opened since, it is called once more. */
static void menu_tap(menu_state_t *st, int key, unsigned target, int again)
{
    if (st->flags & MENU_OPEN)
        sm_close(st);
    if (again) {
        if (FW_MENU_CUR != 1)
            fw_scope_key(key);
        FW_MENU_VISIBLE = 1;
    }
    fw_scope_key(key);
    fw_menu_showhide(0);
    fw_popup_clear();                             /* (its legend, or "Channel n is off" whichever of the three it was) */
    P.id = target == SM_TRIGGER ? 0x19 : target == SM_CHANNEL ? 0x17 : 0x18;
    P.mode = PM_TIMED;
    P.until = (uint16_t)(now16() + QUICK_MS / 16u);
    fw_redraw_focus();
    fw_redraw_status();
    fw_redraw_wave();
}

int sm_menu_key(menu_state_t *st, int key)
{
    unsigned id = (unsigned)sm_shown(st), target = key_list(key);
    int held = P.held == HOLD_OPEN && P.key == target;
    if (held)
        P.held = HOLD_DONE;
    if (!target || !(target == SM_SYSTEM ? sm_sys() : sm_on())) {
        /* Not a menu key of ours, or the lists are off: the caller runs the stock handler, with
         * nothing of ours on the stack. Run/Stop does not touch the stock menu; every other key
         * here opens another menu, changes the mode or hides the menu (Auto): an open list goes
         * first, and the stock handler finds its menu hidden, as it is. */
        if (id && (key == KEY_CHORD_H || key == KEY_CHORD_V)) {
            fw_scope_key(key);                    /* a chord sets a position: from here, so that its value popup does not stay */
            sm_popups(st);
            return 1;
        }
        if (id && key != KEY_RUN)
            sm_close(st);
        if (key == KEY_BACK && sm_on() && cbar_on() && !FW_MENU_VISIBLE && !(FW_CONFIRM & 1)) {
            quick_key(key);                       /* Back with nothing to close: the cursors off (step 71) */
            return 1;
        }
        /* An arrow or a chord with no list of ours on screen adjusts the trace, as ever; the stock
         * handler raises the value popup of the step. The caller looks (sm_tick) as soon as the
         * handler is back, so that the popup is on the bottom line in the frame of this very pass. */
        return !id && sm_on() && ((key >= KEY_UP && key <= KEY_RIGHT) || key == KEY_CHORD_H || key == KEY_CHORD_V) ? 2 : 0;
    }
    if (held && id == target)                     /* (over USB: its list is open already) */
        return 1;
    if (!held && id != target && arrows_first(target) && !decode_plot()) {
        static const uint8_t focus[4] = {0xFF, 0, 1, 3};     /* by SM_*: what the arrows act on after the stock key */
        int there = !id && !FW_MENU_VISIBLE && FW_FOCUS == focus[target];
        if (!there || target == SM_CHANNEL) {
            menu_tap(st, key, target, there);
            return 1;
        }
    }
    if (id)
        FW_MENU_VISIBLE = 1;                      /* the list stands in for the stock bar (see the top of the file) */
    fw_scope_key(key);
    int shown = FW_MENU_VISIBLE == 1, ours = shown && FW_MODE == 0 && FW_MENU_CUR == LIST_MENU[target];
    if (shown && (ours || id))
        fw_menu_showhide(0);                      /* the stock bar never gets on screen; flag and layout as they were */
    if (ours) {
        if (id != target)
            st->sel = st->top = 0;
        st->flags = (uint8_t)(MENU_OPEN | target << SM_SHIFT);
        fw_popup_clear();                         /* the arrow legend of the key, or "Channel n is off" in its place */
        if (target == SM_CHANNEL && !FW_CH_ON(ch_sel())) {
            /* the list of a channel that is off: it says so, with the way to the other channel,
             * and stands on the row that switches this one on */
            set_note(st, N_CH1_OFF + (unsigned)ch_sel());
            st->sel = sm_style() & STYLE_LIST ? C_ON : 0;     /* (the last row, or the first: row_of) */
            st->top = st->sel ? C_ROWS - MENU_VISIBLE_ROWS : 0;
        }
        fw_redraw_wave();
    } else if (id) {                              /* the stock handler hid its menu: the same key again */
        sm_close(st);
    }
    popup_poll(st);                               /* the arrow legend of a key that closed its list: on the bottom line */
    return 1;
}

/* The state as the engine draws it: open, in the layout of the Menu style setting (the flags of
 * the caller have the list and its notice where the engine keeps its layout bit). */
static menu_state_t laid_out(const menu_state_t *st, int full)
{
    menu_state_t t = *st;
    t.flags = (uint8_t)((st->flags & MENU_OPEN) | (full ? MENU_FULL : 0));
    return t;
}

void sm_draw_menu(const menu_state_t *st, const menu_def_t *def, uint8_t *fb)
{
    menu_state_t t = laid_out(st, sm_style() & STYLE_FULL);
    menu_draw(&t, def, fb);
}

void sm_draw(const menu_state_t *st, uint8_t *fb)
{
    unsigned id = SM_LIST(st), note = SM_NOTE(st);
    menu_state_t t = laid_out(st, (sm_style() & STYLE_FULL) || id == SM_SERVICE);   /* Service: always the full width, for what its rows say */
    if (!id)
        return;
    menu_draw(&t, sm_def(id), fb);
    if (note)
        menu_note(&t, note_text(id, note, st->sel), fb);
}
