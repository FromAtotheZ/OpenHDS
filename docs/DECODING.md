# Decoding on the scope

The patch reads bytes and packets out of what the scope has captured and shows them on its own screen. This
page says how that works, what each protocol needs, and where the limits are.

## How a decode works

1. **The scope captures as usual.** You set V/div, time base and trigger so that the signal is on the screen.
2. **The capture is stopped.** A decode always works on a stopped capture, because only then can the whole
   sample memory be read: 4,000 or 8,000 samples per channel, depending on the memory depth.
3. **The patch reads the sample memory** and runs the decoder over it, one sample at a time.
4. **The result is shown**: one line at the bottom edge of the plot, and everything else in a list that you
   open when you want it. Nothing is drawn across the waveform.

So what can be decoded is what fits in one capture. At 1 MSa/s and 8K depth that is 8 ms of signal: one RDM
exchange, or the start of a DMX frame. A slower time base holds more time with fewer samples per bit.

**Levels.** The decoder finds the two signal levels by itself from the capture. If the trace is a flat line it
says "no levels".

**Auto baud.** With Baud = Auto the decoder takes the shortest pulse in the capture as one bit. A capture
whose shortest pulse is two or three bits long fools that: an all-zero DMX universe is one. So when no byte
comes out right at the measured rate, it also tries twice and three times that rate (for DMX: 250 kbaud),
each in both polarities, and keeps the one that decodes best. (Since build 29347535.)

