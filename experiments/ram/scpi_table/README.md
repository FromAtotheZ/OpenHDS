# SCPI command tree: from RAM to flash

Firmware V2.5.1 of the HDS2202S builds its SCPI command tree in RAM at every start and then only reads it.
This folder shows that, and holds a patch module that puts a prebuilt copy of the tree into flash, so that
**3,024 bytes of RAM in one block, `0x20000D6C..0x2000193B`, are no longer used by anything.**

Everything here was done on the PC: static analysis and emulation (Unicorn). Nothing was sent to the scope,
nothing was installed, and nothing outside this folder was changed. The rework has not run on the device.

## The tree

`dump_tree.py` emulates an image from its reset vector through `main` to the builder call and prints the
finished tree (`results/tree_stock.txt`, `results/tree_patched.txt`).

- 124 nodes, 24 of them at the root, 23 with children, at most 4 levels deep
  (`:TRIGger:SINGle:EDGe:LEVel`). 100 nodes have a query handler, 75 a setter (164 different functions).
- Node array at `0x20000D6C`: 126 records of 16 bytes (name pointer, query, setter, pointer to the first
  child link). Record 0 is the root (only its child pointer is used), record 1 is never used, records
  2..125 are the nodes.
- Link array at `0x2000154C`: records of 8 bytes (node index as one byte, three unused bytes, pointer to
  the next sibling link). Records 1..124 are used. Children of a node are a singly linked list of links.
- Pointers inside the block: 124 point into the block itself (24 first-child pointers, 100 next pointers,
  all at link records). The 124 name pointers go to 87 strings in flash, inside the builder's literal pools
  (`0x0801DBB4..0x0801E34C`). The handler pointers go to code in flash.
- The patched image (`fw/build/step1d/Scope.upp`) builds the same tree except for the four repurposed
  nodes: `:SECurity` is `:DECode`, `:VIDEO` is `:SNAP`, `:VOLFULL` is `:MEMory`, `:SERial` has a new
  handler; each of the four now has the same function as setter and as query.
- The builder (`FUN_0801D7B8`, 10,908 instructions) reads nothing but its own data: its stack frame, the
  two counters at `0x2000009C` / `0x200000A0` (set to 1 and 0 by the `.data` initialisation) and tree
  bytes it has just written. That is checked with a hook over the whole RAM. So calling the builder
  directly after the C library initialisation gives the same 3,016 bytes as the full start-up path;
  `dump_tree.py` runs both and compares them. `ram_scpi.py` uses the direct call.

## Is it constant after start-up? Yes

Static (`static_scan.py`, results in `results/static_scan_*.txt`):

- Only five literal-pool words in the whole image hold an address inside the block and are loaded by an
  instruction: `0x0801DBB0` (builder), `0x08028560` and `0x0802856C` (add_node), `0x08019FFC`
  (dispatcher `FUN_08019F80`), `0x08012F7C` (child lookup `FUN_08012F1C`). The builder and add_node are the
  only ones that write; the builder is called once (`bl` at `0x0801E3D2`, in a wrapper that `main` calls
  once at `0x0803D4AE`); no function pointer to any of them exists.
- 77 more words (72 in the patched image) have such a value by coincidence. No pc-relative load reads any of
  them: 58 are the tail of an instruction followed by `movs r0,#0` (`strb.w r1,[r0,#0xf1]`, bytes
  `.. F1 10 00 20`), 19 are font bitmap bytes (patched: 59 and 13). All are listed with their bytes in the
  results. A pointer table that code reads through a base register would also show up only in this list;
  none of the 77 is one.
- There is no `movt #0x2000` in the image, so no address is built that way.
- Base + offset: from each of the 5,180 loads of a RAM address below `0x20002934` (1,526 literals) the
  value is followed through the code (offsets, add / sub, copies, increments, both ways at branches).
  5,205 memory accesses resolve to a fixed address; none lies inside the block. The nearest ones are the
  byte at `0x20000D68` below and `0x2000193C` above.
