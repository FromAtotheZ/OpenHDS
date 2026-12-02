# Memory reclaim study: how much more RAM and flash can the patch get

Stock app V2.5.1 (`extracted/mcu_app.bin`, 458,684 B at 0x0800C800), static analysis only, 2026-12-01.
Nothing was run on the scope and no firmware was built or changed.

Evidence marks: **[S]** = shown by a scan of the whole image (scripts in `analysis/memscan/`, section 9),
**[C]** = read in the disassembly or decompilation at the address given, **[I]** = inferred, not proven.

---------------------------------------------------------------------------------------------------------
## 0. Bottom line

### RAM (64 KB, the stock firmware has all of it allocated: no heap, no gap, a stack that is too small)

| Class | What | Bytes | Survives a main-loop pass |
|---|---|---|---|
| **Safe now** (no stock patch) | USB mass-storage sector buffer 0x2000E8D4-0x2000F8D3, while the USB identity is SCPI (0x20001DC5 == 1) | **4,096** | yes |
| | FatFs volume window (`FATFS.win`, 0x2000C80C-0x2000D80B), invalidate after use | 4,096 | no (any stock file operation reloads it) |
| | scratch buffers 1 + 2 (0x2000C1D2-0x2000C6B7) | 1,254 | until the next SCPI wave query, CSV export, reference or calibration operation |
| | the framebuffer itself, inside one main-loop step, then zero it and flag a full redraw (what the stock CSV export and screenshot do) | 38,400 | no |
| | (already used: the FIL object 0x2000D80C, 4,132) | | no |
| **Safe with small stock patches** | SCPI command tree moved to a prebuilt flash copy: 0x20000D6C-0x2000193B | **3,024** | yes |
| | time/div tables moved to flash: 0x20001A18-0x20001BDF | 456 | yes |
| **Possible but risky** | framebuffer rendered in strips | up to about 28,000 | yes |
| | never-written pieces of .data | 557 in 18 pieces | yes |
| | RAM only used in generator mode (preview trace 0x20002B0A, 200 B; state 0x2000280C, about 240 B) | about 440 | yes |
| | stack headroom | **0** (see section 3: the stock stack is already too small) | |

Persistent RAM for the patch therefore goes from 536 B to **4,632 B without touching stock code**, and to
about **8,100 B** with the two table moves.

### Flash (free now: 584 + 888 + 4,156 + 31,564 B)

| Class | What | Bytes |
|---|---|---|
| **Safe now** (build script only, same assumptions the installed patch already relies on) | string pool, strings of the 7 other languages, after moving the 154 English strings together: 0x08077886-0x0807A8F8 in one piece, plus 5 pieces | 12,402 + 4,995 - 1,736 for the moved strings = **about 15,660** |
| | the two CJK code-point lists inside that pool, except 4 zero bytes at the start of each (the pieces become 12,402 + 2,708 + 1,600 B, separated only by those 4-byte terminators) | +1,980 |
| | 14-px glyphs of the 2-byte characters 2..112 (0x08063FE3-0x08064C76) | 3,219 |
| | end of the application slot 0x0807C7BC-0x0807CFFF (image length is pinned in `tools/check_package.py`) | 2,116 |
| **Safe with small stock patches or an accepted feature loss** | the 7 non-English pointer tables (language forced to English, about 6 sites) | 5,264 |
| | generator table AmpALT 0x0806EB34-0x08076B33, directly after region 4 (the arbitrary waveforms then play and preview garbage; nothing to repoint) | 32,768 |
| **Possible but risky** | generator mode code (63 functions) | about 15,800 |
| | multimeter big font, glyphs that are never drawn (font 5, 46,176 B) | not determined |
| | dead stock code: replaced SCPI setters 540 B, Wave Calc 1,222 B, factory TXT commands 1,324 B, all in small pieces | about 3,100 |

Safe now: about **23 KB**. With the feature trades: about **61 KB**.

---------------------------------------------------------------------------------------------------------
## 1. Method and its limits

1. **Code map** (`rd.py`): recursive descent from the vector table, the two scatter-load handlers, every
   code pointer in a literal pool, in the read-only pointer tables and in the decompressed .data image.
   Result: 81,728 instructions, 1,250 functions, 218,924 code bytes; highest instruction 0x08047538. Ghidra
   has 1,241 functions: 8 of its "functions" are strings ("1/4" at 0x0802D0A4 ...), 23 of mine are table
   targets it missed. Jump tables (`tbb`/`tbh`) are followed. [S]
2. **Exact disassembly** (`mkelf.py`): the image wrapped in an ELF with `$t`/`$d` mapping symbols from
   step 1, disassembled by `arm-none-eabi-objdump`, so literal pools never desynchronise the decode.
3. **Constant propagation per function** (`scan.py`): over the control-flow graph, registers hold a
   constant, "constant base + unknown index", "word loaded from a constant address" or unknown. Recorded:
   every load / store through a constant or indexed base (address, size, read / write), every constant
   that reaches a register, the register arguments at every call, pointer values stored, the stack pointer
   at every instruction. Result: **6,769 accesses with a constant address, 1,240 distinct RAM addresses**. [S]
4. **Pointer words in data**: every aligned word of the image outside code and of the .data image that
   lies in RAM or in the image.
5. **Taint** (`taint.py`): a buffer pointer (result of `get_buffer(n)` or a literal) followed through
   registers, stack slots, register and stack arguments and resolved indirect calls.
