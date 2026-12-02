# DMX512 / RDM from 2 samples per bit and from 1 sample per bit (experiment, 2026-12-01)

Question: can the 8000-sample record decode 250 kbaud at the 1.0 ms timebase (500 kSa/s, 2 samples per
bit, 16 ms) or even at 2.0 ms (250 kSa/s, 1 sample per bit, 32 ms = a whole 512-slot frame), if the
decoder works on the 8-bit amplitudes instead of slicing first? Code and results:
`experiments/low_rate/`. Nothing in `fw/`, `desktop/`, `tools/` was changed; nothing talked to the scope.

## Short answer

| | best decoder | clean source, measured on the device | real bus, real samples, every 2nd / 4th kept | what goes wrong |
|---|---|---|---|---|
| 2 samples/bit | `amp2` (two samples of a bit weighted and summed) | 1240 of 1240 slots right (generator, 6 captures) | October captures kept aside: 635 of 638 bytes right, the 3 bad ones in fixture replies at the end of the record. Live bus with interference (captures made after the decoder was frozen): 98.5 % right, 1.0 % right but flagged, 0.4 % wrong and flagged, 0.08 % missing, **no wrong byte unflagged**; 21 of 22 RDM messages with a right checksum | noise spikes read as stray bytes between packets; long fixture replies lose a byte or two |
| 1 sample/bit | `mid1` on a noisy bus, `amp1` on a clean one | 3583 of 3583 slots right (generator, 6 captures) | October captures kept aside: 99.6 % right, controller packets 100 %. Live bus with interference: 93.5 % right, 5.0 % right but flagged, 0.4 % wrong flagged, 0.16 % wrong **unflagged**, 1.0 % missing; 32 of 44 RDM messages | every noise spike is a bit; one slot per crossing of a bit edge by the sampling instant; slow or irregular edges (the fixture) |

- **2 samples per bit is good enough to offer as a long-window mode (16 ms).** Not with the existing
  decoder told "2.0": that one got 3 of 22 RDM messages on the live bus and reads up to 5 % of the bytes
  wrong without a framing error. It needs the pair decision described below.
- **1 sample per bit is usable for a whole DMX frame from a clean, crystal-timed console, with a caveat
  on the screen.** Expect no bad slot in most frames and about one per frame at 300 ppm clock
  difference (model, not measured). On a bus with interference or with a slow responder it loses
  5 to 15 % of the bytes; RDM replies should not be judged at that rate.
- **The amplitudes do not give sub-sample edge timing on this bus.** The edges of the controller and of
  the generator are far shorter than a sample period: in 18 generator captures (144 000 samples) not one
  sample lies in the middle half of the swing. What the amplitudes are good for is deciding a bit on two
  samples instead of one, a threshold in the middle of the two driven levels, telling a released bus
  from data, and flagging doubtful bytes.
- Both decoders can run on the scope (integer adds and compares per sample, a delay line of 16 samples).
  The existing decoder cannot run at 1 sample per bit at all: it produces no event (see below).

## What is measured and what is emulated

Measured (real samples from the scope at the real rate):
- `device/gen_dmx_inverted_{1M,500k,250k}_0..5.bin`: the scope's generator playing a known frame, all
  three rates. Generator and sampling share a clock: no rate error, one fixed sampling phase per
  capture. Best case only.
- `device/bus_rdm_500k_1..2.bin` (2 samples per bit; found in the folder, not announced with the
  others) and `device/bus_probe_burst_250k_1..4.bin` (1 sample per bit): the live bus, content unknown,
  RDM checksum as the only check. `bus_A_*` and `bus_probe_trig_*` are not bus data and were not read.

Real samples, lower rate obtained by dropping samples (`dec` in the tables: every 2nd / 4th / 5th stored
sample, every phase). The values and instants are real, and so is the clock difference between scope and
transmitter, whatever it was. This assumes the scope's Sample mode takes single samples at slow
timebases; the generator captures at 500 k and 250 k look exactly like that (two levels, nothing between).
- 23 captures of October in `fw/test/data` (`hunt_8k_*` 1 MSa/s, `packet_*` **1.25 MSa/s, not 1 MSa/s**:
  5 samples per bit, so 2 per bit needs a half-sample step and exists only as `zoh` / `lin`).
  `hunt_8k_1c.bin` is a copy of `hunt_8k_1b.bin` and is left out. The last 312 samples are ignored.
