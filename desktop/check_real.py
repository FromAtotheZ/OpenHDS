#!/usr/bin/env python3
"""Read-only check of scopelink against the scope. It asks; it never changes a setting.

    desktop\\.venv\\Scripts\\python desktop\\check_real.py              the real scope on USB
    ... check_real.py --sim [patched|safe|stock]                    the simulator at the scope's measured pace
    ... check_real.py --seconds 3 --save DIR --log FILE --only-live

What it does: connects (the identity gate: *IDN?, :MODel?, :DECode?), prints the identity, sends
every query of the command table that reads a setting, the trigger status, the measurements, the
header, both screen channels and the decode report, reads each reply with the parser or validator
that the app will use, then runs the live loop (header + CH1 + CH2) for --seconds and prints the
updates per second. Left out: :SNAP? (5.5 s), :MEMory? (needs a stopped scope), the :DMM
queries unless the scope is in DMM mode, and what the link refuses for this model (the generator's
queries on a model without one).

--save DIR writes the replies in the layout of desktop/tests/data/real_2026-12-01 (head.json,
ch1.bin, ch2.bin, decode_report.txt, queries.txt), ready to become test data.

Exit code: 0 fine, 1 no answer / link lost, 2 not this scope, 3 a reply in a form the code does not expect.
Close every other program that holds the scope first (WinUSB serves one at a time).
"""
import argparse
import pathlib
import sys
import time

import scopelink
from scopelink import parsers
from scopelink.errors import BadArgument, LinkClosed, LinkLost, NotOnThisModel, PreconditionFailed, ScopeLinkError
from scopelink.table import TABLE, Reply

HEAD, CH1, CH2 = ":DATa:WAVe:SCReen:HEAD", ":DATa:WAVe:SCReen:CH1", ":DATa:WAVe:SCReen:CH2"
OWN_SECTION = (HEAD, CH1, CH2, ":DECode")                    # asked and shown apart from the list
SKIPPED = {":SNAP": "takes 5.5 s", ":MEMory": "needs a stopped scope"}
STATUS_WORDS = ("AUTo", "TRIG", "STOP", "SCAN", "READy")
# replies that are free text or a word the setter does not offer on purpose: shown, not counted as unexpected
FREE_TEXT = (":HORizontal:COUNter", ":DMM:CONFigure", ":DMM:CONFigure:VOLTage", ":DMM:CONFigure:CURRent", ":DMM:REL",
             ":DMM:AUTo", ":DMM:RANGe")
# :FUNCtion:DTYCycle? `500.000`: what the real scope said on 2026-12-01 with the generator untouched. The
# query prints the stored value / 10 and the setter stores percent x 10 (code, scpi.md 3.7); the factory
# default stores 5000 (dmm_and_generator.md 2.9). So it is the default nobody has set yet, outside the 0..100
# the setter takes. What the output does with it is not settled, and none of this was tried on the scope.
OTHER_WORDS = {":FUNCtion:LOAD": ("DEF",), ":CH1:PROBe:UNIT": ("A",), ":CH2:PROBe:UNIT": ("A",),
               ":FUNCtion:DTYCycle": ("500.000",)}


def engineering(value, unit):
    """1e-3, "s" -> "1 ms"."""
    for factor, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n")):
        if abs(value) >= factor:
            return f"{value / factor:g} {prefix}{unit}"
    return f"{value:g} {unit}"


def reading(path, entry, reply):
    """What the app makes of a line reply. Returns (text, expected?)."""
    try:
        if path.startswith(":MEASurement:CH") or path == ":DMM:MEAS":
            m = parsers.parse_measurement(reply)
            return f"{m.limit or ''}{m.value:g}", True
        if path == ":TRIGger:STATus":
            return "status", reply in STATUS_WORDS
        if entry.can_set and entry.arg is not None:
            if reply in OTHER_WORDS.get(path, ()):
                return "a state this app does not set", True
            try:
                return f"setter form {entry.arg(reply)}", True       # the validator only: nothing is built or sent
            except BadArgument:
                return ("text", True) if path in FREE_TEXT else ("the setter does not know this form", False)
        return "text", True
    except parsers.ParseError as e:
        return str(e), False


