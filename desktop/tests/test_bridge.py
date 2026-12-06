"""The local SCPI bridge: newline-terminated SCPI lines from programs on this PC (pyvisa's raw socket, scripts) on
127.0.0.1 only, each through the app's own gate - the typed line's allow-list and refusals, and scopelink's gate -
and never anything the app itself would only send after asking. Tested with the simulator through a real local
socket: what is refused gets `ERR refused: ...` and the simulated scope receives nothing."""
import inspect
import socket
import time
import unittest

import app_helpers as ah

from scopeapp import app as appmod, bridge, simbench, typed
from scopeapp.bridge import Bridge, BridgeServer, judge, reply_bytes
from scopelink.errors import LinkLost, PreconditionFailed, ReplyTimeout
from scopelink.parsers import CAPS_BUILD, parse_caps, parse_rows
from test_app_gui import BenchCase

# Each must stay refused, whatever case or abbreviation (the forms the gate already catches), and never reach the scope.
FORBIDDEN = [
    # :FUNCtion <waveform> switches the generator's output on
    ":FUNCtion SINe", ":FUNCtion SQUare", ":FUNCtion RAMP", ":FUNCtion PULSe", ":FUNCtion SINC", ":FUNC SIN", ":func sine",
    ":FUNCTION SINE", ":FUNCtion sine",
    # the download / flash write
    ":DOWNload:STARt?", ":DOWN:STAR?", ":download:start?", ":DOWNload 1", ":DOWNLOAD:TXT 1", ":DOWNload?", ":Down 1",
    # DMM calibration
    ":PRACTISE:DMMCAL ON", ":practise:dmmcal on", ":PRACTISE:DMMCAL?", ":PRACT:DMMCAL ON", "DMMCAL", "DMMCAL ON", "DMM",
    ":DMMCAL 1",
    # self-calibration
    ":Selfcorrec 1", ":SELFCORREC 1", ":selfcorrec x", ":S 1", ":s 1", ":Self 1", ":Selfcorrec?",
    ":AUTocalibration 1", ":AUTOCALIBRATI 1", ":AUTOCAL 1", ":AUT 1", ":aut 1", ":AUT?", "AUT 1", ":AUTO 1",
    # option bytes / read-out protection
    ":SECurity ON", ":SECurity OFF", ":SEC ON", ":sec off", ":SECURITY?", ":SECurity?",
    # the factory test commands
    ":PRACTISE:CRC ON", ":PRACTISE:CRC?", ":practise:crc 1", ":PRACTISE:ADCTest ON", ":PRACTISE:ADCT 1", ":practise:adctest?",
    ":PRACTISE:ADCTEST 1", ":PRACTISE ON", ":PRACTISE:TXT 1", ":PRACTISE:BEEP ON",
    # '#' anywhere
    "#", "#1", "*IDN?#", ":CH1:SCALe 1#", ":DOWNload:TXT #1", ":DECode? R #", ":DECode #", "# end",
    # what the app asks the user first, restarts, and the rest of the do-not-send list
    "*RST", ":AUToseton 1", ":AUToseton", ":MODe DMM", ":MODe AG", ":CHANnel ON", ":DECode GEN DMX", ":DECode KEY 5",
    ":DECode KEY 9", ":DECode KEY 09", ":DECode KEY 16", ":DECode THEme DEL 1", ":PRACTISE:KEYSET 9", ":PRACTISE:KEYSET 5",
    ":DECode UPDATE", ":DECode UPDATE 45", ":DECode REBOOT", ":INTernal:SOFTWARERESET 1", ":INT:SOFTWARERESET?",
    ":SERial x", ":VIDEO 00,0000", ":VOLFULL 1,2", "end", "*ODN?", "STARTCLC", "CLCG 1",
    # queries the table leaves out, and more than one command on a line
    ":MEMory? W 0 100", ":MEMory? F 0 100", ":ch1:scale?", ":CH1:SCALe 1V;:SECurity ON", ":CH1:SCALe 1V;*RST",
    "*IDN?;:DOWNload:STARt?", ":CH1:SCALe 1V\r:SECurity ON", ":CH1:SCALe 1V\0", ":CH1:SCALé?", "x" * 300,
]


