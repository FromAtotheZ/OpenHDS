# Strip drawing, phase 2: groundwork

Goal: in scope mode the picture is drawn in 4 strips of 60 rows through the first 9,600 bytes of the
stock framebuffer (0x20002BD2), and the 28,800 bytes behind them (0x20005152..0x2000C1D1) belong to
the patch. Phase 1 (analysis/NOTES.md, "Strip rendering prototype ON THE DEVICE") showed on the scope
that strips give the stock picture. This folder and `../ws` hold everything for phase 2 that could be
done without the main tree and without the device. Nothing here has run on the scope.

Evidence marks: **[E]** seen in emulation, **[C]** read in the code at the address given, **[H]** host
test, **[D]** measured on the device (phase 1), **[I]** inferred.

| Where | What |
|---|---|
| `../ws/fw`, `../ws/tools` | `fw/build/step3_base` (build 28878848, the 2c state on the scope) + strip mode. Builds, all checks pass (section 7) |
| `port/apply_fw.py`, `port/apply_tests.py` | every edit to existing files as exact old text -> new text (the port list, section 8); `--report` only says what fits |
| `rehearsal/` | the port applied to a copy of the main tree: the two images and the proofs run on them (section 8) |
| `emu2.py` | `tools/emu` machine with its boot cache in `phase2/.cache` (nothing is written into `tools/`) |
| `fuzz.py` | the proof of the dirty test (section 3) |
| `off_proof.py` | strips off = the 2c build, bit for bit in what reaches the FPGA (section 7) |
| `flags.py`, `rates.py`, `arms.py` | evidence for sections 2 and 7 |
| `scratch_in_strips.py` | the stock scratch users run with strips on (section 6) |
| `x67_check.py` | `:DECode X 6` / `X 7` against an untouched machine (section 7) |
| `scratch_users/` | the seven stock users of the framebuffer as scratch memory (section 5): harness, FAT reader, experiments, the CSV writer prototype |
| `../ws/emu/proof_pixel.py` | the patched set_pixel against the stock one (phase 1 proof, extended to the hash and the no-rows pointer) |

--------------------------------------------------------------------------------------------------
## 1. Design as built in the workspace

### 1.1 The row window travels in the buffer pointer (as in phase 1)
`fw/strip.h`, `fw/strip_pixel.S`. Static patch at `set_pixel` 0x08033774: `30 B5 04 46` -> `b.w sp_entry`.
A pointer that is not a tag (every pointer the stock firmware uses is even) runs a byte-identical
copy of the stock body: no RAM read, nothing that stale RAM could change. Tags are odd offsets from
the framebuffer: 1..15 the eight 30-row strips, 17..23 the four 60-row strips, **25 = no rows** (new).
New: every call with a tag goes into a hash word, `hash = (hash + (pixel number << 8 ^ colour)) * 0x9E3779B1`,
at 0x20005154, the first aligned word behind the strip buffer. Only tagged calls write it, and only
our strip code passes tags.

### 1.2 A second patch site: the display task's call of the scope renderer
Phase 1 drew its strips from the flush hook, after the stock pass had drawn into the whole buffer.
With the area behind the strip buffer in use that pass must not happen. So the call
`bl FUN_0803EB9C` at **0x08018604** (display task FUN_0801858C, r0 = framebuffer; the only call of
the scope renderer in the image [C]) becomes `bl render_hook` (`fw/strip_pixel.S`):

