#!/usr/bin/env python3
"""Step 6 in the emulator (tools/emu of the repository root, used as it is; PC only, nothing here
talks to the scope).

    python experiments/quick/ws/tools/emu_stage6.py [--package Scope.upp] [--ref Scope.upp] [--out DIR]

1. Nothing else changed: the new build against the build it was made from (fw/build/base6/Scope.upp =
   28902782, the one on the scope): the scope screen, the six lists with a few rows down, the Decode
   menu and its list, and a status screen (a decode of the emulator's flat line: "No signal levels
   found"), with strips off and with strips on. Every picture must be the reference's.
2. A decode in the emulated firmware. The emulator has no signal: its sample FIFOs return one value
   (Fpga.sample). This script lends it one without touching the emulator: `sample` becomes an object
   whose `& 0xFF` hands out a capture file sample by sample, CH1 and CH2 in turn as the firmware pops
   them, starting again whenever the firmware has written an FPGA register since the last sample
   (a new readout request). So the ARM code of the build decodes real records:
   - each capture's `:DECode?` reply, strips off and on, must be what the host test program prints
     for it (fw/test/test_ui report <file> [strips]): the same events, packets and text from the
     compiled firmware as from the host build;
   - a DMX frame of 236 bytes at 3 samples a bit (238 events: more than the short list holds): the
     reply and pictures of the packet view and the hex view, last pages, from the long list.
Exit code 0 = everything as expected.
"""
import argparse
import os
import re
import subprocess
import sys