- 9 live-bus captures `device/bus_rdm_1M_1..8.bin` and `bus_probe_hunt_hit_1M.bin` (last 32 samples
  ignored: on the generator captures the final ~16 samples do not continue the known pattern).

Emulated (fractional phase in steps of 0.1 stored sample, rate error 0, +-100, +-300 ppm; also 0.1 to 2 %):
- `zoh`: each new sample is the nearest stored one. Edges stay as sharp as stored. A fair picture of a
  fast-edged signal sampled with a drifting clock.
- `lin`: linear interpolation. **This turns every stored edge into a ramp 1 us long, which the real
  front end does not do** (see the edge findings). It makes mid-level samples appear in a quarter of all
  phases at 1 sample per bit. It is a stress test for slow edges, pessimistic for threshold decoders and
  flattering for the edge-tracking decoder.
- The longest real capture is 8 ms, and a packet in it lasts 1.3 to 5 ms. **Drift over a 22.7 ms frame
  is therefore not measured anywhere; it rests on the synthetic frame** (`03_synthetic.py`): measured
  levels, measured noise (residuals of real samples, drawn at random), the second half of the edge shape
  measured from the one capture that sits on the edges, the first half and the time scale of the edge
  assumed (edge time 0.02 / 0.1 / 0.3 us as parameter), slots back to back.

Tuning and hold-out. The decoders were developed on 9 October captures (TUNE, among them the only full
fixture reply, `packet_6`). 14 October captures (HOLD) were run after that. The live captures (NEW)
arrived later: the figures quoted for them come from the decoders as they were before those files were
opened (`results/emulated_v1.txt`). Two changes were made afterwards and are in the code now: the
released-bus level is found from runs of samples instead of a histogram peak (a fault the synthetic
frame exposed), and the released-bus test tolerates 4 stray samples in 16 (against the interference of
the live bus). They change the NEW figures by less than 0.1 percentage point (`results/emulated.txt`).
Two of the nine NEW captures were looked at in detail to find the causes below.

## Reference (step 1)

`01_reference.py`, `results/reference.txt`. Three decodes of each of the 32 full-rate bus captures: the
firmware's C decoder built unchanged (`ref_decode.c`), once behind the slicer as on the scope and once
plain as in `fw/test`; a Python port of it (identical events and positions in 32 of 32 captures); and a
reference decoder that averages the middle samples of each bit against the middle of the two driven
levels.

- The averaging reference gives 1406 bytes and 34 complete RDM messages, **33 of them with a right
  checksum** (the other one is in `bus_probe_hunt_hit_1M`; 9 more messages are cut off by the record).
- The firmware decoder agrees with it in 19 of 32 captures. Where it differs it is the firmware decoder
  that is wrong: e.g. `hunt_8k_1` (bytes F6! F7 instead of 20 AF FF behind the slicer, D1! CA! C0! plain;
  reference checksum right), `bus_rdm_1M_1` (the scope's own decode says "cs=BAD err", the reference is
  right). Cause: its threshold sits midway between the low level and the released-bus level, a fifth of
  the swing above low, so a sample on a falling edge, or a spike, flips a bit.
- Truth for scoring = reference bytes that belong to a message with a right checksum, or that both
  firmware decodes read the same. Other bytes (the last, cut-off byte of some replies) are not scored.

## What the samples look like

- Controller, October: in 17 of 18 `hunt_8k` captures no edge has a sample between the levels. In
  `hunt_8k_1` every edge has one, and it creeps from 57 % to about 90 % (falling) and 100 % (rising) of
  the swing during the 1.3 ms packet: the sampling instant sliding along the edge. With 1 capture in 18
  on an edge, and the edges of a controller packet staying at one sample position through its 1.3 ms
  (a few stray edges per capture aside), the edges are roughly 50 to 200 ns long and the clock
  difference to this controller is of the order of 100 ppm or less. Both are rough inferences from
  these counts, not measurements.
- Generator: 0 of 144 000 samples in the middle half of the swing at any rate; the first sample after an
  edge is within 0.6 code of the settled level. **This is what the edge model assumed for a fast
  source (a sample is either low or high); the edge-tracking part of `amp1` had nothing to work on.**
- Fixture reply (`packet_6`): edges take about 1 us and pause at mid level on the way up, their position
  varies by a few tenths of a microsecond from bit to bit (a start bit measured 3.3 to 3.6 us wide), and
  spikes of up to half the swing sit on both levels. Mid-level samples are common here, but they mix
  edge, jitter and noise.
- Live bus: two transmitters with different levels in one record (controller mark at +10 codes, fixture
  mark at +24, low at -36 / -44, released bus at -15 and later near 0), plus the single-sample spikes.

