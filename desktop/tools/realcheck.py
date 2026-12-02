#!/usr/bin/env python3
"""A check of the app's own link side against the scope, without a window.

    desktop\\.venv\\Scripts\\python desktop\\tools\\realcheck.py OUTDIR              phase 1 only
    desktop\\.venv\\Scripts\\python desktop\\tools\\realcheck.py OUTDIR --loop 10    phase 1, then the capture loop
    desktop\\.venv\\Scripts\\python desktop\\tools\\realcheck.py OUTDIR --meter-read  the multimeter only, read-only
    ... realcheck.py OUTDIR --sim [--loop N | --meter-read]                      the same on the simulated scope

It uses the classes the app itself runs on (ScopeClient, ScopeState, LivePoller, CaptureLoop) on
the USB link, so what passes here is what the window does.

Phase 1 (always; it only asks, no setting is touched):
  connect; print the identity and the `:DECode?` report; ask for every setting the app can read and
  save them; run the live view for --seconds (5) and count its updates; take one `:SNAP?` picture.
  Written to OUTDIR: report.txt, settings_before.txt, live.png (the last live trace), snap.png.

Phase 2 (only with --loop N; this is the part that changes settings for a while):
  run the capture loop for at most N captures or 20 s and stop it. The loop sets `:MEMory BOTH` and
  `:TRIGger:SWEep SINGle` while it runs and puts the memory source, the sweep mode and the run state
  back when it stops. Then every setting is asked for again and compared with what phase 1 saved;
  each difference is printed. Also written: settings_after.txt, capture.png (the last capture).

The multimeter (only with --meter-read, in place of the two phases; it only asks):
  connect, print the identity, ask the scope which mode it is in. If it is in multimeter mode
  already, the Multimeter page's own reader (scopeapp.meter.Meter) runs for --seconds (5): it asks
  for the reading, the function, the range, REL and HOLD, and the report says what it made of the
  answers; every answer is also written to OUTDIR/meter_replies.txt as it came. If the scope is in
  any other mode, that is said and nothing more is asked: this check never changes the mode (press
  Mode on the scope until it shows the multimeter, then run it again). No setting is sent either way.
  With a patch of build 28899978 or later the reader asks the one combined question instead
  (`:DECode? M`), as the page does; the report then says so, counts the replies and the new readings
  among them (a reply with the `seq` of the one before is the same reading again) per second, and
  ends with the last line as it came.

The scope is left as it was found: running if it ran, with the settings it had. Should the link be
lost while the loop holds something changed, the report says what was left on the scope.

Exit code: 0 pass. 1 no scope, no answer, or the link was lost. 2 the loop ran into a problem or a
setting differs afterwards (--meter-read: an answer was not understood, or no reading came). 3 the
loop took no capture in its 20 s (nothing triggered): the putting back was still checked, the
capturing was not (--meter-read: the scope is not in multimeter mode, so nothing was read).

Close every other program that holds the scope first (only one can). With SCOPEAPP_FORBID_REAL set
the real scope is refused; --sim always works.
"""
import argparse
import datetime
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")       # no window is ever shown
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP = os.path.dirname(HERE)
if DESKTOP not in sys.path:
    sys.path.insert(0, DESKTOP)

from scopelink import parsers  # noqa: E402
from scopelink.errors import PreconditionFailed, ScopeLinkError  # noqa: E402
from scopelink.table import TABLE, Reply  # noqa: E402

LOOP_SECONDS = 20.0
STATUS = ":TRIGger:STATus"
# what the :DECode? report says that is a setting (the rest of it counts events and time)
REPORT_SETTINGS = ("proto", "src", "pol", "warn", "theme", "hunt", "build")
NOT_READ = "(not readable now)"


# ---- which settings, and how two readings of them are compared ----

def setting_paths():
    """Every path of the command table that is a setting the app can read back: it can be set and
    asked, and the answer is one line. (:MEMory answers with samples and :DECode with its report;
    those two are read through the report.)"""
    return [path for path, entry in TABLE.items() if entry.can_set and entry.can_query and entry.reply is Reply.LINE]


