"""Transports. UsbTransport is exercised with a stand-in for pyusb only: no test opens USB or
enumerates devices. The real `usb` package is not even imported here."""
import dataclasses
import os
import sys
import tempfile
import time
import unittest

import helpers
from scopelink.errors import GateError, TransportError
from scopelink.sim import SimScope, SimTransport
from scopelink.table import build_query, build_set
from scopelink.transport import Transport, UsbTransport


# ---- a stand-in for pyusb (usb.core / usb.util), shaped like the parts tools/scope_usb.py uses ----

class FakeUSBError(IOError):
    def __init__(self, message="usb error", errno=None):
        super().__init__(message)
        self.errno = errno


class FakeUSBTimeoutError(FakeUSBError):
    pass


class FakeEndpoint:
    def __init__(self, address, script=()):
        self.bEndpointAddress = address
        self.wMaxPacketSize = 64
        self.written = []
        self.reads = []                    # (size, timeout_ms) of every read call
        self.script = list(script)         # bytes to return, or an exception to raise, per read
        self.fail = None

    def write(self, data):
        if self.fail:
            raise self.fail
        self.written.append(bytes(data))

    def read(self, size, timeout):
        self.reads.append((size, timeout))
        if not self.script:
            raise FakeUSBTimeoutError("timed out")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return bytearray(item)             # pyusb returns an array, not bytes


class FakeDevice:
    def __init__(self, config_error=False):
        self.ep_out, self.ep_in = FakeEndpoint(0x01), FakeEndpoint(0x81)
        self.config_error = config_error
        self.configured = 0

    def set_configuration(self):
        self.configured += 1
        if self.config_error:
            raise FakeUSBError("already configured")

    def get_active_configuration(self):
        return {(0, 0): [self.ep_in, self.ep_out]}


class FakeCore:
    USBError = FakeUSBError
    USBTimeoutError = FakeUSBTimeoutError

    def __init__(self, device):
        self.device = device
        self.find_calls = []

    def find(self, **kw):
        self.find_calls.append(kw)
        return self.device


class FakeUtil:
    ENDPOINT_IN, ENDPOINT_OUT = 0x80, 0x00

    def __init__(self):
        self.disposed = []

    @staticmethod
    def endpoint_direction(address):
        return address & 0x80

    @staticmethod
    def find_descriptor(interface, custom_match):
        return next((e for e in interface if custom_match(e)), None)

    def dispose_resources(self, device):
        self.disposed.append(device)


def open_fake(device=None, core=None):
    device = device or FakeDevice()
    core, util, backend = core or FakeCore(device), FakeUtil(), object()
    return UsbTransport(usb_core=core, usb_util=util, backend=backend), device, core, util, backend


