# OpenHDS Desktop: a PC app for the OWON HDS2202S

A desktop program for the OWON HDS2202S handheld oscilloscope and the other models of the HDS200 /
HDS300 family (see "Supported models" below), made for looking at DMX512 and RDM
lighting-control signals. It shows the scope's picture on the PC, pulls whole recordings out of the
scope's memory one after another, reads the bytes in them, and checks timing and voltages against
the limits of the DMX and RDM standards. It can also show the scope's own screen, press the scope's
keys, and install a firmware package on it. The scope's two other instruments have a page each: the
multimeter (the reading large, minimum / average / maximum, a trend, a log file) and the signal
generator (waveform, frequency, levels, output).

Everything in it can be tried without a scope: the app comes with a simulated one.

## What you need

- Windows with Python 3.12, and the packages listed in `requirements.txt` (PySide6, pyqtgraph,
  numpy, pyusb, libusb-package). They are installed in `desktop/.venv`.
- To try it: nothing else. Start it with `--sim`.
- To use a real scope: an HDS2202S or another model of the family on USB, set to its PC-connection
  mode, with the WinUSB driver
  (installed once with Zadig). Recordings from the scope's memory, the scope's screen and keys, and
  the firmware update need the patched firmware of this project; with the original firmware the
  live picture and the settings work, the rest says that it is missing.
- Only one program can talk to the scope at a time. Close other tools that use it first, or press
  Disconnect in the app when another tool needs the scope (see "Connecting" below).

## Starting it

From the `desktop` folder:

    .venv\Scripts\python -m scopeapp --sim        the simulated scope
    .venv\Scripts\python -m scopeapp              the scope on USB

Other choices: `--sim offline` (no scope there), `--sim stock` (original firmware), `--sim safe`
(patched firmware in its safe mode), `--sim uart`, `--sim lin`, `--sim i2c`, `--sim spi`,
`--sim can`, `--sim ws2812`, `--sim nec` (a made-up signal of that protocol on the inputs, and the
decoder set to it), `--sim-model NAME` with any of these (the simulated scope is that model of the
family, by its internal name, e.g. `--sim --sim-model HDS2102S_LS`; default `HDS2202S_LS`),
`--session FILE` (open a saved session at the start),
`--compact` (start in the small window), `--keep N` (how many recordings the history holds; 2000
if not given).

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
says it does. The scope of `--sim` reports patch build 29185394, so its multimeter is read with the
combined reply and it has the own colour themes; in multimeter mode it takes 0.2 s to answer a
question, as the real one was measured. Its own themes are kept in memory: a theme saved to it is
there after a simulated restart, not after the app is closed.

To be certain that a run cannot reach a real scope, set the environment variable
`SCOPEAPP_FORBID_REAL=1` first. The app then refuses to open USB at all, with or without `--sim`.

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
  (see [DECODING.md](../docs/DECODING.md)):

  | Mode | Wiring | Settings | What is listed |
  |---|---|---|---|
  | UART | one wire, or A − B on an RS-485 pair | baud (Auto, 9600 to 1,000,000), format (8N1 8N2 8E1 8O1 7E1 7O1), polarity | bytes, as text where they are text; framing and parity errors; a break. A pause of two character times ends a packet |
  | LIN | one wire | baud, polarity | break, identifier with its parity, data, checksum (classic or enhanced) |
  | I2C | clock and data on the two channels, either way round | which channel is the clock | start, repeated start, stop; address, read or write; every byte with ACK or NACK |
  | SPI | clock and MOSI on the two channels | which channel is the clock | the bytes of each frame (mode 0); a pause in the clock starts a new frame; a partial byte |
  | CAN | the bus as one logic signal, or CAN high − CAN low as A − B | bit rate, polarity | identifier (11 or 29 bit), remote request, length, data; CRC, acknowledge, stuff error |
  | WS2812 | the data line | polarity | the colour of every LED; a reset gap starts a new frame |
  | NEC IR | the output of an infrared receiver | polarity | address, command and its check byte; repeat codes |

  Their packets are in the Packets table and as boxes under the waveform like those of DMX, with the
  byte or field that is wrong in red: a framing or parity error, a NACK, a wrong CRC or checksum, a
  stuff error, a partial byte. A baud or bit rate on Auto is measured from the recording and shown
  under the setting. Polarity Auto tries the other way round when the first reading makes no sense.
  A recording too coarse for the protocol is not guessed at: the table says what is missing (UART,
  LIN and CAN need 2.5 samples per bit; WS2812 needs 5 MSa/s, so 100 µs/div or faster; an infrared
  code needs a recording of 68 ms, so 10 ms/div). The hunt, the session log and the exports take
  these packets as they take DMX ones. The DMX tab, the RDM tab and the Statistics are for DMX and
  RDM alone: under another mode they say so and take nothing in, and no limit is judged.