def normalise(name, text):
    """A reading in the form two readings are compared in. Two answers are not settings but
    readings that move by themselves: the run state says AUTo, TRIG or READy by the moment (kept as
    running / stopped), and the counter, when on, answers with the frequency it counts (kept as on)."""
    if text is None or text == NOT_READ:
        return NOT_READ
    text = text.strip()
    if name in (STATUS, ":RUNNing"):
        return "stopped" if text == "STOP" else "running"
    if name == ":HORizontal:COUNter":
        return "OFF" if text == "OFF" else "ON"
    return text


def differences(before, after):
    """[(name, before, after)] for every setting whose two readings differ, in the order of `before`."""
    out = []
    for name in list(before) + [n for n in after if n not in before]:
        a, b = normalise(name, before.get(name)), normalise(name, after.get(name))
        if a != b:
            out.append((name, before.get(name, NOT_READ), after.get(name, NOT_READ)))
    return out


def report_settings(text):
    """The settings in a :DECode? report as {`:DECode <field>`: value}."""
    try:
        fields = parsers.parse_decode_report(text).fields
    except ScopeLinkError:
        return {}
    return {f":DECode {name}": str(fields[name]) for name in REPORT_SETTINGS if name in fields}


# ---- pictures ----

def trace_png(path, traces, title):
    """A plain picture of one or two traces of counts (-128..127, 25 per division): no window needed."""
    from PySide6 import QtCore, QtGui
    w, h = 900, 420
    image = QtGui.QImage(w, h, QtGui.QImage.Format_RGB888)
    image.fill(QtGui.QColor("#020406"))
    p = QtGui.QPainter(image)
    p.setPen(QtGui.QColor("#222d38"))
    for k in range(13):
        p.drawLine(int(k * (w - 1) / 12), 20, int(k * (w - 1) / 12), h - 1)
    for k in range(9):
        y = 20 + int(k * (h - 21) / 8)
        p.drawLine(0, y, w - 1, y)
    for counts, colour in traces:
        if counts is None or len(counts) == 0:
            continue
        n = len(counts)
        p.setPen(QtGui.QColor(colour))
        last = None
        for x in range(w):
            part = counts[x * n // w:max(x * n // w + 1, (x + 1) * n // w)]
            lo, hi = int(min(part)), int(max(part))
            y_hi = 20 + (100 - hi) * (h - 21) / 200
            y_lo = 20 + (100 - lo) * (h - 21) / 200
            if last is not None:
                y_hi, y_lo = min(y_hi, last), max(y_lo, last)
            p.drawLine(QtCore.QPointF(x, y_hi), QtCore.QPointF(x, y_lo))
            last = 20 + (100 - int(part[-1])) * (h - 21) / 200
    p.setPen(QtGui.QColor("#e8edf2"))
    p.drawText(6, 14, title)
    p.end()
    return image.save(path, "PNG")


# ---- the check ----

class Check:
    def __init__(self, client, app, out, folder):
        self.client, self.app, self.out, self.folder = client, app, out, folder
        self.lines = []
        self.problems = []

    def say(self, text=""):
        self.lines.append(text)
        try:
            print(text, file=self.out, flush=True)
        except UnicodeEncodeError:             # a console that cannot show a character (the ohm sign on cp1252)
            encoding = getattr(self.out, "encoding", None) or "ascii"
            print(text.encode(encoding, "replace").decode(encoding), file=self.out, flush=True)

    def wait(self, condition, seconds):
        """Turn the event loop until condition() holds; False when `seconds` pass first."""
        end = time.perf_counter() + seconds
        while not condition():
            if time.perf_counter() > end:
                return False
            self.app.processEvents()
            time.sleep(0.002)
        return True

    def ask(self, path, seconds=None):
        """One question through the client; returns (value, error)."""
        got = []
        self.client.query(path, lambda value, error, took: got.append((value, error)))
        if not self.wait(lambda: got, (seconds or TABLE[path].timeout) + 20):
            return None, TimeoutError(f"no answer to {path}?")
        return got[0]

    # phase 1

    def connect(self):
        self.client.open()
        self.wait(lambda: self.client.state in ("connected", "lost", "foreign"), 30)
        if self.client.state != "connected":
            self.say(f"no scope: {self.client.state}: {self.client.reason}")
            return False
        ident = self.client.identity
        self.say(f"identity: {ident.idn} | model {ident.model or '-'} | {ident.firmware.value} firmware, build {ident.build}, "
                 f"patch commands {'on' if ident.patch else 'off'}")
        return True

    def read_settings(self):
        """Every setting the app can read, as {name: the scope's own text}."""
        out = {}
        for path in setting_paths():
            value, error = self.ask(path)
            if isinstance(error, PreconditionFailed):               # a :DMM setting outside DMM mode: nothing was sent
                out[path] = NOT_READ
            elif error is not None:
                out[path] = NOT_READ
                self.problems.append(f"{path}?: {error}")
            else:
                out[path] = value.strip()
        value, error = self.ask(STATUS)
        out[STATUS] = value.strip() if error is None else NOT_READ
        ident = self.client.identity
        if ident.patch or ident.safe:
            value, error = self.ask(":DECode")
            if error is None:
                out.update(report_settings(value))
                self.last_report = value
        return out

    def save_settings(self, name, settings):
        with open(os.path.join(self.folder, name), "w", encoding="utf-8") as f:
            for path, value in settings.items():
                f.write(f"{path}\t{value}\n")

    def live(self, seconds):
        from scopeapp.live import LivePoller
        from scopeapp.scopestate import ScopeState
        state = ScopeState(self.client)
        poller = LivePoller(self.client)
        frames, problems = [], []
        poller.frame.connect(frames.append)
        poller.frame.connect(lambda frame: state.update_head(frame.head))
        poller.problem.connect(problems.append)
        started = time.perf_counter()
        poller.start()
        self.wait(lambda: False, seconds)
        poller.stop()
        elapsed = time.perf_counter() - started
        self.wait(lambda: self.client.outstanding == 0, 10)
        self.say(f"live view: {len(frames)} updates in {elapsed:.1f} s = {len(frames) / elapsed:.1f} per second"
                 + (f"; {len(problems)} problems: {problems[0]}" if problems else ""))
        if frames:
            head = frames[-1].head
            self.say(f"           {state.text(':HORizontal:SCALe')}/div, {head.sample_rate:g} Sa/s, depth {head.depth}, "
                     f"{head.run_status}; CH1 {state.text(':CH1:SCALe')}/div {'on' if state.channel_on(1) else 'off'}, "
                     f"CH2 {state.text(':CH2:SCALe')}/div {'on' if state.channel_on(2) else 'off'}; trigger "
                     f"{state.text(':TRIGger:SOURce')} {state.text(':TRIGger:EDGe')} {state.text(':TRIGger:EDGe:LEVel')}")
            frame = frames[-1]
            ok = trace_png(os.path.join(self.folder, "live.png"),
                           [(w.raw if w is not None else None, colour) for w, colour in ((frame.ch1, "#F8E400"), (frame.ch2, "#68C4F0"))],
                           f"live trace, {datetime.datetime.now():%H:%M:%S}")
            self.say(f"           live.png {'written' if ok else 'NOT written'}")
        else:
            self.problems.append("the live view gave no update")
        return len(frames)

    def snap(self):
        from scopeapp import screenshot
        started = time.perf_counter()
        value, error = self.ask(":SNAP")
        if error is not None:
            self.say(f"screen picture: not taken ({error})")
            ident = self.client.identity
            if ident.patch or ident.safe:
                self.problems.append(f":SNAP?: {error}")
            return False
        ok = screenshot.to_image(value).save(os.path.join(self.folder, "snap.png"), "PNG")
        self.say(f"screen picture: {len(value)} bytes in {time.perf_counter() - started:.1f} s; snap.png "
                 f"{'written' if ok else 'NOT written'}")
        return True

    # the multimeter, read-only

    def meter_read(self, seconds):
        """Which mode is the scope in; and, only if that is the multimeter, what the Multimeter page
        would read in `seconds`. Returns True when the multimeter was read, False when the scope is
        in another mode (nothing was asked of the multimeter then), None when the mode did not come."""
        from scopeapp import instmode, meterread as mr
        from scopeapp.instmode import ModeWatch
        from scopeapp.meter import Meter
        value, error = self.ask(instmode.PATH)
        if error is not None:
            self.say(f"mode: not read ({error})")
            self.problems.append(f"{instmode.PATH}?: {error}")
            return None
        mode = value.strip()
        self.say(f"mode: {mode} ({instmode.name(mode)})")
        if mode != instmode.DMM:
            self.say("multimeter: not read. The scope is not in multimeter mode, and this check does not change the mode: "
                     "press Mode on the scope until it shows the multimeter, then run it again.")
            return False
        replies = []

        def keep(kind, path, reply, error, took):
            line = path == mr.COMBINED                                  # (here only the reader asks :DECode, with its M)
            if path.startswith(":DMM") or line:
                replies.append((datetime.datetime.now(), f"{path}? {mr.COMBINED_TEXT}" if line else f"{path}?",
                                reply if error is None else f"!! {type(error).__name__}: {error}"))
        self.client.replied.connect(keep)
        refuse = lambda title, text: False                              # noqa: E731  (nobody is asked, nothing is switched)
        watch = ModeWatch(self.client, refuse)
        meter = Meter(self.client, watch, refuse)
        said = []
        meter.said.connect(said.append)
        started = time.perf_counter()
        watch.watch(True)
        meter.set_active(True)
        self.wait(lambda: False, seconds)
        meter.set_active(False)
        watch.watch(False)
        elapsed = time.perf_counter() - started
        self.wait(lambda: self.client.outstanding == 0, 10)
        self.client.replied.disconnect(keep)
        f, stats = meter.function, meter.stats
        combined = meter.combined
        asked = f"{mr.COMBINED}? {mr.COMBINED_TEXT}" if combined else f"{mr.MEAS}?"
        lines = [reply for _, path, reply in replies if path == asked and not str(reply).startswith("!!")]
        readings = len(lines)
        with open(os.path.join(self.folder, "meter_replies.txt"), "w", encoding="utf-8") as out:
            for when, path, reply in replies:
                out.write(f"{when:%H:%M:%S}.{when.microsecond // 1000:03d}\t{path}\t{reply!a}\n")
        if combined:
            self.say(f"multimeter: read with {asked}, the combined reply of this build")
        else:
            ident = self.client.identity
            why = ("; the scope did not answer :DECode? M with its multimeter line" if said else
                   f"; build {ident.build} is from before the combined reply ({mr.COMBINED_BUILD})" if ident.patch else "")
            self.say(f"multimeter: read with {asked} and the stock state questions{why}")
        if said:
            self.problems.append(f"build {self.client.identity.build} should have the combined reply: {said[0]}")
        if f is None:
            self.say("multimeter: the function was not recognised" + (f" ({meter.problem})" if meter.problem else ""))
            self.problems.append("the multimeter's function was not recognised")
        else:
            rel = ("REL off" if meter.rel_known else "REL ?") if meter.rel is None else \
                f"REL on, reference {meter.rel.text}" if meter.rel.text else "REL on"
            hold = "HOLD ?" if meter.hold is None else "HOLD on" if meter.hold else "HOLD off"
            ranging = f", {meter.ranging}" if combined and meter.ranging else ""
            self.say(f"multimeter: {f.name}, range {mr.range_text(meter.label) if meter.label_known else '?'}{ranging}, "
                     f"{rel}, {hold}")
        if combined:
            seqs = []
            for reply in lines:
                try:
                    seqs.append(parsers.parse_dmm_line(reply).seq)
                except ScopeLinkError:
                    seqs.append(None)
            new = sum(1 for k, seq in enumerate(seqs) if seq is not None and (k == 0 or seq != seqs[k - 1]))
            line = (f"            {readings} replies in {elapsed:.1f} s = {readings / elapsed:.1f} per second; {new} of them a "
                    f"new reading = {new / elapsed:.1f} readings per second")
            numbered = [seq for seq in seqs if seq is not None]
            if len(numbered) >= 2 and numbered[-1] > numbered[0]:
                line += f" (the meter chip sent {numbered[-1] - numbered[0]} meanwhile)"
        else:
            line = f"            {readings} readings in {elapsed:.1f} s = {readings / elapsed:.1f} per second"
        if stats.count:
            line += (f"; {stats.count} counted: min {mr.text(stats.minimum, f, meter.label)}, avg "
                     f"{mr.text(stats.mean, f, meter.label, extra=1)}, max {mr.text(stats.maximum, f, meter.label)}")
        if stats.left_out:
            line += "; left out: " + ", ".join(f"{n} x {why}" for why, n in stats.left_out.items())
            if "0/OL" in stats.left_out:
                line += " (0.0000e+00: zero, or OL on the scope's screen)"
        self.say(line)
        if meter.hold and not stats.count:
            self.say("            HOLD is on: readings are not counted while it is")
        if combined and lines:
            self.say(f"            last line: {str(lines[-1]).splitlines()[0]}")
        self.say(f"            every answer as it came: meter_replies.txt ({len(replies)} lines)")
        if meter.problem:
            self.problems.append(f"a multimeter answer was not understood: {meter.problem}")
        if not readings:
            self.problems.append("the multimeter gave no reading")
        meter.shutdown()
        return True

    # phase 2

    def loop(self, limit):
        """Run the capture loop for at most `limit` captures or LOOP_SECONDS; returns the captures."""
        from scopeapp.captureloop import CaptureLoop
        from scopeapp.scopestate import ScopeState
        state = ScopeState(self.client)
        loop = CaptureLoop(self.client, state)
        loop.headRead.connect(state.update_head)
        captures, ended, held = [], [], []
        loop.captured.connect(captures.append)
        loop.captured.connect(lambda capture: loop.stop() if len(captures) >= limit else None)
        loop.finished.connect(ended.append)
        loop.problem.connect(self.problems.append)
        loop.changesChanged.connect(lambda: held.append(list(loop.changes)) if loop.changes else None)
        started = time.perf_counter()
        if not loop.start():
            self.say(f"capture loop: not started ({ended[0] if ended else 'no reason given'})")
            self.problems.append("the capture loop could not start")
            return captures
        self.wait(lambda: ended or len(captures) >= limit, self.loop_seconds)
        loop.stop()
        if not self.wait(lambda: ended, 30):
            self.problems.append("the capture loop did not end within 30 s of Stop")
        elapsed = time.perf_counter() - started
        self.wait(lambda: self.client.outstanding == 0, 10)
        self.say(f"capture loop: {len(captures)} captures in {elapsed:.1f} s"
                 + (f" = {len(captures) / elapsed:.1f} per second" if captures else " (no trigger?)"))
        if held:
            self.say("              held meanwhile: " + "; ".join(max(held, key=len)))
        if ended and ended[0]:
            self.say(f"              ended early: {ended[0]}")
            self.problems.append(f"the loop ended early: {ended[0]}")
        if loop.left_changed:
            self.say("              LEFT ON THE SCOPE: " + "; ".join(loop.left_changed))
        if captures:
            last = captures[-1]
            from scopeapp.analysis import analyse
            result = analyse(last)
            self.say(f"              last capture: {last.depth} samples per channel at {last.sample_rate:g} Sa/s, read as "
                     f"{last.read}; {len(result.rows)} packets decoded" + (f" ({result.message})" if result.message else ""))
            ok = trace_png(os.path.join(self.folder, "capture.png"), [(last.ch1, "#F8E400"), (last.ch2, "#68C4F0")],
                           f"capture {last.number}, {last.time:%H:%M:%S}")
            self.say(f"              capture.png {'written' if ok else 'NOT written'}")
        return captures


def main(argv=None, sim=None, out=None, **link_options):
    """sim: a simulated scope to use instead of the one --sim makes (tests); link_options: for its Link."""
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description="Check the app's link side against the scope, without a window.")
    parser.add_argument("folder", help="where the report and the pictures go (made if it is not there)")
    parser.add_argument("--loop", type=int, default=0, metavar="N",
                        help="phase 2: run the capture loop for at most N captures or 20 s, then compare every setting")
    parser.add_argument("--meter-read", action="store_true",
                        help="the multimeter only, read-only: ask for the mode and, if the scope is a multimeter already, "
                             "read function, range and readings for --seconds; nothing is set, the mode is not changed")
    parser.add_argument("--seconds", type=float, default=5.0, help="length of the live view run (default 5)")
    parser.add_argument("--sim", action="store_true", help="use the simulated scope instead of USB")
    args = parser.parse_args(argv)
    if args.loop < 0:
        parser.error("--loop takes a number of captures")
    if args.loop and args.meter_read:
        parser.error("--meter-read stands alone: it does not go with --loop")
    os.makedirs(args.folder, exist_ok=True)

    from PySide6 import QtGui
    from scopeapp import app as appmod
    app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication(["realcheck"])
    if sim is None and args.sim:
        from scopeapp import simbench
        sim = simbench.BenchSim(realistic=True, build=simbench.CURRENT_BUILD)
    client = appmod.make_client(sim, **link_options)
    check = Check(client, app, out, args.folder)
    check.loop_seconds = LOOP_SECONDS
    where = "the simulated scope" if sim is not None else "the scope on USB"
    check.say(f"realcheck {datetime.datetime.now():%Y-%m-%d %H:%M:%S} on {where}"
              + ("; the multimeter, read-only (nothing is set, the mode is not changed)" if args.meter_read else
                 f"; phase 2 with at most {args.loop} captures" if args.loop else "; phase 1 only (nothing is set)"))
    code = 1
    try:
        if not check.connect():
            return code
        if args.meter_read:
            read = check.meter_read(args.seconds)
            if client.sets:
                check.problems.append(f"the read-only check sent a setting: {client.sets}")
            code = 1 if client.state != "connected" else 2 if check.problems else 0 if read else 3
            if client.state != "connected":
                check.say(f"the link is {client.state}: {client.reason}")
            for problem in check.problems:
                check.say(f"  PROBLEM {problem}")
            check.say({0: "PASS", 1: "FAIL: the link was lost", 2: "FAIL: see PROBLEM above",
                       3: "INCOMPLETE: the scope is not in multimeter mode; nothing was read and nothing was changed"}[code]
                      + f"  (exit code {code})")
            return code
        before = check.read_settings()
        check.save_settings("settings_before.txt", before)
        check.say(f"settings: {len(before)} read and saved ({sum(v == NOT_READ for v in before.values())} not readable "
                  f"in this mode); run state {before.get(STATUS)}")
        report = {k: v for k, v in before.items() if k.startswith(":DECode ")}
        if report:
            check.say("report:   " + " ".join(f"{k.split(' ', 1)[1]}={v}" for k, v in report.items()))
        check.live(args.seconds)
        check.snap()
        sets_phase_1 = list(client.sets)
        if sets_phase_1:
            check.problems.append(f"phase 1 sent a setting: {sets_phase_1}")
        differs, captures = [], None
        if args.loop and client.state == "connected":
            captures = check.loop(args.loop)
            if client.state == "connected":
                check.wait(lambda: False, 1.0)                  # let the scope settle into its old run state
                after = check.read_settings()
                check.save_settings("settings_after.txt", after)
                differs = differences(before, after)
                check.say(f"settings after the loop: {len(after)} read, {len(differs)} differ from before")
                for name, was, now in differs:
                    check.say(f"  DIFFERENT {name}: was {was!r}, is now {now!r}")
                check.say(f"sets sent by the loop: {' / '.join(f'{p} {v}' for p, v in client.sets) or 'none'}")
        if client.state != "connected":
            check.say(f"the link is {client.state}: {client.reason}")
            code = 1
        elif check.problems or differs:
            code = 2
        elif captures is not None and not captures:
            code = 3
        else:
            code = 0
        for problem in check.problems:
            check.say(f"  PROBLEM {problem}")
        verdict = {0: "PASS", 1: "FAIL: the link was lost", 2: "FAIL: see DIFFERENT / PROBLEM above",
                   3: "INCOMPLETE: no capture was taken (nothing triggered); the settings are as before"}[code]
        check.say(f"{verdict}  (exit code {code})")
        return code
    finally:
        client.shutdown()                                       # the scope is free for other programs again
        with open(os.path.join(args.folder, "report.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(check.lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
