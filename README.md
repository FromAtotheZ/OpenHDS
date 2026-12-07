# OpenHDS

Open tools and a firmware patch for the OWON HDS200 / HDS300 handheld oscilloscopes, developed and tested on the
HDS2202S: protocol decoding on the scope, list menus, a reworked multimeter with sensors and a limit alarm, colour
themes, full sample memory and screenshots over USB, a PC app, and an emulator that runs the firmware without the
scope.

This is an unofficial project. It is not made, endorsed or supported by OWON. "OWON" and the model names are names
of their owner and are used here only to say what the project works with.

**The project contains no OWON firmware.** The patch is a set of changes that you apply to OWON's own update
file, which you get from OWON. See [Installing](#installing-the-patch).

| | | |
|---|---|---|
| ![The System menu as a list](docs/img/scope_system.png) | ![The Save menu as a list, with the Decode menu on top](docs/img/scope_save.png) | ![The multimeter screen with a sensor and the limit alarm](docs/img/scope_meter_sensor.png) |
| Stock menus as lists | The decoder sits in the Save menu | The multimeter with a sensor (Scale, in bar) and the limit alarm |

The pictures above come from the emulator, which shows the menu layer without traces. These are from a real
scope, decoding a DMX test frame from its own generator:

| | | |
|---|---|---|
| ![A decode result: one line at the bottom edge of the plot](docs/img/decode_line.png) | ![The Decode soft keys](docs/img/decode_bar.png) | ![Details: the frame's values as a list beside the waveform](docs/img/decode_details_dmx.png) |
| The result is one line; the waveform stays clear | The Decode soft keys | Details: the values as a list |

## Disclaimer

This is a hobby project, so please read this before you install anything. **You use it at your own risk.**

- The patch changes the program inside your scope. If something goes wrong, the scope can stop working, lose
  its calibration or settings, or measure wrongly. A failed install can mean opening the scope and writing the
  program back with a debug probe, and in the worst case it can't be fixed at all. If you have a probe, take a
  backup before your first install: [docs/RECOVERY.md](docs/RECOVERY.md) shows how, and how to write the scope
  back.
- Whether you install it is up to you. It may cost you the warranty and OWON's support.
- The authors can't take responsibility for damage, lost data, wrong readings, injury or any other cost that
  comes from using the patch, the tools, the desktop app or the notes. That covers the scope, whatever is
  connected to it, and anything you decide from what it shows.
- It has been tested on one scope, and checked by nobody but its authors. Please don't use a patched scope for
  safety-critical, medical, mains-voltage or certification work.
- There's no promised support, and the notes may have mistakes in them.
- This project has nothing to do with OWON.

The software comes "as is", without any warranty. The [licence](LICENSE) has the full wording.

## What you get

**On the scope**

- **Protocol decoding** from the capture memory, in nine modes: DMX512 with RDM, UART / RS485, LIN, I2C, SPI,
  CAN, WS2812, NEC infrared codes and Modbus RTU. Decoded bytes are drawn under the waveform, or shown as packets.
  DMX frames get their refresh rate and break-to-break time, CAN finds its polarity on a CANH-CANL pair, short
  glitches are counted, and every packet has its time from the trigger (in Details and over USB).
  [How decoding works, the settings and each protocol](docs/DECODING.md).
  Every one-wire protocol was tried on a real scope with its own generator as the signal.
- **Packet hunt**: the scope arms, captures, decodes and repeats until a packet matches what you asked for.
  A packet log keeps what went by.
- **Analysis modes**: measurements over the whole record (marked where a value cannot be trusted), math, FFT (Hann,
  rectangle or Blackman; THD and the five strongest peaks), a mask test, and a pulse test that finds pulses that
  are too short, too long, or runts.
- **List menus** in place of the bar along the bottom, for the trigger, channel, time base and system menus.
  In multimeter mode the System key opens the system list over the new meter screen. A list's keys go to it
  alone, a quick tap while the scope is busy still counts, and with Screen memory = Strips a held arrow moves
  one row per picture.
- **Colour themes**, and a browser tool to make your own.
- **A reworked multimeter screen**: a large reading, minimum / average / maximum, a bar, a trend, a log to a
  file, and its own list (METER) for the settings below.
- **Multimeter sensors**: a thermocouple (K, J, T, E, N; °C, °F or K), an RTD (PT100 / PT1000), a current clamp /
  shunt (mV per A), dB (dBm against 600 / 50 / 75 / 8 / 4 Ohm, or dBV), a 4-20 mA loop in the sensor's own range
  and unit (with a NAMUR loop warning), or Scale (m × reading + b in your own unit), shown in its own unit on the
  meter screen, its statistics, trend and log. Numbers and units are typed on the scope with an on-screen keypad.
- **A limit alarm** on the multimeter: above, below or outside two limits, the reading in red, a badge, a beep.
- **A high-voltage warning** on the multimeter, on by default: from 60 V DC or 30 V AC the reading turns red and the
  header says HIGH V.
- **The multimeter on the scope screen**: its reading, MIN and MAX as one line at the bottom of the plot while you
  use the scope, with a MULTIMETER list (Measure key, first row) for its function, input, range, hold and REL.
- **Safe mode**: hold Back while switching on and the patch stays off until the next power-off.
- **Safer over USB**: a malformed command no longer switches the scope off; the scope says what it has
  (`:DECode? C`), lists its menus' rows (`:DECode? R`), backs up its whole flash without a probe (`:MEMory? F`), and
  plays a waveform from the PC in its generator (`:DECode GEN L`). [docs/SCPI.md](docs/SCPI.md).

How to use all of this on the scope: [docs/USING.md](docs/USING.md).

| | | |
|---|---|---|
| ![The multimeter screen: a large reading, statistics, a bar and a trend](docs/img/scope_meter.png) | ![The MULTIMETER list, opened from the Measure key](docs/img/scope_multimeter_list.png) | ![The multimeter's reading as one line at the bottom of the plot](docs/img/scope_meter_line.png) |
| The multimeter screen | The MULTIMETER list (Measure key) | The meter's reading while you use the scope |

**Over USB**

- The whole sample memory (`:MEMory?`), the screen as a picture (`:SNAP?`), the decoder's report (`:DECode?`),
  the multimeter's sensor and limit alarm (`:DECode SENsor ...`, `:DECode? S`), themes, remote keys, and firmware
  updates without touching the scope. Every command and its reply: [docs/SCPI.md](docs/SCPI.md).

**On the PC**

- **A desktop app** ([desktop/](desktop/)): live view, recordings one after another with DMX / RDM timing and
  voltage checks, the scope's screen and keys, multimeter and generator pages (with a Sensors panel that sets
  the meter's sensor and limit alarm; HOLD modes and an event log), a spectrum page (THD, SINAD, ENOB), a Bode plot,
  the scope's menus as a list, a flash backup, a local SCPI bridge for pyvisa and scripts, firmware update. It decodes
  the same nine protocols as the scope (DMX / RDM, UART, LIN, I2C, SPI, CAN, WS2812, NEC infrared, Modbus RTU). Drag
  the waveform to move along a capture, and past its edge to step to the capture before or after. It has a
  simulated scope, so it can be tried with no hardware, and it can be built into a stand-alone Windows
  program that needs no Python ([desktop/README.md](desktop/README.md)).
- **An emulator** ([tools/emu/](tools/emu/)) that boots the firmware image on the PC and shows its screen. Every
  build was run there before it went on a scope.

![The desktop app: a capture with its decoded packets](docs/img/app_capture.png)

The app on its simulated scope: a capture loop, the bytes under the waveform, the packet list, and one packet
opened. The bus and the device IDs in the picture are made up by the simulator.

![The desktop app: timing and voltage statistics against the limits](docs/img/app_stats.png)

| | |
|---|---|
| ![The Multimeter page with the Sensors panel](docs/img/app_meter.png) | ![The Remote page: the scope's screen and keys](docs/img/app_remote.png) |
| Multimeter, with the Sensors panel | Remote: the scope's screen and keys |
| ![The Generator page](docs/img/app_generator.png) | ![The Themes page](docs/img/app_themes.png) |
| Generator, with the DMX / RDM test frames | Themes: edit, preview and send to the scope |

All of these are the app on its simulated scope. A picture of every page with what it does:
[the wiki](https://github.com/FromAtotheZ/OpenHDS/wiki/Desktop-app).

## Themes

The scope draws its bars, labels and menus from 16 colours. The patch lets you change 13 of them.

| Matrix | Synthwave | Vaporwave | Game Boy |
|---|---|---|---|
| ![Matrix](docs/img/scope_theme1.png) | ![Synthwave](docs/img/scope_theme2.png) | ![Vaporwave](docs/img/scope_theme3.png) | ![Game Boy](docs/img/scope_theme4.png) |

All 15 themes, the eight built in and seven presets, side by side: [themes/](themes/README.md).

**Built-in themes.** Press **System** and change the **Theme** row: Stock, Matrix, Synthwave, Vaporwave,
Game Boy, Amber, Ice or High contrast. Over USB the same is `:DECode THEme 0` to `7`.

**Your own themes.** The scope keeps up to eight themes of its own, as the files `THEME1.TXT` to `THEME8.TXT` on
its drive. They stay through power-off and OpenHDS updates, and the Theme row lists them after the built-in ones
([docs/USING.md](docs/USING.md#themes)). There are two ways to make one:

- **The desktop app's Themes page** shows a theme on pictures of real scope screens, sends it to the scope and
  saves it in one of the eight slots ([desktop/README.md](desktop/README.md#themes)).
- **The theme editor**, [tools/theme_editor.html](tools/theme_editor.html), in a browser. It needs no install
  and no network.

![The theme editor](docs/img/theme_editor.png)

1. Pick a preset to start from, or keep Stock.
2. Click anything on the preview screen to find which colour it uses, then change that colour. The preview
   has four views: the scope screen, a list menu at the side, a full list menu, and a colour test. The editor
   warns when a text colour becomes hard to read on its background.
3. Give the theme a name and press **Save theme file**. You get a small JSON file, like the fifteen in
   [themes/](themes/).
4. To keep it on the scope, rename the file to `THEME1.TXT` (up to `THEME8.TXT`) and copy it onto the scope's
   drive (System list: USB = MSC, copy, then back to HID).

**A quick look without saving.** With the scope connected over USB ([docs/SETUP.md](docs/SETUP.md), step 7):

    python tools/theme_apply.py themes/matrix.json            show the commands, send nothing
    python tools/theme_apply.py themes/matrix.json --send     send them to the scope

The editor's **Copy scope commands** button gives you the same thirteen commands as text, if you want to send
them with another tool. A theme sent this way lasts until the scope is switched off or its Auto key is
pressed. The built-in themes and the scope's own slots do not need a PC.

## Screen memory: Full or Strips

The scope has very little free memory. Its screen layer alone takes 38 KB. With **Screen memory** set to
**Strips**, the patch draws that layer in horizontal strips through a small buffer and gets about 28 KB back.

| Full | Strips |
|---|---|
| ![Screen memory: Full](docs/img/scope_memory_full.png) | ![Screen memory: Strips, with the note "Frees 28 KB; redraws 0.2 s"](docs/img/scope_memory_strips.png) |

**What it costs.** With Strips, every change on the screen is a full redraw, and on the scope this was
measured on one redraw takes 0.25 to 0.37 s (the note on the scope's screen says 0.2 s, which is optimistic).
From pressing a key to the finished picture it is close to a second, so keys and menus feel clearly slower
(a held arrow in a list moves one row per picture, so no row goes by unseen). Use Full for everyday work and
switch to Strips when a feature asks for it.

**What needs it.** Features that keep more data than fits otherwise, such as decoding at slow time bases and
the byte lane under the waveform. They say so on the screen ("needs Screen memory = Strips").

**How to switch.** Press **System**, go down to **Screen memory** (row 12) and change it with the left or
right arrow. Over USB: `:DECode X 1` for Strips, `:DECode X 0` for Full. After a firmware install the setting
is Full.

## What it works on, and how well it is tested

OWON's current firmware for the whole HDS200 / HDS300 family runs one and the same program; each scope decides at
run time which model it is. OpenHDS patches that program, so it is made for every model from OWON's own file for
that model.

| Model | OWON's current firmware | Status |
|---|---|---|
| HDS2202S | V2.5.1 | **tested**: developed and used on one of these |
| HDS3202S, HDS2202 | V2.5.1 | not tested; the same FPGA design as the HDS2202S |
| HDS2102S, HDS2102, HDS310S | V4.7.1 | not tested; 100 MHz board with its own FPGA design |
| HDS242S, HDS242, HDS272, HDS307S | V8.8.2 | not tested; older board generation with its own FPGA design |
| HDS272S, only one that already runs V8.x | V8.8.2 (made from the HDS272's file) | not tested; OWON offers no HDS272S V8 file |

- **Only the HDS2202S has been tested.** Everything here was developed on a single HDS2202S. On the other models
  the program is the same and runs in the emulator as each of them, but nobody has tried it on their hardware
  ([docs/CONTINUING.md](docs/CONTINUING.md) says what was checked and what was not).
- **Not supported:** scopes still on older firmware (HDS2102(S) V1.x or V2.0.x, HDS242/272 V3 to V6), which run an
  older program. A scope takes only files of its own first version number, so these cannot move to V8 either.
- A failed install can leave the scope dark. Recovery then needs a debug probe on the SWD pins inside the scope
  ([docs/RECOVERY.md](docs/RECOVERY.md)).
  **Use it at your own risk.** There is no warranty (see [LICENSE](LICENSE)).
- The patch removes the seven languages other than English to make room. It also uses the letters of OWON's
  large 60-pixel font that the firmware never draws (that font only writes the unit beside OWON's own multimeter
  reading; the letters those units use stay).

## Installing the patch

You need two files: OWON's own `Scope.upp` for your model (from OWON's download page:
[step by step](https://github.com/FromAtotheZ/OpenHDS/wiki/Getting-OWON-firmware)) and the patcher page
`OpenHDS_patcher_build<N>.html` from the release, which holds the patches for every model. The steps, with a picture
for each, the risks and the way back are in [release/INSTALL.md](release/INSTALL.md). In short:

1. Open the patcher page from the [latest release](https://github.com/FromAtotheZ/OpenHDS/releases/latest) and choose OWON's `Scope.upp`.
   The page recognises which model's file it is and gives you a patched `Scope.upp` for that model. It runs on
   your computer only.
2. Put the patched file on the scope the way OWON's updates are installed.

| | | |
|---|---|---|
| ![OWON's download page with the boxes filled in](docs/img/owon_download.png) | ![The patcher page with the patched file ready to save](docs/img/patcher_2_done.png) | ![The System list of OpenHDS after the install](docs/img/scope_system.png) |
| OWON's file from OWON's download page | The patcher page: choose OWON's file, save the result | After the install, System opens a list |

## Building it yourself, and using the tools

- [docs/DECODING.md](docs/DECODING.md): how decoding works on the scope, its settings, the hunt, and what
  each of the nine protocols needs.
- [docs/SETUP.md](docs/SETUP.md): from a fresh checkout to a built package, tests, the emulator and the app.
- [docs/TOOLS.md](docs/TOOLS.md): what each tool is for and how to start it.
- [docs/CONTINUING.md](docs/CONTINUING.md): how the patch is put together, what has been found out about the
  scope, the rules that keep a scope alive, and what is still open.

![A picture from the emulator: a build's screen on the PC, with its note strip](docs/img/emulator_window.png)

The emulator ([tools/emu/](tools/emu/)) runs a build on the PC and shows its screen: the menu layer, with a dotted
grid in place of the traces, as the strip at the bottom says.

## What is where

| Folder | Contents |
|---|---|
| [fw/](fw/) | The patch: C and a little assembly, the linker script, and host tests that run on the PC |
| [tools/](tools/) | Build, checks, patch maker, USB tools, emulator, Ghidra scripts |
| [desktop/](desktop/) | The PC app, its simulator and its tests |
| [themes/](themes/) | Colour themes |
| [analysis/](analysis/) | The findings: hardware, memory map, FPGA registers, bootloader, storage, SCPI, menus, and the working notes |
| [release/](release/) | The patcher page, the install notes and the table of OWON's files for the current build; the patch files in [release/patches/](release/patches/), one per model, named after the model and the OWON file it needs |
| [docs/](docs/) | Setup, tools, and how to continue the work |

## What is not here, and why

OWON's firmware is OWON's. This repository therefore has no update file, no firmware image, no patched image,
no decompiled code and no dump of the firmware's texts. Everything that needs the firmware takes it from the
file you supply ([docs/SETUP.md](docs/SETUP.md)). The patch files in [release/](release/) hold only bytes this
project adds; the tool that makes them checks that ([tools/fwpatch.py](tools/fwpatch.py)).

The notes in [analysis/](analysis/) describe how the scope works: addresses, register maps, file formats,
command lists, and what routines do, in this project's own words.

Recordings of a real DMX / RDM bus are not included either. The recordings in the test folders come from the
scope's own signal generator or are computed, and the device IDs in examples and tests are made up. Tests that
replay recordings of a real bus skip them.

## Questions, reports and ideas

- **Questions and ideas**: [Discussions](https://github.com/FromAtotheZ/OpenHDS/discussions).
- **Something does not work**, or **you tried it on your model**: open an
  [issue](https://github.com/FromAtotheZ/OpenHDS/issues/new/choose); there is a form for each. Reports from
  models other than the HDS2202S, good or bad, help most right now.
- **The [wiki](https://github.com/FromAtotheZ/OpenHDS/wiki)**: a short guide, the models, and answers to common
  questions.

## Thanks

[OpenOSC](https://github.com/bve/OpenOSC), a firmware for another handheld scope, was a source of ideas for
features. No code was taken from it.

## Licence

MIT, see [LICENSE](LICENSE). It covers this project's own code and documents, not OWON's firmware.
