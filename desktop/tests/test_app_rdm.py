"""RDM transactions: pairing a request with its reply in one capture, what is said when there is no
reply, broadcasts and discovery, and the session's side - response delay per device and the passive
device list with its rule that only a reply fit to be believed makes an entry. On made-up records
with one case each, and on the real captures.
"""
from not_published import not_published
import datetime
import os
import unittest

import app_helpers as ah

from scopeapp import decoding, rdm, simbench, synth, units
from scopeapp.analysis import analyse
from scopeapp.capture import Capture
from scopeapp.transactions import Book
from test_app_gui import BenchCase

NEED = unittest.skipUnless(ah.have_real_captures(), "experiments/low_rate/device captures not found")
CONTROLLER, FIXTURE, OTHER = simbench.CONTROLLER, simbench.FIXTURE, "7FF1:00000102"
CTL, FIX = simbench._CTL, simbench._FIX
WHEN = datetime.datetime(2026, 12, 1, 14, 3, 5)


def request(destination=FIXTURE, tn=0x4A, command=0x20, pid=0x0060, pd=b"", source=CONTROLLER):
    return synth.rdm_packet(destination, source, tn, 1, command, pid, pd)


def reply(source=FIXTURE, tn=0x4A, command=0x21, pid=0x0060, pd=simbench._DEVICE_INFO, response=0, destination=CONTROLLER):
    return synth.rdm_packet(destination, source, tn, response, command, pid, pd)


def record(asked, answer=None, delay_us=412.0, at=400.0, more=(), n=8000, answer_kw=None, number=1, spb=4):
    """A capture with a request at `at` us, a reply `delay_us` behind its end, and whatever else."""
    bursts = [synth.Burst(at, asked, **CTL)]
    end = at + 180 + 20 + 44 * len(asked)
    if answer is not None:
        bursts.append(synth.Burst(end + delay_us, answer, **{"break_us": 204.0, "mab_us": 16.0, **FIX, **(answer_kw or {})}))
    bursts += list(more)
    a = synth.record(bursts, n=n, rate=250_000 * spb, idle=simbench._IDLE, seed=number)
    b = synth.shift(synth.other_wire(a, simbench._IDLE), simbench.B_ZERO - simbench.A_ZERO)
    return Capture.from_codes(a, b, sample_rate=250_000 * spb, offset=simbench.A_ZERO, offset2=simbench.B_ZERO,
                              number=number, time=WHEN + datetime.timedelta(seconds=number))


def paired(capture):
    result = analyse(capture)
    return result.transactions, result


def one(capture):
    found, result = paired(capture)
    assert len(found) == 1, [(t.outcome, t.check) for t in found]
    return found[0]