class Usb(unittest.TestCase):
    def test_the_real_usb_package_is_not_loaded_by_these_tests(self):
        open_fake()
        self.assertNotIn("usb.core", sys.modules)
        self.assertNotIn("libusb_package", sys.modules)

    def test_opens_5345_1234_and_finds_the_two_bulk_endpoints(self):
        t, device, core, util, backend = open_fake()
        self.assertEqual(core.find_calls, [dict(idVendor=0x5345, idProduct=0x1234, backend=backend)])
        self.assertEqual(device.configured, 1)
        t.write(build_query("*IDN"))
        self.assertEqual(device.ep_out.written, [b"*IDN?"])            # raw ASCII, no terminator
        self.assertEqual(device.ep_in.written, [])

    def test_scope_not_found(self):
        core = FakeCore(None)
        with self.assertRaisesRegex(TransportError, "not found"):
            UsbTransport(usb_core=core, usb_util=FakeUtil(), backend=object())

    def test_winusb_refusing_set_configuration_is_fine(self):
        t, device, *_ = open_fake(FakeDevice(config_error=True))
        t.write(build_query("*IDN"))
        self.assertEqual(device.ep_out.written, [b"*IDN?"])

    def test_write_takes_only_table_commands(self):
        t, device, *_ = open_fake()
        for raw in (b":CH1:SCALe?", ":CH1:SCALe?", bytearray(b"*IDN?"), None, 5, (b"*IDN?",)):
            with self.assertRaises(GateError, msg=repr(raw)):
                t.write(raw)
        self.assertEqual(device.ep_out.written, [])

    def test_the_gate_checks_the_bytes_of_every_command(self):
        """A Command with bytes that never came from the table still meets the gate."""
        t, device, *_ = open_fake()
        good = build_query(":CH1:SCALe")
        for data in (b":MEAS?", b":CH1 ON", b":SECurity ON", b":CH1:SCALe?#", b":DECode UPGRADE", b":AUToseton?",
                     b":CH1:SCALe?\n:SERial x", "*IDN?"):
            with self.assertRaises(GateError, msg=repr(data)):
                t.write(dataclasses.replace(good, data=data))
        self.assertEqual(device.ep_out.written, [])
        t.write(build_set(":CH1:SCALe", "1V"))
        self.assertEqual(device.ep_out.written, [b":CH1:SCALe 1V"])

    def test_read(self):
        t, device, *_ = open_fake()
        device.ep_in.script = [b"OWON,HDS2202S,1,V2.3.0\n"]
        self.assertEqual(t.read(0.5), b"OWON,HDS2202S,1,V2.3.0\n")
        self.assertIsInstance(t.read(0.25), bytes)                     # nothing there: empty, not an exception
        self.assertEqual(device.ep_in.reads, [(8192, 500), (8192, 250)])

    def test_read_size_is_whole_packets_and_the_timeout_is_never_zero(self):
        """libusb takes 0 ms as "wait for ever", and a read shorter than a packet can overflow."""
        t, device, *_ = open_fake()
        t.read(0.0, size=4000)
        t.read(0.0004, size=1)
        t.read(2.0, size=8000)
        self.assertEqual(device.ep_in.reads, [(4032, 1), (64, 1), (8000, 2000)])

    def test_timeout_without_a_timeout_class(self):
        """Older pyusb reports a timeout as a plain USBError with an errno."""
        class OldCore(FakeCore):
            USBTimeoutError = None
        device = FakeDevice()
        t, *_ = open_fake(device, OldCore(device))
        device.ep_in.script = [FakeUSBError("Operation timed out", errno=110), FakeUSBError("x", errno=10060)]
        self.assertEqual(t.read(0.1), b"")
        self.assertEqual(t.read(0.1), b"")

    def test_other_usb_errors_mean_the_device_is_gone(self):
        t, device, *_ = open_fake()
        device.ep_in.script = [FakeUSBError("No such device", errno=19)]
        with self.assertRaises(TransportError):
            t.read(0.1)
        device.ep_out.fail = FakeUSBError("Pipe error", errno=32)
        with self.assertRaises(TransportError):
            t.write(build_query("*IDN"))

    def test_drain_reads_until_quiet(self):
        t, device, *_ = open_fake()
        device.ep_in.script = [b"18\n", b"stale"]
        self.assertEqual(t.drain(), b"18\nstale")
        self.assertEqual(len(device.ep_in.reads), 3)
        self.assertEqual(t.drain(), b"")

    def test_drain_gives_up_on_a_scope_that_never_stops_sending(self):
        t, device, *_ = open_fake()
        device.ep_in.script = [b"x" * 64] * 100000
        t0 = time.perf_counter()
        dropped = t.drain(quiet=0.001, limit=0.05)
        self.assertLess(time.perf_counter() - t0, 2.0)
        self.assertGreater(len(dropped), 0)

    def test_close(self):
        t, device, core, util, _ = open_fake()
        t.close()
        t.close()
        self.assertEqual(util.disposed, [device])
        with self.assertRaises(TransportError):
            t.write(build_query("*IDN"))
        with self.assertRaises(TransportError):
            t.read(0.1)
        self.assertEqual(device.ep_out.written, [])


class SimBackedEndpoint(FakeEndpoint):
    """A fake pyusb endpoint with the simulated scope behind it, so a Link can run over UsbTransport."""

    def __init__(self, address, sim):
        super().__init__(address)
        self.sim = sim

    def write(self, data):
        if self.sim.gone:
            raise FakeUSBError("No such device (it may have been disconnected)", errno=19)
        self.written.append(bytes(data))
        self.sim.feed(bytes(data))

    def read(self, size, timeout):
        self.reads.append((size, timeout))
        if self.sim.gone:
            raise FakeUSBError("No such device (it may have been disconnected)", errno=19)
        chunk = self.sim.read_chunk(size)
        if not chunk:
            time.sleep(timeout / 1000)
            raise FakeUSBTimeoutError("timed out")
        return bytearray(chunk)


