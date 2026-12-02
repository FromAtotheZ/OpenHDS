#!/usr/bin/env python3
"""End-to-end test of the on-scope decoder without touching the scope.

  device_decode_test.py [--depth 8K] [--scale 500us] [--level 2.8V] [--timeout 120]
                        [--png analysis/screen_decode.png]

1. Sets up CH1 (1 V/div, offset -1 div), trigger CH1 rising at --level, the timebase and memory
   depth, and leaves the scope running.
2. Remote keys (`:PRACTISE:KEYSET`): 10 Save, 4 Decode, 1 Run. Run while the scope is running
   starts the packet hunt (fw/decode_ui.c): arm Single, decode each capture, re-arm until one
   holds a BREAK followed by bytes.
3. Polls the decoder state S over SWD (non-halting) until the hunt ends, prints the events and
   takes a screenshot of the composed screen (tools/screen_grab.py).
S layout is pinned by _Static_asserts in fw/decode_ui.c.
"""
import argparse
import os
import re
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(__file__))
from scope_usb import Scope  # noqa: E402

JLINK = r"C:\Program Files\SEGGER\JLink_V794i\JLink.exe"
S_ADDR, S_LEN = 0x2000FDE8, 520
DEC, MAX_EV = 144, 232                            # dec_t offset in S, DEC_MAX_EVENTS
MAGIC = 0xDEC0DE09
STATUS = {0: "none", 1: "OK", 2: "hunting", 3: "no signal levels", 4: "no baud rate", 5: "no packet in this capture"}


def jlink(cmds):
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("\n".join(["connect"] + cmds + ["exit"]) + "\n")
    out = subprocess.run([JLINK, "-NoGui", "1", "-device", "CORTEX-M4", "-if", "SWD", "-speed", "4000",
                          "-CommandFile", f.name], capture_output=True, text=True, errors="replace").stdout
    os.unlink(f.name)
    return out


def read_s():
    out = jlink([f"mem8 {S_ADDR:08X}, {S_LEN:X}"])
    data = bytearray()
    for m in re.finditer(r"^([0-9A-F]{8}) = ((?:[0-9A-F]{2} )+)", out, re.M):
        if S_ADDR <= int(m.group(1), 16) < S_ADDR + S_LEN:
            data += bytes.fromhex(m.group(2))
    magic, colour, ch, page, status, spb, thr, hunt, _, tries = struct.unpack_from("<IBBBBHhBBH", data, 0)
    nev, lost = data[DEC + 22], data[DEC + 23]
    val = data[DEC + 24:DEC + 24 + MAX_EV]
    typ = data[DEC + 24 + MAX_EV:DEC + 24 + MAX_EV + MAX_EV // 4]
    evs = [((typ[i >> 2] >> ((i & 3) * 2)) & 3, val[i]) for i in range(min(nev, MAX_EV))]
    sums = struct.unpack_from("<3I", data, DEC + 320)          # sizeof(dec_t) = 320
    return dict(magic=magic, status=status, spb=spb, thr=thr, hunt=hunt, tries=tries, nev=nev, lost=lost,
                evs=evs, ch=ch, sums=sums)


def sample_hash(samples):
    h = 0
    for b in samples:
        h = (h * 31 + b) & 0xFFFFFFFF
    return h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--depth", default="8K")
    ap.add_argument("--scale", default="500us")
    ap.add_argument("--level", default="2.8V")
    ap.add_argument("--hoffset", default="0", help="post-trigger delay in divisions (window later)")
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--png", default=os.path.join("analysis", "screen_decode.png"))
    ap.add_argument("--bin", help="also grab the raw memory here and compare with a host decode")
    args = ap.parse_args()
    s = Scope()

    def send(c, w=0.4):
        s.send(c)
        time.sleep(w)
    send(":TRIGger:SWEep AUTo")
    send(":RUNNing RUN", 0.8)
    send(f":ACQuire:DEPMem {args.depth}")              # only accepted while running
    for c in (f":HORizontal:SCALe {args.scale}", f":HORizontal:OFFSet {args.hoffset}", ":CH1:SCALe 1V",
              ":CH1:OFFSet -1", ":ACQuire:MODe SAMPle", ":TRIGger:SINGle:EDGe:SOURce CH1",
              ":TRIGger:SINGle:EDGe RISe", f":TRIGger:SINGle:EDGe:LEVel {args.level}"):
        send(c)
    print("depth", s.query(":ACQuire:DEPMem?").strip().decode(), "timebase",
          s.query(":HORizontal:SCALe?").strip().decode())

    for key in (10, 4, 1):                             # Save, Decode, Run (hunt: scope is running)
        send(f":PRACTISE:KEYSET {key}", 0.8)
    t0 = time.monotonic()
    st = read_s()
    while st["hunt"] and time.monotonic() - t0 < args.timeout:
        time.sleep(1.0)
        st = read_s()
        print(f"  {time.monotonic() - t0:5.1f} s: hunt {st['hunt']}, try {st['tries']}, "
              f"status {STATUS.get(st['status'], st['status'])}", flush=True)
    if st["magic"] != MAGIC:
        sys.exit(f"S magic {st['magic']:#x}: decoder never initialised - menu keys not taken?")
    if st["hunt"]:
        send(":PRACTISE:KEYSET 1")                     # Stop the hunt
        sys.exit(f"no packet after {st['tries']} tries / {args.timeout:.0f} s")
    print(f"hunt done after {st['tries']} tries, {time.monotonic() - t0:.1f} s: status "
          f"{STATUS.get(st['status'], st['status'])}, {st['spb'] / 256:.3f} samples/bit, threshold {st['thr']}, "
          f"{st['nev']} events ({st['lost']} lost)")
    scope_ev = " ".join("BRK(%d)" % v if t == 2 else "MAB(%d)" % v if t == 3 else "%02X%s" % (v, "!" if t == 1 else "")
                        for t, v in st["evs"])
    print(scope_ev)
    tools = os.path.dirname(__file__)
    subprocess.run([sys.executable, os.path.join(tools, "screen_grab.py"), args.png])
    if args.bin:                                     # the scope's exact samples, decoded on the host
        n = 8000 if args.depth.upper() == "8K" else 4000
        wide = args.bin + ".wide"
        # the FPGA read base after a halted SWD readout differs from the firmware's (by ~1000
        # samples), so read a wide window and find the scope's n samples by their hash
        subprocess.run([sys.executable, os.path.join(tools, "mem_grab.py"), wide, "--ch", str(st["ch"] + 1),
                        "--start", "-3000", "--n", str(n + 6000)], capture_output=True)
        raw = open(wide, "rb").read()
        hits = [k for k in range(len(raw) - n + 1) if sample_hash(raw[k:k + n]) == st["sums"][2]]
        os.unlink(wide)
        if not hits:
            print("scope samples not found in the SWD read (hashes", " ".join(f"{x:08x}" for x in st["sums"]), ")")
            return
        open(args.bin, "wb").write(raw[hits[0]:hits[0] + n])
        print(f"scope window = SWD window start {hits[0] - 3000}; passes agree: {len(set(st['sums'])) == 1}")
        host = subprocess.run([os.path.join(tools, "..", "fw", "test", "dump_events.exe"), args.bin],
                              capture_output=True, text=True).stdout.splitlines()
        host_ev = host[-1].strip() if host else ""
        print("host decode of the scope's samples:", "IDENTICAL" if host_ev == scope_ev else "DIFFERENT")
        if host_ev != scope_ev:
            print("  host:", host_ev)


if __name__ == "__main__":
    main()
