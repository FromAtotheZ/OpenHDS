#!/usr/bin/env python3
"""Decode tests on the real scope with its own generator as the signal: every one-wire protocol, the analysis modes.

    %USERPROFILE%\\re-tools\\pyenv\\Scripts\\python.exe tools\\gen_protocol_test.py [--only NAME ...] [--log FILE]

Needs: OpenHDS build 29362076 or newer (`:DECode GEN CLEAR / L / PLAY`, docs/SCPI.md), CH1 wired to the generator
output (Gen Out), the WinUSB driver of tools/scope_usb.py. I2C and SPI need two wires and are not tried here.

What it changes on the scope, and puts back at the end (also after an error or Ctrl+C):
- Screen memory: Strips (switched on if it is not, and left on), scope mode (`:MODe OSC`), CH1 200 mV/div at offset 0, the time base and horizontal offset of each case, the trigger
  (CH1, edge, level 0 V, DC, sweep Normal), the decoder's mode, baud, format, Stop on and option;
- the generator: its output on (`:CHANnel ON`) and its table (our waveform), then `:DECode GEN OFF` (its own waveform
  again) and the output as it was. Amplitude, offset and waveform settings of the generator are not changed (1 Vpp
  about 0 V as found; on CH1, through a 10:1 probe with its setting 10X, that is 1 Vpp: 5 div at 200 mV/div).
Never sent: `:FUNCtion <name>` and everything on the do-not-send list.

Each case: the waveform (made by desktop/scopeapp/synthproto.py, the app's tested signal maker, or here) goes into the
generator's table as runs (`GEN L <code> <count>`, code 0 = the low level, 16383 the high one), plays at a rate in ns
per table sample; the scope is set to a sample rate that the decoder needs; a hunt (Stop on Any) takes captures until
one holds a packet; the scope's own `:DECode?` report must then hold the expected text. The analysis modes run on a
stopped capture instead. Prints PASS / FAIL per case and writes everything to the log.
"""
import argparse
import math
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "desktop"))

import numpy as np  # noqa: E402

from scopeapp import synthproto as sp  # noqa: E402

HI, LO = 16383, 0


def runs(levels, hi=HI, lo=LO):
    """Levels (0/1 per table sample, or table codes when not 0/1) as (code, count) runs, at most 8192 samples."""
    a = np.asarray(levels)[:8192]
    if a.max() <= 1:
        a = np.where(a > 0, hi, lo)
    out, start = [], 0
    for k in range(1, len(a) + 1):
        if k == len(a) or a[k] != a[start]:
            out.append((int(a[start]), k - start))
            start = k
    return out


def dmx_levels(slots, frames_at_us, sc=0, table_us=1.0):
    """DMX frames (start code sc, then `slots`) starting at the given times, idle high, at table_us per sample."""
    bits = []
    t = 0.0
    out = np.ones(8192, dtype=np.uint8)
    for at in frames_at_us:
        k = int(round(at / table_us))
        seq = [0] * 44 + [1] * 3                       # BREAK 176 us, MAB 12 us (in 4 us bits)
        for b in [sc] + list(slots):
            seq += [0] + [(b >> i) & 1 for i in range(8)] + [1, 1]
        lev = sp._stretch(seq, 4.0 / table_us)
        out[k:k + len(lev)] = lev[:8192 - k]
    del bits, t
    return out


def sine_codes(periods=64, h3=0.03):
    k = np.arange(8192)
    x = np.sin(2 * math.pi * periods * k / 8192) + h3 * np.sin(2 * math.pi * 3 * periods * k / 8192)
    return np.round(8191.5 + 8000 * x / (1 + h3)).astype(int)


def square_codes(period=1024, high=307):
    k = np.arange(8192)
    return np.where(k % period < high, HI, LO)


