"""`:DECode PROTO Pulse`, the software pulse trigger of the patch (fw/analyze.c, builds from 28921840 on):
the word in the command table, and the simulator, which knows the mode from that build on. A build
from before it finds no mode of that name and stays in the one it has (fw/decode_ui.c, case 'p')."""
import unittest

import helpers  # noqa: F401
from scopelink import SimScope, gate, table
from scopelink.errors import BadArgument
from scopelink.sim import PULSE_BUILD
from scopelink.table import build_set


class PulseMode(unittest.TestCase):
    def test_the_word_is_in_the_table_in_one_spelling(self):
        self.assertEqual(build_set(":DECode", "PROTO Pulse").data, b":DECode PROTO Pulse")
        self.assertEqual(gate.check(b":DECode PROTO Pulse"), (":DECode", table.SET, "PROTO Pulse"))
        for word in ("PROTO PULSE", "PROTO pulse", "PROTO Pul", "PROTO Pulse 1"):
            with self.assertRaises(BadArgument, msg=word):
                build_set(":DECode", word)

    def test_the_simulator_knows_it_from_its_build_on(self):
        self.assertEqual(PULSE_BUILD, 28921840)
        sim = SimScope(build=PULSE_BUILD)
        sim.feed(b":DECode PROTO Pulse")
        self.assertEqual(sim.dec["proto"], "Pulse")
        sim.feed(b":DECode PROTO Meas")
        self.assertEqual(sim.dec["proto"], "Meas")
        old = SimScope(build=28918724)
        old.feed(b":DECode PROTO Mask")
        old.feed(b":DECode PROTO Pulse")
        self.assertEqual(old.dec["proto"], "Mask")
        self.assertEqual(sim.crashes + old.crashes, [])


if __name__ == "__main__":
    unittest.main()