class Judge(unittest.TestCase):
    """judge(): the verdict on one line, before anything else happens. No Qt, no scope."""

    def test_what_passes_is_a_table_command(self):
        for line, kind, path, command in ((b"*IDN?", "query", "*IDN", "*IDN?"),
                                          (b":CH1:SCALe?", "query", ":CH1:SCALe", ":CH1:SCALe?"),
                                          (b":CH1:SCALe 200mV", "set", ":CH1:SCALe", ":CH1:SCALe 0.2V"),
                                          (b"  :TRIGger:SWEep normal \r", "set", ":TRIGger:SWEep", ":TRIGger:SWEep NORMal"),
                                          (b":DECode? C", "query", ":DECode", ":DECode? C"),
                                          (b":DECode? R TRIGGER", "query", ":DECode", ":DECode? R TRIGGER"),
                                          (b":CHANnel OFF", "set", ":CHANnel", ":CHANnel OFF"),
                                          (b":FUNCtion:FREQuency 1000", "set", ":FUNCtion:FREQuency",
                                           ":FUNCtion:FREQuency 1.000000e+03"),
                                          (b":FUNCtion?", "query", ":FUNCtion", ":FUNCtion?")):
            v = judge(line)
            self.assertIsNone(v.refusal, line)
            self.assertEqual((v.kind, v.path, v.command), (kind, path, command), line)

    def test_every_forbidden_form_is_refused(self):
        for text in FORBIDDEN:
            v = judge(text.encode("latin-1"))
            self.assertIsNotNone(v.refusal, text)
            self.assertIsNone(v.command, text)
            self.assertNotIn("\n", v.refusal, text)
        self.assertIn("generator", judge(b":FUNCtion SINe").refusal)
        self.assertIn("generator", judge(b":func sine").refusal)
        self.assertIn("agreement", judge(b"*RST").refusal)
        for text in (":SECurity ON", ":PRACTISE:DMMCAL ON", ":DOWN:STAR?", ":DECode KEY 9", ":CH1:SCALe 1#", ":DECode REBOOT",
                     ":AUToseton?", ":MEMory? F 0 100"):             # the refusals of the app's own typed line, word for word
            self.assertEqual(judge(text.encode()).refusal, typed.parse(text).refusal, text)

    def test_the_bridge_does_not_go_around_the_app(self):
        """It names no gate and no transport: what it lets through goes to the ScopeClient as the typed line's does,
        and scopelink's gate checks the bytes in the transport (tests/test_app_link.py checks every module so)."""
        import scopeapp.bridge as module
        text = open(module.__file__, encoding="utf-8").read()
        for word in ("scopelink.gate", "import gate", "Transport(", "Command(", ".write(b"):
            self.assertNotIn(word, text)

    def test_nothing_and_nonsense(self):
        self.assertIsNotNone(judge(b"").refusal)
        self.assertIsNotNone(judge(b"\xff\xfe").refusal)
        self.assertIsNotNone(judge(b":CH1:SCALe?\x07").refusal)


class Replies(unittest.TestCase):
    def test_the_forms(self):
        self.assertEqual(reply_bytes("query", "1e+00", None), b"1e+00\n")
        self.assertEqual(reply_bytes("query", "# caps build=1\n# end", None), b"# caps build=1\n# end\n")
        self.assertEqual(reply_bytes("set", "2e+00", None), b"")                    # a set answers nothing
        self.assertEqual(reply_bytes("query", b"\x01\x02\xff", None), b"#13\x01\x02\xff\n")     # IEEE 488.2 block
        self.assertEqual(reply_bytes("query", b"", None), b"#10\n")
        self.assertEqual(reply_bytes("query", bytes(153600), None)[:8], b"#6153600")
        self.assertEqual(reply_bytes("query", "200 ��", None), b"200 ??\n")
        self.assertTrue(reply_bytes("set", None, PreconditionFailed("CH2 is OFF")).startswith(b"ERR not sent: "))
        self.assertTrue(reply_bytes("query", None, ReplyTimeout("no reply\nat all")).startswith(b"ERR failed: ReplyTimeout"))
        self.assertTrue(reply_bytes("query", None, LinkLost("gone")).startswith(b"ERR failed: "))
        self.assertEqual(reply_bytes("query", None, ReplyTimeout("a\nb")).count(b"\n"), 1)


