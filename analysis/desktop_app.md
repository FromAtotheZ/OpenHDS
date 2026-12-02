# Desktop app for the HDS2202S: feasibility and design (research only, 2026-11-30)

Nothing in this study talked to the scope. Local sources are `file:line`. Short names:
**SCPI** = `analysis/device/scpi.md`, **NOTES** = `analysis/NOTES.md`, **PERIPH** = `analysis/device/mcu_peripherals.md`,
**DUI** = `fw/decode_ui.c` (working copy; fw/ is changing), **OWO** = `https://github.com/seritools/owowon/blob/d66a522/`
(read from a clone at commit d66a522, 2026-06-20). "est." = estimate, "unverified" = not checked.

**A correction to the brief first.** "HID mode" is only OWON's menu label for the SCPI identity. The device is
`5345:1234` with interface class **0x05** and two bulk endpoints, not a USB HID device (PERIPH:181-187, SCPI:19). On this PC it
already runs on **WinUSB, installed with Zadig 2.9** (NOTES:28-29). Every host tool opens it through pyusb plus the
`libusb_package` libusb-1.0 backend (`tools/scope_usb.py:2,20-35`). So hidapi and WebHID cannot see it at all, and
anything that speaks WinUSB or libusb-1.0 can.

---

## 1. Existing open PC tools

