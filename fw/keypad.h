/* The keypad: a number or a unit typed on the scope with the arrows and Save (analysis/keypad_plan.md). One pad at
 * a time; it edits one setting of sensor.h (SK_*) and sets it with OK, checked as the file and the commands are.
 * The METER list (meter.c, multimeter mode) and the MULTIMETER list (scope mode) open it. Host test: test_ui.c 42. */
#ifndef KEYPAD_H
#define KEYPAD_H

#include <stdint.h>

#define KP_SAVE 10                                /* the Save key: types the key under the cursor */
enum { KP_CLOSED, KP_METER, KP_SCOPE };           /* where it is open: the meter screen's METER list, the MULTIMETER list */
#define KP_TXT_TOP_METER 96                       /* the letters on the meter screen: under the reading */
#define KP_TXT_TOP_SCOPE 30                       /* ... in scope mode: under the status line, above the bottom bar */

void     kp_open(unsigned key, unsigned where);   /* key: SK_*; the setting's value is the text, which the first key typed replaces */
unsigned kp_where(void);                          /* KP_CLOSED, or where it is open */
void     kp_close(void);                          /* (no change) */
/* A key while it is open: the arrows move the cursor, Save types the key under it, Back closes with no change. 1 =
 * the key was the pad's; 0 = any other key (the pad stays open: the caller decides). */
int      kp_key(int key);
/* Over what is on the screen: the numbers in the side panel; the letters across the screen from y top down */
void     kp_draw(uint8_t *fb, int top);
uint32_t kp_sig(void);                            /* what it shows, as one number (0 while closed) */

#endif
