/* Firmware V2.5.1 (HDS2202S_LS) functions and variables used by the patch.
 * Every address is documented in analysis/NOTES.md; Thumb function addresses have bit 0 set.
 * The patch only passes integers and pointers, so it is independent of the firmware's
 * floating-point ABI. */
#ifndef FW_API_H
#define FW_API_H

#include <stdint.h>
#include "fw_port.h"

/* --- functions -------------------------------------------------------------------------- */
#define FW_FN(addr, type) ((type)(uintptr_t)((FWA(addr)) | 1u))

/* menu_open(n): current menu = n, run its enter function, flag redraws (FUN_080412D0) */
#define fw_menu_open      FW_FN(0x080412D0, void (*)(int))
/* show the soft-key bar, or toggle it if menu n is already current (FUN_0801067C) */
#define fw_menu_show      FW_FN(0x0801067C, void (*)(int))
/* flag the menu area for redraw if the bar is visible (FUN_080391BC) */
#define fw_menu_redraw    FW_FN(0x080391BC, void (*)(void))
/* draw a label in a screen region: (fb, text, string id or 0xBC = use text, region, ...) */
#define fw_draw_label     FW_FN(0x0801BB10, void (*)(void *, const char *, int, int, int, int, int, int, int, int))
/* draw text: (x, y, text, font, colour, background mode, fb) (FUN_080340C4) */
#define fw_draw_text      FW_FN(0x080340C4, void (*)(int, int, const char *, int, int, int, void *))
/* width in pixels of a string in a font (FUN_08034B54; the high word of its 64-bit result is unused) */
#define fw_text_width     FW_FN(0x08034B54, unsigned (*)(const char *, int))
/* FPGA register bus (EXMC bank 0, reg * 0x20000) */
#define fw_fpga_write     FW_FN(0x0801561A, void (*)(int, int))
#define fw_fpga_read      FW_FN(0x080155EA, int (*)(int))
#define fw_fpga_wait      FW_FN(0x08023B18, void (*)(int))       /* poll reg until == 1 */
#define fw_fpga_window    FW_FN(0x080424BC, void (*)(uint32_t, uint32_t)) /* start, length */
/* nonzero when acquisition is stopped (returns DAT_20000158) */
#define fw_is_stopped     FW_FN(0x0803B218, int (*)(void))
/* (re)apply the acquisition window: 0 = arm a new acquisition, 1 = stopped - recompute the
 * display window of the stored record (FPGA 0x1C/0x1E/0x20/0x22/0x25, 0x60/0x61) and redraw it,
 * as a timebase / position change while stopped does (FUN_080421DC) */
#define fw_acq_apply      FW_FN(0x080421DC, int (*)(int))
/* what a 3.5 s hold of the System key does (FUN_08037594): USB to drive mode, upgrade flag set and
 * saved; the bootloader then installs 1:/Scope.upp at the next power-on */
#ifdef FW_OG_UPDATE_ARM                         /* (V4.6.1 has no such routine: ours does the same, decode_ui.c) */
void og_update_arm(void);
#define fw_update_arm     og_update_arm
#else
#define fw_update_arm     FW_FN(0x08037594, void (*)(void))
#endif
/* the settings to 1:/system/table.bin, if they differ from what was saved last (FUN_08047480: the
 * power key's save; analysis/device/storage_and_calibration.md 2.1). Shares the firmware's one FIL. */
#define fw_settings_save  FW_FN(0x08047480, void (*)(void))
/* flag the waveform area for redraw (FUN_080392EC) */
#define fw_redraw_wave    FW_FN(0x080392EC, void (*)(void))
/* push the 4 bpp framebuffer to the FPGA (FUN_0803CC5C) */
#define fw_flush          FW_FN(0x0803CC5C, void (*)(void *))
/* The framebuffer, 320 x 240 x 4 bpp: get_buffer(0) (FUN_0802EB2C, literal 0x0802EB4C). */
#define FW_FB             ((uint8_t *)FWA(0x20002BD2))
/* The scope-mode renderer (FUN_0803EB9C), which the display task FUN_0801858C calls with the
 * framebuffer before the flush: draws every region whose redraw flag is set through set_pixel and
 * clears the flags. FW_REDRAW_ALL = 1 (what fw_redraw_wave sets) makes its next pass draw every
 * region: every pixel of the picture is then written, and the flag is 0 again. */
#define fw_render_scope   FW_FN(0x0803EB9C, void (*)(void *))
#define FW_REDRAW_ALL     (*(volatile uint8_t *)FWA(0x20002618))
/* FWDGT_CTL = 0xAAAA (FUN_080394CC): what main does once per pass, and long stock loops per step */
#define fw_wdt_kick       FW_FN(0x080394CC, void (*)(void))
/* the FPGA's picture data port (register 1): 19200 halfwords between register 2 = 1 and = 0 */
#ifndef FB_PORT
#define FB_PORT           (*(volatile uint16_t *)0x60020000)
#endif
/* main-loop step that clears the FPGA acquisition hold after a front-end change (FUN_08016048);
 * main calls it with 2 once per pass - the patch's decode_task wraps that call */
#define fw_settle_tick    FW_FN(0x08016048, void (*)(int))
/* blocking putchar on USART0 (PA9, 115200 8N1, the serial SCPI console); LF -> CR LF (FUN_08021F08) */
#define fw_uart0_putc     FW_FN(0x08021F08, void (*)(int))
/* FatFs R0.10 (analysis/device/storage_and_calibration.md); return 0 = FR_OK */
#define fw_f_open         FW_FN(0x080381FC, int (*)(void *, const char *, int))
#ifdef FW_OLD_GEN                              /* o07's FatFs has no f_lseek: ours reads its way there (decode_ui.c) */
int og_f_lseek(void *fil, uint32_t at);
#define fw_f_lseek        og_f_lseek
#define FW_LSEEK_READS    FA_READ                                  /* the log has to be readable for that */
#else
#define fw_f_lseek        FW_FN(0x08037820, int (*)(void *, uint32_t))
#define FW_LSEEK_READS    0
#endif
#define fw_f_read         FW_FN(0x08038372, int (*)(void *, void *, unsigned, unsigned *))
#define fw_f_write        FW_FN(0x08038698, int (*)(void *, const void *, unsigned, unsigned *))
#define fw_f_sync         FW_FN(0x08038542, int (*)(void *))
#define fw_f_close        FW_FN(0x08037800, int (*)(void *))
#define FA_READ           0x01
#define FA_WRITE          0x02
#define FA_OPEN_ALWAYS    0x10
#define FA_CREATE_ALWAYS  0x08                              /* (FatFs: a new, empty file, the old one gone) */
/* SCPI plumbing (analysis/device/scpi.md): reply to the current command's source (USB or USART0;
 * text must be NUL-terminated for USART0), raw USB IN send in 64-byte packets, the query flag
 * (1 = "?" form) and the source byte of the command being executed (1 = USB). */
#define fw_scpi_reply     FW_FN(0x0801E6A4, void (*)(const void *, unsigned))
#define fw_usb_send       FW_FN(0x08030420, void (*)(const void *, unsigned))
/* USB IN, one packet at a time (analysis/usb_speed.md 1.1). fw_usb_send's inner routine
 * FUN_080302AC writes 2 to FW_USB_TX_BUSY, calls fw_usb_ep_send(FW_USB_DEV, 0x81, buf, len) and
 * spins until the flag is no longer 2: the USB interrupt writes 0 there when the host has taken the
 * packet (class handler FUN_080301E4, 0x080301F6). fw_usb_ep_send = FUN_080437DC copies
 * min(len, 64) bytes into packet memory (FUN_080434E0, called at 0x0804382A), writes the count and
 * sets STAT_TX valid before it returns; with len <= 64 nothing reads buf afterwards (the interrupt
 * only sends a remainder, 0x08043BFC). Never call it while a packet is still on its way. */
