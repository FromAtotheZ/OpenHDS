# HDS2202S (V2.5.1, LS board) — FPGA register map

Bus: EXMC bank 0, 16-bit; register `r` lives at `0x60000000 + r * 0x20000`.
32-bit values = `r` (low half) + `r+1` (high half); 48-bit = `r`, `r+1`, `r+2`.
Read and write decoders are separate: the same address can mean different things each way.

Evidence key: **L** = seen live (write tracer `fw/trace.c` + `tools/fpga_probe.py`, results in
`captures/fpga_probe_*.txt` and `captures/fpga_trace_settings.txt`; reads via SWD), **S** = from the
firmware code only. The firmware's own register list (flash 0x08047EC8) also names 0x0A, 0x19, 0x8F
and 0xAC, which no code touches.

## Read side (complete)

With the CPU halted (bus idle) every address was read once, except the four that pop data
(0x4B, 0x4C, 0x4D, 0xA3). Unimplemented addresses read 0xFFFF; while the CPU runs they echo the last
bus value (framebuffer pixels), so live scans must be compared against a halted scan.

| reg | content | ev. |
|---|---|---|
| 0x0B | always 1 (not used by the firmware) | L |
| 0x3B | readout data ready (wait-for-1 after 0x3A) | L,S |
| 0x3C | trigger / signal status (0 = no trigger, 3 seen) | L |
| 0x3D, 0x40 | read 0 in every state tried (unused) | L |
| 0x3E | acquisition stopped | L |
| 0x3F | samples so far (roll / slow timebase) | S |
| 0x41-42 / 0x43-44 | frequency counter A per channel (periods in gate) | L |
| 0x45-46 / 0x47-48 | frequency counter B (125 MHz ticks; 0x04000000 = gate expired) | L |
| 0x49, 0x4A | ready flags (polled before readout / screen pushes) | L,S |
| 0x4B / 0x4C | sample FIFO CH1 / CH2 — **reading pops data** | S |
| 0x4E | readout-mode acknowledge (after 0x39 = 1) | S |
| 0x62 / 0x65 | max of the 600-point screen record, CH1 / CH2 (signed counts) | L |
| 0x63 / 0x66 | min | L |
| 0x64 / 0x67 | read -1 always (in the list, unused) | L |
| 0x68-69 / 0x6A-6B | 32-bit sum of the 600 points (mean = /600) | L |
| 0xA3 | screen readback pixel FIFO (RGB565) — **reading pops data** | S |
| 0xA4 | screen readback chunk ready | S |
| 0xB0 / 0xB1 | amplitude = top - base (counts) — the `VAMP` measurement | L |
| 0xB2 / 0xB3 | mean (DC level, counts from ADC zero) — `AVERage`, auto-offset calibration | L |
| 0xD4,0xDE / 0xD5,0xDF | alternative frequency pair (edge count, summed ticks) | L |
| 0xDA,0xDB / 0xDC,0xDD | max / min of a second window | L |
| 0xE0-E7 / 0xE9-F0 | timing pairs (sum, count <= 40): period, +width, -width, rise, fall | L |
| 0xE8 / 0xF1 | levels for the timing units: low byte = top, high byte = base (signed 8-bit); 0xB0 = top - base | L |
| 0xF4-F5 / 0xF6-F7 | 32-bit sum of squares about the zero line (RMS) | L |

## Write side