class Pairing(unittest.TestCase):
    def test_a_request_and_its_reply(self):
        capture = ah.sim_capture("sim ok transaction", number=7)
        t = one(capture)
        self.assertEqual((t.capture, t.request, t.reply), (7, 1, 2))
        self.assertEqual((t.controller, t.responder, t.route), (CONTROLLER, FIXTURE, f"{CONTROLLER} → {FIXTURE}"))
        self.assertEqual((t.command, t.pid, t.parameter, t.tn), ("GET", 0x0060, "DEVICE_INFO (0060)", 0x4A))
        self.assertEqual((t.outcome, t.state, t.check, t.response), ("ack", "ok", "ok", "ACK, 19 bytes"))
        self.assertEqual((t.delay_us, t.at_ms, t.trusted), (412.0, 0.4, True))
        result = analyse(capture)
        self.assertEqual(t.span, (result.decoded.packets[0].start, result.decoded.packets[1].end))
        self.assertEqual(result.measured.packets[1].response_delay_us, t.delay_us)      # the figure the packet table shows

    def test_nack_with_its_reason(self):
        t = one(ah.sim_capture("sim NACK"))
        self.assertEqual((t.outcome, t.state, t.check, t.response), ("nack", "part", "NACK", "NACK: data out of range"))
        self.assertEqual((t.parameter, t.tn, t.is_nack, t.trusted), ("SENSOR_VALUE (0201)", 0x51, True, True))

    def test_ack_timer_and_ack_overflow(self):
        t = one(record(request(pid=0x0082), reply(pid=0x0082, pd=b"\x00\x03", response=1)))
        self.assertEqual((t.outcome, t.state, t.check, t.response), ("timer", "ok", "ok, ACK_TIMER", "ACK_TIMER, 300 ms"))
        t = one(record(request(pid=0x0050), reply(pid=0x0050, pd=bytes(40), response=3)))
        self.assertEqual((t.outcome, t.check, t.response), ("overflow", "ok, more follows", "ACK_OVERFLOW, 40 bytes"))

    def test_a_late_and_an_early_reply(self):
        t = one(ah.sim_capture("sim late reply"))
        self.assertEqual((t.outcome, t.state, t.check, t.delay_us, t.detail),
                         ("late", "bad", "reply late", 2310.0, "limit 176 µs – 2.0 ms"))
        t = one(record(request(), reply(), delay_us=120.0))
        self.assertEqual((t.outcome, t.check, t.delay_us), ("early", "reply early", 120.0))

    def test_a_missing_reply_is_an_error_only_when_the_window_shows_it(self):
        t = one(ah.sim_capture("sim no reply"))                    # 2.4 ms of quiet bus behind the request
        self.assertEqual((t.outcome, t.state, t.check, t.reply, t.delay_us), ("no_reply", "bad", "no reply", None, None))
        self.assertEqual(t.detail, "none in 2.4 ms")
        t = one(record(request(), at=6000.0))                      # the window ends 0.6 ms behind the request
        self.assertEqual((t.outcome, t.state, t.check), ("not_seen", "part", "reply not in window"))
        self.assertEqual(t.detail, "0.62 ms seen behind it")
        t = one(record(request(), more=[synth.Burst(2400.0, simbench._DMX, **CTL)]))   # the controller went on at once
        self.assertEqual((t.outcome, t.detail), ("not_seen", "the next packet came after 0.66 ms"))
        t = one(record(request(), at=6680.0))                      # the window ends inside the request (24 of its 26 bytes)
        self.assertEqual((t.outcome, t.detail), ("not_seen", "the window ends inside the request"))

    def test_a_wrong_transaction_number(self):
        t = one(record(request(tn=0x10), reply(tn=0x11)))
        self.assertEqual((t.outcome, t.state, t.check, t.detail), ("tn", "bad", "wrong transaction", "asked 10, answered 11"))
        self.assertEqual((t.request, t.reply, t.tn, t.delay_us, t.trusted), (1, 2, 0x10, 412.0, True))

    def test_a_reply_about_another_parameter(self):
        t = one(record(request(pid=0x0060), reply(pid=0x0082, pd=b"LABEL")))
        self.assertEqual((t.outcome, t.check, t.detail), ("pid", "wrong parameter", "answered DEVICE_LABEL (0082)"))
        # ... but a queued message is answered with whatever was queued
        t = one(record(request(pid=0x0020, pd=b"\x04"), reply(pid=0x0030, pd=bytes(9))))
        self.assertEqual((t.outcome, t.parameter, t.response), ("ack", "QUEUED_MESSAGE (0020)", "ACK, 9 bytes"))

    def test_a_damaged_reply(self):
        t = one(ah.sim_capture("sim bad reply"))                   # its first two bytes arrive wrong
        self.assertEqual((t.outcome, t.state, t.check, t.responder, t.trusted), ("damaged", "bad", "reply damaged", FIXTURE, False))
        bad = bytearray(reply())
        bad[30] ^= 0x10                                            # one bit of the data: the checksum does not add up
        t = one(record(request(), bytes(bad)))
        self.assertEqual((t.outcome, t.response, t.trusted, t.delay_us), ("damaged", "checksum bad", False, 412.0))

    def test_broadcasts_expect_no_reply(self):
        for destination in ("FFFF:FFFFFFFF", "7FF1:FFFFFFFF"):
            t = one(record(request(destination, command=0x30, pid=0x1000, pd=b"\x01")))
            self.assertEqual((t.outcome, t.state, t.check, t.responder, t.detail),
                             ("broadcast", "ok", "broadcast", destination, "no reply is expected"))
            self.assertEqual((t.command, t.parameter), ("SET", "IDENTIFY_DEVICE (1000)"))
        t = one(record(request("FFFF:FFFFFFFF", command=0x30, pid=0x1000, pd=b"\x01"),
                       reply(command=0x31, pid=0x1000, pd=b"")))
        self.assertEqual((t.outcome, t.state, t.check), ("unexpected", "bad", "reply to broadcast"))

    def test_two_transactions_and_dmx_between(self):
        name, a, b, rate = next(r for r in simbench.long_records() if r[0] == "sim long universe")
        capture = Capture.from_codes(a[::4], b[::4], sample_rate=rate // 4, offset=simbench.A_ZERO, offset2=simbench.B_ZERO)
        found, result = paired(capture)                            # 32 ms at 1 sample per bit
        self.assertEqual([(t.request, t.reply, t.parameter, t.tn, t.outcome, t.response) for t in found],
                         [(2, 3, "DEVICE_LABEL (0082)", 0x60, "ack", "ACK, 12 bytes"),
                          (5, 6, "DMX_START_ADDRESS (00F0)", 0x61, "ack", "ACK, 2 bytes")])
        self.assertEqual([t.delay_us for t in found], [456.0, 412.0])

    def test_a_request_answered_by_another_device_is_not_paired(self):
        found, result = paired(record(request(FIXTURE), reply(OTHER)))
        self.assertEqual([(t.outcome, t.request, t.reply, t.responder) for t in found],
                         [("not_seen", 1, None, FIXTURE), ("orphan", None, 2, OTHER)])


class Discovery(unittest.TestCase):
    BRANCH = dict(destination="FFFF:FFFFFFFF", tn=0x13, command=0x10, pid=0x0001, pd=bytes(6) + b"\xff" * 6)

    def behind(self, data, at=500.0):
        asked = request(**self.BRANCH)
        end = 400.0 + 200 + 44 * len(asked)
        more = [synth.Burst(end + at, data, break_us=None, **FIX)] if data else []
        return record(asked, more=more + [synth.Burst(6500.0, simbench._DMX, **CTL)])

    def test_the_reply_bytes(self):
        data = synth.branch_reply(FIXTURE)
        self.assertEqual(len(data), 24)
        self.assertEqual(rdm.branch_reply(data), FIXTURE)
        self.assertEqual(rdm.branch_reply(data[5:]), FIXTURE)             # fewer FE in front: still a reply
        self.assertEqual(rdm.branch_reply(data + b"\x55"), FIXTURE)
        self.assertIsNone(rdm.branch_reply(data[:-1]))                     # cut short
        self.assertIsNone(rdm.branch_reply(data[8:]))                      # no AA in front
        for k in range(8, 24):
            broken = bytearray(data)
            broken[k] ^= 0x04                                              # any one bit of UID or checksum
            self.assertIsNone(rdm.branch_reply(bytes(broken)), k)
        self.assertIsNone(rdm.branch_reply(b""))

    def test_one_device_answers(self):
        capture = self.behind(synth.branch_reply(FIXTURE))
        t = one(capture)
        self.assertEqual((t.outcome, t.state, t.check, t.responder, t.controller), ("answer", "ok", "1 device answered", FIXTURE, CONTROLLER))
        self.assertEqual((t.command, t.parameter, t.response, t.delay_us, t.trusted),
                         ("DISC", "DISC_UNIQUE_BRANCH (0001)", "discovery reply, 24 bytes", 500.0, True))
        rows = analyse(capture).rows
        self.assertEqual([(r.kind, r.check, r.content) for r in rows][1], ("fragment", "no break", f"discovery reply from {FIXTURE}"))

    def test_a_collision(self):
        t = one(self.behind(bytes([0xFE, 0xFE, 0xFA, 0x3F, 0xEE, 0x55, 0xFF, 0x12, 0xAB])))
        self.assertEqual((t.outcome, t.state, t.check, t.responder, t.response, t.trusted),
                         ("collision", "part", "collision / damaged", "FFFF:FFFFFFFF", "9 bytes, not one clean reply", False))

    def test_nobody_answers(self):
        t = one(self.behind(b""))                                  # 4.4 ms of quiet bus behind the request
        self.assertEqual((t.outcome, t.state, t.check), ("nobody", "ok", "nobody answered"))

    @NEED
    def test_the_real_branch_request_ends_too_near_the_end_to_tell(self):
        t = one(ah.real_capture(5))
        self.assertEqual((t.outcome, t.check, t.command, t.parameter, t.responder, t.tn),
                         ("not_seen", "reply not in window", "DISC", "DISC_UNIQUE_BRANCH (0001)", "FFFF:FFFFFFFF", 19))
        self.assertEqual(t.detail, "0.89 ms seen behind it")

    def test_mute_is_an_ordinary_transaction(self):
        t = one(record(request(command=0x10, pid=0x0002), reply(command=0x11, pid=0x0002, pd=b"\x00\x00")))
        self.assertEqual((t.outcome, t.command, t.parameter, t.response), ("ack", "DISC", "DISC_MUTE (0002)", "ACK, 2 bytes"))


@NEED
class RealCaptures(unittest.TestCase):
    def test_the_eight_captures(self):
        found = []
        for k in range(1, 9):
            result = analyse(ah.real_capture(k, number=k), decoding.DecoderSettings("A", "auto"))
            found += [(k, t.outcome, t.responder, t.tn, t.delay_us, t.trusted, t.detail) for t in result.transactions]
        self.assertEqual(found, [
            (1, "ack", OTHER, 248, 852.0, True, ""),
            (2, "cut", OTHER, 254, 1289.0, False, "the window ends inside the reply"),
            (3, "orphan", OTHER, 8, None, True, ""),
            (4, "orphan", OTHER, 14, None, True, ""),
            (5, "not_seen", "FFFF:FFFFFFFF", 19, None, False, "0.89 ms seen behind it"),
            (6, "not_seen", OTHER, 27, None, False, "0.85 ms seen behind it"),
            (7, "not_seen", FIXTURE, 48, None, False, "1.76 ms seen behind it"),
            (8, "orphan", FIXTURE, 55, None, False, "the window ends inside the reply")])

    def test_the_device_list_from_them(self):
        """7FF1:00000101 is asked once and answers once, but its reply is cut off by the end of the
        window: it is not put on the list."""
        book = Book()
        for k in range(1, 9):
            capture = ah.real_capture(k, number=k, time=WHEN + datetime.timedelta(seconds=k))
            result = analyse(capture, decoding.DecoderSettings("A", "auto"))
            book.add(capture, result.transactions, result.measured)
        self.assertEqual(list(book.devices), [OTHER])
        device = book.devices[OTHER]
        self.assertEqual((device.manufacturer, device.good, device.bad, device.nacks, device.missed), ("7FF1", 3, 0, 0, 0))
        self.assertEqual((device.first_seen, device.last_seen, device.last_capture),
                         (WHEN + datetime.timedelta(seconds=1), WHEN + datetime.timedelta(seconds=4), 4))
        self.assertEqual((device.delay.n, device.delay.lo, device.delay.last, device.delay.hi, device.delay.verdict),
                         (1, 852.0, 852.0, 852.0, "in limits"))
        self.assertEqual(device.levels_text, "A 2.96 / 0.36 V")
        self.assertEqual(book.controllers, {CONTROLLER: 5})
        self.assertEqual(book.headline(), f"8 transactions · controller {CONTROLLER} · 1 device seen answering")

    def test_at_reduced_rates_only_unflagged_good_replies_make_a_device(self):
        book = Book()
        number = 0
        for k in range(1, 9):
            for step in (2, 4):
                for phase in range(step):
                    number += 1
                    capture = Capture.from_codes(ah.real_codes(f"bus_rdm_1M_{k}")[phase::step], sample_rate=1_000_000 // step,
                                                 number=number)
                    result = analyse(capture, decoding.DecoderSettings("A", "auto"))
                    for t in result.transactions:
                        self.assertNotEqual(t.state, "bad", (k, step, phase, t.outcome))     # a doubt is never a fault
                    book.add(capture, result.transactions, result.measured)
        self.assertEqual(list(book.devices), [OTHER])                # no entry from a misread header
        self.assertEqual(book.faults, 0)
        self.assertGreater(book.counts["uncertain"], 0)
        self.assertEqual(book.devices[OTHER].bad, 0)
        self.assertEqual(book.devices[OTHER].delay.ok, True)


class DeviceList(unittest.TestCase):
    def book(self, *captures):
        book = Book()
        for capture in captures:
            result = analyse(capture)
            book.add(capture, result.transactions, result.measured)
        return book

    def test_delay_minimum_last_maximum_and_the_captures_that_hold_them(self):
        book = self.book(record(request(), reply(), delay_us=412.0, number=1),
                         record(request(tn=2), reply(tn=2), delay_us=1800.0, number=2),
                         record(request(tn=3), reply(tn=3), delay_us=250.0, number=3),
                         record(request(tn=4), reply(tn=4), delay_us=2310.0, number=4),
                         record(request(tn=5), reply(tn=5), delay_us=600.0, number=5))
        device = book.devices[FIXTURE]
        d = device.delay
        self.assertEqual((d.n, d.lo, d.last, d.hi), (5, 250.0, 600.0, 2310.0))
        self.assertEqual((d.lo_capture, d.last_capture, d.hi_capture), (3, 5, 4))
        self.assertEqual((d.early, d.late, d.ok, d.verdict), (0, 1, False, "1 too late"))
        self.assertEqual((device.good, device.bad, device.last_capture), (4, 1, 5))
        self.assertEqual(device.last_seen, WHEN + datetime.timedelta(seconds=5))
        self.assertEqual(device.levels_text, "A−B +2.56 / −1.60 V · CM 1.44 V")

    def test_a_bad_checksum_never_makes_an_entry_but_counts_against_a_known_device(self):
        bad = bytearray(reply())
        bad[30] ^= 0x10
        damaged = record(request(), bytes(bad), number=1)
        book = self.book(damaged)
        self.assertEqual((book.devices, book.unattributed, book.total), ({}, 1, 1))
        book = self.book(record(request(tn=1), reply(tn=1), number=1), record(request(), bytes(bad), number=2))
        device = book.devices[FIXTURE]
        self.assertEqual((device.good, device.bad, device.last_capture, book.unattributed), (1, 1, 1, 0))
        self.assertEqual(device.delay.n, 1)                        # the damaged reply's delay is not put down to anybody

    def test_missing_replies_count_against_a_known_device_only(self):
        silent = record(request(pid=0x0201, pd=b"\x00"), more=[synth.Burst(4200.0, simbench._DMX, **CTL)], number=1)
        self.assertEqual(self.book(silent).devices, {})
        book = self.book(record(request(), reply(), number=1), silent)
        self.assertEqual((book.devices[FIXTURE].missed, book.devices[FIXTURE].good), (1, 1))

    def test_a_flagged_reply_makes_no_entry(self):
        """16 ms: the two samples of one bit of the reply contradict each other; the decoder flags the byte."""
        capture = record(request(), reply(), spb=2, number=1)
        result = analyse(capture)
        self.assertEqual([t.outcome for t in result.transactions], ["ack"])
        at = result.decoded.packets[1].bytes[12]
        a, b = capture.ch1.copy(), capture.ch2.copy()
        for wire in (a, b):                                        # the first sample of a data bit to the other level
            span = wire[at.start:at.end + 1].astype(int)
            wire[at.start + 6] = int(span.max()) + int(span.min()) - int(wire[at.start + 6])
        capture = Capture.from_codes(a, b, sample_rate=500_000, offset=simbench.A_ZERO, offset2=simbench.B_ZERO)
        result = analyse(capture)
        t = result.transactions[0]
        self.assertTrue(result.measured.packets[1].doubts)
        self.assertEqual((t.outcome, t.state, t.trusted, t.request, t.reply), ("uncertain", "part", False, 1, 2))
        self.assertEqual(len(result.transactions), 1)             # its misread address does not make it a stranger's
        book = Book()
        book.add(capture, result.transactions, result.measured)
        self.assertEqual((book.devices, book.faults), ({}, 0))

    def test_a_clean_discovery_answer_makes_an_entry(self):
        asked = request("FFFF:FFFFFFFF", tn=0x13, command=0x10, pid=0x0001, pd=bytes(6) + b"\xff" * 6)
        end = 400.0 + 200 + 44 * len(asked)
        capture = record(asked, more=[synth.Burst(end + 500.0, synth.branch_reply(OTHER), break_us=None, **FIX)])
        book = self.book(capture)
        device = book.devices[OTHER]
        self.assertEqual((device.discovered, device.good, device.bad, device.delay.n), (1, 0, 0, 0))

    def test_several_devices_and_a_nack(self):
        book = self.book(record(request(), reply(), number=1),
                         record(request(OTHER, tn=9), reply(OTHER, tn=9), delay_us=900.0, number=2),
                         ah.sim_capture("sim NACK", number=3))
        self.assertEqual(list(book.devices), [FIXTURE, OTHER])
        self.assertEqual((book.devices[FIXTURE].good, book.devices[FIXTURE].nacks, book.devices[OTHER].good), (2, 1, 1))
        self.assertEqual(book.counts["nack"], 1)
        self.assertEqual([t.capture for t in book.filtered(nack=True)], [3])
        self.assertEqual([t.capture for t in book.filtered("device_info")], [1, 2])
        self.assertEqual([t.capture for t in book.filtered(OTHER.lower())], [2])
        self.assertEqual(book.filtered(faults=True), [])

    def test_the_newest_transactions_are_kept_and_all_are_counted(self):
        book = Book(limit=3)
        for number in range(1, 6):
            capture = record(request(tn=number), reply(tn=number), number=number)
            book.add(capture, analyse(capture).transactions)
        self.assertEqual(([t.capture for t in book.transactions], book.total, book.devices[FIXTURE].good), ([3, 4, 5], 5, 5))

    def test_round_trip_through_json(self):
        book = self.book(record(request(), reply(), number=1), ah.sim_capture("sim late reply", number=2),
                         ah.sim_capture("sim no reply", number=3), ah.sim_capture("sim NACK", number=4))
        again = Book.from_json(book.to_json())
        self.assertEqual(again.to_json(), book.to_json())
        self.assertEqual([(t.capture, t.outcome, t.time, t.span, t.delay_us) for t in again.transactions],
                         [(t.capture, t.outcome, t.time, t.span, t.delay_us) for t in book.transactions])
        device, other = book.devices[FIXTURE], again.devices[FIXTURE]
        self.assertEqual((other.good, other.bad, other.missed, other.nacks, other.delay, other.levels_text, other.last_seen),
                         (device.good, device.bad, device.missed, device.nacks, device.delay, device.levels_text, device.last_seen))
        self.assertEqual((again.headline(), again.faults), (book.headline(), 2))
        self.assertEqual(Book.from_json({}).headline(), "No RDM transaction seen yet.")


class OnTheBench(BenchCase):
    """The RDM tab: the session's transactions and devices, and the capture behind every row."""

    def session(self, captures=24):
        sim = simbench.BenchSim(realistic=False, fault_every=3)
        bench, sim = self.make_bench(sim)
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, captures)
        self.stop_loop(bench)
        bench.view.results.tabs["rdm"].click()
        return bench, sim

    @not_published
    def test_transactions_of_the_session(self):
        bench, sim = self.session()
        page, book = bench.view.results.rdm, bench.rdm.book
        self.assertIs(bench.view.results.stack.currentWidget(), page)
        self.assertEqual(book.total, sum(len(bench.analysis(c).transactions) for c in bench.history.captures))
        self.assertEqual(bench.view.results.tabs["rdm"].text(), f"RDM  {book.total}")
        self.assertEqual(page.headline.text(), book.headline())
        self.assertIn(f"controller {CONTROLLER}", page.headline.text())
        rows = page.table.rows_text()
        self.assertEqual(len(rows), book.total)
        first = book.transactions[0]                               # capture 1 is the made-up healthy transaction
        self.assertEqual(rows[0][1:], ["1", "ok", "GET DEVICE_INFO (0060)", FIXTURE, "4A", "ACK, 19 bytes", "412 µs"])
        self.assertEqual(rows[0][0], first.time.strftime("%H:%M:%S"))
        checks = {row[2] for row in rows}
        self.assertTrue({"ok", "NACK", "no reply", "reply late", "reply damaged", "reply not in window",
                         "request not seen"} <= checks, checks)
        # the chips
        self.assertEqual(page.chips["all"].text(), f"All  {book.total}")
        self.assertEqual(page.chips["faults"].text(), f"Faults  {book.faults}")
        page.chips["nack"].click()
        self.assertEqual({row[2] for row in page.table.rows_text()}, {"NACK"})
        page.chips["no_reply"].click()                             # with NACK: both kinds
        self.assertEqual({row[2] for row in page.table.rows_text()}, {"NACK", "no reply"})
        page.chips["all"].click()
        page.search.setText("sensor_value")
        self.assertTrue(all("SENSOR_VALUE" in row[3] for row in page.table.rows_text()))
        self.assertTrue(page.table.rows_text())
        page.search.setText("")
        self.assertEqual(len(page.table.rows_text()), book.total)

    def test_a_row_opens_its_capture_at_the_transaction(self):
        bench, sim = self.session()
        page, v = bench.view.results.rdm, bench.view
        late = next(k for k, t in enumerate(page.shown()) if t.outcome == "late")
        t = page.shown()[late]
        page.table.rowChosen.emit(late)
        self.assertEqual(bench.history.current.number, t.capture)
        self.assertFalse(bench.history.following)
        t0, t1 = v.plot.view()
        self.assertTrue(t0 <= t.span[0] / 1e6 and t.span[1] / 1e6 <= t1)
        self.assertLess(t1 - t0, 1.2 * (t.span[1] - t.span[0]) / 1e6)
        self.assertEqual(bench.selected, t.request)
        self.assertEqual(page.detail.text(), f"{CONTROLLER} → {FIXTURE} · GET DEVICE_INFO (0060) · TN 4C · ACK, 19 bytes · "
                                             "limit 176 µs – 2.0 ms · after 2.31 ms")
        self.assertEqual(page.table.selected(), late)
        self.assertIs(v.results.stack.currentWidget(), page)      # the page stays; the plot above it moved

    def test_a_capture_that_is_gone_is_said(self):
        sim = simbench.BenchSim(realistic=False)
        bench, sim = self.make_bench(sim, history_limit=3)
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 8)
        self.stop_loop(bench)
        bench.view.results.tabs["rdm"].click()
        page = bench.view.results.rdm
        self.assertEqual(page.shown()[0].capture, 1)
        shown = bench.history.current.number
        page.table.rowChosen.emit(0)
        self.assertEqual(bench.history.current.number, shown)
        self.assertIn("Capture 1 is no longer kept", bench.view.hint.text.text())

    @not_published
    def test_the_device_list(self):
        bench, sim = self.session(captures=36)
        page, book = bench.view.results.rdm, bench.rdm.book
        page.view.button("devices").click()
        self.assertIs(page.stack.currentWidget(), page.devices)
        self.assertTrue(page.search.isHidden() and page.chips["nack"].isHidden())
        self.assertEqual(list(book.devices), [FIXTURE, OTHER])
        rows = {row[0]: row for row in page.devices.rows_text()}
        fixture, device = rows[FIXTURE], book.devices[FIXTURE]
        self.assertEqual(fixture[1:6], ["7FF1", device.last_seen.strftime("%H:%M:%S"), str(device.good), str(device.bad),
                                        str(device.missed)])
        self.assertEqual(fixture[6:10], ["412 µs", units.micros(device.delay.last), "2.31 ms", "2 too late"])
        self.assertEqual((device.delay.late, device.delay.early), (2, 0))
        self.assertEqual(fixture[10], "+2.56 / −1.60 · CM 1.44")
        self.assertGreaterEqual(device.bad, 2)                     # the late reply and the damaged one
        self.assertGreaterEqual(device.missed, 1)
        self.assertGreaterEqual(device.nacks, 1)
        self.assertEqual(rows[OTHER][6:10], ["852 µs", "852 µs", "852 µs", "in limits"])
        self.assertIn("puts a device on this list", page.rule.text())
        self.assertFalse(page.rule.isHidden())
        # a click on the maximum: the capture with the late reply; on the row: its newest reply
        payload = next(p for p in page.devices.model_.payloads if p[0] == FIXTURE)
        page.devices.cellChosen.emit(payload, 8)
        page.devices.rowChosen.emit(payload)
        self.assertEqual(bench.history.current.number, device.delay.hi_capture)
        self.assertEqual(bench.history.current.extra.get("errors"), 1)
        page.devices.rowChosen.emit(payload)
        self.assertEqual(bench.history.current.number, device.last_capture)

    def test_reset_and_export(self):
        bench, sim = self.session(captures=6)
        page = bench.view.results.rdm
        path = os.path.join(bench.sessions_dir, "rdm.csv")
        os.makedirs(bench.sessions_dir, exist_ok=True)
        bench.rdm.export(path)
        with open(path, encoding="utf-8", newline="") as f:
            lines = f.read().split("\r\n")
        self.assertEqual(lines[0], "time,capture,check,command,parameter,pid,controller,responder,transaction,response,detail,delay_us")
        self.assertEqual(lines[1].split(",", 1)[1], f"1,ok,GET,DEVICE_INFO (0060),0060,{CONTROLLER},{FIXTURE},4A,\"ACK, 19 bytes\",,412")
        self.assertEqual(len(lines), 2 + bench.rdm.book.total)
        page.reset.click()
        self.assertEqual((bench.rdm.book.total, page.table.rows_text(), bench.view.results.tabs["rdm"].text()), (0, [], "RDM"))
        self.assertEqual(page.headline.text(), "No RDM transaction seen yet.")

    def test_a_saved_session_brings_the_transactions_and_the_devices_back(self):
        bench, sim = self.session(captures=12)
        before = bench.rdm.book.to_json()
        path = bench.save_session()
        gone = simbench.BenchSim(realistic=False)
        gone.disappear()
        other, gone = self.make_bench(gone, connect=False)
        self.assertTrue(other.open_session(path))
        self.assertEqual(other.rdm.book.to_json(), before)
        other.view.results.tabs["rdm"].click()
        self.assertEqual(len(other.view.results.rdm.table.rows_text()), before["total"])
        other.view.results.rdm.table.rowChosen.emit(0)
        self.assertEqual(other.history.current.number, 1)
        self.assertEqual(gone.received, [])                        # opening and browsing sent nothing


if __name__ == "__main__":
    unittest.main()
