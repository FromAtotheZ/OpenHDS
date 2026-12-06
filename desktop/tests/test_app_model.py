"""The app's data side without Qt: table rows, statistics, hunt, session log, history, session file."""
import datetime
import os
import tempfile
import unittest

import app_helpers as ah
import numpy as np

from scopeapp import decoding, hunt, measure, rows, session, sessionlog, stats, units
from scopeapp.capture import Capture
from scopeapp.history import History

NEED = unittest.skipUnless(ah.have_real_captures(), "experiments/low_rate/device captures not found")


def analysed(capture, signal="A-B"):
    decoded = decoding.decode_capture(capture, signal)
    return decoded, measure.measure_capture(capture, decoded)


def sim(name, number=1):
    capture = ah.sim_capture(name, number)
    return (capture, *analysed(capture))


class Units(unittest.TestCase):
    def test_as_the_mockups_print_them(self):
        self.assertEqual(units.volts(2.0), "2.00 V")
        self.assertEqual(units.volts(0.2), "200 mV")
        self.assertEqual(units.volts(2.4, signed=True), "+2.40 V")
        self.assertEqual(units.volts(-2.41, signed=True), "−2.41 V")
        self.assertEqual(units.seconds(5e-4), "500 µs")
        self.assertEqual(units.seconds(1e-3), "1 ms")
        self.assertEqual(units.micros(180.0), "180 µs")
        self.assertEqual(units.micros(2310.0), "2.31 ms")
        self.assertEqual(units.sample_rate(1e6), "1 MSa/s")
        self.assertEqual(units.sample_rate(250e3), "250 kSa/s")
        self.assertEqual(units.thousands(27305), "27 305")
        self.assertEqual(units.divisions(-1.33), "−1.33 div")
        self.assertEqual(units.elapsed(54), "0:54")
        self.assertEqual(units.elapsed(3600), "1:00:00")
        self.assertEqual(units.depth(8000), "8 k")
        self.assertEqual(units.clock(datetime.datetime(2026, 12, 1, 14, 3, 5, 204000), True), "14:03:05.204")


