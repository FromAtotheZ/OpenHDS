# Multimeter sensors, delivery 2b: RTD, dB, 4-20 mA (plan)

> Executed inline (superpowers:executing-plans), TDD per task; the record is analysis/ui_menu_ledger.md.

**Goal:** the three sensors of the approved design that are still missing (analysis/meter_sensors_design.md: RTD
PT100 / PT1000, dB, 4-20 mA), the tripped alarm in `:DEC? S`, and a pending METER.TXT written before an update or a
reboot. Then the app's Sensors panel and a public release (the user 2026-12-05: "go ahead with everything").

**Spec:** analysis/meter_sensors_design.md (approved 2026-12-04; its table of sensors, functions, settings, shown
values). Flash: ~39 KB free (font 5, delivery 2a); RAM2 44 bytes free.

## Global constraints
- As delivery 2a: no number typed on the scope (values from the app or METER.TXT; list rows step through fixed
  choices); sensor.c is built with the FPU, no compiler-library routines (int64 <-> float by halves; no libm: log and
  the RTD inverse written out); stack worst <= 520; every visible change documented (USING.md, README, app README).
- The old METER.TXT (any earlier key set) must read as before; new keys default.

## Rulings (decided here)
- Kinds in this order: off, tc, clamp, scale, rtd, db, loop - the Sensor row goes round in it (Scale stays at 3, the
  file holds words, not numbers). Names on the scope: "RTD", "dB", "4-20 mA".
- RTD: resistance function (f 5); type PT100 / PT1000 (R0 100 / 1000 Ohm), IEC 60751 (A 3.9083e-3, B -5.775e-7, C
  -4.183e-12 below 0 C), -200 .. 850 C, else OL; the inverse by Newton from the linear guess (float, converges to
  < 0.001 C in 4 steps); unit C / F / K shared with the thermocouple (`unit`), 0.1 degree; key `rtd=100|1000`,
  command `PT 100|1000`.
- dB: AC volts (f 1); reference `ref=v|600|50|75|8|4` (dBV, or dBm against that load: 20 log10 V - 10 log10(R x
  0.001)); 0.01 dB; a reading of 0 V is OL; log10 written out (ln by atanh series on the mantissa, |error| < 1e-5 dB);
  base MM_DB in milli-dB; unit text "dBV" / "dBm"; command `REF V|600|50|75|8|4`.
- 4-20 mA: DC current (f 7); points `ma0=4.000`, `ma100=20.000` (mA, 3 decimals, 0 .. 50, different), commands `MA0`,
  `MA100`; % = (I - ma0) / (ma100 - ma0) x 100, four significant digits (Scale's rule, no decimal finer than the input
  resolves), unit "%", base MM_U; points shown on the scope, set by the app / the file.
- The bar of RTD, dB and 4-20 mA: the meter's own reading in its range (as Scale).
- `:DEC? S` gains ` rtd= ref= ma0= ma100=` (settings) and ` trip=0|1|2` (the alarm: none / above / below).
- METER.TXT pending at `:DECode UPDATE` / `REBOOT`: written first (sen_dirty), as the settings are saved first.

## Tasks
1. sensor.c / .h: struct (rtd, ref, ma0, ma100 before `alarm`), keys, commands, words; sen_rtd_temp, sen_db,
   sen_loop; tests 40.20.
2. meter.c: fits, mm_sensor, bases (MM_DB), units, rows (RTD: Type, Unit; dB: Reference; 4-20 mA: 0 %, 100 %), tag,
   small lines, wrong-function notes, log head, `trip=`; tests 40.21.
3. decode_ui.c: METER.TXT before UPDATE / REBOOT; tests 40.22.
4. Build, stack, package, mutation check, emulator, review, docs, ledger; install.
5. Desktop: the Sensors panel (Multimeter page): sensor, its settings, the alarm, through `:DECode SENsor` with the
   app's command checks; `:DEC? S` parsed; tests.
6. Public release: sync, scan, commit, push, release (all models).
