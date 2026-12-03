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
| **Mode** | DMX, UART, LIN, I2C, SPI, CAN, WS2812, IR; then Meas, Math, FFT, Mask, Pulse | The protocol, or one of the analysis modes |
| **Source** | CH1, CH2, CH1-CH2 | What to decode. CH1-CH2 is for RS-485 with Data+ on CH1 and Data- on CH2, both DC coupled |
| **Baud** | Auto, 9600 to 1,000,000 | Auto measures the bit time from the capture |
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

A hunt sees only a small part of the bus: each round takes a capture of a few milliseconds and then about
0.2 s to decode. It finds things that repeat. It cannot promise to catch something that happens once.

## The protocols

| Mode | Wiring | What is decoded |
|---|---|---|
| **DMX** | One wire, or CH1-CH2 on the RS-485 pair | Break and mark-after-break with their lengths, start code, slots. RDM messages on the same line are recognised and taken apart; the checksum is checked |
| **UART** | One wire, or CH1-CH2 | Bytes in the chosen format, framing and parity errors, breaks |
| **LIN** | One wire | Break, then the bytes of the frame |
| **I2C** | SCL on CH1, SDA on CH2 | Start, repeated start, stop; each byte with ACK or NACK |
| **SPI** | Clock on CH1, MOSI on CH2 | Bytes in mode 0 (data taken on the rising clock edge). A pause in the clock starts a new frame; there is no chip-select input |
| **CAN** | The bus as one logic signal (CAN RX, or one wire against ground) | Identifier (11 or 29 bit), remote flag, length, data, and whether the CRC is right, the frame was acknowledged, and the bit stuffing held |
| **WS2812** | The data line | The colour bytes in the order they are sent (green, red, blue), a reset gap between frames |
| **IR** | The output of an infrared receiver | NEC remote codes: address, command and their check bytes; repeat codes |

**How well each is tested.** DMX with RDM and UART were used on real signals during development. The other six
are tested with computed signals in the host tests (`fw/test`, the files `synth_*`); treat them as untried on
real hardware until you have seen them work.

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

## From the PC

Everything above can be driven over USB: `:DECode RUN`, `:DECode HUNT`, `:DECode STOP`, `:DECode CH1|CH2|DIFF`,
and `:DECode?` for the result as text, one line per packet. `tools/decode_remote.py` wraps these. The desktop
app goes further: it pulls whole captures to the PC, decodes them there, and checks timing and voltages
against the DMX and RDM limits. See [TOOLS.md](TOOLS.md).

The app has its own decoders for the same eight protocols, written in Python. For I2C, SPI, CAN, WS2812 and
NEC infrared its tests compare them with the scope's C decoders on the same signals, error cases included.
In a few edge cases the app reads a capture differently from the scope on purpose: the NACK that ends an I2C
read is not an error, a UART packet also ends after a pause of two character times, and a CAN frame or SPI
byte cut off by the end of the record is called "cut off", not an error. UART and LIN in the app have only
been tested on generated signals. [desktop/README.md](../desktop/README.md) lists what each one shows.
