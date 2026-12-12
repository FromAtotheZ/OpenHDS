"""The link worker against the simulator: pacing, drain, frames, timeouts, lost link, read-back,
coalescing, polling, log (analysis/desktop_app.md 5.6, 5.8, 5.10)."""
import inspect
import re
import threading
import time
import unittest

import helpers
from helpers import WAIT
from scopelink import LinkState, SimScope, parsers
from scopelink.errors import (BadArgument, ConfirmationRequired, FrameError, LinkClosed, LinkLost, NotAllowed,
                              PreconditionFailed, ReplyTimeout, UnknownCommand)

GATE = 3          # packets of the identity gate on a patched scope: *IDN?, :MODel?, :DECode?


class Basics(helpers.LinkCase):
    def test_query_returns_the_reply_text(self):
        link, sim = self.make()
        self.assertEqual(link.query(":CH1:SCALe").result(WAIT), "1e+00")
        self.assertEqual(link.query("*IDN").result(WAIT), "OWON,HDS2202S,SIM00001,V2.5.1")
        self.assertEqual(sim.received[GATE:], [b":CH1:SCALe?", b"*IDN?"])

    def test_set_is_followed_by_a_read_back_and_resolves_to_what_the_scope_says(self):
        link, sim = self.make()
        self.assertEqual(link.set(":CH1:SCALe", 0.3).result(WAIT), "5e-01")       # the scope rounded up
        self.assertEqual(link.set(":CH1:COUPling", "ac").result(WAIT), "AC")
        self.assertEqual(link.set(":HORizontal:SCALe", "20US").result(WAIT), "2e-05")
        self.assertEqual(link.set(":CH1:OFFSet", 20).result(WAIT), "8.00")           # clamped by the scope
        self.assertEqual(sim.received[GATE:], [b":CH1:DISPlay?", b":CH1:SCALe 0.3V", b":CH1:SCALe?", b":CH1:COUPling AC",
                                               b":CH1:COUPling?", b":HORizontal:SCALe 20us", b":HORizontal:SCALe?",
                                               b":CH1:OFFSet 20.00", b":CH1:OFFSet?"])

    def test_a_setter_without_query_resolves_to_none(self):
        link, sim = self.make()
        self.assertIsNone(link.set(":AUToseton", confirmed=True).result(WAIT))
        self.assertIsNone(link.set(":MEMory", "CH2").result(WAIT))                 # its query is a data dump
        self.assertEqual(sim.received[GATE:], [b":AUToseton 1", b":MEMory CH2"])

    def test_requests_that_can_never_be_sent_raise_at_once(self):
        link, sim = self.make()
        for call, error in ((lambda: link.query(":MEAS"), UnknownCommand),
                            (lambda: link.query(":ch1:scale"), UnknownCommand),
                            (lambda: link.set(":SECurity", "ON"), UnknownCommand),
                            (lambda: link.query(":AUToseton"), NotAllowed),
                            (lambda: link.set(":MODel", "X"), NotAllowed),
                            (lambda: link.set(":CH1:COUPling", "XX"), BadArgument),
                            (lambda: link.set(":DECode", "UPGRADE"), BadArgument),
                            (lambda: link.set(":HORizontal:SCALe", "3ms"), BadArgument),
                            (lambda: link.poll(":TRIGger", 0.1, print), UnknownCommand),
                            (lambda: link.poll(":AUToseton", 0.1, print), NotAllowed)):
            with self.assertRaises(error):
                call()
        self.assertEqual(sim.received[GATE:], [])

    def test_caution_commands_need_a_confirmation(self):
        link, sim = self.make()
        for path, value in (("*RST", None), (":MODe", "DMM"), (":FUNCtion", "SINe"), (":CHANnel", "ON"),
                            (":AUToseton", None), (":DECode", "UPDATE"), (":DECode", "REBOOT"), (":DECode", "GEN DMX"),
                            (":PRACTISE:KEYSET", 9)):
            with self.assertRaises(ConfirmationRequired, msg=path):
                link.set(path, value)
        self.assertEqual(sim.received[GATE:], [])
        self.assertEqual(link.set(":MODe", "DMM", confirmed=True).result(WAIT), "DMM")
        self.assertEqual(link.set(":CHANnel", "OFF").result(WAIT), "OFF")           # switching off needs none

    def test_no_raw_send_in_the_public_api(self):
        link, sim = self.make()
        public = sorted(n for n in dir(link) if not n.startswith("_"))
        self.assertEqual(public, ["close", "connect", "identity", "pause_polling", "poll", "polling_paused", "query",
                                  "read_flash", "ready", "resume_polling", "set", "state", "subscribe"])
        self.assertEqual(list(inspect.signature(link.read_flash).parameters), ["progress", "cancel"])   # (no command)