class PacketRows(unittest.TestCase):
    def test_healthy_transaction_as_the_packet_table_shows_it(self):
        capture, decoded, m = sim("sim ok transaction")
        table = rows.capture_rows(decoded, m)
        self.assertEqual([(r.n, r.time, r.state, r.check, r.kind, r.family, r.text) for r in table], [
            (1, "0.400 ms", "ok", "ok", "RDM GET", "rdm", "→ 7FF1:00000101 DEVICE_INFO"),
            (2, "2.156 ms", "ok", "ok", "RDM reply", "rdm", "← 7FF1:00000101 ACK, 19 bytes"),
            (3, "5.100 ms", "part", "cut off", "DMX", "dmx", "start 00 · 59 slots seen")])
        self.assertEqual(table[0].content, "DEVICE_INFO (0060)")
        self.assertEqual(table[1].measured, "after 412 µs")
        self.assertEqual((table[0].start, table[0].end), (decoded.packets[0].start, decoded.packets[0].end))

    def test_fault_rows(self):
        expected = {
            "sim NACK": (2, "ok", "ok", "RDM reply", "NACK, data out of range", False, True),
            "sim bad reply": (2, "bad", "checksum bad", "RDM reply", "bytes 1-2: 4C 81, not CC 01", True, False),
            "sim short break": (2, "bad", "break 84 µs", "DMX", "start 00 · 118 slots seen", True, False),
            "sim framing error": (1, "bad", "framing error", "DMX", "slot 37: stop bit low", True, False),
            "sim late reply": (2, "bad", "reply late", "RDM reply", "ACK, 19 bytes", True, False),
            "sim no reply": (1, "bad", "no reply", "RDM GET", "SENSOR_VALUE (0201)", True, False),
        }
        for name, (n, state, check, kind, content, error, nack) in expected.items():
            capture, decoded, m = sim(name)
            row = rows.capture_rows(decoded, m)[n - 1]
            self.assertEqual((row.state, row.check, row.kind, row.content, row.is_error, row.is_nack),
                             (state, check, kind, content, error, nack), name)

    def test_filter_text(self):
        capture, decoded, m = sim("sim ok transaction")
        table = rows.capture_rows(decoded, m)
        self.assertEqual([r.n for r in table if r.matches("7ff1")], [1, 2])
        self.assertEqual([r.n for r in table if r.matches("device_info")], [1])
        self.assertEqual([r.n for r in table if r.matches("0060")], [1, 2])
        self.assertEqual([r.n for r in table if r.matches("dmx slots")], [3])
        self.assertEqual([r.n for r in table if r.matches("")], [1, 2, 3])

    def test_detail_of_a_request_and_its_reply(self):
        capture, decoded, m = sim("sim ok transaction")
        d = rows.detail(decoded, m, 1)
        self.assertEqual(d.title, "Packet 1 · RDM GET")
        self.assertEqual((d.checksum_state, d.checksum[:9]), ("ok", "checksum "))
        fields = dict(d.fields)
        self.assertEqual(fields["Route"], "7FF2:00000045 → 7FF1:00000101")
        self.assertEqual(fields["Command"], "GET DEVICE_INFO (0060)")
        self.assertEqual(fields["Transaction"], "4A · port 1 · sub-device 0")
        self.assertEqual(fields["Timing"], "break 180 µs · MAB 20 µs · ok")
        self.assertEqual(fields["Levels"], "A−B +3.20 / −2.24 V · CM 1.44 V")
        self.assertEqual(fields["Reply"], "packet 2 after 412 µs · ok")
        self.assertEqual(d.hex[0], ("CC 01 18", "header"))
        self.assertEqual(d.hex[-1][1], "ok")
        self.assertEqual(" ".join(t for t, _ in d.hex), decoded.packets[0].packet.data.hex(" ").upper())
        reply = rows.detail(decoded, m, 2)
        self.assertEqual(dict(reply.fields)["Request"], "packet 1, answered after 412 µs · ok")
        self.assertEqual(dict(reply.fields)["Command"], "GET reply DEVICE_INFO (0060) · ACK")

    def test_detail_of_the_damaged_reply(self):
        capture, decoded, m = sim("sim bad reply")
        d = rows.detail(decoded, m, 2)
        self.assertEqual((d.checksum, d.checksum_state), ("checksum bad", "bad"))
        self.assertEqual(d.hex[0], ("4C 81", "bad"))

    @NEED
    def test_real_capture_rows(self):
        capture = ah.real_capture(1)
        decoded, m = analysed(capture, "A")
        table = rows.capture_rows(decoded, m)
        self.assertEqual([(r.time, r.check, r.kind, r.text) for r in table], [
            ("1.313 ms", "ok", "RDM GET", "→ 7FF1:00000102 manufacturer AFFF"),
            ("3.733 ms", "ok", "RDM reply", "← 7FF1:00000102 ACK, 16 bytes")])
        self.assertEqual(dict(rows.detail(decoded, m, 1).fields)["Levels"], "A 2.40 / 0.60 V")
        capture = ah.real_capture(3)                            # starts inside a packet
        decoded, m = analysed(capture, "A")
        first = rows.capture_rows(decoded, m)[0]
        self.assertEqual((first.kind, first.state, first.check, first.is_error), ("fragment", "part", "no break", False))

    def test_boxes_along_the_waveform(self):
        capture, decoded, m = sim("sim ok transaction")
        lane = rows.lane(decoded, m)
        request = decoded.packets[0]
        first = [b for b in lane.bytes if b.packet == 1]
        self.assertEqual([b.text for b in first[:5]], ["Break", "MAB", "CC", "01", "18"])
        self.assertEqual((first[0].start, first[0].end), request.break_span)
        self.assertEqual((first[2].start, first[2].end), (request.bytes[0].start, request.bytes[0].end + 1))
        fields = [b.text for b in lane.fields if b.packet == 1]
        self.assertEqual(fields[:5], ["Break 180 µs · MAB 20 µs", "Start CC", "Sub 01", "Length 24", "To 7FF1:00000101"])
        self.assertEqual([b.text for b in lane.packets],
                         ["RDM GET", "RDM reply · ACK", "DMX · 59 slots, runs past the end"])
        self.assertEqual([(b.text, b.style) for b in lane.timing], [("Response delay 412 µs · in limits", "ghost")])
        gap = lane.timing[0]
        self.assertEqual((gap.start, gap.end), (request.end + 1, decoded.packets[1].start))

    def test_boxes_mark_what_is_wrong(self):
        capture, decoded, m = sim("sim bad reply")
        lane = rows.lane(decoded, m)
        wrong = [b for b in lane.bytes if b.packet == 2 and b.style == "bad"]
        self.assertEqual([b.text for b in wrong], ["4C", "81"])
        self.assertIn(("not CC 01", "bad"), [(b.text, b.style) for b in lane.fields])
        self.assertEqual(lane.packets[1].text, "RDM reply · checksum bad")
        capture, decoded, m = sim("sim late reply")
        self.assertEqual([(b.text, b.style) for b in rows.lane(decoded, m).timing],
                         [("Response delay 2.31 ms · limit 2.0 ms", "bad")])

    def test_summary_line_for_the_compact_window(self):
        capture, decoded, m = sim("sim ok transaction")
        state, kind, family, text, check = rows.summary_line(decoded, m)
        self.assertEqual((state, kind, text), ("ok", "RDM reply", "← 7FF1:00000101 ACK DEVICE_INFO · after 412 µs"))