WS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
# (step 8: the script came into the main tree with the feature branch; there the tree is the root itself.
#  Give --package, --ref and --out: the defaults name the feature workspace's folders. fw/test/test_ui
#  must be built, see its header.)
ROOT = WS if os.path.isdir(os.path.join(WS, "tools", "emu")) else os.path.normpath(os.path.join(WS, "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True                   # (nothing is written into the main tree: no .pyc, no boot cache)

from tools.emu import Machine                    # noqa: E402

CAPTURES = os.path.join(ROOT, "experiments", "low_rate", "device")
DATA = os.path.join(WS, "fw", "test", "data")
problems = []


def check(ok, text):
    print(("ok    " if ok else "FAIL  ") + text)
    if not ok:
        problems.append(text)


class Record:
    """Stands in for Fpga.sample: `record & 0xFF` is the next byte the sample FIFOs give. The firmware
    pops CH1 and CH2 in turn after two throwaway pairs (decode_ui.c readout_open)."""

    def __init__(self, fpga, ch1, ch2=None):
        self.fpga, self.ch = fpga, (bytes(ch1), bytes(ch2 if ch2 is not None else len(ch1)))
        self.writes, self.pos, self.sessions = -1, 0, 0

    def __and__(self, mask):
        if self.fpga.writes != self.writes:      # a register was written: a new readout
            self.writes, self.pos = self.fpga.writes, -4
            self.sessions += 1
        i, self.pos = self.pos, self.pos + 1
        if i < 0:
            return 0
        data = self.ch[i & 1]
        return data[i >> 1] & mask if i >> 1 < len(data) else 0


def frame_3spb():
    """Mark, a BREAK of 25 bits, a mark of 3, 236 bytes 0..235 with two stop bits, at 3 samples a bit,
    as fw/test/test_ui.c section 31 makes it (mark +26, space -24)."""
    bits = [1] * 10 + [0] * 25 + [1] * 3
    for v in range(236):
        bits += [0] + [(v >> b) & 1 for b in range(8)] + [1, 1]
    s = [26 if b else -24 for b in bits for _ in range(3)]
    return bytes((x + 256) % 256 for x in (s + [26] * 8000)[:8000])


def core(report):
    """A :DECode? reply without what differs between two machines: time, strips, build, sample rate."""
    lines = report.replace("\r", "").strip().split("\n")
    lines[0] = re.sub(r" (up|sf|sp|st|build|rate|tries|logged|theme)=\S+", "", lines[0])
    return untrig("\n".join(lines))


def untrig(text):
    """Without each packet line's time from the trigger (`trig=<time> `, build 29372294 on): it comes from the time
    base and offset of the machine that decoded, which differ between the emulator and the host test."""
    return re.sub(r"(^|\n)trig=\S+ ", r"\1", text)


def host_report(path, strips):
    exe = os.path.join(WS, "fw", "test", "test_ui.exe" if os.name == "nt" else "test_ui")
    r = subprocess.run([exe, "report", path] + (["strips"] if strips else []), capture_output=True, text=True,
                       cwd=os.path.join(WS, "fw", "test"))
    return r.stdout


def same(new, ref, name, shots, out):
    a, b = new.screenshot(), ref.screenshot()
    shots.append((name, a.indices == b.indices))
    if a.indices != b.indices:
        a.save(os.path.join(out, "DIFF_new_" + re.sub(r"\W+", "_", name) + ".png"))
        b.save(os.path.join(out, "DIFF_ref_" + re.sub(r"\W+", "_", name) + ".png"))


def unchanged(new, ref, out):
    for strips in (0, 1):
        shots = []
        for m in (new, ref):
            m.scpi(f":DECode X {strips}")
            m.wait_ms(600)
        same(new, ref, "scope screen", shots, out)
        for key, rows in ((17, 3), (6, 4), (7, 3), (15, 3), (10, 3), (9, 6)):
            for m in (new, ref):
                m.key(key)
            same(new, ref, f"list of key {key}", shots, out)
            if strips == 0 or key == 9:
                new.screenshot().save(os.path.join(out, f"list_key{key}_{'strips' if strips else 'full'}.png"))
            for row in range(rows):
                for m in (new, ref):
                    m.key(12, settle_ms=80)
                same(new, ref, f"list of key {key}, row {row + 1}", shots, out)
            for m in (new, ref):
                m.key(8)
        for seq, name in (([10, 14], "Decode menu"), ([10, 14, 4], "Decode list")):
            for m in (new, ref):
                m.key(8)
                m.key(8)
                for k in seq:
                    m.key(k, settle_ms=150)
            same(new, ref, name, shots, out)
            new.screenshot().save(os.path.join(out, f"{name.replace(' ', '_').lower()}_{'strips' if strips else 'full'}.png"))
            for _ in range(6 if seq[-1] == 4 else 0):
                for m in (new, ref):
                    m.key(12, settle_ms=80)
                same(new, ref, name + ", a row down", shots, out)
        for m in (new, ref):                     # the status screen: the flat line, decoded
            m.key(8)
            m.key(8)
            m.key(18, settle_ms=300)
            m.scpi(":DECode RUN", settle_ms=300)
        same(new, ref, "status line after RUN on a flat line", shots, out)
        new.screenshot().save(os.path.join(out, f"status_{'strips' if strips else 'full'}.png"))
        ra, rb = new.scpi(":DECode?"), ref.scpi(":DECode?")
        check("status=no-levels" in ra and " events=0 lost=0 weak=0 list=short " in ra and ra.endswith("# end\n") and
              core(ra).replace(" lost=0 weak=0 list=short", "") == core(rb),
              f"strips {'on' if strips else 'off'}: the report of the flat line is the reference's but for lost= / list=")
        for m in (new, ref):
            m.scpi(":DECode STOP")
            m.key(18, settle_ms=300)
        bad = [n for n, ok in shots if not ok]
        check(not bad, f"strips {'on' if strips else 'off'}: {len(shots)} pictures equal to the reference's" +
              (f"; different: {bad}" if bad else ""))


def decode(m, samples, strips):
    m.scpi(f":DECode X {strips}")
    m.wait_ms(600)
    rec = Record(m.fpga, samples)
    m.fpga.sample = rec
    m.scpi(":DECode RUN", settle_ms=300)
    reply = m.scpi(":DECode?")
    return reply, rec


def decodes(new, out):
    new.scpi(":ACQuire:DEPMem 8K")
    new.key(18, settle_ms=300)                   # stop: a decode reads the stored record
    files = [os.path.join(CAPTURES, f"bus_rdm_1M_{k}.bin") for k in range(1, 9)]
    files += [os.path.join(CAPTURES, f"gen_dmx_inverted_1M_{k}.bin") for k in (0, 3)]
    files += [os.path.join(DATA, n) for n in ("hunt_8k_1.bin", "hunt_8k_r2.bin", "hunt_8k_s3.bin", "meas_ch1.bin", "usb_mem.bin")]
    n = 0
    for path in files:
        if not os.path.exists(path):
            print(f"      (no {path})")
            continue
        samples = open(path, "rb").read()
        for strips in (0, 1):
            reply, rec = decode(new, samples, strips)
            want = host_report(path, strips)
            ok = core(reply) == core(want) and (" list=long " if strips else " list=short ") in reply and rec.sessions >= 2
            n += ok
            if not ok:
                check(False, f"{os.path.basename(path)}, strips {'on' if strips else 'off'}: the emulated firmware and the host "
                             f"build answer differently:\n{core(reply)}\n{core(want)}")
    check(n >= 20, f"{n} decodes of real captures in the emulated firmware (strips off and on) give the host build's reply")

    # more events than the short list holds
    path = os.path.join(out, "frame_3spb.bin")
    open(path, "wb").write(frame_3spb())
    want_line = "DMX n=235 brk=100us mab=12us: " + " ".join(str(k) for k in range(1, 236))
    for strips in (0, 1):
        reply, rec = decode(new, frame_3spb(), strips)
        joined = untrig(reply.replace("\n+", ""))
        print("      " + reply.split("\n")[0])
        if strips:
            check(" spb=3.00 events=238 lost=0 weak=0 list=long packets=1 " in reply and joined.split("\n")[1] == want_line and
                  max(len(x) for x in reply.split("\n")[1:]) <= 240 and core(reply) == core(host_report(path, 1)),
                  "the 236-byte frame, strips on: 238 events in the long list, all 235 slots in the reply, lines of at most 240 characters")
        else:
            check(" spb=3.00 events=232 lost=6 weak=0 list=short packets=1 " in reply and joined.split("\n")[1].startswith("DMX n=229 ") and
                  core(reply) == core(host_report(path, 0)), "the 236-byte frame, strips off: 232 events in the short list, 6 lost")
    # the pictures: the packet view's last page, the hex view's last page (strips are on; no Back
    # before them: with no list open Back takes the result off the screen)
    new.key(10)
    new.key(14, settle_ms=150)                   # Save list, first row: the Decode menu
    new.wait_ms(300)
    new.screenshot().save(os.path.join(out, "long_dmx_page1.png"))
    for _ in range(7):
        new.key(2, settle_ms=150)                # Next
    new.wait_ms(300)
    new.screenshot().save(os.path.join(out, "long_dmx_page8.png"))
    new.key(4, settle_ms=150)                    # Settings: the list; View is its sixth row
    for _ in range(5):
        new.key(12, settle_ms=80)
    new.key(14, settle_ms=150)                   # Auto -> Hex
    new.key(8, settle_ms=150)
    for _ in range(6):
        new.key(2, settle_ms=150)
    new.wait_ms(300)
    new.screenshot().save(os.path.join(out, "long_hex_page7.png"))
    # the area is lost: the multimeter and back
    new.key(5, settle_ms=400)
    new.key(5, settle_ms=400)
    new.key(5, settle_ms=800)
    new.wait_ms(800)
    reply = new.scpi(":DECode?")
    new.wait_ms(400)
    new.screenshot().save(os.path.join(out, "long_lost.png"))
    check(" status=lost " in reply and " events=0 lost=0 weak=0 list=short packets=0 " in reply and reply.count("\n") == 2,
          "after the multimeter and the generator: the long result is gone, the report says status=lost\n      " + reply.split("\n")[0])
    new.scpi(":DECode RUN", settle_ms=300)
    reply = new.scpi(":DECode?")
    check(" status=ok " in reply and " events=238 lost=0 weak=0 list=long " in reply, "decoded again: 238 events in the long list")
    new.fpga.sample = 0


def low_rate(new, out):
    """Stage B: the generator captures at 500 kSa/s and 250 kSa/s, decoded by the emulated firmware
    at the timebase they were taken at (strips on: the record goes into the freed area)."""
    for name, scale, rate, spb in (("gen_dmx_inverted_500k_0.bin", "1.0ms", 500000, "2.00"), ("gen_dmx_inverted_250k_0.bin", "2.0ms", 250000, "1.00")):
        path = os.path.join(CAPTURES, name)
        if not os.path.exists(path):
            print(f"      (no {path})")
            continue
        new.scpi(f":HORizontal:SCALe {scale}")
        new.wait_ms(300)
        reply, rec = decode(new, open(path, "rb").read(), 1)
        head = reply.split("\n")[0]
        joined = reply.replace("\n+", "")
        print("      " + head)
        if f" rate={rate} " not in head:
            check(False, f"{name}: the emulated scope is not at {rate} Sa/s after :HORizontal:SCALe {scale} - not decoded here")
            continue
        check(" status=ok " in head and f" spb={spb} " in head and " weak=0 list=long " in head and " pol=inv " in head and
              "\nDMX n=180 brk=176us mab=12us: " + " ".join(str(k) for k in range(1, 181)) + "\n" in joined,
              f"{name} at {scale}/div in the emulated firmware: spb={spb}, a whole frame of 180 slots in order, none flagged")
        new.wait_ms(300)
        new.screenshot().save(os.path.join(out, f"lowrate_{rate}.png"))
    new.scpi(":DECode X 0")                      # strips off: the status says what is missing
    new.wait_ms(600)
    new.scpi(":DECode RUN", settle_ms=300)
    reply = new.scpi(":DECode?")
    new.wait_ms(300)
    new.screenshot().save(os.path.join(out, "lowrate_no_area.png"))
    check(" status=no-area " in reply, "the same with strips off: status=no-area\n      " + reply.split("\n")[0])
    new.fpga.sample = 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(WS, "fw", "build", "usb", "Scope.upp"))
    ap.add_argument("--ref", default=os.path.join(WS, "fw", "build", "base6", "Scope.upp"))
    ap.add_argument("--out", default=os.path.join(WS, "fw", "build", "emu6"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    new, ref = Machine(a.package, cache=False), Machine(a.ref, cache=False)
    print(f"new: build {new.image.build_id()}, reference: build {ref.image.build_id()}")
    unchanged(new, ref, a.out)
    decodes(new, a.out)
    low_rate(new, a.out)
    print(f"pictures in {a.out}")
    print("all as expected" if not problems else f"{len(problems)} PROBLEMS")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
