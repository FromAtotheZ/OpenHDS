"""Python's cyclic garbage collection on the GUI thread only.

A collection runs on whichever thread allocates when one of the collector's thresholds is crossed. When that is a worker
thread (the USB link, the SCPI bridge, the autosave writer, an update's copy job) and the garbage holds a Qt object -
a widget of a page that was closed, a controller with its timers - Qt frees the object on that thread: its timers are
stopped from the wrong thread ("QBasicTimer::stop: Failed. Possibly trying to stop from a different thread") and the
process can crash. Seen on 2026-12-06 in the desktop tests: a segmentation fault on the CI's Linux run (another thread
in re._compile at that moment) and once on Windows (tests/test_gc_main_thread.py shows the mechanism).

install(app) turns the automatic collection off and runs it from a timer on the GUI thread instead: the young
generation every 200 ms, the older ones as the collector's thresholds ask. Plain reference counting is untouched: most
objects still go at once, on whatever thread drops the last reference; only cycles wait for the timer.
"""
import gc

INTERVAL_MS = 200                  # how long a cycle can wait at most; a collection of the young generation is quick

_timer = None


def installed():
    return _timer is not None


def collect():
    """The young generation on every tick (it holds only what was made since: quick), the older ones when their counts
    are over the collector's thresholds, as the automatic collection would have done."""
    counts, limits = gc.get_count(), gc.get_threshold()
    gen = 2 if counts[2] > limits[2] else 1 if counts[1] > limits[1] else 0
    gc.collect(gen)
    return gen


def install(app):
    """Once per process, with the QApplication (the timer lives on its thread)."""
    global _timer
    if _timer is not None:
        return
    from PySide6 import QtCore
    gc.disable()
    _timer = QtCore.QTimer(app)
    _timer.setObjectName("gcguard")
    _timer.setInterval(INTERVAL_MS)
    _timer.timeout.connect(collect)
    _timer.start()
