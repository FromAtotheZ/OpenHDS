"""The Sensors part of the Multimeter page on the simulated scope: what it reads, what Send sends (one checked
`:DECode SENsor` per setting that differs, the sensor last), what it refuses (an old build, a value the firmware
does not take), and what the form shows. Nothing here can reach a real scope (app_helpers)."""
import app_helpers as ah
from scopeapp import simbench
from scopeapp.sensors import Sensors
from scopeapp.views.sensorsview import SensorBox
from scopelink import sensors as sm
from test_app_gui import BenchCase


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


def sensor_sets(sim):
    return [c for c in sent(sim) if c.startswith(":DECode SEN")]


class Controller(ah.AppCase):
    def make(self, build=sm.SENSOR_BUILD):
        sim = simbench.BenchSim(realistic=False, build=build)
        client, sim = self.make_client(sim)
        s = Sensors(client)
        return s, client, sim

    def settle(self, s, client):
        ah.pump(lambda: not s.asking and not s.waiting and client.outstanding == 0, "the sensors to settle")

    def test_reads_the_scope(self):
        s, client, sim = self.make()
        sim.sensor.update(kind="tc", type="J", cj=22)
        self.assertTrue(s.refresh())
        self.settle(s, client)
        self.assertEqual((s.state["kind"], s.state["type"], s.state["cj"]), ("tc", "J", 22))
        self.assertEqual(sent(sim).count(":DECode? S"), 1)
        self.assertEqual(sensor_sets(sim), [])

    def test_send_only_what_differs_then_read_again(self):
        s, client, sim = self.make()
        s.refresh()
        self.settle(s, client)
        wanted = dict(s.state, kind="scale", m="6250", b="-25", sunit="kPa", alarm="above", hi="90")
        words = s.send(wanted)
        self.settle(s, client)
        self.assertEqual(words, ["SENsor M 6250", "SENsor B -25", "SENsor SU kPa", "SENsor ALARM ABOVE", "SENsor HI 90", "SENsor SCALE"])
        self.assertEqual(sensor_sets(sim), [":DECode " + w for w in words])
        self.assertEqual((sim.sensor["kind"], sim.sensor["m"], sim.sensor["sunit"], sim.sensor["hi"]), ("scale", "6250", "kPa", "90"))
        self.assertEqual((s.state["kind"], s.state["m"], s.state["alarm"]), ("scale", "6250", "above"))
        self.assertTrue(s.note[1], s.note)
        self.assertEqual(s.send(dict(s.state)), [])                  # nothing differs: nothing sent
        self.assertEqual(len(sensor_sets(sim)), len(words))

    def test_a_value_the_firmware_does_not_take_is_not_sent(self):
        s, client, sim = self.make()
        s.refresh()
        self.settle(s, client)
        for bad in ({"m": "1e3"}, {"sunit": "%"}, {"cj": 60}, {"ma0": "60"}, {"hi": "1.1234567"}):
            self.assertEqual(s.send(dict(s.state, **bad)), [], bad)
            self.assertFalse(s.note[1])
            self.assertIn("not sent", s.note[0])
        self.assertEqual(sensor_sets(sim), [])

    def test_the_loop_range_is_sent_as_m_and_b(self):
        s, client, sim = self.make()
        s.refresh()
        self.settle(s, client)
        words = s.send(dict(s.state, kind="loop", range_lo="-50", range_hi="150", sunit="C"))
        self.settle(s, client)
        self.assertEqual(words, ["SENsor M 2", "SENsor B -50", "SENsor SU C", "SENsor LOOP"])
        self.assertEqual((sim.sensor["kind"], sim.sensor["m"], sim.sensor["b"], sim.sensor["sunit"]), ("loop", "2", "-50", "C"))
        self.assertEqual(sm.loop_range(s.state["m"], s.state["b"]), ("-50", "150"))
        self.assertEqual(s.send(dict(s.state, range_lo="-50", range_hi="150")), [])     # the same range: nothing sent
        self.assertEqual(s.send(dict(s.state, range_lo="-50", range_hi="1e3")), [])     # no number: not sent
        self.assertIn("Range high", s.note[0])
        self.assertEqual(len(sensor_sets(sim)), len(words))

    def test_show_on_screen_is_sent(self):
        s, client, sim = self.make(build=sm.SCOPE_BUILD)
        s.refresh()
        self.settle(s, client)
        self.assertEqual(s.state["scope"], "off")
        words = s.send(dict(s.state, scope="on"))
        self.settle(s, client)
        self.assertEqual(words, ["SENsor SCOPE ON"])
        self.assertEqual((sim.sensor["scope"], s.state["scope"]), ("on", "on"))

    def test_show_on_screen_is_not_sent_to_a_build_without_it(self):
        s, client, sim = self.make(build=sm.SCOPE_BUILD - 1)
        s.refresh()
        self.settle(s, client)
        self.assertNotIn("scope", s.state)
        self.assertEqual(s.send(dict(s.state, scope="on")), [])
        self.assertEqual(sensor_sets(sim), [])

    def test_an_older_build_is_left_alone(self):
        s, client, sim = self.make(build=sm.SENSOR_BUILD - 50000)
        self.assertIn("build", s.why_not())
        self.assertFalse(s.refresh())
        self.assertEqual(s.send({"kind": "tc"}), [])
        ah.pump_for(0.1)
        self.assertNotIn(":DECode? S", sent(sim))
        self.assertEqual(sensor_sets(sim), [])


