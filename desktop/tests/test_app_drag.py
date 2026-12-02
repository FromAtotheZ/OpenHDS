"""Moving about on the waveform with the mouse and the keys: a drag pans the window in time, a drag
that goes on past the edge of the capture steps to the capture before or after it, and the history
bar follows. The widgets are the real ones, driven with made-up mouse and key events; Qt runs
without a screen and every scope is the simulator (app_helpers)."""
import datetime
import unittest

import app_helpers as ah
from PySide6 import QtCore, QtGui

from scopeapp.history import History
from scopeapp.views.plot import EDGE_PULL, ScopePlot
from test_app_gui import BenchCase

LEFT, NONE = QtCore.Qt.LeftButton, QtCore.Qt.NoButton
OPEN, CLOSED = QtCore.Qt.OpenHandCursor, QtCore.Qt.ClosedHandCursor


def mouse(plot, kind, x, y=None, button=LEFT):
    """One mouse event on a ScopePlot, at x (and y) pixels of its picture."""
    port = plot.viewport()
    pos = QtCore.QPointF(x, port.height() / 2 if y is None else y)
    kinds = {"press": (QtCore.QEvent.MouseButtonPress, button, button),
             "move": (QtCore.QEvent.MouseMove, NONE, button),
             "release": (QtCore.QEvent.MouseButtonRelease, button, NONE)}
    event_type, changed, held = kinds[kind]
    plot.scene()._lastMoveEventTime = 0             # pyqtgraph drops moves that come faster than a hand makes them
    event = QtGui.QMouseEvent(event_type, pos, QtCore.QPointF(port.mapToGlobal(pos.toPoint())), changed, held,
                              QtCore.Qt.NoModifier)
    ah.qapp().sendEvent(port, event)


def drag(plot, x0, *xs, release=True):
    """Press at x0 and move through xs; the button is let go unless release is False."""
    mouse(plot, "press", x0)
    for x in xs:
        mouse(plot, "move", x)
    if release:
        mouse(plot, "release", xs[-1] if xs else x0)


def key(plot, which):
    ah.qapp().sendEvent(plot, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, which, QtCore.Qt.NoModifier))


def time_at(plot, x):
    return plot.box.mapSceneToView(QtCore.QPointF(x, plot.viewport().height() / 2)).x()


class Thing:
    """What History needs of a capture."""
    def __init__(self, number):
        self.number, self.pinned, self.label, self.nbytes = number, False, "", 1
        self.time = datetime.datetime(2026, 1, 1) + datetime.timedelta(seconds=number)


class Hold(unittest.TestCase):
    def test_hold_stays_on_the_capture_while_newer_ones_come(self):
        h = History()
        calls = []
        h.listeners.append(lambda: calls.append(1))
        self.assertFalse(h.hold())                              # nothing on show
        for k in (1, 2, 3):
            h.add(Thing(k))
        calls.clear()
        self.assertTrue(h.hold())
        self.assertEqual((h.current.number, h.following, len(calls)), (3, False, 1))
        self.assertFalse(h.hold())                              # held already
        h.add(Thing(4))
        self.assertEqual((h.current.number, h.following), (3, False))
        self.assertTrue(h.newer())                              # the newest one: following again
        self.assertEqual((h.current.number, h.following), (4, True))


class PlotCase(unittest.TestCase):
    TOTAL = 4e-3

    def setUp(self):
        ah.qapp()
        self.plot = ScopePlot()
        self.addCleanup(self.plot.deleteLater)
        self.plot.resize(600, 300)
        self.plot.show()
        ah.pump_for(0.02)
        self.plot.set_total(self.TOTAL)
        self.plot.set_pannable(True)
        self.width = self.plot.box.width()
        self.assertGreater(self.width, 500)
        self.pulls, self.steps, self.starts, self.clicks = [], [], [], []
        self.plot.edgePulled.connect(self.pulls.append)
        self.plot.stepAsked.connect(self.steps.append)
        self.plot.dragStarted.connect(lambda: self.starts.append(1))
        self.plot.clicked.connect(self.clicks.append)

    def near(self, a, b):
        self.assertAlmostEqual(a, b, delta=self.TOTAL * 1e-9)

    def near_view(self, t0, t1):
        self.near(self.plot.view()[0], t0)
        self.near(self.plot.view()[1], t1)