6. **Call graph and stack** (`stack.py`, `reach.py`): direct calls, tail calls, and the 111 indirect call
   sites resolved from the table each one loads from (menu tables 0x0804805C / 0x08048968 / 0x080489EC,
   the per-mode pointer words 0x080480E0-0x080481DC, the SCPI tree, the USB callback tables in .data, the
   printf output callbacks).

The code is compiled without optimisation (every global is reached through its own literal, values are
reloaded for each use), which makes steps 3 and 5 unusually complete. Where a proof is still incomplete:

- a pointer passed to a callee is only followed by the taint pass, not by the address scan; the size of
  an object is the distance to the next referenced address unless stated otherwise;
- an index is never bounded, so "nothing reaches into the next object" is shown only where the code that
  indexes was read;
- the taint pass loses a pointer that is stored with `strd` / `stm` or kept in memory it does not model;
  it under-reports (16 of the 30 direct callers of `set_pixel` were reached by it), so its "nobody else
  writes" results are backed by a second, independent search where they matter (5.2);
- runtime-built strings were not followed.

---------------------------------------------------------------------------------------------------------
## 2. RAM map of the stock firmware

Start-up [C 0x0800C930, 0x0800D8A8, table 0x0807C4F0]: `__main` loads SP = 0x2000FDE8 (vector word 0), then
`__scatterload` runs two entries: decompress 0x0807C510 -> 0x20000000, 0x834 B (handler 0x0800DCCE), and
zero 0x20000834, 0xF5B4 B (handler 0x08026DA4), i.e. up to 0x2000FDE8. The build uses Keil's microlib start-up;
there is **no heap**: no `malloc`, no heap symbols, and the highest .bss object ends at 0x2000F9E8 [S], exactly
0x400 below the initial SP. Live vectors: SysTick 0x0801FFBA, USBD_LP 0x08021DEC, USART0 0x08021C84,
USART1 0x08021D08; the fault handlers are `b .`.

| Range | Size | What | Used when | Ev. |
|---|---|---|---|---|
| 0x20000000-0x20000833 | 2,100 | .data: scalars; USB library callbacks 0x20000020-5F; font pointer table 0x2000049C (8); code-list pointers 0x20000528-37; "LCD buffer free" flag 0x20000538; MSC descriptors and class callbacks 0x20000546-0x2000060B; SCPI-identity descriptors and callbacks 0x20000620-0x200006F3; generator wave-name tables 0x20000778 (68 B) and 0x200007C8 (72 B) | always | S |
| 0x20000834-0x200009EB | 440 | SCPI command queue, 10 records of 0x2C | SCPI (USB, USART0) | S, I |
| 0x200009EC-0x20000B17 | 300 | SCPI lexer text 0x200009EC (245), argument 0x20000AE1 (34), flags | SCPI | S |
| 0x20000B18-0x20000C31 | 282 | SCPI reply / block header buffer (252) and state | SCPI | S |
| 0x20000C32-0x20000D6B | 314 | USART0 receive line, filled by the USART0 interrupt 0x08021C84 | serial console | S |
| 0x20000D6C-0x2000154B | 2,016 | **SCPI tree nodes**, 126 x 16 B {name, query, setter, child list} | built once, then read | C |
| 0x2000154C-0x2000193B | 1,008 | **SCPI child lists**, 126 x 8 B {node index, next} | built once, then read | C |
| 0x2000193C-0x20001A17 | 220 | multimeter state; 0x20001988 (96 B) is the USART1 (DMM board) receive buffer, filled by the USART1 interrupt | DMM | S, I |
| 0x20001A18-0x20001B47 | 304 | **time/div values**, 38 doubles | built by 0x08020784, then read | S |
| 0x20001B48-0x20001BDF | 152 | **time/div texts**, 38 pointers | same | S |
| 0x20001BE0-0x20001C5F | 128 | acquisition window state | scope | S |
| 0x20001C60-0x200024C7 | 2,152 | settings structure (saved as table.bin) | always | notes |
| 0x200024C8-0x2000260F | 328 | SCPI answer strings (sprintf targets), 0x20002548 (200 B, only 0x080465C8) | SCPI | S |
| 0x20002610-0x20002927 | 792 | UI region records (12 B each, with redraw flags), soft-key records | always | S |
| 0x20002928-0x20002B09 | 482 | reference-waveform header and file name (144), About lines 4 x 50, DMM reading strings | on demand | S |
| 0x20002B0A-0x20002BD1 | 200 | generator preview trace (only 0x080312F8) | generator mode | S |
| **0x20002BD2-0x2000C1D1** | **38,400** | **the framebuffer**, 320 x 240 x 4 bpp. The only one. | always; also the stock scratch buffer (5.2) | S |
| 0x2000C1D2-0x2000C42D | 604 | scratch buffer 1 = `get_buffer(1)` | SCPI screen data, CSV export chunk, reference save / load / upload, calibration histogram | S |
| 0x2000C42E-0x2000C6B7 | 650 | scratch buffer 2 = `get_buffer(2)` | only 0x0801C380 (SCPI wave header) | S |
| 0x2000C6B8-0x2000C7DB | 292 | name-compare and number text buffers, current menu 0x2000C76C, menu sub-pages, key state | always | S |
| 0x2000C7DC-0x2000D80B | 4,144 | FatFs `FATFS` of drive `1:` (48 B + 4 KB window) | every file operation | notes |
| 0x2000D80C-0x2000E82F | 4,132 | FatFs `FIL`, the only file object (36 B + 4 KB buffer) | between f_open and f_close | notes |
| 0x2000E830-0x2000E8D3 | 164 | flash parameter shadow, TXT-download state, number text 0x2000E854 (45), USB SCPI packet 0x2000E881 (65), MSC command state | | S |
| **0x2000E8D4-0x2000F8D3** | **4,096** | **USB mass-storage sector buffer**, only 0x0803F640 | only in USB drive mode | S |
| 0x2000F8D4-0x2000F907 | 52 | mass-storage transfer state | USB drive mode | S |
| 0x2000F908-0x2000F9E7 | 224 | multimeter / generator texts and flags (FW_GEN_TABLE_OK 0x2000F9CC), text renderer word 0x2000F9E4 | DMM, generator | S |
| 0x2000F9E8-0x2000FDE7 | 1,024 | stack | | S |
| 0x2000FDE8-0x2000FFFF | 536 | not referenced by the stock image (the only words 0x2000FDE8 are the two SP words) -> patch | | S |

