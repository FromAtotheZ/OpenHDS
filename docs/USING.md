# Using the scope with OpenHDS

What changes on the scope once OpenHDS is installed, and where to find things. The decoder has its own guide:
[DECODING.md](DECODING.md).
Every USB command OpenHDS adds, with its reply, is in [SCPI.md](SCPI.md).

## The list menus

The Trigger, CH, Hori, Measure, Save and System keys open a list at the side of the screen in place of the bar
along the bottom.

- **Up / down** move through the rows. Held down, they keep going. With Screen memory = Strips the screen takes
  about 0.3 s per picture, so a held arrow moves one row per picture (none goes by unseen), and it starts
  repeating 0.6 s after its first step is on the screen.
- **Left / right** change the row's value. A row that ends in `>` opens a second list with **right**.
- **Back** closes the list (in a second list: back to the first one). The same menu key again also closes it,
  and so does the scope's Menu time.
- A greyed row doesn't apply right now; press right on it and the title line says why, where there is a reason to give.
- The keys of an open list go to the list alone, never to OWON's own menus as well. A quick tap while the scope is
  busy (a decode running, the screen being sent) still counts: it is caught while the work runs and acted on right
  after, one step per tap.

**Menu style** in the System list chooses between the side panel and the full width.

## The System list

Brightness, Backlight, Menu time and Shutdown time are the scope's own settings. The rest:

| Row | What it does |
|---|---|
| USB | HID: the scope takes commands over USB. MSC: it shows up as a USB drive and takes no commands |
| Menu style | Side or Full: how wide the lists are |
| Theme | The colours (see Themes below) |
| Menus | List, or Stock: Trigger, CH, Hori, Measure and Save go back to OWON's own menus. The System key always opens this list, so you can switch back here |
| About | Model, serial number, versions, the OpenHDS build, time since switching on |
| Service | Default setting, Factory reset, Auto calibration and Upgrade (below) |
| Meter screen | New (the OpenHDS multimeter screen) or Stock (OWON's) |
| Screen memory | Full, or Strips: draws the scope screen in strips to free 28 KB of memory |
| Grid | How bright the grid of the plot is |

**Service** holds the four actions that can't be undone. Each needs two presses of **right** on its row, the
second within 4 seconds, and only keys on the scope itself count, not keys sent over USB. OWON's own confirmation
follows for the three that have one. They work in scope mode only.

## The multimeter screen

Press Mode until the multimeter shows. The screen has the reading in large digits, the range and function, the
minimum, average and maximum with the number of readings, a bar for where the reading sits in its range, and a
trend of the recent readings.

- **F1 to F4**: the function (voltage, current, the V / mV or A / mA input, resistance, continuity, diode,
  capacitance), as on OWON's screen. They are drawn along the bottom.
- **Measure** = range, **Auto** = auto range, **Trigger** = relative, **Run/Stop** = hold.
- **Save** starts and stops logging to the file `DMM.TXT` on the scope's drive. (Holding Save for 3.5 s still
  takes OWON's screenshot.)
- **Any arrow** opens the meter's own list, **METER**:

| Row | What it does |
|---|---|
| Reset statistics | Right: minimum, average, maximum and the trend start again |
| Sensor | What is connected: Off, Thermocouple, Clamp / shunt, Scale, RTD, dB or 4-20 mA (see [Sensors](#sensors)). The sensor's own settings are the indented rows under it |
| Limit alarm | Off, Above, Below or Outside (see [The limit alarm](#the-limit-alarm)). The limits are the indented rows under it |
| Log to file | On / off, the same as the Save key |
| Log interval | 1 s, 10 s or 1 min per line of the log |
| Trend span | How much history the trend shows: 1 min, 4 min, 10 min (the default), 1 h or 8 h |
| Meter screen | Back to OWON's own multimeter screen |

The other rows of METER only say which key does what. The list's settings are kept with the scope's settings;
the sensor's in a file of their own (below). METER stays open until **Back** (the scope's Menu time doesn't close
it), and its keys go to it alone: a tap while the screen is being drawn still counts, one step per tap.

The statistics leave out the first two readings after a function change, while the meter settles, and pause
while Hold is on. The log file has a header, then one line per interval:
`t_s,function,n,min,max,avg,unit,flags` (seconds since the log started, the readings in that interval; flags
say if any was an overload or held). With a sensor the header names it, the values are in the sensor's unit,
and two more columns, `raw,raw_unit`, give the meter's own last reading of the interval in its own unit (V, A, Ohm
or nF: volts for a thermocouple or a clamp).

The trend is 240 points wide and the multimeter chip measures about 3 times a second, so at 1 min a point
now and then repeats the one before it. Hold pauses the trend: it stands still and goes on from there.

**While the scope is a USB drive** (USB = MSC) the meter screen stays and the reading and the statistics go on,
but the trend pauses: the PC uses the memory the trend is kept in. It starts again when USB is back on HID.
Logging to `DMM.TXT` also waits, because the PC has the drive.

The System key opens the System list over the meter screen too, and over OWON's own meter screen (Meter screen =
Stock): its last row, Meter screen, switches between the two. While the list is open, F1 to F4 do nothing.

## Sensors

| | |
|---|---|
| ![The meter screen with Scale on and the limit alarm tripped](img/scope_meter_sensor.png) | ![The METER list with the sensor's and the alarm's rows](img/scope_meter_list.png) |
| Scale (2 × the reading, in bar) and the limit alarm above 2 bar: the reading and the bar in red, the badge in the header, the meter's own reading small at the left | The METER list: the sensor and its rows, the alarm and its limits |

(From the emulator, whose meter reading is made up.)

With a sensor set in the METER list, the meter screen shows what the sensor measures: the large reading,
minimum / average / maximum, the bar, the trend and the log are all in the sensor's unit. The meter's own reading
stays small at the left of the large digits, with the sensor's main setting under it, and a yellow tag in the
header (TC K, CLAMP, SCALE, PT100, dBm, 4-20) says that a sensor is on. Changing the sensor or one of its settings starts the statistics
and the trend again; the first two readings after that are left out, as after a function change.

**Thermocouple.** Put the meter in DC mV (Voltage: DC, Input: mV) and connect the thermocouple to the inputs.
Its rows:

| Row | What it does |
|---|---|
| Type | K, J, T, E or N |
| Cold junction | The temperature of the meter's sockets, 0 to 50 °C (25 °C to start with). A thermocouple measures the difference between its tip and the sockets, so set this to the room's temperature |
| Unit | °C, °F or K |

The temperature is shown to 0.1 degree. The conversion follows NIST's ITS-90 tables to within 0.1 °C, from
−200 °C up to 1350 °C (K), 1200 °C (J), 400 °C (T), 1000 °C (E) or 1300 °C (N); outside that the screen shows
OL. How accurate the reading is depends on the meter's 200 mV range and on how close the cold junction setting is.

**Clamp / shunt.** A current clamp with a voltage output, or a shunt resistor. Put the meter in voltage (DC or
AC, V or mV) and set **Factor** to the clamp's millivolts per ampere: right opens the
[keypad](#typing-a-value-on-the-scope) for any value (66.7 mV/A, say); left steps down through the common factors
1000, 500, 400, 300, 200, 100, 10, 1 and 0.1 mV/A, and from 0.1 round to 1000. The current is shown in A, or in mA below 1 A;
from 100 000 A on the screen shows OL.

**Scale.** Your own quantity from any reading: the value shown is m × reading + b, in a unit of up to four
characters. A pressure sensor with a 4-20 mA output, for example: m = 6250, b = -25 and unit % turns 4 mA into
0 % and 20 mA into 100 %; a 0-10 V sensor for 0-10 bar: m = 1, unit bar. The reading is taken in its base unit
(V, A, Ohm or F) whatever the range, so with mA the 14.000 mA of the example is 0.014 A. The value is shown with
four significant digits; from 10^9 on the screen shows OL. Scale works in every function. Its rows m, b and Unit
open the [keypad](#typing-a-value-on-the-scope) with the right arrow. The
bar shows the meter's own reading in its range, and the line under the meter's reading at the left says the
formula ("2x + 0").

**RTD.** A platinum resistance thermometer, PT100 or PT1000. Put the meter in resistance (Ohm) and connect the
RTD's two wires (the leads' own resistance adds to it: keep them short). Rows: **Type** PT100 or PT1000 and
**Unit** °C, °F or K (shared with the thermocouple). The temperature follows IEC 60751, to 0.1 degree, from
−200 °C to 850 °C; outside that the screen shows OL.

**dB.** Put the meter in AC volts. **Reference**: dBm against 600, 50, 75, 8 or 4 Ohm (the power the voltage
would put into that load, against 1 mW), or dBV (against 1 V). Shown to 0.01 dB; 0 V shows OL.

**4-20 mA.** A current loop, shown in the sensor's own range and unit. Put the meter in DC current (A / mA). Its rows,
each opening the [keypad](#typing-a-value-on-the-scope) with the right arrow:

| Row | What it does |
|---|---|
| Range low, Range high | What the sensor means at its low and high current: 0 and 10 for a 0-10 bar transmitter, -50 and 150 for a temperature transmitter. 0 and 100 to start with |
| Unit | The unit of the range, up to four characters (bar, psi, C, m). With none the reading is in % |
| Low current, High current | The currents of the range's ends, 0 to 50 mA: 4 and 20 mA to start with (0 and 20 for a 0-20 mA sensor) |

A 0-10 bar transmitter at 14 mA shows 6.250 bar; the meter's own current stays small at the left. The value has four
significant digits; the statistics, the trend, the log and the limit alarm are in the range's unit.

**Loop warning.** With the currents at 4 and 20 mA, a current below 3.6 mA (a broken wire, or the transmitter
reporting a fault) shows a red **LOOP LOW** badge in the header, and one above 21 mA **LOOP HIGH**, as NAMUR NE43
defines them for 4-20 mA transmitters.

The range is kept in Scale's settings (m, b and the unit of `METER.TXT`: the reading is m x % + b), as only one sensor
is on at a time: after setting a 4-20 mA range, Scale shows the m and b it worked out to (0 to 10 bar: m 0.1, b 0).

**When the meter is in another function** than the sensor needs, the screen shows the plain reading, the tag
turns grey, and the left side says which function the sensor needs ("Thermocouple: set DC mV"). When a long
reading leaves no room there, the header's tag says it instead, in yellow ("TC K: DC mV", "CLAMP: V or mV").

Hold freezes the sensor's value like any reading. Relative (REL) works on the meter's reading before the sensor
sees it: with a clamp it takes away an offset; with a thermocouple leave it off.

**Where the settings are kept.** In the file `METER.TXT` in the top folder of the scope's drive, so they stay
through power-off and OpenHDS updates. It is plain text you can edit on the PC (System list: USB = MSC, then back
to HID):

```
# OpenHDS meter settings
sensor=tc
tc=K
cj=25
unit=C
mva=10.000
rtd=100
ref=600
ma0=4.000
ma100=20.000
m=1
b=0
sunit=
alarm=off
hi=0
lo=0
scope=off
```

`sensor` is off, tc, clamp, scale, rtd, db or loop (4-20 mA); `tc` K, J, T, E or N; `cj` 0 to 50; `unit` C, F or
K; `mva` the clamp's mV per A, 0.1 to 10000 with up to three decimals; `rtd` 100 or 1000 (PT100, PT1000); `ref`
600, 50, 75, 8, 4 (dBm against that load) or v (dBV); `ma0` and `ma100` the 4-20 mA points in mA, 0 to 50 with
up to three decimals; `m` and `b` Scale's factor and offset, `sunit` its unit (up to
four characters, no blank, `#` or `=`; empty or `-` for none); `alarm` off, above, below or outside; `hi` and
`lo` the limits; `scope` on or off (the reading on the scope screen, below). A number (m, b, a limit) is written like `-1.25`: up to 9 digits before the point and 6 after
it, 13 characters at most, no exponent. Put a comment on a line of its own (starting with `#`), not behind a
value. A missing file means no sensor; a value that is not allowed keeps its default, and `:DECode? S` then says
`file=bad`. The scope reads the file when it starts and each time USB goes back to HID, and writes it only while
USB is on HID (as a drive the PC has the file); a change made on the scope is written about 3 seconds after the
last key press, and at once when an update or a restart is asked for over USB. (The old "Thermocouple K" switch of earlier versions becomes
Sensor = thermocouple K the first time.)

**From the desktop app**: the Multimeter page's side column has **Sensor** and **Limit alarm**, with fields for
every setting and a Send button (desktop/README.md). For 4-20 mA it has the scope's rows: Range low, Range high, Unit,
Low current and High current; the range goes to the scope as Scale's m and b, as the keypad sets it. Its **Scope
screen** section switches Show on screen (below) on and off. A Scale unit with other characters than letters, digits and
`. + -` (`%`, `m/s`) goes into the file instead.

**Over USB**, for the desktop app or your own scripts (each a command of its own, as `:DECode` commands are):

| Command | What it does |
|---|---|
| `:DECode SENsor OFF`, `TC`, `CLAMP`, `SCALE`, `RTD`, `DB`, `LOOP` | Choose the sensor (`LOOP` = 4-20 mA) |
| `:DECode SENsor PT 100` (1000) | The RTD's type |
| `:DECode SENsor REF 600` (50, 75, 8, 4, V) | dB's reference |
| `:DECode SENsor MA0 4`, `MA100 20` | The 4-20 mA points in mA, 0 to 50, up to three decimals |
| `:DECode SENsor TYPE K` (J, T, E, N) | The thermocouple's type |
| `:DECode SENsor CJ 25` | The cold junction, 0 to 50 °C |
| `:DECode SENsor UNIT C` (F, K) | The temperature's unit |
| `:DECode SENsor MVA 66.7` | The clamp's factor in mV/A, 0.1 to 10000, up to three decimals |
| `:DECode SENsor M 6250`, `B -25` | Scale's m and b (the number form above) |
| `:DECode SENsor SU bar` | Scale's unit, up to four characters; `SU -` for none |
| `:DECode SENsor ALARM ABOVE` (OFF, BELOW, OUTSIDE) | The limit alarm |
| `:DECode SENsor HI 130`, `LO -40.5` | The high and the low limit |
| `:DECode SENsor SCOPE ON` (OFF) | The meter's reading on the scope screen (Show on screen) |
| `:DECode SENsor HV ON` (OFF), `HVDC 60`, `HVAC 30` | The [high-voltage warning](#the-high-voltage-warning) and its thresholds in V (10 to 1000) |
| `:DECode? S` | `# sensor kind=tc type=K cj=25 tunit=C mva=10.000 rtd=100 ref=600 ma0=4.000 ma100=20.000 m=1 b=0 sunit=- alarm=off hi=0 lo=0 scope=off fits=1 val=125.3 vunit=C trip=0 file=ok`, then `# end` |

In the answer, `fits` = 1 when the meter is in the function the sensor needs, `val` is what the screen shows
(`OL`, or `-` with none) and `vunit` its unit (`-` for none; an empty Scale unit is `sunit=-` too), `trip` the
limit alarm now (0 none, 1 above the high limit, 2 below the low), and `file` is none, ok, bad (a value in it was not allowed) or pending (a change not yet
written). A command's change is written to `METER.TXT` straight away. Anything that is not one of these forms
changes nothing.

## Typing a value on the scope

The numbers of the sensors and the alarm, and Scale's unit, are typed on a keypad on the screen: the arrows move,
**Save** types the key under the cursor.

| Row | How it opens | What it takes |
|---|---|---|
| m, b (Scale), High, Low (Limit alarm) | Right, or Save | A number: a sign, up to 9 digits, up to 6 decimals |
| Range low, Range high (4-20 mA) | Right, or Save | A number: a sign, up to 9 digits, up to 4 decimals |
| Low current, High current (4-20 mA) | Right, or Save | 0 to 50 mA, up to 3 decimals |
| Factor (clamp) | Right, or Save (left steps through the common factors) | 0.1 to 10000 mV/A, up to 3 decimals |
| Cold junction (thermocouple) | Save (left / right keep their steps) | 0 to 50 °C, whole degrees |
| DC above, AC above (Voltage warning) | Right, or Save | 10 to 1000 V, whole volts |
| Unit (Scale) | Right, or Save | Up to 4 characters: a-z, A-Z, 0-9, % / . - + |

The numbers come as a keypad in place of the list: digits, the point, **+/-** for the sign, **Del** (the last
character), **C** (clear) and **OK**. The unit gets a keyboard across the lower half of the screen, the reading
stays above it: **Aa** switches to capitals.

| | |
|---|---|
| ![The number keypad over the meter screen, for Scale's m](img/scope_keypad.png) | ![The letter keyboard under the reading, for Scale's unit](img/scope_keyboard.png) |
| The keypad (Scale's m) | The keyboard (Scale's unit) |

- The pad starts with the value as it is. The first key you type replaces it; Del edits it instead.
- **OK** sets the value. A text that is no value (say an empty number, or 0.05 mV/A) is not set: the title line
  says the rule in red and the pad stays open.
- **Back** closes the pad and leaves the value as it was. So does any key that opens another list.
- A key that has no use for the setting is grey (the sign for a factor, the point for the cold junction).
- In scope mode the same pad opens from the MULTIMETER list (Measure > Multimeter).

Save on any other row of the METER list is the log switch, as before.

## The limit alarm

The meter can tell you when a reading goes beyond a limit: set **Limit alarm** in the METER list to Above (the
high limit), Below (the low limit) or Outside (both). Its rows:

| Row | What it does |
|---|---|
| High, Low | The limit, in the unit of what the screen shows (V, A, Ohm, nF for a capacitance, the thermocouple's degrees, Scale's unit). Right opens the [keypad](#typing-a-value-on-the-scope) |
| High = reading, Low = reading | Right: the limit becomes the last valid reading, with the digits the screen shows (at most six decimals) |

A limit can also be set over USB (`:DECode SENsor HI 130`) or in `METER.TXT`. While the last valid reading is
beyond a limit, the large reading and the bar turn red, a red badge in the header says which limit
("ALARM >130 °C"), and the scope beeps for a tenth of a second once a second, whether or not key clicks are on.
The beep stops when the reading is back inside, and when you leave the multimeter (with the reading on the scope
screen it goes on there: the line's reading is red then). An overload (OL) is no alarm:
it needs a reading. Where a limit lies inside what the trend shows, it is a dashed red line there.

Changing the alarm or a limit does not start the statistics, the trend or the log again (changing the sensor
does). The settings are kept in `METER.TXT` with the sensor's.

## The high-voltage warning

The meter warns you when the voltage on its jacks is high enough to be dangerous to touch: in DC V or AC V, a
reading at or above **60 V DC** or **30 V AC** turns the large reading and the bar red and puts a red **HIGH V**
badge in the header. With the reading on the scope screen, the line's reading turns red too. It is on unless you
switch it off, and it makes no sound (the limit alarm can beep if you want that).

![The meter at 123.40 V DC: the reading and the bar red, HIGH V in the header](img/scope_meter_hv.png)

- It goes off again when the reading falls below 95 % of the threshold, so it does not flicker at the edge.
- An overload (OL) in V or mV also warns: the meter cannot tell how high the voltage is then.
- It looks at the meter's own reading, before any sensor: with a clamp or Scale on, it is still the voltage at the
  jacks that counts.
- During HOLD the meter takes no readings, so the warning stays as the last reading left it. With REL on, the meter
  shows the difference from the reference, and the warning only sees that difference.
- It is not in A, Ohm and the other functions.

Its rows in the METER list, after Limit alarm (also in the MULTIMETER list in scope mode):

| Row | What it does |
|---|---|
| Voltage warning | On (the default) or off |
| DC above, AC above | The thresholds, 10 to 1000 V in whole volts. Right opens the [keypad](#typing-a-value-on-the-scope) |

The settings are kept in `METER.TXT` (`hv=on`, `hvdc=60`, `hvac=30`); over USB: `:DECode SENsor HV ON` (OFF),
`:DECode SENsor HVDC 60`, `:DECode SENsor HVAC 30`. `:DECode? S` reports them, and `hvwarn=1` while the warning is on.

## The multimeter on the scope screen

The meter's reading can stay on the screen while you use the scope: one line on the bottom edge of the plot, for
example `DC V  12.470 V  MIN 12.310  MAX 12.620`. The function is in the accent colour; with a sensor its quantity and its tag
(`3.214 A  clamp 10 mV/A`); red while the limit alarm is tripped; `HOLD` and `REL` when they are on. A decoder's
result line stays at the edge and the reading goes just above it. With a list open at the side only the function
and the reading are shown, left of the list; under a list of the full width (Menu style = Full) none.

**Switch it on**: Measure key, then **Multimeter** (the first row, `Off >` / `On >`), right arrow. That opens the
MULTIMETER list:

| Row | What it does |
|---|---|
| Show on screen | The line on or off. Kept in `METER.TXT` (`scope=on`), so it is still on after power-off |
| Function | DC V, AC V, DC A, AC A, Ohm, Cont., Diode, Cap., in both directions |
| Input | V or mV; A or mA, as the meter's own Input key |
| Range | Right: the next range (manual). Left: Auto. Not in mV and mA, which have one range |
| Hold | Freezes the reading, as Run/Stop does in multimeter mode |
| Relative | REL, as the Trigger key does in multimeter mode (not in AC, not during Hold) |
| Sensor, Limit alarm, Reset statistics | The same rows as in the METER list of multimeter mode |

Show on screen can also be switched from the desktop app (Multimeter page, Scope screen) or over USB
(`:DECode SENsor SCOPE ON`). The meter's rows are grey while Show on screen is off: the scope doesn't listen to the
meter then. A change of
function or input takes about half a second, as on the meter's own keys. MIN and MAX run on across scope and
multimeter mode, and start again with another function, as on the multimeter screen.

Good to know:
- **Ground.** The meter's COM jack and the probes' ground are not connected inside the scope, so the meter's leads
  don't have to be at the probe ground's voltage. Stay within the voltage ratings printed on the scope.
- **Battery.** While the line is on, the meter's board stays powered (as it does for 5 minutes after you leave
  multimeter mode). Switch the line off and the scope powers the board down 5 minutes later.
- **How often it updates.** About three times a second, as fast as the meter sends readings. With Screen memory =
  Strips each new reading redraws the screen.
- The session log (Log to file) belongs to multimeter mode; nothing is logged from the scope screen.

## Themes

**Theme** in the System list (and in the Decode settings) cycles through the colour themes: Stock, Matrix,
Synthwave, Vaporwave, Game Boy, Amber, Ice and High contrast, then your own themes by their names.

**Your own themes.** The scope keeps up to 8, as the files `THEME1.TXT` to `THEME8.TXT` in the top folder of its
drive. They stay through power-off and OpenHDS updates. A file is the theme editor's own format
([tools/theme_editor.html](../tools/theme_editor.html)): save a theme there, rename the file to `THEME1.TXT` (or
2 to 8), and copy it onto the scope's drive (System list: USB = MSC, then back to HID). The scope reads the files
when it starts and each time USB goes back to HID. A theme's name (up to 15 characters) is what the Theme row
shows; a file without one is "Own 1" to "Own 8".

## Safe mode

Hold **Back** while switching the scope on and keep it down for 10 seconds. OpenHDS then stays off until the
next power-off, and the scope behaves as with OWON's firmware. Safe mode also switches Screen memory back to
Full and Menus back to List, so a setting that went wrong is undone for good.