class Pan(PlotCase):
    def test_the_sample_under_the_cursor_stays_under_it(self):
        self.plot.set_view(1e-3, 2e-3)
        held = time_at(self.plot, 300)
        mouse(self.plot, "press", 300)
        for x in (280, 200, 137, 420, 300, 251):
            mouse(self.plot, "move", x)
            self.near(time_at(self.plot, x), held)
            self.near(self.plot.view()[1] - self.plot.view()[0], 1e-3)      # a pan is not a zoom
        mouse(self.plot, "release", 251)
        self.near(self.plot.view()[0], 1e-3 + (300 - 251) / self.width * 1e-3)
        self.assertEqual((self.starts, self.pulls, self.clicks), ([1], [], []))

    def test_up_and_down_does_nothing(self):
        self.plot.set_view(1e-3, 2e-3)
        mouse(self.plot, "press", 300, 150)
        mouse(self.plot, "move", 300, 40)
        mouse(self.plot, "move", 300, 280)
        mouse(self.plot, "release", 300, 280)
        self.near_view(1e-3, 2e-3)
        self.assertEqual(self.plot.box.viewRange()[1], [-4.0, 4.0])
        self.assertEqual(self.pulls, [])

    def test_the_window_stops_at_the_ends_and_comes_back_with_the_mouse(self):
        self.plot.set_view(0.1e-3, 1.1e-3)
        tenth = self.width / 10                                 # 0.1 ms of this window
        mouse(self.plot, "press", 200)
        mouse(self.plot, "move", 200 + 2 * tenth)               # 0.2 ms towards the start: 0.1 ms too far
        self.near_view(0.0, 1e-3)
        mouse(self.plot, "move", 200 + tenth)                   # back by the overshoot: still at the start
        self.near_view(0.0, 1e-3)
        mouse(self.plot, "move", 200 + tenth / 2)
        self.near_view(0.05e-3, 1.05e-3)
        mouse(self.plot, "move", 200)                           # where it was pressed: where it was
        self.near_view(0.1e-3, 1.1e-3)
        mouse(self.plot, "release", 200)
        self.plot.set_view(3.2e-3, 3.7e-3)
        drag(self.plot, 400, 400 - self.width * 0.8)            # 0.4 ms towards the end, 0.3 ms to go
        self.near_view(3.5e-3, 4e-3)
        self.assertEqual(self.pulls, [])                        # 0.1 ms too far is a fifth of the plot: no pull

    def test_a_click_is_not_a_drag(self):
        self.plot.set_view(1e-3, 2e-3)
        at = time_at(self.plot, 240)
        mouse(self.plot, "press", 240)
        mouse(self.plot, "release", 240)
        self.near_view(1e-3, 2e-3)
        self.assertEqual((len(self.clicks), self.starts, self.pulls), (1, [], []))
        self.near(self.clicks[0], at)
        self.assertEqual(self.plot.viewport().cursor().shape(), OPEN)

    def test_the_other_buttons_are_left_as_they_were(self):
        self.plot.set_view(1e-3, 2e-3)
        mouse(self.plot, "press", 300, button=QtCore.Qt.RightButton)
        mouse(self.plot, "move", 340, button=QtCore.Qt.RightButton)
        mouse(self.plot, "release", 340, button=QtCore.Qt.RightButton)
        self.assertEqual((self.starts, self.pulls), ([], []))
        self.assertEqual(self.plot.viewport().cursor().shape(), OPEN)

    def test_the_cursor_says_what_the_hand_does(self):
        port = self.plot.viewport()
        self.assertEqual(port.cursor().shape(), OPEN)
        mouse(self.plot, "press", 300)
        mouse(self.plot, "move", 320)
        self.assertEqual(port.cursor().shape(), CLOSED)
        mouse(self.plot, "release", 320)
        self.assertEqual(port.cursor().shape(), OPEN)
        self.plot.set_pannable(False)                           # an empty screen: nothing to take hold of
        self.assertEqual(port.cursor().shape(), QtCore.Qt.ArrowCursor)