#define fw_usb_ep_send    FW_FN(0x080437DC, void (*)(void *, int, const void *, unsigned))
#define FW_USB_DEV        (*(void *volatile *)FWA(0x20000014))
#define FW_USB_TX_BUSY    (*(volatile uint8_t *)FWA(0x2000061C))
#define FW_SCPI_QUERY     (*(volatile uint8_t *)FWA(0x20000B14))
/* The argument text of the command being executed. A setter gets this pointer in r0 (dispatcher
 * FUN_08019F80, 0x08019FDE). A query handler is called with its own address in r0 (0x08019FC4), but
 * the lexer FUN_0801E538 has copied whatever follows "?" and one more character into the same
 * buffer; it empties the buffer at the start of every command (FUN_0801E3D8, 0x0801E40A), so a
 * plain query finds "". A command is at most 35 characters long. */
#define FW_SCPI_ARG       ((const char *)FWA(0x20000AE1))
#ifdef FW_OLD_GEN                              /* 48-byte slots, the byte at +0x29 (o07 0x0801D264) */
#define FW_SCPI_SRC_USB   (*(volatile uint8_t *)(FWA(0x20000858) + 0x30 * *(volatile uint8_t *)FWA(0x20000C31)) == 1)
#else
#define FW_SCPI_SRC_USB   (*(volatile uint8_t *)(FWA(0x20000858) + 0x2C * *(volatile uint8_t *)FWA(0x20000C31)) == 1)
#endif
#define fw_fpga_write32   FW_FN(0x08015626, void (*)(int, uint32_t))
#define fw_delay_ms       FW_FN(0x080304D0, void (*)(int))      /* busy wait on the SysTick countdown */
/* `:TRIGger:SWEep <arg>` setter (FUN_0801C800): sets the sweep and re-arms the acquisition
 * (0x10 = 1 via FUN_080421DC). With "SING" it arms a new single shot even after one finished. */
#ifdef FW_OLD_GEN                              /* its setter only writes the byte and the trigger registers: the restart of the capture is ours (decode_ui.c) */
int og_set_sweep(const char *name);
#define fw_set_sweep      og_set_sweep
#define FW_SWEEP_AUTO     "AUTO"                   /* its keyword table 0x080415D8: AUTO NORMal SINGlE */
#else
#define fw_set_sweep      FW_FN(0x0801C800, int (*)(const char *))
#define FW_SWEEP_AUTO     "AUT"
#endif

/* the scope-mode key handler (scope_key_handler), called by the key task with the key code */
#define fw_scope_key      FW_FN(0x0803E4C4, void (*)(int))
/* the multimeter's key handler (FUN_08035B7C), which the key task calls in mode 2 (0x0802047E,
 * replaced by dmm_key_hook): System makes menu 5 current with its bar showing, Back on a first
 * sub-page makes the multimeter's menu 7 current again (menu_open(7)) */
#define fw_dmm_key        FW_FN(0x08035B7C, void (*)(int))

/* --- the stock menus 0 Trigger, 1 Channel, 3 Hori as lists (scope_lists.c) -------------------
 * Everything here is from analysis/stock_menus.md (section 0.1: the "direct" routine of each
 * setting; 1.3 and 1.7: the key flow) and was read again in the decompile for this use.
 * The stock firmware is built for the hard-float ABI (a float argument travels in s0: see
 * FUN_08039B34 -> FUN_0801D520 at 0x08039B5E), the patch for soft float: only routines whose
 * arguments and result are integers or pointers are called. That rules out FUN_0802E220 (the
 * user-ratio text: float, channel, digits); its caller FUN_0802F1F8 is used instead. */
/* show (1) / hide (0) the stock soft-key bar: acts only on a change, then sets 0x2000278E /
 * 0x2000279A, switches the screen layout (FUN_08020500) and flags the redraws (FUN_08010628) */
#define fw_menu_showhide  FW_FN(0x08010628, void (*)(int))
/* take the stock popup off: 0x2000272E = 0, 0x2000008C = 0, status redraw (FUN_0802FCFC; the stock
 * handler of nearly every key starts with it) */
#define fw_popup_clear    FW_FN(0x0802FCFC, void (*)(void))
#define fw_redraw_status  FW_FN(0x080391D8, void (*)(void))      /* 0x20002690 = 1 */
/* trigger. The menu handler menu0_sub0_key 0x08042CE0 writes the byte and then calls: source ->
 * apply, redraw(1); coupling -> thresh(source), apply; slope -> thresh(source), apply. */
#define fw_trig_apply     FW_FN(0x08042C5C, void (*)(void))      /* FPGA 0x31 / 0x2F from source, sweep, slope, coupling */
#define fw_trig_thresh    FW_FN(0x08021468, void (*)(int))       /* (source): its threshold pair from level and slope */
#define fw_trig_redraw    FW_FN(0x08039238, void (*)(int))
/* level by n counts, clamped; value popup 0x24 unless at the limit; ends with fw_menu_showhide(0) */
#define fw_trig_level_step FW_FN(0x080214B0, void (*)(int))
#define fw_trig_level_text FW_FN(0x0803B474, const char *(*)(void))   /* "1.20 V" in the static buffer 0x2000C758 */
#define fw_trig_centre    FW_FN(0x08042EB0, void (*)(void))      /* "Trigger center": level to the middle of the signal */
#define fw_trig_force     FW_FN(0x08015C94, int (*)(int))        /* (0): force a trigger; only acts while running */
/* channel (ch 0 / 1) */
#define fw_ch_onoff       FW_FN(0x08012B38, int (*)(int, int))   /* (ch, on) -> 1 done / 0 refused (XY: popup 0x14; stopped without a capture: 0x10) */
#define fw_ch_coupling    FW_FN(0x0802ED74, void (*)(int, int))  /* (ch, 0 DC / 1 AC / 2 GND) */
#define fw_ch_bw          FW_FN(0x0802ECEC, void (*)(int, int))  /* (ch, 0 full / 1 20 MHz) */
/* the stock probe page's keys (ch, k), FUN_0802F1F8: it ends a user-ratio edit, then k = 0 the
 * other unit and its factor; 1 the next ratio; 2 the user text from the factor (FUN_0802E220),
 * edit on for ch, first digit */
#define fw_ch_probe_key   FW_FN(0x0802F1F8, void (*)(int, int))
#define fw_ch_probe_ratio FW_FN(0x0802ED9C, void (*)(int, int))  /* (ch, index): ratio of the current unit, factor, redraws */
/* (ch, n): the digit of the user ratio under the edit cursor by n, clamped to 1e-5 .. 1e5, text and
 * factor applied; 0 = no edit running for ch (FUN_080106B0 -> FUN_0800EB5C) */
