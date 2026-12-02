# Desktop app: features from instrument software that fit the HDS2202S (research only, 2026-12-01)

Nothing in this study talked to the scope, and nothing was built. It follows on from `analysis/desktop_app.md` (**DA**: stack, what comes over
USB, a first-version list).

**How to read it**
- Local references: **NOTES** = `analysis/NOTES.md`, **SCPI** = `analysis/device/scpi.md`.
- Web sources are tags such as [PS-buf]; §6 lists them with URLs. They were read on 2026-12-01 from vendor documentation, manuals and project source trees.
- "unverified" = not confirmed from a primary source. "est." = an estimate. "excerpt" = Digilent's site refused automated reads, so the line rests on search-engine excerpts of Digilent's own pages.
- JESE's site could not be fetched (certificate error), and no product named "RDM-Lab" was found.
- **Size**: S = up to ~200 lines of Python, M = ~200–800, L = more.
- **Value** = value for this user's RS-485 / DMX512 / RDM work.

## 0. Numbers this study works from

- **Capture.** 4000 or 8000 int8 samples per channel, edge trigger only. Other FPGA trigger types stop all triggering on this unit (NOTES:532-540).
  Our decoder needs ≥ 2.5 samples per bit, and 4 is comfortable. 8K at 1 MSa/s (500 µs/div) = **8 ms ≈ 177 DMX slots** after a BREAK
  (NOTES:454). The next rate down, 500 kSa/s, gives 16 ms but only 2 samples per bit.
- **A full DMX frame does not fit.** BREAK + MAB + 513 slots × 44 µs ≈ 22.8 ms, so a whole frame never fits in one capture at ≥ 4 samples/bit; at 2.5
  samples/bit it would need ≥ 14,200 samples.
- **RDM.** A GET request (26 bytes) takes ≈ 1.3 ms. Responder delay is 176 µs–2.0 ms [OLE-t] (2.1 ms per [GD1]). The user's fixture reply
  (113 bytes) takes ≈ 5.2 ms. The largest RDM packet (257 bytes) takes ≈ 11.3 ms. A request and its reply fit in 8 ms unless the reply is both long and late.
- **USB** (NOTES:793-797; DA §2):
  - `:MEMory?` costs ~26 ms per request plus ~3.7 µs per byte. That is 42 ms for 4K (measured) and ≈ 56 ms for 8K (est.).
  - Screen trace `CHx?`: 48–49 ms per channel (measured).
  - `:SNAP?`: 4.1 s.
  - `:DECode?`: the host waits for 300 ms of silence.
- **Capture loop** (arm, poll status, select channel, read), est., not measured: ~100–120 ms per capture for one channel (8–10/s) and ~170–190 ms for
  both (5–6/s).
- **So the app sees about 4–8 % of bus time** (8 ms per cycle).
  - A fault confined to one frame is caught with ~5–8 % probability each time it happens.
  - It takes ~30–45 occurrences for 90 % odds of catching it once.

## 1. Acquisition modes

| Mode | What it is | Who uses it | On the HDS2202S |
|---|---|---|---|
| **Block** | Arm, fill memory, stop, transfer | Default in PicoScope [PS-block]. OpenHantek6022: 20,000-sample blocks, software trigger [OH-lim]. Network scopes in ngscopeclient: Rigol DHO800 11.9 wfm/s, Siglent SDS2104X HD 8.2 wfm/s [NG-drv] | **As is.** The only native mode: 8K per channel, read with `:MEMory?` while stopped |
| **Software-qualified block loop** | The host re-arms, checks each block for a condition, and keeps or drops it | OpenHantek6022 software trigger [OH-lim]. PicoScope Actions on "every capture" or a decoder search [PS-act]. Saleae's documented workaround is an automation loop [SAL-multi] | **As is.** est. 5–10 tries/s on the PC. The scope's own hunt does the same at 2–9 tries/s with its Stop-on filters (NOTES:511, 523), after which the PC fetches the stopped capture. **This replaces the missing hardware trigger types** |
| **Rapid block / segmented memory** | Many triggers into segmented memory with µs re-arm, then one transfer | PicoScope rapid trigger, re-arm gap "less than a few microseconds" [PS-rapid]. Siglent sequence mode, up to 80,000 segments [SIG-800]. Digilent device buffers, up to 32,768 (excerpt) [DIG-rapid] | **No.** Segmenting would have to happen in the closed FPGA bitstream. The register map has only a depth setting (4000 / 8000) and one sample FIFO per channel, with no segment control (fpga_map.md:29, 57). MCU RAM (64 KB, 536 B free for the patch) cannot hold a second capture. The nearest thing firmware can do is keep per-capture summaries (decoded packets, timings), which the hunt and DECODE.TXT already do |
| **Waveform history buffer** | The host keeps the last N captures to browse, filter and re-measure | PicoScope: 10,000 waveforms, navigator, per-capture timestamps [PS-buf][PS-ts]. ngscopeclient: depth limited by RAM, pin and label, saved in the session [NG-hist]. WaveForms: up to 10,000 (excerpt) [DIG-adp]. Siglent SDS800X HD: 80,000 frames on the scope [SIG-800] | **As is, on the PC.** Captures are 8 kB per channel, so 10,000 two-channel captures take 160 MB. Captures are 100–190 ms apart, not µs |
| **Streaming** | Gap-free continuous transfer into PC memory | PicoScope 6: 10–20 MS/s in the app, API up to 312 MS/s [PS-stream]. Saleae Logic 2 looping and timer modes [SAL-modes]. DSView stream mode [DSV-prod]. WaveForms Record, ~10 MS/s to RAM (excerpt) [DIG-scope] | **No, at useful rates.** The FPGA captures a block and stops (a separate study is looking at this). Even with FPGA support, full-speed USB carries at most ~1.2 MB/s (19 × 64 B per ms), and today's firmware sends 265 kB/s. One 8-bit channel at 1 MSa/s (DMX at 4 samples/bit) needs 1 MB/s, at that ceiling; two channels need twice that |
| **Roll / strip chart** | Slow timebase, untriggered, scrolling | OpenHantek6022 roll mode, 200 ms/div–10 s/div [OH]. WaveForms Screen/Shift scan, ≥ 100 ms/div (excerpt) [DIG-scope]. BenchVue measurement and trace logging [BV-log] | **As is, at a low rate.** The scope rolls at ≥ 100 ms/div with Auto sweep (SCPI:173). Polling the 300-column screen trace and appending the new columns gives a gap-free min/max envelope at ≥ 4 ms per column; the stitching rule is unverified. `:ACQuire:MODe PEAK` keeps short spikes. It shows activity, gaps and noise over minutes but cannot be decoded |
| **Equivalent-time sampling (ETS)** | A repetitive signal rebuilt at finer time resolution from many triggers with known sub-sample offsets | PicoScope has ETS on some models (not checked in this study) | **No in hardware**: no trigger-offset readout is known. A PC version built from interpolated crossings is possible in principle, but the ADC already samples at 1 GSa/s on fast timebases. RS-485 work is limited by the 8 ms window, not by time resolution. Not worth doing |

