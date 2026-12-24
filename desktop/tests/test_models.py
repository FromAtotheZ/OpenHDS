"""The models of the HDS200 / HDS300 family (scopelink.models): the data, the limits the link keeps
for each model, and the simulator playing each of them. Every scope here is a simulator."""
import unittest

import helpers
from helpers import WAIT
from scopelink import SimScope, models, parsers
from scopelink.errors import NotAvailable, NotOnThisModel
from scopelink.table import TABLE, TIMEBASES, build_query, build_set, sample_arguments

# What the project's emulator measured for each model name: name on the case, the fastest timebase,
# how many timebases, whether there is a generator. The data module is a copy of these measurements.
MEASURED = {
    "HDS2202S_LS": ("HDS2202S", "1.0ns", 37, True),
    "HDS2202SE_LS": ("HDS3202S", "1.0ns", 37, True),
    "HDS2202_LS": ("HDS2202", "1.0ns", 37, False),
    "HDS2102S_LS": ("HDS2102S", "2.0ns", 36, True),
    "HDS2102SE_LS": ("HDS310S", "2.0ns", 36, True),
    "HDS2102_LS": ("HDS2102", "2.0ns", 36, False),
    "HDS242S_1": ("HDS242S", "5.0ns", 35, True),
    "HDS242_1": ("HDS242", "5.0ns", 35, False),
    "HDS272S_1": ("HDS272S", "5.0ns", 35, True),
    "HDS272_1": ("HDS272", "5.0ns", 35, False),
    "HDS272SE_1": ("HDS307S", "5.0ns", 35, True),
    "HDS252_1": ("HO52", "5.0ns", 35, False),           # sold by Hanmatek
}
# the major version of the stock firmware each board line runs
MAJOR = {"1.0ns": 2, "2.0ns": 4, "5.0ns": 8}
WITHOUT_GENERATOR = [name for name, (_, _, _, gen) in MEASURED.items() if not gen]
GENERATOR_PATHS = [path for path in TABLE if path.startswith(":FUNCtion") or path == ":CHANnel"]


def every_command(path):
    """Every command of a table entry: each set the samples make and each form of its query."""
    entry = TABLE[path]
    out = [build_set(path, value) for value in sample_arguments(entry)] if entry.can_set else []
    if entry.can_query:
        out += [build_query(path, arg) for arg in [None, *entry.query_args]]
    return out


class Data(unittest.TestCase):
    def test_every_measured_model_and_nothing_else(self):
        self.assertEqual(set(models.MODELS), set(MEASURED))
        for name, (display, fastest, count, generator) in MEASURED.items():
            m = models.MODELS[name]
            self.assertEqual((m.name, m.display, m.timebases[0], len(m.timebases), m.timebases[-1], m.generator),
                             (name, display, fastest, count, "1000s", generator), name)
            self.assertIs(models.BY_DISPLAY[display], m)

    def test_timebases_are_the_slow_end_of_the_tables_list_in_its_order(self):
        for m in models.MODELS.values():
            self.assertEqual(m.timebases, TIMEBASES[len(TIMEBASES) - len(m.timebases):], m.name)
        self.assertEqual(models.MODELS["HDS2202S_LS"].timebases, TIMEBASES)      # the table's list is the widest

    def test_the_generator_follows_the_stock_firmwares_own_test(self):
        """An `S` after the fourth character of the name before the `_`."""
        for m in models.MODELS.values():
            self.assertEqual(m.generator, "S" in m.name.split("_")[0][4:], m.name)

    def test_the_major_version_of_each_board_line(self):
        for name, (_, fastest, _, _) in MEASURED.items():
            m = models.MODELS[name]
            self.assertEqual(m.major, MAJOR[fastest], name)
            self.assertRegex(m.version, r"^V%d\.\d+\.\d+$" % m.major)
        self.assertEqual(models.MODELS["HDS2202S_LS"].version, "V2.5.1")

    def test_another_makers_name_on_the_case_is_the_same_model(self):
        """The Hanmatek HO102S: `HANMATEK,HO102S,...,V4.7.1` to *IDN?, `HDS2102S_LS` to :MODel? (a real one)."""
        m = models.MODELS["HDS2102S_LS"]
        self.assertIs(models.BY_DISPLAY["HO102S"], m)
        self.assertIs(models.identify("HO102S", "HDS2102S_LS"), m)
        self.assertEqual(m.display, "HDS2102S")                                  # the model keeps OWON's name
        for model in ("HDS2202S_LS", "HDS2102_LS", "HDS2102SE_LS", "HO102S"):
            self.assertIsNone(models.identify("HO102S", model), model)

    def test_lookup_takes_either_name_and_nothing_else(self):
        m = models.MODELS["HDS2102S_LS"]
        self.assertIs(models.lookup("HDS2102S_LS"), m)
        self.assertIs(models.lookup("HDS2102S"), m)
        for text in ("", "HDS2102S_ls", "HDS2102S_LS ", "HDS1234X_LS", "DS1054Z", None):
            self.assertIsNone(models.lookup(text), repr(text))

    def test_major_of_a_version_text(self):
        self.assertEqual(models.major("V2.5.1"), 2)
        self.assertEqual(models.major("V4.7.1"), 4)
        self.assertEqual(models.major("V8.8.2"), 8)
        self.assertEqual(models.major("V12.0"), 12)
        for text in ("", "2.5.1", "V", "Vx.1", "V2.5.1 ", None):
            self.assertIsNone(models.major(text), repr(text))