class Edge(PlotCase):
    def test_a_pull_needs_a_quarter_of_the_plot_past_the_edge(self):
        self.assertEqual(EDGE_PULL, 0.25)
        self.plot.set_view(0.0, 1e-3)
        quarter = self.width * EDGE_PULL
        mouse(self.plot, "press", 100)
        mouse(self.plot, "move", 100 + quarter - 3)
        self.assertEqual(self.pulls, [])
        mouse(self.plot, "move", 100 + quarter + 3)
        self.assertEqual(self.pulls, [-1])                      # past the start: the capture before
        mouse(self.plot, "move", 100 + quarter + 40)
        mouse(self.plot, "move", 100 + quarter + 90)
        self.assertEqual(self.pulls, [-1])                      # once, while nobody answers it
        mouse(self.plot, "move", 100 + quarter - 20)
        mouse(self.plot, "move", 100 + quarter + 20)
        self.assertEqual(self.pulls, [-1, -1])                  # let go of and pulled again
        mouse(self.plot, "release", 100 + quarter + 20)
        self.near_view(0.0, 1e-3)

    def test_inside_the_capture_the_way_to_the_edge_does_not_count(self):
        self.plot.set_view(1e-3, 2e-3)
        mouse(self.plot, "press", 50)
        mouse(self.plot, "move", 50 + self.width * 0.9)         # 0.9 ms towards the start: 0.1 ms short of it
        self.assertEqual(self.pulls, [])
        self.near_view(0.1e-3, 1.1e-3)
        mouse(self.plot, "release", 50 + self.width * 0.9)

    def test_the_whole_capture_on_show_goes_straight_to_the_pull(self):
        quarter = self.width * EDGE_PULL
        drag(self.plot, 400, 400 - quarter + 3)
        self.assertEqual(self.pulls, [])
        drag(self.plot, 400, 400 - quarter - 3)
        self.assertEqual(self.pulls, [1])                       # past the end: the capture after
        drag(self.plot, 200, 200 + quarter + 3)
        self.assertEqual(self.pulls, [1, -1])
        self.near_view(0.0, self.TOTAL)

    def test_landing_puts_the_window_at_the_edge_that_adjoins_and_the_drag_goes_on(self):
        self.plot.edgePulled.connect(self.plot.land)            # somebody steps, and says so
        self.plot.set_view(0.2e-3, 1.2e-3)
        fifth = self.width / 5                                  # 0.2 ms of this window
        quarter = self.width * EDGE_PULL
        mouse(self.plot, "press", 100)
        mouse(self.plot, "move", 100 + fifth)
        self.near_view(0.0, 1e-3)
        x = 100 + fifth + quarter + 2
        mouse(self.plot, "move", x)
        self.assertEqual(self.pulls, [-1])
        self.near_view(self.TOTAL - 1e-3, self.TOTAL)           # the end of the capture before
        mouse(self.plot, "move", x + fifth)                     # on in the same direction: on into that capture
        self.near_view(self.TOTAL - 1.2e-3, self.TOTAL - 0.2e-3)
        mouse(self.plot, "move", x - quarter - 2)               # and back out of it by the same quarter
        self.assertEqual(self.pulls, [-1, 1])
        self.near_view(0.0, 1e-3)                               # the start of the capture after
        mouse(self.plot, "release", x - quarter - 2)

    def test_landing_keeps_the_width_where_the_capture_is_long_enough(self):
        self.plot.set_view(0.0, 1e-3)

        def other_capture(direction):
            self.plot.set_total(3e-3)                           # another length: the plot shows all of it ...
            self.plot.land(direction)                           # ... until it is told where to land

        self.plot.edgePulled.connect(other_capture)
        drag(self.plot, 100, 100 + self.width * EDGE_PULL + 2)
        self.near_view(2e-3, 3e-3)

    def test_unzoomed_every_quarter_is_one_capture(self):
        self.plot.edgePulled.connect(self.plot.land)
        quarter = self.width * EDGE_PULL
        mouse(self.plot, "press", 50)
        mouse(self.plot, "move", 50 + quarter + 2)
        mouse(self.plot, "move", 50 + 2 * quarter + 4)
        mouse(self.plot, "move", 50 + 3 * quarter - 4)
        self.assertEqual(self.pulls, [-1, -1])
        mouse(self.plot, "release", 50 + 3 * quarter - 4)
        self.near_view(0.0, self.TOTAL)