class Statistics(unittest.TestCase):
    def fill(self, names):
        s = stats.SessionStats()
        for number, name in enumerate(names, 1):
            capture, decoded, m = sim(name, number)
            s.add(capture, m, cycle_seconds=0.130)
        return s

    def test_min_mean_max_count_and_limits(self):
        s = self.fill(["sim ok transaction"] * 3 + ["sim short break", "sim late reply"])
        self.assertEqual(s.captures, 5)
        ctl = {r.key: r for r in s.timing_rows(stats.CONTROLLER)}
        self.assertEqual((ctl["break"].min, ctl["break"].mean, ctl["break"].max), ("84 µs", "170 µs", "180 µs"))
        self.assertEqual((ctl["break"].ok, ctl["break"].check, ctl["break"].min_bad, ctl["break"].max_bad),
                         (False, "1 too short", True, False))
        self.assertEqual(ctl["break"].min_capture, 4)             # the capture to open for the minimum
        self.assertEqual(ctl["break"].limit, "92 µs or more")
        self.assertEqual((ctl["mab"].check, ctl["mab"].ok), ("in limits", True))
        self.assertEqual(ctl["bit_rate"].limit, "250 000 ± 2 %")
        self.assertTrue(ctl["bit_rate"].ok)
        fix = {r.key: r for r in s.timing_rows("7FF1:00000101")}
        self.assertEqual((fix["delay"].min, fix["delay"].max, fix["delay"].check), ("412 µs", "2.31 ms", "1 too late"))
        self.assertEqual((fix["delay"].max_capture, fix["delay"].max_bad, fix["delay"].n), (5, True, 4))
        self.assertEqual((fix["break"].limit, fix["mab"].limit), ("88 to 352 µs", "88 µs or less"))
        self.assertEqual(s.senders[stats.CONTROLLER].uid, "7FF2:00000045")
        self.assertEqual(s.senders[stats.CONTROLLER].summary, "10 packets, 5 of them DMX")
        self.assertEqual(s.senders["7FF1:00000101"].summary, "4 replies")

    def test_levels_per_sender(self):
        s = self.fill(["sim ok transaction"] * 2)
        cards = {c.name: c for c in s.level_cards()}
        self.assertEqual(cards["Controller"].levels, "A−B +3.20 / −2.24 V · CM 1.44 V")
        self.assertEqual((cards["Controller"].note, cards["Controller"].ok), ("0.7 V above the 1.5 V limit", True))
        self.assertEqual(cards["Fixture"].levels, "A−B +2.56 / −1.60 V · CM 1.44 V")
        self.assertEqual(cards["Fixture"].note, "0.10 V above the 1.5 V limit")
        self.assertEqual((cards["Idle bus"].levels, cards["Idle bus"].note),
                         ("A−B +0.32 V · CM 1.44 V", "0.12 V above the 0.2 V limit"))

    def test_coverage(self):
        s = self.fill(["sim ok transaction"] * 10)
        self.assertAlmostEqual(s.coverage, 7.968e-3 / 0.130, places=4)
        first, odds = s.headline()
        self.assertEqual(first, "10 captures in 0:01 · 6.1 % of bus time.")
        self.assertEqual(odds, "A fault that happens once is caught about 1 time in 16.")

    def test_round_trip_through_json(self):
        s = self.fill(["sim ok transaction", "sim short break"])
        again = stats.SessionStats.from_json(s.to_json())
        self.assertEqual(again.timing_rows(stats.CONTROLLER), s.timing_rows(stats.CONTROLLER))
        self.assertEqual(again.level_cards(), s.level_cards())
        self.assertEqual(again.headline(), s.headline())

    @NEED
    def test_real_captures_stay_in_limits(self):
        s = stats.SessionStats()
        for k in range(1, 9):
            capture = ah.real_capture(k, number=k)
            s.add(capture, analysed(capture, "A")[1])
        self.assertEqual(s.captures, 8)
        for key in s.senders:
            for row in s.timing_rows(key):
                self.assertTrue(row.ok, (key, row))
        ctl = {r.key: r for r in s.timing_rows(stats.CONTROLLER)}
        self.assertEqual((ctl["break"].min, ctl["break"].max, ctl["mab"].min, ctl["mab"].max),
                         ("182 µs", "183 µs", "21 µs", "21 µs"))
        fix = {r.key: r for r in s.timing_rows("7FF1:00000102")}
        self.assertEqual((fix["delay"].min, fix["delay"].max, fix["delay"].n), ("852 µs", "1.29 ms", 2))