**Verdict.**
- Possible as is: block capture, a PC history buffer, a software-qualified capture loop, and a roll-mode strip chart.
- Impossible: rapid block / segmented memory, streaming at DMX rates, ETS.
- Firmware additions can shorten the loop (FW-BOTH, FW-SEQ below) but cannot close the gaps.

## 2. Feature catalogue

**Firmware additions named below.** The SCPI tree is full, so each would be a new argument of `:MEMory` or `:DECode` (DA §3); all are near RAM-free (est.).
- **FW-BOTH** `:MEMory BOTH`: CH1 and CH2 of one capture in one transfer (DA §3 item 5). Saves ~26 ms and one command per capture.
- **FW-SEQ** (new): a capture sequencer. The firmware re-arms Single after each read and tags each fresh capture with a counter, so the PC
  needs one read per capture instead of arm + poll + select + read. Saves est. 30–50 ms per capture (unmeasured).
- **FW-TS** (new): trigger time (ms since start, as in `up=`) and a capture counter in a `:MEMory` header variant. It gives the exact spacing between captures and proves that none was skipped.
- **FW-END**: an end marker on `:DECode?` (DA §3 item 2), so status can be polled at ~10/s instead of ~3/s.
- **FW-KEY** (a key press with its release) and **FW-UI** (a UI-layer snapshot), from DA §3 items 1 and 3.

### 2.1 Display and persistence
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Deep-capture viewer | Zoom and pan over the whole record, with cursors and both channels. PulseView [SR-pv], PicoScope, ngscopeclient | Yes, 8K per channel | M | H: the scope's 300 columns cannot show 8 ms at bit level |
| Decode drawn on the trace | Bytes, BREAK, MAB and errors as annotations over the waveform. PicoScope graph view [PS-dec], PulseView [SR-pv], ngscopeclient [NG-pa] | Yes | M | H: each analog defect sits next to the byte it spoils |
| History browser | Past captures with timestamps, pin, label, and a pass/fail filter. PicoScope navigator [PS-buf][PS-ts][PS-meas], ngscopeclient [NG-hist] | Yes | M | H: a fault caught once can be revisited and re-measured |
| Persistence / intensity grading | Many captures overlaid, with decay or infinite hold. PicoScope Fast/Frequency/Time modes [PS-pers] and buffer overlay (early access) [PS-ovl]; ngscopeclient [NG-main]; OpenHantek6022 phosphor [OH] | Yes, on the PC. The FPGA has no persistence (NOTES:662); the patch's Math Env is an infinite min/max | S | M: shows the spread of levels and ringing. Aligned on bytes, it becomes the eye diagram of §2.3 |
| XY | A against B | Yes; the scope also has XY | S | L: differential and common mode read more clearly as math traces |

### 2.2 Measurements and statistics
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Measurements on the PC | Amplitude, top/base, rise/fall, frequency, duty, delay. PicoScope has 34 [PS-meas]; every product has some | Yes, from deep memory: a port of `fw/analyze.c` Meas, or numpy. The scope's own `:MEASurement` takes 0.25–0.5 s for 24 values and reads 0 for OFF or no signal (DA §2) | S | M |
| Statistics across captures | min / max / mean / σ / n per measurement until reset. PicoScope [PS-meas], WaveForms (excerpt) [DIG-ref], Siglent [SIG-800] | Yes | S | H: BREAK, MAB and levels only mean something as distributions |
| Per-event table | Every cycle, pulse or byte measured; sortable; click to zoom. PicoScope DeepMeasure, up to 1,000,000 cycles [PS-deep]. ngscopeclient per-cycle filters: Pulse Width, Rise, Fall, Time Outside Level [NG-dec] | Yes, but ≤ ~180 bytes per capture | M | H: finds the one short bit or low byte |
| Histograms | Distribution of any per-event value. ngscopeclient Histogram [NG-dec], BenchVue log view [BV-help], OpenHantek6022 [OH-cl], Siglent [SIG-800] | Yes | S | H: shows bit-width jitter; two drivers with different levels give two peaks |
| Trend | A value plotted per capture over time. ngscopeclient Trend [NG-dec], BenchVue log charts [BV-log], Siglent track/trend [SIG-800] | Yes: one point per capture, with gaps | S | H for long runs: drift of levels and timing |
| Gating | Measure only between cursors or inside one packet. PicoScope rulers [PS-meas], Saleae drag-over-region [SAL-meas] | Yes | S | M: levels of the reply alone, not the request |

