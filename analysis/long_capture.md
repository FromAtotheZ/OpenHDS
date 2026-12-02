# Capturing a serial message longer than 8000 samples (DMX512 frame) — study, 2026-12-01

Read-only study. Nothing was built, changed or sent to the scope. Sources: GigaDevice documents,
`extracted/mcu_app.bin` / `analysis/mcu_app_decomp.c` (stock app V2.5.1), `fw/`, the reports under
`analysis/`.

**Tags**
- **[DS p.N]** GD32F303xx Datasheet Rev 3.5 (Nov. 2026), download.gigadevice.com/Datasheet/.
- **[UM p.N]** GD32F30x User Manual Rev 3.4 (Dec. 2025), download.gigadevice.com/User_Manual/.
- **[code X]** read from the stock image (function address) or from a project file (file:line).
- **[notes X]** seen on the device earlier and recorded in the project notes; not re-checked here.
- **[measured]** only the figures given for this study (0.68 µs per sample, ~400 kB/s USB, 7 bytes of
  patch RAM free, 62.5 of 64 KB used, 1024-byte stack).
- **[inferred]** reasoning or estimate. **[sim]** = offline simulation on stored captures (a kind of
  inference; method in section 4.4).

**Short answer.** The MCU never sees the input signal and no FPGA register returns a live sample, so
nothing on the MCU side can sample "past" the FPGA. The realistic gains are: (1) decode at a lower sample
rate with a fixed-baud decoder (2 samples per bit = 16 ms, 1 sample per bit = 32 ms = a whole 513-slot
frame) — no FPGA unknowns, promising in simulation; (2) read more of the FPGA's sample memory than the
firmware shows, if it is deeper than 8000 (signs of that exist, one small test build settles it);
(3) stitch windows of a repeating frame with the post-trigger delay.

---

## 1. MCU facts that bear on this

| Item | Fact | Source |
|---|---|---|
| Memory | GD32F303VE: 512 KB flash (256 KB code area + 256 KB data area), **64 KB SRAM**, LQFP100, 80 GPIO. No other RAM exists; the patch's 7 free bytes are the real limit | [DS p.9-10, Table 2-2]; [measured] |
| Core | Cortex-M4 with FPU, 120 MHz, code flash at zero wait states | [DS p.7; p.45 §3.2] |
| USB | One **full-speed** device port (12 Mbit/s), 8 endpoints, 512-byte packet memory, double-buffered bulk endpoints possible. No high speed. Bus ceiling ≈ 1.2 MB/s; today ≈ 0.4 MB/s | [DS p.52 §3.16]; [UM p.782 §24.2]; ceiling [inferred, `usb_speed.md:222`]; today [measured] |
| ADC | 3 × 12-bit SAR, up to 2.6 MSPS (2.86 MSPS at 40 MHz ADC clock; 4 MSPS at 8-bit), 16 external channels on this package; source impedance ≤ 115 Ω at the shortest sample time | [DS p.7; p.47-48 §3.6; p.72-73 Tables 4-25, 4-26] |
| Timers | TIMER1-4 general (4 capture channels + external trigger each), TIMER0/7 advanced, TIMER5/6 basic; all 16-bit; 8.4 ns resolution at 120 MHz; external clock ≤ 60 MHz | [DS p.9 Table 2-2; p.49 §3.10; p.86 Table 4-48] |
| USART | 3 USART + 2 UART, up to 7.5 Mbit/s, LIN break detection, DMA except UART4. Baud = PCLK / (16 × divider), 12.4-bit divider, so 250 000 baud is exact (120 MHz/16/30 or 60 MHz/16/15) | [DS p.51 §3.14]; [UM p.443 §17.3.2]; divider values [inferred] |
| DMA | DMA0 7 channels, DMA1 5 channels; serves timers (capture to memory), ADC, USART, SPI | [DS p.48 §3.8]; [UM p.218-219 §10.4.9] |
| EXMC | 16-bit bus. Async mode 1 read = (ASET+1) + (DSET+1) + 2 HCLK. Fastest specified read: NE low 40.5-42.5 ns (ASET 0, DSET 1). The firmware uses ASET 5, DSET 10, BUSLAT 2 = 19 HCLK ≈ 0.16 µs per read plus 3 HCLK turnaround, about 5.5 M reads/s | [UM p.611 Fig. 21-6]; [DS p.82 Table 4-40]; settings [code FUN_08037670]; rate [inferred] |
| EXTI | 16 lines, any GPIO | [DS p.9; p.49 §3.9] |