- The patched image has one more literal inside the block, `0x0804BBF0 = 0x20001900`. It is a base address
  the compiler chose: its only use is `ldrb [r3,#0x44]`, which is `0x20001944` (DMM function), outside the block.

Where the static proof is incomplete:

- 416 uses of a pointer below the end of the block are not followed (425 in the patched image): an index
  register that is not a constant (arrays), a pointer passed to a function (`strcpy`, `sprintf`, ...),
  returned, or stored. 21 of them are in the four tree functions. The ones nearest below the block are all
  buffers of the SCPI parser: command slots `0x20000834`, tokens `0x200009EC`, argument `0x20000AE1`, reply
  `0x20000B18`, error FIFO `0x20000C1A`, USART line buffer `0x20000C32` (its index is limited to 35 in the
  code, read by hand). An overrun of one of those would have damaged the tree in the stock firmware too.
  Nothing unresolved has a pointer value inside the block.
- Pointers that only exist at run time (read from RAM, stack frames, DMA) cannot be seen this way. The
  dynamic tests below cover them as far as the emulated paths go.

Dynamic (`test_equivalence.py`, results in `results/equivalence_*.txt`): see "Tests".

## The rework: `ram_scpi.py`

```python
import ram_scpi
report = ram_scpi.apply(image, 0x0800C800, table_addr)     # image: bytearray, changed in place
print(ram_scpi.format_report(report))
```

`apply` emulates the image's own builder, so it takes the tree from whatever image it is given. Then:

| what | where | before | after |
|---|---|---|---|
| table: a copy of the RAM block, the 124 internal pointers moved by `table_addr - 0x20000D6C` | `table_addr`, **3,016 bytes** (`0xBC8`), 4-byte aligned, inside the image | the caller's free flash | tree data |
| literal word, dispatcher | `0x08019FFC` | `0x20000D6C` | `table_addr` |
| literal word, child lookup | `0x08012F7C` | `0x20000D6C` | `table_addr` |
| the builder call in the start-up wrapper | `0x0801E3D2` | `bl 0x0801D7B8` (`F7FF F9F1`) | `nop; nop` (`BF00 BF00`) |

That is one changed stock instruction, two changed data words, and the table. The report lists every range
with its bytes and disassembly before and after.

Not changed, on purpose: the builder and add_node stay as they are (dead code, about 1.8 KB). Their literals
still name the old RAM addresses. The node names live in the builder's literal pools, so that part of the
flash is still in use, and with the builder intact the table can be rebuilt and checked from any image.
`apply` runs the builder of the finished image once more and requires the same block.

`apply` refuses (raises `ReworkError`, image untouched) when: a site it touches or a function it relies on
(wrapper, dispatcher, lookup, add_node, command loop) differs from stock; the builder has another caller or
is referenced by a pointer; a literal that points into the block is unknown; code outside the tree functions
reaches the block (the static scan above runs inside `apply`); the builder reads or writes outside its own
data; the tree is malformed (name not a string in the image, handler not a Thumb address in the image, link
not a link record); the table address is unaligned, outside the image, or overlaps the vector table, the
tree code, a node name or a handler; the image is already reworked. `test_refuse.py` runs 22 such cases
(`results/refuse.txt`).

Order of use: run `apply` on the finished patched image, after `tools/build_patch.py` has made its SCPI node
changes. To build with other nodes, start again from an image that is not reworked. `tools/check_package.py`
would need the three sites and the table range added to its `SITES` / `REGIONS` (not done: `tools/` is not
mine to change). If your own code is to use the freed RAM, name its flash range in `ignore_refs=`; otherwise
`apply` sees it reach into the block and refuses.

