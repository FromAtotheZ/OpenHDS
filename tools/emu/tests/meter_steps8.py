"""The multimeter screen of two builds over one scripted sequence of 45 steps (keys, the list, a log, the
themes, a confirmation, the three modes, USB gone and back, the stock screen switched on and off): the
picture on the display after every step must be the same pixel for pixel, and so must the palette, the
mode, the number of main-loop passes, the number of FPGA bus writes and the stock stack used. PC only.

    python tools/emu/tests/meter_steps8.py [--new Scope.upp] [--ref Scope.upp]

The sequence is the multimeter agent's (its compare.py of the "faster multimeter screen" work, which
compared the build before and after that change picture by picture). Here: the integrated build
fw/build/step8/Scope.upp against the feature branch's own build of the same sources,
experiments/quick/ws/fw/build/meterfast/Scope.upp. Exit code 0 = no difference.
"""
import argparse
import os
import sys

sys.dont_write_bytecode = True
ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import emu_support as S                            # noqa: E402
from tools.emu import Machine                      # noqa: E402

NEW = os.path.join(ROOT, "fw", "build", "step8", "Scope.upp")
REF = os.path.join(ROOT, "experiments", "quick", "ws", "fw", "build", "meterfast", "Scope.upp")

STEPS = [("enter", lambda m: m.key(5), 1500),
         ("wait_3s", None, 3000),
         ("F4_ohm", lambda m: m.key(4), 900),
         ("F4_cont", lambda m: m.key(4), 900),
         ("F1_volt", lambda m: m.key(1), 1200),
         ("F1_ac", lambda m: m.key(1), 1200),
         ("F1_dc", lambda m: m.key(1), 1200),
         ("F3_mV", lambda m: m.key(3), 1200),
         ("F3_V", lambda m: m.key(3), 1200),
         ("range_key", lambda m: m.key(15), 900),
         ("auto_key", lambda m: m.key(16), 900),
         ("rel_on", lambda m: m.key(17), 900),
         ("rel_off", lambda m: m.key(17), 900),
         ("hold_on", lambda m: m.key(18), 900),
         ("hold_2s", None, 2100),
         ("hold_off", lambda m: m.key(18), 900),
         ("list_open", lambda m: m.inject_key(12), 300),
         ("list_down", lambda m: m.inject_key(12), 300),
         ("log_on", lambda m: m.inject_key(14), 600),
         ("list_closed", lambda m: m.inject_key(8), 300),
         ("recording_2s", None, 2100),
         ("list_by_panel_key", lambda m: m.key(12), 300),
         ("list_times_out", None, 11000),
         ("F4_after_menu_time", lambda m: m.key(4), 900),
         ("F1_after_it", lambda m: m.key(1), 1200),
         ("quiet_12s", None, 12000),
         ("log_off_save_key", lambda m: m.key(10), 600),
         ("theme_2", lambda m: m.scpi(":DECode THEme 2"), 300),
         ("theme_0", lambda m: m.scpi(":DECode THEme 0"), 300),
         ("F2_confirmation", lambda m: m.key(2), 600),
         ("confirmation_waits", None, 1500),
         ("cancelled", lambda m: m.key(8), 600),
         ("after_cancel_4s", None, 4000),
         ("system_menu", lambda m: m.key(9), 600),
         ("back", lambda m: m.key(8), 600),
         ("back_2", lambda m: m.key(8), 600),
         ("mode_key_generator", lambda m: m.key(5), 900),
         ("mode_key_scope", lambda m: m.key(5), 900),
         ("mode_key_meter_again", lambda m: m.key(5), 900),
         ("quiet_5s", None, 5000),
         ("usb_gone", lambda m: setattr(m, "usb_connected", False), 2500),
         ("usb_back", lambda m: setattr(m, "usb_connected", True), 2500),
         ("screen_stock", lambda m: m.wr(0x20001E4F, b"\x01"), 600),
         ("screen_new", lambda m: m.wr(0x20001E4F, b"\x00"), 600),
         ("end_3s", None, 3000)]


def run(package):
    m = Machine(S.image(package), log=open(os.devnull, "w"))
    m.wait_ms(300)
    out = []
    m.paint_stack()
    w0 = m.fpga.writes
    for name, act, wait in STEPS:
        if act:
            act(m)
        m.wait_ms(wait)
        out.append((name, m.screenshot(), m.rd8(0x20001C60), m.passes, m.fpga.writes - w0))
    return out, m.stack_used(), m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--new", default=NEW)
    ap.add_argument("--ref", default=REF)
    args = ap.parse_args()
    ref, stack_ref, mc = run(args.ref)
    new, stack_new, ma = run(args.new)
    bad = 0
    modes = set()
    for (name, a, mode_a, pa, wa), (_, b, mode_b, pb, wb) in zip(ref, new):
        d = sum(1 for x, y in zip(a.indices, b.indices) if x != y)
        pal = a.palette565 == b.palette565
        wrong = d != 0 or not pal or mode_a != mode_b or pa != pb or wa != wb
        bad += wrong
        modes.add(mode_b)
        print(f"{name:22} mode {mode_b}  pixels that differ {d:6}  palette {'same' if pal else 'DIFFERENT'}  passes {pa} / {pb}  "
              f"bus writes {wa} / {wb}{'   <-- DIFFERENCE' if wrong else ''}")
    builds = [m.scpi(":DECode?").split("build=")[-1].strip()[:8] for m in (mc, ma)]
    print(f"steps with a difference: {bad} of {len(STEPS)} (modes seen: {sorted(modes)}); pictures sent: {ref[-1][4] // 19200} / "
          f"{new[-1][4] // 19200}; stock stack used: {stack_ref} / {stack_new} bytes of 1024; builds {builds[0]} / {builds[1]}")
    return 1 if bad or stack_ref != stack_new else 0


if __name__ == "__main__":
    sys.exit(main())