class Check:
    def __init__(self, link, out, save):
        self.link, self.out, self.save = link, out, save
        self.sent = 0
        self.unexpected = {}                                         # path -> what was odd
        self.lines = {}                                              # path -> line reply (for --save)
        self.times = []

    def say(self, text=""):
        print(text, file=self.out, flush=True)

    def ask(self, path):
        """One query; returns (reply, milliseconds). This is the only thing the script does with the link."""
        self.sent += 1
        t0 = time.perf_counter()
        reply = self.link.query(path).result(TABLE[path].timeout + 30)
        return reply, (time.perf_counter() - t0) * 1000

    def odd(self, path, what):
        self.unexpected[path] = what

    # ---- the list of line queries ----

    def settings(self):
        self.say(f"{'query':34s}{'ms':>7s}  {'reply':30s} read as")
        mode = None
        for path, entry in TABLE.items():
            if not entry.can_query or path in OWN_SECTION:
                continue
            if path in SKIPPED:
                self.say(f"{path:34s}{'-':>7s}  skipped: {SKIPPED[path]}")
                continue
            if any(fact == "mode" and wanted != mode for kinds, fact, wanted in entry.requires):
                self.say(f"{path:34s}{'-':>7s}  skipped: the scope is in mode {mode}")
                continue
            try:
                reply, ms = self.ask(path)
            except (PreconditionFailed, NotOnThisModel) as e:          # not now, or not on this model at all
                self.say(f"{path:34s}{'-':>7s}  skipped: {e}")
                continue
            except (LinkLost, LinkClosed):
                raise
            except ScopeLinkError as e:                              # a timeout: the link has probed and is still up
                self.say(f"{path:34s}{'-':>7s}  {type(e).__name__}: {e}")
                self.odd(path, f"{type(e).__name__}")
                continue
            self.times.append(ms)
            self.lines[path] = reply
            if path == ":MODe":
                mode = reply
            text, expected = reading(path, entry, reply)
            if not expected:
                self.odd(path, f"{reply!r}: {text}")
                text = "UNEXPECTED: " + text
            self.say(f"{path:34s}{ms:7.1f}  {reply:30s} {text}")
        if self.times:
            self.say(f"{len(self.times)} line queries: {sum(self.times) / len(self.times):.1f} ms on average, "
                     f"{min(self.times):.1f} .. {max(self.times):.1f} ms")

    # ---- header, screen data, decode report ----

    def header(self, raw):
        try:
            return parsers.parse_head(raw)
        except parsers.ParseError as e:
            self.odd(HEAD, str(e))
            return None

    def screen(self):
        raw, ms = self.ask(HEAD)
        head = self.header(raw)
        if head is None:
            self.say(f"header: {len(raw)} bytes in {ms:.1f} ms; UNEXPECTED: {self.unexpected[HEAD]}")
            self.say(f"        {raw[:700].decode('ascii', 'replace')}")
        else:
            self.say(f"header: {len(raw)} bytes; {engineering(head.timebase, 's')}/div, {head.sample_rate:g} Sa/s, "
                     f"{head.depth} points, {head.run_status}, horizontal offset {head.hoffset / 25:+.2f} div "
                     f"({ms:.1f} ms)")
            for c in head.channels:
                self.say(f"        {c.name} {'ON' if c.display else 'OFF'} {c.coupling} {c.probe} "
                         f"{engineering(c.scale, 'V')}/div, zero {c.offset / 25:+.2f} div, {c.frequency:g} Hz")
            t = head.trigger
            self.say(f"        trigger {t.channel} {t.edge} {t.coupling} {t.sweep}, level {t.level_text!r}"
                     + ("" if t.level is not None else "  UNEXPECTED: level text not read"))
            if t.level is None:
                self.odd(HEAD + " Level", repr(t.level_text))
        frames = {}
        for channel, path in ((1, CH1), (2, CH2)):
            data, ms = self.ask(path)
            frames[channel] = data
            if head is None:
                self.say(f"CH{channel}: {len(data)} bytes in {ms:.1f} ms (no header to scale it with)")
                continue
            try:
                w = parsers.parse_waveform(data, head, channel)
            except parsers.ParseError as e:
                self.odd(path, str(e))
                self.say(f"CH{channel}: {len(data)} bytes; UNEXPECTED: {e}")
                continue
            lo, hi = (w.v_min, w.v_max) if w.envelope else (w.v, w.v)
            kind = "300 (max, min) pairs" if w.envelope else "300 samples"
            if w.envelope and not bool((w.v_max >= w.v_min).all()):
                self.odd(path, "600 bytes that are not (max, min) pairs")
                kind = "UNEXPECTED: 600 bytes that are not (max, min) pairs"
            self.say(f"CH{channel}: {len(data)} bytes, {kind}, {float(lo.min()):.2f} .. {float(hi.max()):.2f} V "
                     f"({ms:.1f} ms)")
        return raw, frames

    def decode(self):
        ident = self.link.identity
        if not (ident.patch or ident.safe):
            self.say(f"decode report: not asked ({ident.firmware.value} firmware)")
            return None
        text, ms = self.ask(":DECode")
        try:
            r = parsers.parse_decode_report(text)
        except parsers.ParseError as e:
            self.odd(":DECode", str(e))
            self.say(f"decode report: UNEXPECTED: {e}")
            return text
        if r.safe_mode:
            self.say(f"decode report: safe mode, build={r.build}, ended by {'`# end`' if r.ended else 'silence'} "
                     f"({ms:.0f} ms)")
        else:
            self.say(f"decode report: proto={r.proto} status={r.status} build={r.build} up={r.up_ms} ms, "
                     f"theme {r.theme}, {len(r.lines)} packet lines, ended by {'`# end`' if r.ended else 'silence'} "
                     f"({ms:.0f} ms)")
        return text

    # ---- the live loop ----

    def live(self, seconds):
        took = {HEAD: [], CH1: [], CH2: []}
        updates = 0
        start = time.perf_counter()
        while time.perf_counter() - start < seconds:
            head = None
            for path in (HEAD, CH1, CH2):
                reply, ms = self.ask(path)
                took[path].append(ms)
                if path == HEAD:
                    head = self.header(reply)
                elif head is not None:
                    parsers.parse_waveform(reply, head, 1 if path == CH1 else 2)
            updates += 1
        elapsed = time.perf_counter() - start
        mean = {path: sum(v) / len(v) for path, v in took.items()}
        self.say(f"live loop {elapsed:.1f} s: {updates} updates = {updates / elapsed:.1f} per second "
                 f"(header {mean[HEAD]:.1f} ms, CH1 {mean[CH1]:.1f} ms, CH2 {mean[CH2]:.1f} ms on average)")

    # ---- --save ----

    def store(self, head_raw, frames, report):
        folder = pathlib.Path(self.save)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "head.json").write_bytes(head_raw)
        for channel, data in frames.items():
            (folder / f"ch{channel}.bin").write_bytes(data)
        if report is not None:
            (folder / "decode_report.txt").write_bytes((report + "\n").encode("ascii", "replace"))
        text = "".join(f"{path}?\t{reply}\n\n" for path, reply in self.lines.items())
        (folder / "queries.txt").write_bytes(text.encode("ascii", "replace"))
        self.say(f"saved to {folder}")


