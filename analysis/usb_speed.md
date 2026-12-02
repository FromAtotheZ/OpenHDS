# USB sample readout speed: where the time goes, what can be gained, streaming

Static study, 2026-12-01. Nothing was built, changed or sent to the scope.
Sources: `fw/` (batch E, built, not installed), `fw/build/decode_ui.c.pre_e` (source of the installed
batch D build, crc 0xc2ea4d09), `fw/build/patch.elf`, `extracted/mcu_app.bin` (disassembled),
`analysis/mcu_app_decomp.c`, the reports under `analysis/`.

Tags: **[code]** read from source / disassembly at the given place. **[measured]** only the figures
taken on the device on 2026-12-01 (`:MEMory?` 4004 bytes, first bytes 25-28 ms, last 41-42 ms,
258-272 kB/s; screen query 48-49 ms). **[inferred]** estimate or reasoning, including cycle counts,
USB framing arithmetic and figures quoted from earlier notes. Cycle counts assume zero-wait flash
and 120 MHz (1 HCLK = 8.3 ns) unless stated.

## Summary
- The code accounts for about 105 µs per 64-byte packet: 52-58 µs on the wire, 46-51 µs of CPU.
  The measured figure is about 235 µs (208-248 µs once the FPGA readout setup hidden in the
  measurement is allowed for). **About 130 µs per packet is not explained by the code.** [inferred]
- Two explanations fit, alone or together, and the code cannot choose between them: code above
  0x08040000 executes several times slower than assumed (all patch code and the stock USB core are
  there), or the host re-polls a NAKed IN only on a 125 µs grid. In both, the cause on the device
  side is the same: the next packet is prepared strictly after the previous one was taken, so the
  device NAKs the host after every packet. [inferred]
- First change: fill the 64-byte buffer with a tight direct FIFO loop while the previous packet is
  in flight, and split the send into "start" and "wait". Expected 0.5-0.7 MB/s, no RAM, less stack,
  about 150-200 bytes of code. [inferred]
- Ceiling: 1.216 MB/s on the bus; 0.9-1.05 MB/s with a polled sender on a host that re-polls at
  once; 0.512 MB/s on a host that re-polls per microframe. [inferred]
- Streaming: no continuous sample path exists. Roll mode is the only free-running mode and runs at
  5 kSa/s or less. Capture after capture at 1 MSa/s can show a PC about 20 % of the bus time at
  today's rate, at most about 45-48 % at the bus limit. [inferred]

---

## 1. Where the ~235 µs per packet go

### 1.1 The path, per packet
`scpi_memory` sends the 4-byte length, then `fifo_read(S.ch, n, feed_usb, &u)`
(`fw/decode_ui.c:1557-1562`). Per sample `fifo_read` calls the stock read, hashes, counts clipping
and calls `feed` (`fw/decode_ui.c:236-248`); `feed_usb` stores the byte and at 64 calls
`fw_usb_send` = FUN_08030420 (`fw/decode_ui.c:1524-1532`, `fw/fw_api.h:60`). [code]

**Stock FIFO read FUN_080155EA** (0x080155EA-0x080155F4): `mov r1,r0; lsls r2,r1,#17;
mov.w r3,#0x60000000; ldrsh r0,[r3,r2]; bx lr`. One 16-bit EXMC read, sign-extended. No delay
loop, no status poll. It lies below 0x08040000. [code]

**EXMC timing** (FUN_08037670, `mcu_app_decomp.c:29967`): bank 0, async mode 1, 16-bit, address
setup 5, data setup 10, bus latency 2 HCLK, no NWAIT. [code] One read is therefore about 17-19 HCLK
= 0.14-0.16 µs back to back. [inferred]

**Stock send** [code]:
- FUN_08030420 (0x08030420): cuts the data into pieces of at most 64 bytes and calls
  FUN_080302AC(dev = *0x20000014, piece, len) for each. It checks for a return value 2 that never
  comes.
- FUN_080302AC (0x080302AC): writes 2 to the byte at 0x2000061C, calls FUN_080437DC(dev, 0x81,
  buf, len), then spins while the byte is still 2, at most 1 000 000 iterations (literal at
  0x080302F4). The loop is 7 instructions, about 11 cycles, so the timeout is about 92 ms
  [inferred]. It always returns 0. No fixed delay anywhere.