Tables built at start: the SCPI tree (`FUN_0801D7B8`, one caller, 0x0801E3D0) and the time/div tables
(`FUN_08020784`, callers 0x08027B9C and 0x08027C68). There are no reference-waveform or CSV buffers of their
own: references live in the FPGA (upload through buffer 1), the CSV export formats into the framebuffer.

---------------------------------------------------------------------------------------------------------
## 3. The stack: reserved 1,024 B, needed more

Frames are exact (the stack pointer was tracked through every `push`, `sub sp`, `vpush`; no function does
stack arithmetic the scan could not follow). Deepest chains, bytes below the initial SP [S]:

| Path | Depth |
|---|---|
| key task -> scope key handler 0x0803E4C4 -> 0x0802D510 -> 0x0802DC20 -> 0x08023A2C -> 0x08023804 -> 0x08023344 -> **0x0803D3A8** -> 0x0803D460 (volts/div change: 0x0803D3A8 copies two 256-byte tables to its frame, 528 B) | **816** |
| SCPI task 0x0801C4AC -> dispatcher 0x08019F80 -> 0x0801C374 -> the same chain | **832** |
| calibration task 0x0802FBA0 -> 0x0803E894 -> 0x08010C30 -> 0x0802FAA4 -> 0x080400B0 (frame 552) | 776 |
| generator mode: display 0x0801858C -> 0x0802CAF4 ... 0x0803243C (frame 456) -> float formatting | 776 |
| SysTick 0x0801FFBA | 52 |
| USB interrupt 0x08021DEC, without the class callback | 124 |
| ... its SCPI data-out callback 0x080301E4: by the call graph (through the command splitter 0x0801D644; the plain enqueue path was not separated out) | up to 384 |
| ... the same for a packet starting with "DMM" (0x08012D78 calls the UART printf 0x08021F7E, frame 280) | 624 |
| factory `:PRACTISE:TXT?` 0x0803B7AC (a FIL on the stack, frame 4,184) / `:DOWNload:TXT` 0x0802021C (frame 1,672) | 4,680 / 2,256 |

An interrupt adds its exception frame: 32 B, or 104 B once floating-point code has run (the firmware uses
the FPU; default lazy stacking assumed [I]). So in scope mode a command packet that arrives during a
volts/div change needs 816 + 104 + (somewhere between 124 and about 500) = **about 1,050 to 1,400 B: more
than the 1,024 reserved**. USB start-of-frame interrupts are enabled (USBD_CTL = 0x9F00), so an interrupt
during a volts/div change is the normal case with a host connected; that one still fits (816 + 104 + under
100). The overflow runs into 0x2000F908-0x2000F9E7, which holds multimeter and generator state and one
word of the text renderer, so it goes unnoticed. The two factory commands overflow by 1.2 and 3.6 KB,
through the mass-storage buffer.

How solid: frames and direct calls are exact; which chain is actually taken was checked by reading only
for the first row (ADC gain over the serial link, the path the LS model uses). Interrupt priorities and
nesting were not determined. The estimate can be too high by a path that never occurs, not too low.

Consequences: **no stack can be given to the patch**; the patch block above the initial SP is the one place
an overflow cannot reach; the patch's own budget of 520 B at main-loop level is no worse than the stock
chains (496 against 816); the top of the mass-storage buffer (it ends 276 B below the stack) can be hit by
the deepest overflows, so data that must survive belongs at its low end.

---------------------------------------------------------------------------------------------------------
## 4. RAM the patch could take, in order of safety

### (a) Bytes no stock instruction touches
Only the 536 B the patch already has. .bss is packed without holes: the only provably untouched bytes
are 32 B of the SCPI arrays (124 `add_node` calls [S] fill nodes 1..124 of 126 and list entries 1..124:
node slot 125 at 0x2000153C, list entries 0 and 125 at 0x2000154C and 0x20001934) and alignment bytes.
Longer "gaps" in the scan are the tails of text buffers whose length was not proven.

### (b) Buffers that are idle while patch code runs