# name: (waveform builder -> (levels or codes, ns per table sample) or "DMX"/"RDM"/"INV" for the firmware's own frames,
#        time base, horizontal offset (div), trigger edge, decoder settings, expected texts in the report, how)
def cases():
    req = sp.modbus_frame(1, 3, bytes([0x00, 0x6B, 0x00, 0x03]))
    rep = sp.modbus_frame(1, 3, bytes([0x06, 0x02, 0x2B, 0x00, 0x00, 0x00, 0x64]))
    uart_text = sp.uart(b"Hello OpenHDS", 1e6 / 115200, lead_bits=40, tail_bits=40)
    glitchy = sp.uart(b"GLITCH TEST 0000", 1e6 / 115200, lead_bits=200, tail_bits=40).copy()   # (enough low samples for the level search)
    glitchy[60] = glitchy[120] = 0                     # two spikes of one table sample (1 us) in the idle line
    weak = np.concatenate([np.full(300, 8192),         # released bus in the middle, then a weaker transmitter (swing 4000..12000)
                           np.where(sp.uart(b"WEAK", 1e6 / 115200, lead_bits=20, tail_bits=20) > 0, 12000, 4000),
                           np.full(300, 8192)])
    return [
        ("dmx_firmware_250k", "DMX", None, "2.0ms", 4, "FALL", ["PROTO DMX", "BAUD AUTO"],
         [" len=8152us b2b=8192us: 1 2 3 4 5 6 7 8 9 10 "], "hunt"),
        ("dmx_1M_refresh", (dmx_levels(range(1, 51), [500, 4596]), 1000), None, "500us", 2, "FALL", ["PROTO DMX", "BAUD 250000"],
         ["DMX n=50 brk=176us mab=12us len=", r"re: b2b=409[567]us: 1 2 3 "], "hunt"),   # (each break to a sample: +-1 us)
        ("dmx_firmware_1M", "DMX", None, "500us", 4, "FALL", ["PROTO DMX", "BAUD AUTO"],
         ["DMX n=", " brk=176us mab=12us"], "hunt"),
        ("fft_of_dmx", "DMX", None, "500us", 0, "FALL", ["PROTO FFT", "OPT 0"], ["peak ", "THD"], "analyse"),
        ("meas_of_dmx", "DMX", None, "500us", 0, "FALL", ["PROTO MEAS"], ["rise ", "duty "], "analyse"),
        ("dmx_inverted", "INV", None, "2.0ms", 4, "RISe", ["PROTO DMX", "BAUD AUTO"], [" pol=inv ", "DMX n=180 "], "hunt"),
        ("rdm_discovery", "RDM", None, "500us", 2, "FALL", ["PROTO DMX", "BAUD AUTO"], ["RDM DISC ", " cs=OK"], "hunt"),
        ("uart_115200", (uart_text, 1000), None, "500us", 2, "FALL", ["PROTO UART", "BAUD 115200", "FORMAT 8N1"],
         ["48 65 6C 6C 6F 20 4F 70 65 6E 48 44 53"], "hunt"),
        ("uart_autobaud", (uart_text, 1000), None, "500us", 2, "FALL", ["PROTO UART", "BAUD AUTO", "FORMAT 8N1"],
         ["48 65 6C 6C 6F 20 4F 70 65 6E 48 44 53"], "hunt"),
        ("uart_glitches", (glitchy, 1000), None, "500us", 2, "FALL", ["PROTO UART", "BAUD 115200", "FORMAT 8N1"],
         ["47 4C 49 54 43 48 20 54 45 53 54 20 30 30 30 30", " glitch=2 "], "hunt"),
        ("uart_weak_3level", (weak, 1000), None, "500us", 2, "FALL", ["PROTO UART", "BAUD 115200", "FORMAT 8N1"],
         ["57 45 41 4B"], "hunt"),
        ("lin_19200", (np.concatenate([np.ones(400, np.uint8), sp.lin(0x23, bytes([0x01, 0x02, 0x03]), 1e6 / 19200 / 2), np.ones(400, np.uint8)]), 2000), None,
         "1.0ms", 4, "FALL", ["PROTO LIN", "BAUD 19200"], ["LIN ID 23", "cs OK"], "hunt"),
        ("can_125k", (sp.can(spb=8), 1000), None, "500us", 2, "FALL", ["PROTO CAN", "BAUD 125000"], [" CRC OK ACK"], "hunt"),
        ("can_canh_canl", (sp.can(spb=8, inverted=True), 1000), None, "500us", 2, "RISe", ["PROTO CAN", "BAUD 125000"],
         [" CRC OK ACK", " pol=inv "], "hunt"),
        ("modbus_19200_8e1", (sp.modbus([req, rep], 1e6 / 19200 / 4, fmt="8E1"), 4000), None, "1.0ms", 4, "FALL",
         ["PROTO MODBUS", "BAUD 19200", "FORMAT 8E1"], ["Modbus 1 Read Holding Registers CRC OK"], "hunt"),
        ("ws2812", (sp.ws2812(rate=20_000_000), 50), None, "20us", 4, "RISe", ["PROTO WS2812"], ["WS2812 2 LEDs"], "hunt"),
        ("nec_ir", (sp.nec(rate=100_000), 10000), None, "10ms", 4, "FALL", ["PROTO IR"], ["NEC addr 00 cmd 45 OK"], "hunt"),
        ("fft_square", (square_codes(128, 64), 1000), None, "500us", 0, "RISe", ["PROTO FFT", "OPT 0"], ["peak 7.8", "THD 4"], "analyse"),
        ("meas_square_30", (square_codes(), 1000), None, "500us", 0, "RISe", ["PROTO MEAS"], ["duty 30."], "analyse"),
    ]