#define fw_ch_user_digit  FW_FN(0x080106B0, int (*)(int, int))
#define fw_ch_vdiv_step   FW_FN(0x0802392C, void (*)(int, int, int))  /* (ch, +-1, 1): V/div index, clamped */
#ifdef FW_OLD_GEN                              /* o07: fw_ch_vdiv_step does the whole of it; no probe unit, no user ratio */
#define fw_ch_vdiv_done(ch) ((void)(ch))
#else
#define fw_ch_vdiv_done   FW_FN(0x0803E3F4, void (*)(int))       /* (ch): the position limit of the new range; the arrow handler calls it next */
#endif
#define fw_ch_vdiv_text   FW_FN(0x08039B34, const char *(*)(int))    /* (ch): "100mV" in the static buffer 0x2000C758 */
#define fw_ch_pos_step    FW_FN(0x080126F0, void (*)(int, int))  /* (ch, n counts), clamped; channel off: popup, nothing changed */
#define fw_ch_pos_set     FW_FN(0x080128A0, void (*)(int, int))  /* (ch, counts) absolute; popup 0x20 */
/* horizontal / acquire */
#define fw_tb_step        FW_FN(0x08020610, void (*)(int))       /* time base index by +-1, within what the state allows */
#define fw_hpos_step      FW_FN(0x080167C0, void (*)(int, int))  /* (n counts, 1); nothing in roll mode while running */
#define fw_hpos_text      FW_FN(0x0803A39C, const char *(*)(void))   /* "T:1.200ms" in the static buffer 0x20001BEC */
#define fw_acq_mode       FW_FN(0x0800EB0C, void (*)(int))       /* 0 sample / 1 peak detect */
#define fw_acq_depth      FW_FN(0x0800EA4C, int (*)(int))        /* 0 4K / 1 8K -> 1 done / 0 refused while stopped (popup 0x10) */
#define fw_xy_mode        FW_FN(0x080247B4, void (*)(int))
#define fw_refresh        FW_FN(0x0801E6EC, void (*)(int))       /* 0 high / 1 low */

/* --- the stock menus 2 Measure / Cursor and 4 Save as lists (scope_lists.c, step 2b) -----------
 * From analysis/stock_menus.md sections 4 and 6 and 1.6, each read again in the decompile, the
 * handlers menu2_sub1_key 0x080187EC / menu2_sub2_key 0x080188D8 / menu4_sub1_key 0x0801C99C for
 * the order of the calls, and the disassembly where arguments matter. */
/* raise a stock popup (id of stock_menus.md 1.6; brief 1 = 3 s): id byte, flag, countdown (FUN_0801AFE4) */
#define fw_popup          FW_FN(0x0801AFE4, void (*)(int, int))
/* measurement panel on (1) / off (0); refused in XY mode with popup 0x1D (FUN_0800FFD8) */
#define fw_meas_panel     FW_FN(0x0800FFD8, void (*)(int))
/* toggle item 0..11 of the channel in FW_MEAS_SRC; an 11th item is refused with popup 0 (FUN_0800FF30) */
#define fw_meas_item      FW_FN(0x0800FF30, void (*)(int))
/* move the selected cursor(s) by n: the horizontal lines 1..199 (voltage; FUN_08013FA8) / the
 * vertical lines 0..300 (time; FUN_08013E64), clamped; both recompute the read-out values */
#define fw_cursor_rows    FW_FN(0x08013FA8, void (*)(int))
#define fw_cursor_cols    FW_FN(0x08013E64, void (*)(int))
/* a time read-out (i64 in r0:r1, as the stock label routine loads it at 0x08018C88) as text
 * "1.200ms" in the static buffer 0x2000026C (FUN_0803B318) */
#define fw_cursor_time_text FW_FN(0x0803B318, const char *(*)(int64_t))
/* A voltage read-out as text "1.20V" / "800mV" (unit A with a current probe on ch), in a static
 * buffer: FUN_0803B694(value, ch). The value is a double and travels in d0 (hard-float ABI:
 * `vldr d0, [..]; bl 0x803b694` with ch in r0 at 0x08018C44-0x08018C5A), which C code built for
 * soft float cannot express. So: a two-instruction veneer that loads d0 from the stock variable
 * and jumps on, lr untouched. The opcode is written out because this file is assembled without an
 * FPU (ED90 0B00 = vldr d0, [r0], as at 0x08018C44). The stock routine may change s0-s15, which
 * nothing in the soft-float patch holds. */
#ifdef FW_OLD_GEN                              /* whole microvolts, an i64 in the same place; the text routine 0x08037308(i64) */
__attribute__((unused)) static const char *fw_cursor_volt_text(const void *value, int ch)
{
    (void)ch;
    return ((const char *(*)(int64_t))FWA(0x0803B695))(*(const volatile int64_t *)value);
}
#else
__attribute__((naked, noinline, unused)) static const char *fw_cursor_volt_text(const void *value, int ch)
{
    __asm__(".inst.w 0xED900B00\n"
            "mov r0, r1\n"
            "ldr r3, =" FWA_TEXT(0x0803B695) "\n"
            "bx r3\n"
            ".ltorg");
    (void)value;
    (void)ch;
}
#endif
#define fw_redraw_focus   FW_FN(0x08039350, void (*)(void))      /* 0x20002630 / 0x2000263C / 0x20002798 = 1: stock calls it when the arrows go to the cursors */
/* save the setup in slot FW_SETUP_SLOT to 1:/system/S<n>.bin; popup 0x26 or 0x0B (FUN_080409C4) */
#define fw_setup_save     FW_FN(0x080409C4, void (*)(void))
/* The parts of the stock recall FUN_080403A4 (disassembly 0x080403A4-0x08040436). The routine
 * itself is NOT used: with a file that cannot be read or fails its checksum it resets every
 * setting to its default (FUN_08030468, the "Default setting" action). */
#define fw_get_buffer     FW_FN(0x0802EB2C, uint8_t *(*)(int))   /* (0): the scratch buffer 0x20002BD2 (not word aligned) */
#define fw_file_read      FW_FN(0x0801C048, int (*)(const char *, void *, unsigned))   /* open, read n bytes, close: FatFs result, 4 = no file */
#define fw_crc16          FW_FN(0x08015C14, uint32_t (*)(const void *, unsigned))      /* the checksum of a setup (over 0x1E8 bytes, stored at +0x1E8) */
#define fw_recall_chan    FW_FN(0x0802F6D4, void (*)(void))      /* re-apply the settings block: channels, */
#define fw_recall_hori    FW_FN(0x08027C68, void (*)(void))      /* time base / acquisition (forces RUN), */
#define fw_recall_trig    FW_FN(0x08042E9C, void (*)(void))      /* trigger, */
#define fw_recall_meas    FW_FN(0x0803DABC, void (*)(void))      /* measure / cursor selections */
/* reference waveforms: capture FW_REF_SRC into slot FW_REF_SLOT, show it, write 1:/system/R<n>.bin;
 * popup 0x27, 0x0B, or 0x15 / 0x16 if the source channel is off (FUN_080407A8) */
#define fw_ref_save       FW_FN(0x080407A8, void (*)(void))
#define fw_ref_redraw     FW_FN(0x080392BC, void (*)(void))      /* redraw flags the stock handler sets after a reference change */
#define fw_ref_info       FW_FN(0x080391F8, void (*)(int))       /* (slot): the stock status line about that reference */
/* wave file: popup 8, a frame, 1:/wave<n>.csv from the capture of channel src, popup 0x25, a frame
 * (FUN_080242C4(name index, src); the name is read from FW_WAVE_NAME again inside) */
