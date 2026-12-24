# OpenHDS Desktop: a PC app for the OWON HDS2202S

A desktop program for the OWON HDS2202S handheld oscilloscope and the other models of the HDS200 /
HDS300 family (see "Supported models" below), made for looking at DMX512 and RDM
lighting-control signals. It shows the scope's picture on the PC, pulls whole recordings out of the
scope's memory one after another, reads the bytes in them, and checks timing and voltages against
the limits of the DMX and RDM standards. It can also show the scope's own screen, press the scope's
keys, and install a firmware package on it. The scope's two other instruments have a page each: the
multimeter (the reading large, minimum / average / maximum, holds, a trend, a log file) and the signal
generator (waveform, frequency, levels, output); a Bode page measures a circuit's gain and phase
with the generator and both channels.

Everything in it can be tried without a scope: the app comes with a simulated one.

## What you need

- Windows or Linux with Python 3.12, and the packages listed in `requirements.txt` (PySide6, pyqtgraph,
  numpy, pyusb, libusb-package). They are installed in `desktop/.venv`.
- To try it: nothing else. Start it with `--sim`.
- To use a real scope: an HDS2202S or another model of the family on USB, set to its PC-connection
  mode, and the right to open it: on Windows the WinUSB driver
  (installed once with Zadig), on Linux a USB rule ("On Linux" below). Recordings from the scope's memory, the scope's screen and keys, and
  the firmware update need the patched firmware of this project; with the original firmware the
  live picture and the settings work, the rest says that it is missing.
- Only one program can talk to the scope at a time. Close other tools that use it first, or press
  Disconnect in the app when another tool needs the scope (see "Connecting" below).

## Starting it

From the `desktop` folder:

    .venv\Scripts\python -m scopeapp --sim        the simulated scope
    .venv\Scripts\python -m scopeapp              the scope on USB

On Linux that is `.venv/bin/python -m scopeapp --sim`; see "On Linux".

Other choices: `--sim offline` (no scope there), `--sim stock` (original firmware), `--sim safe`
(patched firmware in its safe mode), `--sim uart`, `--sim modbus`, `--sim lin`, `--sim i2c`,
`--sim spi`, `--sim can`, `--sim ws2812`, `--sim nec` (a made-up signal of that protocol on the
inputs, and the decoder set to it), `--sim bode` (a twin-T notch at 1 kHz between the generator and CH2, for the
Bode page), `--sim-model NAME` with any of these (the simulated scope is that model of the
family, by its internal name, e.g. `--sim --sim-model HDS2102S_LS`; default `HDS2202S_LS`),
`--session FILE` (open a saved session at the start),
`--compact` (start in the small window), `--keep N` (how many recordings the history holds; 2000
if not given), `--bridge [PORT]` (start with the local SCPI bridge on, at 127.0.0.1 port PORT, 5025
if not given: see "SCPI bridge" below).

The simulated scope behaves like a scope probing a DMX / RDM line: wire A on channel 1, wire B on
channel 2. It plays made-up DMX / RDM traffic: a healthy exchange, and records that each contain
one fault, so that there is something to find, plus two recordings of the scope's own DMX test
signal. Recordings of a real bus are not part of this repository; if you put your own into
`scopeapp/simdata` under the names `bus_rdm_1M_1.bin` to `bus_rdm_1M_8.bin`, the simulator plays
them too. Voltage figures in the simulator are made up and are not measurements. Its "own screen" on the Remote page is a drawing of the simulator's,
not the real scope's menus, and its firmware update writes to a temporary folder. Its multimeter
measures made-up values that move (a 12 V battery under a load that switches, a current that goes
over range for a few seconds every two minutes, a 120 Ω terminator with the leads coming off now
and then), and its generator takes and refuses values as the write-up of the real one's firmware
says it does. The scope of `--sim` reports patch build 29362076 (the latest release), so it says what
it has (`:DECode? C`), lists its menu rows, can be backed up (Device dialog, Backup: the simulator's
made-up flash), decodes Modbus, its multimeter is read with the combined reply and it has the own
colour themes and the sensors; in multimeter mode it takes 0.2 s to answer a
question, as the real one was measured. Its own themes are kept in memory: a theme saved to it is
there after a simulated restart, not after the app is closed.

To be certain that a run cannot reach a real scope, set the environment variable
`SCOPEAPP_FORBID_REAL=1` first. The app then refuses to open USB at all, with or without `--sim`.

## On Linux

Everything works as on Windows, the firmware update too. It needs a distribution with glibc 2.34 or newer (Qt's
requirement: Ubuntu 22.04, Debian 12, Fedora 35) on a 64-bit PC. From the `desktop` folder:

    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    sh linux/install.sh
    .venv/bin/python -m scopeapp