class Bench:
    def __init__(self, log):
        from scope_usb import Scope
        self.s = Scope()
        self.log = log

    def q(self, cmd):
        return self.s.query_text(cmd).decode("latin-1").strip()

    def sync(self):
        """A short query: when its reply is here, the scope has done every command before it."""
        self.s.query(":MODe?")

    def send(self, cmd, pause=0.0):
        self.s.send(cmd)
        if pause:
            time.sleep(pause)

    def note(self, text):
        print(text)
        self.log.write(text + "\n")
        self.log.flush()


KEEP = [":MODe", ":CH1:SCALe", ":CH1:OFFSet", ":HORizontal:SCALe", ":HORizontal:OFFSet", ":TRIGger:EDGe",
        ":TRIGger:EDGe:LEVel", ":TRIGger:SOURce", ":TRIGger:COUPling", ":TRIGger:SWEep", ":CHANnel", ":RUNNing"]
FORM = {":CH1:SCALe": lambda v: {"1e+01": "10V", "5e+00": "5V", "2e+00": "2V", "1e+00": "1V"}.get(v, v),
        ":HORizontal:SCALe": lambda v: {"1e-03": "1.0ms", "5e-04": "500us", "2e-03": "2.0ms"}.get(v, v),
        ":TRIGger:EDGe:LEVel": lambda v: "0V" if v.startswith("0.00") else v}


def setup_case(b, tb, hoff, edge, settings):
    b.send(":TRIGger:SWEep NORMal", 0.3)
    b.send(f":HORizontal:SCALe {tb}", 0.4)
    b.send(f":HORizontal:OFFSet {hoff:.2f}", 0.3)
    b.send(f":TRIGger:EDGe {edge}", 0.2)
    for st in settings:
        b.send(f":DECode {st}", 0.15)


def load(b, wave):
    if isinstance(wave, str):
        b.send(f":DECode GEN {wave}", 0.5)
        return 0
    levels, ns = wave
    rr = runs(levels)
    b.send(":DECode GEN CLEAR")
    b.sync()
    for code, n in rr:
        while n > 0:
            b.send(f":DECode GEN L {code} {min(n, 9999)}")
            b.sync()                                   # (the scope keeps only a few commands: one sent while a long run is
            n -= min(n, 9999)                          #  being written was dropped - found on the device, 2026-12-06)
    b.send(f":DECode GEN PLAY {ns}", 0.4)
    return len(rr)


def hunt(b, wait=12.0):
    b.send(":DECode FILTER Any", 0.1)
    b.send(":DECode HUNT")
    t0 = time.time()
    rep = ""
    while time.time() - t0 < wait:
        time.sleep(0.6)
        rep = b.q(":DECode?")
        if "status=hunting" not in rep:
            return rep
    b.send(":DECode STOP", 0.4)
    return b.q(":DECode?") + "\n(hunt stopped after %.0f s)" % wait