#define fw_wave_save      FW_FN(0x080242C4, void (*)(int, int))
/* the screen to the file `path` (FUN_080410A0). Not its stock wrapper FUN_0803C3B0(n): that one appends 16 bytes of
 * its own stack, which nothing has set, to "1:/image<n>.bmp" before it calls this (a stock bug; scope_lists.c act_image) */
#define fw_image_write    FW_FN(0x080410A0, void (*)(const char *))
/* the display task (FUN_0801858C; 1 = with the flush, which is our overlay_flush). The stock
 * handlers of image save, wave save and Auto call it from the key task; here it is only called
 * from the main loop (sm_run_pending), never from inside the display task */
#define fw_display        FW_FN(0x0801858C, void (*)(int))

/* original Save-menu (menu 4, page 0) handlers that the patch wraps */
#define fw_save_key       FW_FN(0x0801C96A, void (*)(int))
#define fw_save_enter     FW_FN(0x0801CC60, void (*)(int))
#define fw_save_label     FW_FN(0x0801CBC0, void (*)(void *, int))

/* --- variables and tables --------------------------------------------------------------- */
#define FW_MODE           (*(volatile uint8_t *)FWA(0x20001C60))   /* 0 = oscilloscope */
#define FW_DEPTH_IDX      (*(volatile uint8_t *)FWA(0x20001D09))   /* 0 = 4K, 1 = 8K */
#define FW_DEPTH_TABLE    ((const uint32_t *)FWA(0x08047B48))      /* {4000, 8000} */
#define FW_FIFO_REG       ((const uint8_t *)FWA(0x08047EFF))       /* sample FIFO register per channel */
#define FW_MENU_DIRTY     (*(volatile uint8_t *)FWA(0x2000278E))   /* set by every menu enter function */
#define FW_MENU_CUR       (*(volatile uint8_t *)FWA(0x2000C76C))   /* the current menu (6 = Decode) */
#define FW_MENU_VISIBLE   (*(volatile uint8_t *)FWA(0x2000279A))   /* 1 while the menu bar is showing */
/* soft key k (0..3): 12-byte records at 0x2000279C */
#define FW_KEY_REDRAW(k)  (*(volatile uint8_t *)(FWA(0x200027A4) + 12 * (k)))
#define FW_KEY_ENABLED(k) (*(volatile uint8_t *)(FWA(0x200027A6) + 12 * (k)))

/* The firmware's only FatFs file object (FIL + its 4 KB sector buffer). Used only between an
 * f_open and f_close inside one main-loop step (save/load), so it can be borrowed as scratch
 * from a key handler. Zero it afterwards: FatFs then treats it as an invalid (closed) object. */
#define FW_FILE_SCRATCH   ((int8_t *)FWA(0x2000D80C))
#define FW_FILE_SCRATCH_N 4132u
/* the same object as a FIL: fs @0, flag @6, fsize @12, sclust @16, dir_sect @28 */
#define FW_FIL            ((void *)FWA(0x2000D80C))
#define FW_FIL_U32(off)   (*(volatile uint32_t *)(FWA(0x2000D80C) + (off)))
#define FW_FIL_FLAG       (*(volatile uint8_t *)(FWA(0x2000D80C) + 6))
#define FW_FATFS          (uint32_t)FWA(0x2000C7DC)                         /* the mounted volume "1:" */
#define FW_USB_HID        (*(volatile uint8_t *)FWA(0x20001DC5))   /* 1 = SCPI device, 0 = USB drive */
#define FW_RATE_IDX       (*(volatile uint8_t *)FWA(0x20001BE8))   /* sample-rate index (table 0x08047B50) */
#define FW_MS             (*(volatile uint32_t *)FWA(0x200003A8))  /* free-running 1 ms tick (SysTick) */
/* Key scan state (FUN_0803A67C, FUN_0803A5CC). The scan returns an arrow (11..14) on every pass
 * while it is down; every other key once, on release. */
#define FW_KEY_LATCH      (*(volatile uint8_t *)FWA(0x2000050A))   /* key the scan sees down; an arrow's code stays after its release */
#define FW_KEY_HOLD_MS    (*(volatile uint32_t *)FWA(0x20000084))  /* arrow pacing: ms since the first step (the tick counts it while non-zero) */
#define FW_KEY_SLOT       (*(volatile uint32_t *)FWA(0x20000494))  /* ... FW_KEY_HOLD_MS / 100 when a step was last considered */
#define FW_KEY_FIRST      (*(volatile uint32_t *)FWA(0x20000498))  /* ... 1 = this press has had its first step; the scan clears all three on release */
/* A remote key: `:PRACTISE:KEYSET n` stores n here (0x0803F614); the key task takes it on its next
 * pass instead of running the scan and clears it (0x080203C4-0x080203D4). No release follows. The
 * scan's release of an arrow is FUN_0803A5CC(1) = hold 0, slot 100, first 0, called on every pass
 * that finds no key down while FW_KEY_LATCH still holds an arrow (0x0803A72E-0x0803A740). */
#ifdef FW_OLD_GEN                              /* o07 has no such byte: ours, and key_scan_hook (decode_ui.c) gives it to the key task */
extern volatile uint8_t og_remote;
#define FW_KEY_REMOTE     og_remote
#else
#define FW_KEY_REMOTE     (*(volatile uint8_t *)FWA(0x20000500))
#endif

#define FW_FIL_BUF        ((uint8_t *)FWA(0x2000D830))             /* its 4 KB sector buffer (FIL + 36) */

/* channel records, 0x30 bytes each from 0x20001C70 (FUN_08012A54): +0 on, +4 zero line in codes. The old generation (o07,
 * OWON's V7.1.1) has 0x18 bytes: the same first five words, then the V/div index and the V/div as a number (below) */
#ifndef FW_CH_STRIDE
#define FW_CH_STRIDE 0x30
#endif
#define FW_CH_ON(ch)      (*(volatile uint8_t *)(FWA(0x20001C70) + FW_CH_STRIDE * (ch)))
#define FW_CH_POS(ch)     (*(volatile int16_t *)(FWA(0x20001C74) + FW_CH_STRIDE * (ch)))
#define FW_CH_COUPLING(ch) (*(volatile uint8_t *)(FWA(0x20001C78) + FW_CH_STRIDE * (ch)))   /* 0 DC, 1 AC, 2 GND */
/* +0x18: V/div at the probe tip, a double (FUN_08023A2C); the two words, low first */
#ifdef FW_OLD_GEN
/* o07: +0x14, the V/div at the probe tip as a number, 40000 = 1 V (measured in the emulator over 100 mV .. 10 V and 1X .. 10000X) */
#define FW_CH_VDIV_I(ch)  (*(volatile int32_t *)(FWA(0x20001C80) + 4 + FW_CH_STRIDE * (ch)))
#else
#define FW_CH_VDIV_W(ch)  ((const volatile uint32_t *)(FWA(0x20001C88) + 0x30 * (ch)))
#endif
/* screen window (FUN_08040CBC / FUN_080421DC): first sample of column 0 (low word of a 64-bit
 * value), samples per column (float), first and last column with data */
#define FW_WIN_START      (*(volatile uint32_t *)FWA(0x20000140))
#define FW_WIN_SPC        (*(volatile float *)FWA(0x20001BE0))
#define FW_WIN_C0         (*(volatile int32_t *)FWA(0x2000015C))
#define FW_WIN_C1         (*(volatile int32_t *)FWA(0x20000160))
/* reference traces R1..R4: shown (u8) and loaded (u32) flags; FUN_08033B60 writes 0x75 from them.
 * Shown is written by the reference list (scope_lists.c), loaded for R4 by analyze.c (0, when an
 * analysis trace replaces what the slot held) */
