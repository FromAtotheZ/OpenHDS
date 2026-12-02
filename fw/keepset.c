/* Keep the settings across a firmware install. Host test: fw/test/test_keepset.c; in the emulator:
 * tools/emu/tests/test_step7.py.
 *
 * What the stock firmware does. Its start-up routine FUN_0803F250 decides once, before the main
 * loop:
 *     if (the key chord 0x359 is held  ||  1:/system/table.bin does not load  ||  "upgraded" != 0) {
 *         upgraded = 0; save the parameter page; FACTORY RESET (FUN_080388BC: format the drive,
 *         defaults, the firmware's checksum into the parameter page); ...
 *     } else {
 *         the normal start: the settings of table.bin, already in RAM, are applied (10 calls)
 *     }
 * The bootloader sets "upgraded" after every install, so every install costs the owner his settings
 * and everything on the drive. The three tests are made in that order and each jumps to the reset by
 * itself (0x0803F28C chord, 0x0803F292 file, 0x0803F298 the word).
 *
 * What changes. tools/build_patch.py replaces the two instructions that fetch the word for the third
 * test (0x0803F294: ldr r0,=0x200019E8; ldr r0,[r0,#4]) by `bl keepset`. The test itself stays
 * (cbnz r0 -> reset), and so does everything else of the routine. So keepset() is only ever
 * called when the chord is NOT held and the settings file HAS loaded and passed its checksum (the
 * settings are in RAM by then); with the chord, or with a file that is missing, short or damaged,
 * the stock code has jumped to its reset before, exactly as it always did.
 *
 * keepset() returns what the stock code then tests in place of the word:
 *   word == 0   no install since the last start. Returns 0, touches nothing: the start of every day.
 *   word == 1   the mark, and it is the only reason left for a reset. Two things set it: the
 *               bootloader after an install, and the firmware itself whenever it saves the factory
 *               block to flash (FUN_08040730, nine callers: factory calibration, the import and
 *               export of that block, ...), to have the reset read the block back from flash.
 *               Only the first is ours. If the settings that were loaded are this scope's under
 *               this firmware (below) AND an install is what set the mark (below): in place of
 *               the reset the word is cleared, the firmware's checksum is put where About reads it
 *               and the parameter page is saved (the stock routine). Returns 0: the stock
 *               code goes on with its normal start, unchanged, and the settings stay.
 *               If not: returns the 1, and the stock code does its reset.
 *   any other   not the mark (an erased or damaged page). Returned as it is: the stock code does
 *               its reset, as it always did.
 *
 * "An install set the mark". The parameter page's first word is the firmware's checksum of its own
 * flash, stored by the reset (and by this file). The bootloader overwrites it with a CRC of its own
 * (of the application only) when it installs; FUN_08040730 leaves it alone. So the checksum is
 * taken as the reset takes it (the stock routine, after the stock set-up of SPI1 that the reset
 * makes before it, because the checksum reads the FPGA's configuration flash): if the stored word
 * is that value already, the flash is what it was when the word was stored - no install, the mark
 * is the firmware's own, the stock reset. (Then the reset finds SPI1 set up and takes the checksum
 * a second time; it sets SPI1 up again itself.)
 *
 * The order, and why. The stock code begins its reset by taking the mark out of the page (word = 0,
 * page save), so that the reset is made once. So does keepset(), with the same stock routine at
 * the same point of the start, BEFORE the two calls that the stock firmware makes only at the end
 * of its reset and that run earlier in the start here (SPI1, the checksum; shown in the emulator,
 * whose configuration flash is a stand-in; not on the scope). Should they hang or fault on the
 * scope, the mark is gone already: the next start is an ordinary one with the settings, About
 * shows the bootloader's CRC until the next reset, and nothing repeats. (A start that could not
 * be left would need the key chord; the scope has no debug probe.) The price is a second save of
 * the page per install - as many as the stock reset makes.
 *
 * "This scope's under this firmware". The stock load has one hole: a table.bin of no bytes (what a
 * power cut during the firmware's power-off save can leave) reads as 0x86C zero bytes, whose
 * checksum is the 0 that stands behind them, and "loads". The stock reset after an install repaired
 * that, with everything else; keeping such "settings" would leave a scope without its model string
 * and calibration. The settings structure carries a copy of the factory block (0x674 bytes from
 * 0x20001E50; the reset reads it from flash 0x0807D800, a normal start takes the file's): its first
 * 0x78 bytes are six names - the series, the firmware version, the serial number, two model names,
 * the maker - which the bootloader keeps in flash and of which it writes the version anew with
 * every install. keepset() keeps the settings only if those 0x78 bytes of the loaded structure are
 * the ones in flash. An empty file fails that, and so does a file saved under another stock version
 * or on another scope: the stock reset.
 *
 * One setting is not kept: the USB mode. A kept install always comes back as the command device
 * (the settings' USB byte = 1, in RAM, before the normal start applies it), as every install did
 * while the reset's defaults followed it. A manual update saves the settings with the scope as the
 * drive (the stock arming routine switches it there before the power-off save), and the update
 * tools wait for the command device; the owner's ruling. A start without an install keeps the mode
 * as saved, as always.
 *
 * Not looked at: the Back key. Safe mode is found later, in the main loop; a start with Back held
 * keeps the settings like any other and is then stock until power-off (and switches strips off for
 * good, decode_ui.c). The way to a factory reset at any start is the stock chord, F1 + Run/Stop or
 * F3 + Trigger held while switching on, which never reaches this file.
 *
 * No memory of its own, no state, nothing of the patch's other sources: keepset.h has all it uses. */
#include "keepset.h"

unsigned keepset(void)
{
    uint32_t word = KS_UPGRADED, crc;
    if (word != 1)
        return word;
    for (unsigned i = 0; i < KS_NAMES_N; i++)
        if (KS_NAMES_LOADED[i] != KS_NAMES_FLASH[i])
            return word;
    KS_UPGRADED = 0;                    /* as the stock code begins its reset: the mark leaves the page first */
    ks_param_save();
    ks_spi1_init();
    crc = ks_flash_crc();
    if (KS_CRC == crc)                  /* nothing was installed since that was stored: the firmware's own mark */
        return word;
    KS_CRC = crc;
    ks_param_save();
    KS_USB_MODE = 1;                    /* a kept install comes back as the command device, as after the reset's defaults */
    return 0;
}