- **Measurements.** For each packet: break and mark-after-break length, gap between slots, bit
  rate, the delay before an RDM reply, and the high and low voltages. With both wires connected
  also the difference A minus B and the common-mode voltage. Values outside the limits are marked.
  The Statistics tab gives minimum, mean and maximum of each over the session, per sender, and a
  click on a minimum or maximum opens the recording it came from.
- **Hunt.** Looks at every recording for something you choose - an RDM NACK, a checksum, framing
  or timing error, a parameter id, a start code, a device, a break shorter than a given length -
  and then pins the recording, beeps, or stops the loop.
- **Session log.** While the log runs, every packet is listed with the time; show only the errors
  if you like, and click one to open its recording.
- **Export.** From the Export button: the waveform of the recording on show as CSV (time, CH1 and
  CH2 in volts), its decoded packets as CSV (with the positions of flagged bytes), the session log,
  the statistics and the RDM transactions as CSV, and a report of the session as one HTML file:
  summary, the limits with pass or fail, the device list, and the worst recordings as small
  pictures. The report has its style and pictures inside it and opens in any browser offline.
- **Sessions.** Save the kept recordings with the log and statistics in one file, and open it
  again later without a scope. The file is a numpy `.npz` archive with a JSON description inside;
  the format is written down at the top of `scopeapp/session.py`.
- **Compact window.** A small window with only the picture, Run / Stop and the four settings used
  most.

### Remote

The scope's own screen as a picture, at twice its size, and the scope's keys as buttons: F1 to F4
under the picture, Mode, CH, Hori, Trigger, Measure, Save, Back, Auto, Run / Stop and the four
arrows beside it. On the keyboard: F1 to F4, Esc for Back, Space for Run / Stop.

- One picture takes about 5.5 seconds, and the link carries nothing else meanwhile: the live plot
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
  asks first and then switches. "Switch to oscilloscope mode" is there, on this page and on the
  Generator page, whenever the scope is not an oscilloscope. The app never changes the mode by
  itself, and it does not switch back when you leave the page.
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
- **Charge counter** in DC current: ampere-hours, signed, added up between readings that follow
  each other within 2 seconds. Over an overload, a HOLD or a longer gap nothing is added and nothing
  is estimated; the page says when and why the counter stands still.
- **Log to a file.** A CSV file in `desktop/meterlogs`: one row per reading, or one row per 1 s,
  10 s or 1 min with count, minimum, maximum and average, plus the charge counter in DC current and
  a flag where readings were no numbers. Start and Stop, with the elapsed time on show. The file is
  put on the disk every 5 seconds, so a crash loses at most that. The log keeps running when you
  look at another page. "Open a log" shows the trend, the numbers and the rows of an earlier file
  again, also of one that was cut off by a crash.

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
  which is also the scope's own file format. A name the scope cannot take (more than 15
  characters, or characters the link does not carry: only letters, digits, `. + -` and single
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

### Firmware update

Installs a firmware package (`Scope.upp`) on the scope without touching its keys: choose the file,
see which build the scope runs and which one is in the package, tick the confirmation, Install.
The app then checks the package, asks the scope to become a USB drive, copies the package onto it
and reads it back to prove the copy, waits for the scope to restart and install it, connects again
and compares the build number. The dialog shows each step, and at the end either "Installed" with
the build number read back from the scope, or "Not confirmed" with what happened and what to try.

