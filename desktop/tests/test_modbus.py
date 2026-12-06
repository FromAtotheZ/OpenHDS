"""Modbus RTU: frames split on a silence of 3.5 characters (1.75 ms above 19200 bit/s), the CRC-16,
function and exception names, request / reply pairing, the format found by itself - on made-up
signals only (every address and value here is invented) - and the same in the app: the decoder
mode, the simulator's records, the hunt."""
import unittest

import numpy as np

import scopedecode
from scopedecode import ByteFlag, modbus
from scopeapp import app as appmod, hunt, protocols, rows, simproto, synthproto as sp
from scopeapp.analysis import analyse
from scopeapp.capture import Capture
from scopeapp.decoding import DecoderSettings

RATE = 200_000
READ = sp.modbus_frame(0x11, 0x03, bytes.fromhex("006B0003"))              # read 3 holding registers from 107
ANSWER = sp.modbus_frame(0x11, 0x03, bytes.fromhex("06022B00000064"))       # ... and the three values


def decode(frames, baud=19_200, rate=RATE, fmt="8E1", read_as="auto", **kw):
    levels = sp.modbus(frames, rate / baud, fmt=fmt, **kw)
    return scopedecode.decode_modbus(sp.codes(levels), rate, baud=baud, fmt=read_as)


class Crc(unittest.TestCase):
    def test_the_known_examples(self):
        self.assertEqual(modbus.crc16(bytes.fromhex("01030000000A")), 0xCDC5)        # sent as C5 CD
        self.assertEqual(modbus.crc16(bytes.fromhex("1103006B0003")), 0x8776)        # sent as 76 87
        self.assertEqual(READ, bytes.fromhex("1103006B00037687"))
        self.assertEqual(modbus.crc16(READ), 0)                     # a whole frame leaves nothing over
        self.assertEqual(sp.modbus_crc(b"\x01\x02"), modbus.crc16(b"\x01\x02"))