### 2.3 Math and spectrum
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| A − B and (A + B)/2 | Differential and common mode from two single-ended probes. PicoScope math [PS-math], OpenHantek6022 CH1±CH2 [OH], WaveForms (excerpt) [DIG-ref] | Yes: two `:MEMory?` reads of the same stopped capture (both FIFOs hold the same capture, NOTES:573). Faster with FW-BOTH. The scope's DIFF gives A − B only | S | H: none of the DMX testers surveyed shows common mode (§3) |
| Filters | Low-pass, moving average, glitch removal. PicoScope [PS-math], ngscopeclient [NG-dec] | Yes | S | M: does the decode survive once the 1 kHz spikes (NOTES:527) are filtered out, as a filtering receiver would see it? |
| FFT | Windows, averaging, peak hold. PicoScope [PS-spec], WaveForms, OpenHantek6022 [OH] | Yes, 8000 points (the scope uses 1024) | S | L–M: names the interference frequency, but the scope already has an FFT |
| Spectrogram / waterfall | ngscopeclient [NG-dec], WaveForms (excerpt) [DIG-ref] | Yes, but only one 8 ms slice per capture | S | L |
| Eye diagram | Bits folded on a recovered bit clock, with a mask and hit rate. ngscopeclient Clock Recovery (UART) → Eye Pattern, YAML mask, hit rate [NG-dec]; OpenHantek6022 "a kind of eye diagram" [OH-cl] | Yes, built up across captures. At 1 MSa/s there are only 4 points per bit; a faster timebase (for example 10 MSa/s, 0.8 ms ≈ 18 bytes per capture) builds a detailed eye over many captures | M | H: edge speed, ringing and reflections, per driver |
| Bode / network analyser | WaveForms Network Analyzer (excerpt) [DIG-net]; `tools/bode.py` already exists | Yes, with a cable from the generator through the circuit to CH2 | M | L: the user does not use the generator |

### 2.4 Triggers and search
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Software pulse and timing trigger | Keep a capture only if it holds a low ≥ 88 µs (a BREAK), a runt, a glitch, or a level outside a window. In hardware: PicoScope [PS-trig], WaveForms UART Break trigger (excerpt) [DIG-logic]. In software: OpenHantek6022 [OH-lim] | Yes via the loop, but only inside the captured windows (4–8 % of bus time). No hardware trigger types (NOTES:532-540) | M | H: stands in for the missing trigger types |
| Trigger on decoded content | Start code, PID, UID, NACK, checksum or framing error, slot N = x. PicoScope "Serial Decoder Search" event (AND of field criteria, latest capture only) [PS-act]; Saleae Trigger View (FrameV2 analyzers only) [SAL-modes]; Goddard receive scope-trigger output [GD-more]. On the scope: Stop on Any / RDM / Resp / NACK / Error / PID / UID / DMX / Disc (NOTES:511) | Yes, two ways: (a) check each capture on the PC; (b) run the scope's hunt with a Stop-on filter, then `:MEMory?`. (b) polls status at ~3/s today, ~10/s with FW-END | M | H: "keep the NACK and the waveform around it" is the core debugging loop |
| Search | Find the next BREAK, byte, error or violation in one capture or across the history. Siglent Search/Navigate [SIG-800]; DSView protocol search, including byte sequences [DSV-dock]; ngscopeclient filter expressions [NG-pa]; Saleae table search [SAL-tab] | Yes | M | H |
| Automatic trigger level | Set the level to the signal midpoint (OpenOSC idea, NOTES:686) | Yes: measure the levels, then `:TRIGger:EDGe:LEVel` | S | M: the 2.8 V trigger-on-MAB trick (NOTES:49) depends on the level |
| Trigger on A − B | Trigger on the difference of the two channels | Not in hardware: the edge trigger takes CH1 or CH2 only (SCPI:206). A software check on captured data works | — | — |

### 2.5 Protocol decode and bus analysis
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| PC decode of raw captures | UART → DMX → RDM, plus I2C, SPI, CAN and the rest. PicoScope DMX512 (only First/Last Slot settings documented) [PS-dec][PS-dmx]. Saleae DMX512: cannot detect inverted signals, and is not on the list of analyzers that can feed HLAs, so presumably not Trigger View either [SAL-dmx][SAL-hlain]. sigrok dmx512 stacked on uart [SR-dmx] | Yes: `tools/uart_decode.py` (Python), or the firmware decoder, which already builds and runs on the PC in `fw/test`. No 232-event or 536-byte limit on the PC | M | H: analog signal and decode in one place |
| Decoder stacking | Each layer consumes the output of the one below. PulseView "Stack Decoder"; sigrok-cli `-P uart,dmx512` [SR-pv][SR-cli] | Yes (a design choice) | S | M: raw UART, DMX and RDM views of one byte stream |
| Packet table | Filter, colour by type, group request with reply, click to jump to the waveform (also in history). ngscopeclient [NG-pa]; PicoScope table with filter and "Index of" [PS-dec]; Saleae [SAL-tab]; DSView [DSV-dock] | Yes | M | H |
| Value names | Numbers mapped to names: PIDs, NACK reasons, UIDs to fixture names. PicoScope link files [PS-dec], Saleae HLAs [SAL-hla] | Yes | S | H: RDM is unreadable without names. Manufacturer PIDs (0xAFFF on this bus) can be added |
| Per-packet timing and level columns | PicoScope Fields menu [PS-dec] | Yes | S | H: BREAK, MAB, delay and high/low level per packet |
| sigrok as a second engine | 131 decoders, including dmx512; no RDM decoder (RDM is a candidate at 0 %) [SR-pd][SR-dmx] | Yes, via `.sr` export (S). Embedding libsigrokdecode adds a C dependency (L) | S | M: an open-source second opinion in PulseView |
| Scope's decoder over USB | The `:DECode?` report (this project) | Yes; ~10/s with FW-END | S | M: status and hunt control. The PC decode replaces the text report |