**Samples per bit.** The decoders want at least 3 samples per bit. For DMX there are two extra decoders that
work from 2 samples per bit (500 kSa/s) and from 1 (250 kSa/s). They mark every byte they are not sure of with
a `?`. They need Screen memory set to Strips (see the [README](../README.md#screen-memory-full-or-strips)).

## Where it is

Press **Save**, then the top row **Decode menu**. The four soft keys are:

| Key | What it does |
|---|---|
| **Run** | Decodes the capture that is on the screen. If the scope is running, it takes one capture first |
| **Details** | Opens the result as a list at the side; press it again, or Back, to close it. In the Lane view the key is **Next** and goes to the next packet |
| **Learn** | For the Mask and Pulse modes: takes the capture on the screen as the good example |
| **Settings** | Opens the list below |

## The settings

| Row | Choices | Meaning |
|---|---|---|
| **Mode** | DMX, UART, LIN, I2C, SPI, CAN, WS2812, IR, Modbus; then Meas, Math, FFT, Mask, Pulse | The protocol, or one of the analysis modes |
| **Source** | CH1, CH2, CH1-CH2 | What to decode. CH1-CH2 is for RS-485 with Data+ on CH1 and Data- on CH2, both DC coupled |
| **Baud** | Auto, 9600 to 1,000,000 | Auto measures the bit time from the capture (more below) |
| **Format** | 8N1, 8N2, 8E1, 8O1, 7E1, 7O1, each also inverted | Data bits, parity, stop bits. "inv" is for a signal that idles low |
| **Stop on** | Any, RDM, Resp, NACK, Error, PID, UID, DMX, Disc | What a hunt waits for (below) |
| **View** | Auto, Hex, RDM, DMX, Lane | How the result is shown |
| **Result text** | Bottom, Top, Off | Where the result's text goes |
| **Log to file** | on / off | Writes what is decoded to a file on the scope's drive |
| **Serial out** | on / off | Sends each packet's line out as text |
| **Packet log** | | The last packets that went by, as a list |

The rows Menu style, Theme and Menus are the same as in the System list.

## The result on the screen

These pictures are from a real scope. Its generator plays a DMX test frame into CH1.

| The result: one line | Details: a DMX frame | Details: another packet |
|---|---|---|
| ![One line at the bottom edge of the plot](img/decode_line.png) | ![The DMX frame's values as a list](img/decode_details_dmx.png) | ![A packet's bytes in hex](img/decode_details_hex.png) |

**The line** stays at the bottom edge of the plot (or the top, with Result text = Top) and says what was
found: which packet of how many, its kind, its size, and for DMX the break and mark-after-break times.

**The Details list** opens with soft key 2. It leaves the left half of the plot visible.

| In the list | What it does |
|---|---|
| Up, Down | Scroll through the rows |
| Left, Right | The packet before, the packet after |
| Back, or soft key 2 again | Close the list |

What the rows hold depends on what was decoded:

- **A packet**: its bytes in hex, five to a row. The row's name is the number of its first byte. `!` after a
  byte is a framing error, `?` a byte the decoder is not sure of.
- **A DMX frame**: four values to a row in decimal. The row's name is the slot number of its first value;
  value 0 is the start code.
- **An RDM message**: one row per field: start, sub, len, to, from, tn, port, msgs, subdev, the command,
  PID, pdl, data, sum. Short fields show their bytes beside the name.
- **The Hex view**: every event of the capture, five to a row. `BK` is a break, `MB` the mark after it.
- **An analysis mode** (Meas, Math, FFT, Mask, Pulse): its further lines, at the full width.

A result of more than 250 rows is listed in parts; the title says which ("p2/3"), and Left and Right go
through the parts before they go to the next packet.

## The views

The View row decides how the result is read:

- **Auto**: each packet as what it is (a DMX frame, an RDM message, or plain bytes).
- **Hex**: every event of the capture, with breaks and errors marked.
- **DMX**, **RDM**: read every packet as that kind.
- **Lane**: the bytes drawn as boxes right under the waveform, each under the bits it came from. Needs Screen
  memory = Strips, because it has to remember where every byte was.

## The hunt

A hunt repeats this until it finds what **Stop on** asks for: arm a single capture, wait for the trigger,
decode, check. Then it stops with that capture on the screen.

| Stop on | Stops at |
|---|---|
| Any | the first capture with a packet in it |
| DMX | a DMX frame |
| RDM | any RDM message |
| Resp | an RDM reply |
| NACK | an RDM reply that refuses the request |
| Disc | an RDM discovery message |
| PID | an RDM message with a chosen parameter id |
| UID | an RDM message to or from a chosen device |
| Error | a framing error, a wrong checksum, or broken timing |

A hunt arms single captures: the trigger's sweep is Single while it runs. When it finds what it waits for, it
stops with that capture on the screen and the sweep left on Single; Run/Stop goes on from there. A hunt you stop
yourself (Stop, `:DECode STOP`, or a new Mode) sets the sweep back to what it was before the hunt (since build
29359584; before, it stayed on Single).

A hunt sees only a small part of the bus: each round takes a capture of a few milliseconds and then about
0.2 s to decode. It finds things that repeat. It cannot promise to catch something that happens once.

## The protocols

| Mode | Wiring | What is decoded |
|---|---|---|
| **DMX** | One wire, or CH1-CH2 on the RS-485 pair | Break and mark-after-break with their lengths, start code, slots. RDM messages on the same line are recognised and taken apart; the checksum is checked |
| **UART** | One wire, or CH1-CH2 | Bytes in the chosen format, framing and parity errors, breaks |
| **LIN** | One wire | Break, then the bytes of the frame |
| **I2C** | SCL on CH1, SDA on CH2 | Start, repeated start, stop; each byte with ACK or NACK. Each line has a noise band around its threshold (1/16 of its own swing), so ringing on a clock edge is not read as a second edge |
| **SPI** | Clock on CH1, MOSI on CH2 | Bytes in mode 0 (data taken on the rising clock edge). A pause in the clock starts a new frame; there is no chip-select input. The same noise band on each line as I2C |
| **CAN** | The bus as one logic signal (CAN RX, or one wire against ground), or CANH on CH1 and CANL on CH2 with Source CH1-CH2 | Identifier (11 or 29 bit), remote flag, length, data, and whether the CRC is right, the frame was acknowledged, and the bit stuffing held. Each bit is read at 75 % of its time, as CAN controllers do, so slow edges on a long bus are not misread. On CAN RX dominant is the low level, on CANH - CANL the high one: when no frame reads right, the decoder tries the other polarity and keeps it if frames then do (`pol=inv`; since build 29354666) |
| **WS2812** | The data line | The colour bytes in the order they are sent (green, red, blue); a low of 50 µs or more ends a frame. A high time between 0.55 and 0.65 µs could be a 0 or a 1: its byte gets a `?` |
| **IR** | The output of an infrared receiver | NEC remote codes: address, command and their check bytes; repeat codes |
| **Modbus** | One wire, or CH1-CH2 on the RS-485 pair | Modbus RTU: the bytes in the Format row's format (the standard's is 8E1; set Format and Baud), a frame after each silence of 3.5 characters. Each frame's address, its function by name (Read Holding Registers ...) or an exception reply with its code, and whether its CRC is right; a wrong CRC is an error for the hunt. A frame the capture does not hold from its start says `cut`. The Hex view shows a frame's start as `BK`. Since build 29355032 |

**How well each is tested.** DMX with RDM and UART were used on real signals during development. Every protocol is
tested with computed signals in the host tests (`fw/test`, the files `synth_*`). Since build 29362076 the scope's own
generator can play any one-wire signal from the PC (`:DECode GEN L`, [SCPI.md](SCPI.md)), and `tools/gen_protocol_test.py`
runs DMX (at 1 and 4 samples a bit, upside down, the refresh rate), RDM, UART (fixed and automatic baud, glitches, a
weaker transmitter on a three-level line), LIN, CAN (also as CANH-CANL), Modbus RTU, WS2812, NEC infrared and the FFT
and Meas modes through a real scope: all of them passed on an HDS2202S. I2C and SPI need two wires and have been
tried on computed signals only.

![A Modbus request decoded: "1/1 Modbus 1 Read Holding Registers CRC OK" at the bottom edge of the plot](img/decode_modbus.png)

*(From the emulator, fed a Modbus RTU request at 9600 baud 8E1: the plot's traces are not drawn there.)*

**The first bytes of a UART or DMX capture.** A capture can start in the middle of a character, and then the
decoder cannot know where the characters start. Until it has seen the line idle for one whole character, or
the end of a break, every byte it reads gets a `?`. A capture that starts in a gap has no `?` bytes. (Since
build 29347535.) The `?` marks, here and for WS2812, are kept only with Screen memory = Strips; the short
result list of Screen memory = Full has no room for them.

**A sender a little fast.** At 4 samples a bit or more, the decoder reads each bit from three samples around its
middle. A sender whose clock runs about 1 % fast can start its next byte on the last of the three samples that
decided the stop bit. Before build 29350435 that byte was lost, and the bytes after it could be misframed. Now it is
read.

**A noisy sample near the threshold.** The decoder's slicer has a band around the threshold (1/16 of the swing),
so that noise near it is not read as an edge. Since build 29353879 a change of level needs enough samples on the
other side of the threshold, one of them past the band; before, every one of them had to be past the band, and a
single sample inside it put the change off. On an RS-485 bus a weaker transmitter's low level can lie only a little
below the threshold, and one noisy sample in its start bit made the decoder start late and misread the byte.

**DMX frame times.** With Screen memory = Strips the decoder knows where each event lies in the capture, and a
DMX frame also gets its times (since build 29349437):

- **The refresh rate**, on the result line: `1/4 DMX  180 slots  brk 176 mab 12  122.0Hz`. It comes from the
  time between this frame's break and the break of the next frame with the same start code, so it needs that
  next break in the capture: at 1 MSa/s a capture holds 8 ms, which is less than one frame of 512 slots (about
  23 ms); a slower time base holds more. A `!` behind it means the breaks were less than 1196 µs apart, the
  shortest DMX512 (E1.11) allows.
- **Over USB** the frame's line has `len=` (from its break to the end of its last slot, when the capture shows
  that the frame ended) and `b2b=` (break to break), both in µs: `DMX n=180 brk=176us mab=12us len=8152us
  b2b=8192us: ...`.
- **More than 512 slots** is marked with a `!` behind the count (`513 slots!`, `n=513!`): DMX512 has 512 at most.

Like the break and mark times, these are in µs at 250 kbit/s, counted in bit times.

**Glitches.** A glitch is a pulse shorter than half a bit: the slicer in front of the decoder drops those shorter
than a quarter bit, and the decoder drops a start that is no start bit at its middle. Neither becomes a byte, but
the decode counts them (UART, DMX and LIN; since build 29349437): the result line ends with `3 glitches`, the Hex
view's header says the same, and `:DECode?` has `glitch=3`. A glitch count on a quiet line points at
interference or a missing termination.

**Time from the trigger** (since build 29372294). With Screen memory = Strips, each packet's line over USB and in
`DECODE.TXT` starts with the time from the trigger to the packet's start (its break, else its first byte's start
bit): `trig=-3776us DMX n=9 ...`, `trig=+0.080us UART n=1: 00`. In µs, with the nanoseconds as three decimals
above 1 MSa/s; a packet before the trigger has a minus. On the scope, the Details list's title has the same time
behind the packet's number (`PACKET 1/10 -3776us`, since build 29377627; left out where the title has no room). The scope does not say where its trigger is in the record:
the time comes from a rule measured on an HDS2202S (analysis/NOTES.md, "Trigger position in the true record") and
the settings at the decode - memory depth, time base and horizontal offset. Pan or zoom a stopped capture after
its decode and the times stay the decode's; decode a capture after panning it and they are off by the pan. Not
there in roll mode, under 1 kSa/s, or with Screen memory = Full (that list has no positions). Checked on the scope
with its generator (`tools/trig_time_test.py`): a byte whose start bit fired the trigger reads `trig=+0.000us`
(one case -0.080 µs, one sample) at 4K and 8K, 250 kSa/s to 12.5 MSa/s, offsets -2 to +3 divisions. Other models
than the HDS2202S were not measured.

