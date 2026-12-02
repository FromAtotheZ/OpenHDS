"""Table cells that several pages of the results panel share."""
from .. import theme
from ..widgets.table import Cell


def check_cell(state, text):
    """The outcome of a check: a tick, a cross or a dash in its colour, then the words."""
    return Cell(text, theme.STATE_COLOURS[state], icon=state)