class Keys(PlotCase):
    def test_left_and_right_move_a_tenth_of_the_window(self):
        self.plot.set_view(1e-3, 2e-3)
        key(self.plot, QtCore.Qt.Key_Right)
        self.near_view(1.1e-3, 2.1e-3)
        key(self.plot, QtCore.Qt.Key_Left)
        key(self.plot, QtCore.Qt.Key_Left)
        self.near_view(0.9e-3, 1.9e-3)
        self.plot.set_view(0.05e-3, 1.05e-3)
        key(self.plot, QtCore.Qt.Key_Left)                      # stops at the start
        self.near_view(0.0, 1e-3)
        key(self.plot, QtCore.Qt.Key_Left)
        self.near_view(0.0, 1e-3)
        self.plot.set_view(2.95e-3, 3.95e-3)
        key(self.plot, QtCore.Qt.Key_Right)
        self.near_view(3e-3, 4e-3)
        self.assertEqual((self.pulls, self.steps), ([], []))

    def test_page_up_and_down_ask_for_the_capture_before_and_after(self):
        self.plot.set_view(1e-3, 2e-3)
        key(self.plot, QtCore.Qt.Key_PageUp)
        key(self.plot, QtCore.Qt.Key_PageDown)
        self.assertEqual(self.steps, [-1, 1])
        self.near_view(1e-3, 2e-3)