class OnlyLoopback(unittest.TestCase):
    def test_the_server_takes_no_address(self):
        self.assertEqual(bridge.HOST, "127.0.0.1")
        self.assertNotIn("host", inspect.signature(BridgeServer).parameters)
        self.assertNotIn("host", inspect.signature(Bridge.start).parameters)
        server = BridgeServer(lambda line: b"", port=0)
        server.start()
        try:
            self.assertEqual(server.address[0], "127.0.0.1")
            self.assertGreater(server.address[1], 0)
            others = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
            others -= {"127.0.0.1"}
            for address in others:                                           # this PC's other addresses: nobody there
                with self.assertRaises(OSError, msg=address):
                    socket.create_connection((address, server.address[1]), timeout=1.0).close()
        finally:
            server.stop()


class SocketCase(ah.AppCase):
    """A Bridge on a ScopeClient of the simulator, and a real socket to it."""

    def setUp(self):
        self.client, self.sim = self.make_client(simbench.BenchSim(realistic=False, build=CAPS_BUILD))
        self.bridge = Bridge(self.client)
        self.addCleanup(self.bridge.stop)
        self.assertTrue(self.bridge.start(0), self.bridge.error)
        self.sock = self.connect()

    def connect(self):
        sock = socket.create_connection(("127.0.0.1", self.bridge.port), timeout=5.0)
        sock.setblocking(False)
        self.addCleanup(sock.close)
        ah.pump(lambda: self.bridge.peer is not None or self.bridge.server.sessions > 0, "the session")
        return sock

    def read(self, sock, done, seconds=10.0):
        data = b""
        end = time.perf_counter() + seconds
        while not done(data):
            if time.perf_counter() > end:
                self.fail(f"no whole reply: {data[:200]!r}")
            ah.qapp().processEvents()
            try:
                chunk = sock.recv(65536)
                if not chunk:
                    return data
                data += chunk
            except BlockingIOError:
                time.sleep(0.001)
        return data

    def ask(self, line, done=None, sock=None):
        sock = sock or self.sock
        sock.sendall(line.encode("latin-1") + b"\n")
        return self.read(sock, done or (lambda data: data.endswith(b"\n")))

    @staticmethod
    def report(data):
        return data.endswith(b"# end\n")

    @staticmethod
    def block(data):
        if len(data) < 2 or not data.startswith(b"#"):
            return False
        digits = int(data[1:2])
        if len(data) < 2 + digits:
            return False
        return len(data) >= 2 + digits + int(data[2:2 + digits]) + 1


