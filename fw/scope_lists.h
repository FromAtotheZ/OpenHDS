/* The stock menus Trigger (0), Channel (1), Measure / Cursor (2), Hori / Acquire (3), Save (4) and
 * System (5) as lists, and the stock popups as a line on the bottom edge of the plot; see
 * scope_lists.c. */
#ifndef SCOPE_LISTS_H
#define SCOPE_LISTS_H

#include <stdint.h>
#include "menu.h"

/* What a menu_state_t holds in its flags besides MENU_OPEN: which list in bits 1..4 (0 = none of
 * these; decode_ui.c: its own Decode list), and in bits 5..7 the notice that stands in the title
 * line until the next key (0 = none). The engine's layout bit MENU_FULL is not kept: the layout is
 * the Menu style setting, and a list is drawn from a copy of the state that has it (sm_draw,
 * sm_draw_menu). SM_ITEMS, SM_METER, SM_REFS, SM_ABOUT and SM_SERVICE are second lists, opened by a row of
 * SM_MEASURE / SM_SAVE / SM_SYSTEM. */
enum { SM_NONE, SM_TRIGGER, SM_CHANNEL, SM_HORI, SM_MEASURE, SM_ITEMS, SM_METER, SM_SAVE, SM_REFS, SM_SYSTEM, SM_ABOUT, SM_SERVICE };
/* (SM_METER, the MULTIMETER list of meter.c, is a second list of Measure; it stands before SM_SAVE so that every list
 * from SM_SYSTEM on is still a System list) */
#define SM_SHIFT    1
#define SM_BITS     0xFEu                         /* everything of ours in the flags */
#define SM_LIST(st) (((st)->flags >> SM_SHIFT) & 15u)
#define SM_NOTE(st) ((unsigned)(st)->flags >> 5)
/* While no list is open the two row bytes carry what the right arrow that closed the list left
 * behind (they are set to 0 whenever a list opens):
 * top == SM_HELD: that arrow is to be kept from the stock firmware while it stays down;
 * sel == SM_ACT | action, together with top == SM_HELD: an action of the Save list or of the
 * Service list waits for the main loop (sm_run_pending). */
#define SM_ACT      0x80
#define SM_HELD     0x80

/* SM_* of the list that is open and still has its place on screen, else 0 */
int  sm_shown(const menu_state_t *st);
/* A key in scope mode. 1 = used: by the open list (arrows, Back), or swallowed (F1..F4 for a menu
 * that has a list; the arrow that closed a list, while it is held; the soft key that would confirm
 * a stock confirmation, if it was not pressed on the scope itself). 0 = not the list's: ask
 * sm_menu_key. */
int  sm_list_key(menu_state_t *st, int key);
/* A key that is not the list's. 1 = it was a menu key that has a list, with the lists on (or a
 * two-arrow chord while a list is open): the stock key handler has run from here, and the list
 * stands where the stock soft-key bar would (or was closed by its own key). 0 = the caller runs the
 * stock handler; an open list was ended first if the key changes the menu. 2 = as 0, and the caller
 * calls sm_tick straight after the stock handler: an arrow or a chord with no list open, whose
 * value popup then goes to the bottom line before the display task can draw it. */
int  sm_menu_key(menu_state_t *st, int key);
/* A key in multimeter mode (decode_ui.c dmm_key_hook, in place of the stock multimeter handler). The
 * System key opens the System list over the meter screen; while a System list is open its keys are
 * as in scope mode, and System, Back on the first list and Mode close it. 1 = used; 0 = the stock
 * handler's. Only with Menus = List and the meter screen of meter.c on the display (meter_on): the
 * stock multimeter renderer shows the stock bar again on every pass it draws. */
int  sm_dmm_key(menu_state_t *st, int key);
/* 1 = a System list of ours is open in multimeter mode (menu 5 current), or its Menu Time has just
 * run out and decode_task has yet to bring the multimeter's menu back: the meter screen keeps the
 * passes. */
int  sm_dmm_list(const menu_state_t *st);
void sm_draw(const menu_state_t *st, uint8_t *fb);
/* menu_draw in the layout of the Menu style setting (for the Decode list) */
void sm_draw_menu(const menu_state_t *st, const menu_def_t *def, uint8_t *fb);
const menu_def_t *sm_def(unsigned list);          /* SM_TRIGGER .. SM_SERVICE; Channel, Items: of the selected channel */
/* Main loop, every pass (and after the stock handler of a key for which sm_menu_key said 2). A stock
 * popup that is up while a list is shown is taken off and, if it is a message, becomes the list's
 * notice; with no list a one-line stock popup is taken off and becomes the line on the bottom edge,
 * which ends here when its time is over. The mark of a held arrow goes once the arrow is let go; an
 * armed row of the Service list is armed no longer; the stock System bar and its confirmation are
 * taken off when they are over. */
void sm_tick(menu_state_t *st);
/* Main loop, every pass. Runs the action an action row of the Save list or the Service list left
 * behind: the stock routine, with no list on screen. 1 = one ran. */
int  sm_run_pending(menu_state_t *st);
/* The end of every frame of the display task, before the flush. Draws the line that stands in for
 * a stock popup, at y (the caller's line above whatever it has on the bottom edge of the plot).
 * 1 = do not flush this frame: the stock renderer has drawn a popup into it that has just been
 * taken over, and the next frame shows the line in its place. Never for more than three frames
 * in a row. */
int  sm_frame(const menu_state_t *st, uint8_t *fb, int y);
/* The same for strip mode (strips.c), where our code runs before the stock renderer: sm_take once
 * per display pass, before anything is drawn; sm_line for every strip. */
void sm_take(const menu_state_t *st);
void sm_line(const menu_state_t *st, uint8_t *fb, int y);
/* The line has no message (a new state block, a restart). */
void sm_reset(void);
/* An arrow event for an open list: 0 = a held arrow between two steps, 1 = the first step of a
 * press, 2 = a repeat step of a held arrow */
int  arrow_step(int key);

/* Provided by decode_ui.c. The analysis modes Math, FFT and Mask draw their trace into reference
 * slot R4 (analyze.c): the name of the one that is the Decode mode, or 0 if R4 is the stock
 * firmware's. */
const char *decode_r4_owner(void);

#endif
