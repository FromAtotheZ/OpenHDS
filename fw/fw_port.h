/* The stock image the patch is built for (tools/build_patch.py --target, tools/targets/<target>.py).
 *
 * The sources name every fact of the stock firmware as the image the patch was worked out on has it
 * ("a05" = V2.5.1): an address is written FWA(0x0801BB10) (FW_FN and KS_FN do that for a routine), a
 * string number goes through FW_SID, a popup number through FW_POP, a label region through FW_REGION.
 * The build writes fw_target.h into the build folder from the target's table: for a05 every one of
 * these is the number itself, for another image it is what that image has in its place. An address
 * the table does not hold is a name the compiler does not know (FWA_0x...): the build stops.
 *
 *   FWA(a05 address)       the address in this image (a literal, also inside an assembler string: FWA_TEXT)
 *   FW_SID(n)              string number n of a05 in this image's string tables
 *   FW_POP(id)             popup id (fw_popup's first argument, FW_POPUP_ID)
 *   FW_REGION(r)           label region (fw_draw_label's r3)
 *   FW_STR_FIRST           index of English string 0 in the string tables (strings per language)
 *   FW_STR_NONE            the "string number" that makes fw_draw_label use the text pointer
 *   FW_SETUP_N             bytes of the settings block a setup file holds, with its checksum
 *   FW_PROBE_V_RATIOS / FW_PROBE_A_RATIOS   entries of the stock probe ratio tables (voltage / current)
 *   FW_CSV_DECIMALS        "2": the decimals of a sample and of the sample interval in the stock wave file (text)
 *   FW_KEY_REMOTE_LATE     defined: the stock key task clears a remote key after its handler, and leaves it when it
 *                          returns from a waiting confirmation (decode_ui.c key_turn)
 *   FW_KEY_REMOTE_STEPS    defined: the byte whose value the stock arrow pacing routine returns while a remote key
 *                          is being handled (decode_ui.c remote_deliver)
 *   FW_TARGET_A05, FW_TARGET_A08 ...        defined (1) for the image this build is for
 *   FW_STATE_RAM2          defined: the state block S lies in RAM2 (zeroed at every start)
 *   FW_PLOG_MAX            entries of the packet log
 */
#ifndef FW_PORT_H
#define FW_PORT_H

#ifdef __arm__
#include "fw_target.h"
#else                                   /* host tests (fw/test, a fake firmware): a05's numbers */
#define FW_SID(n)          (n)
#define FW_POP(id)         (id)
#define FW_REGION(r)       (r)
#define FW_STR_FIRST       188
#define FW_STR_NONE        0xBC
#define FW_SETUP_N         0x1ECu
#define FW_PROBE_V_RATIOS  5
#define FW_PROBE_A_RATIOS  3
#define FW_PLOG_MAX        128u
#define FW_TARGET_A05      1
#endif

#define FWA(addr)          FWA_##addr
#define FWA_TEXT_(x)       #x
#define FWA_TEXT__(x)      FWA_TEXT_(x)
#define FWA_TEXT(addr)     FWA_TEXT__(FWA(addr))     /* "0x0803B695": for an instruction written as text */

#endif