class Refusal(unittest.TestCase):
    """models.refusal(model, command): why a command that the table allows is not for this model."""

    def test_timebases_of_each_model(self):
        for m in models.MODELS.values():
            for tb in TIMEBASES:
                why = models.refusal(m, build_set(":HORizontal:SCALe", tb))
                if tb in m.timebases:
                    self.assertEqual(why, "", (m.name, tb))
                else:
                    self.assertIn(f"the {m.display} has no {tb}/div", why)
                    self.assertIn(f"from {m.timebases[0]}", why)
            self.assertEqual(models.refusal(m, build_query(":HORizontal:SCALe")), "")

    def test_the_generator_of_a_model_without_one(self):
        for name in WITHOUT_GENERATOR:
            m = models.MODELS[name]
            refused = [c for path in GENERATOR_PATHS for c in every_command(path)]
            refused += [build_set(":MODe", "AG"), build_set(":DECode", "GEN DMX"), build_set(":DECode", "GEN OFF")]
            for command in refused:
                self.assertIn(f"the {m.display} has no signal generator", models.refusal(m, command), str(command))
            for command in (build_set(":MODe", "OSC"), build_set(":MODe", "DMM"), build_query(":MODe"),
                            build_set(":DECode", "RUN"), build_set(":DECode", "PROTO DMX"), build_query(":DECode"),
                            build_set(":DECode", "KEY 5"), build_query("*IDN"), build_query(":DMM:MEAS")):
                self.assertEqual(models.refusal(m, command), "", (name, str(command)))

    def test_a_model_with_a_generator_takes_every_generator_command(self):
        for m in models.MODELS.values():
            if m.generator:
                for path in GENERATOR_PATHS:
                    for command in every_command(path):
                        self.assertEqual(models.refusal(m, command), "", (m.name, str(command)))
                self.assertEqual(models.refusal(m, build_set(":DECode", "GEN RDM")), "")

    def test_no_model_no_command(self):
        self.assertIn("model of this scope is not known", models.refusal(None, build_query("*IDN")))


class LinkLimits(helpers.LinkCase):
    """The link refuses what is not for the model it is connected to, and sends nothing for it."""

    def test_the_fastest_timebase_of_each_board_line(self):
        for name, too_fast, fastest, read_back in (("HDS2102S_LS", "1.0ns", "2.0ns", "2e-09"),
                                                   ("HDS242_1", "2.0ns", "5.0ns", "5e-09"),
                                                   ("HDS272SE_1", 1e-9, "5.0ns", "5e-09")):
            link, sim = self.make(SimScope(model=name))
            before = len(sim.received)
            with self.assertRaises(NotOnThisModel) as caught:
                link.set(":HORizontal:SCALe", too_fast).result(WAIT)
            self.assertIn(f"has no {TIMEBASES[0] if too_fast == 1e-9 else too_fast}/div", str(caught.exception))
            self.assertEqual(len(sim.received), before, name)                   # nothing was written
            self.assertEqual(link.set(":HORizontal:SCALe", fastest).result(WAIT), read_back, name)
        link, sim = self.make(SimScope(model="HDS2202S_LS"))
        self.assertEqual(link.set(":HORizontal:SCALe", "1.0ns").result(WAIT), "1e-09")

    def test_a_model_without_generator_gets_no_generator_command(self):
        link, sim = self.make(SimScope(model="HDS2202_LS"))
        before = len(sim.received)
        polled = []
        poll = link.poll(":FUNCtion:FREQuency", 0.0, lambda *a: polled.append(a))
        requests = [lambda: link.query(":FUNCtion"), lambda: link.query(":CHANnel"),
                    lambda: link.set(":FUNCtion:FREQuency", 1000), lambda: link.set(":CHANnel", "ON", confirmed=True),
                    lambda: link.set(":MODe", "AG", confirmed=True), lambda: link.set(":DECode", "GEN DMX", confirmed=True)]
        for request in requests:
            with self.assertRaises(NotOnThisModel) as caught:
                request().result(WAIT)
            self.assertIn("the HDS2202 has no signal generator", str(caught.exception))
            self.assertIsInstance(caught.exception, NotAvailable)               # what callers already handle
        self.wait_for(lambda: polled, "the poll to report")
        poll.cancel()
        self.assertIsInstance(polled[0][2], NotOnThisModel)
        self.assertEqual(sim.received[before:], [])
        self.assertEqual(link.set(":MODe", "DMM", confirmed=True).result(WAIT), "DMM")     # the multimeter is there
        self.assertEqual(link.set(":HORizontal:SCALe", "1.0ns").result(WAIT), "1e-09")    # a 200 MHz board

    def test_a_model_with_generator_reads_and_sets_it(self):
        for name in ("HDS2102S_LS", "HDS307S", "HDS242S_1"):
            link, sim = self.make(SimScope(model=name))
            self.assertEqual(link.query(":CHANnel").result(WAIT), "OFF")
            self.assertEqual(link.set(":FUNCtion:FREQuency", 2500).result(WAIT), "2.500000e+03")
            self.assertEqual(sim.crashes, [])