class Form(ah.AppCase):
    def test_fill_and_wanted_round_trip(self):
        box = SensorBox()
        state = dict(sm.DEFAULTS, kind="db", ref="v", alarm="outside", hi="2", lo="-1.5", m="3", sunit="bar", cj=30)
        box.fill(state)
        w = box.wanted()
        for name in sm.SETTINGS:
            self.assertEqual(w[name], state[name], name)
        self.assertFalse(box.edited)

    def test_the_rows_follow_the_sensor_and_the_alarm(self):
        box = SensorBox()
        box.show()
        for kind, rows in (("tc", {"type", "cj", "tunit"}), ("rtd", {"rtd", "tunit"}), ("db", {"ref"}),
                           ("loop", {"rlo", "rhi", "sunit", "ma0", "ma100"}),
                           ("scale", {"m", "b", "sunit"}), ("clamp", {"mva"}), ("off", set())):
            box.fill(dict(sm.DEFAULTS, kind=kind))
            shown = {n for n, r in box.rows.items() if r.isVisibleTo(box) and n not in ("hi", "lo")}
            self.assertEqual(shown, rows, kind)
        for alarm, rows in (("off", set()), ("above", {"hi"}), ("below", {"lo"}), ("outside", {"hi", "lo"})):
            box.fill(dict(sm.DEFAULTS, alarm=alarm))
            self.assertEqual({n for n in ("hi", "lo") if box.rows[n].isVisibleTo(box)}, rows, alarm)

    def test_the_loop_range_in_the_form(self):
        box = SensorBox()
        box.show()
        state = dict(sm.DEFAULTS, kind="loop", m="0.1", b="0", sunit="bar", ma0="4.000", ma100="20.000")
        box.fill(state)
        self.assertEqual((box.fields["rlo"].text(), box.fields["rhi"].text()), ("0", "10"))
        visible = sorted((n for n in box.rows if box.rows[n].isVisibleTo(box) and n not in ("hi", "lo")),
                         key=lambda n: box.section.rows.indexOf(box.rows[n]))
        self.assertEqual([box.rows[n].layout().itemAt(0).widget().text() for n in visible],
                         ["Range low", "Range high", "Unit", "Low current", "High current"])   # as the scope's list has them
        self.assertEqual(sm.commands(state, sm.with_loop_range(state, box.wanted())), [])
        box.fields["rhi"].setText("16")
        self.assertEqual(sm.commands(state, sm.with_loop_range(state, box.wanted())), ["SENsor M 0.16"])

    def test_show_on_screen_in_the_form(self):
        box = SensorBox()
        box.show()
        box.fill(dict(sm.DEFAULTS, scope="on"))
        self.assertTrue(box.screen_section.isVisibleTo(box))
        self.assertEqual(box.fields["scope"].value, "on")
        self.assertEqual(box.wanted()["scope"], "on")
        box.fields["scope"].chosen.emit("off")
        self.assertTrue(box.edited)
        self.assertEqual(box.wanted()["scope"], "off")
        older = {k: v for k, v in sm.DEFAULTS.items() if k != "scope"}    # a build from before Show on screen
        box.fill(older)
        self.assertFalse(box.screen_section.isVisibleTo(box))
        self.assertNotIn("scope", box.wanted())

    def test_the_scope_line(self):
        line = SensorBox.scope_line
        self.assertEqual(line(None), "on the scope: not read yet")
        self.assertEqual(line(dict(sm.DEFAULTS, kind="scale", val="2.468", vunit="bar", fits=True, alarm="above", trip=1, file="ok")),
                         "on the scope: Scale · 2.468 bar · ALARM: above the high limit")
        self.assertEqual(line(dict(sm.DEFAULTS, kind="rtd", val=None, fits=False, trip=0, file="pending")),
                         "on the scope: RTD · the meter is not in Ohm · METER.TXT: pending")


class OnTheBench(BenchCase):
    def test_the_page_reads_and_send_sends(self):
        sim = simbench.BenchSim(realistic=False, build=sm.SENSOR_BUILD)
        sim.s["mode"] = "DMM"
        bench, sim = self.make_bench(sim)
        bench.window.nav.instruments["meter"].click()
        ah.pump(lambda: bench.sensors.state is not None, "the sensor settings")
        box = bench.window.meter.sensor_box
        self.assertEqual(box.kind.value, "off")
        box.fields["m"].setText("2")
        box.fields["m"].textEdited.emit("2")
        box.kind.chosen.emit("scale")
        self.assertTrue(box.edited)
        box.send.click()
        ah.pump(lambda: sim.sensor["kind"] == "scale" and not bench.sensors.waiting, "the settings to arrive")
        self.assertEqual(sim.sensor["m"], "2")
        self.assertEqual(sensor_sets(sim), [":DECode SENsor M 2", ":DECode SENsor SCALE"])