### 2.6 Logging and long runs
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Packet log | Time-stamped decoded rows to CSV or JSONL. PicoScope "Export Serial Decode Data" action [PS-act]; Saleae `export_data_table` [SAL-auto]; Goddard sniffer USB dumps [GD2]; the scope's own DECODE.TXT | Yes | S | H |
| Measurement log | Values per capture to a file, up to a time or capture limit. PicoScope: up to 1 week or 100,000 captures [PS-meas]. BenchVue: by interval or by trigger [BV-log] | Yes | S | H |
| Event recorder | Run for hours, keep only captures with anomalies, count them per hour. PicoScope Actions with the buffer [PS-act][PS-buf]; Goddard flicker finder and error counters [GD1] | Yes, with the coverage caveat in §0 | M | H: catches intermittent faults |
| Coverage meter | Captured bus time ÷ wall time, tries, captures kept | Yes. No product surveyed shows one, because their captures have no gaps; ours do | S | M: keeps "no errors seen" honest |
| Roll strip chart | See §1 | Yes; the stitching rule is unverified | M | M: shows when traffic stops or bursts, and noise, over minutes |
| DMM log | Readings to a file with min/max/avg and a trend graph. WaveForms Logger (excerpt) [DIG-ref]; dbscrN custom HDS2102S firmware, DMM trend graph [OWN-dbscr]; the scope's own DMM.TXT (NOTES:632) | Yes, via `:DMM:MEAS?` (rate unmeasured) | S | L–M |

### 2.7 Pass/fail and alarms
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Limit checks | Upper/lower limits per measurement: PicoScope [PS-meas]. Standard limits built in: Goddard error flags BK, MK, FE, OVFL [GD1]; sigrok warnings [SR-dmx] | Yes, with the E1.11/E1.20 limits of §3 preloaded | S | H |
| Actions | On an event: stop, beep, save the capture or buffer, run a program, export. PicoScope [PS-act] | Yes | S | M–H: makes unattended runs useful |
| Mask test | Learn an envelope, count failures. PicoScope [PS-mask]; Siglent hardware mask [SIG-800]; the scope's own Mask (NOTES:623) | Yes | S | M: time masks suit repetitive signals; for serial data the eye mask of §2.3 fits better |
| Pass/fail filter on history | "Show failed waveforms" [PS-meas] | Yes | S | M |

### 2.8 Reference and comparison
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Reference captures | A stored capture overlaid, scaled, time-shifted and measured. PicoScope [PS-ref], WaveForms (excerpt) [DIG-ref] | Yes, on the PC | S | M: good vs bad fixture reply; before vs after a termination change |
| Capture or session diff | Two captures or sessions side by side, with their decoded tables compared | Yes; no product surveyed has it as such | M | M: "what changed after re-cabling?" |
| Upload to the scope's REF slot | Send a PC waveform into one of the scope's reference slots | FW: a REF-upload argument (the upload routine exists, NOTES:603) | S | L |

### 2.9 Export and reports
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Waveform export | CSV, binary, HDF5, MAT: PicoScope [PS-fmt]. CSV and binary: Saleae [SAL-exp]. CSV, VCD, WAV, BIN, PcapNG: ngscopeclient [NG-dec] | Yes | S | M |
| sigrok `.sr` export | A ZIP holding metadata and analog chunks [SR-sr] | Yes | S | M: opens in PulseView |
| Decoded table export | CSV with time and decoder columns: PicoScope, Saleae, DSView [DSV-exp] | Yes | S | H |
| Screenshots | PC plot to PNG or SVG; the scope screen via `:SNAP?` (4 s) | Yes | S | M |
| Report | A summary with timing statistics, levels, pass/fail and pictures. BenchVue exports to Word and Excel [BV]; OLA's test UI offers its results for download [OLA-ui] | Yes, as HTML | M | M: a bus-health record per venue or rig |

### 2.10 Automation and scripting
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Python API / console | Saleae Automation API (gRPC, Python) [SAL-auto]; WaveForms JavaScript script editor (excerpt) [DIG-script]; PicoSDK and pyPicoSDK [PS-sdk]. PicoScope 7 itself has no command line yet [PS-cli] | Yes: the app is Python, so expose its capture and decode objects | S–M | M |
| Plug-in analysers | Saleae HLAs in Python [SAL-hla]; WaveForms custom JavaScript decoder (excerpt) [DIG-logic]; sigrok protocol decoders | Yes | M | M: manufacturer PIDs and project-specific checks |
| Headless runs | The same core without the GUI | Yes | S | M: overnight logging |
| Local API for the CLI tools | DA open question 3 | Yes | M | L–M |

### 2.11 Remote panel
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Settings panel with read-back | owowon [OWN-owowon]; Siglent built-in web server [SIG-800]; Rigol remote web interface (7000 series) [RIG-web]; BenchVue [BV] | Yes (DA v1) | M | M |
| Front-panel / menu mirror | Rigol and Siglent web remote | `:SNAP?` every 4 s as is; near-live with FW-UI + FW-KEY | M | L–M |
| Update helper | — | From the next build (`:DECode UPDATE`); there is no rollback | S | L |

### 2.12 Multimeter and component tools
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| DMM panel | Large readout, min/max/avg, hold, trend. dbscrN trend graph [OWN-dbscr]; OpenOSC ideas (NOTES:683) | Yes, in `:MODe DMM` (needs a caution confirmation, DA §5) | S | L–M |
| Guided termination and cable check | With the bus unpowered, measure Ω between A and B: ~120 Ω = one terminator, ~60 Ω = two, very high = none. Then continuity per pin. Compare the testers' cable tests: Goddard [GD1], Swisson [SW350][SW500], DMXcat-E (excerpt) [CT-cat] | Yes, with the DMM: the user probes, the app guides and records | S | M: a classic DMX fault, cheap to check |
| DMX/RDM test source | Generator pattern via `:DECode GEN DMX` or `RDM` (NOTES:628) | Yes as is, but single-ended and a fixed pattern; it needs an RS-485 driver to reach a bus | S | L: the user does not use the generator |
| Component / LCR tester | — | No: there is no hardware for it | — | — |