| Buffer | Bytes | Proof | If the assumption is wrong | Survives a pass |
|---|---|---|---|---|
| **Mass-storage sector buffer** 0x2000E8D4 | 4,096 | one literal in the image holds the address (0x0803FA5C), all 7 loads are in `FUN_0803F640` [S]; that function's only caller is 0x0803DD10, whose only reference is the word 0x20000608 in .data [S]: the data handler of the mass-storage device object 0x20000568-0x2000060B (descriptors at +0x88, class callbacks at +0x94), the object that only `FUN_08021E8C` (drive identity) hands to the USB library; the SCPI identity uses the separate object 0x20000650 with its own callbacks (`FUN_08021DF4`) [S for the objects and their single users; I that the library calls only through the registered object] | patch data and a sector in transit overwrite each other: a corrupted file on the drive if the patch writes while the host is writing. Rule: use it only while 0x20001DC5 == 1, treat the content as lost when it was 0 | **yes** |
| FatFs window `FATFS.win` 0x2000C80C | 4,096 | FATFS is referenced from 2 literals (mount 0x08015500, 0x08015594) and passed into FatFs; no FatFs function is reachable from an interrupt [S] | FatFs trusts a cached FAT / directory sector that is no longer there: directory damage. Rule: before use require `wflag` (+4) == 0, afterwards set `winsect` (+0x2C) = 0xFFFFFFFF, which is what FatFs itself does before a mount check (offsets from the R0.10 layout and the 48-byte header [I]) | no |
| FIL 0x2000D80C | 4,132 | in use by the patch today (fw_api.h) | | no |
| Scratch buffers 1 and 2, 0x2000C1D2 | 1,254 | reached only through `get_buffer(1/2)`; 11 callers, all on-demand operations (list in section 2) [S] | a stock operation overwrites patch data or the reverse; nothing persistent is kept there by the stock code [C for 0x0801C380, 0x080410A0; I for the rest] | until one of those operations runs |
| **Framebuffer** 0x20002BD2 | 38,400 | the stock code itself uses it as scratch between two frames: CSV export `FUN_08023CD4` (clears all 38,400 B and formats text there), screenshot `FUN_080410A0` (5,760-byte chunks), flash CRC `FUN_0802FEA4`, settings load / setup recall `FUN_08040138` / `FUN_080403A4` [C]. The display task runs in the same loop, never in an interrupt | garbage pixels until the next full redraw. Rule: inside one main-loop step only; afterwards clear to 0 and set 0x20002618 = 1 (`fw_redraw_wave`) plus the menu redraw flags, as the screenshot does before it calls the display task | no |

Do **not** borrow the framebuffer through the stock lock flag 0x20000538 (0 = the display task neither
renders nor flushes). It belongs to the `:DOWNload:TXT` state machine `FUN_08020134`: whenever its counter
0x2000053C is non-zero that machine ends by writing the factory block to flash and applying the factory
defaults (`FUN_08040730`, `FUN_080388BC`) [C 0x08020134]. Using the buffer inside one step needs no lock.

### (c) Stack headroom
None, see section 3.

### (d) With stock code patched
See section 5; the ranked list is 5.7.

---------------------------------------------------------------------------------------------------------
## 5. Can the stock firmware do what it does today with less RAM?

### 5.1 Constant data kept in RAM

| Data | Bytes | Written by | Addressed through | To move it to flash |
|---|---|---|---|---|
| SCPI tree, 0x20000D6C and 0x2000154C | 3,024 | only `add_node` 0x08028474 [S]; never after start-up | 5 literal words: readers 0x08012F7C (`FUN_08012F1C`) and 0x08019FFC (dispatcher), builder 0x0801DBB0, `add_node` 0x08028560 and 0x0802856C; all other accesses are base + offset or follow pointers stored in the nodes | see 5.4 |
| time/div doubles 0x20001A18, texts 0x20001B48 | 456 | only `FUN_08020784` [S] | 9 + 6 literal words (0x0800E84C, 0x0800EA44, 0x0800EB04, 0x0801010C, 0x08020768, 0x08020C1C, 0x08020EA8, 0x08027C60, 0x0802803C; 0x0800FED8, 0x0801A950, 0x0801AB78, 0x08020EB8, 0x0803B1F0, 0x0803B308) | a 456-byte table in flash, the 12 literals outside the builder repointed, the stores in the builder removed or its own 3 literals pointed at scratch (it also sets the index bytes 0x20000108-0x20000116, which stay). The contents depend on the model checks `FUN_08016C90` / `FUN_08016CC0`, so they must be computed for HDS2202S_LS; without a RAM dump that means re-running the builder's arithmetic offline |
| .data objects that are never written | 557 in 18 pieces of 12 to 72 B | nobody [S, constant addresses only] | one or a few literals each | the largest: generator name tables 0x20000778 (68) and 0x200007C8 (72), USB callback table 0x20000020 (52), descriptor pointers. Too fragmented to be worth 18 literal patches |
| scatter-load lists | 0 | | | the region table is in flash (0x0807C4F0) and nothing is copied to RAM for it |

Other language data costs no RAM: the string and glyph tables are read from flash.

### 5.2 The framebuffer (38,400 B, 59 % of RAM)

**How many**: one. The address 0x20002BD2 exists once in the image (literal 0x0802EB4C inside `get_buffer`,
0x0802EB2C) [S]. There is no back buffer, no snapshot buffer, no popup save area.

**(a) Who writes into it.** Only 9 functions call `get_buffer(0)` [S]:

| Function | Use |
|---|---|
| 0x0801858C display task | passes the pointer to the mode's renderer (0x0803EB9C scope, 0x0802CAF4 generator, 0x0803DEA8 multimeter), then to the flush |
| 0x08045EE4 | generator screen, same pattern |
| 0x08023CD4 CSV export, 0x080410A0 screenshot, 0x0802FEA4 flash CRC, 0x08040138 settings load, 0x080403A4 setup save / recall | **scratch buffer** |
| 0x08020064 `:DOWNload:TXT` data (called from the USB interrupt), 0x0803B7AC `:PRACTISE:TXT?` | scratch buffer, factory only |

Every drawing routine receives the pointer as an argument: the taint pass reached 220 functions, 182
take it in a register and 49 on the stack. **Pixels are written by exactly one function, `set_pixel`
0x08033774** (y, x, colour, buffer): index = (y * 320 + x) / 2, a bounds check against 38,400, then a
read-modify-write of one nibble [C]. It has 30 direct callers, the primitives:
0x0802E2EC (glyph), 0x080311A4, 0x08031254, 0x080325D4 (bitmap glyph), 0x080326B0, 0x0803275C, 0x0803283C,
0x08032960, 0x08032A2C, 0x08032AE4, 0x08032BF0, 0x08032C8C, 0x08032F18, 0x08032FE0, 0x0803311C, 0x080331D4,
0x080332AC, 0x08033312, 0x0803349C, 0x08033578, 0x08033630, 0x080337B0, 0x08033BB0, 0x08033CC0, 0x08033DC6,
0x08034090, 0x08034FF0, 0x08035170, 0x08035250, 0x080352D8.
Second check that no other code writes pixels on its own: `set_pixel` is the only function in the image
that forms y * 320 (`add rX, rY, rY, lsl #2` then `lsl #6`), and the only one besides the CSV export that
uses the constant 38,400 [S]. The other writers are the scratch users (memset, memcpy, sprintf, file and
flash reads into the buffer).

**(b) How many places need a row-range check**: one (`set_pixel`), plus the flush, plus the seven scratch
users, which need a real buffer of 5.8 to 38 KB each.

**(c) Read back**: `set_pixel` reads the byte it changes; the flush reads everything; the scratch users
read their own data. No XOR drawing, no save-and-restore, and the screenshot does not read the framebuffer:
it reads the composed picture back from the FPGA (registers 0xA0-0xA5) and only uses the framebuffer as
its 5,760-byte file buffer [C 0x080410A0].

**(d) Timing of the flush** [C 0x0803CC5C-0x0803CC8A]: register 2 = 1, then 19,200 halfwords to 0x60020000,
then register 2 = 0. No delay, no status poll. About 2.7 ms of bus time (mcu_peripherals.md, inferred) plus
loop overhead. The stream is already interrupted by SysTick and USB interrupts for tens of microseconds, so
it need not be continuous at that scale [I]; whether the FPGA accepts a pause of milliseconds between
strips, or keeps its write position when register 2 is toggled, is unknown and cannot be learned from the
MCU code. The duration of a full render pass is not in the notes.

**(e) What is drawn where.** Drawing is retained: each region record has a redraw flag, the renderer
redraws only flagged regions and then clears the flags [C 0x0803EB9C]; the buffer keeps everything else from
earlier frames. The generator layout (`FUN_08045EE4`) puts the status bar in rows 0-18, the plot in rows
19-218 and the soft keys from row 208; the scope layout was not extracted, but the plot area is index 0
(transparent) except for overlays: menus, popups, measurement and cursor read-outs, the patch's panels.

**Verdict.** Not a small patch, and not recommended.
- Sites: `set_pixel` (row window and offset), the flush (per strip), the display task (loop over the strips),
  the renderers of the three modes and the popup code (they clear the redraw flags after one pass, so they
  would have to redraw everything for every strip), the 7 scratch users (each needs another buffer; the CSV
  export wants all 38,400 B), and the patch's own overlay drawing. Realistically 15 to 20 sites with new
  code at several of them.
- CPU: today a frame redraws only what changed. With strips everything has to be redrawn for every strip
  of every frame, through a function call per pixel in unoptimised code. With 4 strips of 60 rows (9,600 B,
  28,800 B saved) that is 4 full redraws per frame instead of a partial one.
- What can go wrong: the FPGA may not accept a paused stream; any draw routine with a side effect per call
  (counters, blink state, animation) runs 4 times; a missed redraw flag leaves stale strips; all stock
  features that use the framebuffer as scratch break until they are re-pointed.

The framebuffer is much more valuable the other way round: as 38 KB of scratch for the patch inside one
main-loop step (section 4 b).

### 5.3 File-system buffers (12.4 KB for one drive)

| Buffer | Live when | Touched from an interrupt | Idle in normal scope operation |
|---|---|---|---|
| `FATFS` + window, 0x2000C7DC | inside every FatFs call: mount at start (0x08015500), factory defaults (0x08015594), every open / read / write / close; between calls the window is a cache of one FAT or directory sector | no: no FatFs function is reachable from SysTick, USB or USART handlers [S] | yes between file operations; contents must be invalidated, not preserved |
| `FIL` + buffer, 0x2000D80C | between f_open and f_close: settings load at start and save at power-off (0x08047424 / 0x08047480), setup, reference, image and CSV files (0x0801C048, 0x0802FCEC, 0x0803E498, 0x0803E4B0, 0x0803FE78, 0x080473F8); 7 literals | no [S] | yes |
| mass-storage buffer, 0x2000E8D4 | only while the PC reads or writes the drive in USB drive mode; `FUN_0803F640` talks to the SPI flash directly, not through FatFs | **only** from the USB interrupt (callback 0x0803DD10) [S] | yes, always, in SCPI identity |