```
render_hook:  mov r6, lr
              bl  strip_poll        ; pointer for the first pass (strips off: the buffer itself)
          1:  mov r5, r0
              blx FUN_0803EB9C      ; the stock renderer, at the display task's own stack depth
              mov r0, r5
              bl  strip_step        ; overlays, rows to the FPGA; next pointer or 0
              cmp r0, #0 / bne 1b
              bx  r6
```
r5 and r6 are free there: the display task has pushed both, loads r5 again before its next use and
never reads r6 (`tools/build_patch.py` checks the CRC of the task's bytes from 0x080185F6 on). So
the renderer always runs with exactly the stack the stock firmware gives it, also in the nested
display passes (the display task has 20 call sites: the main loop's and the progress frames of key
and file handlers), which therefore draw in strips like any other pass. With strips off: one pass
with the buffer pointer = what the stock firmware does.
The flush hook (`overlay_flush`, unchanged site 0x08018638) sends nothing while strips own the buffer.
The second stock flush (0x08046438, end of FUN_08045EE4) runs once at start-up, before any of this.

### 1.3 When strips are on (`fw/strips.c strip_active`)
All of: scope mode; our state block set up and `decode_task` seen within the last 2 s (so not in
safe mode, not before the block exists); firmware clock >= 10 s; and the switch (section 4) or a
running `X 6` / `X 7`. Everything else is the stock path. Two bytes of RAM outside the state block
(`strip_st`: owns-the-buffer + the two experiment bits; `fa_gen_`: the area's generation) are only
read while the block's magic is right and are cleared when the block is set up and at the restart
check. Stale bits at a warm restart: the first frame comes before 10 s, so they are dropped there
with one stock full redraw [H].

Leaving (another mode, switch off, experiment over, main loop silent for 2 s): `FW_REDRAW_ALL = 1`, the
generation goes up, the stock renderer draws the whole buffer again. Into the multimeter or the
generator the first frame of the new mode is not flushed (the flush hook sees it first), the second is.

### 1.4 Our own drawing
Direct writers of the framebuffer in the 2c sources: `menu_fill` (menu.c; used by the list engine,
the notice banner, the bottom line `popup_draw`, the colour squares) and `panel` (decode_ui.c). Both
clip with `strip_view()` and add their arguments to the hash with `strip_mix()`. Everything else goes
through the stock text routine and so through `set_pixel` [checked by grep over menu.c,
scope_lists.c, decode_ui.c: no other write through a buffer pointer]. The stock popup -> bottom line
logic of 2c holds a frame back because the stock renderer has already drawn the popup when our hook
runs. In strip mode our code runs first: `sm_take` takes the popup over before anything is drawn and
`sm_line` draws the line into every strip; no frame is held back.
What ours draws in scope mode and what changes it: the decode / measurement panel and its lines (a
new decode run, the hunt, a key), the list menus and the colour squares (keys, Menu Time), the
notice banner and the bottom popup line (their timeouts). None of it has a "changed" flag, and none
is needed: all of it is in the hash.

### 1.5 `:DECode X n`
`X 1` strips on, `X 0` off (the switch of section 4). `X 6` / `X 7`: the phase 1 timing run (about 300
frames in 8 / 4 strips, every frame drawn and sent, `sf=` / `sp=` in the report), now through the
same machinery; scope mode only, not in the first 10 s.

--------------------------------------------------------------------------------------------------
## 2. What makes the stock renderer draw (the flags do not tell)

`flags.py` on the idle scope screen [E], and the decompile [C]:

- `FUN_0803EB9C`: 0x20002618 (or 0x20002619, which only the multimeter and generator renderers set)
  = 1 sets the three group flags 0x20002624 / 0x20002630 / 0x2000263C; each group routine
  (FUN_08024408 / FUN_08024604 / FUN_080246D0) passes its flag on to its regions (0x20002648,
  0x20002654, 0x20002660, 0x2000266C, 0x20002678, 0x20002684; 0x20002690, 0x2000269C, 0x200026A8;
  0x2000274F.. the soft keys 0x200027A4/B0/BC/C8, 0x2000278C, 0x20002750, 0x2000275C, 0x20002768,
  0x20002774) and 0x20002798 redraws the soft-key bar. Each record also has an "always" byte at +9.
- **On every pass, with nothing happening**: `FUN_08039278` sets 0x20002624 and 0x20002678; the
  always bytes 0x20002691 (the plot region) and 0x20002709 are 1; 0x200026D8 stays set. The renderer
  then makes 72,199 `set_pixel` calls per pass: 61,039 in FUN_0804726C (the plot region), 6,080 in
  FUN_08024390, 1,947 in FUN_080473D8, 1,158 in FUN_08045EC4, 909 in FUN_08046DC4, 637 in
  FUN_080470C0, 396 in FUN_08044A8C, 33 in FUN_08047194.
- Countdowns and counters the drawing depends on: stock popup 0x2000008C (ms; on 0x2000272E, redraw
  0x2000272C, id 0x2000051F), Menu Time 0x20000398, the measurement read-outs (recomputed every 30
  renderer passes: counters 0x200002E8 / 0x200002EC), the battery (ADC read in the renderer, mean
  of 200 passes: 0x20000401, 0x20000404), and FPGA values the renderer reads itself (0x62, 0x63,
  0x65, 0x66, 0xE8, 0xF1; it writes 0xD6..0xD9, 0xF2, 0xF3 on every pass).

So "is a redraw flag set" is true on every pass, most of what is drawn is drawn unconditionally, and
part of it comes from hardware the renderer reads while it draws. A list of flags cannot be the
signal, and not running the renderer would also stop the stock firmware's per-pass work (battery,
measurement refresh, the timing thresholds it writes to the FPGA).

--------------------------------------------------------------------------------------------------
## 3. The dirty test: hash what the stock pass would draw

Per display pass in strip mode (`strip_poll` / `strip_step`):

1. **One stock renderer pass with the pointer that draws nothing** (tag 25), flags as they are. The
   stock state moves on exactly as in the stock firmware (flags consumed, counters, popup state,
   battery, FPGA thresholds: one pass per display pass, as stock). Every pixel it would have drawn,
   and our overlays, go into the hash: `dry`.
2. `dry == prev` (the hash of the last pass that led to nothing): the pass drew what that pass
   drew, so the picture the stock firmware would show has not changed (same writes in the same
   order leave the same picture). **Nothing more.** This is the normal pass.
3. Else the first strip is drawn with a full redraw. The hash of a full-redraw pass is a hash of the
   whole picture. If it equals `shown` (the picture on screen), only the order of drawing differed
   (after every frame; a redraw flag set for nothing): no frame, `prev = dry`.
4. Else the frame is sent: this strip and the three others, each a full redraw, inside one push.
   `shown` = its hash. If a later strip's hash differs from the first one's (the state moved between
   two strips) the frame is marked torn and the next pass draws again.

Two constants: `STRIP_GAP_MS` 250 (a frame at the earliest that long after the one before; things
that change all the time then cost at most one frame per 250 ms) and `STRIP_BEAT_MS` 5000 (a
whole-picture hash at least that often even if no pass differed: one full pass, a frame only if the
hash differs).

Why this is complete: a frame is skipped only when a pass's writes equal the previous pass's writes
(then the stock picture cannot have changed) or when the whole-picture hash equals the one on screen.
Nothing has to be known about flags, popups, countdowns or what our overlays show. What it relies
on: (a) a full redraw gives the picture the stock firmware's incremental drawing has built up (phase
1: equal on six screens; here: the fuzz below compares against the stock path after every step);
(b) no 32-bit hash collision between two different pictures that follow each other.