The table address is the caller's choice. The tests use `0x0806DF6C..0x0806EB34`, the top of the Bessel-table
region that the patch has freed (region 4 of `fw/link.ld`); the step1d image uses that region only up to
`0x08066FE8`. In the stock image the same bytes are Bessel waveform samples, which is fine for emulation only.
The 2,116 bytes behind the image (`0x0807C7BC..0x0807CFFF`) are too small.

## Which RAM becomes free

| range | bytes | |
|---|---|---|
| `0x20000D6C..0x20001933` | 3,016 | node array (126 records) and link records 0..124: everything the builder wrote, and the unused records in between |
| `0x20001934..0x2000193B` | 8 | link record 125: never written or read. That it belongs to the link array is inferred: the next address any code uses is `0x2000193C` |
| together `0x20000D6C..0x2000193B` | **3,024** | **one contiguous block** |
| `0x2000009C..0x200000A3` | 8 | the builder's two counters. Unused too, but in `.data`: start-up writes 1 and 0 there. Not counted |

The block is part of `.bss`. The C library clears it at every start (756 word writes from `0x08026DA8`,
before `main`); that stays so, because the start-up tables are not touched. After that, nothing reads or
writes it. A new user gets zeroed memory at every start and must not expect contents to survive a reset.

## Why a mistake can break SCPI but not start-up

- The start-up path changes in one place: the wrapper `FUN_0801E3D0` is `push {r4,lr}; nop; nop; pop {r4,pc}`
  instead of `push; bl builder; pop`. `BF00` is the instruction `main` itself begins with. No memory is
  accessed, the stack is balanced.
- The two literal words and the table are read only by the dispatcher and the child lookup. Those have one
  caller each and run only when the main loop finds a queued command (`FUN_0801C4AC` -> `FUN_0801D57C` ->
  `FUN_08019F80` -> `FUN_08012F1C`). A wrong table or literal therefore shows when a command arrives, not
  before. The worst case there is a fault and the watchdog reset, as with `:MEAS?` today.
- What the skipped call leaves different for the code after it: r0-r3, r12, lr, the flags, the RAM block
  (zeros instead of the tree), the counters, and 34 bytes of dead stack. Statically, on every path from
  `main`'s next instruction, r0-r3 and the flags are written before they are read, and lr is set by the
  next `bl`. r12 is not decided statically (the search meets a switch table first). In emulation all
  registers are equal again 362 instructions later, those instructions write the same values in both
  images, and nothing ever reads the block, the counters or the differing stack bytes.
- It cannot be ensured completely: the emulated hardware is a stub, so branches that depend on real
  hardware were taken one way only. For the other ways the argument is the static one above.

## Tests (`test_equivalence.py`)

Each test compares the original image with the reworked one (table at `0x0806DF6C`), for the stock firmware
and for the patched firmware from `fw/build/step1d/Scope.upp`.

**Start-up**, emulated from the reset vector through all of `main`'s initialisation into the main loop, then
10 passes of the main loop. Runtime data (`0x0807D000..`) is the scope's own, from the SWD backup made after
the V2.5.1 install. Hardware is a stub, the 1 ms tick is injected. Run twice: with the "upgraded" word of the
system block set as the bootloader leaves it after an install (A), and with the data unchanged (B). Both give
the same numbers:

| | stock | patched |
|---|---|---|
| reset vector to the wrapper: executed blocks / RAM writes / peripheral writes, identical in both images | 677,454 / 139,751 / 38,715 | same |
| the block before `main` | 756 writes of 0 by the C library's `.bss` clear, no read | same |
| the wrapper, original image | builder: 1,118 writes and 1,722 reads in block and counters | same |
| the wrapper, reworked image | no access to block, counters or table | same |
| different at the wrapper's `pop` | r0-r3, r12, lr, flags; block; counters; 34 dead stack bytes | same |
| registers and flags equal again | after 362 instructions, which write the same in both (108 RAM writes, 4 peripheral writes) | same |
| from there through init and 10 main-loop passes, identical in both images: blocks / RAM writes / peripheral writes | 54,802,424 / 9,128,457 / 325,895 | 54,802,524 / 9,128,617 / 325,895 |
| accesses to block or counters after the wrapper | 0 (in the original too) | 0 |
| reads of the differing dead stack bytes before they were rewritten | 0 | 0 |
| reads of the flash table | 0 by code; 754 by the firmware's checksum routine | same |
| RAM afterwards, outside block and counters | identical except the stored checksum at `0x200019E8` | same |
| 9 commands queued into the running main loop | same handler call (or none), same blocks and writes | same |

