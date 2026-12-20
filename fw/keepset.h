/* Keep the settings across a firmware install (keepset.c). The addresses are those of the stock
 * firmware V2.5.1 (HDS2202S_LS); each was read in the disassembly for this use (FUN_0803F250,
 * FUN_080388BC, FUN_08040138, FUN_08040190, FUN_0804075C, FUN_0801C860, FUN_0802FEA4). This header
 * stands by itself: keepset.c uses nothing of the patch's other sources. */
#ifndef KEEPSET_H
#define KEEPSET_H

#include <stdint.h>
#include "fw_port.h"

#define KS_FN(addr, type) ((type)(uintptr_t)((FWA(addr)) | 1u))

/* The first 12 bytes of the parameter page 0x0807D000, as the start-up code has copied them to RAM
 * (FUN_08040190) before it decides between a factory reset and a normal start:
 *   +0  the firmware's checksum of its flash (About shows it)
 *   +4  "upgraded": the bootloader writes 1 after it has installed a package (and its own CRC of the
 *       application to +0); the firmware writes 1 when it saves the factory block to flash
 *       (FUN_08040730; +0 stays). The stock start-up answers with the factory reset and writes 0
 *   +8  1 = install 1:/Scope.upp at the next start (written and kept by other code) */
#define KS_CRC            (*(volatile uint32_t *)FWA(0x200019E8))
#define KS_UPGRADED       (*(volatile uint32_t *)FWA(0x200019EC))
/* The factory block: 0x674 bytes at flash 0x0807D800 (the bootloader's "info block"), and its copy
 * inside the settings structure at 0x20001E50 (FUN_0801C080 reads it from flash, in the reset only;
 * a normal start has what table.bin held). Its first 0x78 bytes are six names of 20 bytes: +0x00
 * "HDS200", +0x14 the firmware version (rewritten by the bootloader with every install), +0x28 the
 * serial number, +0x3C the model, +0x50 the model as About shows it, +0x64 the maker
 * (analysis/device/bootloader.md 2; fw_api.h FW_ABOUT_*). */
#define KS_NAMES_LOADED   ((const volatile uint8_t *)FWA(0x20001E50))
#define KS_NAMES_FLASH    ((const uint8_t *)FWA(0x0807D800))
#define KS_NAMES_N        0x78u
/* The settings' USB byte (+0x165): 1 = the command device (HID, SCPI), anything else = the drive.
 * FUN_08021E70 applies it; the normal start calls that after keepset (its third call). The reset's
 * defaults write 1; FUN_08037594 (System held 3.5 s: arm an update) writes 0 before the power-off
 * save of a manual update. */
#define KS_USB_MODE       (*(volatile uint8_t *)FWA(0x20001DC5))
/* GPIOB 12..15 and SPI1 set up for the FPGA's configuration flash (FUN_0801C860). The stock reset
 * calls it straight before the checksum, which reads that flash; a normal start never does. */
#ifdef FW_OLD_GEN                              /* its start-up has set SPI1 up by then (0x0803A57A), and its own reset reads the sum without doing it again */
#define ks_spi1_init()    ((void)0)
#else
#define ks_spi1_init      KS_FN(0x0801C860, void (*)(void))
#endif
/* CRC-32 of the application slot and of the configuration flash (FUN_0802FEA4; its scratch memory
 * is the framebuffer, which the settings load before it has done with) */
#define ks_flash_crc      KS_FN(0x0802FEA4, uint32_t (*)(void))
/* erase the parameter page and write the 12 bytes back from RAM (FUN_0804075C) */
#define ks_param_save     KS_FN(0x0804075C, void (*)(void))

unsigned keepset(void);

#endif
