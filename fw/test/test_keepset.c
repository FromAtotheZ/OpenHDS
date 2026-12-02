/* Host test of fw/keepset.c: the decision that stands in place of the stock firmware's read of the
 * "upgraded" word (keep the settings across a firmware install).
 *
 *   gcc -O2 -Wall -I.. -o test_keepset test_keepset.c && ./test_keepset
 *
 * The three stock routines, the two words and the two copies of the factory block's names are fakes
 * that record what happens and in which order. Whether the stock code around the call does what
 * keepset.c says it does is shown in the emulator (tools/emu/tests/test_step7.py).
 */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define KEEPSET_H                                        /* the fake firmware replaces keepset.h */
static uint32_t f_crc, f_upgraded, f_flash_crc;
static uint8_t f_loaded[0x78 + 8], f_flash[0x78 + 8];    /* the names as loaded with the settings / as flash has them (+ 8 bytes that are not names) */
static char calls[64];
static uint32_t saved[2], first[2];                      /* the two words as the last / the first page save found them */
static unsigned n_saves;
static uint8_t f_usb;                                    /* the settings' USB byte: 1 = the command device, anything else the drive */
#define KS_CRC            (f_crc)
#define KS_UPGRADED       (f_upgraded)
#define KS_USB_MODE       (f_usb)
#define KS_NAMES_LOADED   (f_loaded)
#define KS_NAMES_FLASH    (f_flash)
#define KS_NAMES_N        0x78u
static void ks_spi1_init(void) { strcat(calls, "spi1 "); }
static uint32_t ks_flash_crc(void) { strcat(calls, "crc "); return f_flash_crc; }
static void ks_param_save(void)
{
    strcat(calls, "save ");
    saved[0] = f_crc;
    saved[1] = f_upgraded;
    if (!n_saves++)
        first[0] = saved[0], first[1] = saved[1];
}
unsigned keepset(void);

#include "../keepset.c"

static int failures;
#define CHECK(cond, ...) do { if (!(cond)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static void names(void)                                  /* both copies as on the scope */
{
    memset(f_flash, 0, sizeof f_flash);
    strcpy((char *)f_flash, "HDS200 ");
    strcpy((char *)f_flash + 0x14, "V2.5.1");
    strcpy((char *)f_flash + 0x28, "12345678");
    strcpy((char *)f_flash + 0x3C, "HDS2202S_LS");
    strcpy((char *)f_flash + 0x50, "HDS2202S");
    strcpy((char *)f_flash + 0x64, "OWON");
    memcpy(f_loaded, f_flash, sizeof f_loaded);
}

static unsigned run(uint32_t word, uint32_t stored_crc, uint32_t flash_crc)
{
    f_upgraded = word;
    f_crc = stored_crc;
    f_flash_crc = flash_crc;
    calls[0] = 0;
    n_saves = 0;
    saved[0] = saved[1] = 0xEEEEEEEE;
    f_usb = 0;                                           /* the settings were saved with the scope as the drive (a manual update) */
    return keepset();
}

static int untouched(uint32_t word)
{
    return !calls[0] && f_upgraded == word && f_crc == 0x11111111 && !n_saves && f_usb == 0;
}

