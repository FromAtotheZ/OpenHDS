"""The wave file (Save > File > Wave) holds the record: every row is the sample of its index, none lost, no stale tail.

    python tools/emu/tests/csv_rows.py [--package fw/build/usb/Scope.upp]

OWON's export read the capture memory in pieces of 600 samples and threw two samples away before each piece, so the
file lost samples 600 and 601, 1200 and 1201 and so on, and its last rows were not part of the capture (measured on the
scope on 2026-12-13, analysis/csv_bug; reported for stock firmware on the EEVblog forum). fw/wave_csv.c now reads the
record as every other reader of the patch does (decode_ui.c readout_open) and stops 32 samples before the memory's end.

Each case saves a wave file from a record in which every sample is different from its neighbours for both channels,
reads the file back with `:MEMory? D` and compares every row. The record model answers as the scope's FIFOs do for
that read: after a request (0x3A) two throwaway pairs, then CH1 and CH2 in turn. Exit code 1 when a case fails.
"""
import argparse
import os
import struct
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, ROOT)
from tools.emu import Machine  # noqa: E402

TAIL = 32


class Record:
    """Stands in for Fpga.sample. A request (0x3A = 1) starts the stream anew; any other write does not."""

    def __init__(self, fpga, depth):
        self.fpga, self.pos, self.seen, self.requests = fpga, 0, 0, 0
        self.ch = ([(i * 7) % 201 - 100 for i in range(depth)], [(i * 13 + 5) % 199 - 99 for i in range(depth)])
        fpga.watch = []

    def __and__(self, mask):
        w = self.fpga.watch
        if any(r == 0x3A and v == 1 for r, v in w[self.seen:]):
            self.pos = -4
            self.requests += 1
        self.seen = len(w)
        i, self.pos = self.pos, self.pos + 1
        if i < 0:
            return 0
        d = self.ch[i & 1]
        return d[i >> 1] & mask if i >> 1 < len(d) else 0x55 & mask      # (behind the record: not the record)


def fetch(m, name):
    out = b""
    for k in range(64):
        r = m.scpi(f":MEMory? D {k} {name}", raw=True, settle_ms=300)
        n = struct.unpack_from("<I", r)[0]
        out += r[4:4 + n]
        if n < 32768:
            break
    return out


def case(package, depth, src, strips):
    m = Machine(package)
    m.scpi(f":ACQuire:DEPMem {depth // 1000}K")
    m.scpi(":CH2:DISPlay ON")
    m.scpi(f":DECode X {1 if strips else 0}")
    m.wait_ms(800)
    m.key(18, settle_ms=300)                              # stop
    rec = Record(m.fpga, depth)
    m.fpga.sample = rec
    m.paint_stack()
    m.key(10, settle_ms=300)                              # the Save list: File type Wave, File name, Wave source, Save file
    for _ in range(3):
        m.key(12, settle_ms=80)
    if src:
        m.key(14, settle_ms=200)                          # Wave source CH1 -> CH2
    m.key(12, settle_ms=80)
    before = m.screenshot()
    m.key(14, settle_ms=300)
    m.wait_ms(6000)
    stack = m.stack_used()
    m.fpga.sample = 0
    text = fetch(m, "wave1.csv").decode("latin-1").splitlines()
    head = [l for l in text if l and not l[0].isdigit()]
    rows = [l.split(",") for l in text if l[:1].isdigit()]
    kv = dict(l.split(":,", 1) for l in head if ":," in l)
    k = pos = None
    for name, v in kv.items():
        if name.startswith("Voltage per ADC"):
            k = float(v.rstrip("mV")) / 1000 if v.endswith("mV") else float(v.rstrip("V"))
        if name.startswith("Vertical pos"):
            pos = float(v.rstrip("mV")) / 1000 if v.endswith("mV") else float(v.rstrip("V"))
    want_ch = "CH2" if src else "CH1"
    problems = []
    if kv.get("Channel\t\t\t  ", "").strip() != want_ch:
        problems.append(f"the file says channel {kv.get(chr(67) + 'hannel' + chr(9) * 3 + '  ')!r}, not {want_ch}")
    if len(rows) != depth - TAIL:
        problems.append(f"{len(rows)} rows, not {depth - TAIL}")
    if [int(r[0]) for r in rows] != list(range(len(rows))):
        problems.append("the index column does not count 0, 1, 2 ...")
    if k and pos is not None and rows:
        unit = 1000 if any("Voltage(mV)" in l for l in head) else 1    # (the old generation writes millivolts)
        got = [round(float(r[1]) / unit / k + pos / k) for r in rows]
        data = rec.ch[src]
        wrong = [i for i, g in enumerate(got) if i >= len(data) or g != data[i]]
        if wrong:
            i = wrong[0]
            problems.append(f"{len(wrong)} rows are not the record's sample of their index, first row {i}: {got[i]} for {data[i] if i < len(data) else 'nothing'}")
    else:
        problems.append("no scale in the file's head")
    after = m.screenshot()
    status = m.scpi(":DECode?").splitlines()[0]
    print(f"{'ok    ' if not problems else 'FAILED'} {depth // 1000}K {want_ch} strips {'on ' if strips else 'off'}: {len(rows)} rows, "
          f"{rec.requests} requests, stack {stack}, build {m.image.build_id()}" + "".join("\n         " + p for p in problems))
    if "build=" not in status:
        problems.append("no status after the save")
        print("         the scope does not answer after the save")
    return not problems, before, after


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
    a = ap.parse_args()
    bad = 0
    for depth, src, strips in ((8000, 0, True), (4000, 1, True), (8000, 1, False), (4000, 0, False)):
        ok, _, _ = case(a.package, depth, src, strips)
        bad += not ok
    print("all as expected" if not bad else f"{bad} cases FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
