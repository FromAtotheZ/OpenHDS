#!/usr/bin/env python3
"""Step 9: the packet log in the emulated firmware, as pictures (PC only; not a unittest).

    python tools/emu/tests/plog_shots.py [--package fw/build/usb/Scope.upp] [--out analysis/step9_dev]

The emulator has no signal: its sample FIFOs return one value (Fpga.sample). As tools/emu_stage6.py
did for step 6, `sample` is replaced by an object whose `& 0xFF` hands out a capture file sample by
sample (CH1 and CH2 in turn, as the firmware pops them, starting again whenever the firmware has
written an FPGA register since the last sample), so the ARM code decodes real records. Each decode
(`:DECode RUN`) appends its packets to the log; then the Decode list's last row opens the list.
Writes plog_list.png, plog_top.png (scrolled up), plog_cleared.png and prints the `:DECode? L` reply.
Exit code 0 = the reply and the list are as expected.
"""
import argparse
import os
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)

from tools.emu import Machine                    # noqa: E402

CAPTURES = os.path.join(ROOT, "experiments", "low_rate", "device")


class Record:
    """Stands in for Fpga.sample: `record & 0xFF` is the next byte the sample FIFOs give (two
    throwaway pairs, then CH1 and CH2 in turn: decode_ui.c readout_open)."""

    def __init__(self, fpga, ch1):
        self.fpga, self.ch = fpga, (bytes(ch1), bytes(len(ch1)))
        self.writes, self.pos = -1, 0

    def __and__(self, mask):
        if self.fpga.writes != self.writes:      # a register was written: a new readout
            self.writes, self.pos = self.fpga.writes, -4
        i, self.pos = self.pos, self.pos + 1
        if i < 0:
            return 0
        data = self.ch[i & 1]
        return data[i >> 1] & mask if i >> 1 < len(data) else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
    ap.add_argument("--out", default=os.path.join(ROOT, "analysis", "step9_dev"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    m = Machine(a.package)
    print(f"build {m.image.build_id()}")
    m.scpi(":ACQuire:DEPMem 8K")
    m.key(18, settle_ms=300)                     # stop: a decode reads the stored record
    m.scpi(":DECode LOG CLEAR")
    runs = 0
    for name in ("bus_rdm_1M_1.bin", "gen_dmx_inverted_1M_0.bin", "bus_rdm_1M_5.bin", "bus_rdm_1M_3.bin", "bus_rdm_1M_6.bin",
                 "bus_rdm_1M_1.bin", "gen_dmx_inverted_1M_3.bin", "bus_rdm_1M_7.bin"):
        path = os.path.join(CAPTURES, name)
        if not os.path.exists(path):
            print(f"(no {path})")
            continue
        m.fpga.sample = Record(m.fpga, open(path, "rb").read())
        m.scpi(":DECode RUN", settle_ms=400)
        runs += 1
    m.fpga.sample = 0
    reply = m.scpi(":DECode? L")
    print(reply)
    lines = reply.strip().split("\n")
    ok = lines[0].startswith("# log packets=") and lines[-1] == "# end" and len(lines) > runs and all(len(x) <= 80 for x in lines)
    for k in (10, 14, 4):                        # Save list, its first row: the Decode menu; Settings: the list
        m.key(k, settle_ms=150)
    for _ in range(12):
        m.key(12, settle_ms=80)
    m.key(14, settle_ms=300)                     # "Packet log >"
    m.wait_ms(300)
    m.screenshot().save(os.path.join(a.out, "plog_list.png"))
    for _ in range(6):
        m.key(11, settle_ms=80)
    m.wait_ms(300)
    m.screenshot().save(os.path.join(a.out, "plog_top.png"))
    for _ in range(40):
        m.key(12, settle_ms=60)
    m.key(14, settle_ms=300)                     # "Clear log", right arrow
    m.wait_ms(300)
    m.screenshot().save(os.path.join(a.out, "plog_cleared.png"))
    cleared = m.scpi(":DECode? L")
    print(cleared)
    ok = ok and cleared == "# log packets=0 bad=0 kept=0 sent=0\n# end\n"
    m.key(8, settle_ms=300)                      # Back: the Decode list again
    m.screenshot().save(os.path.join(a.out, "plog_back.png"))
    print("as expected" if ok else "NOT as expected")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