### 2.13 Session handling
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| Session file | Settings, history, annotations and notes in one file. PicoScope .psdata [PS-fmt]; ngscopeclient .scopesession plus a data folder, history included [NG-main][NG-hist]; Saleae .sal [SAL-save]; DSView .dsl | Yes | M | H: a session recorded at a venue can be reopened later at the desk |
| Offline mode | Open sessions without the instrument. ngscopeclient [NG-main] | Yes, through the same path as the simulator (DA §5 item 11) | S | M |
| Presets | Saved capture setups. PicoScope .pssettings [PS-fmt]; Saleae presets [SAL-save] | Yes | S | H: one click sets up "DMX on A, 500 µs/div, 8K, 2.8 V rising" |
| Notes, markers, labels | Saleae notes and markers [SAL-meas]; ngscopeclient labels, which also pin a capture [NG-hist] | Yes | S | M |

## 3. DMX / RDM features

### 3.1 What only a scope-based app can show

**Evidence that this is a real gap.**
- No tester surveyed measures differential or common-mode voltage. Goddard's manual says the DMXter "does not measure the voltages … neither
  differential nor common mode" [GD1], and it offers a scope-trigger output instead [GD-more].
- Botex Dr.DMX III shows a single "data level" voltage [BOTEX]. The Swisson units list no voltage measurement [SW350][SW500].
- OLA's responder tests do not check E1.20 timing and recommend an inline sniffer for that [OLA-faq]. The timestamps of its ENTTEC sniffer tool are
  host arrival times [OLA-p305].

**Probing assumed.** CH1 on A (Data+) and CH2 on B (Data−), both measured against the DMX common (pin 1).
Caution: with USB connected, the scope's ground is the PC's ground. A laptop on battery or a USB isolator avoids a ground loop through the measurement
(general practice; not checked on this bus).

| Feature | What it shows | Here | Size | Value |
|---|---|---|---|---|
| Levels per driver | Driven high, driven low and idle bias, per packet and per source: the controller, and each responder UID from the decode. Reference: an RS-485 driver gives ≥ 1.5 V differential into 54 Ω; receiver threshold 200 mV [TI-485] | Yes. 8 bits at 1 V/div = 40 mV per count; averaging over a packet does better | S–M | H: finds a weak driver or missing fail-safe bias. The user's A line shows three levels (NOTES:652) |
| Differential and common mode per packet | A − B and (A + B)/2 per packet. RS-485 common-mode range −7 to +12 V (from a TI excerpt, unverified). A ground shift between controller and responder shows as a common-mode step at bus turnaround | Yes, with two channels | S | H |
| RDM turnaround view | Controller releases → bus idles at the bias level → responder BREAK. Shows driver turn-on/turn-off glitches, overlap (both drivers on), and the response delay measured on the analog trace | Yes, when request and reply fit in one window (§0) | M | H: answers the open question of NOTES:559-561 (fixture replies whose first two bytes arrive corrupted: bus noise or responder driver turn-on?) |
| Discovery collision picture | Overlapping DUB replies seen as mid-levels or contention, next to the checksum result. Testers see only "CS BAD" [GD2] | Yes: capture right after a DUB request | M | M |
| Interference finder | Spikes counted, with amplitude, time relative to bit centres, and whether they caused a framing error; frequency from the FFT | Yes | S–M | H: this bus has 1 kHz spikes (NOTES:527) |
| Edge quality and reflections | Rise and fall times, overshoot, ringing, and steps after edges that point to missing or double termination; per driver | Yes, in an "edge study" capture at a fast timebase (for example 100 MSa/s, 80 µs window), because at 1 MSa/s an edge is one sample | M | H |
| Eye diagram per driver | With a mask hit rate, ngscopeclient-style [NG-dec] | Yes | M | H |
| Bit-rate check | Line fitted through all edges in a capture, giving baud far inside ±2 % (8 ms span, 1 µs steps). Compare Goddard's Baud Rate Validation [GD1] | Yes | S | M |