Without Python: the [latest release](https://github.com/FromAtotheZ/OpenHDS/releases/latest) has the app as a stand-alone
program, `OpenHDS-Desktop-linux-x86_64.tar.gz`, for Ubuntu 22.04, Debian 12, Fedora 36 or newer. Unpack it anywhere, run
`./install.sh` in it once (the USB rule and the menu entry, as below) and start `./OpenHDS-Desktop`.

- **`linux/install.sh`** does two things. It installs the USB rule `linux/70-openhds.rules` (it asks for your
  password): without it only root may open the scope, and the app says so. And it puts "OpenHDS Desktop" into the menu.
  `--no-rule` leaves the rule out, `--remove` takes both away. Unplug the scope and plug it in again afterwards.
- The rule gives the scope to whoever is **logged in at the PC**. On a machine you only reach over the network, add
  `MODE="0666"` to its line.
- On X11, Qt needs the library `libxcb-cursor`: `sudo apt install libxcb-cursor0` (Fedora: `xcb-util-cursor`).
- **The firmware update** finds the scope's drive among the removable disks. Most desktops mount it by themselves; where
  none does, the app asks `udisksctl` to, as the file manager would. The copy is read back past the file cache, and the
  drive is unmounted before the scope restarts.
- The app brings its two fonts along (Inter and JetBrains Mono, in `scopeapp/fonts`, under the SIL Open Font License).
- **Tried** on Ubuntu 24.04, on X11 and Wayland, with the simulated scope plugged into a virtual USB bus
  (`tools/virtual_usb.py`): connecting, live view, screen picture, keys, and a whole firmware update. **Not yet tried
  with a real scope on a Linux PC.** If you do, please say how it went.

## What it does

### Oscilloscope

The first page (called Bench before December 2026).

- **Live view.** The scope's own screen trace for both channels, with volts and time scales, the
  trigger level and position, and voltage readings. About seven pictures a second on a real scope.
  The traces exist only while the scope is an oscilloscope: in multimeter or generator mode the live
  view asks for none (the hint above the plot says why), looks at the mode every 2 s, and starts again
  on its own when the scope is back in oscilloscope mode.
- **Settings.** Channel on/off, volts per division, position, coupling, probe; time per division,
  horizontal position, memory depth; trigger source, edge, level and sweep; Run / Stop, Single,
  Autoset (asks first). After every change the app asks the scope what it is now set to and shows
  that answer. Until the answer is in, the control shows the new value greyed with "sent, waiting
  for the read-back".
- **Capture loop.** Takes one recording after another from the scope's memory, both channels at
  once, each stamped with the time. It keeps the newest 2000; you can step through them, pin the
  ones to keep, and give them names.
- **Moving about on the waveform.** The wheel zooms in time, a double click shows the whole
  recording again. Drag with the left mouse button to move the window: what is under the cursor
  stays under it (up and down does nothing). At the start or end of a recording the window stops;
  keep dragging a quarter of the plot's width further and the recording before or after it comes
  on, at the edge that adjoins, so a long drag scrolls on through the history. With the whole
  recording on show every quarter of the width is one recording. The History bar follows, and at
  the oldest and the newest recording nothing more happens. Left / Right move the window by a tenth
  of itself, Page Up / Page Down step to the recording before / after (click the plot first).
  While the loop runs, a drag holds the recording you took hold of, as a step back does: the loop
  goes on and the plot stays. Drag on past the end of the newest recording, or pick the newest one
  in the History bar, to follow the loop again. The live trace can be moved the same way when it
  is zoomed in; it has no recording before or after it.
- **Window length.** The scope records 8000 samples whatever the timebase, so a longer recording
  means fewer samples for each bit. The Window section at the top of the settings offers three,
  each with what it costs (the figures are the measured ones of `analysis/low_rate_decode.md`):
  - *8 ms, full detail* (500 µs/div, 4 samples per bit): every byte and limit is checked. Holds
    about 177 DMX slots: a longer frame is cut off.
  - *16 ms, 2 samples per bit* (1 ms/div): on the live bus 98.5 % of the bytes read right, 1.4 %
    were flagged (0.4 % of them wrong), none wrong without a flag; 21 of 22 RDM messages.
  - *32 ms, whole DMX frame, clean signals only* (2 ms/div, 1 sample per bit): the generator's
    frames read 3583 of 3583 slots; on the live bus 5.4 % of the bytes were flagged, 0.16 % wrong
    without a flag, 1 % missing. Not for RDM replies.

  Choosing one sets the scope's timebase (and 8 k of memory, if it was at 4 k) like any other
  setting, and the card waits for the read-back. A recording read at 2 or 1 samples per bit says
  so above its packet table. Its flagged bytes are drawn dashed with a question mark, and nothing
  that rests on the value of a byte - a checksum that does not add up, a low stop bit - is called
  an error there: the low-rate decoders misread a byte now and then, so such packets are listed
  as "uncertain", counted apart in the statistics, and never trip the hunt. At 2 samples per bit
  the timing limits are still judged on packets without a flag; at 1 sample per bit no limit is
  judged at all.
- **DMX slots.** The DMX tab lists the slots of a frame of the recording on show - slot, value,
  and whether the decoder flagged it - with a map of all 512, and says which slots were inside the
  window: the whole frame, or slots 1 to n with the rest past the end. Bytes ahead of the first
  break belong to a frame that began earlier; they are counted, and no slot number is claimed.
  When the next DMX frame's break is in the recording too, it gives the refresh rate ("Refresh
  rate 44.1 Hz: 22.7 ms from this frame's break to the next frame's"), and a frame of more than
  the 512 slots DMX512 allows is said (and is an error).
- **RDM transactions.** The RDM tab pairs every request with its reply, in a recording and over the
  session: controller, responder, parameter by name, transaction number, the response (with the
  reason of a NACK) and its delay. It says so when there was no reply in a full response window,
  and "reply not in window" when the recording ended too soon to tell - that is not an error.
  Broadcasts expect no reply; the break-less answer to a discovery request is read as one device,
  a collision, or nobody. Its second list is the devices seen answering: manufacturer id, last
  seen, good, bad and missing replies, the response delay (minimum, last, maximum) against the
  176 µs to 2.0 ms limit, and the signal levels. Only a reply that is all there, with a right
  checksum and no flagged byte, puts a device on that list. A click on any row opens its recording.
- **Long-run recorder.** The Recorder tab lets the loop run for hours and keeps only what matters:
  recordings that match the hunt conditions or carry an error, and one ordinary recording per
  interval you set. Everything else is decoded, counted and dropped. It shows counts per minute,
  the share of bus time that was actually seen, and the memory held against the bound you set
  (ordinary recordings make way first, then the oldest hits; pinned ones never). The session file
  is written at the interval you set and once more when the recording ends, so a crash loses at
  most that interval and a pulled cable nothing that was captured. Opening that file brings back
  the history, the log, the statistics, the RDM lists and the recorder's counts.
- **Decoding.** Every recording is read as DMX512 / RDM on the PC, in the background, so the
  window stays free while the loop runs. The bytes are drawn under the waveform where they occur,
  and listed as packets in a table with a filter. Click a packet to jump to it on the waveform, or
  click the waveform to find the packet. Two senders with different signal levels in one recording
  (a controller and a fixture) are each read with their own levels.
- **Other protocols.** *Mode* in the Decoder section chooses what a recording is read as. Besides
  DMX / RDM there are the seven other protocols the scope's own decoder has, read by the same rules
  (see [DECODING.md](../docs/DECODING.md)), and Modbus RTU, which only the app decodes:

  | Mode | Wiring | Settings | What is listed |
  |---|---|---|---|
  | UART | one wire, or A − B on an RS-485 pair | baud (Auto, 9600 to 1,000,000), format (the scope's 8N1 8N2 8E1 8O1 7E1 7O1 at the top; every other one of 5 to 9 data bits, parity N, E, O, M (mark) or S (space), 1 or 2 stop bits in a list per data-bit count), bit order (LSB first, MSB first), polarity | bytes, as text where they are text (9-bit values as three hex digits); framing and parity errors; a break. A pause of two character times ends a packet |
  | Modbus RTU | one wire, or A − B on an RS-485 pair | baud, format (Auto, 8E1, 8O1, 8N2, 8N1), polarity | one packet per frame: request, reply or exception, the address (0: broadcast), the function by name and its data (start address, quantity, values), the CRC; a reply names its request and the time it took |
  | LIN | one wire | baud, polarity | break, identifier with its parity, data, checksum (classic or enhanced) |
  | I2C | clock and data on the two channels, either way round | which channel is the clock | start, repeated start, stop; address (7 or 10 bit), read or write; every byte with ACK or NACK |
  | SPI | clock and MOSI on the two channels | which channel is the clock, SPI mode (0-3), word size (4 to 16 bit), bit order | the words of each frame; a pause in the clock starts a new frame; a partial word |
  | CAN | the bus as one logic signal, or CAN high − CAN low as A − B | bit rate, sample point (75 % unless set), polarity | identifier (11 or 29 bit), remote request, length, data; CRC, acknowledge, stuff error; error frames and overload frames |
  | WS2812 | the data line | polarity | the colour of every LED; a reset gap (50 µs) starts a new frame |
  | NEC IR | the output of an infrared receiver | polarity | address, command and its check byte; repeat codes |

  Their packets are in the Packets table and as boxes under the waveform like those of DMX, with the
  byte or field that is wrong in red: a framing or parity error, a NACK, a wrong CRC or checksum, a
  stuff error, a partial byte, a CAN error frame. A baud or bit rate on Auto is measured from the
  recording and shown under the setting. Polarity Auto tries the other way round when the first
  reading makes no sense.

  What the app checks beyond the scope's decoder:
  - *Modbus RTU*: a silence of 3.5 characters ends a frame (a fixed 1.75 ms above 19200 Bd); the
    CRC-16; requests and replies paired, with the response time; an exception reply (function code
    + 0x80) is named with its code ("Illegal Data Address") and counts as a NACK for the hunt, not
    as an error. Format Auto tries 8E1, 8O1 and 8N1 and keeps the one whose CRCs come out right. A
    reply sent sooner than the standard allows (many devices do) is still a frame of its own: a
    pause of 1.5 characters (0.75 ms above 19200 Bd) behind bytes whose CRC is right ends a frame
    too, and the reply's details say how short the silence was. A pause of more than 1.5
    characters inside a frame is noted, not called an error. The first frame of a recording that
    starts in the middle of it is shown as cut off and not checked (unless its CRC is right).
  - *Autobaud*: the bit time is measured from the shortest common pulse, which is two or three bits
    long when the data has few single bits. Half and a third of it are tried as well (UART, Modbus,
    LIN), and the reading with the fewest errors whose pulses fit its bits is kept. When another
    rate reads the recording just as cleanly, the note under the setting says "unsure: ... read it
    without an error too": set the baud by hand then.
  - *UART sync*: a recording that starts in the middle of a stream can take a data bit for a start
    bit. Until the line has been idle for a whole character, or a break was seen, bytes are drawn
    dashed with a "?" and the row says "3 bytes unsure"; a framing or parity error among them is
    not called an error. After a stop bit the next start bit is looked for one sample sooner than
    the scope does, so a sender a little fast is still read at 4 samples per bit.
  - *CAN*: a bit is read at 75 % of its time (the setting offers 50 to 87.5 %), which keeps a bus
    that is slow to let go of dominant readable. Six or more dominant bits in a row (stuffing never
    allows that) with 8 recessive behind them are a flag: an overload frame when it starts just
    after a frame's end, otherwise an error frame (an error, red), and the packet says where
    (inside a frame it broke off, right after a frame nobody acknowledged, in a frame's end). When a
    frame's CRC ends in five equal bits, a stuff bit comes before the CRC delimiter; the app leaves it
    out.
  - *WS2812*: a high pulse of 0.55 to 0.65 µs is neither a clear 0 (0.4 µs) nor a clear 1
    (0.8 µs): its byte gets a "?" and the row says "1 byte unsure". A frame the recording starts
    or ends in (less than the 50 µs reset in front of it or behind it) is shown as cut off: when
    the recording starts inside it, its bytes are out of step with the LEDs.
  A recording too coarse for the protocol is not guessed at: the table says what is missing (UART,
  LIN and CAN need 2.5 samples per bit; WS2812 needs 5 MSa/s, so 100 µs/div or faster; an infrared
  code needs a recording of 68 ms, so 10 ms/div). The hunt, the session log and the exports take
  these packets as they take DMX ones. The DMX tab, the RDM tab and the Statistics are for DMX and
  RDM alone: under another mode they say so and take nothing in, and no limit is judged.
- **Measurements.** For each packet: break and mark-after-break length, gap between slots, bit
  rate, the delay before an RDM reply, and the high and low voltages. A DMX frame also gets its
  duration (break to the last stop bit, when it is all in the recording), the time from its break
  to the next break (BREAK-to-BREAK: at least 1196 µs, E1.11; shorter is a timing error), and its
  refresh rate when the next DMX frame's break is in the recording; more than 512 slots is an
  error. Two breaks in one 8 ms recording take frames shorter than about 170 slots. With both
  wires connected
  also the difference A minus B and the common-mode voltage. Values outside the limits are marked.
  The Statistics tab gives minimum, mean and maximum of each over the session, per sender (for the
  controller also break to break, refresh rate and DMX packet length), and a click on a minimum or
  maximum opens the recording it came from.
- **Spectrum.** The Spectrum tab (beside Readings) shows the spectrum of the recording on show: a
  windowed FFT of CH1, CH2 or A − B in volts, drawn in dBV (decibels against 1 V rms) or in volts
  rms. A sine of amplitude A reads A / √2 V rms, 20·log10(A / √2) dBV, under every window: each
  window's gain is taken out, and a peak's level is the energy of the window's lobe around it, so a
  tone that falls between two bins still reads its true level (the curve itself, bin by bin, dips
  up to 1.4 dB there under Hann). The recording's mean (DC) is taken out first and given in the line
  over the plot, with the number of points, their rate, the window and how many were averaged; the
  caption beside the tabs gives the recording and the width of a bin.
  - *Channel*: CH1, CH2 or A − B (A − B needs both channels in the recording).
  - *Window*: Rect, Hann (the default), Hamming, Blackman, Flat-top. Hann for most things; under
    Flat-top the curve itself shows a tone's level to 0.01 dB wherever it falls, with the widest
    peaks; Blackman keeps a weak tone next to a strong one apart; Rect only for a signal that repeats
    exactly within the recording. (The peak table reads levels right under all but Rect.)
  - *Average*: 1, 4, 16 or 64 recordings, power averaged: the one on show and those before it in
    the history, back to the first taken at another sample rate or length. It steadies the noise
    floor (so a weak tone stands out of it); it does not lower the floor, and tones keep their level.
    Stepping back in the history averages the recordings before the one stepped to.
  - *Scale*: dBV or V rms.
  - The wheel zooms the frequency axis, a drag moves it, a double click shows the whole band again.
    The frequency and level under the mouse are read out at the top right; a click on a row of the
    peak table puts the line on that peak.
  - *Peaks*: the five strongest, numbered on the plot and in the table, each with its frequency
    refined between bins (a parabola through the log power of the highest bin and its neighbours:
    within a tenth of a bin under Hann, Hamming and Blackman, a fifth under Rect and Flat-top) and its
    level. A peak has to stand 15 dB over the median of the spectrum; two closer than two window lobes
    are one peak and its skirt.
  - *THD, SINAD, ENOB*: THD adds up H2 to H9 (those under half the sample rate), each as the energy
    of its lobe less the noise under it, against the fundamental (the strongest peak), in dB and %.
    SINAD is the fundamental against everything else in the band but DC; ENOB = (SINAD − 1.76 dB) /
    6.02 dB, for the signal as it is: a sine that does not fill the screen gives fewer bits. Where a
    figure cannot be trusted it is not given, and the reason stands under it: no tone stands out of
    the noise; the recording is clipped (more than one sample in 512 at the ADC's limits: use a
    larger V/div); the window is Rect (it leaks the fundamental into the harmonics); the fundamental
    is too near 0 Hz (closer than 7 bins under Hann, Hamming and Blackman, 9 under Flat-top: a slower
    timebase puts more cycles in the recording). THD alone is also refused when H2 lies past half the
    sample rate (a faster timebase), when the fundamental is under half a division high (a smaller
    V/div), or when it stands less than 20 dB over the noise.
  - *Live*: in the live view the tab shows the spectrum of the scope's screen trace, 300 points over
    the 12 divisions, marked *coarse*; averaging is then over the last frames that came while the
    tab was open. Where the screen trace is min/max pairs (at most timebases) the middle of each pair
    is taken, which is no true sampling: no THD or SINAD is given from it.
  - *Limits*: a recording is 8000 samples, so a bin is the sample rate divided by about 8000 (125 Hz
    at 1 MSa/s, 500 µs/div) and the band ends at half the sample rate; a slower timebase gives finer
    bins and a lower top. A window spreads a tone over a few bins (its noise bandwidth, ENBW in the
    line over the plot: 1.5 bins for Hann, 3.8 for Flat-top). Nothing filters the signal before it
    is sampled, so what lies above half the sample rate folds back into the band. Averaging is over
    recordings, which the loop takes a few a second with gaps between them: not one long measurement.
    The record has 8 bits: a sine that fills the screen reaches a SINAD of about 48 dB at best (ENOB
    a little under 8).
- **Hunt.** Looks at every recording for something you choose - an RDM NACK (or a Modbus
  exception), a checksum, framing or timing error (a short BREAK-to-BREAK and a DMX frame of more
  than 512 slots among them), a parameter id, a start code, a device, a break shorter than a given
  length - and then pins the recording, beeps, or stops the loop.
- **Session log.** While the log runs, every packet is listed with the time; show only the errors
  if you like, and click one to open its recording.
- **Export.** From the Export button: the waveform of the recording on show as CSV (time, CH1 and
  CH2 in volts), its decoded packets as CSV (with the positions of flagged bytes, and `# key=value`
  lines in front of the header that say how it was read: mode, signal or wires, polarity as read
  and as set, sample rate, samples per bit, baud and whether it was fixed, set or measured, format,
  threshold and noise band in volts, the trigger's position, the app version and the recording's
  time; the columns are the ones they always were, and pandas reads it with `comment="#"`), the session log,
  the statistics and the RDM transactions as CSV, and a report of the session as one HTML file:
  summary, the limits with pass or fail, the device list, and the worst recordings as small
  pictures. The report has its style and pictures inside it and opens in any browser offline.
- **Sessions.** Save the kept recordings with the log and statistics in one file, and open it
  again later without a scope. The file is a numpy `.npz` archive with a JSON description inside;
  the format is written down at the top of `scopeapp/session.py`.
- **Compact window.** A small window with only the picture, Run / Stop and the four settings used
  most. On the Multimeter, Generator and Bode pages it keeps the page's main display; the mode strip
  (which mode the scope is in, and the switches) is left out there and comes back with the full window.
  **Show** on its bar picks what it keeps, per page: the Oscilloscope's controls, picture and packet
  line; the Multimeter's reading, Min / Max / Avg and trend (the reading alone makes a small voltage
  display); the Generator's output and preview; the Bode plot's gain and phase. One part always stays.
  With everything ticked the window is 760 × 520 as before; with less it fits what is left. The choice
  is kept per page in `settings.json` beside the `sessions` folder, also after a restart.

### Remote

The scope's own screen as a picture, at twice its size, and the scope's keys as buttons: F1 to F4
under the picture, Mode, CH, Hori, Trigger, Measure, Save, Back, Auto, Run / Stop and the four
arrows beside it. On the keyboard: F1 to F4, Esc for Back, Space for Run / Stop.

- One picture takes about 2.6 seconds (5.5 with a firmware build before 30018518), and the link carries nothing else meanwhile: the live plot
  pauses, and the page says "Reading the new screen" with the old picture dimmed and marked with
  its time. It is a picture, not a live view.
- A new picture is read when you press Refresh now, and (unless you untick "Refresh after each
  key") 0.3 s after the last key you sent. A key pressed while a picture is being read goes out as
  soon as the picture is in, and gets a picture of its own.
- Mode and Auto ask before they are sent: they change what the scope is doing. The System key is
  not offered at all: its menu holds the factory reset and the calibration.
- "Save scope screen" writes the picture as a PNG file.
- The page is off while the capture loop runs.

### Multimeter

The scope's multimeter on the PC. It reads the meter while the page is on show (or its log runs) and
the scope is in multimeter mode.

How it reads depends on the firmware. The patched firmware from build 28899978 on answers one
question, `:DECode? M`, with everything in one line: function, range, automatic or manual, HOLD,
REL, the reading as the scope's screen shows it, `OL` for an overload, and the number of the meter
chip's reading. The page asks that one question per reading. Any other firmware (an older patch
build, the stock firmware, safe mode) is asked the stock questions, several per reading, and the
page works as before; the points below say where the two differ. Measured on the real scope, every
stock question takes about 220 ms in multimeter mode, which gave 1.6 readings a second. The
simulated scope keeps that pace: there the stock questions give 1.7 readings a second and the
combined one 4.7 (the meter chip itself has about 7). While the combined reply is read, the app
also stops asking the scope for its mode: the reply names it.

With a sensor set on the scope (a thermocouple, a current clamp or Scale, METER list or `:DECode SENsor ...`,
docs/USING.md "Sensors"; patched firmware from the build after 29186088, Scale from the build after 29196346), `val=`
and `unit=` stay the meter's own reading, but `min= avg= max=` are in the sensor's unit and `su=` says which: `C`,
`F`, `K` (a thermocouple or an RTD), `A`, `dBm` / `dBV`, `%` (4-20 mA), or Scale's own unit (empty when it has none). Such statistics are not numbers of the reading's
quantity (a temperature, a clamp's amps on a volts reading, a pressure), so the app leaves them out
(scopelink.parsers.parse_dmm_line) and its statistics stay empty while a sensor is on. (Not yet handled: a Scale
whose own unit is `V`, `A`, `ohm` or `nF` - its statistics would be taken as the reading's.) `:DECode? S` answers
with the sensor's settings, the limit alarm's (`alarm= hi= lo=`), the value and whether the alarm is tripped
(`trip=`) in one line.

- **Sensor and Limit alarm** (in the side column, for a scope from build 29202363 on: scopeapp.sensors,
  scopeapp/views/sensorsview.py, the words in scopelink.sensors). The scope's sensor, its settings and the limit
  alarm as the scope has them, read with `:DECode? S` when the page comes on show and every 2 s while it is on
  show, with a line saying what the scope shows ("on the scope: Scale · 2.468 bar · ALARM: above the high limit",
  "the meter is not in Ohm", "METER.TXT: pending"). The fields are where the values are typed: the thermocouple's
  type, cold junction and unit, the clamp's factor, the RTD's type, dB's reference, 4-20 mA's range and currents,
  Scale's m, b and unit, the alarm and its two limits; the rows follow the chosen sensor and alarm. 4-20 mA has the
  rows of the scope's own list: Range low, Range high, Unit, Low current, High current. The scope keeps the range in
  Scale's m and b (the value is m x % + b), so the range shown is worked out from them (low = b, high = 100 m + b)
  and a changed range is sent as `M` and `B`, as the scope's keypad sets them (m = (high - low) / 100, b = low; each
  end a sign, up to 9 digits, up to 4 decimals); a range left as it was sends nothing. Under them, **Scope screen**
  has **Show** Off / On: Show on screen, the meter's reading as one line at the bottom of the plot while the scope
  is in oscilloscope mode (`:DECode SENsor SCOPE ON|OFF`, `scope=` in the answer; builds from 29255684 on, for an
  older build the section is hidden and the setting never sent). **Send to the scope**
  sends one `:DECode SENsor ...` per setting that differs from the scope's (the sensor last), each through the
  table and the gate, and reads the settings again; a value the firmware would not take is not sent at all (the
  note says which). **Read again** drops what was not sent. A Scale unit can be letters, digits and `. + -`
  from here (the gate); `%`, `/` and the like go into METER.TXT on the scope's drive. Nothing is sent to an older
  build (it reads `:DECode SEN...` as STOP), nor while the capture loop or an update has the link.

- **The mode strip** at the top says which mode the scope is in. In any other mode the multimeter
  does not answer, so nothing is read or set and the page says so; "Switch to multimeter mode"
  asks first and then switches. "Switch to oscilloscope mode" is there, on this page, on the
  Generator page and in the line under the Oscilloscope page's plot, whenever the scope is not an
  oscilloscope. The app never changes the mode by itself, and it does not switch back when you leave
  the page.
- **The reading**, large, with the function, the range, HOLD and REL. With the combined reply it
  is the scope's own digits and unit (`12.34 mV`), and an overload is "OL", in red, and in none of
  the numbers.
- **0 or OL** (stock questions only). `:DMM:MEAS?` answers `0` both for a reading of zero and for
  an overload ("OL" on the scope's screen); the real scope has been seen to do so.
  Such a reading is shown as "0 or OL" (in resistance, continuity and diode, where open leads are
  the usual case, "OL or 0"), never as the number 0, and it stays out of minimum, average, maximum,
  the charge counter and the trend. If you can see on the scope's screen that these are real zeros,
  tick "A reading of exactly 0 is zero". With the combined reply a 0 is a zero and the tick box is
  not there.
- **Minimum, average, maximum, count** since the last Reset or the last change of function, input
  or REL. With the stock questions a reading counts only after the scope has confirmed that
  function, range, REL and HOLD were still the same, so a key pressed on the scope does not mix two
  quantities; that costs about half a second of delay in the numbers (the large reading is not
  delayed). The combined reply says with every reading what it is a reading of, so it counts at
  once; and a reply that repeats the number of the reading before it is the same reading again,
  which is shown and counted once.
- **On the scope** (combined reply only): the line under the four numbers is what the scope's own
  meter screen has counted: n, minimum, average, maximum, in DC current its charge, and whether
  its own log runs. The scope sees every reading of its meter chip, the page the ones it asked for,
  so the two counts differ. With the scope's stock meter screen there are no such numbers, and the
  line says so.
- **Trend.** The readings over time, as a line with a bar from the lowest to the highest reading of
  each column. It runs for as long as you like in a fixed amount of memory: when its 3600 columns
  are full, neighbours are joined two by two (minimum and maximum are kept), so 15 minutes have
  0.25 s per column, an hour 1 s, a day 32 s. The wheel zooms the time axis, a drag moves it, "Show
  all" goes back to following; the line under the mouse gives the figures of that column. Red
  ticks at the bottom mark readings that were no numbers.
- **Function, input, range.** DC and AC volts, DC and AC current, resistance, continuity, diode,
  capacitance; the V or mV input, the 10 A or mA input; Auto, and Next for the next manual range.
  A current function asks about the leads first (the scope's own keys ask for a second press
  there). After every click the app shows what the scope read back; with the combined reply that
  is the next such reply after the command, and the control waits for it. The stock questions do
  not say whether the range is automatic or manual: the page then shows what was last asked for
  from here, and "AUTO?" when it does not know. The combined reply says it, and AUTO or MANUAL on
  the page is the scope's word, also after a key pressed on the scope.
- **HOLD and REL** with their read-back; while HOLD is on, the reading and all numbers stand still.
  The combined reply says that REL is on, not to what: the reference is asked for once, with the
  stock question, when REL comes on.
- **Hold in the app** (Off, Delayed, Stable, Auto): besides the meter's own HOLD, the page can hold
  the reading it shows by itself. Nothing is sent to the scope, which goes on measuring; the
  minimum, average, maximum, the trend, the charge counter and the log go on with every reading.
  The chip beside HOLD and REL says which is in use: "APP HOLD: STABLE" (or the seconds left of
  Delayed) while it looks, lit "HELD · STABLE" while it holds; the held reading is drawn in blue,
  and the line under it says when it was taken. **Release** lets go, and the hold looks for the
  next reading. **Beep when it holds** makes the PC beep each time it takes one. A digit below is
  the last place of the reading as the scope's screen shows it (1 mV for `12.345 V`), so the rules
  fit every range.
  - *Delayed* holds the first reading that comes 1 to 60 seconds (6 to begin with) after you chose
    it or let go: time to put the probes on and take your hands away.
  - *Stable* holds when the readings have stayed within 5 digits of each other for 1 second, with 3
    readings at least. OL or "0 or OL" starts the second again. It stays held until you let go.
  - *Auto* holds like Stable, and lets go by itself when the reading moves by more than 20 digits
    from the one held, or when the probe is taken off: a reading within 50 digits of zero, or OL.
    Such readings are never held; the next stable one is.
- **Charge counter** in DC current: ampere-hours, signed, added up between readings that follow
  each other within 2 seconds. Over an overload, a HOLD or a longer gap nothing is added and nothing
  is estimated; the page says when and why the counter stands still.
- **Log to a file.** A CSV file in `desktop/meterlogs`: one row per reading, one row per 1 s, 10 s
  or 1 min with count, minimum, maximum and average, or a row **on change**; plus the charge
  counter in DC current, a flag where readings were no numbers, and a **status** for every row:
  `ok`; `overload` (OL or "0 or OL" among its readings); `held` (nothing came because the scope's
  HOLD was on); `no data` (nothing came at all: no link, another mode, the link busy); `other
  function` (a row of another function than the log's own, which is the function of its first
  reading; its figures are kept). Silence is one row: in a row per interval one `no data` row stands
  for a whole run of empty intervals (a PC that slept the night writes one row, not thousands); a
  row per reading and on change write one after 5 seconds without a reading. Start and Stop, with
  the elapsed time on show. The file is put on the disk every 5 seconds, so a crash loses at most
  that. The log keeps running when you look at another page. "Open a log" shows the trend, the
  numbers and the rows of an earlier file again, also of one that was cut off by a crash; for a log
  on change the numbers are those of its end line.
  - *On change* writes a row when a reading leaves the band around the last reading written: ±0.1,
    0.5, 1 or 5 % of it, and never less than 5 digits (so a reading near zero does not write a row
    for every last digit). The first reading, a change of function, OL coming or going and the
    first reading after a silence make a row as well. Each such row is that one reading.
  - *Stop after* 10 min, 1 h, 8 h or 24 h ends the log by itself; the log line shows the time left,
    and the closing line of the file says why it stopped.
  - When the log stops, its last line sums it up: `# end=<time>,t_s=..,count=..,min=..,max=..,avg=..`
    over every reading of the log's own function that was a number (on change: also the readings no
    row holds).
  - *Versions*: the files are version 2 (`# Scope bench multimeter log,2`): the status column, the
    end line, on change and the duration are new. This version still opens version 1 files (their
    status is worked out from the flags); an older version of the app does not open version 2
    files, and this one says so for a version it does not know.

### Generator

The scope's signal generator. It answers and acts in every mode of the scope, so this page works
whatever the mode strip says; generator mode only puts the scope's own generator menu on its screen.

- **Waveform**: sine, square, ramp, pulse and the scope's eight arbitrary waveforms.
- **Parameters**: frequency or period, amplitude and offset or high and low level, and what the
  waveform has of its own (symmetry of a ramp; duty cycle, width, rise and fall time of a pulse).
  Type a value with or without a unit (`2.5k`, `2.5 MHz`, `250 mV`, `40 ns`) and press Enter.
  Beside each field stand the limits that hold right now for this model: 0.1 Hz to 25 MHz for a
  sine, 5 MHz for square, pulse and arbitrary, 1 MHz for a ramp; amplitude plus twice the offset
  at most 5 V into High Z (half of it into 50 Ω). A value outside them is not sent, and the page
  says why. What the scope read back is what the field then shows.
- **Load**: High Z, 50 Ω or another value; the scope works its amplitudes out for it.
- **Output**: its state is always on show. Switching it on asks first. Choosing a waveform makes
  the scope switch its output on by itself; the app says so before, and when the output was off it
  switches it off again right away (it is on for a moment).
- **What is set**: a drawing of two periods of the configured waveform with its levels. It is drawn
  from the settings, it is not a measurement.
- **Bus test signals** (patched firmware): a DMX frame of 180 slots, an RDM discovery request, or
  the DMX frame with its levels swapped, played in place of the waveform until "Normal waveform".
  Each asks first. The scope has no reply that says what it plays, so the page only knows what it
  sent.

### Bode plot

Gain and phase of a circuit against frequency, measured with the scope's own generator. Wire Gen
Out to the circuit's input and to CH1, and the circuit's output to CH2 (probes x1 give the finest
V/div; the page reads the probe setting and works with either). The scope must be in oscilloscope
mode and run the patched firmware (the page reads both channels' records with `:MEMory?`); the
mode strip at the top has the switch.

- **Sweep**: start and stop frequency (0.1 Hz to 25 MHz), the number of points on a log grid
  (2 to 201), the generator's amplitude, and repeats (1 to 16 captures per frequency).
- **Start the sweep asks first**: the sweep switches the generator output on, and Gen Out then
  drives the circuit. Nothing is sent before the answer, and the output goes on last, after the
  other settings. The generator must already play **Sine**: the page never chooses a waveform
  itself, because on this scope a waveform sent over USB switches the output on. "Choose Sine …"
  does it the Generator page's way (it asks, and switches the output off again when it was off).
- **Each point**: the frequency is set and read back (the read-back is the frequency used), the
  timebase is chosen for at least 8 periods on the screen, the circuit is given 3 periods to settle,
  V/div is chosen per channel for the trace where the channel's zero line is, and one single shot
  reads both channels. A trace that runs off or is small gets another V/div and the shot is taken
  again. Each channel is then measured with a single-bin DFT (Hann window, mean removed) at exactly
  the frequency played; gain and phase are CH2 against CH1, so the trigger does not matter. Repeats
  are averaged as complex numbers (CH2/CH1), which keeps noise from raising the gain or wrapping the
  phase.
- **CH2 too weak for a phase**: under 2 codes peak (0.08 div at the finest V/div) or under 3 times
  its own noise. The gain is still shown (hollow on the plot), the phase is not.
- **Figures** over the plots: the −3 dB corners f1 and f2 (3 dB under the highest gain, either side of
  the peak, or either side of a notch), a **notch f0** (the lowest gain, inside the sweep and 10 dB
  or more under both ends, placed where the response passes nearest zero between two points) or a
  **centre f0** of a band-pass (the geometric middle of f1 and f2), and for a loop gain the **gain
  margin** (minus the gain where the phase falls through −180°) and the **phase margin** (180° plus
  the phase where the gain falls through 0 dB). The phase is unwrapped from the lowest frequency.
  Figures are interpolated between the two points around them in log frequency: use 10 points a
  decade or more for corners within about 1 %.
- **The plots** keep still while a sweep comes in: the frequency axis shows the sweep's whole span from
  the first point on, and the points fill it in from the left; the gain and phase axes only grow as
  new values need room (at least 6 dB and 30° tall, so a flat curve is not blown up). Drag sideways
  to look closer; a refresh keeps that, a new sweep shows its span again.
- **Points**: a table of frequency, gain, phase, both amplitudes (Vpp), repeats and a note (no
  trigger, clipped, too weak). **Export CSV** writes the points and the figures.
- **What it changes on the scope**, all of it written down first and put back at the end (also after
  Stop or an error), in this order: the output off first (it drives a circuit), the sweep to Auto
  (a stopped scope only zooms inside its record), frequency, amplitude, timebase, V/div, a channel
  that was off, trigger source and level, the memory read-out, the sweep mode, and run or stop as
  before. The channel positions, couplings and probes are not touched. "On the scope" lists what is
  changed while the sweep runs. If the USB link is lost in the middle, nothing can be put back: the
  page says what was left changed, and the output may still be on.
- While a sweep runs, the Multimeter and the Generator page wait, the mode does not change and the
  capture loop does not start; a sweep does not start while the capture loop or an update runs.
- `python -m scopeapp --sim bode` plays a twin-T notch at 1 kHz between the simulated generator and
  CH2.

### Themes

The colours of the scope's own screen: make and edit a theme, see it on real scope screens, send it
to the scope and save it there. The scope draws its bars, labels and menus from 16 colours; three are
fixed (transparent, white, black), a theme is the other thirteen and a name. Sending and saving need
the patched firmware from build 29184522 on; with any other firmware the page says so and sends
nothing, and theme files still open and save.

- **Left: the themes to start from.** The scope's eight own slots, as the scope reports them (read
  when the page comes on show, and on Read again), its eight built-in themes, and the preset files
  of `themes/` in the project folder. A green dot marks the theme the scope shows. Click one, then
  **Edit** (into the middle), **Use on scope** (the scope shows it), or **Delete** (an own slot; asks
  first, and empties the slot and its file on the scope).
- **Middle: the theme being edited.** Its name (15 characters: what the scope keeps) and the
  thirteen colours, each with what it paints. Click a swatch for the colour dialog, or type
  `#RRGGBB`. Beside each colour: the value the scope takes (RGB565), and the readability warnings
  of the theme editor page (white text on colours 3 and 4, black text on 5 to 7, the traces on
  black, the two channels too alike in lightness). They are warnings only. "Back to it" undoes every
  change since the theme was loaded.
- **Right: the preview.** Four real scope screens (the scope screen, the Decode list beside the plot
  and at full width, the colour test), drawn pixel for pixel in the colours the scope shows after
  its rounding to RGB565.
- **Preview on scope** puts the theme into the chosen own slot in the scope's memory and makes the
  scope show it; from then on every colour change goes out at once (a change made while one is on
  its way goes out with the next), and the name when its field is left. The slot's file is not
  touched. **Stop preview** puts the slot back as it was and the theme that was on show before. A
  slot that was empty keeps the previewed colours in the scope's memory until it restarts.
- **Save to scope** writes the name and the colours into the chosen own slot and saves it as
  `THEMEn.TXT` on the scope's drive, then reads the slot back: "Saved ... the scope read it back
  the same", or "Not confirmed" with what differs. Saving over another theme asks first. The
  scope's own Theme row (System list, Decode list) then has it, also after power-off.
- **Open theme file / Save as**: the theme editor's JSON (`tools/theme_editor.html`, `themes/*.json`),
  which is also the scope's own file format: a file saved here reads right as `THEMEn.TXT` on the
  scope's drive. It holds the name as the editor keeps it (15 printable ASCII characters, all the
  scope shows), is UTF-8 without `\u` escapes (scope builds before 2026-12-12 read `\u00e9` as the
  letters `u00e9`; later ones as one `?`, or the character when it is printable ASCII), and stays within the
  511 bytes the scope reads of a theme file: an author too long for that is cut, and Save as says
  so. A name with characters the link does not carry (only letters, digits, `. + -` and single
  blanks go) is fine in a file; Save to scope says what to change.

### Device (the button at the bottom of the left rail)

A dialog with what the app knows about the scope (model, stock firmware, whether the patch is
active, its build number and date, safe mode), and the things that concern the connection:

- **Disconnect / Connect.** See "Connecting" below.
- **Restart scope.** Asks first, then restarts the scope; the app connects again by itself.
- **Command log.** Every command the app sent and what came back, with the time it took. "Hide
  the polling of traces and status" leaves out the steady stream of the live view. "Open log
  file" opens the file the same lines are written to (`desktop/logs`).
- **A line to type a command.** Only commands on the app's fixed list are sent, in the spelling
  of that list. Anything else is refused, shows in the log in red, and never reaches the scope.
  Commands that change what the scope is doing ask first; the two that restart it are left to
  their buttons.
- **Measure link speed.** Times the link by asking questions only (no setting is touched) and
  shows it with the times of the last setting, capture and screen picture of this run.
- **Update firmware.** Opens the dialog below.

The lower part of the dialog has four pages, chosen with the switch above it: **Command log**
(the log and the typed line above; the page it opens on), **Scope menus**, **SCPI bridge** and
**Backup**.

**Scope menus** shows every list menu of the scope as the scope itself shows it: Trigger, the
channel, Horizontal, Measure, the measurement items, the multimeter lists, Save, References,
System, About, Decode and the meter's list - each row with its label and its value, a row that does
not apply now drawn dim, as on the scope. Rows that belong to the one above them (a sensor's
settings under Sensor) are indented. "Read menus" asks the scope once for each of the twelve lists
(`:DECode? R <list>`) and nothing else; the page shows when it read them and does not ask again by
itself. The channel list and the items are those of the channel selected on the scope. Above the
rows is what the connected build says it has (see "What the app asks the scope" below). It needs
patch build 29350435 or later; for an older one the page says so and stays empty.

**SCPI bridge** switches the local bridge on and off and chooses its port; see "SCPI bridge" below.

**Files** copies files from the scope's own drive to this PC without switching the scope to a USB
drive (System > USB = MSC, where it takes no commands): saved waveforms (`wave1.csv` to `wave4.csv`),
screenshots (`image1.bmp` to `image4.bmp`, `HDS2XX.bmp`), the logs (`DMM.TXT`, `DECODE.TXT`) and the
settings files (`METER.TXT`, `THEME1.TXT` to `THEME8.TXT`). Tick the groups you want and press
"Fetch files…": it asks for a folder (it starts in `Documents\OpenHDS files`), reads each file that
is on the scope twice over USB (`:MEMory? D`, in pieces of 32 KB), checks that both reads are the
same, and writes it under its own name into a new folder `scope_<date>_<time>` there. The scope
cannot list its drive, so the page asks for these names; one the scope has no file for is listed as
"Not on the scope" and is no error. A waveform takes about a second. Cancel stops after the file on
its way; files already written stay. A file that changed between the two reads (the scope was
writing it) is not written. Only reading: nothing on the scope changes, in any mode. It needs
OpenHDS build 29977833 or later, and does not start in safe mode, on OWON's own firmware, while the
scope logs to a file (every file then reads as not there), or while the app is busy (the same list as
for the Backup page). The command-line tool `tools/usb_file.py` does the same for any file name.

**Backup** copies the scope's internal flash to this PC: OWON's bootloader and program, the settings
and the scope's factory calibration, the 512 KB that a debug probe would read (docs/RECOVERY.md). Take
one before you install a firmware. "Back up the scope's flash…" asks for a folder (it starts in
`Documents\OpenHDS backups`), then reads the whole flash twice over USB (`:MEMory? F`, in pieces of
32 KB, about 5 seconds on the real scope), checks that both reads are the same and not blank, and
writes a new folder `usb_<date>_<time>` there with `flash.bin`, `flash.bin.sha256` and `README.txt`:
the same three files, in the same form, as the command-line tool `tools/usb_backup.py`, so you need
no Python for it. A bar shows the reading; Cancel stops it. Nothing is written when you cancel, when
the two reads differ, when the flash reads blank or when the link goes down, and nothing is left
behind by a write that fails. Only reading: nothing on the scope changes, in any mode, running or
stopped. The page says plainly, before and after: **it holds OWON's code and your scope's
calibration and serial number: keep it on your PC, do not share it and do not attach it to an
issue. Writing it back needs a debug probe (docs/RECOVERY.md part 5).**

It needs OpenHDS build 29354375 or later, and a build that says so: from build 29359584 on the
scope names it (`flash`) in what it says it has (see below); for a build that does not say what it
has, the build number tells. Builds 29354375 to 29359583 can read their flash but do not say so; the
app believes what the scope says and asks you to update first (`tools/usb_backup.py` works on them).
It does not start in safe mode (the scope does not read its flash out there: switch it off and on),
on OWON's own firmware, or while the app is busy with something that takes many commands - the same
list as for the SCPI bridge below: the capture loop, a firmware update, a Bode sweep, the link-speed
measurement, a screen picture, a sensor setting or a theme on its way, a change of mode. While it
reads, the live view pauses, the bridge answers `ERR busy` and an update waits. The command log
shows each of its 32 reads, and a row of its own when it starts, when it is written (with the folder
and the SHA-256), and when it fails, is cancelled or does not start (with why).

### What the app asks the scope at connect

When it connects, the app asks who is there (`*IDN?`, `:MODel?`) and which firmware runs
(`:DECode?`, whose report carries the patch's build number). A patch build from 29350435 on is then
asked once more, `:DECode? C`, and answers with a line of what it has: its model, its modes (in the
order of the scope's Mode row; from build 29355032 with Modbus after IR), the FFT windows, the
`:DECode?` letters it answers, and the names of its features (`plog` the packet log, `themes` the own
themes, `sensors`, `scope` the meter's line on the scope screen, `meter` the multimeter in one line,
`rows` the menus above, and more). From then on the app asks for a feature by that name - the
packet log tab, the Themes page, the multimeter's combined reply and the Sensors panel all do -
instead of comparing build numbers: a later build that leaves something out is believed, and names
the app does not know are ignored. An older build is not asked (it would answer with its report);
for it, as before, the build number tells: each feature from the build that brought it.

### SCPI bridge

For pyvisa, LabVIEW and your own scripts: with the bridge on, a program on this PC sends SCPI
lines to the app, and the app sends them to the scope through the same gate as everything else it
sends. It is off unless you switch it on (Device dialog, SCPI bridge page, or `--bridge [PORT]` at
the start), it listens on 127.0.0.1 only - no other computer can reach it, and it cannot be told to
listen anywhere else - at port 5025 unless you choose another, and it serves one program at a
time (a second one is told `ERR busy: ...` and let go). The status line says while it is on.

A line ends with LF (CR LF is taken too) and holds one command, spelled as in the app's typed line
(`:CH1:SCALe 200mV`, `:TRIGger:SWEep?`, `:DECode? M`). What comes back:

- for a question, its reply and LF; a `:DECode?` report is several lines and ends with the line
  `# end`; a binary reply (a screen frame, `:MEMory?`, `:SNAP?`) comes as an IEEE 488.2 block,
  `#<digits><length><bytes>` and LF;
- for a setting, nothing (the app reads it back, as always, but does not pass that on);
- for a line that is not sent, one line `ERR <what>: <why>`: `refused` (not on the list, or on the
  do-not-send list), `busy` (see below), `not sent` (no scope, or the link would not send it: a
  channel that is off, a timebase the model does not have, a firmware without the command), or
  `failed` (it was sent, but no proper answer came).

```python
import pyvisa
rm = pyvisa.ResourceManager("@py")                     # pyvisa-py, the pure-Python backend
scope = rm.open_resource("TCPIP0::127.0.0.1::5025::SOCKET")
scope.read_termination = "\n"
scope.write_termination = "\n"
print(scope.query("*IDN?"))                            # OWON,HDS2202S,...
scope.write(":CH1:SCALe 200mV")                        # a setting: nothing comes back
print(scope.query(":CH1:SCALe?"))                      # 2e-01
scope.write(":DECode? C")                              # several lines: read up to `# end`
lines = []
while not lines or lines[-1] != "# end":
    lines.append(scope.read())
head = scope.query_binary_values(":DATa:WAVe:SCReen:HEAD?", datatype="B", header_fmt="ieee",
                                 container=bytes)      # a binary reply: an IEEE block
```

**What it refuses, whatever the spelling, case or abbreviation:** everything the app's typed line
refuses (anything not on the app's list of commands, in any other spelling than the list's), the
whole do-not-send list (the firmware download, DMM calibration, self-calibration, Auto
Calibration, the security and serial-number nodes, the factory test commands, `:DECode KEY 9`,
anything with `#` and more than one command on a line), and everything the app would only send
after asking you: `*RST`, Autoset, a change of mode, **a waveform (`:FUNCtion SINe` and the like:
it switches the generator's output on)**, the output on, the Mode, Auto and System keys, deleting
an own theme, Restart and Update. Such a line gets `ERR refused: <why>` and is shown in the command
log as `(bridge)`; it never reaches the scope. The generator's other settings, the output off and
all questions on the list go through. The flash read (`:MEMory? F`) and the file read (`:MEMory? D`)
are not on that list: only the Device dialog's Backup and Files pages send them.

**It waits for the app.** The link sends one command at a time, the app's and the bridge's in
turn. While the app is in the middle of something that takes more than one command - the capture
loop, a Bode sweep, a firmware update, the link-speed measurement, a screen picture, a sensor
setting or a theme on its way to the scope - each line gets `ERR busy: <what>` and nothing is
sent; try again when it has ended. The bridge itself never asks the user anything.

### Firmware update

Installs a firmware package (`Scope.upp`) on the scope without touching its keys: choose the file,
see which build the scope runs and which one is in the package, tick the confirmation, Install.
The app then checks the package, asks the scope to become a USB drive, copies the package onto it
and reads it back to prove the copy, waits for the scope to restart and install it, connects again
and compares the build number. The dialog shows each step, and at the end either "Installed" with
the build number read back from the scope, or "Not confirmed" with what happened and what to try.

**This is the one thing in the app that cannot be undone.** Read the warning in the dialog. The
app refuses to start an update while a capture loop, a hunt or a flash backup is running, without
the tick, with a package that is damaged or made for another model or stock version (the model name
and the version in the package's header are compared with what the scope says it is), and on a
scope whose firmware has no update command. It takes about a minute: the scope restarts 45 seconds
after it is asked, whatever the copy takes. Leave the cable in and the scope on.

Installing works on Windows and Linux (the app finds the scope's new drive and reads the copy back past the
system's file cache). On another system the dialog says so and Install stays off. With `--sim`
the whole dialog can be tried on any system: the "drive" is then a temporary folder.

## Connecting

The app connects when it starts, and when a scope appears later it connects by itself: it looks at
USB every two seconds, and gives a scope that has just shown up two seconds before it asks it
anything.

**Disconnect** (in the Device dialog) lets go of the USB link so that another program, such as
this project's command-line tools, can use the scope. After a Disconnect the app stays away until
you press **Connect**; it does not take the link back on its own. The card in the middle of the
window says which of the two it is doing: "No scope connected - looking" or "Disconnected". If the
capture loop is running, Disconnect stops it first, so that the scope gets its settings back.

A device that answers but is not a model of the family the app knows gets nothing more sent to
it, and the app does not ask it again until you press "Look again now".

## Supported models

OWON's current firmware for the HDS200 / HDS300 handhelds is one and the same program on every
model; it decides at run time, from the model name in the scope's factory data, what the hardware
has. This project's patched firmware is that program too, so it runs on each of them (with one
update package per model), and the app talks to all of them:

| Board | Models (name on the case, internal name) | Timebases | Generator | Stock firmware |
|---|---|---|---|---|
| 200 MHz `_LS` | HDS2202S (HDS2202S_LS), HDS3202S (HDS2202SE_LS), HDS2202 (HDS2202_LS) | 1 ns .. 1000 s | all but the HDS2202 | V2.x |
| 100 MHz `_LS` | HDS2102S (HDS2102S_LS; also sold as the Hanmatek HO102S), HDS310S (HDS2102SE_LS), HDS2102 (HDS2102_LS) | 2 ns .. 1000 s | all but the HDS2102 | V4.x |
| older `_1` | HDS242S, HDS242, HDS272S, HDS272, HDS307S, Hanmatek HO52 (HDS242S_1, HDS242_1, HDS272S_1, HDS272_1, HDS272SE_1, HDS252_1) | 5 ns .. 1000 s | the ones with an `S` | V8.x |

- On connecting, the app asks the scope who it is: the second field of `*IDN?` (the name on the
  case) and `:MODel?` (the internal name) must both name the same model of this list. Another
  maker's name on the case counts only where `REBADGED` in `scopelink/models.py` lists it (the
  Hanmatek HO102S answers `HO102S` and `HDS2102S_LS`). Anything else gets nothing more sent to it.
  The model is shown in the Device dialog and in the status line at the bottom of the window.
- What differs between the models is kept in one place (`scopelink/models.py`): which timebases a
  model takes, and whether it has a signal generator. The app never sends a timebase the model does
  not have, nor a generator command to a model without one; the Generator page is greyed there and
  says why. Everything else (volts per division, the generator's limits, the multimeter) is the
  HDS2202S's: nothing measured says otherwise for the others. The write-up of the firmware
  (`analysis/device/dmm_and_generator.md`) has the generator of the `E` models (HDS3202S, HDS310S,
  HDS307S) going further for sine and square, and their multimeter with one more capacitance
  range; the app keeps to the HDS2202S's limits, and none of this has been tried.
- A firmware package is for one model and one major version: its header names the model, and the
  scope's bootloader takes only a package with its own internal model name and the major version it
  runs (V2, V4 or V8 above; anything else it refuses, and erases nothing). The Update dialog reads
  the package's header (never its file name) and refuses a mismatch with the reason before it asks
  the scope for anything. It also wants the whole version to be the one the scope runs.
- The app has been tried with the HDS2202S, and a user has reported it working with an HDS242S
  ([report](https://github.com/FromAtotheZ/OpenHDS/issues/2)). The other models have been tried in the simulator only (`--sim-model`), with the
  limits measured in the project's emulator of the firmware.

## What it cannot do

- **It does not watch the line all the time.** The scope fills its memory (8 ms at the usual
  setting), stops, and the PC fetches it; then the next one. Only a few percent of what happens on
  the line is seen, and the app shows that percentage. A fault that happens once will most likely
  be missed; a fault that keeps happening will be caught sooner or later.
- A full 512-slot DMX frame fits one recording only in the 32 ms window, at 1 sample per bit: good
  for a clean, crystal-timed source, and not to be trusted on a bus with interference (see Window
  length). There is still no successful read of the live bus from a recording really taken at that
  rate; the live-bus figures come from recordings thinned to it.
- An RDM reply that is long and late, or a chain of replies, does not fit the 8 ms window. The RDM
  tab then says "reply not in window" or "reply cut off"; it does not guess.
- The device list is passive: a device that never answers while a recording is being taken is not
  on it.
- DMX512 and RDM are read at 250000 baud only. The seven other protocols have been tried on
  computed signals alone - for I2C, SPI, CAN, WS2812 and NEC the ones the firmware's own tests
  use, on which the app and the scope's decoder list the same events - and never on a real bus:
  take them as untried until you have seen them work. For them there are no timing or voltage limits, no statistics, and no decoder for
  recordings under 2.5 samples per bit. SPI is mode 0 with no chip select; CAN is classic CAN, not
  CAN FD; an infrared code is NEC only.
- The limits come from published summaries of the DMX and RDM standards, not from the standards
  themselves.
- The trigger is the scope's edge trigger. The hunt does not make the scope trigger on a packet;
  it picks from what the edge trigger happened to catch.
- The scope's own screen is a still picture every 2.6 seconds at best, not a live mirror.
- With a firmware from before patch build 28899978 the multimeter page cannot tell an overload
  from a reading of exactly zero, and cannot read whether the range is automatic or manual: the
  stock replies do not say (see Multimeter).
- The multimeter page does not see every reading of the meter chip: the chip has about 7 a second,
  and the page as many as it gets answers. The scope's own numbers, shown beside the page's, do.
- The Bode page measures what the two channels see: CH1 must be on Gen Out. It needs the patched
  firmware (`:MEMory?`), a sine already chosen, and oscilloscope mode; corners and the notch are
  interpolated between points, and margins assume the phase starts between −180° and +180°.
- The generator's rise time is shown but cannot be set from the app, and a square has no duty cycle
  on this scope.
- A firmware update cannot be taken back from the app.
- Most of this has been run on the simulated scope only. See "Tried and not tried" below.

## What the app changes on your scope

Nothing, unless you press something (or switch the SCPI bridge on and a program sends a setting
through it). Connecting, the live view, looking through recordings, opening sessions, the Remote
picture, the Device dialog with its Scope menus, Backup and Files pages and "Measure link speed" only
read from the scope.

What changes it, each only after a click:

- **A setting control** on the Oscilloscope page changes that setting.
- **A window length** sets the timebase, and the memory depth to 8 k if it was 4 k. While the
  capture loop runs, the loop makes room for it between two recordings: it lets the scope run
  freely for that moment (sweep as it was before the loop; Auto if that was Single), sends the
  setting, and goes on. A stopped scope keeps its timebase; the app then says so and does not try
  again.
- **Start recording** (the Recorder tab) starts the capture loop, with what that holds (next
  point). Stop recording stops the loop.
- **The capture loop** needs the scope in single-shot mode. While it runs it sets the sweep to
  Single and the memory read-out to both channels; the window says so for as long as it lasts.
  When you stop the loop, the sweep mode, the run state and the memory read-out are put back as
  they were. If the USB link is lost in the middle, the app cannot put them back; it then says
  what was left changed and does not try again by itself. The Single button leaves the scope
  stopped in Single sweep, as the same button on the scope would.
- **A key on the Remote page** does what that key does on the scope. Mode and Auto ask first. Hold the mouse button on
  CH, Hori or Trigger for half a second to hold that key: its list opens (builds from 30214084 on).
- **A mode switch** on the Multimeter or Generator page, after the question. Leaving a page or
  closing the app does not switch back: the scope stays in the mode you put it in.
- **A control of the Multimeter page** (function, input, range, HOLD, REL) changes that setting of
  the meter. Reset, the zero tick box, the log and opening a log file change nothing on the scope.
- **Start the sweep on the Bode page**, after its question: the generator's output, frequency and
  amplitude, the timebase, V/div, a channel that was off, the trigger and the memory read-out, for
  as long as the sweep runs; all of it is put back at the end, the output first (see Bode plot).
  The holds of the Multimeter page's "Hold in the app" send nothing.
- **A value, the load, the output or a waveform on the Generator page.** A waveform choice also
  sends the output off again when it was off before. **A bus test signal** replaces the waveform
  until "Normal waveform".
- **Use on scope, Preview on scope, Stop preview, Save to scope, Delete** on the Themes page: the
  theme the scope shows, an own theme slot in its memory, and (Save, Delete) its file on the
  scope's drive. Delete asks first, and so does Save over another theme. Editing, the preview on
  the PC, theme files and Read again change nothing on the scope.
- **A typed command** that sets something, and **Restart scope**, after the question where there
  is one.
- **A setting a program sends through the SCPI bridge**, once you have switched the bridge on: as
  a typed command would, but never one of those that ask first (see SCPI bridge). Read menus on the
  Device dialog's Scope menus page only asks.
- **The firmware update**, after the tick and Install.

## Tried and not tried

Tried on the simulated scope: everything above, including the firmware update against a simulated
scope and a temporary folder as its drive (and its failures: no drive, a copy that reads back
wrong, a package the bootloader rejects, a scope that does not come back). The decoding and the
measurements were also checked against recordings of a real RDM bus (not published) and recordings
of the scope's own DMX test signal.

The other protocols (UART, Modbus RTU, LIN, I2C, SPI, CAN, WS2812, NEC) were run on the simulated
scope with computed signals only (`--sim uart` and so on: a good recording and one with a fault for
each), and against the firmware's decoder built for the PC on the same signals (not Modbus, which
the firmware does not decode). The same holds for the checks the app adds (the DMX frame checks,
autobaud's harmonic check, UART sync, the formats past the scope's, CAN error and overload frames,
the WS2812 band): computed signals only. No real UART, Modbus device, LIN, I2C, SPI, CAN, LED strip
or remote control was ever connected.

For the longer windows the simulator plays, at 1 ms/div and slower: two made-up 32 ms recordings
(a 512-slot frame; a 150-slot universe with RDM between its frames), the scope's own DMX test
signal really sampled at 500 kSa/s and 250 kSa/s, and, where they are present, real bus recordings
thinned 2:1 or 4:1, which then fill the middle of the window with a flat line either side. The recorder was
run for minutes, not hours.

The Spectrum tab has run on the simulated scope and on computed signals only (tones of known
amplitude and frequency, known harmonics, known noise): never on a signal a real scope recorded.

The Themes page has run on the simulated scope only: its commands and the reply of `:DECode? T`
are read from the firmware source (fw/decode_ui.c), not from a scope.

The Bode page has run on the simulated scope only, with circuits of known response between its
generator and CH2 (an RC low-pass, a twin-T notch, a three-pole loop gain): the measured corners,
notch and margins are within a few percent of the known values there. It has never driven a real
circuit, and how fast the real scope settles after a new frequency or timebase is not measured.

The Multimeter and the Generator page have run on the simulated scope only. For the multimeter
that matters more than elsewhere: what the real meter sends while it changes range or function, and
the texts of some of its replies are taken from the analysis of the firmware, not from a scope.
Of the combined reply (`:DECode? M`) three answers of the real scope are known, asked by hand on
build 28899978: DC volts with open inputs (twice, 2 s apart), resistance with open leads, and scope
mode. The app reads those as the tests show. Every other word of that line (the other functions and
units, HOLD, REL, a manual range, the charge, the scope's log, its stock meter screen) is read from
the firmware source, and the app's own use of the question - how long the scope takes to answer it
in multimeter mode, the controls with their read-back from it - has run on the simulator only,
which takes the question to cost what every other one costs there.

The Files page's read was tried on one real HDS2202S through the app's link (wave files of 90 KB in
about a second each, byte for byte what `tools/usb_file.py` fetched); the page itself has run on the
simulated scope only, whose files are made up.

The flash backup of the Backup page has run on the simulated scope only, whose flash is a made-up
pattern; the command-line tool it follows, `tools/usb_backup.py`, read a real scope's flash with the
same commands in 4.3 s, and its copy matched byte for byte.

What a build says it has (`:DECode? C`), the Scope menus page (`:DECode? R`) and the SCPI bridge
have run on the simulated scope only. The two replies are read from the firmware source
(fw/decode_ui.c caps_report, rows_report), not from a scope; the simulator's lists follow its own
trigger, channel, horizontal, decoder and meter settings and are made up for the other seven. The
bridge was tested through a real socket on 127.0.0.1, with every forbidden form sent and seen
refused; never with pyvisa or LabVIEW themselves.

Tried on a real scope so far: only the read-only link (identity, settings queries, the live
picture), by the first check tool, `check_real.py`.

Not yet tried on a real scope: this app as a whole. In particular the capture loop (how fast it
runs, whether the settings come back exactly as they were), changing settings from the app, the
window length (that the scope gives 500 kSa/s at 1 ms/div and 250 kSa/s at 2 ms/div with 8 k is
taken from the earlier recordings; that it accepts a new timebase in the moment the loop lets it
run freely has only been seen on the simulator), a recording of hours, where
exactly the trigger lies in a recording, the screen picture and the keys, Restart, and the
firmware update from the app (it follows, step by step, this project's command-line tool
`tools/usb_update.py`, which is the way updates have been installed so far; the app's own run of
those steps has not been tried on a scope).

`tools\realcheck.py` is there to close the first part of that gap. It runs the app's own link
classes on the scope without a window:

    .venv\Scripts\python tools\realcheck.py OUTDIR              asks only: identity, every setting, 5 s of
                                                                live view, one screen picture
    .venv\Scripts\python tools\realcheck.py OUTDIR --loop 10    then runs the capture loop for at most 10
                                                                captures or 20 s and compares every setting
                                                                with what it was before
    .venv\Scripts\python tools\realcheck.py OUTDIR --meter-read asks only: the mode, and if the scope is a
                                                                multimeter already, function, range and
                                                                readings for 5 s

It writes `report.txt` and pictures to OUTDIR and ends with `PASS`, or with each setting that
differs. Add `--sim` to see what it does on the simulated scope first. `--meter-read` sends no
setting and never changes the mode: put the scope into multimeter mode with its own Mode key
first; in any other mode it says so and stops. It also writes every reply of the meter to
`meter_replies.txt`. On a scope with the combined reply it asks that one question, as the page
does, and reports the replies per second, how many of them were a new reading, and the last line
as it came; on any other firmware it asks the stock questions and says why.

## Threads and garbage collection

The app talks to the scope on worker threads (the USB link, the SCPI bridge, the autosave writer, an update's copy
job). Python's cyclic garbage collector would run on whichever thread happened to allocate at the wrong moment, and
when the garbage held a Qt object (a closed page's widgets, a controller with its timers) Qt freed it on that thread:
"QBasicTimer::stop: Failed. Possibly trying to stop from a different thread", then sometimes a crash. That was the
rare segmentation fault of the test suite (2026-12-06, on Windows once and on the CI's Linux). Since then the app
switches the automatic collection off and collects on the GUI thread from a timer (`scopeapp/gcguard.py`: the young
generation every 200 ms, the older ones as Python's thresholds ask); the tests do the same
(`tests/test_gc_main_thread.py` shows the mechanism and the fix).

## Tests and pictures

    set SCOPEAPP_FORBID_REAL=1
    .venv\Scripts\python -m unittest discover -s tests
    .venv\Scripts\python tools\shoot.py

The first runs all tests, on the simulated scope only. The second starts the app without a
window, drives it through its states and saves a picture of each in `desktop/shots` (it takes a
few minutes: the simulated scope keeps the real one's pace, and the update is run twice).
`tools\shoot.py --only new` takes only the pictures named `New-...`: the window length, the DMX
slot table, the RDM lists, the recorder, and the session report as a browser shows it (that last
one needs Edge or Chrome on the PC, and is left out without). `tools\shoot.py --only panels` takes
the pictures of the Multimeter and the Generator page (`Meter-...`, `Gen-...`; about two minutes).

On the CI (and with `QT_QPA_PLATFORM=offscreen`) the log shows "This plugin does not support raise()" between the
dots: Qt without a screen cannot bring a window to the front. It is not a failure; a failure ends the run with
`FAILED (...)` or `Fatal Python error`.

A test that checks that nothing more is asked after something stops (a page left, the meter switched off) must not
count the simulated scope's packets from the stop: a question can already be on its way then (its reply is dropped),
and on a slow PC it arrives after the stop. Call `app_helpers.answered(client, prefix)` first: it waits until every
question asked so far (with that path prefix, such as `:DMM`) has its reply. (The CI's Linux runner showed this on
2026-12-06; two passes of the event loop per `pump` step and a simulated link that takes each packet a few
milliseconds late show it on any PC.)

## Running without Python

The app can be built into a program that needs no Python on the PC it runs on (the build
itself needs Python 3.12 and PyInstaller), for the system it is built on. On Windows, from the `desktop` folder:

    python -m venv ..\..\exe_build\venv
    ..\..\exe_build\venv\Scripts\python -m pip install -r requirements.txt pyinstaller
    ..\..\exe_build\venv\Scripts\python tools\build_exe.py

Everything goes into a folder `exe_build` beside the repository (`--out DIR` names another), nothing
into the repository. The program is the folder `exe_build\dist\OpenHDS-Desktop`, about 110 MB:
`OpenHDS-Desktop.exe` and `_internal`. The two belong together; copy or zip the whole folder. It
takes the same options as `python -m scopeapp`:

    OpenHDS-Desktop.exe --sim         the simulated scope
    OpenHDS-Desktop.exe               the scope on USB

- **No console window.** What the app would print, and any error that stops it, is written to
  `logs\OpenHDS-Desktop-start.log` beside the exe. An error at start-up also shows a message box
  that names the file.
- **Its folders** `logs`, `sessions` and `meterlogs` are beside the exe (run from source they are in
  `desktop`). If the exe sits where it may not write, they are in `%LOCALAPPDATA%\OpenHDS-Desktop`.
  Building again keeps the three folders of the program in `exe_build\dist`.
- **Checking a build.** `OpenHDS-Desktop.exe --selfcheck` opens no window and no USB device. It
  writes to the start log which bundled files it finds (the simulator's recordings, the icon, the Qt
  plugins, the libusb DLL) and ends with exit code 0 when none is missing.
- **Shortcuts.** `python tools\build_exe.py --shortcut` puts a shortcut named "OpenHDS Desktop
  (standalone)" to the built exe on your Desktop and into the Start menu. `--to DIR` writes it into
  DIR instead, `--shortcut-name NAME` gives it another name, and `--shortcut-args=--sim` makes it
  start the simulated scope. The shortcut points at the exe where it is: make it again after moving
  the folder.
- **Smaller by default.** The build leaves out the parts of Qt the app does not use (translations,
  the software OpenGL renderer, network, some picture formats). `--full` keeps them, should a
  later version of the app need one.
- **The icon** is `scopeapp\icon.ico`, drawn by `tools\make_icon.py` (needs Pillow; only to be run
  again when the drawing changes).

The Windows driver for the scope is not part of the program: the scope needs the WinUSB driver
exactly as it does when the app runs from source (see "What you need").

**On Linux:**

    python3 -m venv ../../exe_build/venv
    ../../exe_build/venv/bin/python -m pip install -r requirements.txt pyinstaller
    ../../exe_build/venv/bin/python tools/build_exe.py --tar

This gives `exe_build/OpenHDS-Desktop-linux-x86_64.tar.gz` (70 to 85 MB), which the script unpacks again and checks.
Whoever gets it unpacks it anywhere, runs `./install.sh` in it once (the USB rule and the menu entry) and starts
`./OpenHDS-Desktop`. It runs on systems whose C library is as new as the building PC's or newer, so build it on the
oldest one it is for; the project's CI does on Ubuntu 22.04. If the folder may not be written to, the program keeps its
`logs`, `sessions` and `meterlogs` in `~/.local/share/OpenHDS-Desktop`.