def main(argv=None, scope=None, out=None, **link_options):
    """scope: a SimScope to talk to instead of USB (tests); link_options: passed to the Link."""
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description="Read-only check of scopelink against the scope.")
    parser.add_argument("--sim", nargs="?", const="patched", choices=("patched", "safe", "stock"),
                        help="use the simulator at the scope's measured pace instead of USB")
    parser.add_argument("--seconds", type=float, default=3.0, help="length of the live loop (default 3)")
    parser.add_argument("--save", metavar="DIR", help="write the replies there as test data")
    parser.add_argument("--log", metavar="FILE", help="command log (default desktop/logs/scopelink-<date>.log)")
    parser.add_argument("--only-live", action="store_true", help="skip the list of line queries")
    args = parser.parse_args(argv)
    if args.log:
        link_options["log_path"] = args.log
    if scope is None and args.sim:
        scope = scopelink.SimScope(firmware=args.sim, realistic=True)
    print("scopelink check: queries only, nothing is set" + (" (simulator)" if scope is not None else ""),
          file=out, flush=True)
    try:
        link = scopelink.connect_sim(scope, **link_options) if scope is not None else scopelink.connect_usb(**link_options)
    except ScopeLinkError as e:
        print(f"no scope: {e}", file=out)
        return 1
    check = Check(link, out, args.save)
    try:
        try:
            ident = link.ready.result(30)
        except ScopeLinkError as e:
            check.say(f"no answer: {e}")
            return 1
        check.say(f"{ident.idn} | model {ident.model or '-'}{f' ({ident.display_name})' if ident.spec else ''} | "
                  f"{ident.firmware.value} firmware, build {ident.build}, patch commands {'on' if ident.patch else 'off'}")
        if ident.foreign:
            check.say("not a known model of the HDS200 / HDS300 family: nothing more is sent to it")
            return 2
        if not args.only_live:
            check.settings()
        head_raw, frames = check.screen()
        report = check.decode()
        if args.seconds > 0:
            check.live(args.seconds)
        if args.save:
            check.store(head_raw, frames, report)
        if check.unexpected:
            check.say(f"unexpected replies: {len(check.unexpected)}")
            for path, what in check.unexpected.items():
                check.say(f"  {path}: {what}")
        else:
            check.say("unexpected replies: none")
        return 3 if check.unexpected else 0
    except (LinkLost, LinkClosed) as e:
        check.say(f"the link is lost: {e}")
        return 1
    except KeyboardInterrupt:
        check.say("interrupted")
        return 1
    finally:
        link.close()
        check.say(f"closed; {check.sent} queries sent, no setter")


if __name__ == "__main__":
    sys.exit(main())