#define FW_REF_SHOWN(i)   (*(volatile uint8_t *)(FWA(0x20001DBC) + (i)))
#define FW_REF_VALID(i)   (*(volatile uint32_t *)(FWA(0x20002914) + 4 * (i)))
#define fw_ref_mask_update FW_FN(0x08033B60, void (*)(void))
/* generator: program the current waveform (FUN_08013DF0); the sine table is only re-uploaded
 * when this flag is 0 (DAT_2000F9CC) */
#define fw_gen_program    FW_FN(0x08013DF0, void (*)(void))
/* (2026-12-13, the Bode sweep) The generator's settings block (settings + 0x170) and two of its routines. The waveform
 * (0 = sine), the amplitude in mVpp at the load, the output flag (== 1: on). fw_gen_out("ON" / "OFF") is the handler
 * of SCPI `:CHANnel`: the flag and the output's two FPGA registers, nothing else (no mode test, no drawing).
 * fw_gen_clamp brings amplitude and offset into their limits (10 mV steps; 20 mVpp .. 5 Vpp into High Z less twice
 * the offset) and recomputes the levels derived from them; fw_gen_program then plays the settings. Not used: the
 * handler of `:FUNCtion`, which switches the output on whatever it is given. */
#define FW_GEN_WAVE       (*(volatile uint8_t *)FWA(0x20001DD0))
#define FW_GEN_AMPL       (*(volatile int32_t *)FWA(0x20001DE8))
#define FW_GEN_ON         (*(volatile uint32_t *)FWA(0x20001E30))
#define fw_gen_out        FW_FN(0x0802C3D8, int (*)(const char *))
#define fw_gen_clamp      FW_FN(0x0803EC00, void (*)(void))
/* The model. The whole family (HDS2102/2202, HDS242/272, the HDS300 "SE" models) runs this program and decides every
 * variant from the internal model name the factory block holds (analysis/firmware_compare/README.md); the start-up
 * code copies the block to RAM. FUN_08016D8C is the stock test for a generator: an 'S' after the fourth character
 * and before the '_'. */
#define FW_MODEL          ((const char *)FWA(0x20001E8C))                 /* "HDS2202S_LS", at most 20 bytes */
/* the MCU's internal flash as memory (512 KB): only read, by `:MEMory? F` (decode_ui.c flash_send). Plain loads: no
 * flash controller register is named anywhere in the patch (tools/check_package.py checks that) */
#define FW_FLASH          ((const uint8_t *)FWA(0x08000000))
#define FW_FLASH_SIZE     0x80000u
#define fw_has_generator  FW_FN(0x08016D8C, int (*)(void))
#define FW_GEN_TABLE_OK   (*(volatile uint32_t *)FWA(0x2000F9CC))

/* Two spare bytes of the stock settings structure (0x20001C60, 0x868 bytes) for settings of ours
 * that the firmware then remembers: it writes the whole structure to 1:/system/table.bin at
 * power-off (FUN_08047480: checksum over 0x868 bytes at 0x080474A4, written whenever it changed)
 * and copies the file back at the start (FUN_08040138, 0x0804016A); without a valid file, and
 * after every firmware install, the bytes are 0 (the structure is in .bss, zeroed by the start-up
 * code). They are +0x1EC and +0x1ED: after the checksum of a saved setup (+0x1E8, a 4-byte store at
 * 0x080409E8), before the factory block (+0x1F0), outside the 0x1EC bytes that Save / Recall of a
 * setup copies (0x08040400). No stock instruction addresses +0x1EC..+0x1EF: checked over the whole
 * image for constant base + offset, register-indexed arrays and the generator-block pointer
 * (highest offset +0x1E1); the stock menus and SCPI handlers never see them.
 * 0 or anything unknown = stock palette / side layout, the menu keys "Arrows first". */
#define FW_SET_THEME      (*(volatile uint8_t *)FWA(0x20001E4C))   /* 1..4 = theme (theme.h) */
#define FW_SET_STYLE      (*(volatile uint8_t *)FWA(0x20001E4D))   /* 0..3: bit 0 = the lists full width, bit 1 = Menu keys "List first" (step 68); read it with sm_style() */
/* +0x1EE, from the same scan: 1 = the Trigger / CH / Hori / Measure / Save / System keys open the
 * stock soft-key menus and the stock popups are left as they are; anything else (0 after an
 * install) = our lists, and one-line stock popups on the bottom line of the plot */
#define FW_SET_MENUS      (*(volatile uint8_t *)FWA(0x20001E4E))

/* --- stock state the list menus of scope_lists.c read (and, where noted, write) --------------- */
/* Menu Time countdown in ms: the key task reloads it on every key before the handler runs
 * (FUN_0804049C, key_task 0x080203BC), the 1 ms tick counts it down (FUN_080304E4), and at 0 the
 * display task hides the stock bar (FUN_0803DB58) */
#define FW_MENU_TIMER     (*(volatile uint32_t *)FWA(0x20000398))
/* 1 = the hidden key mode entered with Hori Hori Hori F1 F1 F2 F2 F3 F3 F4 (FUN_0803D550):
 * scope_key_handler then sends every key to FUN_08019618 */
#ifdef FW_OLD_GEN                              /* (o07: its scope key handler 0x08039884 knows no factory key mode) */
#define FW_FACTORY_KEYS   (0)
#else
#define FW_FACTORY_KEYS   (*(volatile uint8_t *)FWA(0x20002782))
#endif
#define FW_FACTORY_MENU   (*(volatile uint8_t *)FWA(0x200004F8))   /* 1 = the factory menu (menu 8) is unlocked: its items make the arrows calibrate */
#define FW_SEL_CH         (*(volatile uint8_t *)FWA(0x200001CA))   /* the selected channel, 0 / 1 */
/* trigger settings; source, slope and coupling are written as the stock menu handler does */
#define FW_TRIG_SRC       (*(volatile uint8_t *)FWA(0x20001CD0))   /* 0 CH1 / 1 CH2 */
#define FW_TRIG_COUPLING  (*(volatile uint8_t *)FWA(0x20001CD1))   /* 0 DC / 1 AC */
#define FW_TRIG_SLOPE     (*(volatile uint8_t *)FWA(0x20001CD2))   /* 0 rising / 1 falling */
#define FW_TRIG_SWEEP     (*(volatile uint8_t *)FWA(0x20001CD3))   /* 0 auto / 1 normal / 2 single */
/* channel records (see FW_CH_ON): +0x0C bandwidth limit, +0x10 voltage ratio index 0..4, +0x28
 * current ratio index 0..2, +0x29 unit (0 V / 1 A) */