Could two be the same memory?
- FATFS window and FIL buffer: FatFs R0.10 offers this as a compile option (`_FS_TINY`); in a binary it
  would mean rewriting every sector access of the file functions. No.
- Mass-storage buffer = FIL buffer (0x2000D830): **one literal** (0x0803FA5C). Both are live together only if
  the firmware does file I/O while the PC is transferring a sector in drive mode; nothing in the stock
  code prevents that (table.bin is written at power-off, storage_and_calibration.md 2.1; no check of the
  USB mode was found there [I]), and a sector in transit would be destroyed. Possible, 4,096 B, but it
  trades RAM for a file-corruption risk in drive mode.
- Better: leave the stock code alone and let the patch use the mass-storage buffer in SCPI mode (section 4 b).
  Same 4,096 B, no stock change.

USB and SCPI buffers are small and each has one job: SCPI queue 440, lexer 245, reply 252, USART0 line 310,
USB packet 65. Nothing to gain. Reference waveforms and measurements have no large arrays in RAM. printf
uses the caller's stack (0x08021F7E: 256 B, 0x08024AE8) plus small static text buffers.

### 5.4 The SCPI tree as a prebuilt flash table (3,024 B)

- Structure [C 0x08028474]: node n at 0x20000D6C + 16 n = {name pointer, query handler, setter handler,
  pointer to the first child-list entry}; list entry k at 0x2000154C + 8 k = {u8 node index, pointer to the
  next entry}. Counters 0x2000009C / 0x200000A0 are used by `add_node` only [S].
- Written after start-up: no. The only stores are in `add_node` [S]; the dispatcher and `FUN_08012F1C` only
  read, and pass node pointers to the name compare 0x0801FEF8 and to the handlers.
- A flash copy needs: the 3,024-byte image, with the **internal pointers** (up to 125 child-list heads and
  124 next pointers) relocated from 0x2000154C + 8 k to the flash address of the copy; names and handlers
  are flash addresses already. The four patched nodes (:DECode, :SNAP, :MEMory, :SERial) are simply part
  of the image.
- References to its root: literal 0x08012F7C and literal 0x08019FFC -> the copy; the one call to the
  builder (the 8-byte wrapper 0x0801E3D0) removed. The builder itself stays where it is: the node names
  are stored inline in it. `add_node` (236 B) becomes dead code. Net flash cost about 2.8 KB.
- Building the image: emulate the 124 `add_node` calls offline (order and arguments are in
  `analysis/scpi_tree_builder.dis`); checkable by comparing the emulated tree with the command list in
  `analysis/device/scpi.md`.
- Risk: a wrong pointer in the image makes the dispatcher walk garbage: SCPI dead or a crash at the first
  command, not at boot. The key and menu paths do not use the tree.

### 5.5 RAM used only by features this model never reaches

- **Wave Calc** (gated off by `FUN_080449A4`): 10 functions, 1,222 B of code, **no RAM of its own**: its
  settings are 4 bytes inside the settings structure (+0x158).
- Other languages: no RAM.
- Factory commands: no RAM of their own (they use the stack and the framebuffer).
- Other device modes are reachable (generator, multimeter). RAM used only by generator-mode code:
  0x20002B0A (200 B preview) and 0x2000280C-0x200028FE (about 240 B); only by multimeter code: 0x20001940
  (48 B) and 0x200027F8 (72 B) [S, by reachability]. Free only if the owner never enters that mode.
- USB drive mode: the 4,096 + 52 B of 5.3.

