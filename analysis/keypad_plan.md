# Typing values on the scope: the keypad (step 39)

User, 2026-12-06: mockups https://claude.ai/artifact/14Aa575tYFcAT5wrn1qfrL; "i like B the most" (an on-screen
keyboard: the arrows move, a key types), then "all of them, build it" (every number that cannot be typed on the
scope today, and Scale's unit).

## What it edits (sensor.h SK_*, checked by sensor.c sen_set_key, as the file and the commands are)

| Row (METER list, and the MULTIMETER list in scope mode) | Setting | Pad | Rules |
|---|---|---|---|
| m, b | SK_M, SK_B | numbers | sign, 6 decimals, 13 characters |
| High, Low | SK_HI, SK_LO | numbers | as m |
| Factor (clamp) | SK_MVA | numbers | no sign, 3 decimals; 0.1 .. 10000 mV/A |
| 0 %, 100 % (4-20 mA) | SK_MA0, SK_MA100 | numbers | no sign, 3 decimals; 0 .. 50 mA |
| Cold junction | SK_CJ | numbers | whole degrees 0 .. 50 C |
| Unit (Scale) | SK_SUNIT | letters | up to 4: a-z, A-Z, 0-9, % / . - + (no blank, # or =) |

## Keys (my calls)

- Right on a row that only showed its value (m, b, Unit, High, Low, 0 %, 100 %) opens the pad; those rows now
  end in ">". Factor and Cold junction keep their left / right steps (the clamp steps were asked for, step 37);
  **Save** opens the pad on them, and on every other pad row too.
- In the pad: the arrows move the cursor (round at the edges), **Save** types the key under it, **OK** sets the
  value, **Back** closes without a change. Del, C (clear), +/- (sign), Aa (capitals). The first key typed replaces
  the old value; Del edits it instead. OK on a text that is no value: the title says the rule in red, the pad stays.
- Save is the key because it is ours in both modes (the meter screen's log switch; a list key in scope mode), so one
  key works everywhere. F1..F4 are OWON's meter keys in multimeter mode.
- Any other menu key in scope mode closes the pad (no change) and does what it does. The pad closes with its list.

## Where it is drawn

- Numbers: over the side panel (x 140..313, y 22..186), as the mockup's B1.
- Unit: across the screen, from y 96 on the meter screen (the reading stays visible), from y 30 in scope mode
  (the bottom bar stays, as with a list).

## Memory

RAM2 had 16 bytes free. The pad's state is 16 bytes (text 13 + NUL, the setting, the cursor, three flags as bit
fields). The METER and MULTIMETER lists' definition was a RAM2 copy rebuilt at every use (mm_def, 20 bytes): it
becomes tables in flash, one per row count, so RAM2 ends 4 bytes freer than before.

## Step 40 (the user, 2026-12-06: "add the keyboard to the clamp/shunt instead of us only having the presets")

- Factor: right opens the pad like the other rows ("10 mV/A >"); left steps down through 1000 .. 0.1 mV/A and round
  from the lowest to 1000. Cold junction unchanged (left / right +-1, Save the pad).
- `:SNAP?` in multimeter mode builds the picture from the framebuffer in the theme's colours (theme_palette): the
  FPGA read-back there returned whole blocks of other blocks (NOTES 2026-11-30 and the user's pictures of
  2026-12-06, also the last two blocks under the letter keyboard). Scope mode keeps the read-back.

## Tests

fw/test/test_ui.c section 42: the sensor text and set routines; the pad in multimeter mode (open, type, OK, Back,
a refused value, Save on Factor / Cold junction, the unit's letters and capitals, the log key elsewhere); in scope
mode (MULTIMETER list, Save types, another menu key closes); drawing; the state's size.