### 3.2 What testers offer that we could copy
| Feature | What it is; who has it | Here | Size | Value |
|---|---|---|---|---|
| DMX timing panel | BREAK, MAB, interslot time, mark-before-break (MBB), start codes, slot count, break-to-break, refresh rate; min/max/avg. Goddard View Parameters [GD1]; Swisson Timings, "accurate to within 1.5 µs" [SW350][SW500]; sigrok dmx512 warnings [SR-dmx]; DMXcat (excerpt) [CT-cat] | BREAK, MAB, interslot and MBB: yes, per capture, at ±1 µs (1 MSa/s). Break-to-break, refresh rate and slot count need two BREAKs in one window, so they work only for frames up to ~8 ms. For longer frames, alternate with slow captures (for example 5 ms/div, about 100 kSa/s, 80 ms window). There a BREAK is ≥ 8.8 samples low, while a 0x00 byte is at most 3.6, so frame boundaries show but bytes do not. Method and rate per timebase unverified on the device | M | H |
| Error flags | Short BREAK or MAB, framing error, > 512 slots; NSC/ASC start codes. Goddard [GD1] | Yes | S | H |
| Slot levels | Table or bar graph in %, decimal or hex. Goddard View Levels [GD1]; Swisson Receive [SW350]; OLA `ola_dmxmonitor` [OLA-mon] | Partly. Slots 1 to ~177 come from each capture at 4 samples/bit. The last ~177 can be counted back from the next BREAK (needs the slot count). The middle slots (~178–335) only if decoding at 2 samples/bit works (500 kSa/s, 16 ms); unverified, and below the decoder's 2.5 limit | M | M–H, depending on universe size |
| Flicker finder | Take a snapshot, then count slots that leave a ± limit. Goddard (default ±4 of 256) [GD1]; Swisson [SW350]; ENTTEC sniffer [ENT-rdm] | Yes, for the visible slots, but only ~5 % of frames are seen: it catches persistent flicker, and a one-frame glitch only rarely | S | M |
| Slot tracer | One slot's value over time. Goddard time graph [GD1]; Swisson Tracer [SW350] | Yes, one point per capture: ~5–10/s against ~44 frames/s | S | M |
| RDM transaction table | Request and reply paired, with delay, responder BREAK / MAB / interslot, length; min / last / max; counters. Goddard View Responder Timing and RDM Sniffer (500 transactions) [GD1][GD2]; ENTTEC RDM Sniffer (legacy product) [ENT-rdm] | Yes, for pairs that fit in one window. Not for long ACK_OVERFLOW chains or 257-byte packets | M | H |
| RDM decode with names | PIDs, NACK reasons, sub-devices, transaction-number check, ACK_TIMER. Goddard [GD2]; ENTTEC [ENT-rdm]; OLA [OLA-rdm] | Yes, passively | M | H |
| Sniffer warnings | Reply without a request, transaction-number mismatch, data outside the response window, DUB preamble not 0xFE, data without a BREAK. Goddard §2 18 [GD2] | Yes, within a window. "No reply" is certain only when the window covers the full response window (≥ 2 ms after the request) | S–M | H |
| Passive device list | The UIDs seen in traffic, each with its measured levels and timing | Yes | S | H: per-fixture signal health, which no tester shows |
| RDM controller (discovery, GET/SET) | Goddard, ENTTEC, OLA, DMXcat | No: the scope cannot drive an RS-485 bus. Possible with an extra RS-485 USB interface run by OLA [OLA-rdm] while the app listens | L | M–H, future |
| Responder conformance tests | OLA `rdm_responder_test.py`, which does no timing checks [OLA-test][OLA-faq]; RDM Integrity, whose timing checks need a DMXter [GD-RI] | No on its own. With OLA driving an interface, the app adds the timing checks OLA lacks | M | M, future |
| Fault injection / intercept | Goddard [GD2][GD-more] | No: nothing to transmit with | — | — |
| Cable and termination test | Goddard, Swisson, DMXcat-E | Guided with the DMM (§2.12) | S | M |

**Limits to preload.** E1.11 and E1.20 are paywalled, so these come from summaries:

| Item | Transmit | Receive | Source |
|---|---|---|---|
| BREAK | ≥ 92 µs | ≥ 88 µs | [OLA-dmx][SW350] |
| MAB | ≥ 12 µs | ≥ 8 µs | [OLA-dmx][SW350] |
| Break-to-break | 1204 µs – 1 s | 1196 µs – 1.25 s | [OLA-dmx][SW350] |
| Refresh rate | ≤ 44 Hz with 512 slots | | [OLA-dmx][SW350] |
| RDM responder delay | 176 µs – 2.0 ms | | [OLE-t]; [GD1] gives 2.1 ms, up to 2.8 ms with inline devices |
| RDM responder packet | BREAK 88–352 µs, MAB ≤ 88 µs | | [OLE-t] |

These match the limits already in the firmware decoder (NOTES:509).

## 4. Recommendation: the ten features that expand this scope most

Ranked by value for DMX/RDM work, weighed against what this scope can deliver. All ten are possible with today's firmware. FW-BOTH, then FW-SEQ, FW-TS and FW-END, would make them faster or more exact.

**First version** (on top of the v1 in DA §6)
1. **Capture loop with a history buffer and session save.** Arm, read deep memory from both channels, time-stamp, keep N captures with pin and
   label, and save and reopen them with presets. Every other feature runs on stored 8K captures, and history makes a rare capture
   revisitable. It is the only "acquisition mode" upgrade this hardware allows (§1).
2. **PC decode drawn on the waveform, plus a packet table.** DMX and RDM with value names, filter, and click-through to the waveform. It removes the scope's
   232-event and text-report limits and puts each byte next to its analog signal. Every product surveyed has this, and it is the base for items 3–9.
3. **Per-packet timing and level measurements, with E1.11/E1.20 limit flags and statistics across captures.** BREAK, MAB, interslot, response
   delay, high/low/idle levels, min/avg/max/n. This is what DMX testers do for timing (Goddard, Swisson), with voltages added, which none of them measure.
4. **Differential and common mode from A on CH1 and B on CH2.** Per-packet differential amplitude and common mode, per source. It is cheap (two reads of one capture), and none of the testers surveyed offers it.
5. **Software triggers on decoded content and timing, with actions.** Keep only captures with a NACK, an error, a PID or UID, start code 0xCC,
   or a short BREAK; then beep, stop or save. This replaces the hardware trigger types the FPGA lacks, as PicoScope's Serial Decoder Search action and Saleae's
   Trigger View do. It is honest about coverage: only 4–8 % of bus time is examined.

**Later**
6. **RDM transaction and turnaround analysis.** Request/reply pairing; delay and responder timing (min/last/max); the analog turnaround with
   driver turn-on glitches; DUB collision pictures; a passive UID list with per-device levels. It goes straight at the open "corrupted first two bytes" question
   (NOTES:559-561), and no tester sees this.
7. **Long-run event recorder.** Hours of capture loop, keeping only anomalies, with counts per hour, trend charts of levels and timing, a packet and
   measurement log, and the coverage meter. Intermittent faults are the hard ones. The gaps mean it samples the bus rather than watching all of it, so the coverage
   meter is essential.
8. **Signal-quality tools.** An eye diagram per driver with mask hit rate, histograms of bit width and levels, an "edge study" mode at a fast
   timebase, and the spike finder. They find reflections, missing termination and interference, and they need many captures, which the loop provides.