#define FW_CH_BW(ch)      (*(volatile uint8_t *)(FWA(0x20001C7C) + FW_CH_STRIDE * (ch)))
#define FW_CH_PROBE_V(ch) (*(volatile uint8_t *)(FWA(0x20001C80) + FW_CH_STRIDE * (ch)))
#ifdef FW_OLD_GEN                              /* o07: volts only */
#define FW_CH_PROBE_A(ch) (0)
#define FW_CH_UNIT(ch)    (0)
#else
#define FW_CH_PROBE_A(ch) (*(volatile int8_t *)(FWA(0x20001C98) + 0x30 * (ch)))
#define FW_CH_UNIT(ch)    (*(volatile uint8_t *)(FWA(0x20001C99) + 0x30 * (ch)))
#endif
#define FW_CH_CAPTURED(ch) (*(volatile uint8_t *)(FWA(0x200001D8) + (ch)))  /* 0 = not in the stopped capture (FUN_08012B38) */
/* the stock user-ratio editor (current probe): 2 = off, else the channel being edited; the digit
 * under its cursor, 0..5; the text "1.00000V/A" per channel (15 bytes each). Both bytes are written:
 * the editor is switched on for one FUN_080106B0 call only, and the digit is kept across it. */
#ifndef FW_OLD_GEN
#define FW_PROBE_EDIT     (*(volatile uint8_t *)FWA(0x20000541))
#define FW_PROBE_DIGIT    (*(volatile int8_t *)FWA(0x20000540))
#define FW_PROBE_USER(ch) ((const char *)(FWA(0x2000E854) + 15 * (ch)))
#endif
#define FW_ACQ_MODE       (*(volatile uint8_t *)FWA(0x20001D08))   /* 0 sample / 1 peak detect */
#define FW_XY             (*(volatile uint8_t *)FWA(0x20001D30))
#define FW_REFRESH        (*(volatile uint8_t *)FWA(0x20001D34))   /* 0 high / 1 low (a 32-bit variable) */
#define FW_COUNTER        (*(volatile uint32_t *)FWA(0x20001D38))  /* written: the stock menu key only toggles it */
#define FW_TB_IDX         (*(volatile uint8_t *)FWA(0x20001D20))   /* time base index 0..FW_TB_COUNT - 1 */
#ifndef FW_TB_COUNT                               /* (the old generation: its table gives it, 35 or 36) */
#define FW_TB_COUNT       37u
#endif
#define FW_TB_TEXT(i)     (*(const char *const volatile *)(FWA(0x20001B48) + 4 * (i)))   /* its name, "1.0ms" (table built at the start) */
#define FW_HPOS           (*(volatile int32_t *)FWA(0x20001D10))   /* horizontal position in counts */
#define FW_ROLL           (*(volatile uint8_t *)FWA(0x20000130))   /* 1 = roll mode (FUN_08040A3C; a 32-bit variable) */
#define FW_ROLL_TB        (*(volatile uint8_t *)FWA(0x20000120))   /* the time base index from which FUN_08040A3C rolls (auto sweep, XY off);
                                                               * set once at start-up to the index of 100 ms/div, read nowhere else */

/* --- stock state of the Measure / Cursor and Save menus (scope_lists.c, step 2b) ---------------- */
/* the stock popup: 1 while one is up (set by FUN_0801AFE4, cleared by FUN_0802FCFC and by the popup
 * drawer FUN_0801B044 when its countdown is over), and which one (written by FUN_0801AFE4 only) */
#define FW_POPUP_ON       (*(volatile uint8_t *)FWA(0x2000272E))
#define FW_POPUP_ID       (*(volatile uint8_t *)FWA(0x2000051F))
/* what the arrows adjust with the menus closed: 0 trigger, 1 channel, 2 cursors, 3 horizontal.
 * Written (2) when a cursor row is used, as the stock Cursor key does (FUN_080412E8(2)) */
#define FW_FOCUS          (*(volatile uint8_t *)FWA(0x20000501))
#define FW_MEAS_PANEL     (*(volatile int32_t *)FWA(0x20001D54))   /* 1 = the measurement panel is on */
#define FW_MEAS_ITEM(ch, i) (*(volatile int32_t *)(FWA(0x20001D58) + 0x30 * (ch) + 4 * (i)))   /* item i = 0..11 of channel ch: 0 off, 1 on */
#define FW_MEAS_SRC       (*(volatile uint8_t *)FWA(0x20000250))   /* the channel whose items fw_meas_item toggles (the stock "Source" key); written */
/* cursors: type 0 CH1 voltage / 1 CH2 voltage / 2 time / 3 none; mode 0 voltage / 1 time / 2 off;
 * the channel of a voltage cursor; the active cursor 0 A / 1 B / 2 both. All four are written, as
 * the stock type list (menu2_sub2_key) and A / B / AB keys (menu2_sub1_key) write them */
#define FW_CUR_TYPE       (*(volatile uint8_t *)FWA(0x20001D51))
#define FW_CUR_MODE       (*(volatile uint8_t *)FWA(0x2000024C))
#define FW_CUR_CH         (*(volatile uint8_t *)FWA(0x20001D50))
#define FW_CUR_SEL        (*(volatile uint8_t *)FWA(0x20002540))
/* the read-out values, i = 0 cursor A, 1 cursor B, 2 their difference: voltages as doubles at
 * 0x20002510 / 18 / 30 (their address, for fw_cursor_volt_text), times as i64 at 0x20002520 / 28 / 38 */
#define FW_CUR_VOLT(i)    ((const void *)(FWA(0x20002510) + ((i) < 2 ? 8 * (i) : 0x20)))
#define FW_CUR_TIME(i)    (*(const volatile int64_t *)(FWA(0x20002520) + ((i) < 2 ? 8 * (i) : 0x18)))
/* Save menu selections (all written, as the stock keys cycle them; 4 choices each on this model) */
#define FW_SETUP_SLOT     (*(volatile uint8_t *)FWA(0x200002F4))   /* 0..3 = S1..S4 */
#define FW_FILE_TYPE      (*(volatile uint8_t *)FWA(0x200002F5))   /* 1 = image, else wave */
#define FW_WAVE_NAME      (*(volatile int8_t *)FWA(0x200002F6))    /* 0..3 = wave1..wave4 (.csv) */
#define FW_IMAGE_NAME     (*(volatile uint8_t *)FWA(0x200002F7))   /* 0..3 = image1..image4 (.bmp) */
#define FW_WAVE_SRC       (*(volatile uint8_t *)FWA(0x200002F8))   /* 0 CH1 / 1 CH2 */
#define FW_REF_SRC        (*(volatile uint8_t *)FWA(0x20002910))   /* reference: the channel to capture */
#define FW_REF_SLOT       (*(volatile int8_t *)FWA(0x20002924))    /* ... and the slot, 0..3 = R1..R4 */
/* the settings block a setup file holds: 0x1EC bytes from the device mode byte on (0x20001C60), the
 * last four of them its checksum; written by the recall (as the stock recall copies it, 0x08040400) */
#define FW_SETTINGS       ((volatile uint8_t *)FWA(0x20001C60))
#define FW_SETTINGS_N     FW_SETUP_N

/* --- the stock System menu (5) as a list, its guarded actions, and the stock popups (scope_lists.c,
 * step 2c). From analysis/stock_menus.md 1.3, 1.6 and 7, each read again in the decompile; the
 * disassembly was read for every address and width here (key task 0x080203BC, scan 0x0803A67C,
 * FUN_080412F4 / FUN_08041318, FUN_0801AFE4 / FUN_0802FCFC, the three reload routines, FUN_080329F0,
 * FUN_08021E70, FUN_080276A4). ------------------------------------------------------------------ */
