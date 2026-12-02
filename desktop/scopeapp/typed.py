"""A command typed by hand (the line under the command log), judged before anything is sent.

`parse(text)` is the whole gate of that line. It does not build a string to send: it works out
which table entry the text names and hands the text's value to that entry's own builder
(scopelink.table.build_query / build_set). What comes back is either

  - a refusal, in words: the path is not on the list, the list does not allow that direction, the
    value is not one the table takes, or it is one of the two commands that restart the scope
    (those have buttons that ask first and then follow the scope through the restart); or
  - kind, path and value for ScopeClient.query / .set, with `command` - the exact text the table
    will put on the wire, which may be spelled differently from what was typed (`200mV` goes out
    as `0.2V`) - and `caution` when the table wants the user's agreement first.

Nothing typed can reach the scope except as such a table command; scopelink's gate checks the
bytes once more inside the transport.
"""
from dataclasses import dataclass
from typing import Optional

from scopelink import table as command_table
from scopelink.errors import BadArgument, NotAllowed, UnknownCommand

NOT_LISTED = "not on the list"


@dataclass(frozen=True)
class Typed:
    text: str                           # as typed, without the spaces around it
    kind: Optional[str] = None          # "query" or "set"
    path: Optional[str] = None
    value: Optional[str] = None         # the set's value as typed (the table rewrites it); of a query the text
    #                                     behind it, where the list has one (`:DECode? M`), else None
    command: Optional[str] = None       # the text the table sends
    caution: bool = False               # ask the user first
    refusal: Optional[str] = None       # why it is not sent; None: it may be


def parse(text):
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        return Typed(text, refusal="nothing typed")
    head, blank, behind = text.partition(" ")
    if head.endswith("?") and (not blank or behind):            # a question; one of the list carries a text (`:DECode? M`)
        path = head[:-1]
        try:
            command = command_table.build_query(path, behind if blank else None)
        except (UnknownCommand, BadArgument):                   # no such node, or no such text behind its question
            return Typed(text, refusal=NOT_LISTED)
        except NotAllowed:
            return Typed(text, refusal=f"{path} has no query")
        return Typed(text, "query", path, command.arg, str(command))
    path, space, value = text.partition(" ")
    entry = command_table.TABLE.get(path)
    if entry is None:
        return Typed(text, refusal=NOT_LISTED)
    if not space:
        value = None
        if entry.can_set and entry.arg is not None and entry.default is None:
            return Typed(text, refusal=f"{path} needs a value, or a ? to ask")
    try:
        command = command_table.build_set(path, value)
    except UnknownCommand:
        return Typed(text, refusal=NOT_LISTED)
    except NotAllowed:
        return Typed(text, refusal=f"{path} cannot be set")
    except BadArgument as e:
        return Typed(text, refusal=str(e))
    if command.final:
        what = "Update firmware" if (command.arg or "").startswith("UPDATE") else "Restart scope"
        return Typed(text, refusal=f"this restarts the scope: use the {what} button, which asks first and waits for "
                                   f"the scope to come back")
    return Typed(text, "set", path, value, str(command), bool(command.caution))