### 5.6 The patch's own block
`fw/decode_ui.c` keeps 520 B of state with a 232-event list. While a decode runs (one main-loop step,
acquisition stopped, no file operation in progress) these stock buffers are idle:
- mass-storage buffer, 4,096 B, **keeps its contents between passes**: room for the event list (about
  8 times today's) or for the result of a long capture. Guard with 0x20001DC5 == 1; fill it from the low
  end (section 3);
- framebuffer, 38,400 B, for the raw capture inside the step: a whole 8K record of both channels fits
  several times; clear and redraw afterwards;
- FIL (in use), FATFS window (4,096, invalidate), scratch buffers 1 + 2 (1,254): working memory.

### 5.7 Ranking: bytes per risk

| # | Option | Bytes | Stock changes | Risk |
|---|---|---|---|---|
| 1 | patch uses the mass-storage buffer in SCPI mode | 4,096 persistent | none | low: one guard |
| 2 | patch uses the framebuffer as scratch inside a step | 38,400 volatile | none | low: stock precedent; costs one full redraw |
| 3 | patch uses the FATFS window / scratch buffers 1 + 2 | 4,096 + 1,254 volatile | none | low to medium: window must be invalidated |
| 4 | SCPI tree in flash | 3,024 persistent | 2 literals, 1 call, 3 KB table | medium: checkable offline |
| 5 | time/div tables in flash | 456 persistent | 12 literals, stores in the builder | medium: values must be reproduced exactly |
| 6 | mass-storage buffer shares the FIL buffer | 4,096 persistent (same bytes as 1) | 1 literal | medium to high: drive corruption in drive mode |
| 7 | .data constants | 557 in pieces | 18 or more literals | low value |
| 8 | framebuffer in strips | up to 28,800 | 15 to 20 sites with new code | high |
| 9 | stack | 0 | | the stock stack should rather grow |

---------------------------------------------------------------------------------------------------------
## 6. Flash

Layout of the read-only data [S, from every reference into it]: code ends at 0x0804753C; small tables to
0x08048A70; string tables 0x08048A70-0x0804A1EF; big-digit data to 0x0804A495; fonts and glyph tables
0x0804A496-0x08064C77 (among them the patch regions 1 to 3); USB descriptors to 0x08064EF3; generator tables
0x08064EF4-0x08076B33 (region 4 = the first 40,000 B); library constants and the character-class table to
0x08076E0F; strings 0x08076E10-0x0807C4EF; scatter table and compressed .data 0x0807C4F0-0x0807C7BB.
All but 2 functions (0x0803066C, 44 B; 0x08044D6C, 6 B) are reachable, plus the unreferenced 0x0800CA66
(18 B): the linker already removed unused code, there is **no dead code** to collect in the stock image.

### 6.1 Strings of the other languages (the largest safe find)
- Tables: 8 x 188 pointers at 0x08048A70 (6,016 B). Entries 161-164 of every language point to RAM
  (the About lines 0x200029E6 ...). The patched build already writes the English table into all 8.
- Pool 0x08076E10-0x0807C4EF (22,240 B) [S]: English-table strings 1,787 B; strings referenced from
  elsewhere 4,467 B (321 aligned pointer words in other tables at 0x08047550-0x080486FF and 0x08064C00,
  49 pointers in .data, e.g. unit names, option names, generator wave names, the code-point lists);
  **strings referenced only by the 7 other tables 14,112 B**; padding 1,935 B; nothing unreferenced
  besides padding.
- With the English strings left where they are the free space is 16,047 B in 335 pieces (11,737 B in pieces
  of 256 B or more; the largest 1,985, 1,681, 1,639, 1,369).
- **Moving the 154 English strings that only the tables reference (1,736 B; 13 others are shared and stay)**
  leaves: 0x08077886-0x0807A8F8 (**12,402 B**), 0x0807ABCF-0x0807B390 (1,985), 0x0807B9D7-0x0807C068 (1,681),
  0x0807C14B-0x0807C414 (713), 0x0807B87D-0x0807B9D4 (343), 0x08077773-0x08077884 (273). To repoint: only the
  entries of the string tables, which the build script writes anyway. No stock instruction changes.
- The two pieces in between are the code-point lists of the 3-byte characters (0x0807A8F8, 727 B, pointer
  .data 0x20000534; 0x0807B390, 1,261 B, pointer 0x20000530). They are searched only when a 3-byte UTF-8
  character is drawn (`FUN_0802FE04`). The search runs until it finds an all-zero entry and has no other
  bound, so the lists must not simply be overwritten: **write 4 zero bytes at the start of each list and
  use the rest.** A 3-byte character is then "not found", which the renderer turns into glyph 0
  [C 0x08034144-0x0803414E]: a wrong glyph, as today, and no long scan. Pieces: 0x08077886-0x0807A8F7
  (12,402), 0x0807A8FC-0x0807B38F (2,708), 0x0807B394-0x0807B9D3 (1,600). Same assumption as regions 1 and 2
  today (no CJK text is ever drawn); the pointers in .data stay as they are.
  Checked: among all strings that stay referenced, and all string literals in the code area, the only
  multi-byte character is the Omega (CE A9); one unresolved candidate is the byte pair C3 B7 ("÷") at
  0x08042A1A, probably data.
- Keep: the 2-byte list 0x0807C068 (227 B, Omega is entry 0) and the one-entry list 0x0807B9D4.
- If the assumption is wrong: a non-English string is drawn from patch code bytes: garbage text, no
  crash (the renderer only reads).

### 6.2 Glyphs only other languages use
- 14-px glyphs of the 2-byte characters: table 0x08063FA9, 113 entries; the renderer indexes it with the
  position in the 2-byte list times a stride of ((width + 7) / 8) x height + 1 from the per-font tables
  0x080488E8 / 0x080488F8 [C 0x080340EA-0x080340F8]: 29 B for fonts 0 and 1, which the table is laid out for
  (113 x 29 = 3,277 B). Only entry 0 (Omega) can occur; entry 1 is kept as in region 3. **Free: entries
  2..112 = 0x08063FE3-0x08064C76, 3,219 B.** Nothing to repoint; the proof is the one used for region 3 (the
  four literals 0x080344C8, 0x080348F4, 0x08034C70, 0x08034FE8 are the only references [S]). Limit: an Omega
  drawn in one of the large fonts (4, 5, 6) is read with a stride of 105 to 481 B and shows garbage in the
  stock firmware already; it would then show other garbage.
- CJK glyph tables: already regions 1 and 2. The 12-px CJK table shares its start with font slot 2
  (0x200004A4), which no call selects (NOTES.md).
- The other fonts are ASCII fonts selected through the pointer table 0x2000049C: 2,784 + 2,784 + 5,280 +
  10,080 + **46,176** (slot 5, 96 glyphs x 481 B, 0x08055E62) + 5,600 + 3,168 B. Slot 5 is drawn through
  0x080333B4 <- 0x08036074 <- the multimeter screen: the big reading. If it only ever shows digits, sign,
  point and a few letters, about 80 glyphs (38 KB) are unused, in 481-byte islands with longer runs for the
  lower-case letters. **Not determined**: the strings drawn with it are built at run time.

### 6.3 Pointer tables of the other languages (5,264 B)
0x08048A70-0x08048D5F (language 0) and 0x08049050-0x0804A1EF (languages 2-7, 4,512 B in one piece) are
needed only if the language byte 0x20001C68 can differ from 1. It is read 61 times in 12 functions (also
for layout decisions) and written in 4: language menu 0x08022604, factory defaults 0x080388BC, start-up
0x0803F250, SCPI 0x080416BC; it also arrives with the whole settings structure from table.bin
(0x08040138) and from a recalled setup (0x080403A4). Forcing it to 1 takes about 6 sites or one clamp
behind the two copies plus the two setters. If a path is missed, a string pointer is read from patch code
and the next text draw follows a wild pointer: a possible hard fault. Medium risk for 5 KB; take it last.

### 6.4 Generator tables
0x0806EB34-0x08076B33 is AmpALT, 8,192 x 32-bit of which only the low halfword is used [C 0x0800F15C],
referenced by 2 literals (0x0800F564, 0x0803170C) and by the 4 Bessel literals the patch already points
there. It follows region 4 directly: giving it up makes region 4 **72,768 B** instead of 40,000. Nothing
needs repointing: the upload and the preview only read, the preview draws through the bounds-checked
`set_pixel`. Cost: the arbitrary waveforms that use the table (AmpALT, its reversed twin, and the two
former Bessel entries) output and preview garbage. The remaining arbitrary waveforms are computed.

### 6.5 Code behind menu items that are never used
By reachability [S]: Wave Calc 1,222 B in 10 pieces (largest 578 at 0x0803BAE8); the four replaced SCPI
setters and what only they called 540 B in 9 pieces; the factory TXT commands 1,324 B; USB drive class
1,660 B; generator mode 15,780 B in 63 functions (0x0802A598-0x0802C980 is a nearly continuous run) plus
its menu wrappers; multimeter 8,736 B in 44 functions. Only the generator block is large enough to be
interesting, and removing it means every entry into mode 1 must be blocked (mode key, the settings byte
loaded from table.bin, SCPI). There is no help, demo or self-test data in the image.

### 6.6 End of the application slot
The bootloader erases 0x0800C800-0x0807CFFF and programs as many bytes as the package holds; 0x0807D000 is
the parameter page (bootloader.md). The image ends at 0x0807C7BC: **2,116 B** up to 0x0807CFFF. Nothing in
the image refers to that range except the unused source field of the zero-init entry (0x0807C7BC) [S]. Needs
a longer image: `APP_LEN` in `tools/check_package.py` and the package size; the bootloader has no size
check below 0x70800 B. The About-page CRC changes, as with every patched build.

---------------------------------------------------------------------------------------------------------
## 7. Surprises

1. The stock stack is too small for the stock firmware (section 3). It works because the bytes below the
   stack belong to the other device modes.
2. The framebuffer doubles as the firmware's general scratch buffer (CSV export, screenshot, CRC, settings
   I/O), with a lock flag whose release path rewrites the factory block.
