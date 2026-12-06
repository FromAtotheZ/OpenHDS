"""The gate: the last check on the exact bytes of a packet, just before they are written.

Three stages, in this order (analysis/desktop_app.md section 5, items 2 and 3):
  1. lexical()      the shape the firmware's queue, lexer and parser accept (scpi.md 1.2, 1.3, 6.5); a
                    query may carry one word of letters behind one blank, the form of `:DECode? M`, or one
                    letter, one blank and one word of letters, the form of `:DECode? R TRIGGER`, or F and two
                    numbers, the form of `:MEMory? F 0 32768` (fw/decode_ui.c: the stock lexer hands a
                    query's text to the handler)
  2. table_check()  the (path, direction, argument) read back out of the bytes must be in the table; a query's
                    text one of the entry's query_args, or the one text with numbers its app_query takes, in
                    the form it would build (`F <start> <count>` of :MEMory only)
  3. deny_check()   the do-not-send list of scpi.md section 4, hard-coded here and checked last;
                    with it the one argument of the patch that must never go out, `:DECode KEY 9`

Stage 1 and 3 know nothing about the table, so a wrong table entry still cannot get a query to a
branch node shaped wrongly, or any forbidden node at all, onto the wire. Transport.write() calls
check() on every packet; there is no way around it.
"""
import re

from . import table as _table
from .errors import BadArgument, GateError

MIN_LEN, MAX_LEN = 3, 35            # FUN_08015438 accepts 3..35 characters
MAX_LEVELS, MAX_TOKEN = 6, 13       # path depth; characters kept per node token

_STAR = re.compile(rb"\*[A-Z]{3}\??")
_TOKEN = re.compile(rb"[A-Za-z123]+")
_ARGUMENT = re.compile(rb"[A-Za-z0-9.+-]+(?: +[A-Za-z0-9.+-]+)*")     # words of plain characters, no outer spaces
# the text of a query: one word of letters, a letter, one blank and a word of letters (`R TRIGGER`), or F and two
# numbers of at most 6 and 5 digits (`F 0 32768`, the flash read); the table says which
_QUERY_TEXT = re.compile(rb"[A-Za-z]+|[A-Za-z] [A-Za-z]+|F [0-9]{1,6} [0-9]{1,5}")


def lexical(data):
    """Check the shape of one packet. Returns (path, "set" | "query", argument or None)."""
    if type(data) is not bytes:
        raise GateError(f"lexical: a packet must be bytes, not {type(data).__name__}")
    if not MIN_LEN <= len(data) <= MAX_LEN:
        raise GateError(f"lexical: {len(data)} characters (the scope takes {MIN_LEN}..{MAX_LEN}): {data!r}")
    if any(not 0x20 <= b <= 0x7A for b in data):
        raise GateError(f"lexical: a character outside 0x20..0x7A: {data!r}")
    if any(c in data for c in (b"#", b";", b"\r", b"\n")):
        raise GateError(f"lexical: '#', ';', CR or LF in a packet: {data!r}")
    if data[:1] == b"*":
        if not _STAR.fullmatch(data):
            raise GateError(f"lexical: not of the form *XXX or *XXX?: {data!r}")
        return data[:4].decode("ascii"), (_table.QUERY if data.endswith(b"?") else _table.SET), None
    if data[:1] != b":":
        raise GateError(f"lexical: a command starts with ':' or '*': {data!r}")
    head, space, argument = data.partition(b" ")
    text = None
    if space and head.endswith(b"?"):               # a query with a text behind one blank (`:DECode? M`)
        path, kind, text = head[:-1], _table.QUERY, argument
        if not _QUERY_TEXT.fullmatch(argument):
            raise GateError(f"lexical: behind a query one blank and one word of letters, a letter, a blank and a "
                            f"word of letters, or F and two numbers: {data!r}")
    elif space:
        path, kind, text = head, _table.SET, argument
        if not _ARGUMENT.fullmatch(argument):
            raise GateError(f"lexical: a set needs one clean, non-empty argument: {data!r}")
    elif head.endswith(b"?"):
        path, kind = head[:-1], _table.QUERY
    else:
        raise GateError(f"lexical: a set with no argument: {data!r}")
    tokens = path[1:].split(b":")
    if len(tokens) > MAX_LEVELS:
        raise GateError(f"lexical: more than {MAX_LEVELS} levels: {data!r}")
    for token in tokens:
        if not _TOKEN.fullmatch(token):
            raise GateError(f"lexical: node names take letters and the digits 1 2 3 only: {data!r}")
        if len(token) > MAX_TOKEN:
            raise GateError(f"lexical: a node name over {MAX_TOKEN} characters: {data!r}")
    return path.decode("ascii"), kind, (text.decode("ascii") if text is not None else None)


