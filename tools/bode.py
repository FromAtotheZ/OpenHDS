#!/usr/bin/env python3
"""Bode plot (gain and phase against frequency) with the scope's own generator, over USB.

  bode.py [--start 10] [--stop 1e6] [--points 25] [--amp 2] [--out bode.csv] [--png bode.png]

Wiring: generator output -> circuit input and CH1; circuit output -> CH2 (both probes x1, DC).
For each frequency: :FUNCtion:FREQuency, a timebase that holds about 8 periods, one Single
capture, both channels' deep memory (:MEMory CHx / :MEMory?, patched firmware), and a least-squares
sine fit at the known frequency -> amplitude and phase per channel. Gain = V(CH2) / V(CH1), phase
= CH2 - CH1. V/div is adjusted per point so the signal spans 2..9 divisions. The sample rate comes
from :DECode? (rate=). Generator, timebase, V/div, offsets and trigger sweep are restored at the end.

Only documented setter/query forms are sent (analysis/device/scpi.md): a malformed SCPI command
can crash the scope.
"""
import argparse
import math
import os
import re
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scope_usb import Scope  # noqa: E402

TIMEBASES = ("1.0ns 2.0ns 5.0ns 10ns 20ns 50ns 100ns 200ns 500ns 1.0us 2.0us 5.0us 10us 20us 50us "
             "100us 200us 500us 1.0ms 2.0ms 5.0ms 10ms 20ms 50ms 100ms 200ms 500ms 1.0s 2.0s 5.0s 10s").split()
VDIVS = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10]
SI = {"n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0}


def tb_seconds(s):
    m = re.fullmatch(r"([\d.]+)(n|u|m|)s", s)
    return float(m.group(1)) * SI[m.group(2)]


def vdiv_text(v):
    return f"{v * 1000:g}mV" if v < 1 else f"{v:g}V"


def text(s, cmd):
    return s.query_text(cmd).decode("ascii", "replace").strip()


def capture(s, timeout):
    """Single shot, then both channels' samples (signed codes)."""
    s.send(":TRIGger:SWEep SINGle")
    t0 = time.monotonic()
    out = {}
    for ch in (1, 2):
        s.send(f":MEMory CH{ch}")
        while True:
            data = s.framed(":MEMory?")
            if data:
                break
            if time.monotonic() - t0 > timeout:
                return None
            time.sleep(0.1)
        out[ch] = struct.unpack(f"{len(data)}b", data)
    return out


def sine_fit(x, w):
    """x[n] ~ a sin(wn) + b cos(wn) + c: returns amplitude, phase (rad), offset"""
    S = [[0.0] * 3 for _ in range(3)]
    v = [0.0] * 3
    for n, y in enumerate(x):
        r = (math.sin(w * n), math.cos(w * n), 1.0)
        for i in range(3):
            v[i] += r[i] * y
            for j in range(3):
                S[i][j] += r[i] * r[j]
    for i in range(3):                       # Gauss-Jordan
        p = S[i][i]
        S[i] = [q / p for q in S[i]]
        v[i] /= p
        for k in range(3):
            if k != i:
                f = S[k][i]
                S[k] = [q - f * r for q, r in zip(S[k], S[i])]
                v[k] -= f * v[i]
    a, b, c = v
    return math.hypot(a, b), math.atan2(b, a), c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=float, default=10)
    ap.add_argument("--stop", type=float, default=1e6)
    ap.add_argument("--points", type=int, default=25)
    ap.add_argument("--amp", type=float, default=2.0, help="generator amplitude, Vpp")
    ap.add_argument("--out", default="bode.csv")
    ap.add_argument("--png")
    ap.add_argument("--timeout", type=float, default=10)
    a = ap.parse_args()
    s = Scope()

    saved = {q: text(s, q + "?") for q in (":FUNCtion:FREQuency", ":FUNCtion:AMPLitude", ":HORizontal:SCALe",
                                            ":CH1:SCALe", ":CH2:SCALe", ":CH1:OFFSet", ":CH2:OFFSet",
                                            ":TRIGger:SWEep", ":TRIGger:SOURce")}
    print("saved:", saved)
    s.send(":FUNCtion SINE")                 # also switches the output on
    s.send(f":FUNCtion:AMPLitude {a.amp}")
    s.send(":CH1:OFFSet 0")
    s.send(":CH2:OFFSet 0")
    s.send(":TRIGger:SOURce CH1")
    vd = {1: 1.0, 2: 1.0}
    for ch in (1, 2):
        s.send(f":CH{ch}:SCALe {vdiv_text(vd[ch])}")

    rows = []
    try:
        for k in range(a.points):
            f = a.start * (a.stop / a.start) ** (k / max(1, a.points - 1))
            s.send(f":FUNCtion:FREQuency {f:.6g}")
            tb = next((t for t in TIMEBASES if 12 * tb_seconds(t) >= 8 / f), TIMEBASES[-1])
            s.send(f":HORizontal:SCALe {tb}")
            time.sleep(0.3)
            for attempt in range(4):         # V/div ranging
                rec = capture(s, a.timeout + 12 * tb_seconds(tb))
                if rec is None:
                    break
                again = False
                for ch in (1, 2):
                    x = rec[ch]
                    i = VDIVS.index(vd[ch]) if vd[ch] in VDIVS else 6
                    if (max(x) > 115 or min(x) < -115) and i + 1 < len(VDIVS):
                        vd[ch] = VDIVS[i + 1]
                        again = True
                    elif max(x) - min(x) < 50 and i > 0:
                        vd[ch] = VDIVS[i - 1]
                        again = True
                    if again:
                        s.send(f":CH{ch}:SCALe {vdiv_text(vd[ch])}")
                if not again:
                    break
                time.sleep(0.3)
            if rec is None:
                print(f"{f:10.4g} Hz: no capture")
                continue
            rate = int(re.search(r"rate=(\d+)", text(s, ":DECode?")).group(1))
            w = 2 * math.pi * f / rate
            (a1, p1, _), (a2, p2, _) = sine_fit(rec[1], w), sine_fit(rec[2], w)
            v1, v2 = a1 * vd[1] / 25 * 2, a2 * vd[2] / 25 * 2      # Vpp
            gain = 20 * math.log10(v2 / v1) if v1 > 0 and v2 > 0 else float("nan")
            ph = (math.degrees(p2 - p1) + 180) % 360 - 180
            rows.append((f, gain, ph, v1, v2, rate))
            print(f"{f:10.4g} Hz  {gain:7.2f} dB  {ph:7.1f} deg   CH1 {v1:.3f} Vpp  CH2 {v2:.3f} Vpp  ({rate} Sa/s)")
    finally:
        for q, v in saved.items():           # restore (query replies are valid setter arguments)
            if q.endswith("SCALe") and q.startswith(":CH"):
                v = vdiv_text(float(v))
            elif q == ":HORizontal:SCALe":
                v = min(TIMEBASES, key=lambda t: abs(math.log(tb_seconds(t) / float(v))))
            s.send(f"{q} {v}")
            time.sleep(0.05)

    with open(a.out, "w") as fp:
        fp.write("freq_hz,gain_db,phase_deg,ch1_vpp,ch2_vpp,rate\n")
        for r in rows:
            fp.write(",".join(f"{x:.6g}" for x in r) + "\n")
    print("wrote", a.out)
    if a.png and rows:
        plot(rows, a.png)
        print("wrote", a.png)