int main(void)
{
    unsigned r;
    names();
    /* no install since the last start: 0 back, nothing called, nothing written - whatever was loaded */
    r = run(0, 0x11111111, 0x22222222);
    CHECK(r == 0 && untouched(0), "word 0: returned %u, calls '%s', crc %08x", r, calls, (unsigned)f_crc);
    memset(f_loaded, 0, sizeof f_loaded);
    r = run(0, 0x11111111, 0x22222222);
    CHECK(r == 0 && untouched(0), "word 0, empty settings: returned %u, calls '%s'", r, calls);
    names();

    /* the mark, the settings are this scope's, and the stored checksum is not this firmware's (the
     * bootloader left its own there: an install). First of all the mark leaves the page (a save with
     * the word 0 and the checksum as it was): whatever happens in the new place of the two calls that
     * follow, the next start is an ordinary one. Then SPI1, the checksum, a second save with it. 0 back */
    r = run(1, 0x11111111, 0x22222222);
    CHECK(r == 0 && !strcmp(calls, "save spi1 crc save ") && f_upgraded == 0 && f_crc == 0x22222222 && n_saves == 2 &&
          first[0] == 0x11111111 && first[1] == 0 && saved[0] == 0x22222222 && saved[1] == 0,
          "word 1: returned %u, calls '%s', crc %08x, first save %08x / %u, last %08x / %u, %u saves", r, calls, (unsigned)f_crc,
          (unsigned)first[0], (unsigned)first[1], (unsigned)saved[0], (unsigned)saved[1], n_saves);

    /* the mark, but the stored checksum IS this firmware's: nothing was installed since it was stored.
     * The firmware set the word itself (its save of the factory block to flash, FUN_08040730), to have
     * that block read back from flash by the reset. The mark is handed to the stock test (the reset,
     * which clears the word and saves the page once more itself); the checksum is not touched. */
    r = run(1, 0x22222222, 0x22222222);
    CHECK(r == 1 && !strcmp(calls, "save spi1 crc ") && f_crc == 0x22222222 && n_saves == 1 && saved[0] == 0x22222222 && saved[1] == 0,
          "word 1, the checksum is the firmware's already: returned %u, calls '%s', %u saves, saved %08x / %u", r, calls, n_saves,
          (unsigned)saved[0], (unsigned)saved[1]);
    CHECK(f_usb == 0, "the firmware's own mark: the USB byte is the reset's business, it reads %u", f_usb);

    /* a kept install always comes back as the command device, as every install did while the reset's
     * defaults followed it: the USB byte of the settings is 1 whatever was saved (0 after a manual
     * update, which makes the scope the drive before its power-off save; stock reads anything but 1
     * as the drive) */
    r = run(1, 0x11111111, 0x22222222);
    CHECK(r == 0 && f_usb == 1, "kept install, saved as the drive: returned %u, USB byte %u", r, f_usb);
    f_upgraded = 1, f_crc = 0x11111111, f_usb = 7, calls[0] = 0, n_saves = 0;
    r = keepset();
    CHECK(r == 0 && f_usb == 1, "kept install, USB byte 7: returned %u, USB byte %u", r, f_usb);
    f_upgraded = 1, f_crc = 0x11111111, f_usb = 1, calls[0] = 0, n_saves = 0;
    r = keepset();
    CHECK(r == 0 && f_usb == 1 && n_saves == 2, "kept install, saved as the command device: returned %u, USB byte %u", r, f_usb);
    r = run(1, 0, 0);
    CHECK(r == 1 && !strcmp(calls, "save spi1 crc ") && f_crc == 0 && n_saves == 1 && saved[1] == 0,
          "word 1, both checksums 0: returned %u, calls '%s', %u saves", r, calls, n_saves);

    /* ... and what stands behind the names (flags, calibration) may differ between the file and flash */
    f_loaded[0x78] ^= 0xFF;
    f_loaded[0x7F] ^= 0x01;
    r = run(1, 0x11111111, 0x22222222);
    CHECK(r == 0 && n_saves == 2 && f_upgraded == 0, "word 1, bytes behind the names differ: returned %u, %u saves", r, n_saves);
    names();

    /* the mark, but the settings are not this scope's under this firmware: the mark handed to the stock
     * test (its reset), nothing touched. An empty file (all zero), each single byte of the names. */
    memset(f_loaded, 0, sizeof f_loaded);
    r = run(1, 0x11111111, 0x22222222);
    CHECK(r == 1 && untouched(1), "word 1, empty settings: returned %u, calls '%s'", r, calls);
    for (unsigned i = 0; i < 0x78; i++) {
        names();
        f_loaded[i] ^= 0x20;
        r = run(1, 0x11111111, 0x22222222);
        CHECK(r == 1 && untouched(1), "word 1, byte %u of the names differs: returned %u, calls '%s'", i, r, calls);
    }
    names();
    strcpy((char *)f_flash + 0x14, "V2.5.2");            /* another stock version was installed */
    r = run(1, 0x11111111, 0x22222222);
    CHECK(r == 1 && untouched(1), "word 1, another version in flash: returned %u, calls '%s'", r, calls);
    names();

    /* anything else is not the bootloader's mark: handed to the stock test as it is (its reset), nothing touched */
    static const uint32_t odd[] = {2, 0xFFFFFFFF, 0x100, 0x80000000, 0x00010001, 3};
    for (unsigned k = 0; k < sizeof odd / sizeof odd[0]; k++) {
        r = run(odd[k], 0x11111111, 0x22222222);
        CHECK(r == odd[k] && r != 0 && untouched(odd[k]), "word %08x: returned %08x, calls '%s'", (unsigned)odd[k], r, calls);
    }
    printf(failures ? "%d FAILURES\n" : "all passed\n", failures);
    return failures != 0;
}