class Pacing(helpers.LinkCase):
    def test_one_command_in_flight_and_10_ms_between_commands(self):
        class Watch(SimScope):
            pending = []                               # bytes still unread when the next packet arrived

            def feed(self, packet):
                self.pending.append(self.pending_bytes())
                super().feed(packet)
        Watch.pending = []
        link, sim = self.make(Watch(), min_gap=0.010)
        futures = []

        def burst():
            for _ in range(6):
                futures.append(link.query(":CH1:SCALe"))
                futures.append(link.set(":CH1:OFFSet", 1))
        threads = [threading.Thread(target=burst) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for f in list(futures):
            f.result(WAIT)
        gaps = [b - a for a, b in zip(sim.times, sim.times[1:])]
        self.assertGreater(len(gaps), 20)
        self.assertGreaterEqual(min(gaps), 0.0099, f"shortest gap {min(gaps) * 1000:.2f} ms")
        self.assertEqual(set(Watch.pending), {0})      # every reply was read before the next command went out

    def test_requests_run_in_the_order_they_were_made(self):
        link, sim = self.make(connect=False)
        link.query(":CH1:SCALe")
        link.set(":CH2:COUPling", "AC")
        last = link.query(":MODel")
        link.connect()
        last.result(WAIT)
        self.assertEqual(sim.received[GATE:], [b":CH1:SCALe?", b":CH2:COUPling AC", b":CH2:COUPling?", b":MODel?"])


class Drain(helpers.LinkCase):
    def test_a_stray_reply_is_dropped_before_the_query(self):
        link, sim = self.make()
        sim.stray(b"18\n")
        self.assertEqual(link.query(":MODel").result(WAIT), "HDS2202S_LS")
        sim.stray(b"\x58\x02\x00\x00" + bytes(600))                               # a whole stale frame
        self.assertEqual(link.query(":RUNNing").result(WAIT), "RUN")
        self.assertIn("dropped", self.log_text())

    def test_the_keyset_reply_does_not_become_the_next_answer(self):
        link, sim = self.make()
        self.assertIsNone(link.set(":PRACTISE:KEYSET", 18).result(WAIT))           # Run/Stop key
        self.assertEqual(link.query(":RUNNing").result(WAIT), "STOP")
        self.assertEqual(len(link.query(":DATa:WAVe:SCReen:CH1").result(WAIT)), 600)


class Frames(helpers.LinkCase):
    def test_screen_frames_and_header(self):
        link, sim = self.make()
        head = parsers.parse_head(link.query(":DATa:WAVe:SCReen:HEAD").result(WAIT))
        raw = link.query(":DATa:WAVe:SCReen:CH1").result(WAIT)
        self.assertIsInstance(raw, bytes)
        self.assertEqual(len(raw), 600)
        w = parsers.parse_waveform(raw, head, 1)
        self.assertAlmostEqual(float(w.v_max[8:].max()), 1.0, delta=0.15)           # the 2 Vpp test sine

    def test_a_frame_that_arrives_one_usb_packet_at_a_time(self):
        sim = SimScope()
        sim.packet_size = 64
        link, sim = self.make(sim)
        self.assertEqual(len(link.query(":DATa:WAVe:SCReen:CH2").result(WAIT)), 600)
        self.assertEqual(link.query(":MODel").result(WAIT), "HDS2202S_LS")

    def test_memory_and_screenshot(self):
        link, sim = self.make()
        link.set(":RUNNing", "STOP").result(WAIT)
        self.assertEqual(len(link.query(":MEMory").result(WAIT)), 4000)
        self.assertEqual(len(link.query(":SNAP").result(WAIT)), 153600)

    def test_unexpected_length_is_drained_and_dropped(self):
        link, sim = self.make()
        sim.wrong_length(123)
        with self.assertRaises(FrameError):
            link.query(":DATa:WAVe:SCReen:CH1").result(WAIT)
        self.assertEqual(link.state, LinkState.CONNECTED)
        self.assertEqual(sim.take(), b"")                                           # nothing of it is left behind
        self.assertEqual(link.query(":MODel").result(WAIT), "HDS2202S_LS")
        self.assertEqual(len(link.query(":DATa:WAVe:SCReen:CH1").result(WAIT)), 600)

    def test_header_longer_than_its_buffer_is_refused(self):
        link, sim = self.make()
        sim.wrong_length(651)
        with self.assertRaises(FrameError):
            link.query(":DATa:WAVe:SCReen:HEAD").result(WAIT)
        sim.wrong_length(0)
        with self.assertRaises(FrameError):
            link.query(":DATa:WAVe:SCReen:HEAD").result(WAIT)
        self.assertEqual(link.state, LinkState.CONNECTED)

    def test_short_frame_times_out_and_the_link_recovers(self):
        link, sim = self.make()
        sim.short_frames(1)
        with self.assertRaises(ReplyTimeout):
            link.query(":DATa:WAVe:SCReen:CH1").result(WAIT)
        self.assertEqual(sim.received[-2:], [b":DATa:WAVe:SCReen:CH1?", b"*IDN?"])   # drain, then the probe
        self.assertEqual(link.state, LinkState.CONNECTED)
        self.assertEqual(len(link.query(":DATa:WAVe:SCReen:CH1").result(WAIT)), 600)


class Reports(helpers.LinkCase):
    """The :DECode? report ends with the line `# end` (builds from 28859066 on): the link stops reading
    there. Reports of older builds have no end mark; for them it still waits for `text_gap` of silence."""

    GAP = 0.5                                                # the silence a report without end line costs

    def test_the_end_line_ends_the_read_at_once(self):
        link, sim = self.make(text_gap=self.GAP)             # the identity gate has read one report already
        t0 = time.perf_counter()
        for _ in range(3):
            text = link.query(":DECode").result(WAIT)
        self.assertLess(time.perf_counter() - t0, self.GAP)  # three reports in less than one silence gap
        self.assertEqual(text.splitlines()[-1], "# end")
        r = parsers.parse_decode_report(text)
        self.assertEqual((r.ended, r.proto, r.theme, r.lines), (True, "DMX", 0, ()))

    def test_a_report_without_it_still_ends_on_silence(self):
        link, sim = self.make(SimScope(report_end=False), text_gap=0.15)
        self.assertTrue(link.identity.patch)
        t0 = time.perf_counter()
        text = link.query(":DECode").result(WAIT)
        self.assertGreaterEqual(time.perf_counter() - t0, 0.15)
        r = parsers.parse_decode_report(text)
        self.assertEqual((r.ended, r.proto, r.theme, r.build), (False, "DMX", None, 28771234))
        self.assertNotIn("# end", text)

    def test_packet_lines_and_an_end_line_that_arrives_in_pieces(self):
        sim = SimScope()
        sim.packet_size = 3                                  # three bytes per read: `# end` never comes in one
        link, sim = self.make(sim, text_gap=self.GAP)
        link.set(":RUNNing", "STOP").result(WAIT)
        t0 = time.perf_counter()
        report = link.set(":DECode", "RUN").result(WAIT)     # resolves to the read-back, the report
        self.assertLess(time.perf_counter() - t0, self.GAP)
        r = parsers.parse_decode_report(report)
        self.assertEqual((r.ended, r.status, r.packets, len(r.lines)), (True, "ok", 2, 2))
        self.assertEqual(link.query(":MODel").result(WAIT), "HDS2202S_LS")

    def test_safe_mode_report(self):
        link, sim = self.make(SimScope(firmware="safe"), text_gap=self.GAP)
        t0 = time.perf_counter()
        r = parsers.parse_decode_report(link.query(":DECode").result(WAIT))
        self.assertLess(time.perf_counter() - t0, self.GAP)
        self.assertEqual((r.safe_mode, r.ended), (True, True))

    def test_what_follows_the_end_line_is_not_the_report(self):
        class Chatty(SimScope):                              # something else lands in the pipe behind the report
            together = False

            def _decode_query(self):
                super()._decode_query()
                if self.together:                            # ... in the same USB read as its last line
                    self._out(self.take() + b"18\n")
                else:
                    self._out(b"18\n")
        for together in (False, True):
            sim = Chatty()
            sim.together = together
            link, sim = self.make(sim, text_gap=0.05)
            text = link.query(":DECode").result(WAIT)
            self.assertEqual(text.splitlines()[-1], "# end", together)
            self.assertNotIn("18\n", text + "\n", together)
            self.assertEqual(link.query(":MODel").result(WAIT), "HDS2202S_LS", together)     # not "18"
            self.assertIn("dropped", self.log_text(), together)
            link.close()

    def test_a_line_that_only_begins_like_the_end_line_does_not_end_it(self):
        class Wordy(SimScope):
            def _decode_query(self):
                self._out(b"# proto=DMX status=ok packets=1 build=5\n# endless\n")
                self._out(b"# end of the first part\nlast line\n")
        link, sim = self.make(Wordy(), text_gap=0.05)
        text = link.query(":DECode").result(WAIT)
        self.assertEqual(text.splitlines()[1:], ["# endless", "# end of the first part", "last line"])
        self.assertFalse(parsers.parse_decode_report(text).ended)


class RemoteKeys(helpers.LinkCase):
    """:DECode KEY <n>: a key press through the patch; an arrow is one step (fw/decode_ui.c remote_key)."""

    def test_a_key_press_goes_out_once_and_resolves_to_the_report(self):
        link, sim = self.make()
        report = link.set(":DECode", "KEY 18").result(WAIT)                         # Run/Stop
        self.assertTrue(parsers.parse_decode_report(report).ended)
        self.assertEqual(sim.keys, [18])
        self.assertEqual(link.query(":RUNNing").result(WAIT), "STOP")
        self.assertEqual(sim.received[GATE:], [b":DECode KEY 18", b":DECode?", b":RUNNing?"])

    def test_queued_key_presses_all_go_out(self):
        link, sim = self.make(connect=False)
        last = [link.set(":DECode", "KEY 11"), link.set(":DECode", "KEY 11"), link.set(":DECode", "KEY 12"),
                link.set(":DECode", "KEY 11")][-1]
        link.connect()
        last.result(WAIT)
        self.assertEqual(sim.keys, [11, 11, 12, 11])

    def test_the_system_key_is_refused_before_anything_is_sent(self):
        """KEY 9 opens the System menu, where `Default setting` is the factory reset."""
        link, sim = self.make()
        for word in ("KEY 9", "KEY 09", "KEY 009"):
            for confirmed in (False, True):
                with self.assertRaisesRegex(BadArgument, "System.*factory reset", msg=word):
                    link.set(":DECode", word, confirmed=confirmed)
        self.assertEqual(sim.received[GATE:], [])
        self.assertEqual(sim.keys, [])

    def test_mode_and_auto_keys_need_a_confirmation(self):
        link, sim = self.make()
        for key in (5, 16):
            with self.assertRaises(ConfirmationRequired, msg=key):
                link.set(":DECode", f"KEY {key}")
        self.assertEqual(sim.keys, [])
        link.set(":DECode", "KEY 16", confirmed=True).result(WAIT)
        link.set(":DECode", "KEY 13").result(WAIT)                                  # an arrow needs none
        self.assertEqual(sim.keys, [16, 13])

    def test_a_key_makes_the_link_forget_what_it_knew(self):
        link, sim = self.make()
        self.assertEqual(link.set(":RUNNing", "STOP").result(WAIT), "STOP")
        link.set(":DECode", "KEY 18").result(WAIT)                                  # running again
        with self.assertRaisesRegex(PreconditionFailed, "not stopped"):
            link.query(":MEMory").result(WAIT)
        self.assertEqual(sim.received[-1], b":TRIGger:STATus?")
        self.assertNotIn(b":MEMory?", sim.received)


class PatchSettings(helpers.LinkCase):
    def test_theme_palette_and_generator_words(self):
        link, sim = self.make()
        self.assertEqual(parsers.parse_decode_report(link.set(":DECode", "THEme 3").result(WAIT)).theme, 3)
        link.set(":DECode", "COLour 5 F800").result(WAIT)
        self.assertEqual(sim.palette, {5: 0xF800})
        with self.assertRaises(ConfirmationRequired):
            link.set(":DECode", "GEN INV")
        link.set(":DECode", "GEN INV", confirmed=True).result(WAIT)
        self.assertEqual(sim.dec["gen"], "INV")
        self.assertEqual(parsers.parse_decode_report(link.set(":DECode", "STOP").result(WAIT)).status, "none")
        for bad in ("THEme 16", "COLour 2 F800", "COLour 5 f800", "GEN INVERT", "KEY 19"):
            with self.assertRaises(BadArgument, msg=bad):
                link.set(":DECode", bad, confirmed=True)

    def test_queued_palette_entries_collapse_per_index(self):
        link, sim = self.make(connect=False)
        last = [link.set(":DECode", "COLour 5 F800"), link.set(":DECode", "COLour 6 07E0"),
                link.set(":DECode", "COLour 5 0000"), link.set(":DECode", "THEme 1"), link.set(":DECode", "THEme 2")][-1]
        link.connect()
        last.result(WAIT)
        sent = [p for p in sim.received[GATE:] if not p.endswith(b"?")]
        self.assertEqual(sent, [b":DECode COLour 5 0000", b":DECode COLour 6 07E0", b":DECode THEme 2"])

    def test_both_channels_of_the_record(self):
        link, sim = self.make()
        self.assertEqual(link.set(":ACQuire:DEPMem", "8K").result(WAIT), "8K")
        link.set(":RUNNing", "STOP").result(WAIT)
        self.assertIsNone(link.set(":MEMory", "BOTH").result(WAIT))
        raw = link.query(":MEMory").result(WAIT)
        self.assertEqual(len(raw), 16000)                                           # a length the table knows now
        head = parsers.parse_head(link.query(":DATa:WAVe:SCReen:HEAD").result(WAIT))
        ch1, ch2 = parsers.parse_memory_both(raw, head)
        self.assertEqual((len(ch1.v), len(ch2.v)), (8000, 8000))
        link.set(":MEMory", "CH1").result(WAIT)
        single = link.query(":MEMory").result(WAIT)
        self.assertEqual(single, raw[0::2])
        self.assertEqual(sim.received.count(b":MEMory BOTH"), 1)

    def test_memory_sources_are_never_merged(self):
        """:MEMory CH2 also sets the decoder's source and BOTH does not: one must not replace the other."""
        link, sim = self.make(connect=False)
        last = [link.set(":MEMory", "CH2"), link.set(":MEMory", "BOTH")][-1]
        link.connect()
        last.result(WAIT)
        self.assertEqual(sim.received[GATE:], [b":MEMory CH2", b":MEMory BOTH"])
        self.assertEqual((sim.dec["src"], sim.dec["mem_both"]), (1, True))


class Preconditions(helpers.LinkCase):
    """Decision of 2026-12-01: the link itself refuses a command whose precondition does not hold,
    judged by what the scope last told it (header, status, read-backs), with an error in the Future."""

    def refused(self, future, sim, packet, text):
        with self.assertRaisesRegex(PreconditionFailed, text):
            future.result(WAIT)
        self.assertNotIn(packet, sim.received)

    def test_volts_per_division_only_on_a_channel_that_is_on(self):
        link, sim = self.make()
        self.assertEqual(link.set(":CH2:DISPlay", "OFF").result(WAIT), "OFF")       # the read-back is remembered
        self.refused(link.set(":CH2:SCALe", 2), sim, b":CH2:SCALe 2V", "CH2 is OFF")
        self.assertEqual(link.set(":CH1:SCALe", 2).result(WAIT), "2e+00")           # CH1: not known yet, so asked
        self.assertEqual(sim.received[GATE:], [b":CH2:DISPlay OFF", b":CH2:DISPlay?", b":CH1:DISPlay?", b":CH1:SCALe 2V",
                                               b":CH1:SCALe?"])
        self.assertEqual(link.set(":CH2:DISPlay", "ON").result(WAIT), "ON")
        self.assertEqual(link.set(":CH2:SCALe", 2).result(WAIT), "2e+00")
        self.assertEqual(sim.statuses, [])                                          # the scope refused nothing itself

    def test_the_last_header_tells_it(self):
        link, sim = self.make()
        sim.feed(b":CH2:DISPlay OFF")
        link.query(":DATa:WAVe:SCReen:HEAD").result(WAIT)                           # as the live view does all the time
        sent = len(sim.received)
        self.refused(link.set(":CH2:SCALe", 2), sim, b":CH2:SCALe 2V", "CH2 is OFF")
        self.assertEqual(link.set(":CH1:SCALe", 2).result(WAIT), "2e+00")
        self.refused(link.query(":MEMory"), sim, b":MEMory?", "not stopped")
        self.assertEqual(link.set(":ACQuire:DEPMem", "8K").result(WAIT), "8K")
        self.assertEqual(sim.received[sent:], [b":CH1:SCALe 2V", b":CH1:SCALe?", b":ACQuire:DEPMem 8K",
                                               b":ACQuire:DEPMem?"])                # no question had to be asked

    def test_what_it_knows_gets_old(self):
        link, sim = self.make(state_max_age=0.05)
        link.query(":DATa:WAVe:SCReen:HEAD").result(WAIT)
        sim.feed(b":CH1:DISPlay OFF")                                               # a key pressed on the scope
        time.sleep(0.06)
        self.refused(link.set(":CH1:SCALe", 2), sim, b":CH1:SCALe 2V", "CH1 is OFF")
        self.assertEqual(sim.received[-1], b":CH1:DISPlay?")                        # it asked again first

    def test_memory_depth_only_while_running(self):
        link, sim = self.make()
        self.assertEqual(link.set(":RUNNing", "STOP").result(WAIT), "STOP")
        self.refused(link.set(":ACQuire:DEPMem", "8K"), sim, b":ACQuire:DEPMem 8K", "stopped")
        self.assertEqual(link.set(":RUNNing", "RUN").result(WAIT), "RUN")
        self.assertEqual(link.set(":ACQuire:DEPMem", "8K").result(WAIT), "8K")
        self.assertEqual(sim.statuses, [])

    def test_deep_memory_only_when_stopped(self):
        link, sim = self.make()
        self.refused(link.query(":MEMory"), sim, b":MEMory?", "not stopped")
        self.assertEqual(sim.received[-1], b":TRIGger:STATus?")                     # how it found out
        link.set(":TRIGger:SWEep", "SINGle").result(WAIT)
        status = ""
        while status != "STOP":                                                     # as an app waits for the shot
            status = link.query(":TRIGger:STATus").result(WAIT)
        sent = len(sim.received)
        self.assertEqual(len(link.query(":MEMory").result(WAIT)), 4000)
        self.assertEqual(sim.received[sent:], [b":MEMory?"])

    def test_multimeter_commands_only_in_multimeter_mode(self):
        link, sim = self.make()
        self.refused(link.query(":DMM:MEAS"), sim, b":DMM:MEAS?", "mode OSC")
        self.refused(link.set(":DMM:CONFigure", "RESistance"), sim, b":DMM:CONFigure RESistance", "mode OSC")
        self.assertEqual(sim.received[GATE:], [b":MODe?"])                          # asked once, then known
        self.assertEqual(link.set(":MODe", "DMM", confirmed=True).result(WAIT), "DMM")
        self.assertEqual(link.set(":DMM:CONFigure", "RESistance").result(WAIT), "RESistance")
        self.assertEqual(link.query(":DMM:MEAS").result(WAIT), "9.9800e+03")
        self.assertEqual(link.set(":MODe", "OSC", confirmed=True).result(WAIT), "OSC")
        self.refused(link.set(":DMM:HOLD", "ON"), sim, b":DMM:HOLD ON", "mode OSC")

    def test_a_set_that_may_change_the_state_makes_it_forget(self):
        link, sim = self.make()
        self.assertEqual(link.set(":RUNNing", "STOP").result(WAIT), "STOP")
        link.set(":PRACTISE:KEYSET", 18).result(WAIT)                               # the Run/Stop key: running again
        self.refused(link.query(":MEMory"), sim, b":MEMory?", "not stopped")
        self.assertEqual(sim.received[-1], b":TRIGger:STATus?")

    def test_when_the_state_cannot_be_read_the_command_stays_unsent(self):
        link, sim = self.make()
        sim.drop_replies(1)
        future = link.set(":CH1:SCALe", 2)
        with self.assertRaises(ReplyTimeout) as caught:
            future.result(WAIT)
        self.assertFalse(caught.exception.sent)
        self.assertEqual(sim.received[GATE:], [b":CH1:DISPlay?", b"*IDN?"])
        self.assertEqual(link.set(":CH1:SCALe", 2).result(WAIT), "2e+00")

    def test_polls_are_checked_too(self):
        link, sim = self.make()
        seen = []
        link.poll(":DMM:MEAS", 0.0, lambda path, value, error: seen.append(error))
        self.wait_for(lambda: len(seen) >= 3, "three polls")
        self.assertTrue(all(isinstance(e, PreconditionFailed) for e in seen))
        self.assertNotIn(b":DMM:MEAS?", sim.received)


class RealTiming(helpers.LinkCase):
    """The link at its real settings against the simulator at the scope's measured pace."""

    def test_a_query_costs_one_main_loop_pass(self):
        link, sim = self.make(SimScope(realistic=True), time_scale=1.0, text_gap=0.05, min_gap=0.010, drain_quiet=0.005)
        t0 = time.perf_counter()
        for _ in range(5):
            self.assertEqual(link.query(":TRIGger:STATus").result(WAIT), "TRIG")
        per_query = (time.perf_counter() - t0) / 5
        self.assertGreaterEqual(per_query, 0.026)
        self.assertLess(per_query, 0.15)
        self.assertEqual(len(link.query(":DATa:WAVe:SCReen:CH1").result(WAIT)), 600)
        link.set(":RUNNing", "STOP").result(WAIT)
        self.assertEqual(len(link.query(":MEMory").result(WAIT)), 4000)

    def test_restart_and_connect_again(self):
        sim = SimScope(realistic=True, firmware="safe", speed=20)                   # back after 150 ms
        link, _ = self.make(sim, time_scale=1.0, text_gap=0.02)
        self.assertEqual(link.identity.firmware.value, "safe mode")
        link.set(":DECode", "REBOOT", confirmed=True).result(WAIT)
        self.assertEqual(link.state, LinkState.RESTARTING)
        self.wait_for(lambda: not sim.gone, "the scope to come back")
        link2, _ = self.make(sim, time_scale=1.0, text_gap=0.02)                    # a new link, as Connect does
        self.assertEqual(link2.identity.firmware.value, "patched")


class Timeouts(helpers.LinkCase):
    def test_one_lost_reply_probe_answers_link_stays_up(self):
        events = []
        link, sim = self.make(listener=events.append)
        sim.drop_replies(1)
        t0 = time.perf_counter()
        with self.assertRaises(ReplyTimeout):
            link.query(":MODel").result(WAIT)
        self.assertGreaterEqual(time.perf_counter() - t0, 0.03)                    # 1 s line timeout x 0.03
        self.assertEqual(sim.received[-2:], [b":MODel?", b"*IDN?"])
        self.assertEqual(link.state, LinkState.CONNECTED)
        self.assertEqual([e.state for e in events], [LinkState.CONNECTING, LinkState.CONNECTED])
        self.assertEqual(link.query(":MODel").result(WAIT), "HDS2202S_LS")

    def test_silent_scope_link_lost_all_traffic_stops(self):
        events = []
        link, sim = self.make(listener=events.append)
        sim.go_silent()
        first = link.query(":MODel")
        queued = [link.set(":CH1:COUPling", "AC"), link.query(":CH1:SCALe")]
        with self.assertRaises(LinkLost):
            first.result(WAIT)
        for f in queued:
            with self.assertRaises(LinkLost):
                f.result(WAIT)
        self.assertEqual(link.state, LinkState.LOST)
        self.assertEqual(events[-1].state, LinkState.LOST)
        self.assertEqual(sim.received[GATE:], [b":MODel?", b"*IDN?"])              # the command, one probe, nothing more
        for f in (link.query(":MODel"), link.set(":CH1:COUPling", "DC")):
            with self.assertRaises(LinkLost):
                f.result(WAIT)
        time.sleep(0.1)
        self.assertEqual(len(sim.received), GATE + 2)

    def test_a_setter_is_never_sent_twice(self):
        link, sim = self.make()
        sim.drop_replies(1)                                                         # the read-back gets no answer
        f = link.set(":CH1:COUPling", "AC")
        with self.assertRaises(ReplyTimeout) as caught:
            f.result(WAIT)
        self.assertTrue(caught.exception.sent)
        self.assertEqual(sim.received[GATE:], [b":CH1:COUPling AC", b":CH1:COUPling?", b"*IDN?"])
        self.assertEqual(link.query(":CH1:COUPling").result(WAIT), "AC")           # it did arrive the first time

    def test_a_setter_into_a_dead_scope_is_sent_once(self):
        link, sim = self.make()
        sim.go_silent()
        with self.assertRaises(LinkLost):
            link.set(":RUNNing", "STOP").result(WAIT)
        self.assertEqual(sim.received.count(b":RUNNing STOP"), 1)
        self.assertEqual(sim.received[GATE:], [b":RUNNing STOP", b":RUNNing?", b"*IDN?"])

    def test_device_leaves_the_bus(self):
        events = []
        link, sim = self.make(listener=events.append)
        sim.disappear()
        with self.assertRaises(LinkLost):
            link.query(":MODel").result(WAIT)
        self.assertEqual(link.state, LinkState.LOST)
        self.assertEqual(events[-1].state, LinkState.LOST)

    def test_a_crash_is_noticed_as_a_lost_link(self):
        """What the app sees if the scope ever did switch off: silence, then LOST."""
        link, sim = self.make()
        sim.feed(b":MEAS?")                                                         # behind the link's back
        self.assertEqual(len(sim.crashes), 1)
        with self.assertRaises(LinkLost):
            link.query(":MODel").result(WAIT)

    def test_restart_commands_end_the_session_without_read_back(self):
        events = []
        link, sim = self.make(listener=events.append)
        self.assertIsNone(link.set(":DECode", "UPDATE 30", confirmed=True).result(WAIT))
        self.assertEqual((sim.updates_armed, sim.update_delay), (1, 30))
        self.assertEqual(sim.received[GATE:], [b":DECode UPDATE 30"])
        self.assertEqual(link.state, LinkState.RESTARTING)
        self.assertEqual(events[-1].state, LinkState.RESTARTING)
        with self.assertRaises(LinkLost):
            link.query(":MODel").result(WAIT)


class Coalescing(helpers.LinkCase):
    def test_queued_sets_to_one_path_collapse_to_the_latest(self):
        link, sim = self.make(connect=False)                                        # nothing runs before connect()
        futures = [link.set(":CH1:OFFSet", v) for v in (1, 2, 3)]
        other = link.set(":CH2:OFFSet", -1)
        futures.append(link.set(":CH1:OFFSet", 2.5))
        link.connect()
        self.assertEqual([f.result(WAIT) for f in futures], ["2.48"] * 4)           # all see the final read-back
        self.assertEqual(other.result(WAIT), "-1.00")
        self.assertEqual(sim.received[GATE:], [b":CH1:OFFSet 2.50", b":CH1:OFFSet?", b":CH2:OFFSet -1.00",
                                               b":CH2:OFFSet?"])

    def test_a_set_that_already_went_out_is_not_replaced(self):
        link, sim = self.make()
        self.assertEqual(link.set(":CH1:OFFSet", 1).result(WAIT), "1.00")
        self.assertEqual(link.set(":CH1:OFFSet", 2).result(WAIT), "2.00")
        self.assertEqual(sim.received[GATE:], [b":CH1:OFFSet 1.00", b":CH1:OFFSet?", b":CH1:OFFSet 2.00",
                                               b":CH1:OFFSet?"])

    def test_key_presses_and_decoder_actions_are_never_merged(self):
        link, sim = self.make(connect=False)
        last = [link.set(":PRACTISE:KEYSET", 18), link.set(":PRACTISE:KEYSET", 18),
                link.set(":DECode", "PROTO UART"), link.set(":DECode", "HUNT"), link.set(":DECode", "PROTO LIN"),
                link.set(":DECode", "STOP"), link.set(":DECode", "LEARN"), link.set(":DECode", "LEARN")][-1]
        link.connect()
        last.result(WAIT)
        sent = [p for p in sim.received[GATE:] if not p.endswith(b"?")]
        self.assertEqual(sent, [b":PRACTISE:KEYSET 18", b":PRACTISE:KEYSET 18", b":DECode PROTO LIN", b":DECode HUNT",
                                b":DECode STOP", b":DECode LEARN", b":DECode LEARN"])

    def test_an_unconfirmed_caution_value_cannot_ride_on_a_confirmed_one(self):
        link, sim = self.make(connect=False)
        link.set(":CHANnel", "OFF")
        with self.assertRaises(ConfirmationRequired):
            link.set(":CHANnel", "ON")
        f = link.set(":CHANnel", "OFF")
        link.connect()
        self.assertEqual(f.result(WAIT), "OFF")
        self.assertNotIn(b":CHANnel ON", sim.received)


class Polling(helpers.LinkCase):
    def test_poll_pause_resume_cancel(self):
        link, sim = self.make()
        seen = []
        handle = link.poll(":TRIGger:STATus", 0.0, lambda path, value, error: seen.append((path, value, error)))
        self.wait_for(lambda: len(seen) >= 5, "five polls")
        self.assertEqual(seen[0], (":TRIGger:STATus", "TRIG", None))
        self.assertFalse(link.polling_paused)
        link.pause_polling()
        self.assertTrue(link.polling_paused)
        self.assertEqual(link.query(":MODel").result(WAIT), "HDS2202S_LS")         # direct requests still run;
        count, packets = len(seen), len(sim.received)                              # a poll in flight ended before it
        time.sleep(0.1)
        self.assertEqual((len(seen), len(sim.received)), (count, packets))          # silence while paused
        link.resume_polling()
        self.wait_for(lambda: len(seen) >= count + 3, "polls after resume")
        handle.cancel()
        link.query(":MODel").result(WAIT)
        count = len(seen)
        time.sleep(0.1)
        self.assertEqual(len(seen), count)

    def test_requests_go_before_polls_and_intervals_are_kept(self):
        link, sim = self.make()
        stamps = []
        link.poll(":RUNNing", 0.05, lambda path, value, error: stamps.append(time.perf_counter()))
        self.wait_for(lambda: len(stamps) >= 4, "four polls")
        gaps = [b - a for a, b in zip(stamps, stamps[1:])]
        self.assertGreaterEqual(min(gaps), 0.045)
        self.assertEqual(link.query(":MODel").result(WAIT), "HDS2202S_LS")

    def test_a_poll_error_reaches_the_callback(self):
        link, sim = self.make()
        seen = []
        sim.drop_replies(1)
        link.poll(":RUNNing", 0.0, lambda path, value, error: seen.append((value, error)))
        self.wait_for(lambda: len(seen) >= 2, "two polls")
        self.assertIsNone(seen[0][0])
        self.assertIsInstance(seen[0][1], ReplyTimeout)
        self.assertEqual(seen[1], ("RUN", None))

    def test_polling_stops_when_the_link_is_lost(self):
        link, sim = self.make()
        seen = []
        link.poll(":RUNNing", 0.0, lambda path, value, error: seen.append(error))
        self.wait_for(lambda: len(seen) >= 2, "two polls")
        sim.go_silent()
        self.wait_for(lambda: link.state is LinkState.LOST, "lost")
        packets = len(sim.received)
        time.sleep(0.1)
        self.assertEqual(len(sim.received), packets)
        self.assertIsInstance(seen[-1], LinkLost)

    def test_a_callback_that_raises_does_not_stop_the_worker(self):
        link, sim = self.make()
        link.poll(":RUNNing", 0.0, lambda path, value, error: 1 / 0)
        time.sleep(0.05)
        self.assertEqual(link.query(":MODel").result(WAIT), "HDS2202S_LS")


class Log(helpers.LinkCase):
    def test_every_command_and_reply_is_logged_with_a_time_stamp(self):
        link, sim = self.make()
        link.set(":CH1:COUPling", "AC").result(WAIT)
        link.query(":DATa:WAVe:SCReen:CH1").result(WAIT)
        sim.drop_replies(1)
        with self.assertRaises(ReplyTimeout):
            link.query(":MODel").result(WAIT)
        link.close()
        lines = self.log_text().splitlines()
        stamp = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3} ")
        for line in lines:
            self.assertRegex(line, stamp)
        body = [stamp.sub("", line) for line in lines]
        for expected in ("> *IDN?", "< OWON,HDS2202S,SIM00001,V2.5.1", "> :CH1:COUPling AC", "> :CH1:COUPling?", "< AC",
                         "> :DATa:WAVe:SCReen:CH1?", "> :MODel?"):
            self.assertIn(expected, body)
        self.assertTrue(any(line.startswith("< [600 bytes]") for line in body), body)
        self.assertTrue(any("timeout" in line for line in body))
        self.assertTrue(any("connected" in line for line in body))
        self.assertLess(max(len(line) for line in lines), 400)                      # frames are summarised

    def test_the_log_is_appended_to(self):
        link, sim = self.make()
        link.close()
        first = self.log_text()
        link2, _, _ = helpers.fast_link(log_path=self.log_path)
        link2.close()
        self.assertTrue(self.log_text().startswith(first))
        self.assertGreater(len(self.log_text()), len(first))


