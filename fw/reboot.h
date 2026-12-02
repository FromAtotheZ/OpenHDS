/* Restart through the bootloader without a system reset. A system reset (SYSRESETREQ, watchdog)
 * returns the GPIOs to inputs, the power latch PA1 drops and the scope switches off; a jump to the
 * bootloader's reset handler keeps the pins as they are, like the core-only reset used over SWD
 * (analysis/NOTES.md, "Restarting / upgrading without the scope switching off").
 */
#ifndef REBOOT_H
#define REBOOT_H

/* Does not return on the scope. Call from the main loop only (thread mode), never from an
 * interrupt or from inside an SCPI or key handler. */
void patch_reboot(void);

#endif