- FUN_080437DC (0x080437DC, the library's endpoint send): stores buf / len / count = 0 in the
  endpoint record (dev + 0x10 + 20·ep), copies min(len, 64) bytes into packet memory with
  FUN_080434E0 (32 × `ldrh` + 32-bit store, 7 instructions per word), writes the byte count to the
  buffer table (0x40006014 for EP1) and toggles STAT_TX to VALID (0x0804383C-0x08043858).
- Who clears the flag: the USB interrupt FUN_08043ED0 → transfer handler FUN_08043C78 (IN branch
  0x08043CAA: clears CTR_TX, adds the sent count to buf) → FUN_08043AFC (EP ≠ 0 at 0x08043BDC:
  len −= count; if 0 and the device is configured, calls the class handler; otherwise sends the
  rest itself) → class handler FUN_080301E4 with (dir 1, ep 1) writes 0 to 0x2000061C
  (0x080301EE-0x080301FA).
- So the send returns only after the host has taken the packet it just queued. Sample preparation
  and transmission never overlap.
- Every USB interrupt also runs FUN_08039278 (three byte stores) and a `rand()` (0x0800C9F0) for
  the host-presence check: about 15 instructions, negligible.
- An OUT packet (a new command) forces STAT_TX of EP1 to NAK (0x08030218-0x0803022A). A command
  sent during a transfer therefore kills the packet in flight; the sender then waits out the 92 ms.

**Endpoint configuration** [code]: configuration descriptor in RAM 0x20000624 (from
`extracted/sram_init.bin`): `07 05 81 02 40 00 20` and `07 05 01 02 40 00 20` = bulk IN 0x81 and
bulk OUT 0x01, 64 bytes each. FUN_080435B8 writes the endpoint register as `type | number` (bulk =
0, no double-buffer bit). Both directions share endpoint register 1 (0x40005C04). Single buffer:
IN data at packet-memory offset 0xB0, OUT at 0xF0 (`mcu_peripherals.md:188-189`). Interrupt enables
0x9F00 including SOF, one vector (IRQ 20), same pre-emption level as SysTick
(`mcu_peripherals.md:37-40`).

### 1.2 Budget per 64-byte packet
Instruction counts are from the disassembly of `fw/build/patch.elf` (batch E, 0x0804B1D0-0x0804B290
single-channel path, `feed_usb` 0x0804ACEC) and, for the installed build, estimated from
`decode_ui.c.pre_e:193-197`. [code for counts, inferred for times]

| Term | Instructions | Where it runs | Time, zero-wait |
|---|---|---|---|
| 64 FIFO bus cycles | - | EXMC | 64 × ~18 HCLK ≈ 9.6 µs |
| 64 × stock read body (4 instr, bx) | 64 × 5 | below 0x08040000 | 64 × ~8 cycles ≈ 4.3 µs |
| 64 × `fifo_read` loop (call, hash, clip, indirect call) | 64 × 21 (installed: ~12) | patch, above 0x08040000 | 64 × ~36 cycles ≈ 19 µs (installed ~14 µs) |
| 64 × `feed_usb` | 64 × 9 | patch, above 0x08040000 | 64 × ~21 cycles ≈ 11 µs |
| FUN_08030420 + FUN_080302AC entry | ~40 | below 0x08040000 | 0.5 µs |
| FUN_080437DC + packet-memory copy | ~270 | above 0x08040000 | ≈ 3.5 µs |
| wait for the host's next IN token | - | host | unknown |
| IN token + DATA (64 B) + ACK on the wire | - | bus, 12 Mbit/s | 35 + 547 + 19 bits + stuffing + turnarounds ≈ 52-58 µs |
| USB interrupt up to flag = 0, return from the wait | ~200 + ~30 | above / below 0x08040000 | ≈ 3 µs |
| **Sum** | ~2390 above 0x08040000 (installed ~1810) | | **CPU 46-51 µs + wire ≈ 55 µs ≈ 105 µs** |

- Predicted from the code: about 105 µs per packet = 9.5 packets/ms ≈ 610 kB/s, plus the host's
  poll latency. [inferred]
- Measured: 4000 bytes in 14-16 ms from the 4-byte header to the last byte = 233-246 µs per packet
  if all of it were packets. [measured] That interval also contains the FPGA readout setup, which
  runs after the header: 0x39 = 1, wait 0x4E, window, 0x3A = 1, wait 0x3B
  (`fw/decode_ui.c:223-227`); each wait polls and sleeps to the next 1 ms tick (FUN_08023B18,
  `mcu_app_decomp.c:15879`). [code] Its duration is not in the code; with 0-2 ms the true
  per-packet time is 208-246 µs. The "exactly 4 per ms" is therefore not established. [inferred]
- **Largest known term: wire time (≈ 55 µs). Largest known CPU term: the per-sample patch code
  (25-30 µs), then the FIFO reads (≈ 14 µs). The stock send and interrupt path is small (≈ 7 µs).**
  [inferred]
- **Largest term overall: the ≈ 130 µs (105-145 µs) the code does not account for.** [inferred]

### 1.3 What the code cannot settle
- **H1, slow execution above 0x08040000.** All four patch regions start at 0x0804A498 or higher
  (`fw/link.ld:8-11`), and the stock USB core and interrupt (0x080434E0-0x08044100) lie above
  0x08040000 as well. [code] The project notes call this the "wait-state region"
  (`NOTES.md:181-182`, `mcu_peripherals.md:66`, both marked inferred there). The slow-down factor is
  in no local file, and web searches for the vendor's wording or a measurement found nothing
  usable. To explain all of the gap it would have to add about 72 ns to each of the ~1810
  instructions per packet, i.e. that region would run roughly 7 times slower. [inferred]
- **H2, host poll timing.** After each packet STAT_TX is NAK until the firmware has read 64 samples
  and re-armed, so the host's next IN is always NAKed at least once. [inferred from the code path
  above] When a host retries a NAKed full-speed bulk IN is its own choice. A retry on the next
  125 µs microframe gives exactly 125 µs per packet if the device is ready within about 70 µs, and
  exactly 250 µs if it needs 70-195 µs. With the ~50 µs of CPU from the table that would be
  125 µs, not the 235 µs seen, so H2 needs either some of H1 or a retry period of 250 µs.
  [inferred]
