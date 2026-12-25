#!/usr/bin/env python3
"""Step 10: the lane under the waveform in the emulated firmware, as pictures (PC only; not a unittest).

    python tools/emu/tests/lane_shots.py [--package fw/build/usb/Scope.upp] [--out analysis/step10_dev]

A capture file is lent to the emulated sample FIFOs as in plog_shots.py; the record is "taken" at
500 us/div, 8K, and decoded with strips on (the long list has the positions) and View = Lane. The
FPGA draws the trace on the scope; the emulator shows the MCU's layer only, so the pictures have the
boxes and the stock status bar but no waveform.
Writes lane_dmx_frame.png (a whole DMX frame), lane_dmx_zoom.png (zoomed in four steps, a few
bytes), lane_rdm_fields.png (an RDM message zoomed, with its field line), lane_short_list.png (strips
off) and prints the window after each step: time base index, first sample, samples per column.
"""
import argparse
import os
import struct
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)

from tools.emu import Machine                    # noqa: E402

CAPTURES = os.path.join(ROOT, "experiments", "low_rate", "device")


class Record:
    """Stands in for Fpga.sample: `record & 0xFF` is the next byte the sample FIFOs give."""

    def __init__(self, fpga, ch1):
        self.fpga, self.ch = fpga, (bytes(ch1), bytes(len(ch1)))
        self.writes, self.pos = -1, 0

    def __and__(self, mask):
        if self.fpga.writes != self.writes:
            self.writes, self.pos = self.fpga.writes, -4
        i, self.pos = self.pos, self.pos + 1
        if i < 0:
            return 0
        data = self.ch[i & 1]
        return data[i >> 1] & mask if i >> 1 < len(data) else 0


# FW_WIN_SPC, FW_TB_IDX, FW_WIN_START (fw/fw_api.h) per stock program: the a05 addresses, and for a package built for
# a08 (tools/build_patch.py --target a08) what tools/targets/a08.py FW_RAM gives for them
WINDOW = {"A05": (0x20001BE0, 0x20001D20, 0x20000140),
          "A07": (0x20001C40, 0x20001D80, 0x20000140),     # (tools/targets/a07.py FW_RAM)
          "A08": (0x20001C98, 0x20001DD8, 0x20000138),
          "C11": (0x20001D38, 0x20001E78, 0x20000138),     # (tools/targets/c11.py FW_RAM, 2026-12-14)
          "O07": (0x20001D24, 0x20001E38, 0x20000138),     # (tools/targets/o07.py FW_RAM, 2026-12-20)
          "C06": (0x20001CE0, 0x20001E20, 0x20000128)}     # (tools/targets/c06.py FW_RAM, 2026-12-14)


def window(m):
    if m.t.name not in WINDOW:                   # (the older old-generation programs: from their tables)
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import targets
        ram = targets.load(m.t.name.lower()).FW_RAM
        WINDOW[m.t.name] = tuple(ram[a] for a in WINDOW["A05"])
    spc_at, tb_at, start_at = WINDOW[m.t.name]
    spc = struct.unpack("<f", m.rd(spc_at, 4))[0]
    return f"time base {m.rd8(tb_at)}, first sample {struct.unpack('<i', m.rd(start_at, 4))[0]}, {spc:g} samples a column"


def decode(m, name):
    m.fpga.sample = Record(m.fpga, open(os.path.join(CAPTURES, name), "rb").read())
    m.scpi(":DECode RUN", settle_ms=400)
    return m.scpi(":DECode?").split("\n")[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
    ap.add_argument("--out", default=os.path.join(ROOT, "analysis", "step10_dev"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    m = Machine(a.package)
    print(f"build {m.image.build_id()}")
    m.scpi(":ACQuire:DEPMem 8K")
    m.scpi(":HORizontal:SCALe 500us")
    m.scpi(":DECode X 1")
    m.wait_ms(800)
    m.key(18, settle_ms=400)                     # stop
    for k in (10, 14, 4):                        # Save list, its first row: the Decode menu; Settings: the list
        m.key(k, settle_ms=150)
    for _ in range(5):
        m.key(12, settle_ms=80)                  # the View row
    for _ in range(4):
        m.key(14, settle_ms=100)                 # Auto -> Hex -> RDM -> DMX -> Lane
    m.key(8, settle_ms=200)                      # the list away, the bar stays
    print(decode(m, "gen_dmx_inverted_1M_0.bin"))
    m.key(2, settle_ms=200)                      # Next: the second packet (the DMX frame), its start code
    for _ in range(3):
        m.key(14, settle_ms=120)                 # a few slots to the right
    m.wait_ms(400)
    print("whole frame:", window(m))
    m.screenshot().save(os.path.join(a.out, "lane_dmx_frame.png"))
    for _ in range(4):
        m.key(11, settle_ms=200)                 # zoom in
    m.wait_ms(400)
    print("zoomed:     ", window(m))
    m.screenshot().save(os.path.join(a.out, "lane_dmx_zoom.png"))
    for _ in range(4):
        m.key(12, settle_ms=200)                 # and out again
    print(decode(m, "bus_rdm_1M_1.bin"))
    for _ in range(3):
        m.key(14, settle_ms=120)
    for _ in range(4):
        m.key(11, settle_ms=200)
    m.wait_ms(400)
    print("RDM zoomed: ", window(m))
    m.screenshot().save(os.path.join(a.out, "lane_rdm_fields.png"))
    for _ in range(9):
        m.key(11, settle_ms=150)                 # to the stock limit
    print("zoom limit: ", window(m))
    for _ in range(20):
        m.key(12, settle_ms=150)
    print("out limit:  ", window(m))
    for _ in range(5):
        m.key(11, settle_ms=150)
    m.scpi(":DECode X 0")
    m.wait_ms(800)
    print(decode(m, "bus_rdm_1M_1.bin"))
    m.wait_ms(400)
    m.screenshot().save(os.path.join(a.out, "lane_short_list.png"))
    m.fpga.sample = 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