![Details of a DMX frame on the scope: the title "PACKET 2/3 -320us", the frame began 320 µs before the trigger](img/decode_details_trig.png)

## The analysis modes

These modes measure the captured signal instead of decoding it. The first line of the result is on the screen;
Details shows the rest. Math and FFT draw their result as the reference trace R4.

| Mode | Option | What it shows |
|---|---|---|
| **Meas** | | Frequency, period, duty cycle and pulse width; rise and fall time, overshoot and preshoot; the other channel's frequency, duty cycle and its delay against this one (when that channel is on); after several runs, the lowest and highest frequency and rise time seen |
| **Math** | 1-2, 1+2, Avg, Env | CH1 minus CH2 or CH1 plus CH2 (in CH1's V/div, around CH1's zero), the average of the captures, or their envelope |
| **FFT** | Hann, Rect, Blackman | The spectrum from 0 Hz to half the sample rate, 10 dB a division, 0 dB at the top; the strongest peak, the distortion (THD) and the five strongest peaks |
| **Mask** | Tol 2, 4, 8, 16 | Each capture against the good example taken with Learn, with that tolerance in ADC codes; the captures that passed and failed, and where the last one failed |
| **Pulse** | Any, Short, Long, Runt | Finds pulses unlike the ones Learn saw: too short, too long, or not reaching the full level (a runt) |