- Cases used below: **(a)** host re-polls at once, H1 explains the gap; **(b)** host re-polls per
  microframe and the device needs 70-195 µs; **(c)** host re-polls every 250 µs whatever the device
  does. Section 5 lists the measurements that separate them.

### 1.4 Side finding: a host that stops reading
Each unread packet costs the 92 ms timeout and the transfer continues with the next packet:
4K = 63 packets ≈ 5.8 s, 8K = 126 packets ≈ 11.6 s, `:SNAP?` = 2400 packets ≈ 220 s. The watchdog
(19.2 s nominal, 12.8-25.6 s, kicked only by the main loop, `mcu_peripherals.md:38`) would reset the
MCU during an unread `:SNAP?`, and a reset switches the scope off. [inferred from code, not tested]
Any new sender should stop at the first timeout.

---

## 2. Changes inside the patch, ranked by gain against risk

Rates per case; "ideal" = host re-polls at once and code above 0x08040000 runs at full speed (upper
bound, it contradicts today's measurement). All figures [inferred]. Today: 265 kB/s [measured].

| # | Change | (a) | (b) | (c) | ideal | RAM | Stack | Code |
|---|---|---|---|---|---|---|---|---|
| A | Tight direct FIFO loop + split send, fill overlaps the packet in flight | ~640 kB/s | 512 kB/s | 256 kB/s | ~970 kB/s | 0 | about 130 B less | 150-200 B |
| A' | Tight direct FIFO loop only, `fw_usb_send` kept | ~480 kB/s | 256 or 512 (borderline) | 256 kB/s | ~800 kB/s | 0 | about 80 B less | ~80 B |
| D | Block mode: fill a borrowed 4 KB buffer, one stock send of the whole block | ~710 kB/s | 512 kB/s | 256 kB/s | ~1.0 MB/s | 0 own, 4 KB borrowed | less | ~100 B |
| B | A + own packet-memory copy and endpoint register write | ~700 kB/s | 512 kB/s | 256 kB/s | ~1.0 MB/s | 0 | as A | +80 B |
| C | Polled sender, USB interrupt masked during the transfer | ~900 kB/s, from RAM 1.0-1.1 MB/s | 512 kB/s, more only if no NAK at all | as (b) | 1.0-1.1 MB/s | 0 | +~120 B if run from RAM | ~250 B |
| F | Double-buffered IN endpoint | up to the bus limit | same | same | 1.2 MB/s | - | - | not possible within the patch rules |

**A. Tight direct fill + split send (recommended first step).**
- What changes: `:MEMory?` gets its own loop for one channel:
  `b[i] = *(volatile int16_t *)(0x60000000 + (reg << 17))`, 64 times, no call, no hash, no feed
  callback: 4 instructions and about 27 HCLK per sample, 14 µs per packet instead of ~45 µs, and
  256 instead of ~1900 instructions above 0x08040000. The send is split: start = write 2 to
  0x2000061C and call FUN_080437DC(*0x20000014, 0x81, b, 64); wait = poll 0x2000061C. Order per
  packet: fill, wait for the previous packet, start. FUN_080437DC copies the data out before it
  returns and the interrupt only advances the pointer, so the same 64-byte buffer can be refilled
  at once. [code for the stock behaviour, inferred for the design]
- Gap left between two packets: interrupt (~200 instr) + FUN_080437DC with copy (~270 instr):
  ≈ 7 µs zero-wait, ≈ 42 µs in case (a). [inferred]
- Cost: no RAM. The frames of `fifo_read`, `feed_usb`, FUN_08030420 and FUN_080302AC leave the
  chain. One more stock entry point (0x080437DC) and two stock RAM cells (0x2000061C, 0x20000014)
  join `fw_api.h`. No stock code changes.
- What could go wrong: (1) starting a packet while the previous one is still VALID overwrites
  packet memory mid-transmission, so always wait first. (2) A patch-side wait loop runs above
  0x08040000 and may be far slower than the stock one; bound it with `FW_MS` (about 100 ms) and
  abort the whole transfer at the first timeout, then leave readout mode (0x39 = 0, 0x4D = 1).
  (3) The clip warning and the hash are no longer produced for `:MEMory?`; `scpi_memory` discards
  the hash today (`fw/decode_ui.c:1562`). (4) `:MEMory DIFF` needs the two-register variant with
  the difference arithmetic. (5) A command sent during the transfer still stalls the packet in
  flight (section 1.1).

**A'. Direct read only.** Candidate "read the register directly" on its own. Replacing just the
call saves about 10 of ~83 cycles per sample (about 12 %); the gain comes from removing the
callback, hash and clip work with it. Smallest change, but in case (b) the preparation time lands next to the
70 µs limit, so it may or may not double the rate. [inferred]

**D. Block mode through the library's own chaining (alternative to A).** The stock interrupt sends
the remainder of a longer transfer itself (0x08043BFC-0x08043C06) [code]; the drive identity uses
exactly this for 4096-byte blocks (FUN_080437DC(…, 0x2000E8D4, 0x1000), `mcu_app_decomp.c:38210`)
[code]. Fill `FW_FILE_SCRATCH` (4132 B, `fw/fw_api.h:89-93`) with up to 4096 samples (≈ 1 ms), send
once, wait for the flag; 8K in two blocks. Same rate class as A with less code. Costs: the buffer
is the firmware's only file object, so not while Log is on; a timeout while the interrupt is still
chaining sends garbage once the buffer is reused. Prefer A.

**B. Own packet-memory copy and register write.** Write the 32 words to 0x40006160, the count to
0x40006014 and STAT_TX = VALID as `(r & 0x8FBF) ^ 0x30` instead of calling FUN_080437DC. Saves
about 140 instructions in the gap: ~10 % in case (a), nothing in (b)/(c). Risks: the endpoint
record must still hold the right remaining length or the stock interrupt chains a second packet; a
wrong write can flip the data toggle or drop a pending receive flag. Not worth it alone.

**C. Polled sender with the USB interrupt masked.** Mask IRQ 20, poll CTR_TX in the endpoint
register, clear it, copy, re-arm; unmask at the end. The gap shrinks to the patch's own ~150
instructions (≈ 13 µs in case (a), ≈ 3 µs if that routine runs from RAM, e.g. copied to the stack).
This is the only patch-level route to 0.9 MB/s and above. Risks, highest of all: no SOF, reset,
suspend, EP0 or command handling for the 4-16 ms of a transfer; one wrong toggle write stalls the
pipe; an interrupt left masked means USB is dead until power-off, and USB is the only update path
now (the stock drive mode and safe mode would remain). Only after section 5 shows the host
re-polls at once.

**F. USB peripheral setup (the "one packet per poll" limit).** The limit is the single-buffered
endpoint: after every ACK the hardware sets STAT_TX to NAK and needs a software re-arm. [inferred
from the code above] Double buffering lets the next packet be loaded during transmission, but it
needs an endpoint number used in one direction only, and IN 0x81 and OUT 0x01 share endpoint 1.
[code] Moving IN to 0x82 means changing the descriptor, the class init (0x0803027C), the hard-coded
0x81 in FUN_080302AC (0x080302C6), the OUT handler and every host tool: stock code outside the hook
sites. Not available.

**Not a link change, but the cheapest gain for decoding:** send less. One bit per sample after the
threshold turns 8000 samples into 1000 bytes (16 packets, about 4 ms at today's rate). Lossy for
analog use. [inferred]

---

## 3. Upper bounds

- **Full-speed bulk, theory:** 19 packets of 64 bytes per 1 ms frame = 1216 bytes/ms ≈ 1.2 MB/s
  (USB 2.0, table of bulk transfer limits; ≈ 52.6 µs per transaction). [inferred]
- **This peripheral, practice:** single buffer, so one NAKed IN (≈ 6 µs) plus the re-arm gap per
  packet. With a 5-10 µs gap: about 15 packets/ms ≈ 0.95-1.0 MB/s on a host that re-polls at once.
  On a host that re-polls per microframe: 8 packets/ms = 512 kB/s, unless the re-arm beats the
  host's next IN token. [inferred]
- **FPGA FIFO over EXMC as configured:** 17-19 HCLK per read = 6.3-7 million reads/s on the bus;
  with a 4-instruction copy loop about 27 HCLK = 4.4 MSa/s (64 samples in 14 µs, 8000 in 1.8 ms).
  That is at least 3.5 times the USB bus limit, so the FIFO is not a bottleneck once the per-sample
  code is gone. [inferred]
- **The 25 ms before the first byte** is the wait for the main loop, not a fixed cost:
  - The OUT packet is split and queued inside the USB interrupt (FUN_080301E4 → FUN_0801D644 →
    FUN_08015438). [code]
  - Commands run only in FUN_0801C4AC, once per main-loop pass, all ready slots in one go
    (`mcu_app_decomp.c:12022`; loop order in `main`, `:35695-35717`: keys, display with flush,
    acquisition, SCPI). [code]
  - The first bytes are the 4-byte length, sent before any FPGA access
    (`fw/decode_ui.c:1557`). [code] So the 25-28 ms contain no FPGA readout setup; that sits inside
    the 14-16 ms transfer.
  - Expected: anything from ~0 to one pass, depending on when the command arrives. The steady
    25-28 ms come from the script's fixed 200 ms sleep after the previous transfer: any pass time T
    with k·T ≈ 226 ms fits (28, 32, 38 or 45 ms). Earlier notes saw about 26 passes/s with the
    tracer build (`NOTES.md:314`); back-to-back screen queries take 48-49 ms each [measured], which
    is one pass plus the handler. [inferred]
  - What a pass spends: the flush alone is 19 200 bus writes ≈ 3 ms (`mcu_app_decomp.c:35254`); no
    delay call lies on the normal path; the rest is rendering and per-pass work, not profiled here.
    [code for the absence of delays, inferred otherwise]
  - Can it shrink? Not with the existing hook sites: `overlay_flush` and `decode_task` sit directly
    before and after the SCPI step, so a second queue service there gains nothing. A command that
    returns several captures pays the wait once. [inferred]

---

## 4. Streaming

### 4.1 Is there a continuous mode?
- Every sample path in the stock firmware is the window engine: set start / step / count
  (0x1C-0x25), request (0x3A = 1), wait ready (0x3B), pop the FIFO (0x4B / 0x4C). Users:
  `read_samples` 0x080400B0 (screen queries, at most 600 values), FUN_0803FE94 (export),
  FUN_0803FEE0 (reference save), one histogram reader (`mcu_app_decomp.c:38735, 38612, 38636,
  24245`). None runs periodically. [code]
- **Roll mode** (FUN_08040A3C, `:39372`): entered when the timebase index is ≥ 24 (100 ms/div) with
  AUTo sweep and XY off; writes 0x26 = 1 and forces the horizontal offset to 50. [code] During roll
  the firmware reads only register 0x3F once per pass (FUN_08040B14, `:39411`), multiplies it by
  the samples-per-column factor and clamps the result to the depth; the FPGA draws the trace
  itself. **The stock firmware reads no samples in roll mode.** [code]
- Sample rate in roll mode: the record is 16 divisions (20 µs/div ↔ divider 10 = 12.5 MSa/s at 4K;
  1 MSa/s at 500 µs/div with 8K), so 100 ms/div gives 2.5 kSa/s at 4K and 5 kSa/s at 8K, and less
  at slower timebases. [inferred from `fpga_map.md:53-57`, `NOTES.md:50, 454`]
- The record stays limited to 4000 / 8000 samples = 1.6 s at 100 ms/div. That the FPGA keeps
  scrolling once it is full is expected but not visible in the MCU code. [inferred]

### 4.2 Could the patch forward roll samples without gaps?
- Rate is no obstacle: 5 kB/s against 265 kB/s. [inferred]
- Open points, none answerable from the code: whether a step-1 window can be read while roll runs
  (stock only reads the decimated display window while running; the stock export enters readout
  mode 0x39 while running and re-arms afterwards, `mcu_app_decomp.c:16176-16200`, which suggests
  readout mode interrupts acquisition); and how to line up two reads, because 0x3F counts in
  columns (10-20 samples) and stops at the depth. A gap-free splice would rest on overlap matching
  on the PC, not on a counter. [inferred]
- Changing the window registers also changes what the FPGA draws (`fw/decode_ui.c:311-319`), so
  every poll would have to restore them. [code]
- Verdict: at best a 5 kSa/s stream with unproven continuity; nothing faster. Writing 0x26 at
  faster timebases is untested. Already available with stock commands: poll
  `:DATa:WAVe:SCReen:CH1?` during roll for a min/max envelope, 300 columns per screen. [inferred]

### 4.3 Capture after capture
- Re-arm path from code: Normal sweep re-arms with `0x03 = 3` when 0x3C shows a trigger, once per
  main-loop pass (FUN_080217B0, `:14697-14707`). Single is armed by FUN_0801C800 → FUN_080421DC(0),
  ending in `0x10 = 1` (`:40988`); the patch's hunt calls it once per pass
  (`fw/decode_ui.c:742-746`). The arm sequence is arithmetic plus about 40 register writes, no
  delay call. [code] Estimated 0.1-1 ms. [inferred]
- Floor inside the FPGA: the pre-trigger count must fill before a trigger is accepted (2016 samples
  at 4K, offset 0, `fpga_map.md:55`), about 4 ms at 1 MSa/s with 8K. [inferred]
- So the minimum from the end of one capture to an armed next one is about 1 ms of firmware work in
  a tight on-device loop, or one main-loop pass (25-45 ms) through the stock or hunt paths. The
  ~60 acquisitions/s in the notes (`NOTES.md:532-534`, method not recorded) is 16.7 ms per cycle;
  it does not match the ~26 passes/s of `NOTES.md:314` and is unexplained. [inferred]
- Acquisition and readout alternate: there is one sample memory. [inferred]
- **Fraction of bus time at 1 MSa/s with 8000-sample captures** (8.0 ms of signal each; 8004 bytes
  take 30 ms at the measured 265 kB/s). All [inferred]:

| Scheme | Cycle | Coverage |
|---|---|---|
| PC drives it with today's commands (arm, status poll, `:MEMory?`; each waits for a pass) | 3 passes + 30 ms ≈ 110-165 ms | 5-7 % |
| PC sends `:MEMory?` and the re-arm in one packet each pass | 1 pass + 30 ms ≈ 56-75 ms | 11-14 % |
| On-device loop (new command), today's rate | 8 + ~2 + 30 ms ≈ 40 ms | 20 % |
| same at 512 kB/s | ≈ 26 ms | 31 % |
| same at 700 kB/s | ≈ 21 ms | 37 % |
| same at 1.0 MB/s | ≈ 18 ms | 44 % |
| same at the bus limit 1.216 MB/s | ≈ 16.6 ms | 48 % |

  These assume a trigger is available at once. Coverage rises at lower sample rates (roughly
  R / (R + fs): 73 % at 100 kSa/s with today's rate) but never reaches 100 %.

---

## 5. Measurements that would confirm or refute this

Only documented command forms (`analysis/device/scpi.md`, `fw/decode_ui.c:1247-1269`). One command
per packet unless stated. Timestamps with `time.perf_counter()` around every read.

1. **Steady rate and FPGA setup time.** While running: `:ACQuire:DEPMem 4K`, `:RUNNing STOP`,
   `:MEMory CH1`, then `:MEMory?` ten times, reading in 256-byte requests and keeping every
   (time, bytes) mark. Repeat with `:RUNNing RUN`, `:ACQuire:DEPMem 8K`, `:RUNNing STOP`. Fit a line
   to the marks after the 4-byte header.
   - Slope 256 kB/s within 1 % and marks 1.00 ms apart: host polls on a 250 µs grid (case (b) or
     (c)).
   - Any other slope (for example 270-300 kB/s): the host re-polls at once and the device is the
     limit (case (a)).
   - Line intercept minus header time = FPGA readout setup. Time(8K) − time(4K) = 4000 bytes of
     pure data.
2. **`:SNAP?` in scope mode**, same reading and timestamps. It comes as 40 bursts of 3840 bytes;
   take the rate inside a burst. Its per-packet device work is about half of `:MEMory?` (32 reads,
   ~950 instead of ~1810 instructions above 0x08040000).
   - About 6-7 packets/ms: case (a). Exactly 8.0: case (b). Exactly 4.0: case (c), or (b) with a
     very slow region; then change A alone will not help and item 3 matters.
3. **Another host path**, item 1 unchanged: behind a USB 2.0 hub, and on another PC or controller.
   A clearly different rate means the host's poll timing is part of the limit.
4. **Speed of patch code without USB in the result.** Flat input, stopped, `:DECode PROTO UART`.
   Send one packet `:TRIGger:STATus?\n:DECode RUN\n:TRIGger:STATus?\n` and time the gap between
   the two replies = one FIFO pass through `fifo_read` + `th_feed`
   (`fw/build/decode_ui.c.pre_e:280-293`: a flat line ends after the threshold pass). Ten times at
   4K and at 8K; drop gaps near zero (the queue wrapped and ran them out of order); check with
   `:DECode?` that the line shows `status=no-levels`.
   - The packet is 46 bytes; every command in it must end with `\n` (`scpi.md:26-33`).
   - (gap 8K − gap 4K) ≈ 2-3 ms: the patch code runs at full speed, H1 is wrong.
   - ≈ 9-11 ms: the region is about 7 times slower, H1 explains the USB rate.
5. **Main-loop period.** `:TRIGger:STATus?` round-trip time with the sleep before each send stepped
   from 200 to 260 ms in 3 ms steps, stopped and running. Expected: a sawtooth from about 1 ms up
   to one pass; its period is the pass time. Confirms the 25 ms is loop phase.
6. **Roll mode with stock commands.** `:HORizontal:SCALe 100ms`, `:TRIGger:SWEep AUTo`,
   `:RUNNing RUN`, slow signal on CH1; for 5 s poll `:DATa:WAVe:SCReen:HEAD?` (SLOWMOVE, RUNSTATUS)
   and `:DATa:WAVe:SCReen:CH1?`. Expected: SLOWMOVE climbs to the depth in about 1.6 s and stays;
   successive screens are shifted copies, about 250 columns/s. Confirms the roll figures in 4.1.
7. Optional, with traffic on the bus at `:HORizontal:SCALe 500us` and 8K: timestamps for the loop
   `:TRIGger:SWEep SINGle` → `:TRIGger:STATus?` until STOP → `:MEMory?`, 20 cycles. Expected
   110-165 ms per cycle.