class HuntConditions(unittest.TestCase):
    def reasons(self, name, **settings):
        base = dict(nack=False, checksum=False, framing=False, timing=False)
        base.update(settings)
        capture, decoded, m = sim(name)
        return hunt.match(hunt.HuntSettings(**base), decoded, m)

    def test_each_condition(self):
        self.assertEqual(self.reasons("sim NACK", nack=True), ["NACK"])
        self.assertEqual(self.reasons("sim ok transaction", nack=True, checksum=True, framing=True, timing=True), [])
        self.assertEqual(self.reasons("sim bad reply", checksum=True), ["bad reply"])
        self.assertEqual(self.reasons("sim bad reply", framing=True, timing=True), [])
        self.assertEqual(self.reasons("sim framing error", framing=True), ["framing error"])
        self.assertEqual(self.reasons("sim short break", timing=True), ["short break"])
        self.assertEqual(self.reasons("sim late reply", timing=True), ["late reply"])
        self.assertEqual(self.reasons("sim no reply", timing=True), ["no reply"])
        self.assertEqual(self.reasons("sim ok transaction", pid_on=True, pid="0060"), ["PID 0060"])
        self.assertEqual(self.reasons("sim ok transaction", pid_on=True, pid="60"), ["PID 0060"])
        self.assertEqual(self.reasons("sim ok transaction", pid_on=True, pid="0201"), [])
        self.assertEqual(self.reasons("sim ok transaction", pid_on=False, pid="0060"), [])
        self.assertEqual(self.reasons("sim ok transaction", uid_on=True, uid="7FF1:00000101"), ["UID 7FF1:00000101"])
        self.assertEqual(self.reasons("sim ok transaction", uid_on=True, uid="7FF1:00000001"), [])
        self.assertEqual(self.reasons("sim ok transaction", start_code_on=True, start_code="CC"), ["start CC"])
        self.assertEqual(self.reasons("sim framing error", start_code_on=True, start_code="CC"), [])
        self.assertEqual(self.reasons("sim framing error", start_code_on=True, start_code="00"), ["start 00"])
        self.assertEqual(self.reasons("sim short break", short_break_on=True, short_break="92 µs"), ["short break"])
        self.assertEqual(self.reasons("sim short break", short_break_on=True, short_break="80"), [])
        self.assertEqual(self.reasons("sim ok transaction", short_break_on=True, short_break="190 us"), ["short break"])

    def test_input_that_is_not_a_number_matches_nothing(self):
        self.assertEqual(self.reasons("sim ok transaction", pid_on=True, pid="xyz"), [])
        self.assertEqual(self.reasons("sim ok transaction", short_break_on=True, short_break="soon"), [])
        self.assertIsNone(hunt.parse_hex("12345", 4))
        self.assertEqual(hunt.parse_micros("0.1 ms"), 100.0)

    def test_counting(self):
        h = hunt.Hunt()
        self.assertEqual(h.status(), ("off", False))
        capture, decoded, m = sim("sim NACK")
        self.assertEqual(h.check(decoded, m), [])                 # not running: not counted
        h.start()
        self.assertEqual(h.check(decoded, m), ["NACK"])
        capture, decoded, m = sim("sim ok transaction")
        self.assertEqual(h.check(decoded, m), [])
        self.assertEqual(h.status(), ("2 checked · 1 hit", True))
        h.stop()
        self.assertEqual(h.status(), ("ended · 1 hit", False))

    def test_summary_text(self):
        self.assertEqual(hunt.HuntSettings().summary(), "NACK, any error · save, beep")
        s = hunt.HuntSettings(nack=False, framing=False, pid_on=True, pid="60", stop=True, save=False, beep=False)
        self.assertEqual(s.summary(), "checksum, timing, PID 0060 · stop")
        self.assertEqual(hunt.HuntSettings.from_json(s.to_json()), s)

    @NEED
    def test_real_captures_are_no_hits(self):
        for k in range(1, 9):
            capture = ah.real_capture(k)
            decoded, m = analysed(capture, "A")
            self.assertEqual(hunt.match(hunt.HuntSettings(), decoded, m), [], f"capture {k}")