class Closing(helpers.LinkCase):
    def test_close(self):
        events = []
        link, sim = self.make(listener=events.append)
        link.close()
        link.close()
        self.assertEqual(link.state, LinkState.CLOSED)
        self.assertEqual(events[-1].state, LinkState.CLOSED)
        for f in (link.query(":MODel"), link.set(":CH1:COUPling", "AC")):
            with self.assertRaises(LinkClosed):
                f.result(WAIT)
        self.assertEqual(len(sim.received), GATE)

    def test_close_fails_what_is_still_queued(self):
        link, sim = self.make(connect=False)
        f = link.query(":MODel")
        link.close()
        with self.assertRaises(LinkClosed):
            f.result(WAIT)
        self.assertEqual(sim.received, [])

    def test_close_after_a_queued_request_was_cancelled(self):
        """A caller may cancel() a request while it waits in the queue; close() must still fail the others, release
        the device, say CLOSED and close its log."""
        events = []
        link, sim = self.make(connect=False, listener=events.append)
        first, cancelled, last = link.query(":MODel"), link.query(":CH1:OFFSet"), link.query(":DECode")
        self.assertTrue(cancelled.cancel())
        link.close()
        self.assertTrue(cancelled.cancelled())
        for f in (first, last):
            with self.assertRaises(LinkClosed):
                f.result(WAIT)
        self.assertEqual((link.state, events[-1].state), (LinkState.CLOSED, LinkState.CLOSED))
        self.assertTrue(link._transport.closed and link._log_file.closed)
        self.assertEqual(sim.received, [])

    def test_a_lost_link_after_a_queued_request_was_cancelled(self):
        """The same when the scope stops answering: the queued requests behind the one that timed out fail with
        LinkLost, the cancelled one stays cancelled, and the listeners hear LOST."""
        events = []
        link, sim = self.make(listener=events.append, time_scale=0.3)
        sim.go_silent()
        sent, cancelled, last = link.query(":MODel"), link.query(":CH1:OFFSet"), link.query(":DECode")
        self.assertTrue(cancelled.cancel(), "the request had left the queue already")
        for f in (sent, last):
            with self.assertRaises(LinkLost):
                f.result(WAIT)
        self.assertTrue(cancelled.cancelled())
        self.wait_for(lambda: events and events[-1].state is LinkState.LOST, "the LOST event")
        self.assertNotIn("worker failed", self.log_text())

    def test_subscribe_and_unsubscribe(self):
        link, sim = self.make()
        seen = []
        unsubscribe = link.subscribe(seen.append)
        sim.go_silent()
        with self.assertRaises(LinkLost):
            link.query(":MODel").result(WAIT)
        self.assertEqual([e.state for e in seen], [LinkState.LOST])
        unsubscribe()
        link.close()
        self.assertEqual([e.state for e in seen], [LinkState.LOST])