**Marks in Meas.** Some values come with a mark that says how far to trust them:

| Mark | Before | Meaning |
|---|---|---|
| `~` | the frequency and the duty cycle | The capture holds fewer than two whole periods, so the value comes from one period or less. Use a slower time base |
| `>` | the overshoot or the preshoot | The signal reached the top (or bottom) of the ADC's range, so the real peak was higher than the captured one. Use a larger V/div |
| `<` | the rise or the fall time | The edge is faster than one sample; the value shown is the sample time, a bound |

**The FFT's numbers.** 0 dB is a sine of 4 divisions amplitude. The FFT has 1024 points; a peak's frequency is
placed between the bins from the three bins at its top, so it is finer than the bin width (the sample rate /
1024). Its level is the energy of its whole peak, so a tone that falls between two bins is not shown lower.

![FFT Details: the peak at 6.177 kHz -1.9 dB, THD 5.5 %, and the five peaks](img/decode_fft_details.png)

*(From the emulator, fed a 6.173 kHz sine of 80 codes with 2 % second and 5 % third harmonic at 250 kSa/s.)*

- **THD** is the second to ninth harmonics against the fundamental, in % and in dB. When it cannot be trusted the
  line says `THD --` and why: (Rect window) the rectangular window's leakage would count as harmonics; (near
  DC) the fundamental is too close to 0 Hz; (no H2 below fs/2) the second harmonic is above half the sample
  rate, so use a faster time base; (clipped) the signal reached the end of the ADC's range; (weak) the peak is
  below -26 dB.
- **The five peaks** in Details are the strongest, each at least two peak widths away from a stronger one, so
  one tone's skirt is not counted twice.
- **The window**: Hann for most signals; Rect for a signal that repeats exactly within the capture, or a single
  event; Blackman for a weak tone beside a strong one (its peaks are wider, but its skirts are much lower).

THD, the five peaks and Blackman came with build 29347535, as did the Meas marks `~` and `>`.

## What the status means

`:DECode?` over USB, and the status text on the scope, use these words:

| Status | Meaning |
|---|---|
| ok | A decode ran and found something |
| hunting | A hunt is running |
| no-levels | The trace is a flat line: nothing to decode |
| no-baud | Two levels were found but no bit time: set Baud by hand |
| no-packet | The line is alive, but nothing in the capture is a whole packet |
| lost | The result was kept in memory that has been taken back since: decode again |
| no-area | This decode needs Screen memory = Strips |

## Limits to know

- One capture at a time: at most 8,000 samples per channel, of which the last 32 are not used because the
  scope's memory readout returns junk there.
- A decode of 4,000 samples takes about 0.2 s on the scope.
- The short result list holds 232 events. With Screen memory = Strips there is room for 2,048, each with its
  position in the capture.
