"""The Remote screen: which keys exist and which ask first, the picture arithmetic, and the
controller (picture state, keys, refresh after a key) on the simulated scope."""
import os
import tempfile
import unittest

import app_helpers as ah
import numpy as np

from scopelink.errors import BadArgument
from scopelink import table as command_table
from scopeapp import keys, screenshot, simbench
from scopeapp.remote import Remote


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


class KeyRules(unittest.TestCase):
    def test_every_key_of_the_panel_but_system(self):
        self.assertEqual(sorted(k.number for k in keys.KEYS), [1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15, 16, 17, 18])
        self.assertNotIn(keys.SYSTEM, keys.BY_NUMBER)
        self.assertNotIn("System", keys.BY_NAME)
        self.assertEqual(len({k.name for k in keys.KEYS}), len(keys.KEYS))

    def test_the_groups_as_the_screen_lays_them_out(self):
        self.assertEqual([k.name for k in keys.group("soft")], ["F1", "F2", "F3", "F4"])
        self.assertEqual([k.name for k in keys.group("menu")], ["Mode", "CH", "Hori", "Trigger", "Measure", "Save", "Back",
                                                               "Auto"])
        self.assertEqual([k.name for k in keys.group("run")], ["Run / Stop"])
        self.assertEqual([(k.name, k.number) for k in keys.group("arrow")],
                         [("Up", 11), ("Down", 12), ("Left", 13), ("Right", 14)])

    def test_numbers_follow_the_firmware(self):
        for name, number in (("F1", 1), ("F4", 4), ("Mode", 5), ("CH", 6), ("Hori", 7), ("Back", 8), ("Save", 10),
                             ("Measure", 15), ("Auto", 16), ("Trigger", 17), ("Run / Stop", 18)):
            self.assertEqual(keys.BY_NAME[name].number, number, name)

    def test_mode_and_auto_ask_first_and_nothing_else_does(self):
        self.assertEqual([k.name for k in keys.KEYS if keys.asks_first(k.number)], ["Mode", "Auto"])

    def test_what_is_sent_is_a_table_command(self):
        for key in keys.KEYS:
            command = command_table.build_set(keys.PATH, keys.value(key.number))
            self.assertEqual(str(command), f":DECode KEY {key.number}")
            self.assertIsNone(keys.refusal(key.number))

    def test_system_and_what_is_no_key_cannot_be_sent(self):
        self.assertIn("System key", keys.refusal(9))
        for number in (0, 19, 99, -1):
            self.assertIsNotNone(keys.refusal(number), number)
        with self.assertRaises(BadArgument):
            command_table.build_set(keys.PATH, keys.value(9))


class Picture(unittest.TestCase):
    def test_rgb565_low_byte_first(self):
        pixels = np.zeros((240, 320), dtype="<u2")
        pixels[0, 0], pixels[0, 1], pixels[0, 2], pixels[0, 3] = 0xF800, 0x07E0, 0x001F, 0xFFFF
        pixels[239, 319] = 0x8410                                # mid grey: 16, 32, 16
        rgb = screenshot.to_rgb(pixels.tobytes())
        self.assertEqual(rgb.shape, (240, 320, 3))
        self.assertEqual([tuple(int(v) for v in rgb[0, k]) for k in range(4)],
                         [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)])
        self.assertEqual(tuple(int(v) for v in rgb[239, 319]), (132, 130, 132))
        self.assertEqual(tuple(int(v) for v in rgb[100, 100]), (0, 0, 0))

    def test_there_and_back(self):
        rng = np.random.default_rng(5)
        data = rng.integers(0, 65536, 320 * 240).astype("<u2").tobytes()
        self.assertEqual(screenshot.from_rgb(screenshot.to_rgb(data)), data)

    def test_what_is_no_picture_is_refused(self):
        for bad in (b"", bytes(153599), bytes(153601), None, "text"):
            with self.assertRaises(screenshot.NotAScreen):
                screenshot.to_rgb(bad)

    def test_as_an_image(self):
        ah.qapp()
        pixels = np.full((240, 320), 0x07E0, dtype="<u2")
        pixels[10, 20] = 0xF800
        image = screenshot.to_image(pixels.tobytes())
        self.assertEqual((image.width(), image.height()), (320, 240))
        self.assertEqual(image.pixelColor(20, 10).getRgb()[:3], (255, 0, 0))
        self.assertEqual(image.pixelColor(21, 10).getRgb()[:3], (0, 255, 0))