class UsbUnderTheLink(unittest.TestCase):
    """The link driving UsbTransport, with pyusb replaced and the simulator answering."""

    def open(self, sim):
        from scopelink import Link
        device = FakeDevice()
        device.ep_out, device.ep_in = SimBackedEndpoint(0x01, sim), SimBackedEndpoint(0x81, sim)
        util = FakeUtil()
        transport = UsbTransport(usb_core=FakeCore(device), usb_util=util, backend=object())
        fd, log_path = tempfile.mkstemp(prefix="scopelink_", suffix=".log")
        os.close(fd)
        self.addCleanup(helpers._remove, log_path)
        link = Link(transport, log_path=log_path)                       # the settings the real scope gets
        self.addCleanup(link.close)
        return link, device, util

    def test_fast_settings_are_refused_on_the_real_transport(self):
        """A read-back sent less than one main-loop pass (26 ms) after its setter could overtake it."""
        from scopelink import Link
        transport, *_ = open_fake()
        for options in (dict(min_gap=0.001), dict(time_scale=0.5), dict(min_gap=0.0, time_scale=0.01),
                        dict(set_settle=0.0), dict(set_settle=0.02)):
            with self.assertRaises(ValueError):
                Link(transport, log_path=os.devnull, **options)

    def test_identity_query_set_and_frames(self):
        sim = SimScope()
        sim.packet_size = 64                                            # one USB packet per read
        link, device, util = self.open(sim)
        ident = link.connect().result(helpers.WAIT)
        self.assertEqual((ident.firmware.value, ident.build, ident.patch), ("patched", 28771234, True))
        self.assertEqual(link.set(":CH1:SCALe", "2V").result(helpers.WAIT), "2e+00")
        self.assertEqual(len(link.query(":DATa:WAVe:SCReen:CH1").result(helpers.WAIT)), 600)
        link.set(":RUNNing", "STOP").result(helpers.WAIT)
        self.assertEqual(len(link.query(":MEMory").result(helpers.WAIT)), 4000)
        self.assertEqual(device.ep_out.written, sim.received)
        self.assertEqual(sim.crashes, [])
        gaps = [b - a for a, b in zip(sim.times, sim.times[1:])]
        self.assertGreaterEqual(min(gaps), 0.0099)
        self.assertTrue(all(size % 64 == 0 and ms >= 1 for size, ms in device.ep_in.reads))
        link.close()
        self.assertEqual(util.disposed, [device])                       # the device is released for other tools

    def test_unplugged(self):
        from scopelink import LinkState
        from scopelink.errors import LinkLost
        sim = SimScope()
        link, device, util = self.open(sim)
        link.connect().result(helpers.WAIT)
        sim.disappear()
        with self.assertRaises(LinkLost):
            link.query(":MODel").result(helpers.WAIT)
        self.assertEqual(link.state, LinkState.LOST)
        self.assertEqual(util.disposed, [device])


class Sim(unittest.TestCase):
    def test_write_goes_through_the_same_gate(self):
        sim = SimScope()
        t = SimTransport(sim)
        self.assertIsInstance(t, Transport)
        good = build_query(":MODel")
        for bad in (b":MODel?", ":MODel?", dataclasses.replace(good, data=b":MEAS?"),
                    dataclasses.replace(good, data=b":SECurity ON"), dataclasses.replace(good, data=b":MODel?#")):
            with self.assertRaises(GateError, msg=repr(bad)):
                t.write(bad)
        self.assertEqual(sim.received, [])
        t.write(good)
        self.assertEqual(sim.received, [b":MODel?"])
        self.assertEqual(t.read(0.5), b"HDS2202S_LS\n")

    def test_an_empty_read_waits_out_the_timeout(self):
        t = SimTransport(SimScope())
        t0 = time.perf_counter()
        self.assertEqual(t.read(0.05), b"")
        self.assertGreaterEqual(time.perf_counter() - t0, 0.045)

    def test_one_packet_per_read_when_asked(self):
        sim = SimScope()
        sim.packet_size = 64
        t = SimTransport(sim)
        t.write(build_query(":DATa:WAVe:SCReen:CH1"))
        sizes = []
        while True:
            chunk = t.read(0.001)
            if not chunk:
                break
            sizes.append(len(chunk))
        self.assertEqual(sum(sizes), 604)
        self.assertEqual(max(sizes), 64)

    def test_drain(self):
        sim = SimScope()
        t = SimTransport(sim)
        sim.stray(b"18\n")
        sim.stray(b"more")
        self.assertEqual(t.drain(quiet=0.001), b"18\nmore")
        self.assertEqual(t.drain(quiet=0.001), b"")

    def test_gone_and_closed(self):
        sim = SimScope()
        t = SimTransport(sim)
        sim.disappear()
        with self.assertRaises(TransportError):
            t.write(build_query(":MODel"))
        with self.assertRaises(TransportError):
            t.read(0.01)
        t2 = SimTransport(SimScope())
        t2.close()
        with self.assertRaises(TransportError):
            t2.write(build_query(":MODel"))


if __name__ == "__main__":
    unittest.main()