- About one read of the sample memory in a hundred is one sample early or late as a whole. It does not change
  what is decoded.
- Upside down: when a UART, DMX, LIN or Modbus decode has errors, the scope also reads the line upside down (a pair
  wired the other way round) and keeps the better reading; `:DECode?` then says `pol=inv`. Since build 29374159 it
  judges only by the bytes after the decoder got in step (after an idle of a whole frame, or a break): a capture
  that begins inside a frame has errors before that either way, and a DMX line read upside down can look clean
  (its idle between frames becomes a long break). Before, such captures could come out `pol=inv` now and then. If
  both readings are equally clean, the one set in Format stays.
- An RS-485 bus can show three levels: the strongest transmitter's high and low, and the released bus in between,
  where nobody drives. The scope's threshold lies between the lowest level and the next one up, so a released bus
  reads as idle. A weaker transmitter whose low level is as high as the released level cannot be told from a
  released bus, and its bytes are not read. The app's decoder reads some of them; check such a bus there.

## From the PC

Everything above can be driven over USB: `:DECode RUN`, `:DECode HUNT`, `:DECode STOP`, `:DECode CH1|CH2|DIFF`,
and `:DECode?` for the result as text, one line per packet. `tools/decode_remote.py` wraps these. The desktop
app goes further: it pulls whole captures to the PC, decodes them there, and checks timing and voltages
against the DMX and RDM limits. See [TOOLS.md](TOOLS.md).

The app has its own decoders for the same nine protocols, written in Python (Modbus RTU there also finds the format by the CRC, and pairs requests with replies).
For I2C, SPI, CAN, WS2812 and NEC infrared its tests compare them with the scope's C decoders on the same
signals, error cases included. In a few edge cases the app reads a capture differently from the scope on
purpose: the NACK that ends an I2C read is not an error, a UART packet also ends after a pause of two
character times, a CAN frame or SPI byte cut off by the end of the record is called "cut off", not an
error, and after a UART stop bit the next start bit is looked for one sample sooner (at 4 samples per bit
the scope misses it when the sender is a little fast).

What the app decodes and flags beyond the scope:

| Where | What the app does |
|---|---|
| **DMX frames** | For each frame: its duration, the time from its break to the next break (BREAK-to-BREAK; less than 1196 µs, the E1.11 minimum, is a timing error) and the refresh rate when the next frame's break is in the capture. More than 512 slots is an error. The values are in the packet's details, on the DMX tab and in the statistics |
| **Modbus RTU** | One wire or the RS-485 pair. A silence of 3.5 characters ends a frame (a fixed 1.75 ms above 19200 Bd), and so does a pause of 1.5 characters behind bytes whose CRC is right (a reply sent too soon); the CRC-16 is checked; the function is named (Read Holding Registers, Write Single Coil, ...) with its start address, quantity and values; requests and replies are paired with the response time; an exception reply is named with its code and counts as a NACK, not as an error. The format (8E1, 8O1, 8N2, 8N1) can be found by the CRC |
| **Autobaud** | The bit time measured from the pulses is also tried at a half and a third (UART, Modbus, LIN), because data with few single bits makes the shortest pulse two or three bits long. When two rates read the capture without an error, the rate is called unsure |
| **UART sync** | Bytes read before the line was idle for a whole character, or before a break, are marked `?`: a capture that starts in the middle of a stream can frame it wrongly. Their framing errors are not counted |
| **More formats** | UART with 5 to 9 data bits, mark and space parity, MSB first; SPI modes 0 to 3, LSB first, words of 4 to 16 bits; I2C 10-bit addresses |
| **CAN** | Bits are read at 75 % of the bit time (settable). Six or more dominant bits in a row followed by the delimiter are reported as an error frame (where it started: inside a frame, after a frame nobody acknowledged, in a frame's end) or, right after a frame, an overload frame |
| **WS2812** | A reset needs 50 µs of low line (the scope takes 20 µs). A high pulse of 0.55 to 0.65 µs, between a 0 and a 1, marks its byte `?`. A frame the capture starts or ends in is called cut off |
| **Packet CSV** | `# key=value` lines before the header say how the capture was read: mode, signal, polarity, sample rate, samples per bit, baud, format, threshold and band, trigger position, app version, capture time. The columns are unchanged |

All of this has been tested on generated signals only, as have UART and LIN.
[desktop/README.md](../desktop/README.md) lists what each one shows.
