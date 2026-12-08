"""The main window: the navigation rail, the screens, and compact mode.

Screens: the Bench (shown as Oscilloscope), Remote, the scope's two other instruments, Multimeter and Generator, the Bode
plot (made with the generator and both channels), and Themes (the colours of the scope's own screen): pages of the window. Device is a dialog over whatever page is on show (the rail's Device button asks for
it with `deviceAsked`; the firmware update opens from there). Compact mode swaps the whole window
content for the compact view and makes the window small; leaving it brings the old size back.
"""
from PySide6 import QtCore, QtWidgets

from .. import prefs
from ..widgets.basic import button, hbox, vbox
from . import bodepage, compact, generatorview, meterview
from .benchview import BenchView
from .bodepage import BodePage
from .chrome import NavRail
from .compact import CompactView
from .generatorview import GeneratorView
from .meterview import MeterView
from .remoteview import RemoteView
from .themesview import ThemesView

FULL_SIZE = (1360, 860)
COMPACT_SIZE = (760, 520)                       # compact mode with every part; with fewer the window fits them (2026-12-07)
FULL_MIN, COMPACT_MIN = (720, 480), (300, 110)
PARTS = {"bench": compact.COMPACT_PARTS, "meter": meterview.COMPACT_PARTS, "generator": generatorview.COMPACT_PARTS,
         "bode": bodepage.COMPACT_PARTS}         # what the Show menu of compact mode offers per page: (key, title)
PAGES = ("bench", "remote", "meter", "generator", "bode", "themes")


