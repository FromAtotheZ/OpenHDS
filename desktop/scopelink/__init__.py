"""scopelink: the only way this project's desktop software talks to an OWON HDS200 / HDS300
handheld scope (every model in `models`; made on the HDS2202S).

The scope switches off when it gets a malformed command (a query to a set-only node, a set to a
query-only node, anything to a branch node), and some commands damage it. So nothing here sends
a string: a command is a path from the table (`table.py`, scpi.md spelling) plus a value, the table
rewrites the value into the form the firmware needs, and the gate (`gate.py`) checks the final bytes
inside the transport. No Qt; plain threads and concurrent.futures, usable from scripts as well.

Connect (both return a started Link at once; `link.ready` is a Future of the Identity):

    import scopelink
    link = scopelink.connect_sim()                 # a simulated patched scope at the real scope's pace
    link = scopelink.connect_sim(scopelink.SimScope(firmware="stock"))    # instant replies, other firmware
    link = scopelink.connect_usb()                 # the real scope; raises TransportError if not found
    ident = link.ready.result(5)                   # Identity: idn, model, firmware (PATCHED / SAFE_MODE /
                                                   #   STOCK / UNKNOWN), build, patch, safe, foreign, and spec:
                                                   #   the models.Model (model_name `HDS2102S_LS`, display_name
                                                   #   `HDS2102S`, its timebases, whether it has a generator);
                                                   #   caps: what a build from 29350435 on says it has
                                                   #   (`:DECode? C`, asked once at connect; else None)

Use (any thread; every call returns a concurrent.futures.Future at once):

    link.query(":CH1:SCALe").result(2)             # -> "1e+00" (text); a frame gives bytes; :DECode gives the report
    link.set(":CH1:SCALe", "200mV").result(2)      # sends once, reads back, -> what the scope now says ("2e-01")
    link.set(":DECode", "REBOOT", confirmed=True)  # caution commands need confirmed=True (ask the user first)
    link.set(":DECode", "KEY 11")                  # a key press through the patch: 1..18, never 9 (System)
    link.query(":DECode", "M").result(2)           # `:DECode? M`, the one query with a text: the multimeter in one
                                                   #   line (builds from 28899978 on) -> parsers.parse_dmm_line
                                                   #   (also L, T, S, C, R and `R <list>`: table.py)
    menus.read_rows(link, "TRIGGER")               # a list menu's rows as the scope shows them (`:DECode? R`,
    menus.read_all_rows(link)                      #   builds from 29350435 on), one list or all twelve
    handle = link.poll(":TRIGger:STATus", 0.2, callback)    # callback(path, value, error); handle.cancel()
    link.pause_polling(); link.resume_polling()    # e.g. around a screenshot or an export

A setter takes numbers, the table's words, and also the scope's own texts (`1e+00`, `1.00 V`,
`0.00pV`, `30min`), so a read-back or a header value can be handed straight back.

set / query / poll raise at once for a request that can never be sent: UnknownCommand, NotAllowed,
BadArgument, ConfirmationRequired. What depends on the scope arrives through the Future:
ReplyTimeout, FrameError, NotAvailable (patch command, other firmware), NotOnThisModel (a
NotAvailable: a timebase the model does not have, the generator of a model without one),
PreconditionFailed, ForeignDevice, LinkLost, LinkClosed (all in `errors`).

Models (`models`): the same firmware program runs on every model of the family, so one table serves
them all; what differs is in `models.MODELS` (internal name -> Model) and `models.refusal`, which
the link asks before every command. `SimScope(model="HDS2102S_LS")` plays another model.

Preconditions (PreconditionFailed, nothing is sent): V/div only on a channel that is on, memory
depth only while running, :MEMory? only when stopped, :DMM commands only in DMM mode. The link
judges them by what the scope last told it - any header, :TRIGger:STATus?, :CHx:DISPlay?, :MODe?
reply that passed through it, also from your polls - and asks by itself when that is missing or
older than `state_max_age` (1 s). A GUI may grey controls out as well; it need not be the guard.

Subscribe to state changes (CONNECTING, CONNECTED, FOREIGN, RESTARTING, LOST, CLOSED):

    unsubscribe = link.subscribe(lambda event: ...)     # Event(state, identity, reason)
    link.state, link.identity                           # the same, on demand

FOREIGN: the device is not a known model of the family (both *IDN? field 2 and :MODel? must name
the same one) with a known firmware; after the identity queries nothing
at all is sent to it. Listeners, poll callbacks and Future callbacks run on the link's worker
thread: pass the data to your own thread (a Qt signal) and return. After FOREIGN, LOST or
RESTARTING the link is finished; make a new one when the user presses Connect. `link.close()`
releases the USB device for other tools.

Replies are plain text or bytes; `parsers` turns them into values:

    head = parsers.parse_head(link.query(":DATa:WAVe:SCReen:HEAD").result(2))
    wave = parsers.parse_waveform(link.query(":DATa:WAVe:SCReen:CH1").result(2), head, 1)   # numpy: wave.t, wave.v
    parsers.parse_measurement(...), parsers.parse_decode_report(...), parsers.parse_memory(...),
    parsers.parse_memory_both(...)                 # after link.set(":MEMory", "BOTH"): CH1, CH2 pairs
    parsers.parse_dmm_line(link.query(":DECode", "M").result(2))     # DmmLine: function, range, auto, hold, rel, the
                                                   #   reading as displayed, a real overload, seq, the scope's own
                                                   #   min / avg / max; `on` False outside multimeter mode
    parsers.parse_quantity("250KSa/s")

What can be sent: `scopelink.TABLE` (path -> Entry: can_set, can_query, arg.choices, reply kind,
timeout, caution, requires, note). Every command and reply is appended to
desktop/logs/scopelink-<date>.log (or `log_path=`).

Watch the traffic (a command log on screen): the link option `observer`, with connect_sim /
connect_usb or with Link itself:

    link = scopelink.connect_sim(observer=lambda mark, text: ...)    # every line of the log as it is written:
                                                        #   `>` sent, `<` reply, `~` dropped, `!!` trouble, `--` state

The simulator can play capture records instead of its test signals (see `sim`):

    scope = scopelink.SimScope()
    scope.load_records([scopelink.Record(ch1_codes, ch2_codes, sample_rate=1e6, scale=(1.0, 1.0), zero=(22, -58))])
    # every completed capture now holds the next record; :MEMory? returns it; `plan` / `live_record` choose

It also has the scope's other two instruments (`simmeter`, `simgen`): the mode, a multimeter with
ranges, overload, REL and HOLD, and the generator with the limits of this model:

    scope.dmm_input = lambda function, t: 12.3 + 0.1 * math.sin(t)     # what is on the meter's leads (V, A, ohm, F)

On the real scope so far (2026-12-01, V2.5.1 with patch build 28856937): the identity gate, line
queries (35-48 ms each), the header and both screen frames. Parsers and simulator follow the replies
saved that day (desktop/tests/data/real_2026-12-01). Setters, :MEMory?, :SNAP?, stray-reply drains
and the lost-link path have run against the simulator only. So have the additions for the build
after 28859066, which are read from fw/decode_ui.c: the `# end` line that ends the :DECode? report
(the link stops reading there; without it, on older builds, after 0.3 s of silence), its theme=
field, :DECode THEme / COLour / KEY / GEN INV and :MEMory BOTH. The table does not know which build
first served which word: an older build acts on the first letter (THEme as TEST, COLour as CH1), so
decide with `accept_build` which builds may get patch commands. `desktop/check_real.py` is the
read-only check to run on the scope after a change.

`:DECode? M` (build 28899978): the parser follows three replies the real scope gave to it by hand on
2026-12-01 (DC volts, open leads in resistance, scope mode); every other word of the line, and the
simulator's meter screen statistics, are read from fw/meter.c. This package has not sent it to the
scope itself yet. An older build answers it with its :DECode? report (`parse_dmm_line` then raises
ParseError): whoever asks decides by the build number (scopeapp.meterread.has_combined).

Colour themes (build 29184522 on, fw/decode_ui.c theme_command / theme_report): `:DECode THEme 0..15`
(8..15 the own slots 1..8), `THEme P <s> <e> <hhhh..>` (1 to 3 colours; 35 characters leave no room
for the 4 the firmware takes), `THEme N <s> <name>`, `THEme SAVE <s>`, `THEme DEL <s>` (a caution
word), and `:DECode? T` -> parsers.parse_theme_list. The four slot words are never merged in the
queue. An older build takes THEme 0..4 only and answers `:DECode? T` with its report, and one from
before THEme reads every T word as TEST: scopeapp.scopethemes.has_themes decides by the build. All of
it has run against the simulator only.

What a build has (build 29350435 on, fw/decode_ui.c caps_report): `:DECode? C` -> parsers.parse_caps, a Caps
with the build, the model, the modes in the order of PROTO (Modbus after IR from 29355032 on), the FFT windows,
the query letters and `has`, the feature names. The link asks it once at connect, only of a patched build that
can answer it (an older one would send its report; parse_caps gives None for that), and keeps it as
Identity.caps; scopeapp.features asks for a name with it, and by the build number where there is none.
`:DECode? R <list>` (the same builds, rows_report) -> parsers.parse_rows: a list menu's rows as the scope
shows them; `menus` reads one list or all. Both are read from the firmware source and have run against the
simulator only.
The flash read (build 29354375 on, fw/decode_ui.c flash_send; named `flash` in `:DECode? C` from 29359584 on):
`:MEMory? F <start> <count>` answers framed with `count` bytes (1..32768) of the scope's 512 KB internal flash, the
length 0 for anything else and in safe mode, in any mode. Only Link.read_flash sends it (table.build_flash_read;
build_query never makes it, so no typed line or bridge line can): the whole flash in pieces of 32 KB, twice, compared
and checked for blank, only where link.flash_refusal finds nothing against it; cancellable, with progress per piece.
The same reads as tools/usb_backup.py, which was run on the scope; this package's own run has been against the
simulator (its flash is a made-up pattern) only.
"""
from . import errors, gate, menus, models, parsers, table
from .link import Event, Firmware, Identity, Link, LinkState, Poll
from .sim import Record, SimScope, SimTransport
from .table import TABLE, Reply
from .transport import Transport, UsbTransport

__all__ = ["connect_sim", "connect_usb", "Link", "LinkState", "Firmware", "Identity", "Event", "Poll", "TABLE",
           "Reply", "Record", "SimScope", "SimTransport", "UsbTransport", "Transport", "errors", "gate", "models",
           "parsers", "table"]


def connect_sim(scope=None, **link_options):
    """A started Link to a simulated scope: `scope`, or a new patched one that answers at the pace
    measured on the real scope (26 ms per reply), so a GUI sees realistic refresh rates."""
    link = Link(SimTransport(scope if scope is not None else SimScope(realistic=True)), **link_options)
    link.connect()
    return link


def connect_usb(**link_options):
    """A started Link to the scope on USB. Claims the device: close the link before using the CLI tools."""
    link = Link(UsbTransport(), **link_options)
    link.connect()
    return link