## Decoders (step 3)

All in `experiments/low_rate/lowrate.py`. Levels come from the firmware's 64-bin histogram: L = lowest
peak, H = highest peak, Z = released-bus level (the level of samples that stay between L and H for 13 of
16 samples).

- `fw2`, `fw1`: the firmware decoder, ported, with the firmware threshold. `fw2` unchanged at 2.0 samples
  per bit. At 1.0 **the unchanged decoder emits nothing**: the centre of the start bit is the edge sample
  it has already consumed, so it waits for it forever (3583 of 3583 slots missing on the 250 k generator
  captures, same with the C build). `fw1` has that one thing fixed. The slicer's minimum run of 2 samples
  and the auto-baud (which ignores runs of 1 sample) also have to go at these rates: the bit rate must be
  taken as 250 000 and the sample rate from the timebase.
- `amp2` (2 per bit): a bit = its two samples, weighted 3:1, 1:1 or 1:3 by how well each of them read the
  start bit of that slot, against the middle of L and H. A sample on an edge is outvoted by its partner
  in the middle of the bit; a spike has to be a whole swing high to flip a bit. A start needs a pair that
  is low on balance, so a single-sample dip is no start bit. When the two samples of a bit contradict
  each other the sampling instant has walked over the bit edges inside that slot: the slot is flagged,
  and the next start arriving one sample late or early (slots back to back) tells which sample was the
  right one.
- `mid1` (1 per bit): threshold in the middle of L and H, start = first sample past the middle, both stop
  bits checked, a low second stop bit after a high first one is taken as the next start (flagged).
- `amp1` = `mid1` plus tracking of how far an edge has got at the sampling instant (falling: measured on
  every start edge; rising: followed from transition to transition), decisions against the previous bit
  with half that excursion as threshold, the frame moved one sample earlier at a slot boundary when the
  edge becomes visible, and a flag when the slot spacing changes by one sample.
- Common: a released bus (12 of 16 samples at Z) is a mark; from there a start needs a sample near L.
  Bytes get flags: framing error, weak decision, slip suspected. The RDM checksum is used for scoring
  only, never to choose between readings.

Tried and not adopted: levels per packet (low level of the break, level of the mark after it), written
after the live captures showed two transmitters with different levels (`lowrate_v2_levels.py`,
`results/levels_v2.txt`). It raised 1 sample per bit on two live captures from 4-8 to 9-10 of 12 RDM
messages, but lowered 2 samples per bit from 6 to 3 of 6 and produced unflagged errors in the `lin`
emulation. It is the right direction and needs proper work.

## Results (step 4)

Columns: right / right but flagged / wrong and flagged / **wrong, not flagged** / missing, in % of the
reference bytes. "False" = decoded bytes where the reference has none.

### Device captures of the generator (measured, no rate error) - `results/device.txt`

| rate | slots scored | existing decoder | amplitude decoders |
|---|---|---|---|
| 1 MSa/s | 574 | 574 right | reference 574 right |
| 500 kSa/s | 1240 | `fw2` 1240 right | `amp2` 1240 right |
| 250 kSa/s | 3583 | unchanged: 0, all missing; `fw1`: 3583 right | `mid1` 3583, `amp1` 3583 right |
| 1 MSa/s, every 2nd sample, 2 phases | 1148 | `fw2` 1148 | `amp2` 1148 |
| 1 MSa/s, every 4th sample, 4 phases | 2296 | `fw1` 2296 | `mid1` 2296, `amp1` 2296 |

Scored from the first complete break on. Slots before the first break of a record cannot be framed by
any UART decoder when slots follow each other without a gap (also true at full rate: 19 to 89 slots
lost per 1 MSa/s record), which is worth a note on the screen in any mode.

### Real bus captures, samples dropped

*(A section about measurements on a private DMX / RDM bus is left out of the published notes.)*

### With start phase and rate error (`dec`, `zoh` and `lin` runs together; up to +-300 ppm) - same files

