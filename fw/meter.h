/* The multimeter screen with statistics; see meter.c. */
#ifndef METER_H
#define METER_H

#include <stdint.h>
#include "menu.h"

/* Multimeter mode with "Meter screen" = New: the screen and the statistics of meter.c are in use.
 * 0 with Meter screen = Stock (FW_SET_METER == 1), in the other modes, in the stock factory state
 * and while the scope is a USB drive (the statistics live in the drive's sector buffer). decode_ui.c
 * calls in only when its state block is set up, so the same holds in safe mode. */
int  meter_on(void);
/* Main loop, every pass while meter_on(): one statistics sample per frame of the multimeter chip,
 * the charge counter, the trend, the rows of the session log, and the keys the stock multimeter
 * handler does not use (the arrows, Back, Save), which are read from the key scan's own state. */
void meter_tick(void);
/* The end of every frame of the display task, before the flush. 1 = the meter screen was drawn over
 * the stock one; 0 = the frame is left as the stock firmware drew it (not meter_on(); another menu
 * than the multimeter's own; a stock popup that has no banner of ours). */
int  meter_draw(uint8_t *fb);
/* The display task, in place of its call of the stock multimeter renderer (strip_pixel.S dmm_hook),
 * right before the frame's flush hook. Returns fb: the stock renderer is to draw this frame (then
 * meter_draw paints the meter screen over all of it, or leaves it: every frame of before). Returns 0:
 * the meter screen is on the display already, nothing else is due, and the stock renderer is not
 * run; then meter_quiet() says whether anything the screen shows has changed since it was last
 * painted - 1 = nothing: this frame is neither drawn nor sent (the display keeps its picture) -
 * and else meter_draw paints the whole screen again and the frame is sent. */
uint8_t *meter_render(uint8_t *fb);
int  meter_quiet(void);
/* Main loop, every pass while not meter_on(): whatever the display shows now, the next frame of
 * the meter screen starts from the stock renderer's picture again. */
void meter_away(void);
/* A key that came over USB (`:DECode KEY n`): the arrows, Back and Save, as meter_tick takes them
 * from the panel. Does nothing unless meter_on(). */
void meter_key(int key);
/* The key task's multimeter handler is about to get key: 1 = it is the meter screen's (the arrows; Back while its
 * list is open) and is not handed to OWON's handler (which clears its popup on every key and redraws for Back) */
int  meter_key_ours(int key);
/* The key matrix, sampled while the screen is painted and sent (a long part of a pass): an arrow that comes and goes
 * before meter_tick looks is kept for it */
void meter_keys_poll(void);
/* The old "Thermocouple K" switch (an options bit) -> Sensor = thermocouple K; decode_ui.c, at the first start
 * without the sensors' settings file */
void meter_sensor_migrate(void);
/* " fits=1 val=125.3 vunit=C": the sensor's live words for `:DECode? S`; returns the end */
char *meter_sensor_words(char *p);
/* The reading on the scope screen (step 38): "Show on screen" is on and the scope is in scope mode (not the factory
 * state). meter_scope_tick, every pass while not meter_on(): the chip listened to and its frames taken as in
 * multimeter mode, or listening stopped when it is off. */
int  meter_scope_on(void);
void meter_scope_tick(void);
/* The MULTIMETER list of scope mode (scope_lists.c SM_METER: the Measure list's first row opens it), the text of its
 * notices (a greyed row's reason), and whether "Show on screen" is on (the Measure row's value) */
const menu_def_t *meter_scope_menu(void);
const menu_def_t *meter_menu(void);               /* the METER list of multimeter mode, as it is now */
int meter_scope_edit(unsigned row);              /* Save on a row of the MULTIMETER list: 1 = the pad (keypad.c) opened for it */
const char *meter_scope_note(unsigned note);
int  meter_scope_show(void);
/* decode_ui.c draw_ours, scope mode: the reading as one line at y (the plot's bottom edge, or above the decoder's line);
 * narrow = a side list is open right of x 140: the function and the reading only. 1 = drawn (meter_scope_on()). */
int  meter_scope_draw(uint8_t *fb, int y, int narrow);
/* decode_ui.c: a System list of ours stands over the meter screen (scope_lists.c sm_dmm_list) */
int  ui_dmm_list(void);

/* Main loop, every pass, before meter_tick: in multimeter mode, whichever screen is on, counts the
 * readings of the multimeter chip (the number `:DECode? M` reports as seq=). */
void meter_count(void);
/* `:DECode? M`: word k = 0, 1, ... of the multimeter's line as text, "key=value" (at most 31
 * characters, printable ASCII, no blank); 0 = there is no word k. Outside multimeter mode the
 * words are "off" and "mode=<n>". */
int  meter_reply(unsigned k, char *out);

/* Provided by decode_ui.c: the logger's file 1:/DMM.TXT (its switch "Log to file", open / reopen,
 * sync, error state and the count the report shows are decode_ui.c's, as before step 3). */
int  dmm_log_on(void);                            /* "Log to file" is on */
void dmm_log_switch(void);                        /* ... on <-> off, as the row of the Decode list does */
int  dmm_log_begin(void);                         /* 0 = no file now (USB drive, error); 1 = open and ours; 2 = as 1, opened by this call */
void dmm_log_str(const char *s);                  /* append */
void dmm_log_end(int rows);                       /* after the last dmm_log_str of a pass; rows = data rows written */
int  dmm_log_error(void);                         /* the last FatFs error while logging, 0 = none */

#endif