So during start-up the reworked image touches the freed RAM only through the `.bss` clear, which the original
does as well. The numbers leave out two things, in both images alike: writes made inside the firmware's
checksum routine, and the checksum value where it is stored (see "What emulation cannot show").

**Dispatch**: every command string goes through the firmware's own queue function and command loop and is
stopped at the instruction that calls the handler (`blx` at `0x08019FC6` / `0x08019FE2`), or at the entry of
the `*`-command, `:INTernal` and reply functions. No handler is executed. Compared per run: where it
stopped, the handler address, all registers and flags, the whole RAM, the sequence of executed blocks, the
sequence of RAM writes, and each read of the tree against the matching read of the table.

| | stock | patched |
|---|---|---|
| command strings / runs (every 7th string also from the USART source) | 10,892 / 12,708 | 10,904 / 12,722 |
| **runs that differ between original and reworked image** | **0** | **0** |
| stopped at a setter call / at a query call | 1,472 / 1,046 | 1,475 / 1,085 |
| stopped at the call of a missing handler, set / query (address 0: the device would fault, as today) | 944 / 221 | 943 / 191 |
| error return with status 2 / status 1 | 6,907 / 455 | 6,933 / 455 |
| refused by the queue (length, first character) | 1,644 | 1,621 |
| `*` commands and `end` / `:INTernal` | 11 / 8 | 11 / 8 |
| handler entries of the tree that were reached | 164 of 164 | 168 of 168 |
| runs checked against a tree walk written in Python (expected node and handler) | 3,293, 0 wrong | 3,305, 0 wrong |
| original image: reads / **writes** of the tree | 432,724 / **0** | 434,031 / **0** |
| reworked image: reads of the flash table / **accesses to the freed RAM** | 432,724 / **0** | 434,031 / **0** |
| accesses to peripherals; reads of stack not written in the same run | 0; 0 | 0; 0 |
| registers that differ, by exactly the distance the tree moved | r1 at the 1,267 query calls, r6 at the 3,683 handler calls | r1 at 1,276, r6 at 3,694 |

r1 holds the node's address at a query call and r6 the address of a link record at every handler call;
neither is an argument (a query takes none, a setter takes r0).

A shorter run with the table at another address (`--quick --table 0x08063000`, patched image) gives the same
picture: 0 differences.