class Log(unittest.TestCase):
    def filled(self):
        log = sessionlog.SessionLog()
        t0 = datetime.datetime(2026, 12, 1, 14, 2, 11)
        log.start(t0)
        for number, name in enumerate(["sim ok transaction", "sim bad reply", "sim NACK", "sim short break"], 1):
            capture, decoded, m = sim(name, number)
            capture.time = t0 + datetime.timedelta(seconds=number)
            log.add_capture(capture, rows.capture_rows(decoded, m))
        log.add_event("link lost", "USB", "no captures for 7.2 s", "55 captures missed", now=t0 + datetime.timedelta(seconds=9))
        return log, t0

    def test_counters_and_filters(self):
        log, t0 = self.filled()
        self.assertEqual((log.captures, log.packets, log.errors, log.nacks, log.events), (4, 11, 2, 1, 1))
        self.assertEqual(len(log.filtered()), 12)
        self.assertEqual([(e.capture, e.check) for e in log.filtered(errors=True)],
                         [(2, "checksum bad"), (4, "break 84 µs")])
        self.assertEqual([e.content for e in log.filtered(nack=True)], ["NACK, data out of range"])
        self.assertEqual([e.kind for e in log.filtered(errors=True, events=True)], ["RDM reply", "DMX", "event"])
        self.assertEqual([e.capture for e in log.filtered("checksum", errors=True)], [2])
        self.assertEqual(len(log.filtered("7FF1:00000101")), 7)
        self.assertEqual(log.status(t0 + datetime.timedelta(seconds=54)), ("0:54 · 2 errors", True))
        log.stop(t0 + datetime.timedelta(seconds=3600))
        self.assertEqual(log.status(), ("ended 1:00:00 · 2 errors", False))

    def test_nothing_is_logged_while_the_log_is_off(self):
        log = sessionlog.SessionLog()
        capture, decoded, m = sim("sim ok transaction")
        self.assertEqual(log.add_capture(capture, rows.capture_rows(decoded, m)), [])
        self.assertEqual((log.captures, log.entries), (0, []))
        log.add_event("link lost")                                # but an event always is
        self.assertEqual(len(log.entries), 1)

    def test_json_and_csv(self):
        log, t0 = self.filled()
        log.stop(t0 + datetime.timedelta(seconds=60))
        again = sessionlog.SessionLog.from_json(log.to_json())
        self.assertEqual(again.entries, log.entries)
        self.assertEqual((again.captures, again.errors, again.status()), (4, 2, ("ended 1:00 · 2 errors", False)))
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "log.csv")
            log.export_csv(path, log.filtered(errors=True))
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        self.assertEqual(lines[0], "time,capture,check,kind,route,content,measured")
        self.assertEqual(len(lines), 3)
        self.assertIn("checksum bad,RDM reply,← 7FF1:00000101", lines[1])


