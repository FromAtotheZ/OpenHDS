"""Python's cyclic garbage collection runs on the GUI thread only (scopeapp/gcguard.py).

A collection runs on whichever thread happens to allocate when a threshold is crossed. If that is a worker thread (the
USB link, the SCPI bridge, the autosave writer) and the garbage holds a Qt object, Qt frees it there: its timers are
stopped from the wrong thread ("QBasicTimer::stop: Failed. Possibly trying to stop from a different thread") and the
process can crash. Seen on the CI's Linux run of 2026-12-06 (a segmentation fault in test_app_export, another thread
in re._compile at that moment), once before on Windows the same day.
"""
import gc
import threading
import unittest
import weakref

from app_helpers import pump, qapp
from PySide6 import QtCore

from scopeapp import gcguard


class GcOnTheGuiThread(unittest.TestCase):
    def test_automatic_collection_is_off_once_the_app_exists(self):
        qapp()
        self.assertFalse(gc.isenabled())
        self.assertTrue(gcguard.installed())

    def test_a_qt_object_in_a_garbage_cycle_is_freed_on_the_gui_thread(self):
        qapp()
        freed_in = []

        class Node(QtCore.QObject):
            def __del__(self):                                # (runs on the thread that frees it)
                freed_in.append(threading.current_thread().name)
        node = Node()
        holder = {"node": node}
        holder["self"] = holder                              # a cycle: only the cyclic collector frees it
        alive = weakref.ref(node)
        del node, holder

        def churn():                                          # objects kept alive: the count that starts a collection grows
            keep = [[] for _ in range(20000)]
            del keep
        worker = threading.Thread(target=churn, name="churn")
        worker.start()
        worker.join()
        self.assertIsNotNone(alive(), "the cycle was collected on the worker thread")
        pump(lambda: alive() is None, "the collection on the GUI thread", seconds=5)
        self.assertEqual(freed_in, ["MainThread"])

    def test_installing_twice_keeps_one_timer(self):
        app = qapp()
        gcguard.install(app)
        gcguard.install(app)
        self.assertEqual(len([t for t in app.findChildren(QtCore.QTimer) if t.objectName() == "gcguard"]), 1)


if __name__ == "__main__":
    unittest.main()