Command strings (`commands.py`): every node in up to five spellings (short, as written, long, lower case,
mixed) as query, as set with several arguments, with and without argument, with a blank only, with an
argument up to the 35-character limit and beyond it, with a trailing `:`, with an unknown or a misplaced
child, one letter too many or too few, without the leading `:`; in-between abbreviations; `*` commands,
`end`, `:INTernal`; 88 fixed odd cases (empty, colons only, 1 to 250 characters, more than 6 levels, long
tokens, characters outside the lexer's range, `#`); 1,500 random combinations of real names, 1,500 random
strings of accepted characters, 600 random byte strings.

## What emulation cannot show

- That the chosen table area is really unused on the device. `apply` only warns when a literal of the image
  points into it.
- A start that finds its settings file. The emulated settings drive (SPI flash) is empty, so both emulated
  starts go through the firmware's defaults path. On that path the firmware checksums its own flash
  (`FUN_0802FEA4`, the value of the About page). The reworked image has another checksum, like every changed
  image, including the patch that is installed now (stock `0xAB3C2B06` / reworked `0x50C6113A`, patched
  `0x08BE3301` / `0x0FA07D69` in emulation, where the FPGA flash reads as zeros). That value, kept at
  `0x200019E8`, is the only difference found. The stub does not model flash programming, so what the firmware
  then writes to its system block was not seen.
- Paths that depend on real hardware (FPGA answers, SPI flash contents, ADC, USB), other start modes (the
  scope starting in multimeter or generator mode), interrupts other than the tick. The static scan does not
  depend on paths; the emulation does.
- Timing. Start-up is about 11,000 instructions shorter. Table reads come from flash instead of RAM.
- 26 query handlers (27 in the patched image) begin with a push that also reserves their local buffer
  (`push {r0-r3,r4,lr}`), so the node address in r1, which now is a flash address, becomes the initial
  content of four bytes of that buffer. This matters only if a handler reads its buffer before writing it,
  which would return stack garbage in the stock firmware as well. These are the 24 measurement queries,
  `:HORizontal:COUNter?` and `:FUNCtion:LOAD?` (and `:DECode?`). Not followed further, because handlers are
  not executed here. For 4 more query handlers the first use of r1 is not decided (a switch table comes
  first); for the other 64 (67) r1 is overwritten or never read.
- A stock bug that writes past a neighbouring buffer would now hit whatever uses the freed RAM instead of
  the tree.
- The emulator is not the chip. The changed instruction is a `nop`, and the reworked dispatcher code is
  byte for byte the stock code, so this risk is small.

## Checking on the device after an install

Send the same harmless queries before and after and compare the replies. They cover the first and the last
node, the deepest path, long child lists and the handlers named above:

```
*IDN?                          not through the tree: shows that the link works
:MODel?                        HDS2202S_LS
:CH1:DISPlay?                  first node of the first branch
:CH2:OFFSet?                   last child of :CH2
:HORizontal:SCALe?
:ACQuire:DEPMem?
:TRIGger:STATus?
:TRIGger:SINGle:EDGe:LEVel?    deepest path (4 levels)
:MEASurement:CH1:MAX?          handlers with the local buffer (reply like 1.2340e+00)
:MEASurement:CH2:NWIDth?       last of twelve siblings, twice nested
:HORizontal:COUNter?
:FUNCtion:FREQuency?
:FUNCtion:LOAD?
:DISPlay:BRIGhtness?
:SHUTdown:TIMe?
:RUNNing?                      last node of the tree (index 125, last link record)
:DECode?                       the patch's own node: status report
:NOSUCH?                       no reply and no reaction; then *IDN? must still answer
```

Do not send queries on branch nodes (`:MEAS?`, `:CH1?`, `:TRIGger?`): they fault in the stock firmware too.
One set command that is easy to undo, for example `:CH1:OFFSet 1` and back, checks the setter path. The
first start after any install runs the firmware's factory-defaults path (the bootloader marks the install);
that is not an effect of this rework. The About page will show a new CRC.

## Files

| file | |
|---|---|
| `scpi_emu.py` | Unicorn harness: image loading (`.bin`, `.upp`), flash / RAM / stub hardware, start-up, tick, tree reader |
| `dump_tree.py` | tree dump, start-up path against direct builder call |
| `static_scan.py` | literal / base + offset scan, register first-use analysis |
| `commands.py` | command strings for the dispatch tests |
| `ram_scpi.py` | the rework: `apply(image, base, table_addr)`, `format_report` |
| `test_equivalence.py` | original against reworked image: start-up and dispatch |
| `test_refuse.py` | `apply` must refuse damaged images and bad table addresses |
| `results/` | outputs of all of the above |

Run with `%USERPROFILE%\re-tools\pyenv\Scripts\python.exe -B <script>` from this folder (`unicorn` and
`capstone` are installed there). `test_equivalence.py stock` or `patched` takes about 20 minutes; `--quick`
skips the long start-up part and uses every 25th command.