3. One function writes all pixels; one literal holds the framebuffer address; one literal holds the
   mass-storage buffer address.
4. 4 KB of RAM serves only USB drive mode and is touched only from the USB interrupt.
5. The settings byte for the USB identity decides whether that buffer is free; it is saved in table.bin.
6. Half of the 32 KB AmpALT table (the high halfwords) is never read.

---------------------------------------------------------------------------------------------------------
## 8. Not determined

- Interrupt priorities and nesting; whether the exception frame is 32 or 104 B in practice; the real
  stack low-water mark (only a memory read on the device can show it).
- Exact lengths of the small text buffers in .bss, hence no proven padding beyond the 32 B of 4 (a).
- Whether the FPGA accepts a paused or split framebuffer stream; the duration of a render pass.
- That the USB library reaches class callbacks only through the device object registered by the identity
  init (0x20000014) was not followed through the library code; the two objects and their single users are
  shown by the scan.
- FATFS field offsets (`wflag` +4, `winsect` +0x2C) come from the FatFs R0.10 source layout, not from the
  binary.
- Which glyphs of the big multimeter font are drawn; which fonts `draw_label` and `FUN_08034C78` select
  (their font argument is not a constant at the call).
- The scope-mode screen layout (rows per region).
- What references the floating-point constants at 0x08076B34-0x08076D7F (no literal points there; they
  were treated as in use).
- The contents of the time/div tables for this model.

---------------------------------------------------------------------------------------------------------
## 9. Reproduce

Scripts: `analysis/memscan/`. They read `extracted/mcu_app.bin` and `extracted/sram_init.bin` by absolute
path and write their intermediate files (about 12 MB) into the current directory, so run them from a
scratch directory, in this order:

```
python rd.py        # code map -> codemap.pkl
python mkelf.py     # stock.elf, stock.dis (objdump from ~/re-tools)
python scan.py      # constant propagation -> scan.pkl
python rammap.py    # RAM addresses and accesses -> rammap.txt, rammap.pkl;  ramobj.py [lo hi] prints the condensed map
python fptrs.py; python extra.py     # function pointers, indirect call targets
python stack3.py    # deepest chains (stack.py is its library)
python taint.py fb  # who receives / accesses the framebuffer (also: buf1, buf2, fil, fatfs, msc)
python reach.py     # reachability, code and RAM exclusive to a feature
python romap.py     # referenced read-only data objects
python strs2.py; python strs3.py     # string pool accounting
python q1.py; python q2.py; python q3.py; python fbscan.py   # the individual questions answered above
```