What the stock firmware uses of this: SysTick, EXMC, SPI0/1, USART0 (115200, serial SCPI), USART1
(9600, DMM chip), ADC0 on PC3/PC5, USBD. **No timer, no DMA, no EXTI, ADC1/2 off.**
[code, `device/mcu_peripherals.md:24-44`] So timers, DMA, two ADCs and three USART/UARTs are free,
but (section 2) none of their pins is known to carry the signal.

## 2. Does the MCU see the input signal or anything derived from it?

**No, as far as the code and the pin list show.** The scope inputs end in the FPGA; the MCU talks to
the FPGA only through the register bus.

| Candidate | Use today | How sure |
|---|---|---|
| EXMC data bus (PD0/1/8-10/14/15, PE7-15) | register reads and writes only | [code FUN_080394DC, FUN_08037670] |
| PB12-PB15 (SPI1, shared with the FPGA's config flash) | floating at boot; SPI1 only for the checksum read | [code FUN_080394DC, FUN_0802FEA4] |
| PA3 USART1_RX | ASCII readings from the DMM chip, 9600 baud | [code 0x08021D08] |
| PA10 USART0_RX | serial SCPI console input; pad not located on the board | [code 0x08021C84]; location open |
| PC3 (ADC IN13), PC5 (ADC IN15) | drift sensor, battery voltage; polled, 8.4 µs per conversion | [code FUN_08028174]; sensor identity [inferred] |
| PA0, PB0, key matrix pins | power key, charger status, keys | [code] |
| Interrupt lines | only SysTick, USART0, USART1, USBD. No EXTI, no "acquisition done" or trigger interrupt: the firmware polls FPGA 0x3C / 0x3E once per main-loop pass | [code vector table 0x0800C800, FUN_080217B0, FUN_0804132C] |
| Timer inputs / capture / external trigger | none: no timer is clocked | [code, RCU enable list `mcu_peripherals.md:68-81`] |
| Frequency counter input | inside the FPGA (registers 0x41-0x48, 0xD4/0xDE); the MCU reads counts | [code FUN_0803A954] |
| PA8, PB2, PB10, PB11, PC4, PC6-PC12, PD2 (untouched by app and bootloader); PA15, PB3, PB4 (JTAG pads on CO4) | never configured or read. Their alternates would suit a hook (PC6-9 = TIMER7_CH0-3, PC11 = UART3_RX, PD2 = UART4_RX / TIMER2_ETI, PB11 = USART2_RX, PC4 = ADC IN14), but **where they go on the board is unknown** | untouched [code `mcu_peripherals.md:124`]; alternates [DS p.30-36 Table 2-5]; wiring unknown |

A spare FPGA-to-MCU line cannot be ruled out from code, but nothing points to one: every status the
firmware needs is polled over the bus. A later test build could read the 13 untouched pins with
pull-up and pull-down while the scope triggers (a floating pin follows the pull, a driven one does
not). [inferred]

## 3. Is there an FPGA register with a live sample or a short fresh measurement?

**None found.** What was checked:

- **Factory ADC test** `:PRACTISE:ADCTest` (FUN_0802F7CC → FUN_0803C1B4): steps the ADC delay value,
  sets the CH2 thresholds (0x35/0x36), waits, then polls **0x3C** (trigger status) for up to 500 ms.
  Pass or fail is "did it trigger". It reads no sample. [code 0x0802F7CC, 0x0803C1B4, 0x0803C058]
- **Self-calibration** (FUN_0802D26C → FUN_0800E3BC, `:Selfcorrec`): per step 300 ms wait, force
  trigger (0x30), 100 ms wait, then FUN_08039A24 = the 32-bit **sum of the 600 screen points**
  (0x68/0x6A) divided by 600. A statistic of a finished block capture, about 0.4 s per reading.
  [code 0x0800E3BC, 0x08039A24]
- **Frequency counter** (FUN_0803A954, FUN_0803ADA8): on this board (`DAT_20002039 == 'U'`) an edge
  count (0xD4/0xD5) and a tick sum (0xDE/0xDF) that the code scales with the *sample rate*, so the unit
  works on the decimated acquisition stream; the other pair (0x41-0x48) counts periods against 125 MHz.
  Both give a frequency, not data. [code 0x0803A954]
- **Measurements**: max / min / sum of the screen record (0x62-0x6B), amplitude and mean (0xB0-0xB3),
  second max / min (0xDA-0xDD), timing sums with an edge count ≤ 40 (0xE0-0xF1), sum of squares
  (0xF4-0xF7). All are aggregates per acquisition; 0xAE = 1 freezes them together with the acquisition.
  [code FUN_08039A24, FUN_08039628, FUN_0803982C; notes `fpga_map.md:18-43, 76`]
- **Multimeter**: ASCII lines from a separate chip on USART1; unrelated to the scope ADC.
  [code 0x08021D08]
- **Read-side map**: with the CPU halted every address was read; unimplemented ones return 0xFFFF. The
  implemented ones are all explained (0x0B always 1, 0x3D/0x40 always 0, 0x64/0x67 always -1 are the
  only idle ones). [notes `fpga_map.md:12-43`]

Had such a register existed: one bus read is ≈ 0.16-0.18 µs (section 1), a read-plus-decode loop is
0.68 µs per sample [measured] = 1.47 MSa/s = 5.9 samples per DMX bit, which would be enough. Jitter:
SysTick (1 kHz, 15 counters plus a key-scan phase) and the USB interrupt (start-of-frame every 1 ms
with a host attached) would each open a gap of a few µs, i.e. about one bit [inferred from
FUN_080304E4, FUN_08043ED0]; a 23 ms poll would need interrupts masked (the tick loses up to 23 ms,
USB answers late). This is moot without the register.

## 4. Acquisition modes that stretch time

### 4.1 What the modes are
- Only two modes exist: `SAMPle` and `PEAK` (keyword table 0x08047D7C). [code 0x0801C684]
- `SAMPle` stores one point sample per slot: deep downloads and zoomed views of a stopped capture are
  plain consecutive samples. [notes `NOTES.md:53-55`]
- `PEAK` does exactly one thing on the MCU side: FPGA 0x2B = 1 (plus a re-arm in roll mode). The
  sample-rate table, depth, pre/post-trigger counts and readout are the same in both modes.
  [code FUN_0800EB0C; notes `captures/fpga_probe_batch2.txt:64`]
- So **what a memory slot holds in PEAK (a min/max pair per two slots, alternating max and min, or
  something else) is not visible in MCU code** and was never looked at in a `:MEMory?` download.
  Unknown; test P in section 6.4.
- The 300 (max, min) pairs of `:DATa:WAVe:SCReen` are a different thing: the readout window engine
  computes them from stored samples (0x1E = samples per pair), in both modes.
  [code FUN_080421DC; notes `NOTES.md:36-37, 321`]
- Roll (0x26) is section 6. There is no averaging or high-resolution mode in the code. [code]

### 4.2 Timebase against sample rate (this unit: `_LS`, model digits "20")
Read from the flash table 0x08047D30 (38 entries per depth, index into the MSa/s table 0x08047B50),
chosen by FUN_0800E854 for this model whatever the channel count. Divider: FPGA 0x12 = 125 MHz / rate.
[code 0x0800E854, 0x08015F48] The record is 16 divisions at every timebase from 500 ns/div up
(12.8 div in a few cases at 5-50 µs/div). From 100 µs/div up, 8K samples exactly twice as fast as 4K,
so **8K never lengthens the window**. [code, table]

| Timebase | 4K: rate, window | 8K: rate, window | Samples per 4 µs bit (4K / 8K) |
|---|---|---|---|
| 100 µs | 2.5 MSa/s, 1.6 ms | 5 MSa/s, 1.6 ms | 10 / 20 |
| 200 µs | 1.25 MSa/s, 3.2 ms | 2.5 MSa/s, 3.2 ms | 5 / 10 |
| **500 µs** | 500 kSa/s, 8 ms | **1 MSa/s, 8 ms** | 2 / **4** (today) |
| **1 ms** | 250 kSa/s, 16 ms | **500 kSa/s, 16 ms** | 1 / **2** |
| **2 ms** | 125 kSa/s, 32 ms | **250 kSa/s, 32 ms** | 0.5 / **1** |
| 5 ms | 50 kSa/s, 80 ms | 100 kSa/s, 80 ms | – / 0.4 |
| 10 ms | 25 kSa/s, 160 ms | 50 kSa/s, 160 ms | – |
| 50 ms | 5 kSa/s, 0.8 s | 10 kSa/s, 0.8 s | – |
| 100 ms (roll with Auto) | 2.5 kSa/s, 1.6 s | 5 kSa/s, 1.6 s | – |

The FPGA actually records 4032 / 8064 samples (pre + post count; 2016 + 2016 seen live at 4K); the
firmware and the patch read 4000 / 8000. [code FUN_0802100C; notes `fpga_map.md:55-57`]

### 4.3 Longest decodable window for 250 kbaud
| Setting | Window | Holds | Method | Status |
|---|---|---|---|---|
| 500 µs/div, 8K, SAMPle | 8 ms | BREAK + ~176 slots | today's decoder (4 samples/bit, 3-sample majority) | in use [notes `NOTES.md:454`] |
| 1 ms/div, 8K, SAMPle | 16 ms | BREAK + ~358 slots; any RDM packet (max 11.3 ms) | fixed 250 kbaud, 2 samples/bit: both samples after a start edge lie inside the same bit; take one, use the other as a check | [inferred] + [sim] |
| 2 ms/div, 8K, SAMPle | 32 ms | **a whole 513-slot frame (22.8 ms)** with 9 ms to spare | fixed 250 kbaud, 1 sample/bit: sample n after the first low sample is bit n | [inferred] + [sim]; weakest point is the sample landing on an edge |
| 5 ms/div, 8K | 80 ms | ~3.5 frames | no data; BREAK positions to ±10 µs (a BREAK is ≥ 8 low samples, data at most 4), so frame period and gaps | [inferred] |
| PEAK at any of these | same | same | only useful if a slot pair turns out to be (max, min) of a known interval; for decoding, point samples are at least as good | unknown format; [inferred] |

Why today's firmware stops at 4 samples/bit: `decode_capture` refuses below 2.5 samples per bit
(`fw/decode_ui.c:428`), DMX mode always uses auto-baud (`:392`), the slicer drops pulses shorter than
2 samples (`:333`), and at 2 samples/bit `dec_feed` would sample each bit at its second sample only
(`fw/decoder.c:107-119`). These are decoder choices, not hardware limits. [code]

### 4.4 Simulation on stored captures [sim]
21 stored 1 MSa/s captures of the user's bus (`fw/test/data/*.bin`, 8000 samples each, one complete
RDM request each, noisy single-ended A line) were decimated by 2 (both phases) and by 4 (all four
phases), which is what plain decimation in the FPGA would store at 500 and 250 kSa/s, and decoded with
a minimal fixed-baud decoder (hysteresis slicer, no minimum pulse). Criterion: the RDM checksum.