| Tool | Language, licence, upkeep | How it talks to the scope | Features, rate | Works with our scope as it is? |
|---|---|---|---|---|
| **owowon** (seritools/owowon) | Rust, egui 0.27 (`owowon-gui/Cargo.toml`). Licence MIT OR Apache-2.0 (OWO `Cargo.toml#L8`). 3.6 k lines, 25 commits, last commit 2026-06-20, 3 releases, 57 stars. Open issues include **#3 "HDS2202S: Freezing when trying to display measurements"** (fw 2.1.0, unresolved) and #6 (HDS272S, HDS2102S fw 4.x). Hobby project, small fixes now and then | WinRT `Windows.Devices.Usb` on a **WinUSB** driver set up with Zadig (OWO `src/device.rs#L21-L28`, README "Installation"). Windows 10+ only (README "Windows only"). Raw ASCII, 10 ms minimum gap, 10 s timeout (device.rs#L33-L34). `CH1?` and `HEAD?` are sent back to back with no gap (device.rs#L585-L600) | Live plot of the screen data from `HEAD?` + `CHx?`. Sidebar: Auto, channel on/off, V/div, offset, probe, coupling, timebase, H offset, acquisition mode and depth, trigger, 6 measurements per channel, generator. Keyboard and mouse-wheel shortcuts. No DMM, no screenshot. Claims "up to ~100 readings per second" (README "Features"; tested on HDS2102S fw 1.5.1 only). Third-party timings in issue #6: 4–18 ms per query (HDS2102S fw 4.x, https://github.com/seritools/owowon/issues/6) | **Probably, for live view and basic settings (unverified).** It needs no driver change, because WinUSB is already bound and Windows.Devices.Usb supports class 0x05 "Physical" (https://learn.microsoft.com/en-us/uwp/api/windows.devices.usb.usbdeviceclasses). Problems on our firmware: (a) **Auto sends `:AUT .`** (device.rs#L495-L499), and scpi.md has `AUT` on the do-not-send list (SCPI:360; see the note below). (b) Trigger source, sweep and coupling are sent as `:TRIGger:SINGle:SOURce/SWEep/COUPling` (device.rs#L459-L484). Those nodes do not exist in V2.5.1 (SCPI:212, 451-452), so the scope ignores them (status 2, no crash). (c) Measurements stay blank: owowon expects `Vpp=3.72V` (OWO `src/data/measurement/data.rs#L27-L30`), and our firmware replies `%.4e` (SCPI:141, 218). (d) None of the patch commands. (e) The app and our Python tools cannot hold the device at the same time (WinUSB is single-client, https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/windows-desktop-app-for-a-usb-device) |
| **hds200mw.py** (mikrocontroller.net attachment) | Python + pyusb script. No licence, not maintained | pyusb bulk EP 1 / 0x81, `*IDN?`, `HEAD?`, `CH1?`. Calls `dev.reset()` | Plots one CH1 screen with matplotlib (https://mikrocontroller.net/attachment/605975/hds200mw.py) | Likely; it uses the same commands as `scope_usb.py`. It is a snippet, not an app |
| owondriver / owondump | C, GPLv2, last update 2015-09-22 | libusb, older OWON DSO protocol (https://sourceforge.net/projects/owondriver/) | waveform and bitmap dump | No: no HDS support |
| owon-utils | GPL-3.0, archived 2019-03-17 | older OWON scopes (https://github.com/genderquery/owon-utils) | dump and parse | No |
| OWON's own PC software | closed source | expects a libusb driver (NOTES:29) | — | Not open source, so out of scope |
| VISA (`USB0::0x5345::0x1234::oscilloscope::RAW`) | — | element14 users report connection failures (search result only; the page timed out, **unverified**) | — | Not needed |

**Driver swap.** None of these needs one: WinUSB is already in place. One warning: if OWON's own software were ever
installed with its libusb driver, owowon would stop working (WinRT needs WinUSB). Whether libusb-1.0, and so our tools,
would still work on that driver is **unverified**. Advice: keep WinUSB.

**Note on `AUT` (affects scpi.md).** SCPI:83-84 and :360 say the short form `AUT` reaches `:AUTocalibration`. But the tree builder
appends each child at the end of its list (`analysis/mcu_app_decomp.c:19665-19673`), the walker returns the first match
(`mcu_app_decomp.c:4937-4944`), and `AUToseton` is created before `AUTocalibration` (`mcu_app_decomp.c:12870` vs `:12879`). By that code,
`AUT` most likely runs **autoset**, and `:AUTocalibration` may not be reachable at all. **Unverified on the device.** Keep
`AUT` denied either way, and send autoset only as `:AUToseton 1` (SCPI:300).

**Possible cause of owowon issue #3 (inferred, unverified).** owowon v0.1.2 (2024) polled `:MEAS:CHx:SQUA?`, which was
removed in commit 7c142b0 (2025-10-17). Our tree has no `SQUA` node (SCPI:222-235). A query to an unknown node gets no reply at
all (SCPI:94, 102), so the app version of that time, which had no timeout, would wait forever.

**Reuse or fork?** owowon proves that HEAD + CHx polling makes a fast live view, and it is worth borrowing ideas from:
reading SCALe and the timebase back after setting them, the keyboard shortcuts, the structure of the loop. Forking it is
not sensible here: Rust and cargo are not installed (checked with `where cargo`), the transport works only on Windows,
the command layer would have to be rebuilt to match scpi.md, and its allow-list would sit apart from the Python tools.
That makes two sources of truth for what is safe to send.

---

## 2. What the scope can deliver over USB today

The link: full-speed USB, 64-byte bulk packets, every IN packet busy-waited by the MCU (SCPI:19, 91-93). Commands are processed once per
main-loop pass, and the length of a pass has **not been measured** (SCPI:489-492). The scope itself triggers at about 60
acquisitions/s on an edge (NOTES:534), so a PC refresh rate above about 60/s gains nothing.

| Data | Command | Reply | Timing |
|---|---|---|---|
| Screen waveform | `:DATa:WAVe:SCReen:CH1?` / `CH2?` | u32 + 300 or 600 int8, 25 counts/div. At most timebases these are 300 (max,min) pairs, and 300 plain samples when zoomed while stopped. The first ~8–10 samples are 0 (SCPI:194; NOTES:33-37, 53-55) | not measured here. **est. 10–20 ms** per query, from owowon #6 |
| Header | `:DATa:WAVe:SCReen:HEAD?` | u32 + ~590 B JSON: timebase, rate, depth, per-channel scale (at the tip), probe, offset, coupling, trigger, RUNSTATUS (SCPI:196, 381-427; NOTES:477) | est. as above (4–11 ms on HDS2102S, owowon #6) |
| Settings set and read back | `:CHx:*`, `:HORizontal:*`, `:ACQuire:*`, `:TRIGger:*`, `:RUNNing`, `:DISPlay:*`, `:SHUTdown:TIMe` | text; setters send no status, so read back to check (SCPI:157-309, 438) | ≥10 ms per command (SCPI:45-46); `scope_usb.py send` waits 150 ms (`tools/scope_usb.py:109`) |
| Run / single | `:RUNNing RUN` / `STOP`; `:TRIGger:SWEep SINGle` re-arms (NOTES:478); `:TRIGger:STATus?` | — | — |
| Measurements | `:MEASurement:CHx:<item>?`, 12 items (SCPI:218-241) | `%.4e`; OFF, "no signal" and a real 0 all read `0.0000e+00` | est. 0.25–0.5 s for all 24 |
| Deep memory (patch) | `:MEMory CH1` / `CH2` / `DIFF`, then `:MEMory?` | u32 n + n int8, n = 4000/8000; only when stopped, no hunt running, scope mode (DUI:1229-1230, 1486) | not measured. **est. 0.1–0.3 s** for 8 kB |
| Screenshot (patch) | `:SNAP?` | u32 153600 + 320×240 RGB565 (DUI:1231, 1499-1524) | **4.1 s measured** (NOTES:552). The current source waits ≥2.1 s by design (50 ms × 40 blocks + 100 ms, DUI:65, 1508-1512). The installed build returned scrambled images in DMM mode (NOTES:741-745) |
| Decoder (patch) | `:DECode?` report; `:DECode` + RUN, HUNT, STOP, CH1, CH2, DIFF, PROTO, BAUD, FORMAT, FILTER, OPT, LEARN, LOG, GEN, TEST, UPDATE (DUI:1214-1232) | multi-line text **with no length or end marker** | host waits for 300 ms of silence (`tools/scope_usb.py:56-64`, `tools/decode_remote.py:24-25`), so at most ~3 polls/s |
| Key injection | `:PRACTISE:KEYSET 1..18` (SCPI:330; PERIPH:236-262) | leaves a reply in the IN buffer that must be drained (NOTES:745-746) | the tools wait 0.7–0.8 s per key (`tools/menu_state.py:59`, `tools/device_decode_test.py:93`). **Arrows act once, then as a held key**, and the fix needed SWD (NOTES:479-481, `tools/menu_state.py:6-9`). Some injected presses are swallowed (NOTES:746-747) |
| Multimeter | `:MODe DMM`, `:DMM:CONFigure…`, `:DMM:MEAS?` (SCPI:311-325) | `%.04e` in base units | not measured |
| Generator | `:FUNCtion …`, `:CHANnel` (SCPI:243-293) | selecting a waveform switches the output on (SCPI:457-458) | — |
| Restart / update (next build) | `:DECode UPDATE [s]` (delay 10–240 s, default 45; `STOP` cancels), `:DECode REBOOT`, `build=` in the report (`fw/test/test_ui.c:828-897`) | — | in progress, not installed |

**Achievable refresh (est., to be measured).** Live view from HEAD + CH1 + CH2: about **15–30 updates/s**, or
up to ~40/s if HEAD is read only every few frames. Deep-memory single shots: 1–3/s. `:SNAP?`: ≤0.3–0.5/s, so it is for
screenshots, not live mirroring. Decode status: ~2–3/s today.

---

## 3. Features

**Works with the current firmware**
- Connect / disconnect (releases the USB device for the CLI tools), identity check (`*IDN?`, `:MODel?`, `:DECode?`).
- Live two-channel plot scaled from the header, envelope display for (max,min) pairs, host-side persistence and averaging.
- Full settings panel with read-back; Run / Stop / Single; autoset (`:AUToseton 1`); trigger status.
- Measurements, either from the scope (`:MEASurement`) or computed on the PC from screen data or deep memory.
- Deep-memory download when stopped (CSV / binary), CH1, CH2 or CH1−CH2; host zoom over 8 k points.
- Screenshot to PNG (`:SNAP?`); waveform export (CSV + header JSON).
- Decoder panel: protocol, source, baud, format, filter, Run / Hunt / Stop / Log, report view.
- DMM readout and logging on the PC (in `:MODe DMM`); generator panel (with an "output turns on" warning).
- Remote keypad for non-arrow keys (via KEYSET).
- Bode plots (port `tools/bode.py`); command log.

**Needs a small firmware addition** (the SCPI tree is full, so additions go in as arguments to the patch's existing nodes, or on the
spare no-op `:SERial` node; NOTES:543-549. Patch RAM is 529/536 B, NOTES:703, so all of these must be RAM-free)
1. **`:DECode KEY <n>`: key press plus emulated release** (what `FUN_0803A5CC(1)` does; NOTES:479-481). It gives one step per arrow press,
   so the PC keypad can drive the menus, including the new list menu. Without it, arrows misbehave now that SWD is gone.
2. **End marker on `:DECode?`** (for example a final `# end` line). It removes the 300 ms silence wait, so status can be polled at ~10/s (est.).
3. **UI-layer snapshot** (for example `:SNAP UI` followed by `:SNAP?`): the 4 bpp framebuffer, 38,400 B (NOTES:79), with no FPGA wait. The PC draws
   the menus over its own trace plot, giving a near-live mirror of the scope's UI (est. 2–5/s). The palette must be
   captured once (unverified).
4. **Switch USB to the drive without arming an update** (for example `:DECode DRIVE`). Lets the app fetch DECODE.TXT, DMM.TXT and BMP files. Today only `UPDATE`
   switches, and it also arms an update (DUI:1219-1220). No SCPI node switches HID/MSC (PERIPH:192-194).
5. Optional: read the status FIFO that nothing reads (SCPI:69, 107), for example as `:SERial?`, to report refused settings without a read-back;
   `:MEMory BOTH` (CH1 and CH2 in one transfer, for Bode and the dual deep view).
6. Already being built: `:DECode UPDATE [s]` / `REBOOT` / `build=`. These make an app-driven update possible: arm → drive appears →
   copy `Scope.upp` → automatic restart (NOTES:692-699; `fw/test/test_ui.c:828-888`). There is no rollback, so it must ask for confirmation.

**Not possible**
- More than 8 k memory, faster sampling, hardware trigger types other than edge (NOTES:532-540, 689-690).
- A video-rate mirror of the full composed screen (`:SNAP?` ≥2 s per frame, see above).
- Firmware upload over SCPI: `#` enters the unsafe download mode (SCPI:354-357). Updates go through the drive only.
- Two programs on the USB link at once (WinUSB is single-client). The app has to own the link or offer a local API.
- A second channel over the USART0 SCPI port: the pads have not been found (PERIPH:161-168).

---

## 4. Stack options

| Option | For | Against |
|---|---|---|
| **A. Python + PySide6 (LGPL) + pyqtgraph (MIT) + numpy** | Reuses `scope_usb.Scope` (pyusb + libusb_package on WinUSB, already proven here) as is; one allow-list module can be shared by the app and the CLI tools; pyqtgraph is built for live plots (2×600 points is trivial, est.); docks, menus, shortcuts and file dialogs come with Qt; same language as every tool here | Large install (size unverified), into a new venv (needs your OK); Qt threading needs care |
| B. Python + Dear PyGui (MIT) | Same transport reuse; GPU-drawn fast plots; small and simple | Fewer ready-made widgets; less suited to a rich settings UI |
| C. Local web UI: Python server (stdlib/aiohttp) owns USB + browser front end (uPlot or canvas) | Reuses the Python transport and allow-list; HTML fits the mockup style; viewable from a phone or tablet | Two languages; a websocket protocol to maintain. **WebUSB directly from the browser** would drop Python reuse and put the safety layer in JS. Class 0x05 is not on WebUSB's protected list (https://groups.google.com/a/chromium.org/g/blink-dev/c/LZXocaeCwDw), but it is untested here. WebHID cannot work (not HID class) |
| D. Flutter desktop (3.41.6 installed) | Nice UI | No USB in the framework: needs FFI to libusb/WinUSB; transport and allow-list rewritten in Dart; no reuse |
| E. Fork owowon (Rust/egui) | Working WinRT transport and plot | No Rust toolchain installed; Windows-only transport; command layer must be redone to match scpi.md; a second copy of the allow-list |

Installed today: Python 3.12.8; the `re-tools` venv has pyusb 1.3.1, libusb-package and pillow (no numpy or GUI library); Node 24.19;
Flutter 3.41.6; no cargo or rustc (read-only checks on 2026-11-30).

**Recommendation: A (PySide6 + pyqtgraph).** It keeps one language and one transport, which is already proven on this PC.
Above all, it keeps **one allow-list** that the GUI, `decode_remote.py`, `bode.py` and future tools all import, so a safety rule is fixed once. C is the fallback if you want the browser look or viewing from another device.

---

## 5. Safety design

1. **Allow-list command table (the only way to build a command).** One Python module. Each entry holds the canonical path in
   scpi.md spelling (`:CH1:SCALe`), whether **set** and/or **query** is allowed, an argument validator (an exact keyword list,
   a numeric range, or the 37-entry timebase list of SCPI:179-182), the reply type (none / line / framed u32 / multi-line), the expected
   reply length (CHx 300/600, HEAD ≤650, SNAP 153600, MEMory 0/4000/8000), a timeout, preconditions, and a "caution" flag. The GUI
   calls `scope.set("CH1.SCALe", "1V")`; there is no raw-string API in the app.
2. **Lexical gate in the transport (defence in depth).** It rejects anything not 3–35 chars, outside 0x20–0x7A, not starting with
   `:` or `*`, containing `#`, `;`, CR or LF, with node tokens outside `A–Z a–z 1 2 3`, more than 6 levels, a token over 13 chars, or a set
   with no argument (SCPI:29, 33, 39, 50, 56-61, 439-440). It then checks the (path, set/query) pair against the table again,
   so even a GUI bug cannot send a query to a set-only node, a set to a query-only node, or anything to a branch node (SCPI:110-127).
3. **Hard deny list, checked last.** Never sent, whatever the table says: `:DOWNload*`, `:Selfcorrec`, `AUT`/`:AUTocalibration`, `:SECurity`,
   `:VIDEO`, `:VOLFULL`, `:SERial` (stock names; the patch renamed them), `:INTernal*`, `:PRACTISE` itself and its `DMMCAL`, `ADCTest`, `CRC?`, `TXT?`
   and `BEEP` sub-commands, packets starting `STARTCLC`/`CLCG`/`DMM`, and `end` (SCPI:339-377). A unit test checks
   the table against the "no setter" / "no query" lists of SCPI:117-127.
4. **Exact words for patch arguments.** `:DECode` acts on the **first letter** of its argument (DUI:1335-1441), so
   any `:DECode U…` arms a firmware update and `:DECode G…` starts the generator. The table therefore allows only the documented full words,
   and UPDATE, REBOOT and GEN need a confirmation dialog.
5. **Identity gate on connect.** `*IDN?` and `:MODel?` must match `HDS2202S` / `HDS2202S_LS`. Then `:DECode?` with a 1 s timeout: a
   reply starting `# proto=` means the patch is active, `# safe mode` means the patch is off, and no reply means stock firmware (an unknown node is
   harmless, SCPI:102). Patch features turn on only when a matching `build=` is seen. On any other model or firmware the app stays read-only.
6. **One owner, one queue.** A single worker thread holds the pyusb handle. GUI requests go into a queue. Exactly one command is
   in flight, with ≥10 ms between commands (SCPI:45-46, 441-442). The IN pipe is drained before every query (the KEYSET reply, NOTES:745-746).
   Framed replies must have the expected length, otherwise the app drains and drops the frame. Slider and mouse-wheel setters are
   coalesced (only the latest value per node is kept). Polling pauses during `:SNAP?`, `:MEMory?` and update/reboot, and slows while
   a hunt runs, because the hunt shares the main loop.
7. **Preconditions from the pitfalls list.** V/div only on an enabled channel (SCPI:461-462), depth only while running (SCPI:459),
   timebase only from the list in lower case (SCPI:443-450), `:MEMory?` only when stopped, probe unit in upper-case `V` (SCPI:467), `UNLIMITED` in
   upper case. Every setter is followed by a read-back that updates the UI with the real value (no error reporting, SCPI:438).
8. **Timeouts and a silent scope.** Each command has its own timeout (line 1 s, framed computed from the length, SNAP 10 s). On a timeout:
   drain, then one `*IDN?` probe. If that also fails, or the USB device disappears (a crash powers the scope off, SCPI:110-115),
   stop all traffic, show "scope not answering / off", and **never auto-retry a setter**. Reconnect only when you press Connect.
9. **Caution confirmations** for `*RST`, `:MODe`, `:FUNCtion`, `:CHANnel ON`, autoset, UPDATE/REBOOT, and the System key on the keypad (its
   menu holds "Default setting" and "Auto Calibration", NOTES:521).
10. **Log** every command sent and every reply (time-stamped) to a file, so a crash can be traced afterwards.
11. **Simulator.** A fake scope implementing the same table, used for development and tests, so the app is built without touching
    the device. The first device session uses read-only queries only, to measure the timings in §2.

---

## 6. A first version

Contents:
- the transport worker, allow-list table, lexical gate and deny list, with unit tests against scpi.md, and the simulator;
- connect / disconnect and the identity gate; the command log;
- the live CH1/CH2 plot from HEAD + CHx with divisions and units, Run / Stop / Single, and trigger status;
- a settings dock: channel on/off, coupling, V/div, offset, probe; timebase and H offset; trigger source, edge, level and sweep; acquisition mode and depth
  (all with read-back);
- buttons for screenshot (`:SNAP?` → PNG), screen-data export, and deep-memory export (when stopped);
- the decoder report view with Run / Hunt / Stop and protocol / source selection;
- a small timing benchmark (read-only queries) to replace the estimates in §2.

Size, est.: transport, table and tests ~600 lines, simulator ~200, GUI ~1,000–1,400, so **about 2,000 lines of Python**. New
dependencies: PySide6, pyqtgraph and numpy. Not in v1: measurements panel, DMM, generator, keypad, Bode, update helper,
local API for the CLI tools.

## Open questions for the user
1. Stack: PySide6 desktop window (recommended) or a browser UI served by Python?
2. OK to create a new venv and install PySide6, pyqtgraph and numpy (all open source)?
3. Should the app own the USB link exclusively (CLI tools only while it is disconnected), or should it later offer a local API?
4. Which firmware additions should go into the next build: KEY with release, the `:DECode?` end marker, the UI-layer snapshot, a drive switch?
5. Should the app ever drive a firmware update (no rollback), or should that stay manual?
6. Should scpi.md's `AUT` → `:AUTocalibration` statement be corrected or annotated (see §1)? The app denies `AUT` either way.