9. **DMX frame tools.** Slot table for the visible slots, flicker finder, slot tracer, and refresh rate and slot count from alternating slow
   captures. These are useful, but they are where the 8 ms window hurts most: at best slots 1 to ~177 and the last ~177, and ~5 % of frames.
   That is why they rank below the RDM and signal tools.
10. **Export and report.** Decoded CSV, waveform CSV/HDF5, sigrok `.sr` for a second opinion in PulseView, and an HTML bus-health report. They are cheap, and they let
    results leave the app.

**What the 8K captures and the gaps rule out**
- **No gap-free record.** Refresh rate, flicker and error counts are estimates from 4–8 % of bus time, not counts of every frame. A one-frame glitch needs
  ~30–45 occurrences to be seen once with 90 % odds.
- **No whole 512-slot frame in one capture** at a sample rate the decoder accepts. The middle slots stay out of reach unless 2 samples/bit decoding works.
- **Long RDM replies and chains don't fit.** A 257-byte packet, an ACK_OVERFLOW chain, or a long reply after a late response does not fit in 8 ms.
- **Edge detail and long windows exclude each other.** 1 MSa/s is needed for whole packets, fast timebases for edges; one capture cannot have both.
- **No transmitting.** Active RDM (discovery, GET/SET, conformance tests) needs a separate RS-485 interface, for example one run by OLA.

**Not in the ten, but worth noting.** The roll-mode strip chart (activity over minutes), DMM logging and the guided termination check, the
front-panel mirror (needs FW-UI and FW-KEY), the FFT/spectrogram, and Bode.

## 5. Other findings and what could not be verified

**Other tools noted**
- No sigrok or ngscopeclient driver exists for any OWON HDS scope. sigrok lists only the OWON SDS series, as "planned" [SR-owon].
- OWON's own HDS PC software "can store, analyze, display the data and remote control" (manual text on a mirror, secondary). Its download page is [OWN-dl]; further
  features unverified.
- Open HDS projects besides owowon:
  - qwindelzorf/owon_hds200 (Python, BSD-2): a SCPI REPL with a command validator, a raw-sample dump, and an undocumented `hds_stream.py`. Tested on
    HDS242/272. It warns that unsupported commands can crash the firmware [OWN-qw].
  - dbscrN custom HDS2102S firmware: adds a DMM trend graph [OWN-dbscr].
  - fuho/owon_hds200: a firmware archive [OWN-fuho].
- None of them goes beyond a live view and dumps.
- **RDM decoding exists only in dedicated testers.** sigrok's dmx512 decoder has RDM (start code 0xCC) on its TODO list and has no minimum-MAB check [SR-dmx]. Saleae
  lists no RDM analyzer [SAL-proto]. PicoScope documents only First/Last Slot for DMX512 [PS-dmx].

**Unverified**
- PicoScope 7's own streaming rates and its maximum rapid-trigger segment count. Whether PicoScope decodes across all buffered waveforms.
- All Digilent details: excerpts only.
- Rigol DHO800 web control and record frame counts: snippets only.
- RS-485 common-mode range −7 to +12 V: TI excerpt only.
- The OLE back-off values; the JESE product range.
- On this scope:
  - capture-loop rates (§0);
  - stitching of roll-mode screen data;
  - the sample rate at each slow timebase;
  - decoding at 2 samples/bit;
  - whether `:MEMory CH1` then `:MEMory CH2` both return the same stopped capture over USB. The SWD test (NOTES:573) and `tools/bode.py` suggest they do.

## 6. Sources