class Controller(ah.AppCase):
    def remote(self, sim=None, **kw):
        bars = sim is None
        client, sim = self.make_client(sim)
        if bars:
            sim.screen = None                                    # the simulator's plain colour bars
        self.asked, self.answer, self.held, self.blocked = [], True, [], ""
        remote = Remote(client, confirm=lambda title, text: (self.asked.append(title), self.answer)[1],
                        hold=lambda: self.held.append("hold"), release=lambda: self.held.append("release"),
                        blocked=lambda: self.blocked, key_delay=0.02, **kw)
        self.said = []
        remote.said.connect(self.said.append)
        return remote, client, sim

    def test_a_picture_on_demand_with_the_live_view_held_around_it(self):
        remote, client, sim = self.remote()
        self.assertIsNone(remote.picture)
        self.assertTrue(remote.refresh())
        self.assertTrue(remote.reading)
        self.assertEqual(self.held, ["hold"])                    # before the question goes out
        ah.pump(lambda: not remote.reading)
        self.assertEqual(self.held, ["hold", "release"])
        self.assertEqual((remote.picture.width(), remote.picture.height()), (320, 240))
        self.assertEqual(remote.picture.pixelColor(0, 0).getRgb()[:3], (255, 255, 255))   # the simulator's colour bars
        self.assertEqual(remote.picture.pixelColor(319, 0).getRgb()[:3], (0, 0, 0))
        self.assertIsNotNone(remote.picture_time)
        self.assertEqual(sent(sim)[-1], ":SNAP?")
        self.assertEqual(client.sets, [])                        # looking sets nothing

    def test_a_plain_key_goes_out_and_the_picture_follows(self):
        remote, client, sim = self.remote()
        self.assertTrue(remote.press(2))                         # F2
        ah.pump(lambda: sim.keys == [2])
        self.assertEqual(self.asked, [])
        ah.pump(lambda: remote.picture is not None and not remote.reading)
        commands = sent(sim)
        self.assertLess(commands.index(":DECode KEY 2"), commands.index(":SNAP?"))
        self.assertEqual(commands.count(":SNAP?"), 1)
        record = remote.sent[0]
        self.assertEqual((record.name, record.state), ("F2", "shown"))
        self.assertTrue(record.text.startswith("sent · shown at "))
        self.assertIn("last key F2 · sent in", remote.last_key)

    def test_without_refresh_after_each_key_the_key_stays_marked_as_not_shown(self):
        remote, client, sim = self.remote()
        remote.refresh()
        ah.pump(lambda: not remote.reading)
        remote.auto_refresh = False
        remote.press(4)
        ah.pump(lambda: sim.keys == [4] and client.outstanding == 0)
        ah.pump_for(0.1)
        self.assertEqual(sent(sim).count(":SNAP?"), 1)
        self.assertEqual((remote.sent[0].state, remote.sent[0].text), ("fresh", "sent · not in the picture yet"))
        self.assertEqual(remote.keys_since_picture, 1)
        remote.refresh()
        ah.pump(lambda: not remote.reading)
        self.assertEqual((remote.sent[0].state, remote.keys_since_picture), ("shown", 0))

    def test_mode_and_auto_ask_first(self):
        remote, client, sim = self.remote()
        self.answer = False
        self.assertFalse(remote.press(5))
        self.assertFalse(remote.press(16))
        ah.pump_for(0.05)
        self.assertEqual((self.asked, sim.keys, client.sets), (["Mode", "Auto"], [], []))
        self.assertEqual([(r.name, r.text, r.state) for r in remote.sent],
                         [("Auto", "not sent · you chose Cancel", "not sent"),
                          ("Mode", "not sent · you chose Cancel", "not sent")])
        self.answer = True
        self.assertTrue(remote.press(16))
        ah.pump(lambda: sim.keys == [16])
        self.assertIn(":DECode KEY 16", sent(sim))

    def test_system_is_never_sent(self):
        remote, client, sim = self.remote()
        before = len(sim.received)
        self.assertFalse(remote.press(9))
        self.assertFalse(remote.press(0))
        ah.pump_for(0.05)
        self.assertEqual((len(sim.received), sim.keys, self.asked), (before, [], []))
        self.assertIn("not sent", remote.sent[0].text)
        self.assertEqual(sim.crashes, [])

    def test_run_stop_shows_in_the_next_picture(self):
        """The simulator's Run/Stop key acts; with a screen that shows the state the picture changes."""
        sim = simbench.BenchSim(realistic=False)
        sim.screen = lambda scope: bytes([0x1F, 0x00] if scope.s["stopped"] else [0xE0, 0x07]) * (320 * 240)
        remote, client, sim = self.remote(sim)
        remote.refresh()
        ah.pump(lambda: not remote.reading)
        self.assertEqual(remote.picture.pixelColor(5, 5).getRgb()[:3], (0, 255, 0))
        taken = remote.picture_time
        remote.press(18)
        ah.pump(lambda: sim.s["stopped"] and not remote.reading and remote.picture_time != taken)
        self.assertEqual(remote.picture.pixelColor(5, 5).getRgb()[:3], (0, 0, 255))

    def test_a_key_pressed_while_a_picture_is_read_waits_for_it_and_gets_its_own_picture(self):
        sim = simbench.BenchSim(realistic=True, speed=40)        # a picture takes 5.5 / 40 s
        remote, client, sim = self.remote(sim)
        remote.refresh()
        self.assertTrue(remote.reading)
        remote.press(1)
        remote.press(1)
        self.assertEqual([r.state for r in remote.sent], ["waiting", "waiting"])
        self.assertIn("goes out when the picture is in", remote.sent[0].text)
        fraction, elapsed, expected = remote.progress()
        self.assertTrue(0 <= fraction < 1 and expected == 5.5)
        ah.pump(lambda: remote.picture is not None)
        first = remote.picture_time
        self.assertEqual(remote.keys_since_picture, 2)           # sent after that picture was taken
        ah.pump(lambda: not remote.reading and remote.picture_time != first and remote.keys_since_picture == 0)
        commands = [c for c in sent(sim) if c in (":SNAP?", ":DECode KEY 1")]
        self.assertEqual(commands, [":SNAP?", ":DECode KEY 1", ":DECode KEY 1", ":SNAP?"])
        self.assertEqual(self.held, ["hold", "release", "hold", "release"])

    def test_refresh_while_reading_does_not_ask_twice(self):
        sim = simbench.BenchSim(realistic=True, speed=40)
        remote, client, sim = self.remote(sim)
        remote.refresh()
        remote.refresh()
        ah.pump(lambda: not remote.reading and remote.picture is not None)
        ah.pump_for(0.3)
        self.assertLessEqual(sent(sim).count(":SNAP?"), 2)       # the second press is one more picture at most

    def test_blocked_while_another_activity_has_the_link(self):
        remote, client, sim = self.remote()
        self.blocked = "The capture loop is running: stop it first."
        before = len(sim.received)
        self.assertFalse(remote.refresh())
        self.assertFalse(remote.press(1))
        ah.pump_for(0.05)
        self.assertEqual(len(sim.received), before)
        self.assertEqual(self.said, ["The capture loop is running: stop it first."])
        self.assertEqual(remote.sent[0].text, "not sent · The capture loop is running: stop it first.")
        self.assertEqual(self.held, [])

    def test_stock_firmware_has_neither_picture_nor_keys(self):
        remote, client, sim = self.remote(simbench.BenchSim(realistic=False, firmware="stock"))
        before = len(sim.received)
        self.assertFalse(remote.refresh())
        self.assertFalse(remote.press(1))
        ah.pump_for(0.05)
        self.assertEqual(len(sim.received), before)
        self.assertIn("patched firmware", remote.why_no_picture())
        self.assertIn("patched firmware", remote.why_no_keys())

    def test_safe_mode_has_the_picture_but_no_keys(self):
        remote, client, sim = self.remote(simbench.BenchSim(realistic=False, firmware="safe"))
        self.assertEqual(remote.why_no_picture(), "")
        self.assertIn("safe mode", remote.why_no_keys())
        self.assertTrue(remote.refresh())
        ah.pump(lambda: remote.picture is not None)
        self.assertFalse(remote.press(1))
        self.assertEqual(sim.keys, [])

    def test_the_simulated_bench_scope_draws_a_screen_that_follows_the_keys(self):
        sim = simbench.BenchSim(realistic=False)
        remote, client, sim = self.remote(sim)
        remote.refresh()
        ah.pump(lambda: not remote.reading)
        self.assertEqual(remote.picture.pixelColor(4, 4).getRgb()[:3], (41, 215, 107))    # the green RUN badge, as RGB565
        before = remote.picture.copy()
        remote.press(18)                                         # Run / Stop
        ah.pump(lambda: sim.s["stopped"] and not remote.reading and remote.keys_since_picture == 0)
        self.assertEqual(remote.picture.pixelColor(4, 4).getRgb()[:3], (255, 105, 107))   # red: STOP
        self.assertNotEqual(remote.picture, before)

    def test_no_scope(self):
        remote, client, sim = self.remote()
        client.close()
        self.assertFalse(remote.refresh())
        self.assertFalse(remote.press(3))
        self.assertEqual(remote.why_no_keys(), "No scope connected.")

    def test_a_lost_link_ends_the_reading_and_lets_go_of_the_live_view(self):
        sim = simbench.BenchSim(realistic=True, speed=40)
        remote, client, sim = self.remote(sim)
        remote.refresh()
        ah.pump_for(0.03)
        sim.disappear()
        ah.pump(lambda: not remote.reading)
        self.assertEqual(self.held, ["hold", "release"])
        self.assertIsNone(remote.picture)
        self.assertTrue(remote.problem)

    def test_save_the_picture(self):
        remote, client, sim = self.remote()
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "screen.png")
        self.assertFalse(remote.save(path))                      # nothing to save yet
        remote.refresh()
        ah.pump(lambda: not remote.reading)
        self.assertTrue(remote.save(path))
        from PySide6 import QtGui
        saved = QtGui.QImage(path)
        self.assertEqual((saved.width(), saved.height()), (320, 240))
        self.assertEqual(saved.pixelColor(0, 0).getRgb()[:3], (255, 255, 255))
        os.remove(path)
        os.rmdir(folder)


if __name__ == "__main__":
    unittest.main()