**This is the one thing in the app that cannot be undone.** Read the warning in the dialog. The
app refuses to start an update while a capture loop or a hunt is running, without the tick, with a
package that is damaged or made for another model or stock version (the model name and the version
in the package's header are compared with what the scope says it is), and on a scope whose firmware
has no update command. It takes about a minute: the scope restarts 45 seconds after it is asked,
whatever the copy takes. Leave the cable in and the scope on.

Installing needs Windows (it finds the scope by its new drive letter and reads the copy back past
the Windows file cache). On another system the dialog says so and Install stays off. With `--sim`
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
| 100 MHz `_LS` | HDS2102S (HDS2102S_LS), HDS310S (HDS2102SE_LS), HDS2102 (HDS2102_LS) | 2 ns .. 1000 s | all but the HDS2102 | V4.x |
| older `_1` | HDS242S, HDS242, HDS272S, HDS272, HDS307S (HDS242S_1, HDS242_1, HDS272S_1, HDS272_1, HDS272SE_1) | 5 ns .. 1000 s | the ones with an `S` | V8.x |

- On connecting, the app asks the scope who it is: the second field of `*IDN?` (the name on the
  case) and `:MODel?` (the internal name) must both name the same model of this list. Anything
  else gets nothing more sent to it. The model is shown in the Device dialog and in the status line
  at the bottom of the window.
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
- Only the HDS2202S has been tried with the app. The other models have been tried in the simulator
  only (`--sim-model`), with the limits measured in the project's emulator of the firmware.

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
- The scope's own screen is a still picture every 5.5 seconds at best, not a live mirror.
- With a firmware from before patch build 28899978 the multimeter page cannot tell an overload
  from a reading of exactly zero, and cannot read whether the range is automatic or manual: the
  stock replies do not say (see Multimeter).
- The multimeter page does not see every reading of the meter chip: the chip has about 7 a second,
  and the page as many as it gets answers. The scope's own numbers, shown beside the page's, do.
- The generator's rise time is shown but cannot be set from the app, and a square has no duty cycle
  on this scope.
- A firmware update cannot be taken back from the app.
- Most of this has been run on the simulated scope only. See "Tried and not tried" below.

## What the app changes on your scope

Nothing, unless you press something. Connecting, the live view, looking through recordings,
opening sessions, the Remote picture, the Device dialog and "Measure link speed" only read from
the scope.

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
- **A key on the Remote page** does what that key does on the scope. Mode and Auto ask first.
- **A mode switch** on the Multimeter or Generator page, after the question. Leaving a page or
  closing the app does not switch back: the scope stays in the mode you put it in.
- **A control of the Multimeter page** (function, input, range, HOLD, REL) changes that setting of
  the meter. Reset, the zero tick box, the log and opening a log file change nothing on the scope.
- **A value, the load, the output or a waveform on the Generator page.** A waveform choice also
  sends the output off again when it was off before. **A bus test signal** replaces the waveform
  until "Normal waveform".
- **Use on scope, Preview on scope, Stop preview, Save to scope, Delete** on the Themes page: the
  theme the scope shows, an own theme slot in its memory, and (Save, Delete) its file on the
  scope's drive. Delete asks first, and so does Save over another theme. Editing, the preview on
  the PC, theme files and Read again change nothing on the scope.
- **A typed command** that sets something, and **Restart scope**, after the question where there
  is one.
- **The firmware update**, after the tick and Install.

## Tried and not tried

Tried on the simulated scope: everything above, including the firmware update against a simulated
scope and a temporary folder as its drive (and its failures: no drive, a copy that reads back
wrong, a package the bootloader rejects, a scope that does not come back). The decoding and the
measurements were also checked against recordings of a real RDM bus (not published) and recordings
of the scope's own DMX test signal.

The other protocols (UART, LIN, I2C, SPI, CAN, WS2812, NEC) were run on the simulated scope with
computed signals only (`--sim uart` and so on: a good recording and one with a fault for each),
and against the firmware's decoder built for the PC on the same signals. No real UART, LIN, I2C,
SPI, CAN, LED strip or remote control was ever connected.

For the longer windows the simulator plays, at 1 ms/div and slower: two made-up 32 ms recordings
(a 512-slot frame; a 150-slot universe with RDM between its frames), the scope's own DMX test
signal really sampled at 500 kSa/s and 250 kSa/s, and, where they are present, real bus recordings
thinned 2:1 or 4:1, which then fill the middle of the window with a flat line either side. The recorder was
run for minutes, not hours.

The Themes page has run on the simulated scope only: its commands and the reply of `:DECode? T`
are read from the firmware source (fw/decode_ui.c), not from a scope.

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

## Running without Python

The app can be built into a Windows program that needs no Python on the PC it runs on (the build
itself needs Python 3.12 and PyInstaller). From the `desktop` folder:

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