| Rate | Runs | RDM packet with a valid checksum |
|---|---|---|
| 1 MSa/s (reference) | 21 | 21 |
| 500 kSa/s, first sample of each pair | 42 | 42 |
| 500 kSa/s, second sample (what today's `dec_feed` would take) | 42 | 41 |
| 250 kSa/s | 84 | 83 |

The stored generator DMX capture (`fw/test/data/gen_dmx_1M_inverted.bin`, as found on 2026-12-01,
114 slots in view) gave the identical slot list at 4, 2 and 1 samples per bit in every phase; that
source shares the sampler's clock, so it says nothing about drift.

Limits of this result: packets of ~30 bytes (1.3 ms) only, from the crystal-timed controller; one bus;
plain decimation assumed; each decimated stream was sliced on its own. Not covered: phase drift over a 22 ms frame. A 50 ppm clock difference moves
the sample point by 1.1 µs (0.28 bit) across a frame, so at 1 sample/bit a capture can have a stretch
of slots sampled on the edges; DMX has no checksum, so such slots can only be flagged by framing and
settled by repeating the capture. At 2 samples/bit one sample is always ≥ 1 µs from an edge. Script
(session scratch, may be cleared; the method above is enough to redo it):
`C:\Users\you\AppData\Local\Temp\claude\371ba76dcf8ed7e0\a9a297c1-8b7b-4fe0-b01c-1a2b92b06cd1\scratchpad\long_capture\sim_rdm.py`

## 5. Trigger

### 5.1 Every trigger-related register the code writes
| Reg | Content | Source |
|---|---|---|
| 0x31-0x32 (32-bit) | bits 0-7 = edge (0 rising, 1 falling; only bit 0 ever set), bits 8-11 = type (always 0), bits 12-13 = sweep (0 Auto, 1 Normal, 2 Single), bits 14-16 = source (0 CH1, 1 CH2), bits 17-19 = a field always written 0, bits 20-31 never written | [code FUN_08042C5C] |
| 0x2F | trigger coupling, 0 DC / 1 AC | [code FUN_08042C5C] |
| 0x33/0x34, 0x35/0x36 | CH1 / CH2 upper and lower threshold. Rising: level, level - 12. Falling: level + 12, level. Level clamped to ±4 div | [code FUN_08021468, FUN_08021654] |
| 0x30 | force trigger: 1, or 2 with source CH2 | [code FUN_08015C94] |
| 0x10 | 1 = arm (written at the end of the apply routine, after ~40 other register writes) | [code FUN_080421DC] |
| 0x03 | 3 = re-arm (written when Normal has triggered), 1 = Single armed / slow-timebase wait | [code FUN_080217B0, FUN_080421DC] |
| 0x15-0x16 / 0x17-0x18 | pre / post-trigger sample counts: pre = total/2 - delay (not below 0), post = total/2 + delay, total = 4032 / 8064 | [code FUN_0802100C, FUN_080421DC]; values [notes `fpga_map.md:55-56`] |
| 0x24 | fine trigger-position correction from calibration | [code FUN_080421DC] |
| 0x2D, 0xAE | run/stop; acquisition hold (freezes acquisition while 1) | [code FUN_08040598, FUN_08016048]; [notes `fpga_map.md:76`] |
| read 0x3C, 0x3E | trigger status (0 = none, tested against 0 and 1 by the code, 3 seen live); acquisition stopped | [code FUN_080217B0, FUN_0803A954, FUN_0804132C]; [notes `fpga_map.md:22`] |

Unexplained: (a) the type field and bits 17-19 of 0x31: any non-zero type stops all triggering on this
unit, bits 17-19 change nothing; a search over types 1-15 with width guesses found no trigger
[notes `NOTES.md:532-540`]. (b) Bits 1-7 of the edge field and bits 15-16 of the source field were
never set by code or by a test. (c) **Register 0x19** is in the firmware's own register list (flash
0x08047EE0, between 0x11 and 0x3C in the acquisition group) and no code touches it; it was tried only
as a width parameter together with non-zero types, never as a holdoff with the edge type.
[code, table at 0x08047EC8; notes `NOTES.md:535-537`]