def plot(rows, path):
    from PIL import Image, ImageDraw
    W, H, L, T = 640, 480, 50, 20
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f0, f1 = math.log10(rows[0][0]), math.log10(rows[-1][0])
    gmin = min(r[1] for r in rows if r[1] == r[1])
    gmax = max(r[1] for r in rows if r[1] == r[1])
    gmin, gmax = math.floor(min(gmin, -3) / 10) * 10, math.ceil(max(gmax, 3) / 10) * 10
    x = lambda f: L + (math.log10(f) - f0) / max(1e-9, f1 - f0) * (W - L - 20)
    for panel, (lo, hi, idx, unit) in enumerate(((gmin, gmax, 1, "dB"), (-180, 180, 2, "deg"))):
        top, bot = T + panel * (H // 2), (panel + 1) * (H // 2) - 30
        y = lambda v: bot - (v - lo) / (hi - lo) * (bot - top)
        d.rectangle([L, top, W - 20, bot], outline="black")
        for k in range(5):
            v = lo + (hi - lo) * k / 4
            d.line([L, y(v), W - 20, y(v)], fill="#ddd")
            d.text((5, y(v) - 6), f"{v:g}{unit}", fill="black")
        pts = [(x(r[0]), y(r[idx])) for r in rows if r[idx] == r[idx]]
        d.line(pts, fill="blue", width=2)
    for e in range(math.ceil(f0), math.floor(f1) + 1):
        d.text((x(10 ** e) - 10, H - 25), f"1e{e}", fill="black")
    img.save(path)


if __name__ == "__main__":
    main()