class HistoryBuffer(unittest.TestCase):
    def capture(self, number):
        return Capture.from_codes(np.zeros(100, dtype=np.int8), number=number)

    def test_keeps_the_last_n_and_every_pinned_one(self):
        h = History(limit=5)
        calls = []
        h.listeners.append(lambda: calls.append(1))
        for number in range(1, 4):
            h.add(self.capture(number))
        h.pin(h.by_number(2), True, "NACK")
        for number in range(4, 21):
            h.add(self.capture(number))
        self.assertEqual([c.number for c in h.captures], [2, 16, 17, 18, 19, 20])
        self.assertEqual((h.kept, h.pinned, h.taken), (6, 1, 20))
        self.assertEqual(h.by_number(2).label, "NACK")
        self.assertIsNone(h.by_number(3))
        self.assertEqual(len(calls), 21)

    def test_follows_the_newest_until_the_user_steps_back(self):
        h = History(limit=5)
        for number in range(1, 4):
            h.add(self.capture(number))
        self.assertEqual((h.current.number, h.following), (3, True))
        self.assertTrue(h.older())
        self.assertEqual((h.current.number, h.following), (2, False))
        h.add(self.capture(4))
        self.assertEqual(h.current.number, 2)                     # stays where the user put it
        self.assertTrue(h.newer())
        self.assertTrue(h.newer())
        self.assertEqual((h.current.number, h.following), (4, True))
        self.assertFalse(h.newer())
        h.add(self.capture(5))
        self.assertEqual(h.current.number, 5)

    def test_the_capture_on_show_is_not_dropped(self):
        h = History(limit=3)
        for number in range(1, 4):
            h.add(self.capture(number))
        h.show(h.by_number(1))
        for number in range(4, 10):
            h.add(self.capture(number))
        self.assertEqual(h.current.number, 1)
        self.assertIn(1, [c.number for c in h.captures])


