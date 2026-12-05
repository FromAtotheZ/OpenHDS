# The multimeter reading on the scope screen (step 38)

User, 2026-12-05: "go with B and E, build it" after the mockups
(https://claude.ai/artifact/VXRzHjdV59X4W2AkT5nXjy): B = the reading as one line on the plot's bottom edge;
E = a Multimeter row on top of the Measure list, which opens F, the MULTIMETER list.

## What the stock firmware does (analysis/device/dmm_and_generator.md, decompile)

- The meter chip streams `"f " body "\r\n"` frames on USART1 by itself. The RX interrupt (RBNE) is on in meter mode
  only; every mode switch to scope mode or the generator turns it off, and so does a start in scope mode.
- FUN_0801509C (parser + formatter, every 100 ms) runs only while the mode byte is 2.
- Entering meter mode: RBNE on; if the 5-minute timer DAT_200003A0 is 0: FUN_0804048C (reload) and FUN_08019EA4(1)
  (board power on, 500 ms, 0xEE, configuration 0 = DC V).
- In the other modes the display task FUN_0801858C calls FUN_0803654C: timer 0 -> board power off.
- No interrupt handler reads the mode byte (SysTick FUN_080304E4: countdowns and key scan only; USART0, USART1, USB).

## Design (my calls)

- Setting: `scope=off|on` in 1:/METER.TXT (fw/sensor.c, after the alarm: no new quantity), also
  `:DECode SENsor SCOPE ON|OFF` and in `:DEC? S`. Off by default. Safe mode: nothing of ours runs.
- meter_scope_tick (decode_task, scope mode, every pass):
  - off: RBNE off if it is on (the stock firmware never has it on in scope mode); the timer runs down and the stock
    display task switches the board off after 5 min, as after leaving meter mode.
  - on: if RBNE is off: RBNE on, and if the timer is 0 or the board is off, the stock start (as entering meter mode).
    Every pass: the timer reloaded; the mode byte set to 2 around one call of FUN_0801509C; a frame -> one sample of
    meter.c's statistics (MIN / AVG / MAX, sensor, alarm with its beep), the reading count for `:DEC? M`.
- The line (draw_ours): at the bottom edge, above the decoder's result if there is one; stock messages go above it.
  `DC V  12.470 V  HOLD REL  clamp 10 mV/A  MIN 12.31  MAX 12.62`; red while the alarm is tripped. With a side list
  open only the function and the reading, left of the panel; with Menu style = Full none.
- Measure list: row 0 "Multimeter" ("On >" / "Off >"), right opens MULTIMETER; Back there returns to it.
- MULTIMETER list: Show on screen, Function (DC V, AC V, DC A, AC A, Ohm, Cont., Diode, Cap.), Input (V / mV,
  A / mA), Range (right = next range, manual; left = Auto), Hold, Relative, then the METER list's Sensor rows, Limit
  alarm rows and Reset statistics. The live rows are greyed while Show is off.
  - Function changes use the stock soft-key sequences of menu7_sub0_key: a configuration FUN_0801425C(0..7), SELECT
    (byte 0, FUN_0801425C(8)) to step DC/AC and Ohm -> Cont. -> Diode; the same waits (50 ms, 500 ms) and the
    click FUN_0801506C after Ohm / Cap.
  - Range = RANGE (byte 3) / AUTO (byte 6); Hold = HOLD (byte 1) and the display hold, as Run/Stop in meter mode;
    Relative = REL (byte 2), not in AC and not during Hold (as the stock Trigger key).
- List id SM_METER is put before SM_SAVE so the `>= SM_SYSTEM` tests stay right.

## Tests (fw/test/test_ui.c section 41)

41.1 the setting in the file, the words and the command; 41.2 the tick (start, listening, the mode byte around the
stock step, samples, off); 41.3 the Measure row and the MULTIMETER list (rows, values, the chip sequences); 41.4 the
line (placement with and without a decoder result, a side list, Full, alarm colour). Section 25 follows the new row.

## Settled

- The user, 2026-12-05: "the scope and multimeter parts are not common" - the meter's COM and the probe grounds are
  not connected. USING.md says so.