if __name__ == "__main__":
    unittest.main()


class SlowModeSwitch(helpers.LinkCase):
    """A switch of the device mode leaves the scope deaf for a while: measured 2026-12-07 (analysis/
    app_2026-12-07/mode_switch_timing_2026-12-07.txt) 0.35 s mostly, 4.75 s the first time back from generator mode, where two
    questions sent meanwhile were never answered and the third one 1.4 s late. The app took that for a failed switch
    and a lost link (the user's screenshot: "The switch to oscilloscope mode failed: ... no answer to the read-back").
    The read-back now asks again until it is answered, up to the table's readback_wait (15 s for :MODe), drops what
    comes late, and the link stays up. The simulator's busy times are real seconds; the link's waits are scaled by
    0.03 (its 1 s question is 30 ms, its 15 s are 0.45 s)."""

    def test_a_slow_switch_is_read_back_and_the_link_stays(self):
        link, sim = self.make()
        sim.mode_busy = 0.12                                         # four of the link's questions go unanswered
        self.assertEqual(link.set(":MODe", "AG", confirmed=True).result(WAIT), "AG")
        self.assertEqual(link.state, LinkState.CONNECTED)
        self.assertGreaterEqual(sim.received.count(b":MODe?"), 2)
        self.assertNotIn(b"*IDN?", sim.received[GATE + 1:])          # no probe: nothing was taken for lost
        self.assertEqual(link.query(":MODe").result(WAIT), "AG")

    def test_a_late_answer_is_not_taken_for_the_next_reply(self):
        link, sim = self.make()
        sim.mode_busy, sim.mode_busy_late = 0.12, 0.06               # questions in its last 60 ms are answered at its end
        self.assertEqual(link.set(":MODe", "DMM", confirmed=True).result(WAIT), "DMM")
        self.assertEqual(link.query("*IDN").result(WAIT).split(",")[0], "OWON")   # its own answer, not a stray "DMM"
        self.assertEqual(sim.pending_bytes(), 0)

    def test_a_switch_that_is_never_answered_still_fails(self):
        link, sim = self.make()
        sim.mode_busy = 2.0                                          # longer than the 15 s (0.45 s here) it waits
        with self.assertRaises((ReplyTimeout, LinkLost)) as raised:
            link.set(":MODe", "AG", confirmed=True).result(WAIT)
        self.assertIn("no answer to the read-back", str(raised.exception))