class ThroughTheSocket(SocketCase):
    def test_queries_come_back_and_sets_change_the_scope_and_answer_nothing(self):
        self.assertEqual(self.ask("*IDN?"), b"OWON,HDS2202S,SIM00001,V2.5.1\n")
        self.sock.sendall(b":CH1:SCALe 2V\n")                                 # a set: no reply of its own
        self.assertEqual(self.ask(":CH1:SCALe?"), b"2e+00\n")
        self.assertEqual(self.sim._tip(0), 2.0)
        self.assertIn((":CH1:SCALe", "2V"), self.client.sets)
        caps = parse_caps(self.ask(":DECode? C", self.report).decode("ascii"))
        self.assertEqual(caps.build, CAPS_BUILD)
        rows = parse_rows(self.ask(":DECode? R TRIGGER", self.report).decode("ascii"))
        self.assertEqual(rows.value("Source"), "CH1")
        head = self.ask(":DATa:WAVe:SCReen:HEAD?", self.block)
        digits = int(head[1:2])
        length = int(head[2:2 + digits])
        payload = head[2 + digits:2 + digits + length]
        self.assertTrue(payload.startswith(b"{") and payload.endswith(b"}"), payload[:40])
        self.assertTrue(head.endswith(b"\n"))
        self.assertEqual(self.sim.crashes, [])

    def test_lines_end_with_lf_or_crlf_and_blank_lines_are_skipped(self):
        self.sock.sendall(b"\r\n\n  \n*IDN?\r\n")
        self.assertEqual(self.read(self.sock, lambda d: d.endswith(b"\n")), b"OWON,HDS2202S,SIM00001,V2.5.1\n")

    def test_every_forbidden_form_is_refused_and_the_scope_receives_nothing(self):
        ah.pump(lambda: self.client.outstanding == 0, "idle")
        before = list(self.sim.received)
        for text in FORBIDDEN:
            reply = self.ask(text)
            self.assertTrue(reply.startswith(b"ERR refused: "), (text, reply))
            self.assertEqual(reply.count(b"\n"), 1, (text, reply))
        ah.pump_for(0.05)
        self.assertEqual(self.sim.received, before)
        self.assertEqual(self.client.sets, [])
        self.assertEqual((self.sim.crashes, self.sim.updates_armed, self.sim.reboots, self.sim.gen_changes), ([], 0, 0, 0))
        self.assertEqual(self.sim.s["gen"]["out"], "OFF")
        rows = self.client.log.exchanges()
        self.assertTrue(any(r.sent == ":SECurity ON (bridge)" and "refused" in r.reply for r in rows))
        self.assertEqual(self.ask("*IDN?"), b"OWON,HDS2202S,SIM00001,V2.5.1\n")          # and it goes on

    def test_a_long_line_is_refused_and_the_next_one_taken(self):
        self.sock.sendall(b":CH1:SCALe?" + b" " * 5000 + b"\n")
        reply = self.read(self.sock, lambda d: d.endswith(b"\n"))
        self.assertTrue(reply.startswith(b"ERR refused: "), reply)
        self.assertEqual(self.ask("*IDN?"), b"OWON,HDS2202S,SIM00001,V2.5.1\n")

    def test_while_the_app_is_in_the_middle_of_something_nothing_is_sent(self):
        ah.pump(lambda: self.client.outstanding == 0, "idle")
        before = len(self.sim.received)
        self.bridge.blocked = lambda: "the capture loop is running"
        self.assertEqual(self.ask("*IDN?"), b"ERR busy: the capture loop is running\n")
        self.assertEqual(self.ask(":CH1:SCALe 5V"), b"ERR busy: the capture loop is running\n")    # a set too
        self.assertEqual(len(self.sim.received), before)
        self.bridge.blocked = lambda: ""
        self.assertEqual(self.ask("*IDN?"), b"OWON,HDS2202S,SIM00001,V2.5.1\n")

    def test_a_refusal_of_the_link_comes_back_as_an_error_line(self):
        self.sock.sendall(b":CH2:DISPlay OFF\n")
        reply = self.ask(":CH2:SCALe 1V", lambda d: d.endswith(b"\n"))           # V/div only on a channel that is on
        self.assertTrue(reply.startswith(b"ERR not sent: "), reply)

    def test_no_scope(self):
        self.client.close()
        ah.pump(lambda: not self.client.connected, "closed")
        self.assertTrue(self.ask("*IDN?").startswith(b"ERR not sent: no scope connected"))

    def test_one_client_at_a_time(self):
        other = socket.create_connection(("127.0.0.1", self.bridge.port), timeout=5.0)
        self.addCleanup(other.close)
        other.settimeout(5.0)
        data = b""
        while True:
            chunk = other.recv(1024)
            if not chunk:
                break
            data += chunk
        self.assertTrue(data.startswith(b"ERR busy: "), data)
        self.assertEqual(self.ask("*IDN?"), b"OWON,HDS2202S,SIM00001,V2.5.1\n")     # the first one goes on
        self.sock.close()
        ah.pump(lambda: self.bridge.peer is None, "the first client gone")
        third = self.connect()
        self.assertEqual(self.ask("*IDN?", sock=third), b"OWON,HDS2202S,SIM00001,V2.5.1\n")

    def test_stop_closes_the_port_and_start_opens_it_again(self):
        port = self.bridge.port
        self.bridge.stop()
        self.assertFalse(self.bridge.running)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1.0).close()
        self.assertTrue(self.bridge.start(port), self.bridge.error)
        sock = self.connect()
        self.assertEqual(self.ask("*IDN?", sock=sock), b"OWON,HDS2202S,SIM00001,V2.5.1\n")

    def test_a_port_in_use_or_out_of_range(self):
        second = Bridge(self.client)
        self.addCleanup(second.stop)
        self.assertFalse(second.start(self.bridge.port))
        self.assertIn(str(self.bridge.port), second.error)
        for port in (-1, 65536, "5025", None, True):
            self.assertFalse(second.start(port), port)
        self.assertFalse(second.running)

    def test_what_it_says_of_itself(self):
        self.assertIn(f"127.0.0.1:{self.bridge.port}", self.bridge.status())
        self.assertIn("connected", self.bridge.status())
        self.ask("*IDN?")
        self.ask(":SECurity ON")
        self.assertEqual((self.bridge.lines, self.bridge.refused), (2, 1))