### Acquisition and trigger
| reg | meaning | ev. |
|---|---|---|
| 0x03 | re-arm control: 3 = restart (Auto/Normal), 1 = Single armed / slow-timebase wait | L |
| 0x10 | 1 = arm a new acquisition | L |
| 0x11 | 1 = re-read stored memory into the display (stopped trace after a timebase change) | L |
| 0x12-13 | sample-clock divider (32-bit) | L |
| 0x14 | ADC lane multiplier 1/2/4/8. **Sample rate = 125 MHz x 0x14 / 0x12**; 8 (1 GSa/s) only with one channel on | L |
| 0x15-16 | pre-trigger samples (32-bit): 2016 at HOFFSET 0, 1516 at +2 div, clamps at 0 | L |
| 0x17-18 | post-trigger samples (32-bit): 2016 + delay (HOFFSET 72 div at 10 us/div -> 20016) | L |
| 0x1A-1B | memory depth 4000 / 8000 | L |
| 0x1C-1D | display window start | L |
| 0x1E-1F | display window step (decimation; samples per min/max pair) | L |
| 0x20-21 | display window count (600 values; 300 at the fastest timebases) | L |
| 0x22-23 | display window phase (signed) | L |
| 0x24 | fine trigger-position correction from calibration tables (-63 at 2 ns/div, 1 at 5 ns, 0 slower) | L |
| 0x25 | window mode + apply: bit0 apply; 5 at 5 ns/div, 0x0D at 2 ns/div (interpolation) | L |
| 0x26 | roll mode (100 ms/div and slower) | L |
| 0x27 | channel enable: bit0 CH1, bit1 CH2 | L |
| 0x2B | peak detect | L |
| 0x2C | XY mode (`:HORizontal:XY`) | L |
| 0x2D | 0 = run, 1 = stop | L |
| 0x2F | trigger coupling AC (thresholds re-centred on 0) | L |
| 0x30 | force trigger: 1 + source (2 with CH2) — Trigger menu page 2 "Force" | L |
| 0x31-32 | trigger control: bit0 falling, bit12 Normal, bit13 Single, bit14 source CH2 | L |
| 0x33 / 0x34 | CH1 trigger threshold upper / lower (hysteresis 12 counts) | L |
| 0x35 / 0x36 | CH2 trigger threshold upper / lower | L |
| 0x60 / 0x61 | first / last screen column drawn (0..299; roll moves 0x60) | L |
| 0x76 | refresh rate: 1 = Low, 0 = High (`:HORizontal:REFResh`) | L |
| 0xAE | **acquisition hold**: 1 freezes acquisition and the measurement registers, 0 resumes (toggled live with the CPU halted). The firmware holds it for 400 ms after a V/div change, channel on/off, or a position move while Normal waits, so relay/DAC glitches are not captured; rewritten 0 every frame otherwise | L |
| 0x7F | set together with 0xAE after V/div / channel changes; setting it alone changed neither acquisition nor the screen | L |
| 0xD6/0xD7, 0xD8/0xD9 | CH1 / CH2 hysteresis thresholds for the frequency/timing units (mid level +-4), every frame | L |
| 0xF2 / 0xF3 | the 0xE8 / 0xF1 levels written back, every frame | L |

### Front end
| reg | meaning | ev. |
|---|---|---|
| 0x29 | input relays, 2 bits per channel (CH1 bits 1:0, CH2 bits 3:2): bit0 = DC (0 = AC), bit1 = input grounded (GND or channel off) | L |
| 0x2A | per-channel range bit (from the V/div table) | S |
| 0x2E | bandwidth limit, active low: bit0 CH1, bit1 CH2 | L |
| 0x37 / 0x38 | zero line in counts per channel (reference for RMS) | L |
| 0x50 / 0x51 | position (offset) DAC per channel (~434 per division at 1 V/div) | L |
| 0x58 | 3-bit gain per channel (CH1 bits 2:0, CH2 bits 5:3) | L |
| 0x59 / 0x5A | gain trim per channel (<= 0x3FF, 0x400 = GND) — other hardware variant only | S |
| 0x6C/0x6D | stored-trace vertical rescale per channel, Q10 (0x400 = 1.0) | L |
| 0x6E/0x6F, 0x70/0x71 | stored-trace current position / minus the position at capture | L |
| 0xB2/0xB3, 0xB4-0xB7 | one channel on (interleaved ADC cores): per-core offset trim and clip limits (+127 / -127) | L |
| 0xD0, 0xD1 | ADC data-capture delay, signed -64..64 (factory knob mode); 0xD1 = 1 loads it (also on return to scope mode) | L,S |
| 0xFE-FF | serial command word: bit24 = channel (1 = CH1), bits 23:16 = register, 15:0 = data. A V/div change writes registers 2, 5, 8, 0xB, 0xE (gain table) and 0x11; coupling changes rewrite it too | L,S |
| 0xFC-FD | SPI to the LCD controller: 0x70xxxx = write register index, 0x72xxxx = write register data (ILI/HX-style start bytes). `:VIDEO` writes LCD registers; the factory knob mode adjusts LCD register 0x1E (`DAT_20002038`, 0x70 here). Other LCD variant (`DAT_20002037 == 'U'`): 16-bit (addr6 << 10 \| 2 << 8 \| data) | S |
| 0xFA-FB | 32-bit word to the sample-clock synthesizer (8V97051): eight words written R7..R0, low 3 bits = register number. Set A (RAM 0x200001FC): INT 1000, FRAC 0, R 26, output /4 -> 1.000 GHz if the reference is 26 MHz (ADF4351-style decode); set B (0x2000021C) is identical except the power-down bit | L |
| 0xF9 | control bits for the clock/converter chips (pulsed during clock init `FUN_0803CF1C`; rewritten every frame in DMM and generator modes). On other models the same address is the Wave Calc control | L,S |
| 0xF8 | written 1 once at start-up | S |

