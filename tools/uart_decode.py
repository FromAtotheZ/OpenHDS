#!/usr/bin/env python3
"""Decode UART / RS485 / DMX bytes from an HDS2202S screen capture.

Screen data is 300 columns of (max, min) pairs spanning 12 divisions, so one column is
12 * timebase / 300 (0.8 us at 20 us/div). Samples are 25 counts per division, zero at the
channel's OFFSET. Each column's level is its (max+min)/2 midpoint against one threshold
(default 1.0 V); midpoints are far steadier than max/min, which carry ringing spikes of
~0.7 V. For a 3.3 V RS485 transceiver probed on A: low midpoints ~0.6-0.9 V, idle (released
bus) ~1.4-1.9 V, high ~2.5 V, so idle and high both read as mark (1), as a UART sees them.
Bits are sampled at their centres. Needs >= ~4 columns per bit (DMX: 20 us/div or faster).

    python uart_decode.py capture.json [--baud 250000] [--bits 8] [--stop 2] [--thresh 1.0]
    python uart_decode.py live [--wait 30] [--save captures/x.json] [...]
    python uart_decode.py packet [--acquire 200us] [--timebase 20us] [--save captures/p.json]
        one single shot at --acquire, then zoom to --timebase and pan through the stored memory.
        Needs the Single trigger set up (e.g. rising edge ~2.8 V on a 3.3 V bus).
"""
import argparse
import json
import os
import re
import sys
import time

