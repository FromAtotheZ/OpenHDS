# USB commands and replies

OpenHDS adds its own commands to the ones OWON's firmware takes over USB. This page is the reference for them: every
form, what it does, what comes back, and from which build on it is there. It is what the desktop app
([desktop/scopelink/](../desktop/scopelink/)) and the tools in [tools/](../tools/) use; with it you can write a client
of your own.

For this the patch took over four of OWON's commands that only set and are not safe to send: `:SECurity` is now
`:DECode`, `:VIDEO` is `:SNAP`, `:VOLFULL` is `:MEMory`, and `:SERial` does nothing any more. Everything else is
OWON's own command set: see [OWON's own commands](#owons-own-commands) at the end, and read the rules there before you
send any of them.

**Build numbers.** `:DECode?` reports the scope's build as `build=<N>`, and a release is named after its build
(`build-29300615`). "Since 29184522" means build 29184522 and every later one, so every release with that number or
a higher one. "Every release" means the first public release (build 29028380) had it already.

## Talking to the scope

- The scope takes commands while the System list's **USB** row is **HID** (as a drive, MSC, it takes none). It is
  the USB device `5345:1234`: commands go out on the bulk endpoint 0x01, replies come in on 0x81, in packets of
  64 bytes. Only one program can hold the link.
- **One command per packet**, or end each command with a line feed (`\n`). A command is 3 to 35 characters of
  plain ASCII (0x20 to 0x7A) and starts with `:`.
- **One at a time.** Send a command, read its reply (or wait at least 10 ms after a set), then send the next. The
  scope keeps up to ten commands waiting and drops the next one when that is full.
- **Never send `#`**, anywhere in a packet. OWON's firmware takes it as the start of a factory download. OpenHDS
  turns that off (in safe mode too), OWON's own firmware does not.
- A query ends in `?`. Some of ours carry a text behind one blank: `:DECode? M`. The scope looks at the first letter
  of that text only, in either case.
- A set is the command, one blank and its argument: `:DECode PROTO UART`. The words are case-insensitive. The
  firmware decides on the first letter of most words and on the first three of some (said with each), so send the
  forms on this page exactly: another word that starts with the same letter does something too.

`tools/scope_usb.py` is a small Python client for this (pyusb and libusb-package); the app's `scopelink` package adds
an allow-list of every command and form it may send.

## The replies

A command gets one of three kinds of answer:

| Kind | Commands | What comes back |
|---|---|---|
| None | every set | nothing |
| Text | `:DECode?` and its forms with a text | lines of text, the last one `# end` |
| Framed | `:MEMory?`, `:SNAP?` | a 32-bit length, little-endian, then that many bytes |

### Text replies

```
reply       = { line } "# end" LF
line        = header-line | data-line
header-line = "# " [ kind " " ] word { " " word } LF
word        = key "=" value  |  plain-word
data-line   = text that does not start with "#", LF
```

- A **header line** starts with `# `. Most name what they hold with a first word (`dmm`, `log`, `sensor`, `themes`,
  `own`); the first line of the `:DECode?` report starts with its words straight away (`# proto=DMX status=ok ...`).
  Then come `key=value` words with one blank between them. A value holds no blank, with one exception: `name=` in a
  `# own` line, which is always the last word and runs to the end of the line. `-` as a value means "none".
- A few header lines are sentences: `# cut at packet <k> of <n>`, and in safe mode
  `# safe mode: patch off until power-off build=<N>`.
- **Data lines** are the packets of a decode, the entries of the packet log and the lines of an analysis mode. A data
  line that starts with `+` continues the line before it: take out the line break and the `+`.
- **The last line is `# end`.** Read until it comes; nothing follows it. A text reply is under 4,400 characters.

**What a client must do:**

- **Ignore every `key=value` word it does not know**, and every header line it does not know. New builds add words
  (`glitch=` came with 29349437, `hvwarn=` with 29344263, `model=` with 29169920); a client that stops at an unknown word breaks with the next
  build.
- Find words by their key, not by their place in the line or by their number.
- Take a missing word as "this build does not have it", not as an error.
- Read the reply at once. The firmware waits about 90 ms for the PC to take each packet; when one is not taken, the
  rest of that reply is dropped.

### Framed replies

Four bytes of length (little-endian), then the data. `:MEMory?` sends the length as a packet of its own; read it,
then read that many bytes. A length of 0 means "nothing to send now" (see each command). A PC that leaves a packet
untaken for 100 ms, or takes more than 2 s for the whole transfer, gets no more of it.

## `:DECode`: the decoder, the meter's sensors, themes, keys, updates

### Sets

| Command | What it does | Since |
|---|---|---|
| `:DECode RUN` | Decodes the stopped capture on the screen. Only in scope mode, with the capture stopped and no hunt running | every release |
| `:DECode HUNT` | Starts a hunt: capture, decode, check, again, until a packet matches the filter (scope mode) | every release |
| `:DECode STOP` | Stops a hunt. With none running it takes the result text off the screen | every release |
| `:DECode CH1`, `CH2`, `DIFF` | What to decode: a channel, or CH1 minus CH2 (RS-485: Data+ on CH1, Data- on CH2, both DC coupled). The same as `:MEMory CH1` / `CH2` / `DIFF` | every release |
| `:DECode PROTO <mode>` | The mode: `DMX`, `UART`, `LIN`, `I2C`, `SPI`, `CAN`, `WS2812`, `IR`, `Modbus` (since 29355032), `Meas`, `Math`, `FFT`, `Mask`, `Pulse`. The first three letters count | every release |
| `:DECode BAUD <rate>`, `BAUD AUTO` | 9600, 19200, 38400, 57600, 115200, 125000, 250000, 500000 or 1000000; any other value is Auto (the bit time measured from the capture) | every release |
| `:DECode FORMAT <f>` | `8N1`, `8N2`, `8E1`, `8O1`, `7E1`, `7O1`; with `I` behind it (`8N1I`) for a line that idles low | every release |
| `:DECode FILTER <name>` | What a hunt stops on: `Any`, `RDM`, `Resp`, `NACK`, `Error`, `PID`, `UID`, `DMX`, `Disc` (the first three letters count) | every release |
| `:DECode OPT <n>` | The option of an analysis mode, one digit: Math 0 = CH1 - CH2, 1 = CH1 + CH2, 2 = average, 3 = envelope; FFT 0 = Hann, 1 = rectangle, 2 = Blackman (since 29347535); Mask: the tolerance, 0 to 3 = 2, 4, 8, 16 codes; Pulse 0 to 3 = any, short, long, runt. Taken modulo the mode's number of options; nothing outside an analysis mode | every release |
| `:DECode LEARN` | Mask: takes the stopped capture as the good example; Pulse: takes its limits from it | every release |
| `:DECode LOG ON`, `LOG OFF` | Log to file. With it on, a hunt does not stop at a match: it goes on and appends what it decodes to `DECODE.TXT` on the scope's drive, until `STOP` (a line per packet: `t=<s since power-on> `, since 29372294 with Strips `trig=<time> `, then the packet's text). In multimeter mode the same switch is the meter's Log to file (`DMM.TXT`) | every release |
| `:DECode LOG CLEAR` | Empties the packet log (the list on the scope, and `:DECode? L`) | every release |
| `:DECode GEN DMX`, `RDM`, `INV`, `OFF` | The signal generator plays a DMX frame (180 slots, slot k holds k), an RDM discovery request (DISC_UNIQUE_BRANCH) every 8.192 ms, the DMX frame upside down (to test the polarity handling), or its own waveform again. A model without a generator ignores it | every release |
| `:DECode GEN CLEAR`, `GEN L <code> <count>`, `GEN PLAY <ns>` | A waveform from the PC in the generator's table (8,192 samples), for testing a decoder with a known signal: `CLEAR` starts at the table's first sample; each `L` adds `count` (1 to 9999) samples of the level `code` (0 = the generator's low level, 16383 its high one, values between in proportion: three-level signals are possible); `PLAY` fills the rest of the table with the last level and plays it at one sample per `ns` nanoseconds (40 to 1,000,000). The output switch, amplitude and offset stay as set (`:CHANnel ON` switches the output on). The scope keeps only a few commands queued: send the next `L` only after the reply to a short query (`:MODe?`), or some are lost. `tools/gen_protocol_test.py` uses it. A model without a generator ignores it | 29362076 |
| `:DECode X 0`, `X 1` | Screen memory: 0 = Full, 1 = Strips. Kept with the settings. Changes nothing while Menus = Stock. (Other numbers after `X` are development instruments: do not send them) | every release |
| `:DECode GRId <0..3>` | The plot's grid: 0 Normal, 1 Dim, 2 Off, 3 Bright. Kept with the settings. Needs the letters `GRI` | every release |
| `:DECode COLour <n> <hhhh>` | A palette test: screen colour n = 3 to 15 shows the RGB565 value `hhhh` (exactly four hex digits); n = 16 is the grid's. Not kept: a theme writes its colours again on the next main-loop pass, and the firmware reloads its palette at the start and on the Auto key. Needs `COL` | every release |
| `:DECode THEme <0..15>` | The theme: 0 Stock, 1 Matrix, 2 Synthwave, 3 Vaporwave, 4 Game Boy, 5 Amber, 6 Ice, 7 High contrast, 8 to 15 the own slots 1 to 8. Kept with the settings. Needs `THE` | 0..4 every release; 5..15 since 29184522 |
| `:DECode THEme PUT <s> <e> <hhhh...>` | Own slot s (1 to 8): its colours from palette entry e (3 to 15) on, one to four RGB565 values of four hex digits with no blank between them, all within e..15. An empty slot starts as Stock, named "Own s". Only the first letter of `PUT` is read (of `NAME`, `SAVE` and `DEL` too); the 35 characters of a command leave room for three colours | 29184522 |
| `:DECode THEme NAME <s> <text>` | The slot's name: the rest of the line, 15 characters kept; a character outside ASCII becomes `?` | 29184522 |
| `:DECode THEme SAVE <s>` | Writes the slot to `THEMEs.TXT` on the scope's drive, a main-loop pass later and only while USB = HID | 29184522 |
| `:DECode THEme DEL <s>` | Empties slot s and writes an empty `THEMEs.TXT`. Cannot be undone | 29184522 |
| `:DECode KEY <n>` | One press and release of a key: 1 to 4 the soft keys, 5 Mode, 6 CH, 7 Hori, 8 Back, 10 Save, 11 up, 12 down, 13 left, 14 right, 15 Measure, 16 Auto, 17 Trigger, 18 Run/Stop. **9 (System) is refused**: its menu holds the factory reset, and a long press arms an update. One key per main-loop pass; more wait their turn while Strips draw. Needs `KEY` | every release |
| `:DECode SENsor <word> [<value>]` | One setting of the multimeter's sensor, limit alarm or high-voltage warning: the table below. Needs `SEN` | 29186088 |
| `:DECode UPDATE [<s>]` | Arms a firmware update: the scope becomes a USB drive; copy the new `Scope.upp` onto it; s seconds later (default 45, 10 to 240) it restarts and its bootloader installs the file. Works in safe mode too. Needs `UPD` | every release |
| `:DECode REBOOT` | Restarts through the bootloader now, without switching off (no system reset). Ends safe mode. Needs `REB` | every release |

A number out of range, or a wrong form of a word that needs three letters, changes nothing. But most words are told
apart by their first letter only, so a wrong word can do something else: `:DECode CH3` picks CH1, and any word that
starts with `G` (but `GRI`) drives the generator. There is no error reply: query the state to see what was taken.

**`SENsor` words** (one setting per command; words in either case; a number is `[-]digits[.digits]`, up to 9 digits
before the point and 6 after it, 13 characters at most, no exponent):

| Form | What it sets | Since |
|---|---|---|
| `SENsor OFF`, `TC`, `CLAMP`, `SCALE`, `RTD`, `DB`, `LOOP` | The sensor (`LOOP` = 4-20 mA) | 29202363 (`OFF`, `TC`, `CLAMP`: 29186088) |
| `SENsor TYPE K` (`J`, `T`, `E`, `N`) | The thermocouple's type | 29186088 |
| `SENsor CJ <0..50>` | The cold junction in °C, whole degrees | 29186088 |
| `SENsor UNIT C` (`F`, `K`) | The temperature's unit (thermocouple and RTD) | 29186088 |
| `SENsor MVA <0.1..10000>` | The clamp's factor in mV per A, up to three decimals | 29186088 |
| `SENsor PT 100` (`1000`) | The RTD: PT100 or PT1000 | 29202363 |
| `SENsor REF 600` (`50`, `75`, `8`, `4`, `V`) | dB: dBm against that load in Ohm, or dBV | 29202363 |
| `SENsor MA0 <mA>`, `MA100 <mA>` | 4-20 mA: the currents of the range's ends, 0 to 50 mA, up to three decimals | 29202363 |
| `SENsor M <num>`, `B <num>` | Scale: m and b of m × reading + b (also the 4-20 mA range: the app and the keypad set it through these) | 29202363 |
| `SENsor SU <unit>`, `SU -` | Scale's unit, up to four characters (no blank, `#` or `=`); `-` for none | 29202363 |
| `SENsor ALARM OFF` (`ABOVE`, `BELOW`, `OUTSIDE`) | The limit alarm | 29202363 |
| `SENsor HI <num>`, `LO <num>` | The alarm's high and low limit | 29202363 |
| `SENsor SCOPE ON` (`OFF`) | The meter's reading as a line on the scope screen | 29255684 |
| `SENsor HV ON` (`OFF`) | The high-voltage warning | 29344263 |
| `SENsor HVDC <10..1000>`, `HVAC <10..1000>` | Its thresholds in whole volts | 29344263 |

A change is written to `METER.TXT` on the scope's drive on the next main-loop pass (while USB = HID).
[USING.md](USING.md#sensors) says what each sensor does.

### Queries

| Query | Answer | Since |
|---|---|---|
| `:DECode?` | The decoder's report (below). Any text behind `? ` that is not one of the letters gives it too | every release |
| `:DECode? M` | The multimeter in one line | every release |
| `:DECode? L` | The packet log | every release |
| `:DECode? T` | The chosen theme and the eight own slots | 29184522 |
| `:DECode? S` | The sensor, the alarm and the high-voltage warning: settings and state | 29186088 |
| `:DECode? C` | What this build has: features, modes, query letters | 29350435 |
| `:DECode? R <list>` | The rows of a list menu as the scope shows them | 29350435 |

An older build answers a letter it does not know with the report. So a client can send `:DECode? C` to any build: a
reply that starts with `# caps` says what the build has; one that starts with `# proto=` comes from a build before
29350435, and then only the build number tells.

**`:DECode?`**, the report. The first line:

```
# proto=DMX status=ok spb=4.00 events=362 lost=0 weak=0 list=short packets=2 hunt=off tries=0 logged=0
  rate=1000000 up=253724 src=CH1 pol=norm warn=0 theme=4 model=HDS2202S_LS sf=0/0 sp=0/0 st=1/3/15/290/80
  fp=1/1/0/1/20/15 build=29344263
```

(one line; broken here to fit the page; the figures are an example). The words:

| Word | Meaning |
|---|---|
| `proto` | The mode, as in `PROTO` |
| `status` | `none` (no decode yet), `ok`, `hunting`, `no-levels` (a flat line), `no-baud` (two levels but no bit time: set the baud rate), `no-packet` (the line is alive but no whole packet), `lost` (the result was in memory that has been taken back since: decode again), `no-area` (this decode needs Screen memory = Strips) |
| `spb` | Samples per bit of the last decode |
| `events`, `lost` | Events decoded, and events the list had no room for |
| `weak` | Bytes a decode at 1 or 2 samples per bit is not sure of (marked `?` in the packet lines); not errors |
| `list` | `short` (room for 232 events) or `long` (2,048 with their positions; Strips on) |
| `packets` | How many packet lines follow |
| `hunt`, `tries` | Whether a hunt runs, and its rounds so far |
| `logged` | Packets written to the log file since `LOG ON` |
| `rate` | The sample rate in Sa/s |
| `up` | Milliseconds since the scope started |
| `src` | `CH1`, `CH2` or `CH1-CH2` |
| `pol` | `norm`, or `inv` when the decoder found the line upside down |
| `warn` | Bits: 1 the signal ran off the screen, 2 a channel it read is AC coupled, 4 a channel it needs is off |
| `theme` | The chosen theme, 0 to 15 |
| `model` | The scope's model as its firmware names it (`HDS2202S_LS`, `HDS2202SE_LS` for the HDS3202S ...), since 29169920 |
| `st` | Screen memory: 1 while Strips draw / generation / frames sent / ms of the last frame / display passes |
| `sf`, `sp`, `fp` | Development figures. `sf` and `sp` are always `0/0`; `fp` may change from build to build |
| `glitch` | Pulses under half a bit that the last UART, DMX or LIN decode dropped (255 = that many or more), since 29349437 |
| `build` | The build number |

Then one data line per packet, as the Serial out setting sends it (`DMX n=180 brk=176us mab=12us: 1 2 3 ...`; the
text is meant for people). Since 29349437 a DMX frame's line can also have `len=` (from its break to the end of its
last slot) and `b2b=` (to the next frame's break; `!` under 1196 µs) in µs, with Screen memory = Strips, and `n=513!`
marks more than 512 slots. Since 29372294, with Screen memory = Strips, a packet line starts with `trig=<time> `:
the time from the trigger to the packet's start (its break, else its first byte's start bit) in µs with a sign, the
nanoseconds as three decimals above 1 MSa/s (`trig=-3776us`, `trig=+0.080us`); from the depth, time base and
horizontal offset at the decode (DECODING.md, "Time from the trigger"); not in roll mode or under 1 kSa/s. A reader
that wants the old text takes the first word off when it starts with `trig=`. The packet lines of one report are at most 4,000 characters; where that runs out comes
`# cut at packet <k> of <n>` (packet k is not whole, the ones after it are missing; the scope's own views have them
all). In an analysis mode, its result lines follow. Then `# end`.

**`:DECode? M`**, the multimeter:

```
# dmm fn=DCV range=2V auto=1 hold=0 rel=0 val=1.2340 unit=V ol=0 seq=17 scr=new n=12 min=1.233900
  avg=1.234012 max=1.234100 su=V q=- log=off rows=0
# end
```

| Word | Meaning |
|---|---|
| `fn` | The function: `DCV`, `DCmV`, `ACV`, `ACmV`, `DCA`, `DCmA`, `DCuA`, `ACA`, `ACmA`, `ACuA`, `OHM`, `CAP`, `DIODE`, `CONT` |
| `range` | The range as the screen shows it (`200mV` ... `1000V`, `200ohm` ... `100Mohm`, `20nF` ... `20mF`); `-` where there is none |
| `auto`, `hold`, `rel` | 1 = auto range, hold, relative on |
| `val`, `unit` | The reading as the screen shows it, and its unit with the prefix (`V`, `mV`, `A`, `mA`, `uA`, `ohm`, `kohm`, `Mohm`, `nF`, `uF`, `mF`); `OL` = overload |
| `ol` | 1 = overload |
| `seq` | Counts the meter chip's readings: the same number again is the same reading again |
| `scr` | `new` (OpenHDS's meter screen) or `stock` (OWON's) |
| `n`, `min`, `avg`, `max`, `su` | The statistics: readings counted, and min / average / max in the unit `su` (V, A, ohm, nF, or the sensor's) |
| `q` | The charge counted in DC current (`12.345mAh`), `-` when none is counted |
| `log`, `rows` | Log to file `off`, `on` or `err` (a file error), and the rows written since it was switched on |

Outside multimeter mode the line is `# dmm off mode=<0 scope, 1 generator>`.

**`:DECode? L`**, the packet log: `# log packets=<n> bad=<n> kept=<n> sent=<n>` (logged since the log was cleared,
of them bad, held in the scope, lines that follow), then one line per packet, oldest first:
`<number> <seconds.milliseconds> <result> <packet>`. The result is `ok`, `framing:<n>`, `checksum`, `cut` or
`unsure:<n>`; the packet is the text of the list's row (`DMX 512 slots, start 00`). When the log holds more than fits
in 4,000 characters, the newest that fit are sent. Then `# end`.

**`:DECode? T`**, the themes: `# themes cur=<0..15>`, then for each own slot `# own <s> used=0`, or
`# own <s> used=1 c=<13 values> name=<name>` (the colours of palette entries 3 to 15 as four hex digits each,
separated by commas; the name last, it may hold blanks), then `# end`.

**`:DECode? S`**, the sensor:

```
# sensor kind=tc type=K cj=25 tunit=C mva=10.000 rtd=100 ref=600 ma0=4.000 ma100=20.000 m=1 b=0 sunit=- alarm=off
  hi=0 lo=0 scope=off hv=on hvdc=60 hvac=30 fits=1 val=125.3 vunit=C trip=0 hvwarn=0 file=ok
# end
```

The settings carry the names of `METER.TXT` ([USING.md](USING.md#sensors)) but three: `kind` is the file's `sensor`,
`type` its `tc`, `tunit` its `unit`; an empty unit is `-`. Then the state: `fits` 1 when the meter is in the function the sensor needs;
`val` what the screen shows (`OL`, or `-` with no reading) and `vunit` its unit; `trip` the limit alarm now (0 none,
1 above the high limit, 2 below the low one); `hvwarn` 1 while the high-voltage warning is on; `file` is `none`,
`ok`, `bad` (a value in the file was not allowed) or `pending` (a change not yet written). `trip` came with 29202363,
`scope` with 29255684, `hv`, `hvdc`, `hvac` and `hvwarn` with 29344263.

**`:DECode? C`**, what the build has (one line; broken here to fit the page):

```
# caps build=29355032 model=HDS2202S_LS modes=DMX,UART,LIN,I2C,SPI,CAN,WS2812,IR,Modbus,Meas,Math,FFT,Mask,Pulse
  fft=Hann,Rect,Blackman queries=C,L,M,R,S,T has=strips,lane,plog,themes,sensors,scope,meter,hv,keypad,guard,
  glitch,dmxtimes,lowrate,rows
# end
```

`modes` are the Mode row's choices in the order of `PROTO`, `fft` the FFT's windows in the order of `OPT`, `queries`
the letters `:DECode?` answers. `has` names what the build can do; ask for a name, not for a build number:

| Name | What it is |
|---|---|
| `strips` | Screen memory = Strips (`:DECode X 1`) |
| `lane` | The Lane view |
| `plog` | The packet log (`:DECode? L`) |
| `themes` | 16 themes, 8 of them own slots (`THEme`, `:DECode? T`) |
| `sensors` | The meter's sensors, limit alarm and `METER.TXT` (`SENsor`, `:DECode? S`) |
| `scope` | The meter's line on the scope screen (`SENsor SCOPE`) |
| `meter` | The multimeter in one line (`:DECode? M`) |
| `hv` | The high-voltage warning |
| `keypad` | The number keypad and letter keyboard on the scope |
| `guard` | Malformed commands are refused instead of switching the scope off |
| `glitch` | `glitch=` in the report |
| `dmxtimes` | `len=`, `b2b=` and the refresh rate of DMX frames |
| `lowrate` | DMX at 1 and 2 samples a bit |
| `rows` | `:DECode? R` |
| `flash` | `:MEMory? F`, the flash backup (since 29359584; `:MEMory? F` itself came with 29354375) |

New builds add names; ignore the ones you do not know.

**`:DECode? R <list>`**, a list menu's rows. `<list>` is one of `TRIGGER`, `CH`, `HORIZONTAL`, `MEASURE`, `ITEMS`,
`MULTIMETER`, `SAVE`, `REFERENCES`, `SYSTEM`, `ABOUT`, `DECODE`, `METER` (the first three letters count; `CH`
two). The reply:

```
# rows list=TRIGGER n=7 title=TRIGGER
0|Level|1.20V
1|Set level to 50 %|>
2|Source|CH1
...
6|Force trigger|>|grey
# end
```

A line per row: its number, its label and its value as the scope shows them, separated by `|`, and `|grey` behind a
row that does not apply now (the scope draws it dim). A switch reads `on` or `off`, the degree ring `deg`, and `>`
marks a row that opens something or does something. `CH` and `ITEMS` are the lists of the selected channel and say
which in `ch=1` or `ch=2`: the other channel's would need the selection switched. `METER` is the multimeter mode's
list, `MULTIMETER` the one behind the Measure list in scope mode. The title comes last: it may hold blanks. Without a
list, or with one not offered (the Service list is not), the reply is `# lists <the names>` and `# end`. Reading the
rows changes nothing on the scope.

## `:MEMory`: the sample memory

| Command | What it does | Since |
|---|---|---|
| `:MEMory CH1`, `CH2`, `DIFF` | Which channel `:MEMory?` sends; also the decoder's source (as `:DECode CH1` ...). Ends `BOTH` | every release |
| `:MEMory BOTH` | `:MEMory?` sends both channels, until `:MEMory CH1`, `CH2` or `DIFF`. The decoder's source stays | every release |
| `:MEMory?` | Framed: n, then n signed 8-bit samples of the chosen channel (n = 4,000 or 8,000, the memory depth); after `BOTH`, 2n, then n pairs CH1, CH2. USB only | every release |
| `:MEMory? W <start> <count>` | Experimental. Framed: 2 × count, then count pairs CH1, CH2 straight from the capture memory, from sample `start` on (counted from the record's first sample, -32768 to 32767, negative = before it), count = 1 to 32768. Not limited to the record. Anything else behind `W` gets the length 0 | every release |
| `:MEMory? F <start> <count>` | Framed: count, then count bytes of the scope's internal flash (the chip's 512 KB at 0x08000000: OWON's bootloader, the program, the settings, the factory calibration) from byte `start` on, decimal; count = 1 to 32768, all within the 512 KB, else the length 0. Read only. In any mode, running or not; not in safe mode. `tools/usb_backup.py` reads the whole flash with it | 29354375 |

The length is 0, and no samples follow, while the scope runs or hunts, and outside scope mode: stop the capture
first (`:RUNNing STOP`, or Run/Stop). The whole transfer may take up to 2 s (`W`: up to 4 s for a long window).
(`F` reads the flash, not the capture: it answers in every mode.)

## `:SNAP?`: the screen

`:SNAP?` answers framed: the length 153,600, then the screen as 320 × 240 pixels, row by row from the top left, each
pixel 16 bits RGB565, little-endian. In scope mode it is the picture the FPGA composes (traces and the menu layer),
read back in about 5.5 s; in multimeter mode it is the menu layer itself in the theme's colours, about 0.6 s (since
29296276; before, multimeter pictures could come back with blocks out of place). USB only. Works in safe mode too.

## `:SERial`

Does nothing, as a set and as a query. In OWON's firmware it rewrote the scope's model string and wrote the flash.

## Safe mode

With Back held at power-on, OpenHDS stays off until the next power-off. Over USB:

- `:DECode?` (with or without a text) answers `# safe mode: patch off until power-off build=<N>` and `# end`.
- `:DECode UPDATE [<s>]` and `:DECode REBOOT` work, so a scope in safe mode can still take a new build. Every other
  `:DECode` set does nothing.
- `:MEMory?` answers with the length 0. `:SNAP?` works.

## Malformed commands

In OWON's firmware, a query sent to a command that only sets (or a set to one that only answers, or anything sent to
a branch like `:CH1` on its own) makes the scope switch off. Since build 29344263 OpenHDS refuses such a command
instead, also in safe mode: nothing happens and nothing comes back. Older builds and OWON's own firmware still switch
off: send only the forms on this page and in OWON's command list.

## OWON's own commands

OWON's command set (the channels, the time base, the trigger, measurements, the generator, the multimeter's `:DMM`,
the screen's waveform data) is described from the firmware in
[analysis/device/scpi.md](../analysis/device/scpi.md). The desktop app's allow-list,
[desktop/scopelink/table.py](../desktop/scopelink/table.py), holds every one of them that the app sends, with the
exact forms that were checked against the scope.

**Some of OWON's commands can damage the scope.** OWON's firmware has factory commands that erase the calibration,
rewrite the chip's protection settings (which can lock or mass-erase the chip, bootloader included) or start factory
procedures. Never send `:SECurity`, `:DOWNload`, `:DMMCAL`, `:Selfcorrec`, `:AUTocalibration`, `:CRC` or `:ADCTest`,
nor anything else on the do-not-send list, nor a `#`. They are named here only so that you know to keep away from
them. The list and the reasons: [CONTINUING.md, "Rules that keep a scope alive"](CONTINUING.md#rules-that-keep-a-scope-alive).
