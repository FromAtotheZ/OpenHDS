"""`:DECode? L`, the scope's own packet log (fw/decode_ui.c plog_report, builds from 28915367 on).

The first reply below is what the real scope gave on 2026-12-01 (build 28915367, the generator's DMX
frame decoded twice); the others follow fw/packets.c plog_summary / plog_result."""
import unittest

import helpers
from helpers import WAIT
from scopelink import SimScope, gate, parsers, table
from scopelink.errors import BadArgument, GateError, NotAllowed
from scopelink.parsers import ParseError
from scopelink.sim import PLOG_BUILD
from scopelink.table import TABLE, build_query, build_set

REAL = ("# log packets=4 bad=1 kept=4 sent=4\n"
        "1 2.677 ok raw 174 bytes\n"
        "2 2.677 ok DMX 180 slots, start 00\n"
        "3 6.546 framing:61 raw 173 bytes\n"
        "4 6.546 ok DMX 180 slots, start 00\n"
        "# end\n")


class PacketLogReply(unittest.TestCase):
    def test_the_reply_of_the_real_scope(self):
        log = parsers.parse_packet_log(REAL)
        self.assertEqual((log.packets, log.bad, log.kept, log.sent), (4, 1, 4, 4))
        self.assertEqual(len(log.rows), 4)
        first, third = log.rows[0], log.rows[2]
        self.assertEqual((first.number, first.seconds, first.result, first.count, first.text),
                         (1, 2.677, "ok", None, "raw 174 bytes"))
        self.assertEqual((third.number, third.seconds, third.result, third.count, third.text),
                         (3, 6.546, "framing", 61, "raw 173 bytes"))
        self.assertEqual(log.rows[1].text, "DMX 180 slots, start 00")
        self.assertEqual([r.bad for r in log.rows], [False, False, True, False])

    def test_bytes_and_crlf(self):
        log = parsers.parse_packet_log(REAL.replace("\n", "\r\n").encode("ascii"))
        self.assertEqual(len(log.rows), 4)

    def test_every_result_word(self):
        text = ("# log packets=70000 bad=2 kept=5 sent=5\n"
                "65534 100.001 ok RDM GET DEVICE_INFO\n"
                "65535 100.250 checksum RDM ACK, 24 bytes\n"
                "0 101.000 cut RDM discovery reply\n"
                "1 101.500 unsure:3 SC 17, 24 slots\n"
                "2 3600.042 framing:255 UART 12 bytes\n"
                "# end\n")
        log = parsers.parse_packet_log(text)
        self.assertEqual(log.packets, 70000)
        self.assertEqual([(r.result, r.count) for r in log.rows],
                         [("ok", None), ("checksum", None), ("cut", None), ("unsure", 3), ("framing", 255)])
        self.assertEqual([r.bad for r in log.rows], [False, True, False, False, True])
        self.assertEqual([r.number for r in log.rows], [65534, 65535, 0, 1, 2])
        self.assertEqual(log.rows[4].seconds, 3600.042)

    def test_an_empty_log(self):
        log = parsers.parse_packet_log("# log packets=0 bad=0 kept=0 sent=0\n# end\n")
        self.assertEqual((log.packets, log.kept, log.rows), (0, 0, ()))

    def test_more_kept_than_sent(self):
        log = parsers.parse_packet_log("# log packets=300 bad=0 kept=128 sent=1\n300 9.000 ok raw 1 bytes\n# end\n")
        self.assertEqual((log.kept, log.sent, len(log.rows)), (128, 1, 1))

    def test_what_is_no_packet_log(self):
        for text in ("", None, 5, "# proto=DMX build=28911036\n# end\n",          # a build from before the query
                     "# safe mode: patch off until power-off build=28915367\n# end\n",
                     "# dmm fn=DCV\n# end\n", "# log\n# end\n", "# log packets=x bad=0 kept=0 sent=0\n# end\n"):
            with self.assertRaises(ParseError, msg=repr(text)):
                parsers.parse_packet_log(text)

    def test_a_reply_that_was_cut_short(self):
        for text in (REAL.replace("# end\n", ""),                                  # no closing line
                     REAL.replace("4 6.546 ok DMX 180 slots, start 00\n", ""),      # a line short of sent=
                     REAL.replace("3 6.546 framing:61", "3 6.546 broken")):         # a line that is none
            with self.assertRaises(ParseError, msg=repr(text)):
                parsers.parse_packet_log(text)


def ask(sim, data):
    sim.feed(data)
    return sim.take().decode("ascii")