DIVS, COLS, COUNTS_PER_DIV = 12, 300, 25
SI = {"n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0}


def parse_si(s, unit):
    m = re.fullmatch(rf"\s*(-?[\d.]+)\s*([num]?){unit}\s*", s)
    return float(m.group(1)) * SI[m.group(2)]


def scaling(head, ch_name):
    ch = next(c for c in head["CHANNEL"] if c["NAME"] == ch_name)
    # firmware V2.3.0 reported SCALE before the probe ("100mV" with a 10X probe); V2.5.1
    # reports it at the probe tip ("1.00 V"), which is what this unit runs now
    volts_per_div = parse_si(ch["SCALE"], "V")
    return float(ch["OFFSET"]), COUNTS_PER_DIV / volts_per_div  # zero (counts), counts per volt


def columns(samples):
    """Live captures send 600 values = 300 (max, min) pairs; a zoomed view of stored memory
    while stopped sends 300 plain samples (header DATALEN 300), one per column."""
    if len(samples) <= COLS:
        return [(s, s) for s in samples]
    return [(samples[i], samples[i + 1]) for i in range(0, len(samples) - 1, 2)]


def classify(samples, zero, cpv, thresh_v):
    t2 = 2 * (zero + thresh_v * cpv)
    return [int(mx + mn > t2) for mx, mn in columns(samples)]


def level_at(cls, col):
    return cls[min(max(int(col), 0), len(cls) - 1)]


def decode(cls, col_s, baud, bits=8, stop=2):
    bit = 1.0 / baud / col_s                       # columns per bit
    frame = 1 + bits + stop
    span = int(bit // 4)                           # +-1 column at 5 columns/bit, 0 below 4

    def sample(pos):
        """Bit value at pos: majority of the columns around it, so a single noise spike
        can't flip a bit (an RDM checksum caught exactly that with single-column sampling)."""
        c = int(pos)
        win = [cls[i] for i in range(c - span, c + span + 1) if 0 <= i < len(cls)]
        return int(2 * sum(win) > len(win)) if win else level_at(cls, pos)

    # a column holding a falling edge contains both extremes, so its midpoint still reads 1:
    # the edge lies inside the last '1' column, on average half a column before the first '0'
    falls = [i - 0.5 for i in range(1, len(cls)) if cls[i - 1] == 1 and cls[i] == 0]

    def next_fall(after):
        return next((f for f in falls if f >= after), None)

    def run(first):
        out, t = [], first
        while t is not None and t + 1.5 * bit <= len(cls):
            if all(sample(t + (k + 0.5) * bit) == 0 for k in range(frame)
                   if t + (k + 0.5) * bit < len(cls)) and t + frame * bit <= len(cls):
                end = t + frame * bit                       # BREAK: low for a whole frame or more
                while end < len(cls) and level_at(cls, end) == 0:
                    end += 1
                out.append(("BREAK", t, end - t, True))
                t = next_fall(end)
                continue
            if t + frame * bit > len(cls):
                break                                        # partial frame at the right edge
            val = sum(sample(t + (k + 1.5) * bit) << k for k in range(bits))
            ok = all(sample(t + (1 + bits + s + 0.5) * bit) == 1 for s in range(stop))
            out.append(("BYTE", t, val, ok))
            t = next_fall(t + (frame - 0.5) * bit)           # resync on the next start edge
        return out

    # with back-to-back frames the first falling edge may be a data edge, not a start bit:
    # try every edge within the first frame and keep the alignment with most valid frames
    candidates = [f for f in falls if f < falls[0] + frame * bit] if falls else []
    best = max((run(f) for f in candidates), key=lambda r: sum(1 for e in r if e[3]), default=[])
    return best, bit


def report(head, samples, args):
    col_s = DIVS * parse_si(head["TIMEBASE"]["SCALE"], "s") / COLS
    zero, cpv = scaling(head, args.ch)
    cls = classify(samples, zero, cpv, args.thresh)
    events, bit = decode(cls, col_s, args.baud, args.bits, args.stop)
    lo_v = (min(samples) - zero) / cpv
    hi_v = (max(samples) - zero) / cpv
    print(f"{head['TIMEBASE']['SCALE']}/div: {col_s * 1e6:.3f} us/column, {bit:.2f} columns/bit "
          f"@ {args.baud} baud; signal {lo_v:.2f}..{hi_v:.2f} V, threshold {args.thresh} V")
    if bit < 1.9:
        print("WARNING: fewer than 2 columns per bit - use a faster timebase")
    if args.verbose:
        print("".join(map(str, cls)))
    us = col_s * 1e6
    print_events([(k, t * us, v * us if k == "BREAK" else v, ok) for k, t, v, ok in events])
    if not events:
        state = {0: "low (inside a BREAK)", 1: "idle/high"}.get(cls[0]) if len(set(cls)) == 1 else None
        if state:
            print(f"line {state} across the whole capture")


def events_us(head, samples, args):
    """Decode one capture; event times (and BREAK lengths) in microseconds from screen left."""
    col_s = DIVS * parse_si(head["TIMEBASE"]["SCALE"], "s") / COLS
    zero, cpv = scaling(head, args.ch)
    events, _ = decode(classify(samples, zero, cpv, args.thresh), col_s, args.baud, args.bits, args.stop)
    us = col_s * 1e6
    return [(k, t * us, v * us if k == "BREAK" else v, ok) for k, t, v, ok in events]


def print_events(events):
    for kind, t, val, ok in events:
        if kind == "BREAK":
            print(f"{t:8.1f} us  BREAK  {val:.0f}+ us low")
        else:
            c = chr(val) if 32 <= val < 127 else "."
            print(f"{t:8.1f} us  0x{val:02X}  {val:3d}  '{c}'{'' if ok else '  FRAMING ERROR'}")
    nbytes = sum(1 for e in events if e[0] == "BYTE")
    good = sum(1 for e in events if e[0] == "BYTE" and e[3])
    print(f"{good} bytes OK, {nbytes - good} framing errors")


RDM_FIELDS = (["start code", "sub-start code", "message length"] + ["destination UID"] * 6
              + ["source UID"] * 6 + ["transaction number", "port ID / response type",
              "message count", "sub-device", "sub-device", "command class", "parameter ID",
              "parameter ID", "parameter data length"])
RDM_CC = {0x10: "DISCOVERY", 0x11: "DISCOVERY RESPONSE", 0x20: "GET", 0x21: "GET RESPONSE",
          0x30: "SET", 0x31: "SET RESPONSE"}
RDM_PID = {0x0001: "DISC_UNIQUE_BRANCH", 0x0002: "DISC_MUTE", 0x0003: "DISC_UN_MUTE",
           0x0050: "SUPPORTED_PARAMETERS", 0x0060: "DEVICE_INFO", 0x0080: "DEVICE_MODEL_DESCRIPTION",
           0x0081: "MANUFACTURER_LABEL", 0x0082: "DEVICE_LABEL", 0x00C0: "SOFTWARE_VERSION_LABEL",
           0x00E0: "DMX_PERSONALITY", 0x00F0: "DMX_START_ADDRESS", 0x1000: "IDENTIFY_DEVICE"}


def annotate(vals):
    """Interpret a byte stream that starts at a DMX/RDM start code."""
    if not vals:
        return
    if vals[0] == 0x00:
        print("DMX512 null start code; slots: " +
              " ".join(f"{i}={v}" for i, v in enumerate(vals[1:], 1)))
        return
    if vals[0] != 0xCC:
        print(f"start code 0x{vals[0]:02X} (not DMX 0x00 / RDM 0xCC)")
        return
    if len(vals) < 3:
        print("RDM start code, but too few bytes captured to read the header")
        return
    n = vals[2]                                   # message length: start code .. end of PD
    print(f"RDM message, length {n} (parameter data {n - 24} bytes) + 2 checksum bytes")
    uid = lambda a: f"{vals[a]:02X}{vals[a + 1]:02X}:{''.join(f'{b:02X}' for b in vals[a + 2:a + 6])}"
    if len(vals) >= 9:
        print(f"  destination UID {uid(3)}")
    if len(vals) >= 15:
        print(f"  source UID      {uid(9)}")
    if len(vals) >= 24:
        print(f"  transaction {vals[15]}, port/resp {vals[16]}, msg count {vals[17]}, "
              f"sub-device {vals[18] << 8 | vals[19]}")
        pid = vals[21] << 8 | vals[22]
        print(f"  {RDM_CC.get(vals[20], hex(vals[20]))}  PID 0x{pid:04X} {RDM_PID.get(pid, '')}  "
              f"PDL {vals[23]}  data {' '.join(f'{b:02X}' for b in vals[24:n])}")
    if len(vals) >= n + 2:
        calc, got = sum(vals[:n]) & 0xFFFF, vals[n] << 8 | vals[n + 1]
        print(f"  checksum 0x{got:04X}, computed 0x{calc:04X}: {'OK' if calc == got else 'MISMATCH'}")
    else:
        print(f"  ({len(vals)} of {n + 2} bytes captured - widen --span to reach the checksum)")


def arm_single(scope, timeout):
    """Re-arm a single-shot acquisition and wait until it has triggered and stopped."""
    scope.send(":RUNNing RUN")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.25)
        if scope.query(":RUNNing?").strip() == b"STOP":
            return True
    return False


def capture_packet(scope, args):
    """One single shot at a slow timebase (long memory, e.g. 4K @ 1.25 MSa/s = 3.3 ms at
    200 us/div, still 5 samples per DMX bit), then - while stopped - zoom to a fast view
    timebase and pan through the stored memory, decoding each view and stitching them.
    Re-arming per view would splice different packets together. The scope clamps the pan
    to the stored memory, so views are placed by the HOFFSET it reports (25 per division)."""
    step = DIVS - 3                         # 3 divisions overlap > one 8N2 byte at 20 us/div
    send = lambda c, wait=0.4: (scope.send(c), time.sleep(wait))
    send(f":HORIzontal:SCALe {args.acquire}")
    send(f":HORIzontal:OFFSet {args.acq_offset}")   # the trigger sits mid-memory; push the window later
    if not arm_single(scope, args.wait or 10):
        print(f"no trigger within {args.wait or 10:.0f} s")
        return []
    send(f":HORIzontal:SCALe {args.timebase}")
    send(":HORIzontal:OFFSet -10000")       # clamps to the start of stored memory
    head, _ = scope.capture()
    off = float(head["TIMEBASE"]["HOFFSET"]) / COUNTS_PER_DIV
    views, seen = [], set()
    while True:
        send(f":HORIzontal:OFFSet {off:.4f}")
        head, chans = scope.capture()
        hoff = float(head["TIMEBASE"]["HOFFSET"])
        if hoff in seen:
            break                           # clamped at the end of stored memory
        seen.add(hoff)
        views.append({"hoff": hoff, "head": head, "channels": chans})
        off += step
    send(f":HORIzontal:SCALe {args.acquire}")
    send(":HORIzontal:OFFSet 0")
    if args.save:
        with open(args.save, "w") as f:
            json.dump({"views": views, "acquire": args.acquire, "time": time.time()}, f)
    return views


def rebuild_stream(views, ch):
    """Place every view by its HOFFSET; returns flattened (max, min) columns of the whole memory."""
    head = views[0]["head"]
    col_us = DIVS * parse_si(head["TIMEBASE"]["SCALE"], "s") * 1e6 / COLS
    stream, mismatches = {}, 0
    for v in views:
        tb_us = parse_si(v["head"]["TIMEBASE"]["SCALE"], "s") * 1e6
        start = round(v["hoff"] / COUNTS_PER_DIV * tb_us / col_us)    # view start, in samples
        for i, col in enumerate(columns(v["channels"][ch])):
            if start + i in stream and stream[start + i] != col:
                mismatches += 1
            stream[start + i] = col
    lo, hi = min(stream), max(stream)
    gaps = sum(1 for i in range(lo, hi + 1) if i not in stream)
    flat = [x for i in range(lo, hi + 1) for x in stream.get(i, stream[lo])]
    return flat, lo, hi, col_us, mismatches, gaps


def stitch(views, args, acquire="?"):
    """Rebuild the stored memory from the zoomed views and decode it in one pass.
    All views are slices of the same acquisition; each is placed by its HOFFSET (at 20 us/div
    one HOFFSET unit is exactly one 0.8 us sample). Decoding views separately and merging
    misreads bytes cut by a view's left edge, so don't."""
    if not views:
        return []
    flat, lo, hi, col_us, mismatches, gaps = rebuild_stream(views, args.ch)
    head = views[0]["head"]
    zero, cpv = scaling(head, args.ch)
    events, _ = decode(classify(flat, zero, cpv, args.thresh), col_us * 1e-6, args.baud, args.bits, args.stop)
    print(f"1 acquisition at {acquire}/div ({head['SAMPLE'].get('DEPMEM')} @ "
          f"{head['SAMPLE'].get('SAMPLERATE')}), {len(views)} views at "
          f"{head['TIMEBASE'].get('SCALE')}/div -> {hi - lo + 1} samples; "
          f"{mismatches} overlap mismatches, {gaps} gaps")
    return [(k, (lo + t) * col_us, v * col_us if k == "BREAK" else v, ok) for k, t, v, ok in events]


def show_packet(events):
    print_events(events)
    breaks = [i for i, e in enumerate(events) if e[0] == "BREAK"]
    annotate([e[2] for e in events[breaks[0] + 1 if breaks else 0:] if e[0] == "BYTE"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="capture .json, 'live' (current screen) or 'packet' "
                                   "(single shots stepped by trigger delay, stitched)")
    ap.add_argument("--acquire", default="200us",
                    help="packet mode: timebase for the single shot (sets how long the memory spans)")
    ap.add_argument("--timebase", default="20us",
                    help="packet mode: zoomed view timebase for decoding (SCPI spelling)")
    ap.add_argument("--acq-offset", type=float, default=4,
                    help="packet mode: horizontal delay (divisions) while acquiring, so more of "
                         "the memory lies after the trigger")
    ap.add_argument("--baud", type=int, default=250000)
    ap.add_argument("--bits", type=int, default=8)
    ap.add_argument("--stop", type=int, default=2)
    ap.add_argument("--thresh", type=float, default=1.0, help="column-midpoint threshold in volts")
    ap.add_argument("--ch", default="CH1")
    ap.add_argument("--save", help="live/packet mode: also save the raw capture here")
    ap.add_argument("--export", help="saved packet capture: write the rebuilt int8 sample stream here")
    ap.add_argument("--wait", type=float, default=0,
                    help="live mode: keep capturing up to this many seconds until there is traffic")
    ap.add_argument("-v", "--verbose", action="store_true", help="print column classes")
    args = ap.parse_args()
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    if args.source == "packet":
        from scope_usb import Scope
        show_packet(stitch(capture_packet(Scope(), args), args, args.acquire))
        return
    if args.source == "live":
        from scope_usb import Scope
        scope, deadline = Scope(), time.monotonic() + args.wait
        while True:
            head, chans = scope.capture()
            if args.ch not in chans or time.monotonic() >= deadline:
                break
            zero, cpv = scaling(head, args.ch)
            if 0 in classify(chans[args.ch], zero, cpv, args.thresh):
                break                                   # screen holds traffic, not just idle
            time.sleep(0.3)
        if args.save:
            with open(args.save, "w") as f:
                json.dump({"head": head, "channels": chans, "time": time.time()}, f)
    else:
        d = json.load(open(args.source))
        if "views" in d:                                # a saved packet capture: re-stitch offline
            if args.export:                             # raw int8 sample stream for fw/test
                flat = rebuild_stream(d["views"], args.ch)[0]
                with open(args.export, "wb") as f:
                    f.write(bytes(v & 0xFF for v in flat[0::2]))
                zero, cpv = scaling(d["views"][0]["head"], args.ch)
                print(f"wrote {len(flat) // 2} samples to {args.export}; "
                      f"{args.thresh} V threshold = {round(zero + args.thresh * cpv)} counts")
                return
            show_packet(stitch(d["views"], args, d.get("acquire", "?")))
            return
        head, chans = d["head"], d["channels"]
    if args.ch not in chans:
        sys.exit(f"{args.ch} not in capture (enabled channels: {list(chans)})")
    report(head, chans[args.ch], args)


if __name__ == "__main__":
    main()