class Simulator(unittest.TestCase):
    """SimScope(model=...) plays that model: its names, its firmware line, its limits."""

    def ask(self, sim, text):
        sim.feed(text.encode("ascii"))
        return sim.take().decode("ascii").rstrip("\n")

    def test_names_and_version_of_each_model(self):
        for name, (display, _, _, _) in MEASURED.items():
            m = models.MODELS[name]
            sim = SimScope(model=name)
            self.assertEqual(self.ask(sim, "*IDN?"), f"OWON,{display},SIM00001,{m.version}")
            self.assertEqual(self.ask(sim, ":MODel?"), name)
            self.assertIs(sim.spec, m)
            sim.feed(b":DATa:WAVe:SCReen:HEAD?")
            head = parsers.parse_head(sim.take()[4:])
            self.assertEqual(head.model, name)

    def test_the_default_is_the_hds2202s_and_the_idn_can_still_be_given(self):
        sim = SimScope()
        self.assertEqual((self.ask(sim, "*IDN?"), self.ask(sim, ":MODel?")),
                         ("OWON,HDS2202S,SIM00001,V2.5.1", "HDS2202S_LS"))
        sim = SimScope(model="HDS2102S_LS", idn="OWON,HDS2202S,SIM00002,V2.5.1")       # a scope that contradicts itself
        self.assertEqual((self.ask(sim, "*IDN?"), self.ask(sim, ":MODel?")),
                         ("OWON,HDS2202S,SIM00002,V2.5.1", "HDS2102S_LS"))

    def test_it_takes_only_the_timebases_of_its_model(self):
        sim = SimScope(model="HDS2102S_LS")
        sim.feed(b":HORizontal:SCALe 1.0ns")
        self.assertEqual(self.ask(sim, ":HORizontal:SCALe?"), "1e-03")          # refused: as it was
        self.assertEqual(sim.statuses[-1][1], 3)
        sim.feed(b":HORizontal:SCALe 2.0ns")
        self.assertEqual(self.ask(sim, ":HORizontal:SCALe?"), "2e-09")
        sim = SimScope(model="HDS242S_1")
        sim.signals[0]["freq"] = 1e9                                            # autoset wants the fastest there is
        sim.feed(b":AUToseton 1")
        self.assertEqual(self.ask(sim, ":HORizontal:SCALe?"), "5e-09")
        sim = SimScope(model="HDS2202S_LS")
        sim.signals[0]["freq"] = 1e9
        sim.feed(b":AUToseton 1")
        self.assertEqual(self.ask(sim, ":HORizontal:SCALe?"), "1e-09")

    def test_a_model_without_generator(self):
        sim = SimScope(model="HDS272_1")
        for text in (":FUNCtion SINe", ":CHANnel ON", ":FUNCtion:FREQuency 1e3"):
            sim.feed(text.encode("ascii"))
        self.assertEqual(self.ask(sim, ":FUNCtion?"), "")                      # no such node: no answer
        self.assertEqual(len(sim.rejected), 4)
        sim.feed(b":MODe AG")
        self.assertEqual(self.ask(sim, ":MODe?"), "OSC")
        sim.feed(b":DECode GEN DMX")
        self.assertEqual((sim.dec["gen"], sim.gen_changes), ("OFF", 0))
        modes = []
        for _ in range(3):                                                      # the Mode key: scope, multimeter, scope
            sim.feed(b":DECode KEY 5")
            modes.append(self.ask(sim, ":MODe?"))
        self.assertEqual(modes, ["DMM", "OSC", "DMM"])
        self.assertEqual(sim.crashes, [])
        sim = SimScope(model="HDS272S_1")
        sim.feed(b":DECode KEY 5")
        sim.feed(b":DECode KEY 5")
        self.assertEqual(self.ask(sim, ":MODe?"), "AG")


if __name__ == "__main__":
    unittest.main()