### Generator (DAC904, DDS at 125 MHz)
| reg | meaning | ev. |
|---|---|---|
| 0x80-82 | 48-bit phase increment = f x 2^48 / 125 MHz (1 kHz -> 0x00008637BD05) | L |
| 0x83, 0x84 | waveform table: 0x83 = 1 resets the address, then 8192 x 14-bit samples to 0x84 (sine/arb/ramp; ramp symmetry is baked into the table) | L |
| 0x85-87, 0x88-8A | 48-bit words for square / pulse (0xF41A seen) | L |
| 0x8B | mode: 0 table, 1 square, 2 ramp, 3 pulse | L |
| 0x8C-8E | 48-bit pulse/duty word (x / 3600 x 2^32) | S |
| 0x54 | output range (amplitude band) | L |
| 0x5B | amplitude DAC (with flatness correction vs frequency) | L |
| 0x56 | offset DAC (calibrated zero while the output is off) | L |
| 0x90 / 0xB8 | output on / output mute (= 1 - on). **Selecting a waveform over SCPI switches the output on** | L |

### Display, UI, board
| reg | meaning | ev. |
|---|---|---|
| 0x01 | framebuffer data port (0x4B00 halfwords per frame, 4 pixels each) | S |
| 0x02 | framebuffer push: 1 before, 0 after | L |
| 0x72 / 0x73 / 0x74 | reference waveform upload: slot 0-3, write window, 300 (max,min) byte pairs | S |
| 0x75 | reference waveforms shown, bit n = R(n+1) | S |
| 0x77/79/7B/7D, 0x78/7A/7C/7E | per reference slot: two header values (position / scale) | S |
| 0xA0, 0xA1, 0xA5 | screen readback of the composed screen (UI + traces): 0xA5 = 1 enable, 0xA1-A2 = pixel offset (32-bit), 0xA0 = 1 request; then 0xA4 ready, 1920 reads of 0xA3. Driven over SWD by `tools/screen_grab.py` with the CPU halted | L |
| 0xA6 | FPGA-drawn progress bar: (percent << 1) or 1, 0 = hide | S |
| 0xAA | DMM board control: 1 on entering DMM mode (bit0 power/reset, bit1 mode) | L |
| 0xAB | buzzer on/off | S |
| 0xAD | backlight PWM 0..1000 = b*(b/10)+60 with b = brightness% (60% -> 310, 20% -> 70) | L |
| 0xC0-0xCD | UI palette, RGB565 | S |

Unused by this firmware: 0x0A, 0x19, 0x8F, 0xAC (in the firmware's register list, never accessed).
Wave Calc (math, 0xF9/0xFA) is gated off on this model by a model-string check.

## Notes from the live work
- Halting the CPU (after DBG_CTL0 = 0x300) is safe and gives a quiet bus. The FPGA keeps acquiring
  in Auto on its own, but after ~2 s without the firmware's per-frame handshake it stops (0x3C = 3)
  until re-armed (0x10 = 1). A halt that lands right after a trigger lets the FPGA draw new sweeps on
  top of each other (screen fills up) - an artefact of halting, not a register effect.
- This unit: `DAT_20002039 == 'U'`, so the frequency display uses the 0xD4/0xDE pair;
  `DAT_20002037 == 'Z'`, so the LCD uses the 0x70/0x72 SPI form.
- The ADC-side serial port 0xFE gets its gain words from two 128-entry tables in flash
  (0x080486E8 for register 0x11, 0x080487E8 for registers 2/5/8/0xB/0xE); the chip behind it is not
  identified (no board photo of that area).