**PicoScope 7** (KB = https://www.picotech.com/library/knowledge-bases/oscilloscopes/)
- PS-block KB/block-capture-mode · PS-rapid KB/rapid-trigger-mode · PS-stream KB/streaming-mode · PS-buf KB/waveform-buffer
- PS-ovl KB/waveform-buffer-overlay · PS-ts KB/capture-timestamps · PS-dec KB/serial-bus-decoding-protocol-analysis
- PS-act KB/actions · PS-mask KB/mask-limit-testing · PS-meas KB/measurements · PS-deep KB/deepmeasure · PS-math KB/math-channels
- PS-ref KB/reference-waveforms · PS-pers KB/digital-persistence-modes · PS-spec KB/spectrum-analyzer · PS-trig KB/advanced-digital-triggers
- PS-fmt KB/picoscope-save-file-formats · PS-cli KB/command-line-interface · PS-sdk KB/picoscope-software-development-kit-sdk
- PS-dmx https://manuals.picotech.com/picoscope6/en/decoder-settings.html

**Saleae Logic 2**
- SAL-modes https://www.saleae.com/support/logic-software/capturing-data/capture-modes
- SAL-multi https://www.saleae.com/support/logic-software/capturing-data/suggestions-for-capturing-multiple-instances-of-a-triggered-event-automatically
- SAL-proto https://www.saleae.com/support/protocol-analyzers/supported-protocols/supported-protocols
- SAL-dmx https://www.saleae.com/support/protocol-analyzers/analyzer-user-guides/using-dmx-512
- SAL-hlain https://www.saleae.com/support/extensions-api/hla-frame-format-reference/analyzer-frame-types
- SAL-tab https://www.saleae.com/support/logic-software/viewing-and-analyzing-data/data-table-and-terminal
- SAL-meas https://www.saleae.com/support/logic-software/viewing-and-analyzing-data/measurements-timing-markers
- SAL-hla https://www.saleae.com/support/extensions-api/extensions/high-level-analyzer-extensions
- SAL-auto https://saleae.github.io/logic2-automation/automation.html
- SAL-exp https://www.saleae.com/support/logic-software/saving-and-exporting-data/exporting-data
- SAL-save https://www.saleae.com/support/logic-software/saving-and-exporting-data/saving-loading-and-exporting-data

**Digilent WaveForms** (excerpts only)
- DIG-scope https://files.digilent.com/manuals/WaveForms/3.24.3/scope.html
- DIG-adp https://digilent.com/reference/test-and-measurement/analog-discovery-pro-2230/reference-manual
- DIG-rapid https://digilent.com/blog/rapid-trigger-buffering-with-deep-memory-support/
- DIG-ref https://digilent.com/reference/software/waveforms/waveforms-3/reference-manual
- DIG-net https://files.digilent.com/manuals/WaveForms/3.24.4/network.html
- DIG-logic https://files.digilent.com/manuals/WaveForms/3.24.4/logic.html
- DIG-script https://files.digilent.com/manuals/WaveForms/3.25.1/script.html

**ngscopeclient** (NGD = https://raw.githubusercontent.com/ngscopeclient/scopehal-docs/master/)
- NG-dec NGD/section-decodes.tex · NG-hist NGD/section-history.tex · NG-pa NGD/section-protoanalyzer.tex
- NG-main NGD/section-mainwindow.tex · NG-drv NGD/section-scope-drivers.tex

**sigrok, DSView, OpenHantek6022**
- SR-pd https://sigrok.org/wiki/Protocol_decoders
- SR-dmx https://github.com/sigrokproject/libsigrokdecode/blob/master/decoders/dmx512/pd.py
- SR-pv https://sigrok.org/doc/pulseview/0.4.2/manual.html · SR-cli https://sigrok.org/wiki/Sigrok-cli
- SR-sr https://sigrok.org/wiki/File_format:Sigrok/v2 · SR-owon https://sigrok.org/wiki/Owon_SDS_series
- DSV-prod https://www.dreamsourcelab.com/product/dslogic-series/
- DSV-dock https://raw.githubusercontent.com/DreamSourceLab/DSView/master/DSView/pv/dock/protocoldock.cpp
- DSV-exp https://raw.githubusercontent.com/DreamSourceLab/DSView/master/DSView/pv/dialogs/protocolexp.cpp
- OH https://github.com/OpenHantek/OpenHantek6022 · OH-cl https://raw.githubusercontent.com/OpenHantek/OpenHantek6022/main/CHANGELOG
- OH-lim https://raw.githubusercontent.com/OpenHantek/OpenHantek6022/main/docs/limitations.md

**Rigol, Siglent, Keysight**
- RIG-web https://www.rigolna.com/UltraVision2_User_Interface/
- SIG-800 https://siglentna.com/digital-oscilloscopes/sds800x-hd-digital-storage-oscilloscope/
- BV https://www.keysight.com/us/en/product/BV0004B/pathwave-benchvue-oscilloscopes-app.html
- BV-help https://helpfiles.keysight.com/Standalone_BenchVueSoftware_PW_HelpFiles/PWScopeApp/Content/Welcome.htm
- BV-log https://helpfiles.keysight.com/Standalone_BenchVueSoftware_PW_HelpFiles/PWScopeApp/Content/GUI/Datalog/Measurement%20Settings.htm

**OWON**
- OWN-dl https://en.owon.com.cn/download.html · OWN-owowon https://github.com/seritools/owowon
- OWN-qw https://github.com/qwindelzorf/owon_hds200 · OWN-dbscr https://github.com/dbscrN/OWON-HDS2102S-Custom-Firmware
- OWN-fuho https://github.com/fuho/owon_hds200

**DMX / RDM testers and references**
- GD1 https://www.goddarddesign.com/pdf_doc/v4.39_sec1_a.pdf (DMXter4 manual §1) · GD2 https://goddarddesign.com/pdf_doc/dmxman4.32_sec2.pdf (§2)
- GD-more https://goddarddesign.com/dmxter4_more.html · GD-RI https://goddarddesign.com/RDM-I.html
- OLA-test https://docs.openlighting.org/ola/man/man1/rdm_responder_test.py.1.html · OLA-faq https://www.openlighting.org/?p=294
- OLA-ui https://wiki.openlighting.org/index.php/Using_the_RDM_Test_UI · OLA-p305 https://www.openlighting.org/?p=305
- OLA-mon https://docs.openlighting.org/ola/man/man1/ola_dmxmonitor.1.html · OLA-rdm https://wiki.openlighting.org/index.php/RDM_with_OLA
- OLA-dmx https://wiki.openlighting.org/index.php/DMX (summary of E1.11 timing)
- OLE-t https://docs.openlighting.org/ole/doc/latest/transceiver__timing_8h_source.html
- ENT-rdm https://support.enttec.com/legacy-product/legacy-products/rdm-kit-range-7051170531705327053370534-legacy-product
- SW350 https://www.acclaimlighting.com/cdn/shop/files/XMT-350_20guide_20v1-0a.pdf
- SW500 http://www.la-bs.com/ObjetsMultimedia/65627/FR/XMT-500_SWISSON_me.pdf
- CT-cat https://www.citytheatrical.com/products/electronics/other-electronic/dmxcat-multi-function-test-tool (excerpt)
- BOTEX https://images.static-thomann.de/pics/atg/atgdata/document/manual/1961_dr.dmx_iii_ba_e.pdf
- TI-485 https://www.ti.com/document-viewer/lit/html/SLLA272D/GUID-332884F3-ABB8-40DB-8B40-D5430EABBD00

## Open questions for the user
1. Can you probe A and B separately, both against pin 1? Common mode and per-driver levels need that. Is the PC on USB earth-grounded?
2. Do you have, or want, an RS-485 USB interface that OLA supports? It would let the app add timing to active RDM tests.
3. How many slots do your universes use? Beyond ~177 slots, the slot features are partial.
4. Which matters more to you: unattended long runs for intermittent faults, or interactive inspection of single transactions?
5. Should the next firmware build carry `:MEMory BOTH`, the capture sequencer, timestamps and the `:DECode?` end marker?
6. Should the app decode on the PC (recommended: no RAM limits, analog next to bytes), with the scope's decoder kept for stand-alone use?
