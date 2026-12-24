"""The identity gate on connect: *IDN?, :MODel?, then :DECode? (analysis/desktop_app.md 5.5)."""
import unittest

import helpers
from helpers import WAIT
from scopelink import Firmware, LinkState, SimScope, models
from scopelink.errors import ForeignDevice, LinkLost, NotAvailable


class IdentityGate(helpers.LinkCase):
    def test_patched_firmware_with_build_id(self):
        events = []
        link, sim = self.make(SimScope(firmware="patched", build=28771234), listener=events.append)
        ident = link.identity
        self.assertEqual((ident.firmware, ident.build, ident.patch, ident.foreign),
                         (Firmware.PATCHED, 28771234, True, False))
        self.assertEqual((ident.idn, ident.model), ("OWON,HDS2202S,SIM00001,V2.5.1", "HDS2202S_LS"))
        self.assertEqual(sim.received, [b"*IDN?", b":MODel?", b":DECode?"])
        self.assertEqual(link.state, LinkState.CONNECTED)
        self.assertEqual([e.state for e in events], [LinkState.CONNECTING, LinkState.CONNECTED])
        self.assertEqual(events[-1].identity, ident)
        self.assertIn("DMX", link.query(":DECode").result(WAIT))
        self.assertEqual(len(link.query(":SNAP").result(WAIT)), 153600)

    def test_the_identity_of_the_real_scope(self):
        """What the scope answered on 2026-12-01, played back by the simulator."""
        real = helpers.real_queries()
        link, sim = self.make(SimScope(idn=real["*IDN?"], model=real[":MODel?"], build=28856937))
        ident = link.identity
        self.assertEqual((ident.firmware, ident.build, ident.patch, ident.foreign),
                         (Firmware.PATCHED, 28856937, True, False))
        self.assertEqual(ident.idn, real["*IDN?"])
        self.assertTrue(ident.idn.endswith(",V2.5.1"))

    def test_safe_mode(self):
        link, sim = self.make(SimScope(firmware="safe", build=28771234))
        ident = link.identity
        self.assertEqual((ident.firmware, ident.build, ident.patch, ident.safe, ident.foreign),
                         (Firmware.SAFE_MODE, 28771234, False, True, False))
        self.assertEqual(link.state, LinkState.CONNECTED)
        before = len(sim.received)
        for request in (lambda: link.set(":DECode", "RUN"), lambda: link.set(":DECode", "HUNT"),
                        lambda: link.set(":MEMory", "CH1"), lambda: link.query(":MEMory")):
            with self.assertRaises(NotAvailable):
                request().result(WAIT)
        self.assertEqual(len(sim.received), before)                    # refused before anything was written
        self.assertEqual(link.set(":CH1:COUPling", "AC").result(WAIT), "AC")     # stock commands work
        self.assertIn("safe mode", link.query(":DECode").result(WAIT))
        self.assertEqual(len(link.query(":SNAP").result(WAIT)), 153600)
        link.set(":DECode", "REBOOT", confirmed=True).result(WAIT)      # the way out of safe mode
        self.assertEqual(sim.reboots, 1)
        self.assertEqual(link.state, LinkState.RESTARTING)

    def test_stock_firmware(self):
        link, sim = self.make(SimScope(firmware="stock"))
        ident = link.identity
        self.assertEqual((ident.firmware, ident.build, ident.patch, ident.foreign),
                         (Firmware.STOCK, None, False, False))
        # no answer to :DECode? (an unknown node is harmless), then the probe that shows the scope is alive
        self.assertEqual(sim.received, [b"*IDN?", b":MODel?", b":DECode?", b"*IDN?"])
        self.assertEqual(link.state, LinkState.CONNECTED)
        for request in (lambda: link.query(":DECode"), lambda: link.query(":SNAP"), lambda: link.query(":MEMory"),
                        lambda: link.set(":DECode", "RUN"), lambda: link.set(":DECode", "UPDATE", confirmed=True),
                        lambda: link.set(":MEMory", "CH2")):
            with self.assertRaises(NotAvailable):
                request().result(WAIT)
        self.assertEqual(len(sim.received), 4)
        self.assertEqual(link.set(":CH1:COUPling", "AC").result(WAIT), "AC")
        self.assertEqual(sim.crashes, [])

    def test_patch_from_before_build_ids_is_not_trusted_by_default(self):
        link, sim = self.make(SimScope(firmware="patched", build=None))
        ident = link.identity
        self.assertEqual((ident.firmware, ident.build, ident.patch), (Firmware.PATCHED, None, False))
        with self.assertRaises(NotAvailable):
            link.set(":DECode", "RUN").result(WAIT)
        self.assertEqual(link.query(":CH1:SCALe").result(WAIT), "1e+00")

    def test_the_caller_decides_which_builds_it_accepts(self):
        link, sim = self.make(SimScope(firmware="patched", build=None), accept_build=lambda build: True)
        self.assertTrue(link.identity.patch)
        link.set(":DECode", "PROTO UART").result(WAIT)
        link2, sim2 = self.make(SimScope(firmware="patched", build=100), accept_build=lambda build: build in (200, 300))
        self.assertEqual((link2.identity.firmware, link2.identity.build, link2.identity.patch),
                         (Firmware.PATCHED, 100, False))
        with self.assertRaises(NotAvailable):
            link2.query(":SNAP").result(WAIT)
        link3, sim3 = self.make(SimScope(firmware="safe", build=100), accept_build=lambda build: build in (200, 300))
        with self.assertRaises(NotAvailable):                           # safe mode of a build nobody vouched for
            link3.set(":DECode", "REBOOT", confirmed=True).result(WAIT)
        self.assertEqual(sim3.reboots, 0)

    def refuses_everything(self, link, sim, sent):
        """After the identity queries nothing at all goes to a device that is not this scope."""
        self.assertEqual(sim.received, sent)
        self.assertTrue(link.identity.foreign)
        self.assertFalse(link.identity.patch)
        self.assertEqual(link.state, LinkState.FOREIGN)
        polled = []
        link.poll(":TRIGger:STATus", 0.0, lambda *a: polled.append(a))
        for request in (lambda: link.query(":CH1:SCALe"), lambda: link.query("*IDN"), lambda: link.query(":MODel"),
                        lambda: link.query(":DATa:WAVe:SCReen:HEAD"), lambda: link.query(":DECode"),
                        lambda: link.query(":SNAP"), lambda: link.set(":CH1:SCALe", "1V"),
                        lambda: link.set(":RUNNing", "STOP"), lambda: link.set("*RST", confirmed=True),
                        lambda: link.set(":AUToseton", confirmed=True),
                        lambda: link.set(":DECode", "REBOOT", confirmed=True)):
            with self.assertRaises(ForeignDevice):
                request().result(WAIT)
        self.wait_for(lambda: link._transport.closed, "the device to be released")
        self.assertEqual(sim.received, sent)
        self.assertEqual(polled, [])

    def test_foreign_model_in_idn_nothing_more_is_sent(self):
        events = []
        link, sim = self.make(SimScope(idn="OWON,HDS1234X,SIM00002,V4.0.1"), listener=events.append)
        self.assertEqual(link.identity.firmware, Firmware.UNKNOWN)
        self.assertEqual(link.identity.idn, "OWON,HDS1234X,SIM00002,V4.0.1")     # what did answer is still reported
        self.assertEqual((link.identity.model_name, link.identity.display_name, link.identity.spec), ("", "", None))
        self.assertEqual([e.state for e in events], [LinkState.CONNECTING, LinkState.FOREIGN])
        self.assertEqual(events[-1].identity, link.identity)
        self.refuses_everything(link, sim, [b"*IDN?"])                  # not even :MODel? was tried on it

    def test_another_makers_instrument_gets_nothing_more(self):
        for idn in ("RIGOL TECHNOLOGIES,DS1054Z,SIM00003,00.04.04", "OWON", "", "OWON,HDS2202S_LS,SIM00004,V2.5.1"):
            link, sim = self.make(SimScope(idn=idn))
            self.refuses_everything(link, sim, [b"*IDN?"])

    def test_foreign_model_string_nothing_more_is_sent(self):
        link, sim = self.make(SimScope(model="HDS1234X_LS", idn="OWON,HDS2202S,SIM00002,V2.5.1"))
        self.assertEqual(link.identity.model, "HDS1234X_LS")
        self.refuses_everything(link, sim, [b"*IDN?", b":MODel?"])      # no :DECode? on an unknown tree

    def test_idn_and_model_must_name_the_same_scope(self):
        """Each name is known, but *IDN? and :MODel? disagree: a scope that contradicts itself gets nothing."""
        for idn, model in (("OWON,HDS2202S,SIM00002,V2.5.1", "HDS2102S_LS"), ("OWON,HDS2102S,SIM00002,V4.7.1", "HDS2202S_LS"),
                           ("OWON,HDS3202S,SIM00002,V2.5.1", "HDS2202S_LS"), ("OWON,HDS2202,SIM00002,V2.5.1", "HDS2202S")):
            link, sim = self.make(SimScope(model=model, idn=idn))
            self.assertIsNone(link.identity.spec, (idn, model))
            self.refuses_everything(link, sim, [b"*IDN?", b":MODel?"])

    def test_both_model_spellings_are_this_scope(self):
        for model in ("HDS2202S_LS", "HDS2202S"):
            link, sim = self.make(SimScope(model=model))
            self.assertFalse(link.identity.foreign, model)
            self.assertEqual((link.identity.model_name, link.identity.display_name), ("HDS2202S_LS", "HDS2202S"))

    def test_the_hanmatek_ho102s_is_the_hds2102s(self):
        """Its *IDN? names it HO102S, its :MODel? HDS2102S_LS (a real one, patched, build 30469525)."""
        spec = models.MODELS["HDS2102S_LS"]
        for firmware, kind in (("patched", Firmware.PATCHED), ("safe", Firmware.SAFE_MODE), ("stock", Firmware.STOCK)):
            link, sim = self.make(SimScope(model="HDS2102S_LS", firmware=firmware, idn="HANMATEK,HO102S,SIM00005,V4.7.1"))
            ident = link.identity
            self.assertEqual((ident.foreign, ident.firmware, link.state), (False, kind, LinkState.CONNECTED), firmware)
            self.assertIs(ident.spec, spec)
            self.assertEqual((ident.model_name, ident.display_name), ("HDS2102S_LS", "HDS2102S"))
        link, sim = self.make(SimScope(model="HDS2202S_LS", idn="HANMATEK,HO102S,SIM00005,V4.7.1"))
        self.assertIsNone(link.identity.spec)                       # an HO102S that names another model gets nothing
        self.refuses_everything(link, sim, [b"*IDN?", b":MODel?"])

    def test_every_model_of_the_family_in_every_firmware_state(self):
        """One program on every model of the HDS200 / HDS300 family: each one is let in, as each firmware."""
        for name, spec in models.MODELS.items():
            for firmware, kind in (("patched", Firmware.PATCHED), ("safe", Firmware.SAFE_MODE), ("stock", Firmware.STOCK)):
                link, sim = self.make(SimScope(model=name, firmware=firmware))
                ident = link.identity
                self.assertEqual((ident.foreign, ident.firmware, link.state), (False, kind, LinkState.CONNECTED),
                                 (name, firmware))
                self.assertEqual((ident.model, ident.model_name, ident.display_name), (name, name, spec.display))
                self.assertIs(ident.spec, spec)
                self.assertEqual(ident.idn.split(",")[1], spec.display)
                gate = [b"*IDN?", b":MODel?", b":DECode?"] + ([b"*IDN?"] if firmware == "stock" else [])
                self.assertEqual(sim.received, gate, (name, firmware))
            link, sim = self.make(SimScope(model=spec.display))       # :MODel? in the name on the case: the same scope
            self.assertEqual((link.identity.foreign, link.identity.model_name), (False, name))

    def test_an_unexpected_decode_reply_is_an_unknown_firmware(self):
        class Odd(SimScope):
            def _decode_query(self):
                self._out(b"hello\n")
        link, sim = self.make(Odd())
        self.assertEqual(link.identity.firmware, Firmware.UNKNOWN)
        self.refuses_everything(link, sim, [b"*IDN?", b":MODel?", b":DECode?"])

    def test_requests_queued_before_a_foreign_device_identified_itself(self):
        link, sim = self.make(SimScope(idn="OWON,HDS1234X,SIM00002,V4.0.1"), connect=False)
        queued = [link.query(":CH1:SCALe"), link.set(":RUNNing", "STOP")]
        link.connect().result(WAIT)
        for f in queued:
            with self.assertRaises(ForeignDevice):
                f.result(WAIT)
        self.assertEqual(sim.received, [b"*IDN?"])

    def test_a_scope_that_does_not_answer(self):
        events = []
        sim = SimScope()
        sim.go_silent()
        link, sim = self.make(sim, listener=events.append, connect=False)
        with self.assertRaises(LinkLost):
            link.connect().result(WAIT)
        self.assertEqual(sim.received, [b"*IDN?", b"*IDN?"])            # the command, one probe, then nothing
        self.assertEqual(link.state, LinkState.LOST)
        self.assertEqual([e.state for e in events], [LinkState.CONNECTING, LinkState.LOST])
        self.assertIsNone(link.identity)

    def test_a_device_that_is_not_there(self):
        sim = SimScope()
        sim.disappear()
        link, sim = self.make(sim, connect=False)
        with self.assertRaises(LinkLost):
            link.connect().result(WAIT)
        self.assertEqual(link.state, LinkState.LOST)

    def test_one_slow_idn_reply_is_survived(self):
        sim = SimScope()
        sim.drop_replies(1)
        link, sim = self.make(sim)
        self.assertEqual(link.identity.firmware, Firmware.PATCHED)
        self.assertEqual(sim.received[:2], [b"*IDN?", b"*IDN?"])


if __name__ == "__main__":
    unittest.main()
