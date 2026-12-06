"""The scope's list menus as the scope shows them: `:DECode? R <list>`, one question per list (fw/decode_ui.c
rows_report; builds from 29350435 on, whose `:DECode? C` names `rows`). Reading changes nothing on the scope.

    rows = menus.read_rows(link, "TRIGGER")          # parsers.MenuRows: name, ch, title, rows (index, label, value, grey)
    rows.value("Sweep")                              # -> "Auto"
    every = menus.read_all_rows(link)                # {name: MenuRows} for all twelve lists, in the scope's order

A list's name must be one of LISTS, spelled so (the table sends nothing else). CH and ITEMS are the lists of the
channel selected on the scope (`ch`). An older build answers with its report: parse_rows then raises ParseError.
"""
from .parsers import parse_rows
from .table import ROW_LISTS, build_query

LISTS = ROW_LISTS                   # TRIGGER CH HORIZONTAL MEASURE ITEMS MULTIMETER SAVE REFERENCES SYSTEM ABOUT DECODE METER
PATH = ":DECode"
TIMEOUT = 5.0                       # seconds for one list's reply (the link's own timeout is shorter)


def query_text(name):
    """The text behind `:DECode? ` that reads the list `name` (`R TRIGGER`)."""
    return "R " + name


def read_rows(link, name, timeout=TIMEOUT):
    """One list's rows: one `:DECode? R <name>` through the link. Raises what the link raises (BadArgument at once
    for a name not on the list), and ParseError for an answer that is no list's rows."""
    return parse_rows(link.query(PATH, query_text(name)).result(timeout))


def read_all_rows(link, names=LISTS, timeout=TIMEOUT):
    """{name: MenuRows} for each of `names`, one question each (all queued at once, answered in turn). A name not on
    the list raises before any of them is sent."""
    names = tuple(names)
    for name in names:
        build_query(PATH, query_text(name))
    futures = [(name, link.query(PATH, query_text(name))) for name in names]
    return {name: parse_rows(future.result(timeout)) for name, future in futures}
