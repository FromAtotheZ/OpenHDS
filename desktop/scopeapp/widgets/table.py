"""The flat tables of the mockups: no grid, a thin line above each row, the chosen row marked by a
bar at its left, cells that can carry a state icon and their own colour.

    RowsModel   a list of rows of Cell, with one payload object per row (what a click hands back)
    FlatTable   the view; `rowChosen(payload)` when the user picks a row, `cellChosen(payload, column)`
"""
from dataclasses import dataclass
from typing import Optional

from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme

ICON_ROLE = QtCore.Qt.UserRole + 1
GROUP_ROLE = QtCore.Qt.UserRole + 2
LINK_ROLE = QtCore.Qt.UserRole + 3
LEFT, RIGHT = QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter


@dataclass
class Cell:
    text: str = ""
    colour: Optional[str] = None
    icon: Optional[str] = None          # ok, bad or part: drawn in the cell's colour before the text
    right: bool = False
    ui: bool = False                    # the UI font instead of the monospaced one
    link: bool = False                  # a click on this cell means something of its own


@dataclass
class Column:
    title: str
    width: Optional[int] = None         # None: takes what is left
    right: bool = False


class RowsModel(QtCore.QAbstractTableModel):
    def __init__(self, columns, parent=None):
        super().__init__(parent)
        self.columns = list(columns)
        self.rows = []                  # list of list of Cell; a group row is [Cell] alone
        self.payloads = []

    def set_rows(self, rows, payloads=None):
        self.beginResetModel()
        self.rows = [list(r) for r in rows]
        self.payloads = list(payloads) if payloads is not None else [None] * len(self.rows)
        self.endResetModel()

    def is_group(self, row):
        return len(self.rows[row]) == 1 and len(self.columns) > 1

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=QtCore.Qt.DisplayRole):
        if orientation != QtCore.Qt.Horizontal:
            return None
        if role == QtCore.Qt.DisplayRole:
            return self.columns[section].title
        if role == QtCore.Qt.TextAlignmentRole:
            return int(RIGHT if self.columns[section].right else LEFT)
        return None

    def cell(self, index):
        row = self.rows[index.row()]
        if self.is_group(index.row()):
            return row[0] if index.column() == 0 else Cell()
        return row[index.column()] if index.column() < len(row) else Cell()

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        cell = self.cell(index)
        if role == QtCore.Qt.DisplayRole:
            return cell.text
        if role == QtCore.Qt.ForegroundRole:
            return QtGui.QColor(cell.colour or theme.TEXT)
        if role == QtCore.Qt.TextAlignmentRole:
            return int(RIGHT if cell.right else LEFT)
        if role == ICON_ROLE:
            return cell.icon
        if role == GROUP_ROLE:
            return self.is_group(index.row())
        if role == LINK_ROLE:
            return cell.link
        if role == QtCore.Qt.FontRole:
            return theme.ui_font(12.5) if cell.ui else None
        return None

    def flags(self, index):
        if self.is_group(index.row()):
            return QtCore.Qt.ItemIsEnabled
        return QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable


class _Delegate(QtWidgets.QStyledItemDelegate):
    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect
        selected = bool(option.state & QtWidgets.QStyle.State_Selected)
        if selected:
            painter.fillRect(rect, QtGui.QColor(theme.ROW))
            if index.column() == 0:
                painter.fillRect(QtCore.QRect(rect.left(), rect.top(), 3, rect.height()), QtGui.QColor(theme.TEXT))
        painter.setPen(QtGui.QColor(theme.LINE))
        painter.drawLine(rect.topLeft(), rect.topRight())
        colour = index.data(QtCore.Qt.ForegroundRole)
        font = index.data(QtCore.Qt.FontRole) or option.font
        painter.setFont(font)
        inner = rect.adjusted(8, 0, -8, 0)
        if index.data(GROUP_ROLE):
            inner = rect.adjusted(8, 2, -8, 0)
        icon = index.data(ICON_ROLE)
        if icon:
            painter.drawPixmap(inner.left(), rect.top() + (rect.height() - 12) // 2, theme.icon(icon, 12, colour.name()))
            inner.setLeft(inner.left() + 17)
        painter.setPen(colour)
        metrics = QtGui.QFontMetrics(font)
        text = metrics.elidedText(str(index.data() or ""), QtCore.Qt.ElideRight, inner.width())
        painter.drawText(inner, int(index.data(QtCore.Qt.TextAlignmentRole)), text)
        painter.restore()


class FlatTable(QtWidgets.QTableView):
    rowChosen = QtCore.Signal(object)               # the payload of the row the user picked
    cellChosen = QtCore.Signal(object, int)         # payload and column, for a cell marked as a link

    def __init__(self, columns, row_height=24, px=12, parent=None):
        super().__init__(parent)
        self.model_ = RowsModel(columns, self)
        self.setModel(self.model_)
        self.setItemDelegate(_Delegate(self))
        self.setFont(theme.mono_font(px))
        self.setShowGrid(False)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(row_height)
        self.verticalHeader().setMinimumSectionSize(row_height)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsClickable(False)
        header.setFixedHeight(row_height)
        header.setFont(theme.mono_font(px, 500))
        header.setMinimumSectionSize(20)
        for k, column in enumerate(columns):
            if column.width is None:
                header.setSectionResizeMode(k, QtWidgets.QHeaderView.Stretch)
            else:
                header.setSectionResizeMode(k, QtWidgets.QHeaderView.Fixed)
                header.resizeSection(k, column.width)
        self.viewport().setCursor(QtCore.Qt.PointingHandCursor)
        self.clicked.connect(self._clicked)
        self.activated.connect(self._clicked)
        self._quiet = False

    def set_rows(self, rows, payloads=None, keep=None):
        """Fill the table. keep: the payload to stay selected (compared with ==)."""
        self._quiet = True
        scroll = self.verticalScrollBar().value()
        self.clearSpans()
        self.model_.set_rows(rows, payloads)
        for r in range(len(self.model_.rows)):
            if self.model_.is_group(r):
                self.setSpan(r, 0, 1, len(self.model_.columns))
        self.verticalScrollBar().setValue(scroll)
        self._quiet = False
        if keep is not None:
            self.select(keep)

    def select(self, payload):
        """Mark the row with this payload (no signal)."""
        for r, p in enumerate(self.model_.payloads):
            if p is not None and p == payload:
                self._quiet = True
                self.selectRow(r)
                self.scrollTo(self.model_.index(r, 0))
                self._quiet = False
                return True
        self.clearSelection()
        return False

    def selected(self):
        rows = self.selectionModel().selectedRows()
        return self.model_.payloads[rows[0].row()] if rows else None

    def _clicked(self, index):
        if self._quiet or not index.isValid():
            return
        payload = self.model_.payloads[index.row()]
        if payload is None:
            return
        if index.data(LINK_ROLE):
            self.cellChosen.emit(payload, index.column())
        self.rowChosen.emit(payload)

    def rows_text(self):
        """The table as lists of strings (for tests)."""
        return [[c.text for c in row] for row in self.model_.rows]