class Frames(unittest.TestCase):
    def test_request_and_reply(self):
        request, reply = decode([READ, ANSWER])
        self.assertEqual((request.protocol, request.title, request.data), ("Modbus", "Modbus request", READ))
        self.assertEqual(request.summary, "to 17 · Read Holding Registers (03) · 3 registers from 107 (006B)")
        self.assertEqual((reply.title, reply.data), ("Modbus reply", ANSWER))
        self.assertEqual(reply.summary, "from 17 · Read Holding Registers (03) · 6 bytes: 02 2B 00 00 00 64")
        self.assertEqual((request.errors, reply.errors), ((), ()))
        self.assertTrue(request.complete and reply.complete)
        self.assertFalse(request.refused or reply.refused)
        self.assertEqual([f.text for f in request.fields],
                         ["Address 17", "Read Holding Registers", "Start 107", "Quantity 3", "CRC ok"])
        self.assertEqual([f.text for f in reply.fields], ["Address 17", "Read Holding Registers", "Byte count 6",
                                                          "Data, 6 bytes", "CRC ok"])
        self.assertEqual(dict(request.details)["Reply"], "packet 2, 2.29 ms after the request")
        self.assertEqual(dict(reply.details)["Request"], "packet 1, answered after 2.29 ms")
        self.assertEqual(dict(request.details)["Format"], "8E1 (found by its CRC) at 19,200 baud")
        self.assertEqual(round(request.bit_rate), 19_200)

    def test_frames_split_on_three_and_a_half_characters(self):
        frames = [READ, ANSWER, READ]
        self.assertEqual(len(decode(frames, gaps=[3.6, 3.6])), 3)
        damaged = sp.modbus_frame(0x11, 0x03, bytes.fromhex("006B0003"), bad_crc=True)
        joined, = decode([damaged, ANSWER], gaps=[2.0])             # a pause of 2 characters is inside a frame
        self.assertEqual(joined.data, damaged + ANSWER)
        self.assertEqual(joined.errors, ("CRC bad",))
        self.assertIn("2.0 characters", dict(joined.details)["Gaps"])
        tight, = decode(frames[:2], gaps=[1.0])                     # 1 character: inside the frame, CRC or not
        self.assertEqual(tight.errors, ("CRC bad",))

    def test_a_right_crc_ends_a_frame_at_one_and_a_half_characters(self):
        """A reply sent sooner than the standard allows: the request's CRC says where it ended."""
        request, reply = decode([READ, ANSWER], gaps=[2.0])
        self.assertEqual((request.title, reply.title, request.errors, reply.errors),
                         ("Modbus request", "Modbus reply", (), ()))
        self.assertEqual(dict(reply.details)["Silence"],
                         "2.0 characters in front of it: less than the 3.5 the standard asks for between frames")
        self.assertNotIn("Silence", dict(request.details))

    def test_above_19200_the_silence_is_1_75_ms(self):
        baud, rate = 115_200, 1_000_000
        two = decode([READ, ANSWER], baud=baud, rate=rate, gaps=[19.0], lead_chars=20, tail_chars=20)         # 1.81 ms
        self.assertEqual([p.title for p in two], ["Modbus request", "Modbus reply"])
        one = decode([READ, ANSWER], baud=baud, rate=rate, gaps=[6.0], lead_chars=20, tail_chars=20)      # 0.57 ms: one frame
        self.assertEqual(len(one), 1)
        self.assertEqual(one[0].errors, ("CRC bad",))
        early = decode([READ, ANSWER], baud=baud, rate=rate, gaps=[10.5], lead_chars=20, tail_chars=20)   # 1.00 ms
        self.assertEqual([p.title for p in early], ["Modbus request", "Modbus reply"])
        self.assertRegex(dict(early[1].details)["Silence"], r"^1\.0\d ms in front of it")

    def test_a_first_frame_with_a_right_crc_is_whole(self):
        request, reply = decode([READ, ANSWER], baud=115_200, rate=1_000_000, gaps=[20.0], lead_chars=1, tail_chars=20)
        self.assertEqual((request.title, request.complete), ("Modbus request", True))
        self.assertEqual(dict(request.details)["Reply"].split(",")[0], "packet 2")

    def test_a_bad_frame_long_before_the_end_of_the_record_is_bad(self):
        bad = sp.modbus_frame(0x11, 0x03, bytes.fromhex("006B0003"), bad_crc=True)
        spb = RATE / 19_200
        levels = sp.modbus([bad, READ], spb, gaps=[10.0], tail_chars=0)
        start = int((4 * 11 + 8 * 11 + 10 * 11) * spb)               # the start bit of the second frame
        p, = scopedecode.decode_modbus(sp.codes(levels[:start + 3]), RATE, baud=19_200)
        self.assertEqual((p.errors, p.complete), (("CRC bad",), True))

    def test_exception_reply(self):
        request, refusal = decode([READ, sp.modbus_frame(0x11, 0x83, b"\x02")])
        self.assertEqual((refusal.title, refusal.errors, refusal.refused), ("Modbus exception", (), True))
        self.assertEqual(refusal.summary, "from 17 · Read Holding Registers (03) · exception 02: Illegal Data Address")
        self.assertEqual(dict(refusal.details)["Exception"], "02: Illegal Data Address")
        self.assertEqual(dict(request.details)["Reply"], "packet 2, 2.29 ms after the request: an exception")

    def test_every_exception_has_a_name(self):
        for code, name in ((1, "Illegal Function"), (3, "Illegal Data Value"), (4, "Server Device Failure"),
                           (6, "Server Device Busy"), (11, "Gateway Target Device Failed to Respond")):
            self.assertEqual(modbus.EXCEPTIONS[code], name)

    def test_crc_bad(self):
        p, = decode([sp.modbus_frame(0x11, 0x03, bytes.fromhex("006B0003"), bad_crc=True)])
        self.assertEqual(p.errors, ("CRC bad",))
        self.assertTrue(p.summary.endswith(" · CRC bad"))
        self.assertEqual(p.fields[-1].text, "CRC bad")
        self.assertTrue(p.fields[-1].bad)

    def test_write_single_register_and_its_echo(self):
        write = sp.modbus_frame(0x05, 0x06, bytes.fromhex("00010003"))
        request, echo = decode([write, write])
        self.assertEqual((request.title, echo.title), ("Modbus request", "Modbus reply"))
        self.assertEqual(request.summary, "to 5 · Write Single Register (06) · 1 (0001) = 3 (0003)")
        self.assertEqual(echo.summary, "from 5 · Write Single Register (06) · 1 (0001) = 3 (0003), done")

    def test_write_single_coil(self):
        p, = decode([sp.modbus_frame(0x05, 0x05, bytes.fromhex("00ACFF00"))])
        self.assertEqual(p.summary, "to 5 · Write Single Coil (05) · 172 (00AC) = ON")

    def test_write_multiple_registers(self):
        request, reply = decode([sp.modbus_frame(0x11, 0x10, bytes.fromhex("0001000204000A0102")),
                                 sp.modbus_frame(0x11, 0x10, bytes.fromhex("00010002"))])
        self.assertEqual(request.summary, "to 17 · Write Multiple Registers (10) · 2 registers from 1 (0001): 00 0A 01 02")
        self.assertEqual(reply.summary, "from 17 · Write Multiple Registers (10) · 2 registers from 1 (0001), done")

    def test_read_coils_reply_of_eight_bytes_is_a_reply_after_its_request(self):
        """A reply with 3 data bytes is as long as a request (8 bytes): what came before decides."""
        request, reply = decode([sp.modbus_frame(0x0A, 0x01, bytes.fromhex("00130013")),
                                 sp.modbus_frame(0x0A, 0x01, bytes.fromhex("03CD6B05"))])
        self.assertEqual((request.title, reply.title), ("Modbus request", "Modbus reply"))
        self.assertEqual(request.summary, "to 10 · Read Coils (01) · 19 coils from 19 (0013)")
        self.assertEqual(reply.summary, "from 10 · Read Coils (01) · 3 bytes: CD 6B 05")

    def test_broadcast(self):
        p, = decode([sp.modbus_frame(0x00, 0x06, bytes.fromhex("00010003"))])
        self.assertEqual(p.summary, "to all (broadcast) · Write Single Register (06) · 1 (0001) = 3 (0003)")
        self.assertEqual(dict(p.details)["Reply"], "none expected: a broadcast")

    def test_a_request_with_no_reply(self):
        first, second = decode([READ, sp.modbus_frame(0x12, 0x03, bytes.fromhex("00000001"))])
        self.assertEqual(dict(first.details)["Reply"], "none before the next request (packet 2)")
        self.assertEqual(dict(second.details)["Reply"], "not in this capture")

    def test_an_unknown_function(self):
        p, = decode([sp.modbus_frame(0x11, 0x41, b"\x01\x02\x03")])
        self.assertEqual((p.title, p.errors), ("Modbus", ()))
        self.assertEqual(p.summary, "address 17 · function 41 · 3 bytes: 01 02 03")

    def test_too_short(self):
        p, = decode([b"\x11\x03"])
        self.assertEqual(p.errors, ("too short",))

    def test_the_format_is_found(self):
        for fmt in ("8E1", "8O1", "8N2", "8N1"):
            request, reply = decode([READ, ANSWER], fmt=fmt)
            self.assertEqual((request.errors, reply.errors, reply.data), ((), (), ANSWER), fmt)
            found = dict(request.details)["Format"]
            self.assertTrue(found.startswith(fmt + " (found by its CRC)"), (fmt, found))

    def test_a_format_that_is_set(self):
        right, = decode([READ], fmt="8O1", read_as="8O1")
        self.assertEqual((right.errors, dict(right.details)["Format"]), ((), "8O1 at 19,200 baud"))
        wrong = decode([READ], fmt="8O1", read_as="8E1")
        self.assertTrue(any(p.errors for p in wrong))
        with self.assertRaises(ValueError):
            decode([READ], read_as="7E1")

    def test_auto_baud(self):
        for baud in (9600, 19_200, 38_400):             # at 38400 the silences are 1.75 ms: 8 characters
            levels = sp.modbus([READ, ANSWER], RATE / baud, gap_chars=8, lead_chars=8)
            request, reply = scopedecode.decode_modbus(sp.codes(levels), RATE)
            self.assertEqual((request.data, reply.data), (READ, ANSWER), baud)
            self.assertLess(abs(request.bit_rate - baud) / baud, 0.03, baud)

    def test_a_record_that_starts_inside_a_frame(self):
        levels = sp.modbus([READ, ANSWER], RATE / 19_200)
        start = 4 * 11 * RATE // 19_200 + 3 * 11 * RATE // 19_200       # past the silence and 3 bytes of the request
        first, reply = scopedecode.decode_modbus(sp.codes(levels[start:]), RATE, baud=19_200)
        self.assertEqual((first.title, first.errors, first.complete), ("Modbus", (), False))
        self.assertTrue(first.summary.startswith("the record starts inside a frame"), first.summary)
        self.assertEqual((reply.title, reply.errors), ("Modbus reply", ()))

    def test_a_record_that_ends_inside_a_frame(self):
        levels = sp.modbus([READ, ANSWER], RATE / 19_200, tail_chars=0)
        request, cut = scopedecode.decode_modbus(sp.codes(levels[:-3 * 11 * RATE // 19_200]), RATE, baud=19_200)
        self.assertEqual((cut.complete, cut.errors), (False, ()))
        self.assertIn("the record ends inside", cut.summary)

    def test_inverted_and_by_name(self):
        levels = sp.modbus([READ, ANSWER], RATE / 19_200, inverted=True)
        request, reply = scopedecode.decode_protocol("modbus", sp.codes(levels), RATE, inverted=True)
        self.assertEqual(reply.data, ANSWER)
        self.assertIn("modbus", scopedecode.PROTOCOL_NAMES)


def record_capture(k=0):
    name, a, b, rate = simproto.records("modbus")[k]
    return Capture.from_codes(a, b, sample_rate=rate, offset=simproto.A_ZERO, offset2=simproto.B_ZERO, extra={"record": name})


def table(result):
    return [(r.check, r.kind, r.text) for r in result.rows]


class InTheApp(unittest.TestCase):
    def test_the_simulators_records(self):
        good = analyse(record_capture(0), DecoderSettings(protocol="modbus"))
        self.assertEqual(table(good), [
            ("ok", "Modbus request", "to 17 · Read Holding Registers (03) · 3 registers from 107 (006B)"),
            ("ok", "Modbus reply", "from 17 · Read Holding Registers (03) · 6 bytes: 02 2B 00 00 00 64"),
            ("ok", "Modbus request", "to all (broadcast) · Write Single Register (06) · 1 (0001) = 3 (0003)")])
        self.assertEqual((good.decoded.signal, good.decoded.inverted, good.decoded.error), ("A-B", False, None))
        self.assertLess(abs(good.decoded.bit_rate - 19_200), 600)
        bad = analyse(record_capture(1), DecoderSettings(protocol="modbus"))
        self.assertEqual([(r.check, r.kind) for r in bad.rows], [("ok", "Modbus request"), ("ok", "Modbus exception"),
                                                                 ("CRC bad", "Modbus request")])
        refusal = bad.rows[1]
        self.assertEqual((refusal.is_nack, refusal.is_error), (True, False))
        self.assertEqual(bad.errors, 1)
        self.assertEqual(simproto.decoder_settings("modbus").protocol, "modbus")

    def test_the_hunt(self):
        settings = hunt.HuntSettings()
        bad = analyse(record_capture(1), DecoderSettings(protocol="modbus"))
        self.assertEqual(hunt.match(settings, bad.decoded, bad.measured), ["NACK", "bad checksum"])

    def test_detail_and_boxes(self):
        good = analyse(record_capture(0), DecoderSettings(protocol="modbus"))
        d = rows.detail(good.decoded, good.measured, 1)
        self.assertEqual((d.title, d.checksum), ("Packet 1 · Modbus request", "ok"))
        self.assertEqual([name for name, _ in d.fields][:3], ["Content", "Address", "Function"])
        self.assertIn(("CRC ok", "mark"), [(b.text, b.style) for b in good.lane.fields])
        self.assertEqual([b.text for b in good.lane.bytes][:8], ["11", "03", "00", "6B", "00", "03", "76", "87"])

    def test_settings(self):
        self.assertIn(("modbus", "Modbus RTU"), protocols.PROTOCOLS)
        self.assertEqual(protocols.uses("modbus"), ("signal", "baud", "format", "polarity"))
        self.assertEqual(protocols.formats("modbus"), (("auto", "Auto"), ("8E1", "8E1"), ("8O1", "8O1"), ("8N2", "8N2"),
                                                       ("8N1", "8N1")))
        self.assertEqual(protocols.summary(DecoderSettings(protocol="modbus")), "Modbus RTU · A − B · auto · format auto")
        self.assertEqual(protocols.summary(DecoderSettings(protocol="modbus", baud=19200, modbus_format="8N2")),
                         "Modbus RTU · A − B · 19200 8N2")
        fixed = analyse(record_capture(0), DecoderSettings(protocol="modbus", baud=19_200, modbus_format="8E1"))
        self.assertEqual(len(fixed.rows), 3)

    def test_the_command_line(self):
        self.assertEqual(appmod.parse(["--sim", "modbus"]).sim, "modbus")
        sim = appmod.make_simulator("modbus")
        self.assertEqual([r.name for r in sim.loaded], ["sim modbus read and broadcast", "sim modbus exception and bad crc"])
        self.assertEqual(appmod.sim_decoder("modbus").protocol, "modbus")
        for name, a, b, rate in simproto.records("modbus"):
            self.assertEqual((len(a), len(b), rate), (8000, 8000, 100_000))
            self.assertTrue(np.all(np.abs(a.astype(int)) <= 127))


if __name__ == "__main__":
    unittest.main()