class OnTheBench(BenchCase):
    def captures(self, count=4, stop=True):
        bench, sim = self.make_bench()
        sim.fixed_record = 0
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, count)
        if stop:
            self.stop_loop(bench)
        ah.pump_for(0.05)
        plot = bench.view.plot.plot
        return bench, plot, plot.box.width()

    def shown(self, bench):
        """The capture the plot, the history bar and the history agree on."""
        v, h = bench.view, bench.history
        number = h.current.number
        self.assertTrue(v.plot.overview.label().startswith(f"Capture {number} · "))
        self.assertEqual(v.history.strip._current, number)
        if bench.loop.running:                                  # the arrows follow new captures on the timer
            ah.pump(lambda: v.history.newer.isEnabled() == h.can_newer(), "the history bar", 3.0)
        self.assertEqual((v.history.older.isEnabled(), v.history.newer.isEnabled()), (h.can_older(), h.can_newer()))
        return number

    def test_zoomed_a_drag_pans_and_past_the_edge_steps_back_to_the_end_of_the_capture_before(self):
        bench, plot, width = self.captures()
        total = plot.total
        newest = self.shown(bench)
        window = total / 8
        bench.view.plot.set_view(window / 2, window * 3 / 2)
        mouse(plot, "press", 100)
        mouse(plot, "move", 100 + width / 4)                    # a quarter of the window towards the start
        self.assertAlmostEqual(plot.view()[0], window / 4, delta=total * 1e-9)
        self.assertEqual(self.shown(bench), newest)
        mouse(plot, "move", 100 + width / 2 + width * 0.2)      # at the start, a fifth of the plot past it
        self.assertEqual(self.shown(bench), newest)
        x = 100 + width / 2 + width * 0.25 + 3
        mouse(plot, "move", x)
        self.assertEqual(self.shown(bench), newest - 1)
        self.assertAlmostEqual(plot.view()[0], total - window, delta=total * 1e-9)
        self.assertAlmostEqual(plot.view()[1], total, delta=total * 1e-9)
        self.assertIn(f"capture {newest - 1} of {bench.history.taken}", bench.view.plot.info.texts())
        mouse(plot, "move", x + width / 2)                      # on: half a window into that capture
        self.assertAlmostEqual(plot.view()[1], total - window / 2, delta=total * 1e-9)
        mouse(plot, "release", x + width / 2)
        self.assertEqual(self.shown(bench), newest - 1)
        self.assertFalse(bench.history.following)

    def test_forward_lands_at_the_start_of_the_capture_after(self):
        bench, plot, width = self.captures()
        total = plot.total
        bench.view.history.older.click()
        bench.view.history.older.click()
        number = self.shown(bench)
        bench.view.plot.set_view(total * 0.75, total)           # at the end already
        drag(plot, 400, 400 - width * 0.25 - 3)
        self.assertEqual(self.shown(bench), number + 1)
        self.assertAlmostEqual(plot.view()[0], 0.0, delta=total * 1e-9)
        self.assertAlmostEqual(plot.view()[1], total * 0.25, delta=total * 1e-9)

    def test_unzoomed_a_drag_steps_through_the_captures_and_stops_at_the_oldest(self):
        bench, plot, width = self.captures()
        total = plot.total
        newest = self.shown(bench)
        oldest = bench.history.captures[0].number
        self.assertGreaterEqual(newest - oldest, 3)
        quarter = width * 0.25
        mouse(plot, "press", 20)
        mouse(plot, "move", 20 + quarter - 4)
        self.assertEqual(self.shown(bench), newest)
        mouse(plot, "move", 20 + quarter + 2)
        self.assertEqual(self.shown(bench), newest - 1)
        mouse(plot, "move", 20 + 2 * quarter + 4)
        self.assertEqual(self.shown(bench), newest - 2)
        mouse(plot, "release", 20 + 2 * quarter + 4)
        self.assertEqual(plot.view(), (0.0, total))
        for _ in range(newest - oldest + 2):                    # more pulls than there are captures
            drag(plot, 20, 20 + quarter + 4)
        self.assertEqual(self.shown(bench), oldest)
        self.assertFalse(bench.view.history.older.isEnabled())
        self.assertEqual(plot.view(), (0.0, total))
        for _ in range(newest - oldest + 2):
            drag(plot, 500, 500 - quarter - 4)
        self.assertEqual(self.shown(bench), newest)             # and the same at the newest
        self.assertFalse(bench.view.history.newer.isEnabled())
        self.assertEqual(bench.mode, "loop")

    def test_a_click_still_picks_the_packet_and_holds_nothing(self):
        bench, plot, width = self.captures(stop=False)
        number = bench.history.current.number
        packet = bench.analysis(bench.history.current).decoded.packets[2]
        x = (packet.start / bench.history.current.sample_rate + 1e-4) / plot.total * width
        mouse(plot, "press", x)
        mouse(plot, "release", x)
        self.assertEqual(bench.selected, 3)
        self.assertTrue(bench.history.following)
        self.loop_to(bench, bench.history.taken + 2)
        self.assertGreater(bench.history.current.number, number)
        self.assertEqual(plot.view(), (0.0, plot.total))

    def test_while_the_loop_runs_a_drag_holds_the_capture_it_took_hold_of(self):
        bench, plot, width = self.captures(stop=False)
        v = bench.view
        self.assertTrue(bench.loop.running and bench.history.following)
        v.plot.set_view(plot.total / 4, plot.total / 2)
        held = bench.history.current
        mouse(plot, "press", 300)
        mouse(plot, "move", 280)
        self.assertEqual((bench.history.current, bench.history.following), (held, False))
        self.assertFalse(v.history.strip._following)
        self.assertIn(f"capture {held.number}", v.hint.text.text())
        self.loop_to(bench, bench.history.taken + 3)            # the loop goes on taking captures
        mouse(plot, "move", 250)
        self.assertEqual(self.shown(bench), held.number)        # and the one in hand stays
        self.assertAlmostEqual(plot.view()[0], plot.total / 4 + 50 / width * plot.total / 4, delta=plot.total * 1e-9)
        mouse(plot, "release", 250)
        self.loop_to(bench, bench.history.taken + 2)
        self.assertEqual(self.shown(bench), held.number)        # after letting go too, as after a step back
        self.assertTrue(bench.loop.running)
        v.history.strip.captureChosen.emit(bench.history.latest.number)      # the newest one: following again
        self.assertTrue(bench.history.following)

    def test_while_the_loop_runs_a_pull_forward_at_the_newest_follows_again(self):
        bench, plot, width = self.captures(stop=False)
        newest = bench.history.current
        self.assertIs(newest, bench.history.latest)
        mouse(plot, "press", 400)
        mouse(plot, "move", 380)
        self.assertFalse(bench.history.following)               # held
        mouse(plot, "move", 400 - width * 0.25 - 3)             # nothing newer has come: let go of it again
        self.assertTrue(bench.history.following)
        self.assertTrue(bench.view.history.strip._following)
        mouse(plot, "release", 400 - width * 0.25 - 3)
        self.loop_to(bench, bench.history.taken + 2)
        self.assertGreater(bench.history.current.number, newest.number)

    def test_while_the_loop_runs_a_pull_back_steps_as_the_arrow_does(self):
        bench, plot, width = self.captures(stop=False)
        number = bench.history.current.number
        drag(plot, 100, 100 + width * 0.25 + 3)
        self.assertEqual((self.shown(bench), bench.history.following), (number - 1, False))
        self.loop_to(bench, bench.history.taken + 2)
        self.assertEqual(self.shown(bench), number - 1)

    def test_the_live_trace_pans_and_has_no_capture_before_or_after(self):
        bench, plot, width = self.captures(count=2)
        bench.view.toolbar.mode.button("live").click()
        ah.pump(lambda: bench.view.plot.mode == "live", "the live trace")
        total = plot.total
        current = bench.history.current
        drag(plot, 100, 100 + width * 0.6)                      # the whole screen on show: nothing to move
        self.assertEqual((bench.mode, bench.history.current, plot.view()), ("live", current, (0.0, total)))
        bench.view.plot.set_view(total / 4, total / 2)
        frame = bench._frame
        mouse(plot, "press", 300)
        mouse(plot, "move", 300 - width / 2)
        ah.pump(lambda: bench._frame is not frame, "the next live frame")   # the trace goes on under the hand
        self.assertAlmostEqual(plot.view()[0], total * 3 / 8, delta=total * 1e-9)
        mouse(plot, "move", 300 - width)
        mouse(plot, "release", 300 - width)
        self.assertAlmostEqual(plot.view()[0], total / 2, delta=total * 1e-9)
        self.assertEqual((bench.mode, bench.history.current), ("live", current))

    def test_page_keys_step_as_the_arrows_do_and_keep_the_window(self):
        bench, plot, width = self.captures()
        total = plot.total
        newest = self.shown(bench)
        bench.view.plot.set_view(total / 4, total / 2)
        key(plot, QtCore.Qt.Key_PageUp)
        key(plot, QtCore.Qt.Key_PageUp)
        self.assertEqual(self.shown(bench), newest - 2)
        key(plot, QtCore.Qt.Key_PageDown)
        self.assertEqual(self.shown(bench), newest - 1)
        self.assertAlmostEqual(plot.view()[0], total / 4, delta=total * 1e-9)
        key(plot, QtCore.Qt.Key_Left)
        self.assertAlmostEqual(plot.view()[0], total / 4 - total / 40, delta=total * 1e-9)
        for _ in range(6):
            key(plot, QtCore.Qt.Key_PageDown)
        self.assertEqual(self.shown(bench), newest)


if __name__ == "__main__":
    unittest.main()