/* A stock string, from the English table (tools/build_patch.py points every language at it) */
#define FW_STR(id)        (*(const char *const *)(FWA(0x08048A70) + 4 * (FW_STR_FIRST + FW_SID(id))))
/* Display and system settings: the byte the stock key cycles, then the stock routine that applies it
 * (menu5_sub1_key 0x08022604). Brightness 0..9 = 10..100 %; backlight time 0..3 = 30 s, 60 s, 120 s,
 * unlimited; menu time 0..4 = 5, 10, 20, 30, 60 s; shutdown time 0..3 = 10, 30, 60 min, unlimited.
 * The three reload routines index a table with the byte: it is put in range first. */
#define FW_SET_BRIGHT     (*(volatile uint8_t *)FWA(0x20001DC0))
#define FW_SET_BACKLIGHT  (*(volatile uint8_t *)FWA(0x20001DC1))
#define FW_SET_MENUTIME   (*(volatile uint8_t *)FWA(0x20001DC2))
#define FW_SET_SHUTDOWN   (*(volatile uint8_t *)FWA(0x20001DC4))
#define fw_brightness     FW_FN(0x080329F0, void (*)(unsigned))  /* (percent): the backlight PWM, FPGA 0xAD */
#define fw_backlight_load FW_FN(0x0804046C, void (*)(void))      /* countdown 0x20000394 from its byte */
#define fw_menutime_load  FW_FN(0x0804049C, void (*)(void))      /* FW_MENU_TIMER from its byte */
#define fw_shutdown_load  FW_FN(0x080404D4, void (*)(void))      /* countdown 0x2000039C from its byte */
/* USB as FW_USB_HID says (1 the command device, 0 the drive): disconnects and enumerates again
 * (FUN_08021E70, after the stock key has toggled the byte) */
#define fw_usb_apply      FW_FN(0x08021E70, void (*)(void))
/* what the key task reloads the Menu Time countdown with on every key (the table FUN_0804049C reads) */
#define FW_MENU_RELOAD    (*(const uint32_t *)(FWA(0x080483F8) + 4 * FW_SET_MENUTIME))
/* About: what FUN_080276A4 puts into the four lines of popup 0x11 (Model / SN / Ver / Checksum). The
 * model is left out when 0x20001ECA is set, the version and the checksum come from the second
 * strings when 0x20001EC9 / 0x20001EC8 are; else the checksum is the word, printed "%08x" */
#define FW_ABOUT_MODEL    (*(volatile uint8_t *)FWA(0x20001ECA) ? "" : (const char *)FWA(0x20001EA0))
#define FW_ABOUT_SN       ((const char *)FWA(0x20001E78))
#define FW_ABOUT_VER      ((const char *)(*(volatile uint8_t *)FWA(0x20001EC9) ? (uint32_t)FWA(0x20001F83) : (uint32_t)FWA(0x20001E64)))
#define FW_ABOUT_SUM_TEXT (*(volatile uint8_t *)FWA(0x20001EC8) ? (const char *)FWA(0x20001F97) : (const char *)0)
#define FW_ABOUT_SUM      (*(volatile uint32_t *)FWA(0x200019E8))
/* The stock confirmation of Default setting, Default (factory reset) and Auto Calibration
 * (menu5_sub0_key 0x080224DC): the first press of the key raises the popup and stores bit 0 = a
 * confirmation waits, bits 4..7 = the soft key (0..3) that gives it. While bit 0 is set the key task
 * drops every key but that one and Back, which writes 0 and takes the popup off (0x08020422-0x0802045C).
 * Written (0) only to cancel as Back does, when the stock bar the key is on has gone. */
#define FW_CONFIRM        (*(volatile uint8_t *)FWA(0x200004F2))
/* sub-page of the current menu (also: the page to go back to := its page), page of the current menu */
#define fw_menu_subpage   FW_FN(0x080412F4, void (*)(int))
#define fw_menu_page      FW_FN(0x08041318, void (*)(int))
/* Is a key really down? The SysTick scan stores the state of the key matrix here every 20 ms
 * (0x3FF = nothing; written in one piece, FUN_080304E4), and the key scan FUN_0803A67C looks it up
 * in the table of the 21 key codes. A key injected over USB (`:PRACTISE:KEYSET`, `:DECode KEY`)
 * reaches the key task without either. */
#ifdef FW_RAW_FN                                 /* (the older half of the old generation has no such word: its key task scans the matrix itself, by this routine; no key: 0x3FF) */
#define FW_KEY_RAW        ((uint32_t)((uint16_t (*)(void))FW_RAW_FN)())
#else
#define FW_KEY_RAW        (*(volatile uint32_t *)FWA(0x200000C8))
#endif
#define FW_KEY_CODE(k)    (*(volatile uint16_t *)(FWA(0x200004C8) + 2 * (k)))
/* The power key (PA0, high = pressed; input with pull-down, FUN_0803F3E4): GPIOA's input register. */
#define FW_POWER_KEY      (*(volatile uint32_t *)0x40010808u & 1u)
/* soft key k (0..3) is drawn pressed: set by the key scan only (FUN_0802E830(k), 0x0803A6BE..),
 * while that key is held down with the stock bar visible; cleared after the key's handler */
#define FW_KEY_HILITE(k)  (*(volatile uint8_t *)(FWA(0x200027A7) + 12 * (k)))
/* the stock popup's countdown in ms (FUN_0801AFE4: 3000, 1000 for a value popup, 10000000 for one
 * that stays until a key; the 1 ms tick counts it down, FUN_0802FCFC writes 0). While it is not 0
 * the popup routine FUN_0801B044 switches the popup on again and draws it, on every display pass. */
#define FW_POPUP_MS       (*(volatile uint32_t *)FWA(0x2000008C))

/* multimeter (mode 2): the reading as displayed, refreshed every 100 ms by FUN_0801509C */
#define FW_DMM_VALUE      ((const char *)FWA(0x20002ABE))          /* "1.2345", "OL" (10 bytes) */
#define FW_DMM_UNIT       ((const char *)FWA(0x200003C1))          /* " V", " k" + UTF-8 Omega (8 bytes) */
#define FW_DMM_FUNC       (*(volatile uint8_t *)FWA(0x20001944))   /* 1 ACV 2 DCV 3 diode 4 C 5 R 6 ACA 7 DCA 8 cont. */
#define FW_DMM_HOLD       (*(volatile uint8_t *)FWA(0x200003C9))

/* --- what the meter screen (meter.c, step 3) reads of the multimeter besides the four above. From
 * analysis/device/dmm_and_generator.md 1.3, 1.5 and 1.8 and the decompile of the parser FUN_08019784,
 * the formatter FUN_0801509C and the label routines FUN_08035DA0 / FUN_08037130 / FUN_08035A44;
 * address and width of each also in the RAM map of the memory study (analysis/memscan). Read only,
 * except FW_DMM_FRAME. ------------------------------------------------------------------------- */