def table_check(parsed, table=None):
    """The parsed packet must be exactly what the table would have built."""
    table = _table.TABLE if table is None else table
    path, kind, argument = parsed
    entry = table.get(path)
    if entry is None:
        raise GateError(f"table: {path} is not in the command table")
    if kind == _table.QUERY:
        if not entry.can_query:
            raise GateError(f"table: {path} has no query (the scope would crash)")
        if argument is None or argument in entry.query_args:
            return
        if entry.app_query is None:
            raise GateError(f"table: {path}? takes no text {argument!r} behind it")
        try:
            canonical = entry.app_query(argument)
        except BadArgument as e:
            raise GateError(f"table: {path}? {argument!r}: {e}") from None
        if canonical != argument:
            raise GateError(f"table: {path}? {argument!r} is not in the form to send ({canonical!r})")
        return
    if not entry.can_set:
        raise GateError(f"table: {path} cannot be set (the scope would crash)")
    if entry.arg is None:
        if argument is not None:
            raise GateError(f"table: {path} takes no argument")
        return
    try:
        canonical = entry.arg(argument)
    except BadArgument as e:
        raise GateError(f"table: {path}: {e}") from None
    if canonical != argument:
        raise GateError(f"table: {path}: argument {argument!r} is not in the form to send ({canonical!r})")


# ---- the hard deny list ----
# Each node as (short form, long form) per level, upper case, as the firmware matches names (scpi.md 1.4).
# A token is caught when it is the short form, the long form, or anything in between; the long form is
# compared over the 13 characters the firmware keeps. subtree=True also catches everything below the node.
_DENY = (
    ((("DOWN", "DOWNLOAD"),), True, "factory-block download / flash write"),
    ((("S", "SELFCORREC"),), True, "self-calibration overwrites the calibration tables"),
    ((("AUT", "AUTOCALIBRATION"),), True, "AUT may reach :AUTocalibration (self-calibration)"),
    ((("SEC", "SECURITY"),), True, "option bytes / read-out protection (stock name of :DECode)"),
    ((("VIDEO", "VIDEO"),), True, "raw LCD register write (stock name of :SNAP)"),
    ((("VOLFULL", "VOLFULL"),), True, "calibration table write (stock name of :MEMory)"),
    ((("SER", "SERIAL"),), True, "serial-number overwrite and flash write"),
    ((("INT", "INTERNAL"),), True, "hidden :INTernal commands (software reset, palette registers)"),
    ((("PRACTISE", "PRACTISE"),), False, "factory key-test mode blocks every key"),
    ((("PRACTISE", "PRACTISE"), ("DMMCAL", "DMMCAL")), True, "DMM calibration mode"),
    ((("PRACTISE", "PRACTISE"), ("ADCT", "ADCTEST")), True, "ADC timing sweep changes the calibration"),
    ((("PRACTISE", "PRACTISE"), ("CRC", "CRC")), True, "on the do-not-send list"),
    ((("PRACTISE", "PRACTISE"), ("TXT", "TXT")), True, "writes the factory block to flash"),
    ((("PRACTISE", "PRACTISE"), ("BEEP", "BEEP")), True, "continuous buzzer"),
)
_RAW_PREFIXES = (b"STARTCLC", b"CLCG", b"DMM")      # the factory calibration pre-filter (FUN_08012D78)
# `:DECode KEY <n>` as fw/decode_ui.c reads it (remote_key): the first three letters, then up to three
# digits after the spaces. 9 is the System key. Upper case, as _denied_piece compares.
_SYSTEM_KEY = re.compile(rb"KEY[^ ]* +0*9(?![0-9])")


def _hit(token, short, long):
    token = token[:MAX_TOKEN]
    return token.startswith(short) and long[:MAX_TOKEN].startswith(token)


def _denied_piece(piece):
    upper = piece.strip(b" ").upper()
    for prefix in _RAW_PREFIXES:
        if upper.startswith(prefix):
            return f"a packet starting with {prefix.decode()} talks to the factory calibration protocol"
    if upper == b"END":
        return "the hidden command `end`"
    tokens = re.split(rb"[ ?]", upper.lstrip(b":"), maxsplit=1)[0].decode("latin-1").split(":")
    for pattern, subtree, why in _DENY:
        if len(tokens) < len(pattern) or (not subtree and len(tokens) != len(pattern)):
            continue
        if all(_hit(t, short, long) for t, (short, long) in zip(tokens, pattern)):
            return f":{':'.join(long for _, long in pattern)} - {why}"
    if len(tokens) == 1 and _hit(tokens[0], "DEC", "DECODE"):
        argument = upper.partition(b" ")[2].lstrip(b" ")
        if _SYSTEM_KEY.match(argument):
            return (":DECode KEY 9 - the System key: its menu holds the factory reset (Default setting) and a "
                    "long press of it arms a firmware update")
    return None


def denied(data):
    """Why these bytes are on the do-not-send list, or None. Takes any bytes, also malformed ones."""
    try:
        raw = bytes(data)
    except TypeError:
        return "not bytes"
    if b"#" in raw:
        return "'#' switches the scope into binary download mode"
    for piece in re.split(rb"[;\r\n\0]", raw):          # the scope splits a packet at these
        why = _denied_piece(piece)
        if why:
            return why
    return None


def deny_check(data):
    why = denied(data)
    if why:
        raise GateError(f"deny list: {why}: {data!r}")


def check(data, table=None):
    """All three stages. Returns the parsed (path, kind, argument); raises GateError."""
    parsed = lexical(data)
    table_check(parsed, table)
    deny_check(data)
    return parsed