| | 2/bit `amp2` | 1/bit `mid1` | 1/bit `amp1` |
|---|---|---|---|
| October captures without `packet_6`, HOLD (6060 runs at 1/bit) | 99.6 / 0.1 / 0.08 / **0** / 0.2; worst run 7 % | 94.0 / 5.0 / 0.3 / **0.01** / 0.7; worst 100 % | 98.2 / 1.3 / 0.2 / **0.01** / 0.4; worst 37 % |
| same, TUNE | 99.8 / 0.15 / 0.04 / **0** / 0; worst 7 % | 92.6 / 6.3 / 0.5 / **0.01** / 0.6; worst 100 % | 98.2 / 1.4 / 0.2 / **0.01** / 0.2; worst 33 % |
| fixture reply `packet_6` (TUNE) | 94.8 / 2.9 / 2.2 / **0** / 0.08; worst 17 % | 81.1 / 11.4 / 3.9 / **0.02** / 3.5; worst 63 % | 83.7 / 9.1 / 3.0 / **0.15** / 4.1; worst 59 % |
| live bus, NEW (frozen) | 98.3 / 1.0 / 0.5 / **0.2** / 0.05; worst 13 % | 87.7 / 9.3 / 0.9 / **0.12** / 2.0; worst 100 % | 89.4 / 4.6 / 1.9 / **0.16** / 4.0; worst 97 % |

- Rate error within +-300 ppm makes no visible difference in these short packets (e.g. `amp2` `zoh`
  98.6 to 99.2 % right at every setting): a 1.3 ms packet drifts by 0.1 bit at most.
- Start phase, October captures at 1 per bit: with `zoh` flat (0.1 to 0.8 % bad bytes at every phase,
  both decoders). With `lin`, `mid1` has peaks of 4 to 8 % where the sample lands in the middle of the
  ramps (and loses whole packets there: the 100 % worst runs), `amp1` stays at or below 2 %. That is
  what the edge tracking buys, on edges the real controller does not have. On the live bus the phase
  does not matter either (`mid1` 1.3 to 2.2 %, `amp1` 5.1 to 6.1 % at every `zoh` phase): the errors
  there come from the interference.
- The `amp2` unflagged errors on NEW (0.2 %) are all in the `lin` emulation.

### Synthetic 512-slot frame with drift (model) - `results/synthetic.txt`

Controller-like signal (measured noise, edge time 0.02 to 0.3 us), 20 start phases per setting:

| clock difference | 2/bit `amp2`: bad slots per frame (of 340 in 16 ms) | 1/bit `amp1` (of 513): frames with no bad slot, mean and worst bad slots | 1/bit `mid1` |
|---|---|---|---|
| 0 | 0 | 100 %, 0, 0 | 100 %, 0, 0 |
| 30 ppm | 0 to 0.17 mean, worst 1 | 90 to 93 %, 0.07 to 0.28, worst 5 | 80 to 90 %, 0.1 to 1.4, worst 16 |
| 100 ppm | 0 to 0.12, worst 2 | 68 to 73 %, 0.33 to 0.47, worst 5 | 45 to 65 %, 0.4 to 1.3, worst 5 |
| 300 ppm | 0 to 0.12, worst 1 | 25 to 30 %, 1.0 to 1.4, worst 5 | 12 to 25 %, 1.1 to 2.1, worst 6 |

No unflagged wrong slot in any of these frames (420 per rate) for `amp2`, `mid1` and `amp1`; the bad
slots are flagged or missing. `fw1` on the same frames: 2 to 29 bad slots per frame on average, a whole
frame lost at an unlucky phase with 0.3 us edges, unflagged errors or false bytes in nearly every frame
(4 to 6 false bytes per frame from idle noise).

Transmitter bit rate off (edge time 0.1 us): `amp2` 0.5 % -> 0.06 % of the slots wrong, 1 % -> 0.15 %,
2 % -> 1.1 % (all flagged; up to 22 % of the right ones carry a flag). `amp1` / `mid1`: 0.5 % -> 21 bad
slots per frame, 1 % -> 41, 2 % -> 81. **1 sample per bit needs a transmitter within a few hundred ppm.**

"Fixture-like" signal (edges 1 us, edge jitter +-0.25 us, the fixture's noise; the jitter figure is a
guess from one capture): `amp2` 90 % right, 7 % wrong and flagged, 0.1 % unflagged; `amp1` 80 % right,
4 % wrong flagged, 0.8 % unflagged, 4 % missing. Harsher than the real `packet_6` at 2 per bit; treat as
"a slow, irregular responder is not for 1 sample per bit", not as a number.

### Live bus captured at 500 kSa/s and 250 kSa/s

*(A section about measurements on a private DMX / RDM bus is left out of the published notes.)*

## What makes it fail (in order of weight on this bus)

1. Noise spikes. At 1 per bit a spike over half the swing is a wrong bit, and on a resting line a false
   FF byte; nothing in one sample can tell. At 2 per bit two adjacent samples must be hit.