class SessionFile(unittest.TestCase):
    def test_a_new_session_is_named_by_its_date(self):
        # the user 2026-12-06: "why did you ever use bench" - not in a name the app makes either
        self.assertEqual(session.default_name(datetime.datetime(2026, 12, 6, 9, 30)), "2026-12-06")

    def test_the_command_lines_help_names_the_app(self):
        import contextlib, io
        from scopeapp import app
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            app.parse(["--help"])
        self.assertIn("OpenHDS Desktop", out.getvalue())
        self.assertNotIn("bench", out.getvalue().lower())

    def test_save_and_reopen(self):
        captures = []
        log = sessionlog.SessionLog()
        st = stats.SessionStats()
        log.start(datetime.datetime(2026, 12, 1, 14, 2, 11))
        for number, name in enumerate(["sim ok transaction", "sim bad reply", "sim NACK"], 1):
            capture, decoded, m = sim(name, number)
            log.add_capture(capture, rows.capture_rows(decoded, m))
            st.add(capture, m, 0.13)
            captures.append(capture)
        captures[1].pinned, captures[1].label = True, "bad reply"
        log.stop(datetime.datetime(2026, 12, 1, 14, 3, 11))
        s = session.Session("truss 3 / test", datetime.datetime(2026, 12, 1, 14, 2, 11), captures, taken=40,
                            log=log.to_json(), stats=st.to_json(), decoder={"signal": "A-B", "polarity": "auto"},
                            hunt=hunt.HuntSettings(stop=True).to_json())
        with tempfile.TemporaryDirectory() as folder:
            path = session.save(session.path_for(s.name, folder), s)
            self.assertTrue(path.endswith("truss 3 _ test.scopesession.npz"))
            again = session.load(path)
            self.assertEqual((again.name, again.started, again.taken, again.path), (s.name, s.started, 40, path))
            self.assertEqual(len(again.captures), 3)
            for old, new in zip(captures, again.captures):
                self.assertTrue(np.array_equal(old.ch1, new.ch1) and np.array_equal(old.ch2, new.ch2))
                self.assertEqual((new.number, new.time, new.sample_rate, new.timebase, new.channels, new.read,
                                  new.pinned, new.label, new.extra),
                                 (old.number, old.time, old.sample_rate, old.timebase, old.channels, old.read,
                                  old.pinned, old.label, old.extra))
                self.assertEqual(new.ch1.dtype, np.int8)
            # what was decoded before is decoded the same after
            decoded, m = analysed(again.captures[1])
            self.assertEqual(rows.capture_rows(decoded, m)[1].check, "checksum bad")
            self.assertEqual(sessionlog.SessionLog.from_json(again.log).entries, log.entries)
            self.assertEqual(stats.SessionStats.from_json(again.stats).headline(), st.headline())
            self.assertEqual(hunt.HuntSettings.from_json(again.hunt).stop, True)
            # the list of saved sessions reads the summary without the captures
            listing = session.saved_sessions(folder)
            self.assertEqual([(x.name, x.kept, x.errors, x.started) for x in listing],
                             [("truss 3 / test", 3, 1, s.started)])
            self.assertAlmostEqual(listing[0].coverage, 7.968e-3 / 0.13, places=3)

    def test_a_capture_with_one_channel(self):
        capture = Capture.from_codes(np.arange(-50, 50, dtype=np.int8), number=7, read="single")
        with tempfile.TemporaryDirectory() as folder:
            path = session.save(os.path.join(folder, "one" + session.SUFFIX), session.Session("one", capture.time, [capture]))
            again = session.load(path).captures[0]
        self.assertIsNone(again.ch2)
        self.assertEqual((again.read, again.valid, again.channels[1].on), ("single", 0, False))

    def test_other_files_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            text = os.path.join(folder, "notes" + session.SUFFIX)
            with open(text, "w") as f:
                f.write("not a zip")
            other = os.path.join(folder, "other" + session.SUFFIX)
            np.savez(other, something=np.zeros(3))
            for path in (text, other, os.path.join(folder, "missing" + session.SUFFIX)):
                with self.assertRaises(session.SessionError):
                    session.load(path)
            self.assertEqual(session.saved_sessions(folder), [])


if __name__ == "__main__":
    unittest.main()