### 5.2 Holdoff, pulse width, qualified trigger
**Nothing in the code**: the Trigger menu and the SCPI tree have source, edge, coupling, sweep, level
and Force only [code `device/scpi.md:200-212`, `stock_menus.md:261`]. An edge trigger on a running DMX
line fires on any of the thousands of edges in a frame, so a capture starts on the BREAK only by
chance or by software:
- **Decode-qualified re-arm** (the existing hunt) keeps captures that contain a BREAK; it cannot place
  a *delayed* window, because a delayed window has no BREAK in it to check. [code `fw/decode_ui.c`]
- **Software holdoff** (new): the trigger fires on the first edge after the FPGA is armed and the
  pre-trigger count has filled. With rising edge, a pre-trigger count near 0 (offset ≥ +8 div) and an
  arm moment placed inside the BREAK, the trigger is the BREAK-to-MAB edge of that very frame. The arm
  moment is the previous trigger time plus (frame period - ~60 µs); the trigger time of a capture is
  its stop time (poll 0x3E in a tight loop, a timer or the core cycle counter as clock) minus the
  post count. Tolerance is the BREAK length (≥ 88 µs; 180-204 µs on the user's controller
  [notes `NOTES.md:510`]); a wrong lock walks back to the MAB edge by itself. Unknown: the FPGA's delay
  from the arm write to "ready for a trigger", and how steady the source's frame period is. [inferred]