def analyse(b):
    b.send(":RUNNing RUN", 0.6)
    b.send(":RUNNing STOP", 0.5)
    b.send(":DECode RUN", 1.5)
    return b.q(":DECode?")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--only", nargs="*", help="run only these cases")
    p.add_argument("--log", default=os.path.join(ROOT, "analysis", "gen_protocol_test.log"))
    a = p.parse_args(argv)
    todo = [c for c in cases() if not a.only or c[0] in a.only]
    with open(a.log, "a", encoding="utf-8") as log:
        b = Bench(log)
        report = b.q(":DECode?")
        build = next((int(w[6:]) for w in report.split() if w.startswith("build=")), 0)
        b.note(f"==== {time.strftime('%Y-%m-%d %H:%M:%S')} build {build}")
        if build < 29362076:                             # no `:DECode GEN L`: only the firmware's own frames
            skipped = [c[0] for c in todo if not isinstance(c[1], str)]
            todo = [c for c in todo if isinstance(c[1], str)]
            b.note(f"build {build} has no `:DECode GEN L` (29362076 on): only the firmware's frames; not run: {' '.join(skipped)}")
        before = {k: b.q(k + "?") for k in KEEP}
        if "|Strips" not in b.q(":DECode? R SYS"):          # Screen memory = Strips (DMX at 1 and 2 samples a bit and the
            b.send(":DECode X 1", 0.5)                         # frame times need it): switched on, and left on
        b.note("before: " + "  ".join(f"{k}={v}" for k, v in before.items()))
        results = []
        try:
            b.send(":MODe OSC", 2.5)
            b.send(":CH1:SCALe 200mV", 0.4)                # (the generator's 1 Vpp reaches CH1 as 1 Vpp: 5 div)
            b.note(f"CH1 scale now {b.q(':CH1:SCALe?')}")
            b.send(":CH1:OFFSet 0.00", 0.3)
            b.send(":TRIGger:SOURce CH1", 0.2)
            b.send(":TRIGger:COUPling DC", 0.2)
            b.send(":TRIGger:EDGe:LEVel 0V", 0.2)
            b.send(":CHANnel ON", 0.8)
            for name, wave, _x, tb, hoff, edge, settings, want, how in todo:
                nruns = load(b, wave)
                setup_case(b, tb, hoff, edge, settings)
                b.send(":RUNNing RUN", 0.8)
                rep = hunt(b) if how == "hunt" else analyse(b)
                rate = next((w for w in rep.split() if w.startswith("rate=")), "rate=?")
                ok = all(re.search(w[3:], rep) if w.startswith("re:") else w in rep for w in want)   # ("re:" = a regex)
                results.append((name, ok))
                b.note(f"{'PASS' if ok else 'FAIL'}  {name}  ({nruns} runs, {tb}, {rate}; wanted {want})")
                for line in rep.splitlines()[:12]:
                    b.note("      " + line[:220])
        finally:
            b.send(":DECode STOP", 0.3)
            b.send(":DECode GEN OFF", 0.5)
            b.send(":DECode PROTO DMX", 0.1)
            b.send(":DECode BAUD AUTO", 0.1)
            b.send(":DECode FORMAT 8N1", 0.1)
            b.send(":DECode FILTER Any", 0.1)
            b.send(f":CHANnel {before[':CHANnel']}", 0.5)
            for k in (":TRIGger:SWEep", ":TRIGger:EDGe", ":TRIGger:EDGe:LEVel", ":TRIGger:SOURce", ":TRIGger:COUPling",
                      ":HORizontal:SCALe", ":HORizontal:OFFSet", ":CH1:SCALe", ":CH1:OFFSet"):
                b.send(f"{k} {FORM.get(k, lambda v: v)(before[k])}", 0.3)
            if before[":RUNNing"].upper().startswith("RUN"):
                b.send(":RUNNing RUN", 0.3)
            b.send(f":MODe {before[':MODe']}", 2.5)
            after = {k: b.q(k + "?") for k in KEEP}
            same = [k for k in KEEP if after[k] == before[k]]
            b.note("after:  " + "  ".join(f"{k}={v}" for k, v in after.items()))
            b.note(f"restored {len(same)} of {len(KEEP)}" + ("" if len(same) == len(KEEP) else
                   "; differ: " + ", ".join(k for k in KEEP if after[k] != before[k])))
        b.note(f"{sum(ok for _, ok in results)} of {len(results)} passed: " + " ".join(n for n, ok in results if not ok))
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main())