class MainWindow(QtWidgets.QMainWindow):
    closing = QtCore.Signal()
    pageShown = QtCore.Signal(str)              # one of PAGES
    deviceAsked = QtCore.Signal()               # the rail's Device button

    def __init__(self, state, decoder, hunt_settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Oscilloscope")
        self.resize(*FULL_SIZE)
        self.setMinimumSize(*FULL_MIN)
        self.root = QtWidgets.QStackedWidget()
        self.root.setObjectName("root")
        self.setCentralWidget(self.root)
        full = QtWidgets.QWidget()
        layout = hbox(full, 0)
        self.nav = NavRail()
        layout.addWidget(self.nav)
        self.pages = QtWidgets.QStackedWidget()
        self.bench = BenchView(state, decoder, hunt_settings)
        self.remote = RemoteView()
        self.meter = MeterView()
        self.generator = GeneratorView()
        self.bode = BodePage()
        self.themes = ThemesView()
        for page in (self.bench, self.remote, self.meter, self.generator, self.bode, self.themes):
            self.pages.addWidget(page)
        holder = QtWidgets.QWidget()
        column = vbox(holder, 0)
        self.compact_bar = QtWidgets.QFrame()   # compact mode of a page other than the Bench: the way back
        self.compact_bar.setObjectName("toolbar")
        bar = hbox(self.compact_bar, 8, (8, 4, 8, 4))
        self.compact_back = button("Full window", "tiny", tip="Leave compact mode")
        self.compact_back.clicked.connect(lambda: self.set_compact(False))
        bar.addWidget(self.compact_back)
        self.compact_show = button("Show", "tiny", tip="What compact mode shows on this page")
        self.compact_show.setMenu(QtWidgets.QMenu(self.compact_show))
        bar.addWidget(self.compact_show)
        bar.addStretch(1)
        self.compact_bar.hide()
        column.addWidget(self.compact_bar)
        column.addWidget(self.pages, 1)
        layout.addWidget(holder, 1)
        self.root.addWidget(full)
        self.compact = CompactView(state)
        self.root.addWidget(self.compact)
        self.page = "bench"
        self.is_compact = False
        self._compact_page = "bench"            # the page compact mode was entered from
        self._parts = []                        # the parts compact mode shows now (PARTS keys)
        self._full_size = None
        self.nav.pageChosen.connect(self._chosen)
        self.nav.compactAsked.connect(lambda: self.set_compact(True))
        self.compact.backAsked.connect(lambda: self.set_compact(False))

    def _chosen(self, name):
        if name in PAGES:
            self.show_page(name)
        else:                                   # Device: a dialog, the page stays
            self.nav.set_page(self.page)
            self.deviceAsked.emit()

    def show_page(self, name):
        self.page = name
        self.nav.set_page(name)
        page = {"bench": self.bench, "remote": self.remote, "meter": self.meter, "generator": self.generator,
                "bode": self.bode, "themes": self.themes}[name]
        self.pages.setCurrentWidget(page)
        if name == "remote":
            page.setFocus()                     # its keyboard keys (F1 to F4, Esc, Space)
        self.pageShown.emit(name)

    def set_compact(self, on):
        if on == self.is_compact:
            return
        self.is_compact = on
        if on:
            # The Bench has a compact view of its own. Every other page stays itself, with only its
            # main display left (set_compact) and the navigation rail gone.
            self._full_size = self.size()
            self._compact_page = self.page
            if self.page == "bench":
                self.root.setCurrentWidget(self.compact)
            else:
                self.nav.hide()
                self.compact_bar.show()
            keys = [key for key, _ in PARTS.get(self.page, ())]
            self._parts = prefs.compact_parts(self.page, keys) if keys else []
            self._show_parts()
            self._fill_menu()
            self.setMinimumSize(*COMPACT_MIN)
            self._fit_compact()
            QtCore.QTimer.singleShot(0, self._fit_compact)     # (again once the layouts have taken the hidden parts out)
        else:
            if self._compact_page != "bench":
                self.pages.currentWidget().set_compact(False)
                self.compact_bar.hide()
                self.nav.show()
            else:
                self.compact.set_parts(None)
            self.root.setCurrentIndex(0)
            self.setMinimumSize(*FULL_MIN)
            if self._full_size is not None:
                self.resize(self._full_size)

    # ---- what compact mode shows (the Show menu, 2026-12-07) ----

    def _parts_button(self):
        return self.compact.parts_button if self._compact_page == "bench" else self.compact_show

    def _show_parts(self):
        if self._compact_page == "bench":
            self.compact.set_parts(self._parts or None)
        else:
            self.pages.currentWidget().set_compact(True, self._parts or None)

    def _fill_menu(self):
        button_ = self._parts_button()
        menu = button_.menu()
        menu.clear()
        for key, title in PARTS.get(self._compact_page, ()):
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setData(key)
            action.setChecked(key in self._parts)
            action.toggled.connect(lambda on, k=key: self._part_toggled(k, on))
        button_.setVisible(bool(menu.actions()))
        self._menu_states()

    def _menu_states(self):
        """The last part that shows cannot be taken away."""
        for action in self._parts_button().menu().actions():
            action.setEnabled(not (action.isChecked() and len(self._parts) == 1))

    def _part_toggled(self, key, on):
        keys = [k for k, _ in PARTS.get(self._compact_page, ())]
        chosen = set(self._parts) | {key} if on else set(self._parts) - {key}
        if not chosen or not self.is_compact:
            return
        self._parts = [k for k in keys if k in chosen]
        prefs.set_compact_parts(self._compact_page, self._parts)
        self._show_parts()
        self._menu_states()
        self._fit_compact()
        QtCore.QTimer.singleShot(0, self._fit_compact)

    def _fit_compact(self):
        """Every part: the compact size as it always was. Fewer: the window fits them, never above that size."""
        if not self.is_compact:
            return
        keys = [k for k, _ in PARTS.get(self._compact_page, ())]
        if not keys or len(self._parts) == len(keys):
            self.resize(*COMPACT_SIZE)
            return
        if self._compact_page == "bench":
            hint = self.compact.sizeHint()
        else:
            page = self.pages.currentWidget()
            hint = page.sizeHint() + QtCore.QSize(0, self.compact_bar.sizeHint().height())
        self.resize(max(COMPACT_MIN[0], min(hint.width(), COMPACT_SIZE[0])),
                    max(COMPACT_MIN[1], min(hint.height(), COMPACT_SIZE[1])))

    def closeEvent(self, event):
        self.closing.emit()
        super().closeEvent(event)