- **Register 0x19 as a hardware holdoff**: untested guess.
- **External break detector on CH2** (diode + R + C peak detector, ~60 µs time constant, trigger on
  CH2 falling): a BREAK (≥ 88 µs low) discharges it further than data can (≤ 36 µs low). Three parts,
  no firmware. [inferred]

### 5.3 Largest post-trigger delay
`:HORizontal:OFFSet` (in divisions) while running is clamped to
[-(depth/2) / spc, 5 000 000 / spc] counts, spc = samples per screen column, 25 counts per division
[code FUN_080167C0, setter 0x0801A9FC]. So the delay limit is **5 000 000 samples** at any timebase:
at 500 µs/div 8K (1 MSa/s, spc 20) that is 250 000 counts = **10 000 div = 5.0 s**, and -8 div the
other way. The FPGA takes it as a 32-bit post count (20016 seen for a 72 div delay at 10 µs/div)
[notes `fpga_map.md:56`]. Stitching a 23 ms frame needs 46 div: far inside the limit.

## 6. Roll mode

### 6.1 What the code shows
- Roll starts when the timebase index is ≥ 24 (100 ms/div) with Auto sweep and XY off: 0x26 = 1,
  horizontal offset forced to 50 counts. [code FUN_08040A3C, FUN_080421DC]
