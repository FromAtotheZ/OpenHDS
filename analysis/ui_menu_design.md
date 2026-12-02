# List menu, step 1: the engine and the Decode menu (design, 2026-11-30)

Status: approved by the user 2026-11-30 (side panel default; upload over USB accepted). Plan:
analysis/ui_menu_plan.md. Mockups: https://claude.ai/artifact/4z1ouLCm496C7AcFEXMM1U

## Why
The user's main complaint about the HDS2202S is how it is operated: settings are spread over
soft-key pages that have to be cycled through. They want a list menu like OpenOSC's on the Zoyi
ZT703S: a key opens a list, the arrows move through it, values change in place. They want to try two
layouts on the real screen and judge readability: a side panel (default) and a full-screen list.

## Goal of step 1
One list-menu engine, used by the Decode menu only, in both layouts, so the user can try it.
The four soft-key pages of Decode (16 keys) become one list plus one bar of quick actions.

## Not in step 1
- The stock menus (Channel, Trigger, Acquire, Measure, Save, System) stay exactly as they are.
  Moving them into the list engine is step 2, with its own design. Requirement already fixed for it:
  every option of the stock System menu is kept (inventory in NOTES.md, "Stock System menu").
- The redesigned status bars, the bytes-under-the-waveform view, the packet list, the measurement
  table and the multimeter screen from the mockups.
- Remembering the layout choice after power-off (it starts as Side each time).

## Anti-goals
- A build that can stop the scope from starting or leave the keys dead. Updates are USB-only now
  (no debug probe attached), so there is no rollback.
- Changing what any stock key does when the Decode list is not open.

## Constraints
- The FPGA draws the 300 x 200 plot (x 11..310, y 20..219), its grid and traces. Everything else
  is the 4 bpp framebuffer, 16 colour indices. Known indices: 1 white, 2 black, 3 panel fill,
  4 button fill, 5 yellow, 8 grey. The rest is not mapped yet.
- Keys: F1-F4, Mode, CH, Hori/Acquire, Back, System, Save, four arrows, Measure, Auto, Trigger,
  Run/Stop. No OK key.
- RAM: 7 bytes free. Flash: about 41 KB free.
- Text: the firmware's font 0 (14 x 14 cell, proportional). `FUN_08034B54(text, font)` returns a
  string's width in pixels.

## Approaches considered
1. **Bar + list (chosen).** The Decode menu keeps a soft-key bar for actions (F1 Run / Stop,
   F2 Next, F3 Learn) and F4 "Settings" opens the list. Back closes the list, a second Back hides
   the menu as today. Results stay visible while the bar alone is showing.
2. List only. Opening Decode shows the list at once. Simpler, but the list covers the result text,
   so every Run would need the menu closed first.
3. Rebuild all menus at once. The real goal, but far too much untested code for one USB-only
   update. It becomes step 2 onwards.

## Design
**State** (in `S`, 3 new bytes): list open, selected row, first visible row; one bit for the layout.

**Keys.** One new patch site: `bl scope_key_handler` in `key_task` (0x08020476) becomes
`bl key_hook`. `key_hook` passes every key straight to the stock handler unless all of these hold:
the patch state is initialised, the scope is in scope mode, menu 6 is current and visible, and the
list is open. Then: key 11 / 12 (up / down) move the selection, 13 / 14 change the value (which of
the two is "right" is not confirmed: fix after the first try if reversed), 8 (Back) closes the
list. Everything else still goes to the stock handler. The firmware reloads its menu-hide timer on
every key before this point, so the list stays open while it is used.

**Drawing.** In the existing flush hook, when the list is open: a panel (Side: x 140..313;
Full: x 8..313; y 22..186), a title line with "row n of N", up to 8 rows of 18 px with the label left
and the value right-aligned, the selected row filled with the button colour and its value in
yellow, on/off rows drawn as a small switch. The result overlay is not drawn while the list is
open. The bar keeps the stock soft-key look (drawn with the firmware's own label routine).

**Rows.** Mode, Source (CH1 / CH2 / CH1-CH2), Baud, Format (UART) or Option (analysis modes), Stop
on, View, Result text (Bottom / Top / Off), Log to file, Serial out, Menu style (Side / Full).
Changing a value runs the same code the old soft key ran.

**Also in this build** (already built and tested on the PC, see NOTES.md "Batch E"): decode of the
pair CH1 - CH2, the glitch filter, the warnings, `:DECode UPDATE`. New here: a fixed wait per block
in `:SNAP?` (screenshots were scrambled in multimeter mode) and `:DECode TEST`, which draws the 16
colour indices as swatches so one USB screenshot maps the palette for later steps.

**Safe mode (added 2026-11-30, user approved).** Holding Back while switching on keeps the patch off
until the next power-off: `key_hook` sees key 8 within the first 4 s after start and marks the state
block "safe". From then on every entry point behaves as stock (no Decode key in the Save menu, hooks
pass through); only `:DECode UPDATE` and `:SNAP?` still work, and `:DECode?` answers "# safe mode".
The stock update route (hold System 3.5 s) is then available whatever the patch does.
A rescue mode in the bootloader (hold Save at power-on: reinstall a known-good package from the
drive) is a later step that needs the debug probe attached; it is not part of this build.

**Hands-off updates (added 2026-11-30, user request).** `:DECode UPDATE [seconds]` (default 45, 10 to
240) arms the update and switches USB to drive mode as the 3.5 s System hold does (`FUN_08037594`),
then after that many seconds jumps to the bootloader: interrupts off, SysTick and every NVIC
interrupt disabled and cleared, VTOR and MSP set from the bootloader's vector table, jump to its reset
handler. GPIO state is kept, so the power latch PA1 stays high - the same situation as the core-only
reset the SWD flasher used. The bootloader installs `1:/Scope.upp` and starts the new application;
the drive-mode switch is not saved, so it comes back as the HID device. `:DECode REBOOT` is the same
jump without arming. The report gains `build=<id>` (set by the build script) so the host can tell
which build answers. `tools/usb_update.py` runs the cycle: command, wait for the drive, copy, flush,
compare, dismount, wait for the HID device, check `build=`. If the jump ever hangs, the watchdog
switches the scope off within about 20 s and the power key starts it normally.

## Safety
- `key_hook`, like the two existing hooks, does nothing but call the stock routine while the state
  block is not initialised (always the case at power-on).
- If the keys ever misbehave, `:DECode UPDATE` arms a firmware update over USB without any key.
- `fw/test/test_ui.c` gains: every key code through `key_hook` with the list closed must reach the
  stock handler unchanged; list navigation and value changes; drawing in both layouts into a guarded
  framebuffer (no write outside it); the cold-boot check for all three hooks.
- The update package rewrites only the application, not the FPGA configuration.

## Left to the builder
Exact pixel positions and colours within the constraints above; how long labels are shortened in
the Side layout (about 28 characters per row).