#define FW_DMM_RANGE      (*(volatile uint8_t *)FWA(0x200003C8))   /* index of the range label: V 0..4 = 200mV 2V 20V 200V 1000V (AC 750V); A 0..2 = 200mA 2A 10A; R 0..6 = 200 2k 20k 200k 2M 20M 100M; C 0..7 = 20nF 20nF 200nF 2uF 20uF 200uF 2mF 20mF */
#define FW_DMM_AUTO       (*(volatile uint8_t *)FWA(0x20001964))   /* 1 = auto range (frame byte 6 bit 5; capacitance always) */
#define FW_DMM_REL        (*(volatile uint8_t *)FWA(0x20001965))   /* 1 = REL is on: the reading is relative */
#define FW_DMM_REL_TEXT   ((const char *)FWA(0x20002AC8))          /* ... to this reference, with its unit: "1.2345 V" (10 bytes) */
#define FW_DMM_VSEL       (*(volatile uint8_t *)FWA(0x20001DC8))   /* voltage: 1 = the V function (chip code 3), 0 = the mV function (code 1) */
#define FW_DMM_ASEL       (*(volatile uint8_t *)FWA(0x20001DC9))   /* current: 2 = A, 1 = mA, 0 = uA */
/* The parser stores 1 here (a 32-bit store, 0x080197CE) each time it takes a frame of the chip from
 * the receive slots, before the reading is formatted in the same main-loop step. No stock
 * instruction reads the word (RAM map: one access, that store), so the meter screen writes 0 to it
 * after it has used the reading: one statistics sample per frame of the chip. */
#define FW_DMM_FRAME      (*(volatile uint32_t *)FWA(0x20001970))
/* The stock multimeter renderer FUN_0803DEA8 is not run on a display pass that the meter screen
 * takes (fw/strip_pixel.S dmm_hook stands at the display task's call of it). What it did on every
 * pass besides drawing its screen, meter.c then does itself, with the same routines: the reload of
 * the 5-minute timer of the multimeter chip (FUN_0804048C: one store), fw_menu_showhide(1), and the USB and battery
 * signs of the header (FUN_08047194, FUN_08044A8C: each draws when its redraw flag is 1 - the
 * renderer sets both flags on every pass - and clears the flag; the battery's also takes one
 * sample of the battery voltage for the average of 200 that the firmware works with). */
#define fw_dmm_alive      FW_FN(0x0804048C, void (*)(void))

/* --- the multimeter from scope mode (meter.c meter_scope_*, step 38; analysis/meter_on_scope_plan.md and
 * analysis/device/dmm_and_generator.md 1.1 - 1.8). ------------------------------------------------------------------ */
/* FUN_0801425C(n): n = 0..7 one of the eight relay / GPIO configurations (0 V, 1 mV, 2 A, 3 mA, 5 Ohm / Cont. /
 * Diode, 6 Cap.), n = 8..14 the byte n - 8 to the chip (0 SELECT, 1 HOLD, 2 REL, 3 RANGE, 6 AUTO) */
#define fw_dmm_cmd        FW_FN(0x0801425C, void (*)(int))
/* FUN_0801509C: the main loop's multimeter step - every 100 ms (its own countdown) the parser FUN_08019784 takes the
 * newest frame of the chip and the reading is formatted into FW_DMM_VALUE / FW_DMM_UNIT - only while FW_MODE == 2 */
#define fw_dmm_step       FW_FN(0x0801509C, void (*)(void))
/* FUN_08019EA4(1): the start the Mode key does on entering multimeter mode when the 5-minute timer is 0: the board's
 * power on (FPGA 0xAA bit 0), 500 ms, the byte 0xEE, configuration 0 (DC V) */
#define fw_dmm_start      FW_FN(0x08019EA4, void (*)(int))
/* FUN_0801506C: 150 ms of buzzer clicks, after the stock soft key has chosen Ohm or Cap. */
#define fw_dmm_click      FW_FN(0x0801506C, void (*)(void))
/* GD32 usart_interrupt_enable / _disable (FUN_08043146 / FUN_0804312C) with (USART1, RBNE): how the stock mode
 * switch starts and stops listening to the chip (on in multimeter mode only; every switch to the other modes and a
 * start in them turn it off) */
#define fw_usart_int_on   FW_FN(0x08043146, void (*)(uint32_t, uint32_t))
#define fw_usart_int_off  FW_FN(0x0804312C, void (*)(uint32_t, uint32_t))
#define FW_USART1         0x40004400u
#define FW_USART_RBNE     0x305u                                /* CTL0 (0x0C) bit 5 */
#define FW_USART1_CTL0    (*(volatile uint32_t *)0x4000440Cu)  /* bit 5 = 1: the receive interrupt is on */
#define FW_DMM_POWER      (*(volatile uint8_t *)FWA(0x20001980))    /* the copy of FPGA 0xAA: bit 0 = the meter board is powered */
/* The 5-minute timer of the meter (ms, counted down by the 1 ms tick; FUN_0804048C sets 300000): in the other modes
 * the display task FUN_0801858C switches the board off when it is 0 (FUN_0803654C), and the Mode key starts the meter
 * again (fw_dmm_start) when it finds it 0 */
#define FW_DMM_TIMER      (*(volatile uint32_t *)FWA(0x200003A0))
#define fw_icon_usb       FW_FN(0x08047194, void (*)(void *))
#define fw_icon_bat       FW_FN(0x08044A8C, void (*)(void *))
#define FW_ICON_USB_DRAW  (*(volatile uint8_t *)FWA(0x20002678))
#define FW_ICON_BAT_DRAW  (*(volatile uint8_t *)FWA(0x20002684))
/* The glyphs of the stock reading (FUN_08032AE4): 16 of 40 x 70 pixels, 5 bytes a row, the leftmost
 * pixel in bit 7, for "-./0123456789", then a blank, 'L' and 'O'. The table ends where font 4 starts. */
#define FW_DMM_DIGITS     ((const uint8_t *)FWA(0x08052122))
/* The sector buffer of the USB drive (analysis/memory_reclaim.md 4 b, 5.3): 4096 bytes that only
 * FUN_0803F640 uses, from the USB interrupt, while the scope is the drive (FW_USB_HID == 0, also
 * during a firmware update). With FW_USB_HID == 1 no stock instruction touches it. The stock stack
 * (0x2000F9E8 up) is 276 bytes above its end and is known to overflow: data goes at its low end. */
#define FW_MSC_BUF        ((uint8_t *)FWA(0x2000E8D4))
#define FW_MSC_BUF_N      4096u
/* The fourth and last spare byte of the stock settings (+0x1EF; see FW_SET_THEME for the scan that
 * found the four unused and for how the firmware saves them): 1 = the stock multimeter screen;
 * anything else = the meter screen of meter.c, with its options in bits 2..7 (bits 0 and 1 are 0) */
#define FW_SET_METER      (*(volatile uint8_t *)FWA(0x20001E4F))

/* Eight bytes of the stock .bss that no stock instruction writes or reads: the last record of the SCPI
 * command tree's link array, 0x2000154C + 8 * 125. The tree builder FUN_0801D7B8 makes 124 nodes and
 * uses the records 1..124; the next address any stock code uses is 0x2000193C (the whole image
 * scanned for constant and base + offset accesses, and the builder run in emulation with every
 * access checked: experiments/ram/scpi_table/README.md "Which RAM becomes free";
 * analysis/memory_reclaim.md 4 a). The stock start-up code zeroes them before main, at every start.
 * The first word counts the readings of the multimeter chip for `:DECode? M` (meter.c): a number
 * whose loss or damage changes one word of a USB reply and nothing else. */
#define FW_SCPI_SPARE     (*(volatile uint32_t *)FWA(0x20001934))

/* label regions: 0x1F = menu title, 0x21..0x24 = soft keys 1..4 */
#define REGION_TITLE      FW_REGION(0x1F)
#define REGION_KEY(k)     (FW_REGION(0x21) + (k))
#define STR_RAW           FW_STR_NONE   /* "string id" that makes fw_draw_label use the text pointer */
#define STR_SAVE          6      /* "Save" */

#endif