- While rolling, the main loop reads only **0x3F** (samples so far, scaled and clamped to the depth) and
  the status registers; the FPGA draws the trace itself. **The stock firmware reads no samples in roll
  mode.** [code FUN_08040B14, FUN_08028048]
- The screen query (`:DATa:WAVe:SCReen:CHx?` → `read_samples` 0x080400B0: 0x3A = 1, wait 0x3B, FIFO,
  0x4D = 1) has no roll check, and the header carries `SLOWMOVE` = roll progress, so the vendor meant
  screen reads to work during roll. Whether the FPGA keeps sampling while it serves one is not visible.
  [code 0x080400B0, 0x0800FCAC]; intent [inferred]
- The only stock deep read (CSV export FUN_080242C4) enters readout mode (0x39 = 1, wait 0x4E) and then
  **re-arms the acquisition** (FUN_080421DC(0)) if the scope was running. The patch's `fifo_read` uses
  the same sequence and `:MEMory?` answers only when stopped (`fw/decode_ui.c:222-258, 1740`). So no
  existing path reads deep memory while the FPGA keeps writing. [code]
- Roll runs at 2.5 / 5 kSa/s at 100 ms/div (section 4.2): 50-100 DMX bits per sample. Even a gap-free
  roll stream is useless for 250 kbaud. 0x26 is a separate register from the divider 0x12, so roll at
  1 MSa/s could be tried from a test build, but then three more things must hold (the FPGA rolls at that
  rate, a step-1 window can be read without 0x39 while it runs, and two reads can be lined up). All
  unknown. [inferred]

