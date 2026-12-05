# Themes: more presets, your own themes on the scope, an editor in the desktop app

Status: approved 2026-12-04 ("yes go ahead but i would like them to be able to name the themes just limit the name
length or have less slots for longer names"): names up to 15 characters, 8 slots.

## What the user asked for, and why

- "how much space does a theme take up? should we add more by default" - answered: 13 colours of 2 bytes, about
  40 bytes of flash with its name; flash is no limit. The limit is the theme byte in the settings (3 bits: Stock
  and 7 more).
- "find a way to save themes to the device" - own themes that stay on the scope through power-off and updates.
- "add the theme editor to the app as well if we can send it directly from it" - make, preview, send and save
  themes from the desktop app, so nobody needs Python.
- Decided 2026-12-04: **8 own themes**; the **app** is the way to send (no web hosting of the theme page);
  **3 new presets**, looks of my choosing.

Anti-goals: nothing that can stop the scope from starting or lose the settings; no change to the stock palette
entries 0, 1, 2 (transparent, white, black: fixed in the FPGA design); nothing new that needs Python for users.

## The scope

**Presets.** Three more built-in themes beside Stock, Matrix, Synthwave, Vaporwave, Game Boy: **Amber** (an amber
CRT: warm orange on black), **Arctic** (cold blues and cyan), **High contrast** (saturated, bright, for daylight;
the plot background stays black: entry 2 is fixed). Made in the theme editor, checked by its warnings, kept as
`themes/*.json` like the others.

**Own themes.** Eight slots. Slot n is the file `1:/THEMEn.TXT` on the scope's drive (8.3 names: the scope's file
system has no long names). The file is the theme editor's own JSON format (`"format": "hds2202s-theme"`), so a theme
saved by the page can be copied onto the drive by hand and works. Since keepset an OpenHDS install no longer formats
the drive, so own themes survive updates (not the first install over OWON's firmware, which wipes the drive).

- Loaded at start (first passes after set-up) and again whenever the scope stops being a USB drive (files may have
  been copied meanwhile). A file that does not parse is no theme: its slot stays empty.
- **Names**: every own theme has the name the user gave it, up to 15 printable ASCII characters (longer names are
  cut), shown in the Theme row. 15 fit the side list's row beside the label "Theme" (20 characters x 7 px + 8 <= 162 px).
  A file without a name gets "Own n".
- Kept in RAM2: 8 x (26 bytes of colours + 16 of name) = 336 bytes of the 1,262 free.
  **Exception to RAM2's own rule** (link.ld: nothing the display hooks read before a USB command, nothing read back
  from a file at the next start). Worst case of the stock serial overrun the rule guards against: wrong colours or
  names until the next start. Nothing is written from RAM2 to a file except by an explicit save from the app.
- The Theme row (System list, Decode list) runs: Stock, the 7 presets, then the own slots that hold a theme, by
  their names. An own theme whose file has gone shows Stock colours and the row says so.
- The theme byte: bits 0..2 the theme or slot, bits 3..4 the grid level (as now), **bit 5 = an own slot**, bits
  6..7 zero. An older build reads bit 5 as "not ours" and shows Stock: going back is harmless.

**USB commands** (each at most 35 characters, the firmware's limit; `:DEC` and `THE` are the short forms):

| Command | Does |
|---|---|
| `:DECode THEme n` | choose a theme: 0..7 built-in, 8..15 own slots 1..8 (as now for 0..4) |
| `:DEC THE PUT s e hhhh...` | colours of own slot s (1..8) from palette entry e on, up to 4 colours of 4 hex digits with no blank between them (a command is at most 35 characters: fw_api.h); in RAM only; if slot s is the chosen theme the scope shows them at once (live preview) |
| `:DECode THEme NAME s text` | the slot's name, up to 15 characters, in RAM |
| `:DECode THEme SAVE s` | writes slot s from RAM to `1:/THEMEs.TXT` |
| `:DECode THEme DEL s` | deletes `1:/THEMEs.TXT` and empties the slot |
| `:DECode? T` | one line per slot: number, name, 13 colours (empty slots say so) |

`:DECode COLour` stays as it is.

## The desktop app

A **Themes** page:
- Left: the themes - the 8 presets (read-only, can be copied into a slot) and the scope's 8 slots, read with
  `:DECode? T`; theme files on the PC (open / save, the page's JSON format).
- Middle: the 13 colours with what each one paints (the page's wording), a colour picker, the page's warnings
  (contrast, colours too close).
- Right: previews of real scope screens drawn with the theme (the page's `screens.json`: palette-index maps, so the
  picture is exact), and with a scope connected, **Preview on scope**: the slot is chosen and every change is sent
  at once (`PUT`), so the real screen shows it.
- **Save to scope** (`NAME`, `PUT`, `SAVE`), **Delete**, **Use** (`THEme n`).
- Works with the simulated scope too (it learns the new commands).

## The theme page (tools/theme_editor.html)

One addition: **Save for the scope**: pick a slot 1..8, it saves `THEMEn.TXT` (the same JSON). Copy it to the top
folder of the scope's drive (System list: USB = MSC), switch USB back, and the theme is in the Theme row.

## Order of work (each a delivery of its own)

1. Firmware: presets, own slots, the commands, the Theme row. Host tests (fake drive with the files, the byte, the
   commands, a damaged file, the drive-mode reload), mutation check, build, emulator, install.
2. App: the Themes page, with tests on the simulator; then on the real scope.
3. Page: "Save for the scope"; docs (README, theme guide).

## Left to the builder

The exact colours of the three presets (checked by the page's own warnings); the layout of the app page within the
app's existing style; the parser's tolerance (whitespace, key order) as long as every file the page writes loads.
