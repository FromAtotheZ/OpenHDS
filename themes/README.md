# Colour themes

Every theme in this folder, as the scope draws it: the CH1 list open over the plot. The pictures come from the
project's emulator running the firmware with each file's colours (the traces are not emulated; a dotted grid stands
in for them).

![All themes](all_themes.png)

## Built in

These eight are in the firmware. Choose one on the scope with **System** and the **Theme** row, or over USB with
`:DECode THEme 0` to `7`. The files here are the same colours, as a start for your own.

| # | Theme | File | Picture |
|---|---|---|---|
| 0 | Stock | [stock.json](stock.json) | [preview](previews/stock.png) |
| 1 | Matrix | [matrix.json](matrix.json) | [preview](previews/matrix.png) |
| 2 | Synthwave | [synthwave.json](synthwave.json) | [preview](previews/synthwave.png) |
| 3 | Vaporwave | [vaporwave.json](vaporwave.json) | [preview](previews/vaporwave.png) |
| 4 | Game Boy | [game-boy.json](game-boy.json) | [preview](previews/game-boy.png) |
| 5 | Amber terminal | [amber-terminal.json](amber-terminal.json) | [preview](previews/amber-terminal.png) |
| 6 | Ice | [ice.json](ice.json) | [preview](previews/ice.png) |
| 7 | High contrast | [high-contrast.json](high-contrast.json) | [preview](previews/high-contrast.png) |

## Presets

These are not in the firmware. Put one on the scope as one of your own themes (up to eight):

- **As a file:** copy it to the top folder of the scope's drive as `THEME1.TXT` (or 2 to 8). On the scope: System
  list, USB = MSC, copy, then back to HID. The scope reads the files when it starts and each time USB goes back to
  HID, and the Theme row lists the theme after the built-in ones.
- **With the theme editor** ([tools/theme_editor.html](../tools/theme_editor.html)): choose it as the preset, change
  what you like, save the file and copy it as above.
- **With the desktop app's Themes page:** open the file, then Preview or Save to the scope.

| Theme | File | Picture |
|---|---|---|
| Cyberpunk | [cyberpunk.json](cyberpunk.json) | [preview](previews/cyberpunk.png) |
| Ember | [ember.json](ember.json) | [preview](previews/ember.png) |
| Graphite | [graphite.json](graphite.json) | [preview](previews/graphite.png) |
| Lava | [lava.json](lava.json) | [preview](previews/lava.png) |
| Midnight | [midnight.json](midnight.json) | [preview](previews/midnight.png) |
| Royal | [royal.json](royal.json) | [preview](previews/royal.png) |
| Signal | [signal.json](signal.json) | [preview](previews/signal.png) |

## The file

Plain JSON: a name (up to 15 characters), an optional author, and colours 3 to 15 of the scope's 16 as `#RRGGBB`.
The scope keeps 16 bits per colour (5 red, 6 green, 5 blue), so a colour may come back slightly different. What
each colour paints: the theme editor shows it when you click on its preview.