2. One level pair for the whole record. Two transmitters with different levels (live bus) put one of
   them close to the global middle: false starts, missed breaks. The firmware's low threshold is immune
   to this but pays with item 1 and with wrong bits on edges.
3. The sampling instant crossing a bit edge (clock difference). At 1 per bit one sample is skipped or
   repeated: one slot is damaged, and when a sample is repeated in a slot whose top bit is 1 the framing
   does not show it; only the slot spacing does, and only with slots sent back to back. At 2 per bit the
   slot is flagged and, with back-to-back slots, repaired.
4. Slow or irregular edges (the fixture): at 1 per bit a bit shorter than the sample spacing can fall
   between two samples.
5. Vertical setting: below about 40 codes of swing the levels are not found.
6. A record that starts inside a packet: bytes without a break in front.

## Can it run on the scope

Judged from the code, not tried on the device: yes for `amp2` and `mid1`, and `amp1` too, as a second
decode path beside `dec_feed`:
- per sample a subtraction and a compare; per bit at 2 per bit `3a + b` against a constant; the edge
  tracking adds a shift-and-add per transition. No division in the sample loop (thresholds are
  precomputed per slot in counts). Of the order of the 80 cycles spent today.
- no capture buffer: `amp2` looks 2 samples ahead, the released-bus test needs the last 16 samples
  (a 16-bit shift register and a count). Repairing a flagged slot means changing the last stored byte.
- levels: the existing histogram pass; the released level needs a second pass (the auto-baud pass is
  free at these rates, the bit rate being fixed).
- **RAM is the obstacle for the whole frame:** the event list holds 232 events and RAM is at 528 of 536
  bytes; a frame is 513 bytes plus break and mark. Since the FIFO can be read again, decode once per
  displayed page and keep only that page's events.
- to change in the existing path in any case: start-bit decision at 1.0 samples per bit, slicer minimum
  run, fixed bit rate, the 2.5 limit.

## Recommendation

- Offer 1.0 ms (2 per bit) as "long window", with `amp2`. Mark flagged bytes. Say when the record starts
  inside a packet.
- Offer 2.0 ms (1 per bit) for DMX frames only, with `mid1`, labelled as reduced confidence, with these
  caveats on the screen: "1 sample per bit: a noise spike is a wrong value; expect one doubtful slot per
  frame; flagged slots are not to be trusted; not for RDM replies; needs at least 40 codes of swing".
  Keep `amp1`'s tracking out until a capture shows edges it helps on.
- Before either goes into the firmware: levels per transmitter (item 2), and the confirming captures.

## Captures wanted on the device

1. The real thing this experiment could not have: **a DMX console with its own clock sending a full,
   static 512-slot frame with known content** (a ramp, slot n = n mod 256, or any fixed scene), CH1 on
   the A line, 10X, DC, V/div so that the swing is 3 to 5 divisions (at least 60 codes), 8K, two-channel
   read, Sample mode. 20 single shots each at 2.0 ms/div and at 1.0 ms/div, and 5 at 500 us/div as the
   reference for the first 180 slots. The 20 shots give 20 phases and the real drift over 22.7 ms.
2. The same bus with the RDM responder answering (a long reply), 10 shots at 1.0 ms/div and 10 at
   2.0 ms/div at the same V/div: the slow, irregular edges at the real rates.
3. One of the 2.0 ms/div shots repeated at 2 V/div and at 200 mV/div, to find the smallest usable swing.

## Files

- `experiments/low_rate/lowrate.py` - levels, emulation, firmware decoder port, reference decoder,
  `amp2_decode`, `amp1_decode` (`mid1` = `amp1_decode(track=False, slipflag=False)`), scoring
- `experiments/low_rate/ref_decode.c` - the firmware's `decoder.c` run on a file (build line in its header)
- `experiments/low_rate/01_reference.py`, `02_emulated.py`, `03_synthetic.py`, `04_device.py` - the runs
- `experiments/low_rate/lowrate_v2_levels.py` - the per-packet-level attempt (not adopted)
- `experiments/low_rate/results/` - `reference.txt`, `emulated.txt` + `emulated.csv` (71 258 rows: capture,
  rate, emulation, ppm, phase, decoder, counts), `emulated_v1.txt` (the frozen decoders, the source of
  the NEW figures), `synthetic.txt` + `.csv`, `device.txt`, `levels_v2.txt`
- binaries and logs: session scratchpad `...\scratchpad\low_rate\` (not kept)