**Answer:** from the code, no. At most a display-window read (min/max columns) may work during roll.

### 6.2 Safe device test (documented SCPI forms only; one command per packet)
Slow signal on CH1 (for example a hand-keyed level change every second).
1. `:TRIGger:SWEep AUTo`, `:ACQuire:DEPMem 8K`, `:HORizontal:SCALe 100ms`.
2. For 6 s, with timestamps: `:DATa:WAVe:SCReen:HEAD?` then `:DATa:WAVe:SCReen:CH1?`.
3. `:RUNNing STOP`, `:MEMory CH1`, `:MEMory?`, `:DATa:WAVe:SCReen:HEAD?`.
4. Restore: `:RUNNing RUN`, `:HORizontal:SCALe 500us`.

Expected: `RUNSTATUS` = `SCAN`; `SLOWMOVE` climbs to 8000 in 1.6 s and stays; successive screens are
shifted copies. If the shifts add up to the elapsed time (250 columns per second), the FPGA kept
sampling during the screen reads; if time is missing, a read pauses the roll. Step 3 shows whether a
stopped roll record reads back as 8000 plain samples. Roll forces the horizontal offset to 2 div and
restores it afterwards [code FUN_08040A3C].

## 7. Verdict: ranked options

| # | Option | Established | Guess | Confirming test | Firmware work |
|---|---|---|---|---|---|
| 1 | **Lower sample rate + fixed-baud decoder**: 1 ms/div 8K (2 samples/bit, 16 ms, ~358 slots) and 2 ms/div 8K (1 sample/bit, 32 ms, whole frame) | rate table [code]; `:MEMory?` already delivers such captures [code]; decoder limits are software [code]; simulation 42/42 and 83/84 [sim] | FPGA decimation is plain sample picking; phase drift over 22 ms at 1 sample/bit; behaviour on the noisy fixture replies | Test A (stock commands, host decode) | Host prototype first (small). On the scope: small to medium, about 100-200 lines: fixed 250 kbaud in DMX mode, limit 2.5 → 1, minimum pulse 1, phase pick at 2 samples/bit, paging past 232 events by re-reading the FIFO. No RAM |
| 2 | **Read more of the FPGA memory than 8000** | the window engine accepts a negative start and a count above the depth (`tools/device_decode_test.py:119-120`); data continues past the record [notes `NOTES.md:458-461`]; 312 samples in front of the record are distinct data, "not a loop" [notes `NOTES.md:905-914`]; pre + post = 8064; post count is 32-bit | that the physical memory is 16384 deep (the evidence says only "more than the record"), and that the older part is contiguous in time. If so: 16.4 ms at 1 MSa/s, 32.8 ms at 500 kSa/s (whole frame at 2 samples/bit with option 1's decoder) | Test W (tiny test build) | Test: ~20 lines (a start / count variant of `:MEMory?`). Full support: small |
| 3 | **Stitch windows of a repeating frame** with the post-trigger delay (0, 7, 14, 21 ms at 1 MSa/s; two windows with option 1 at 500 kSa/s) | delay range 5 s [code]; pre/post registers [code, notes]; one-write re-arm 0x03 = 3 in Normal [code] | FPGA arm latency; source period stability; the result is a composite of several frames (fine for a static scene, wrong for RDM) | software-holdoff lock seen at delay 0 (BREAK just before the trigger in every capture) | Large: timer, timed arm, lock loop, delay stepping, host or device stitching. Or none with a break detector on CH2 (section 5.2) plus host stitching over `:HORizontal:OFFSet` + `:MEMory?` |
| 4 | **Receive the bus with an MCU USART** through an external RS-485 receiver wired to a free RX pin | 250 000 8N2 is an exact divider [DS p.51], [UM p.443]; a BREAK reads as a framing error, length is unlimited, RDM included [inferred] | where a usable pad is: PA10 (serial console input, pad not located) or PC11 / PD2 / PB11 on the package | continuity check on the board | Medium, plus soldering. It bypasses the scope inputs, so it is a modification, not "what the hardware already has" |
| 5 | Roll at a fast rate, read while writing | 0x26 exists; screen reads have no roll guard [code] | three FPGA behaviours (section 6.1) | test build | Medium; low odds |
| – | **Not possible**: polling a live sample (no register), MCU ADC / timer / interrupt on the signal (no pin), hardware pulse-width or holdoff trigger (none in code; other trigger types dead on this unit), buffering in MCU RAM (7 bytes free), gap-free USB streaming at 1 MSa/s (the FPGA stops to be read; USB tops out near the same rate) | sections 1-3, 5 | – | – | – |

Reading of the table: option 1 is the one to do first. It needs no FPGA cooperation, reaches a whole
frame in one capture at 1 sample/bit, and is robust at 2 samples/bit up to ~358 slots. Option 2 is a
cheap experiment that would double whatever option 1 gives. Option 3 is the fallback for a whole frame
at 4 samples/bit. "None of this works" does not apply, but one thing stays impossible: a whole
513-slot frame at ≥ 2.5 samples per bit in a single capture, unless option 2 finds deeper memory.

### 7.1 Device tests wanted
**Test A, no firmware change** (static DMX scene on CH1, DC, trigger as used today):
1. `:ACQuire:DEPMem 8K` (while running), `:ACQuire:MODe SAMPle`, `:MEMory CH1`.
2. For each of `:HORizontal:SCALe 500us`, `1.0ms`, `2.0ms`: ten times `:TRIGger:SWEep SINGle`, poll
   `:TRIGger:STATus?` until `STOP`, `:DATa:WAVe:SCReen:HEAD?` (keep SAMPLERATE), `:MEMory?` (save).
   Optional: `:HORizontal:OFFSet 8` first puts the trigger at the left edge of the record.
3. Host: decode the 1 ms and 2 ms files with a fixed-baud decoder and compare slot values with the
   500 µs files. Pass: slots equal apart from flagged ones; a 2 ms capture that contains two BREAKs
   shows the whole frame.
4. Ground truth, optional: generator output on CH1, `:DECode GEN DMX` (180 slots, slot k = k, every
   8.192 ms; it switches the output on), repeat step 2, then `:DECode GEN OFF`. Generator and sampler
   share the 125 MHz clock, so this checks the decoder, not the drift.

**Test P, no firmware change** (PEAK record format): same signal, `:ACQuire:MODe PEAK`,
`:HORizontal:SCALe 2.0ms`, one Single capture, `:MEMory?`; then `:ACQuire:MODe SAMPle`. Host: if every
even sample ≥ its odd neighbour over busy stretches (or the reverse), slots alternate max and min.

**Test R** = section 6.2 (roll).

**Test W, needs a small test build** (`:MEMory?` with a start and a count): generator DMX signal or
live traffic, 1 MSa/s, one Single capture with `:HORizontal:OFFSet 24` (post count ≈ 16 000), then read
20 000 samples from start -12 000. Host: the lag at which the data repeats is the physical depth; the
point where the waveform breaks is the stop position; everything between is usable record.

Later, only if option 3 is wanted: a build that timestamps arm and stop (0x3E) to measure the FPGA's
arm-to-trigger delay, and reads the 13 untouched MCU pins with both pulls while triggering.

## Open points
- What PEAK stores per slot (test P).
- Physical depth of the FPGA sample memory and what 0x1A really limits (test W).
- Register 0x19, bits 1-7 and 15-16 of 0x31.
- Whether a screen read pauses the roll (test R).
- Arm-to-ready delay of the FPGA after 0x10 = 1 / 0x03 = 3 / 0xAE = 0.
- Where the untouched MCU pins and the PA10 pad go on the board.
