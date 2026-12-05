# Multimeter sensors and extras

Status: approved 2026-12-04 ("yes go ahead, remembere to document everything").

## What the user asked for, and why

- "if someone adds a thermocouple we should have a menu that you can input things to and then be able to see the
  temperature in C,F and K"
- "if you add a current sensor we should be able to display the current based on what it has for mv/A etc"
- "research what other things is usually used with a multimeter that we could add"
- "if its temperature it should have temp in the trend etc"
- Chosen 2026-12-04: all four sensors (thermocouple K/J/T/E/N, current clamp / shunt, RTD PT100 / PT1000, scale
  mX+b with an own unit) and all three extras (dBm / dB for AC volts, 4-20 mA loop %, limit alarm).

Why: the multimeter is used with probes and transducers; reading their quantity directly (degrees, amps, %) instead
of millivolts saves converting by hand, and the statistics, trend and log are then in the quantity that matters.

Anti-goals: nothing that changes what the multimeter chip measures or how its keys work (the stock functions stay
as they are; a sensor only interprets the reading); no setting that is lost at an update; no number typed digit by
digit on the scope's keys (the app does exact values).

## What exists

- The meter screen (fw/meter.c): reading, MIN / AVG / MAX / n, range bar, trend with units, log to DMM.TXT, the METER
  list (any arrow): Reset statistics, Log to file, Log interval, Trend span, Thermocouple K, Meter screen, key hints.
- "Thermocouple K" today: in DC mV only, a line "K 125 C" beside the reading; cold junction fixed at 25 C; whole degrees.
- The stock fonts have no degree sign; the meter draws its own glyphs already (digits).
- The options byte in the settings is full (interval, span with its spare bit, thermocouple).
- Room: about 9 KB of patch flash free (6.2 KB in the largest region), 160 bytes of RAM2.

## Design

**Sensor row.** The METER list gets a row **Sensor**: Off, Thermocouple, Clamp / shunt, RTD, Scale, dB, 4-20 mA.
The rows below it are the chosen sensor's settings. "Thermocouple K" goes (it is Thermocouple with type K).

**When a sensor is on** the meter screen shows its quantity everywhere: the large reading, MIN / AVG / MAX, the range
bar's scale, the trend and its scale labels, the log file (a column for the sensor value and one for the raw
reading). The raw reading of the chip stays visible small under the large one. Statistics start again when the
sensor or its settings change.

**The function it needs.** Each sensor needs a multimeter function; when the meter is in another one the screen says
which ("Thermocouple: DC mV") and shows the plain reading.

| Sensor | Function | Settings on the scope | Shows |
|---|---|---|---|
| Thermocouple | DC mV | Type K / J / T / E / N; Cold junction: 25 C, or 0..50 C in steps of 1; Unit C / F / K | temperature, 0.1 degree |
| Clamp / shunt | DC or AC mV / V | Factor: 0.1, 1, 10, 100, 200, 300, 400, 500, 1000 mV/A (the steps from 100 to 500 added 2026-12-05) or the value set from the app | A (mA below 1 A) |
| RTD | Resistance | PT100 / PT1000; Unit C / F / K | temperature, 0.1 degree (IEC 60751) |
| Scale | any | m and b and the unit (4 characters) from the app; the scope shows them | m x + b in the unit |
| dB | AC V | dBm against 600 / 50 / 75 / 8 / 4 Ohm, or dBV | dB, 0.01 |
| 4-20 mA | DC mA | the 0 % and 100 % points: 4 and 20 mA, or set from the app | % (and the mA small) |

**Limit alarm** (with any sensor or none): Off, Above, Below, Outside; the limits in the shown quantity, set from the
app, or on the scope with "Set high / low limit = this reading". The buzzer beeps while the limit is broken (at most
once a second), and the reading turns the warning colour.

**Units and glyphs.** The degree sign is drawn as a small ring before C / F (K has none). Custom units are
4 printable ASCII characters.

**Where the settings live.** A file `1:/METER.TXT` on the scope's drive (like the themes): read at the start and
after the drive was the PC's, written (from the main loop) a few seconds after a change on the scope or at once on a
command from the app. A missing or damaged file = all off, defaults. In RAM2 (about 40 bytes).

**USB commands** (at most 35 characters, as the themes): `:DEC SEN <name>`, `:DEC SEN <key> <value>` (one setting
each), `:DEC? S` for all of them; the exact forms in the plan. The desktop app gets a Sensors panel on its
Multimeter page in a later step.

## Approaches considered

1. **Settings in a file, sensors in the firmware (proposed).** Everything on the scope works without a PC; exact
   values from the app; survives power-off and updates.
2. Sensors only in the desktop app (the scope shows raw mV). Cheapest, but useless away from the PC.
3. A second settings byte by stealing bits elsewhere: not enough room for factors, limits and units.

## Order of work

1. Firmware: the sensor framework (Sensor row, the scaled quantity through statistics / trend / log, the settings
   file, the commands), then thermocouple and clamp (the two asked for first), then RTD, scale, dB, 4-20 mA, alarm.
   Each with host tests and the mutation check; an install after the first two.
2. App: a Sensors panel on the Multimeter page.
3. Docs: USING.md.

## Left to the builder

The thermocouple tables (NIST ITS-90 coefficients turned into piecewise-linear tables within 0.2 C); the exact
layout of the small raw-reading line; how the alarm beep sounds within the buzzer's means.