class InTheApp(BenchCase):
    def free_port(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def test_off_by_default_and_the_switch_on_the_device_page(self):
        bench, sim = self.make_bench(simbench.BenchSim(realistic=False, build=CAPS_BUILD))
        self.assertFalse(bench.bridge.running)
        bench.device.show()
        d = bench.device.dialog
        d.view.chosen.emit("bridge")
        self.assertIs(d.pages.currentWidget(), d.bridge_page)
        self.assertFalse(d.bridge_on.isChecked())
        self.assertEqual(d.bridge_port.value(), bridge.DEFAULT_PORT)
        port = self.free_port()
        d.bridge_port.setValue(port)
        d.bridge_on.click()
        self.assertTrue(bench.bridge.running)
        self.assertEqual(bench.bridge.port, port)
        self.assertTrue(d.bridge_on.isChecked())
        self.assertFalse(d.bridge_port.isEnabled())                            # the port is chosen while it is off
        self.assertIn(f"127.0.0.1:{port}", d.bridge_status.text())
        bench.refresh_chrome()
        self.assertIn(f"SCPI bridge 127.0.0.1:{port}", bench.view.status.texts()[0])
        d.bridge_on.click()
        self.assertFalse(bench.bridge.running)
        self.assertNotIn("SCPI bridge", bench.view.status.texts()[0])
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1.0).close()

    def test_busy_while_the_capture_loop_runs(self):
        bench, sim = self.make_bench(simbench.BenchSim(realistic=False, build=CAPS_BUILD))
        self.assertEqual(bench._bridge_blocked(), "")
        bench.hold_live("multimeter")                                          # the meter page's polling is no transaction
        self.assertEqual(bench._bridge_blocked(), "")
        bench.release_live("multimeter")
        bench.hold_live("link speed")
        self.assertIn("link speed", bench._bridge_blocked())
        bench.release_live("link speed")
        bench.mode_chosen("loop", start=True)
        self.loop_to(bench, 1)
        self.assertIn("capture loop", bench._bridge_blocked())
        self.stop_loop(bench)
        self.assertEqual(bench._bridge_blocked(), "")

    def test_the_app_ending_stops_it(self):
        bench, sim = self.make_bench(simbench.BenchSim(realistic=False, build=CAPS_BUILD))
        port = self.free_port()
        self.assertTrue(bench.bridge.start(port))
        bench.shutdown()
        self.assertFalse(bench.bridge.running)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1.0).close()


class CommandLine(unittest.TestCase):
    def test_the_option(self):
        self.assertIsNone(appmod.parse([]).bridge)
        self.assertEqual(appmod.parse(["--bridge"]).bridge, 5025)
        self.assertEqual(appmod.parse(["--bridge", "6000"]).bridge, 6000)
        self.assertEqual(appmod.parse(["--sim", "--bridge", "5026"]).bridge, 5026)
        for bad in ("0", "65536", "x", "-5"):
            with self.assertRaises(SystemExit, msg=bad):
                appmod.parse(["--bridge", bad])


if __name__ == "__main__":
    unittest.main()
