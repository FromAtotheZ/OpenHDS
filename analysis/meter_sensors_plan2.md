# Multimeter sensors, delivery 2a: Scale and the limit alarm (plan)

> Executed inline (superpowers:executing-plans), TDD per task; the record is analysis/ui_menu_ledger.md.

**Goal:** the Sensor "Scale" (m·x + b in an own unit of up to 4 characters) and the limit alarm (Off / Above / Below /
Outside) of analysis/meter_sensors_design.md, as the approved mockups show them (board 3: the alarm; board 7: scale).

**Spec:** analysis/meter_sensors_design.md (approved), mockups https://claude.ai/artifact/S4KkWcAAZJyZM1ceP4rPNP; the
user 2026-12-04: "go ahead with scale and alarm", room made by taking out the developer experiments (2052 bytes free).

## Global constraints
- No number typed on the scope (the design's anti-goal): m, b, the unit and the limits come from the app (`:DEC SEN`)
  or `METER.TXT`; on the scope only "Set high / low limit = this reading".
- Flash: 2052 bytes free (FLASH10 1196 the largest region); RAM2: 126 free, this delivery at most 80.
- No 64-bit division or int64<->float routines of the compiler's library: sensor.c is compiled with the FPU (as
  analyze.c), int64 -> float by its two 32-bit halves, float -> integer only through int32.
- Stack worst <= 520 (now 512).
- Document every visible change (USING.md, README, the ledger); `:DECode SENsor` stays under 35 characters.

## Decisions left to the builder (rulings)
- Scale: any function; value = m * reading (in V, A, Ohm or F) + b, shown with 4 significant digits (as the clamp);
  |value| >= 10^9 is OL. Defaults m 1, b 0, unit empty. Rows on the scope: m, b, Unit - shown, not changed there.
- Limits in the base unit of what is shown (V, A, Ohm, F, degrees of the unit, the scale's unit); "Set ... = this
  reading" takes the last valid value. The alarm needs a valid reading (OL is no alarm).
- Alarm on screen: the reading and the bar in MM_C_ALERT, a filled badge "ALARM >130 C" (ring) in the header, a dashed
  line at each limit inside the trend. The buzzer (FPGA 0xAB, as OWON's key click) on for about 0.1 s once a second
  while the limit is broken, whatever the key-click setting (an alarm the user set).
- The METER list: Reset, Sensor, [its rows], Limit alarm, [High limit, Set high = this reading | Low ..., Set low ...],
  Log to file, ... (with no sensor and the alarm off the row numbers are those of before plus Limit alarm at 2: the
  MR_* ids keep row == id). The list's def lives in RAM2 (its row count changes with the sensor and the alarm).

## Tasks
1. sensor.c: settings m, b, sunit, alarm, hi, lo (texts in RAM2, defaults), sen_num (decimal text -> float),
   sen_scaled (value -> m x + b with 4 significant digits), sen_alarm (a value against the limits); file keys and
   commands (SCALE, M, B, SU, ALARM OFF|ABOVE|BELOW|OUTSIDE, HI, LO); `:DEC? S` words. Tests 40.16.
2. meter.c: base MM_U (micro-units of the scale's unit); Scale in mm_sensor / mm_fits; the unit, tag "SCALE", the
   raw lines ("1.710 V", "2x + 0"); the rows (RAM2 def, row map), "Set = this reading". Tests 40.17.
3. meter.c: the alarm: state per sample, the reading / bar colour, the header badge, the dashed lines, the beep (and
   off when the multimeter is left). Tests 40.18.
4. Build, stack, package, mutation check, emulator, docs (USING.md, README, desktop/README `:DEC? S`), ledger.