### Proof by fuzzing (`fuzz.py`, emulator `tools/emu`)
Two machines, same build, same booted state: A strips off, B strips on. Random steps: panel keys
(short and held, all 20 incl. Mode / Auto / System / chords), injected keys, waits of 30 ms .. 11 s,
18 harmless commands, the emulated signal on / off. After every step both run on pass for pass until
B has nothing pending, then the picture the FPGA last got from A is compared with B's.

| Run | Steps | Differences | Firmware faults | Pushes that were not a whole picture | Steps that ended in strip mode | Pictures pushed A / B |
|---|---|---|---|---|---|---|
| final build 28886257, seeds 21-26 | 3,000 | **0** | 0 | 0 | 2,937 | 59,797 / 2,880 |
| the build before it (same hash and logic; the stub had no early exit for the no-rows pass), seeds 11-16 and 1 | 3,060 | **0** | 0 | 0 | 863 | 56,189 / 39,539 |

(Logs: `fuzz_out/seed2*.log`, `fuzz_out/batch1/`, `fuzz_out/seed1.log`.) In the first row B sent one
picture where A sent about twenty, and ended every step with A's picture.

Classes of difference found: **none in the picture.** What the runs did turn up:
- A coverage fault of the fuzz itself in the first batch: its Mode key steps left the scope screen
  and its Menus row steps switched strips off (by design), so only 863 of 3,060 steps were compared
  in strip mode. Fixed in `fuzz.py` (back to the scope within the step; Menus = Stock is left after
  three steps; B's switch is put back) and run again: the first row.
- Found before the fuzz, by the host test and by reading: the stock popup that becomes our bottom
  line needs to be taken over before the pass, not after it (`sm_take` / `sm_line`, section 1.4);
  a main loop that stops calling `decode_task` must end strip mode (`ui_ready`, 2 s).

How much the fuzz can see (`fuzz.py --mutate`, a fault put into B's set_pixel stub on purpose):
- hash never stored (stock drawing invisible to the test): caught at step 4, 8 differences in 80 steps;
- colour left out of the hash (positions only): **not caught**, 0 differences in 680 steps (seeds
  31-33). These steps never change a colour without also changing which pixels are drawn or one of
  our fills (whose colour is hashed in C).
So the fuzz finds a dirty test with a hole in what it covers, and it would find drawing that goes
around set_pixel and the two clipped writers. It does not show that the hash is fine-grained
enough; that rests on the construction (every argument of every pixel call is in it) and on
`proof_pixel.py` / the host tests, which check the hash word against a model call by call.

Not covered by the emulator: read-outs that follow measured values (no signal: they read `?`), so
"a measurement value changed" is exercised only as far as the code path, not with changing numbers.

--------------------------------------------------------------------------------------------------
## 4. The off switch that survives power-off (proposal)

The four spare settings bytes are taken (main tree `fw/fw_api.h`): 0x20001E4C theme (0..4, read as
`< THEME_COUNT`), 0x20001E4D menu style (`== 1` full), 0x20001E4E menus (`== 1` Stock, anything else
List; written as `!= 1`), 0x20001E4F meter screen (`!= 1`, and option bits from bit 2 up).

**Proposal: value 2 of the Menus byte 0x20001E4E = "List menus, drawn in strips".**
- No existing read site changes: every reader tests `== 1` / `!= 1` (decode_ui.c 2 sites,
  scope_lists.c 3 sites, in the main tree as of now), so 2 reads as List everywhere.
- Default after every install is 0 = strips off (the settings structure is zeroed at the start and
  the saved table is not taken over an install: fw_api.h at FW_SET_THEME). System > Default does
  not touch the byte, like the other three [E: `scratch_in_strips.py`, FUN_080388BC with strips on:
  still on afterwards]. Menus = Stock (1), the existing switch for "everything of ours off", is
  also strips off, and `X 1` does not override it.
- The two writers toggle with `FW_SET_MENUS != 1`, so a round trip through Stock ends at 0 (strips
  off) - on the safe side. A row "Drawing: Normal / Strips" in the System list would write 0 / 2.
- Off without a working screen, as built: Back held at power-on (safe mode: stock for this start,
  the byte stays 2); `:DECode X 0` (persistent once the scope is switched off normally; strips
  start 10 s after power-on, so a command sent before that is in time; not accepted in safe mode,
  which takes only UPDATE and REBOOT); a firmware install (byte back to 0).
- **A gap, and the one line that closes it (not built; proposed for the port):** if strips ever
  hung the scope at every start, safe mode would get it running but a normal power-off would save
  the 2 again. So safe mode should also clear the switch: where `decode_task` enters safe mode
  (`S.magic = MAGIC_SAFE`), add `if (FW_SET_MENUS == 2) FW_SET_MENUS = 0;`. "Hold Back while
  switching on" is then the off switch that needs no screen and no USB, and it survives power-off.
The workspace build implements the proposal without that line (`strip_command`, `strip_active`).
Alternative if the Menus byte should stay two-valued: bit 1 of the menu-style byte 0x20001E4D; that
needs its read sites (decode_ui.c `style_full`; scope_lists.c 4 places) changed from `== 1` to a
test of bit 0, and the theme and meter bytes are worse places (theme: a number 0..4; meter: 1 =
Stock and its option bits from bit 2 up, written as `o << 2`).

--------------------------------------------------------------------------------------------------
## 5. The stock users of the framebuffer as scratch memory

Read in the disassembly and run in the emulator by a separate pass (`scratch_users/`, its harness
and outputs are there); the constants named here were checked again in the disassembly.

The question was whether these routines could use the external flash instead of the framebuffer.
In short: their data already ends up on (or comes from) the flash drive or the flash chips; the
buffer is only where one piece is held on the way. Five of the seven hold less than 9,600 bytes at a
time and need nothing. The two that hold more (flash CRC, CSV export) only need smaller pieces, and
the `#` path needs closing. No routine has to be moved to flash-backed scratch memory.

| Function | Highest buffer offset used | Called from | Fits 9,600? | Smallest change |
|---|---|---|---|---|
| Screenshot FUN_080410A0 | 5,759 (0x1680-byte pieces, 40 of them) [E][C 0x08041148] | Save > File > Image F3; Save held 3.5 s; our `act_image` | yes | none |
| Settings load FUN_08040138 | 2,155 (0x868 + 4) [E] | start-up only (FUN_0803F250) | yes | none |
| Setup recall FUN_080403A4 | 491 (0x1EC) [E] | Save > Configure F3 (our list uses `act_recall`, same size) | yes | none |
| Setup save FUN_080409C4 | does not touch the buffer [C][E] | Save > Configure F2, our `fw_setup_save` | yes | none |
| Flash CRC FUN_0802FEA4 | **10,239**: 0x2800-byte pieces, 45 over the application, 150 over the FPGA flash [C 0x0802FEB8..0x0802FF0C] | FUN_080388BC (factory defaults): first start after every install, System > Default (and our Service list), the `:DOWNload` timer | **no, by 640 bytes** | 8 one-byte changes: piece 0x1800, counts 75 / 250 (below) |
| CSV export FUN_08023CD4 | clears **38,400**; then uses at most **11,401**: 600 samples of text at a time, written in pieces of <= 5000 [C][E] | only FUN_080242C4 (0x0802433E): Save > File > Wave F4 and our `fw_wave_save`. No SCPI path | **no** | A: 2 bytes; B: our own writer behind one `bl` (below) |
| `#` data path FUN_08020064 / 080200A8 / 08020080 | 2,559 when used as meant; **unbounded** otherwise (the append position is an unchecked u16) | the USB interrupt, for **any packet that contains `#`** (splitter FUN_0801D644, 0x0801D694); no factory unlock exists | no | 1 byte: 0x0801D699 `D1` -> `E0` (the `#` branch is never taken) |
| `:DOWNload:TXT` setter 0x0802021C, `:PRACTISE:TXT?` 0x0803B7AC | 1,651 (0x674) | SCPI nodes 123 / 120, reachable by anyone | yes | optional: their handler literals -> `scpi_noop` (0x0801E334, 0x0801E314; also `:DOWNload:STARt?` 0x0801E338, which arms a timer that ends in a factory-block write and a drive format) |

Also found: the factory-block save FUN_0804069C programs 10 KB from 0x20001E50 and so *reads* buffer
bytes 0..6,781 (never writes); `get_buffer` has 34 call sites, 17 with argument 0, all in the
functions above plus the display task and the start-up frame.

**Flash CRC, the 8 bytes** (0x1800 divides both lengths: 75 x 6,144 = 460,800, 250 x 6,144 =
1,536,000; a halved piece would need a count of 300, which does not fit the `cmp #imm8`):
0x0802FEBA `84`->`44`, 0x0802FEC6 `20`->`C0`, 0x0802FED2 `20`->`C0`, 0x0802FEDE `2D`->`4B`,
0x0802FEE8 `84`->`44`, 0x0802FEF2 `20`->`C0`, 0x0802FF00 `20`->`C0`, 0x0802FF0C `96`->`FA`.
[E] the patched routine returns the same CRC as the stock one (0x55E508C1 with the real bitstream)
and touches bytes 0..6,143 only.

**CSV export.** File `1:/waveN.csv` (name table 0x08048210, index byte 0x200002F6), created with
mode 0x0A. Header by strcat, then per piece of 600 samples: read through FUN_0803FE94 (2 discarded
reads + n reads of FIFO register 0x4B or 0x4C), `sprintf("%d,%.2f", index, (double)(float)((sample -
position) * k))` + CR LF with `k = (float)(tip V/div / 25)`, text written from buffer offset 0 in
pieces of <= 5000 with f_write + f_sync. The file, byte-exact, flat signal, 4K, CH1 (47,139 bytes,
4,011 lines, every line ends CR LF, `\t` = TAB):

```
Channel\t\t\t  :,CH1
Frequency\t\t\t  :,F=  ?
Period \t\t\t  :,T=  ?
PK-PK\t\t\t\t  :,Vpp=0.00pV
Average\t\t\t  :,V=-2.00 V
Vertical pos\t\t  :,0.00pV
Probe attenuation\t  :,10X
Voltage per ADC value:,40.00mV
Time interval\t\t  :,4.00uS
(empty line)
index,CH1_Voltage(V)
0,-2.00
...
3999,-2.00
```
8K: 95,139 bytes, `Time interval ... 2.00uS`, last line `7999,...`; CH2: `CH2`, `CH2_Voltage(V)`; a
current probe: `Ipp=`, `I=`, `Probe attenuation\t  :,0.000010V/A`, `CH1_Current(A)`. Longest line
19 characters, so the worst piece is 600 x 19 + 1 = 11,401 bytes; largest file 151,148 bytes.

- **Option A, 2 bytes:** 0x08023D47 `41`->`51` (clear 0x2580 instead of 0x9600) and 0x08023D14
  `16`->`FA` (500 samples per piece; highest text offset 9,500). [E] files identical to stock with a
  flat signal. Catch: the two discarded FIFO reads then come every 500 samples instead of every 600;
  if they consume samples on the real FPGA the file differs from line 500 on (unknown; NOTES.md line
  128 says single-register reads behave oddly).
- **Option B, one site:** the `bl` at 0x0802433E -> a writer of ours that makes the same
  FUN_0803FE94 calls and formats 300 lines per write through the stock sprintf (prototype
  `scratch_users/proto_b/csv_stream.c`, 926 bytes; needs the 4-instruction veneer for the stock
  routine that takes its value in d0, as fw_api.h already has for another one). [E] six cases (4K /
  8K, CH1 / CH2, worst case, counting FIFO, pseudo-random FIFO): file bytes, the FIFO read sequence
  and the whole 8 MB drive image identical to stock; highest buffer offset 5,700.
  How to compare: `scratch_users/exp_proto_b.py` restores one snapshot twice, runs the stock call and
  the redirected call, and compares `fatread.Fat(m.disk).read("WAVEn.CSV")` and all of `m.disk`.

**Recommendation.** Flash CRC: the 8 bytes. CSV: option B (one `bl`, same FIFO read pattern as stock,
so no open question about the FPGA; it also covers the stock menu path and our Save list at once).
`#`: the 1 byte (it also removes a way to crash the scope from USB: `*IDN?#` alone HardFaults the
stock firmware [E]) plus the three literals. Total: 8 + 1 single bytes, one 4-byte `bl`, three
literal words, about 0.9 KB of code. With these in, no stock routine writes beyond offset 9,599 that
we know of, and the guard of section 6 remains as the net for what we do not know.
Until they are in: the guard alone is correct but loses the area at every wave save and at every
start after an install.

--------------------------------------------------------------------------------------------------
## 6. The freed area

```
0x20002BD2  strip buffer, 9,600 bytes (the stock framebuffer's first 60 rows)
0x20005152  2 bytes unused (alignment)
0x20005154  head, 64 bytes: hash (written by sp_entry), magic 0x57A1F00D, prev, dry, shown, frame,
            three times, x_left, flags, generation
0x20005194  the area: FA_BYTES = 28,734 bytes, word aligned, up to 0x2000C1D1
0x2000C1D2  stock scratch buffer 1 (the stock renderer writes its first 64 bytes on every pass)
```
API (`fw/strips.h`; no user yet):
```c
uint8_t *fa_claim(uint8_t *gen);   /* the area and its generation; 0 = not ours right now */
int      fa_check(uint8_t gen);    /* 1 = what was written under `gen` is still there */
void     fa_lose(void);            /* everything in it is lost from here on (before our own code
                                      runs a stock routine that uses the buffer as scratch) */
```
A user keeps its generation, asks `fa_check` before every use and starts again when it says 0. The
area is not cleared on a new generation.

**How the patch knows that a stock scratch user ran.** All of them write from the buffer's first byte
upward (section 5), so one that goes beyond 9,600 bytes overwrites the head first: magic gone.
`strip_poll` (every display pass) then sets the head up again with the next generation; with the
head new nothing counts as shown, so the screen is drawn again. `fa_check` reads the same magic, so
a user also sees it between two display passes. Leaving strip mode for any reason and a restart
raise the generation too. No hook and no extra patch site. What must be redrawn afterwards: the
whole picture, which the stock routines ask for themselves (0x20002618) and which strip mode does
anyway when the head is new [H: "after a scratch user"].
[E] `scratch_in_strips.py`: the stock routines called with strips on, a byte pattern in the area:

| Routine | Area afterwards | Head | Picture against strips off |
|---|---|---|---|
| wave save FUN_080242C4 (CSV export) | overwritten | new generation at once (the routine ends with a display pass) | equal |
| factory defaults FUN_080388BC (flash CRC) | overwritten | magic gone; new generation at the next display pass | equal |
| image save FUN_0803C3B0 (screenshot) | kept | same generation | equal |
| setup save FUN_080409C4, setup recall FUN_080403A4 | kept | same generation | equal |

No firmware fault in any of them. (The screenshot reads the picture back from the FPGA, registers
0xA3 / 0xA4, not from the buffer, so it does not need the whole picture in RAM.)
Nothing of ours writes into the buffer while a stock routine holds it: they run inside one key or
command handler and do not call the display task while their data is in the buffer [I, from the
stock firmware itself drawing into the same buffer].
Limits: a stock write behind the strip buffer that does not pass through the head would not be seen
(none known; section 5 lists what was found, and that the one-literal scan of memory_reclaim.md does
not catch base + length overruns). Users should keep their own check on what they store.

--------------------------------------------------------------------------------------------------
## 7. What is proven, and how to run it

Workspace build (`../ws`): id 28886257, app crc32 0xcb4e63c1, package `ws/fw/build/HDS2202S_decode.upp`.
It is a 2c build with strips, not the main tree's state: **not for the scope as it is now** (the
meter screen is missing).

| Check | Command (python = `%USERPROFILE%\re-tools\pyenv\Scripts\python.exe`) | Result |
|---|---|---|
| Build: stock bytes at the two new sites, set_pixel's 56 stock bytes against sp_entry's copy, CRC of the display task's tail | `python ws/tools/build_patch.py` | built |
| Package: every changed byte is in a patch region or at a known site | `python ws/tools/check_package.py` | all ok |
| Stack of the patch | `python ws/tools/stack_check.py` | worst 504 of 520 (unchanged); `strip_step` 464, `strip_poll` 24 |
| Host tests | gcc lines at the top of `ws/fw/test/test_ui.c`, `test_menu.c`, `test_analyze.c` | all passed (test_ui section 28 = strip mode; test_menu: 302 cases as 8 strips, 4 strips and the pass that draws nothing) |
| The patched set_pixel = the stock one for every other pointer; strips draw the stock pixels; hash word | `python ws/emu/proof_pixel.py` | 200 checks passed |
| The dirty test misses nothing | `python phase2/fuzz.py --seed N --steps N` | 3,000 steps on this build + 3,060 on the one before: 0 differences, 0 faults (section 3) |
| `X 6` / `X 7` still work | `python phase2/x67_check.py 6` (or `7`) | both: every pass of the run shows the picture of an untouched machine, no odd push, the run ends by itself, stock drawing afterwards, `sf=` / `sp=` in the report (0 here: emulated time stands still inside a pass) |
| Strips off = the 2c build | `python phase2/off_proof.py --seed N --steps N` | 700 steps (seeds 5, 6), 13,053 pictures: against the same image with the two sites put back to the stock bytes, equal pictures, FPGA registers, picture counts and RAM below the stack (but for the 4 bytes of the image CRC); against the installed 2c build, equal pictures, registers and counts. 0 differences, 0 faults |
| Stock scratch users with strips on | `python phase2/scratch_in_strips.py` | 5 routines, 0 wrong (table in section 6) |
| The port scripts give the workspace | `port/apply_fw.py` + `apply_tests.py` on a copy of `fw/build/step3_base`, + the 4 new files | every file identical to `ws` |

`fuzz.py`, `off_proof.py`, `rates.py` and `scratch_in_strips.py` take `--image PATH`: after the port
they are to be run on the main tree's image (they only read it).

### Main-loop rate, strips against stock (`rates.py`)
The emulator does not count time, so this is a count of executed instructions per main-loop pass
(plain scope screen, median of 40 passes), scaled with the one device figure there is: an X 7 frame
= 190 ms (phase 1) = 14.9 M instructions here, so 12.7 ns per instruction.

| Acquisition | Drawing | Instructions per pass | Passes per second | Against stock |
|---|---|---|---|---|
| stopped | stock | 2,275,088 | 34.5 | 1.00 |
| stopped | strips, picture unchanged | 2,159,958 | 36.3 | **1.05** |
| running | stock | 2,272,384 | 34.5 | 1.00 |
| running | strips, picture unchanged | 2,157,254 | 36.4 | **1.05** |

A pass that draws a frame costs 17.1 M instructions = 218 ms (7.5 stock passes: four full redraws
and the sending), the pass after it 36 ms (the first strip once more, to see that nothing moved).

| The picture changes every | Passes per second | Against stock |
|---|---|---|
| all the time (a frame 250 ms after the one before has ended: every 468 ms, 2.1 frames a second) | 21.6 | **0.63** |
| 500 ms | 21.9 | 0.63 |
| 1 s | 29.1 | 0.84 |
| 2 s | 32.7 | 0.95 |
| 5 s | 34.9 | 1.01 |

Reading it:
- Strips do not make the main loop faster: the stock renderer still runs once per pass (that is
  what keeps the stock cadence and makes the hash complete). The gain is the memory. An unchanged
  picture costs about the same as stock; every changed picture costs about 0.2 s in which the main
  loop does nothing else (keys, decode, USB commands wait that long; the watchdog is fed per strip).
- **Acquisition restarts per second: not measurable here.** `arms.py` counts the firmware's writes
  to the registers that start or re-arm a capture (0x03, 0x10, 0x11, 0x30) with the acquisition
  running, signal off and on: none in 200 passes, in both modes [E]. Either the FPGA restarts by
  itself in Auto sweep or the emulated FPGA never shows the state in which the firmware re-arms; the
  emulator has no capture timing, so it cannot say which. What the main loop does per capture
  (status, read-outs, our decode and hunt, which re-arms 2-9 times a second on the device) follows
  the pass rate above. With a live signal the trigger status and the read-outs change the picture,
  so which row of the second table applies has to be measured on the scope (the `:DECode?` report
  could carry frames drawn and passes per second; not built).
- Reliability: the ratios of the first table are ratios of instruction counts, and instructions
  are not equally long on the device (FPGA bus writes, flash wait states). Cross-check: the same
  scale gives a stock pass of 29 ms where the device has about 38 ms (26 passes a second), so
  absolute times are good to about 25 %, the ratios of the first table to about +-0.1; the second
  table depends on the 190 ms frame, which is a device measurement.
- If the rate with a busy picture matters more than the update rate of the picture: a longer
  `STRIP_GAP_MS` (500 ms: about 0.77 of stock at 1.4 frames a second). If the idle rate should rise above stock: run the
  renderer for the hash only every k-th pass (the rest of a pass is about 0.4 M instructions, so
  about 1.6x at k = 2, 2.5x at k = 4); that gives up the stock cadence of the renderer's own work
  (battery mean, measurement refresh, the thresholds it writes) and is not built.

--------------------------------------------------------------------------------------------------
## 8. Port list for the main tree

Mechanical:
```
python port/apply_fw.py    fw  tools  --report     (changes nothing: says which edits fit)
python port/apply_tests.py fw/test    --report
python port/apply_fw.py    fw  tools               (stops at the first text that is not there once)
python port/apply_tests.py fw/test
copy ../ws/fw/strip.h strip_pixel.S strips.c strips.h  ->  fw/
```
Every edit is exact old text -> new text. Applied to `fw/build/step3_base` they give the workspace,
byte for byte.

**Rehearsed on a copy of the main tree** (sources as of 2026-12-01 09:20, with meter.c; the copy and
its build were in the session's scratch folder, the main tree was only read): all 33 edits fit
without a hand edit; the copy builds; its three host tests pass (the main tree's own sections and
the strip ones); check_package: no failure; stack_check: worst 504 of 520. The two images are kept
in `rehearsal/` (`main_plus_strips.bin`, and `main_reference.bin` = the same sources without the
port), with the emulator proofs run on them in `rehearsal/out/`: fuzz 1,600 steps
(seeds 41-44; 1,258 of them ended in strip mode) with 0 differences, 0 faults, 0 odd pushes;
`off_proof.py --ref rehearsal/main_reference.bin` 300 steps with 0 differences; `scratch_in_strips.py`
5 routines, 0 wrong; `x67_check.py 7` passed. (Rehearsal image: build id 28887668, app crc32
0x5c2aed42. It is evidence for the port, not a build to install: the port itself is to be made and
built in the main tree.)
`rehearsal/port.diff` is the whole port as one diff against that copy (16 files, 1,406 lines), for
reading before it is applied. If the main tree has changed again by the time of the port,
`--report` shows what no longer fits.

New files: `strip.h`, `strip_pixel.S`, `strips.c`, `strips.h`.

| File | Change |
|---|---|
| `fw/fw_api.h` | `FW_FB`, `fw_render_scope`, `FW_REDRAW_ALL`, `fw_wdt_kick`, `FB_PORT` |
| `fw/menu.c` | `menu_fill`: `#include "strip.h"`, `strip_mix`, clip with `strip_view` (`menu.h`: a comment) |
| `fw/scope_lists.c`, `.h` | new `sm_take`, `sm_line` (the two halves of `sm_frame` for strips) |
| `fw/decode_ui.c` | includes; `S.sum` becomes a union with `strip_t[4]`; macro `FAR`; `strip_reset()` in `ensure_init` and in the restart branch of `decode_task`; `panel`: clip + hash; `overlay_flush` split into `draw_ours` (returns y) and the hook, which returns early while `strip_owns()` (the main tree's `meter_draw` branch goes into `draw_ours` with the rest, unchanged); new `ui_magic`, `ui_ready`, `ui_draw`, `ui_take`, `ui_strip_t`; report: ` sf=a/b sp=c/d` before ` build=`; command `X <n>` -> `strip_command` |
| `fw/link.ld` | `.text4`: `*strips.o(.text* .rodata*)`, `*strip_pixel.o(.text*)`, `*(.text4*)` |
| `tools/build_patch.py` | sources `strips.c`, `strip_pixel.S`; site 5c `PIXEL_SITE` 0x08033774 with the check of the stock body and of sp_entry's copy; site 5d `RENDER_SITE` 0x08018604 with `TASK_TAIL` (CRC 0x4EA427AA of the display task's bytes 0x080185F6..0x0801863F, the two hooked calls zeroed) and `STRIP_SITES` |
| `tools/check_package.py` | `SITES` += (0x08033774, 4), (0x08018604, 4) |
| `tools/stack_check.py` | compile `strips`; roots `strip_poll`, `strip_step` |
| `fw/test/test_ui.c`, `test_menu.c` | fake framebuffer / head / renderer / picture port, `strips.c` included, section 28 (strip mode), the strip block of test_menu |

Patch sites: 20 (2c) + 2 = 22.

| | Flash regions 1 / 2 / 3 / 4, bytes | Free | RAM |
|---|---|---|---|
| 2c base | 12,744 / 9,188 / 2,172 / 19,776 | 320 / 888 / 3,932 / 20,224 | 534 of 536 |
| workspace (2c + strips) | 12,716 / 9,188 / 2,344 / 21,804 | 348 / 888 / 3,760 / 18,196 | 536 of 536 |
| main tree copy, unchanged | 12,820 / 9,188 / 2,172 / 29,980 | 244 / 888 / 3,932 / 10,020 | 534 of 536 |
| main tree copy + strips (the rehearsal) | 12,780 / 9,188 / 2,344 / 32,020 | 284 / 888 / 3,760 / 7,980 | **536 of 536** |

The port costs 2 bytes of RAM (`strip_st`, `fa_gen_`) and about 2.2 KB of flash; RAM is then full
(the next byte anyone needs has to come out of the freed area or the state block).
meter.c has a direct writer of its own (`mm_reading`, the large digits). It needs no clipping: it
runs in multimeter mode only, `draw_ours` reaches `meter_draw` only under `FW_MODE == MODE_DMM`, and
strip pointers exist only in scope mode. (A one-line guard, if wanted: `meter_draw` returns 0 for
an odd pointer.)
Not part of the port list yet (section 5): the 8 + 1 bytes, the CSV `bl` and the three literals for
the scratch users; the settings row for the switch.

--------------------------------------------------------------------------------------------------
## 9. Not verified, open

- Nothing of phase 2 has run on the scope. On the device phase 1 proved: strips give the stock
  picture, the FPGA accepts the renderer's register traffic inside a push, X 7 frame 190 ms.
- New relative to phase 1 and untested on hardware: the renderer call replaced (0x08018604); nested
  display passes drawn in strips; no stock pass into the whole buffer any more; the hash word write
  in set_pixel's strip path; frames only on change (the FPGA keeps the last picture: experiment X 1 of
  the earlier series).
- With a live signal: how often the picture really changes (trigger state, measurement read-outs,
  counter) decides how many frames are drawn; `STRIP_GAP_MS` bounds it. The emulator has no signal.
- **The palette.** The colours are FPGA registers 0xC0..0xCC, written by `decode_task` on every
  pass (a theme) or by the stock firmware (start, Auto key); they are not in the picture bytes and
  so not in the hash. If the FPGA looks colours up when it shows the picture, nothing is missing.
  If it does so when a picture is pushed, a theme change with strips on would show only with the
  next frame. Not known; the emulator cannot tell. Device test: change the theme with strips on and
  an unchanging screen. If the colours do not follow at once: in `ui_draw` add
  `strip_mix(fb, 0x54480000u + theme(), 0)` and write the theme's registers there on the pass that
  draws nothing (pointer == `FW_FB + STRIP_TAG_DRY`), so every frame is pushed after them.
- A torn frame (state moved between two strips) is drawn again on the next pass; seen in phase 1's
  emulation (1 of 94 frames), not observed on the device.
- The stock stack: the renderer keeps its stock depth; `strip_step` runs our overlays 32 bytes
  deeper than the 2c flush hook does, from the same frame of the display task (stack_check: 464
  against 432 bytes of ours; the deepest chain of the patch is still decode_task's 504, limit 520).
- Hash collisions: 2^-32 per changed picture; the 5 s whole-picture hash does not help against a
  collision (same hash), only against a missed pass.
--------------------------------------------------------------------------------------------------
## 10. Step 4: the port into the main tree (2026-12-01)

Strips are in the main tree now (`fw/`, `tools/`): build 28892151, package `fw/build/step4/Scope.upp`
(with the image, map and elf the proofs ran on). The decisions, every stock byte changed, the test
and emulation results and the device test plan are in `analysis/ui_menu_ledger.md`, "Step 4: strips".
Sections 1-9 above describe the groundwork; what the port added or changed against them:

- the switch as the System list's row "Screen memory" (Full / Strips), and safe mode clears it (section 4's gap is closed);
- the three stock scratch users of section 5 are done: `fw/wave_csv.c` behind the export's one call
  (stock routine with strips off), the 8 bytes of the flash CRC, the 1 byte for '#';
- the theme is part of the frame hash and its registers are written before a frame (section 9's open point);
- the report's ` st=` field (strips draw / generation / frames / ms of the last frame / passes);
- the rate table of section 7 was too pessimistic in its first row (corrected there);
- `port/apply_*.py` and `rehearsal/` describe the rehearsed port only: the main tree is the reference now.

The proofs of the port, all on the step 4 image (outputs in `step4/`):

| Script | What | Result |
|---|---|---|
| `../ws/emu/proof_pixel.py --image` | the patched set_pixel against the stock one | 200 checks passed (`pixel_proof.txt`) |
| `fuzz4.py` | strips on against the same image with strips that can never start, same settings; picture after every step; a byte pattern kept in the freed area | 3,300 steps: 0 picture differences, 0 silent writes into the area, 0 firmware faults (`fuzz_seed101..106.log`) |
| `fuzz4.py --mutate` | the fuzz notices a hash that is never stored and a write into the area | 9 differences / 8 of 8 writes in 60 steps (`mutations/`) |
| `modes4.py` | every round trip scope -> multimeter -> generator -> scope, from every list, compared after each key | 112 round trips, 760 keys, 0 wrong (`modes4.txt`) |
| `off4.py` | strips off against the installed build 28890337: picture, every FPGA register write, RAM | 440 steps, 0 differences (`off4_seed1.txt`, `off4_seed2.txt`; the bytes left out are explained by `off4_explain.py`, `off4_explain2.py`; `first_run/` is the run that found the three uninitialised stock bytes) |
| `safe4.py` | Back held at power-on with Strips saved; then safe mode against the installed build's safe mode | all checks ok; 300 steps, 0 differences (`safe4.txt`) |
| `csv_proof.py` | the wave file against the installed build's, strips off and on | 6 cases, 0 wrong (`csv_proof.txt`) |
| `static4.py` | the flash CRC against zlib and against the checksum the scope showed; packets with '#' | 0 wrong; About will show b0aab047 (`static4.txt`, `about_step4.png`) |
| `scratch_in_strips.py`, `x67_check.py`, `rates.py --image` | the stock scratch routines with strips on; `X 6` / `X 7`; instruction counts | 5 routines 0 wrong, the area kept in all; both runs right; `rates.txt` |

`emu2.py` has the paths (`STEP4`, `INSTALLED`) and `never_strips()`; `crc_explore.py` is the look at
when the CRC routine runs.
--------------------------------------------------------------------------------------------------
## 11. Step 11: keys while strips draw (2026-12-01)

A pass that sends a frame takes about a quarter of a second, and the stock key task only runs once
per pass: keys over USB overwrote each other in its one slot, and panel taps inside a frame were
never seen. `fw/strips.c` now queues such keys, looks at the key matrix between the strips, and
starts no frame while keys keep coming (`analysis/ui_menu_ledger.md`, "Step 11"). `keys11.py`
measures it (each renderer pass of a frame is given 60 ms of emulated time): `step11/keys_before.txt`
(build 28916050) and `step11/keys_after.txt` (build 28918724); the fuzz of this step is
`step11/fuzz_seed5*.log` (`fuzz4.py --no-area`, because the freed area has users now).