class TheCommands(unittest.TestCase):
    def test_the_query_and_the_clear_are_in_the_table(self):
        command = build_query(":DECode", "L")
        self.assertEqual((command.data, command.kind, command.arg), (b":DECode? L", table.QUERY, "L"))
        self.assertFalse(command.caution or command.final)
        self.assertEqual(TABLE[":DECode"].query_args[:6], ("M", "L", "T", "S", "C", "R"))   # C, R: tests/test_caps.py
        clear = build_set(":DECode", "LOG CLEAR")
        self.assertEqual(clear.data, b":DECode LOG CLEAR")
        self.assertFalse(clear.caution or clear.final)
        self.assertEqual(gate.check(b":DECode? L"), (":DECode", table.QUERY, "L"))
        self.assertEqual(gate.check(b":DECode LOG CLEAR"), (":DECode", table.SET, "LOG CLEAR"))

    def test_no_other_spelling(self):
        for text in ("l", "LOG", "L 1", "LL"):
            with self.assertRaises((NotAllowed, BadArgument, GateError), msg=text):
                build_query(":DECode", text)
        for word in ("LOG clear", "LOG CLEAR 1", "LOG C", "LOG"):
            with self.assertRaises(BadArgument, msg=word):
                build_set(":DECode", word)


class Simulator(unittest.TestCase):
    """SimScope(build >= 28915367) keeps a packet log as fw/decode_ui.c does."""

    def setUp(self):
        self.sim = SimScope(build=PLOG_BUILD)

    def tearDown(self):
        self.assertEqual(self.sim.crashes, [])
        self.assertEqual(self.sim.rejected, [])

    def log(self):
        return parsers.parse_packet_log(ask(self.sim, b":DECode? L"))

    def decode(self):
        self.sim.feed(b":RUNNing STOP")
        self.sim.feed(b":DECode RUN")

    def test_the_build_that_first_has_it(self):
        self.assertEqual(PLOG_BUILD, 28915367)

    def test_empty_at_first(self):
        self.assertEqual(ask(self.sim, b":DECode? L"), "# log packets=0 bad=0 kept=0 sent=0\n# end\n")

    def test_a_decode_logs_its_packets(self):
        self.decode()
        log = self.log()
        self.assertEqual((log.packets, log.kept, log.sent), (2, 2, 2))
        self.assertEqual([r.number for r in log.rows], [1, 2])
        self.assertTrue(log.rows[0].text.startswith("RDM GET"))
        self.assertTrue(log.rows[1].text.startswith("DMX 513 slots"))
        self.sim.feed(b":DECode RUN")                                   # the same capture again: logged again
        self.assertEqual([r.number for r in self.log().rows], [1, 2, 3, 4])

    def test_a_decode_that_finds_nothing_logs_nothing(self):
        self.sim.decode_status = "no-packet"
        self.decode()
        self.assertEqual(self.log().packets, 0)

    def test_the_ring_keeps_128_and_the_reply_what_fits(self):
        for _ in range(70):
            self.sim.feed(b":RUNNing STOP")
            self.sim.feed(b":DECode RUN")
        log = self.log()
        self.assertEqual((log.packets, log.kept), (140, 128))
        self.assertEqual(log.rows[-1].number, 140)
        self.assertEqual(log.sent, len(log.rows))
        self.assertLessEqual(len(log.text), 4400)

    def test_clear(self):
        self.decode()
        self.sim.feed(b":DECode LOG ON")
        self.sim.feed(b":DECode LOG CLEAR")
        self.assertEqual(self.log().packets, 0)
        self.assertTrue(self.sim.dec["logging"], "LOG CLEAR switched the file log off")

    def test_an_older_build_answers_with_its_report_and_reads_clear_as_off(self):
        sim = SimScope(build=28911036)
        text = ask(sim, b":DECode? L")
        self.assertTrue(text.startswith("# proto="), text)
        with self.assertRaises(ParseError):
            parsers.parse_packet_log(text)
        sim.feed(b":DECode LOG ON")
        sim.feed(b":DECode LOG CLEAR")
        self.assertFalse(sim.dec["logging"])

    def test_safe_mode(self):
        sim = SimScope(firmware="safe", build=PLOG_BUILD)
        self.assertTrue(ask(sim, b":DECode? L").startswith("# safe mode"))

    def test_a_restart_empties_it(self):
        self.decode()
        self.sim.restart()
        self.assertEqual(self.log().packets, 0)


class OverTheLink(unittest.TestCase):
    def test_query_and_clear(self):
        sim = SimScope(build=PLOG_BUILD)
        link, sim, log_path = helpers.fast_link(sim)
        self.addCleanup(helpers._remove, log_path)
        self.addCleanup(link.close)
        link.set(":RUNNing", "STOP").result(WAIT)
        link.set(":DECode", "RUN").result(WAIT)
        log = parsers.parse_packet_log(link.query(":DECode", "L").result(WAIT))
        self.assertEqual(log.packets, 2)
        link.set(":DECode", "LOG CLEAR").result(WAIT)
        self.assertEqual(parsers.parse_packet_log(link.query(":DECode", "L").result(WAIT)).packets, 0)
        self.assertEqual(sim.crashes, [])


if __name__ == "__main__":
    unittest.main()
