"""The models of the OWON HDS200 / HDS300 handheld family, and what this package knows differs
between them.

OWON's current firmware for all of them is one and the same program; it decides at run time, from
the model name in the scope's factory data, what the hardware has. That name is what `:MODel?`
answers, the internal name (`HDS2102S_LS`); `*IDN?` gives the name on the case in its second field
(`HDS2102S`). The project's patched firmware is that program too, so it runs on each of them, with
one update package per model.

The data below was measured in the project's emulator of that program, one run per model name:
which timebases each model takes, and whether it has the signal generator. The generator is there
exactly when the name before the `_` has an `S` after its fourth character (the stock firmware's
own test); an `E` marks the HDS300 variants. The multimeter is the same on every model as far as is
known. Board lines and the major version of the stock firmware each one runs:

    200 MHz `_LS` boards   HDS2202S, HDS3202S, HDS2202    37 timebases, 1 ns .. 1000 s    V2.x
    100 MHz `_LS` boards   HDS2102S, HDS310S, HDS2102     36 timebases, 2 ns .. 1000 s    V4.x
    the older `_1` boards  HDS242S, HDS242, HDS272S,      35 timebases, 5 ns .. 1000 s    V8.x
                           HDS272, HDS307S, HO52 (sold by Hanmatek)

The scope's bootloader takes an update package only when its model name equals the scope's
internal name and its major version equals the installed one (scopeapp.package checks both first).

`refusal(model, command)` is the per-model part of the allow-list: the link asks it before every
command and sends nothing it objects to. Every other limit of the command table (volts per
division, the generator's ranges, the multimeter) is the HDS2202S's, for every model: nothing
measured says otherwise.
"""
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Optional, Tuple

from .table import SET, TIMEBASES as _TABLE_TIMEBASES

# the timebases each board line takes, fastest first, as the command table spells them
TIMEBASES_1NS = ("1.0ns", "2.0ns", "5.0ns", "10ns", "20ns", "50ns", "100ns", "200ns", "500ns",
                 "1.0us", "2.0us", "5.0us", "10us", "20us", "50us", "100us", "200us", "500us",
                 "1.0ms", "2.0ms", "5.0ms", "10ms", "20ms", "50ms", "100ms", "200ms", "500ms",
                 "1.0s", "2.0s", "5.0s", "10s", "20s", "50s", "100s", "200s", "500s", "1000s")
TIMEBASES_2NS = TIMEBASES_1NS[1:]
TIMEBASES_5NS = TIMEBASES_1NS[2:]
assert TIMEBASES_1NS == _TABLE_TIMEBASES, "the command table's timebases are those of the 200 MHz boards"


@dataclass(frozen=True)
class Model:
    name: str                       # the internal name, `:MODel?`: `HDS2102S_LS`
    display: str                    # the name on the case, field 2 of `*IDN?`: `HDS2102S`
    version: str                    # the stock firmware of its board line the project knows: `V4.7.1`
    timebases: Tuple[str, ...]      # every timebase it takes, fastest first
    generator: bool                 # it has the signal generator

    @property
    def major(self):
        """The major version of the firmware its board line runs: 2, 4 or 8."""
        return major(self.version)


_ALL = (
    # 200 MHz `_LS` boards, V2.x (V2.5.1: the version the project's firmware is made from)
    Model("HDS2202S_LS", "HDS2202S", "V2.5.1", TIMEBASES_1NS, True),
    Model("HDS2202SE_LS", "HDS3202S", "V2.5.1", TIMEBASES_1NS, True),
    Model("HDS2202_LS", "HDS2202", "V2.5.1", TIMEBASES_1NS, False),
    # 100 MHz `_LS` boards, V4.x (V4.7.1: OWON's current)
    Model("HDS2102S_LS", "HDS2102S", "V4.7.1", TIMEBASES_2NS, True),
    Model("HDS2102SE_LS", "HDS310S", "V4.7.1", TIMEBASES_2NS, True),
    Model("HDS2102_LS", "HDS2102", "V4.7.1", TIMEBASES_2NS, False),
    # the older `_1` boards, V8.x (V8.8.2)
    Model("HDS242S_1", "HDS242S", "V8.8.2", TIMEBASES_5NS, True),
    Model("HDS242_1", "HDS242", "V8.8.2", TIMEBASES_5NS, False),
    Model("HDS272S_1", "HDS272S", "V8.8.2", TIMEBASES_5NS, True),
    Model("HDS272_1", "HDS272", "V8.8.2", TIMEBASES_5NS, False),
    Model("HDS272SE_1", "HDS307S", "V8.8.2", TIMEBASES_5NS, True),
    # ... and one that Hanmatek sells under its own name (the public repository's discussion 18: its owner's report)
    Model("HDS252_1", "HO52", "V8.8.2", TIMEBASES_5NS, False),
)
MODELS = MappingProxyType({m.name: m for m in _ALL})          # by internal name
# other names on the case (field 2 of `*IDN?`) for a model above: the same board, the same internal name. The
# Hanmatek HO102S answers `HANMATEK,HO102S,<serial>,V4.7.1` to *IDN? and `HDS2102S_LS` to :MODel?
REBADGED = MappingProxyType({"HO102S": MODELS["HDS2102S_LS"]})
assert len(MODELS) == len({m.display for m in _ALL}) == len(_ALL), "a model name twice"
assert not set(REBADGED) & {m.display for m in _ALL}, "a rebadged name is also a model's own name"
BY_DISPLAY = MappingProxyType({**{m.display: m for m in _ALL}, **REBADGED})   # by the name on the case
DEFAULT = MODELS["HDS2202S_LS"]                               # the model the project was made on

_VERSION = re.compile(r"V(\d+)(?:\.\d+)*")


def major(version):
    """The major number of a firmware version text (`V4.7.1` -> 4), or None for anything else."""
    m = _VERSION.fullmatch(version) if isinstance(version, str) else None
    return int(m.group(1)) if m else None


def lookup(name):
    """The Model with this internal name or name on the case, exactly as spelled; None for any other text."""
    if not isinstance(name, str):
        return None
    return MODELS.get(name) or BY_DISPLAY.get(name)


def identify(idn_name, model_reply):
    """The Model a scope is, from field 2 of its `*IDN?` and its `:MODel?` reply, or None. Both
    must name the same known model: the IDN by the name on the case, :MODel? by its internal name
    (or, as the HDS2202S has been allowed to, by the name on the case as well)."""
    m = BY_DISPLAY.get(idn_name) if isinstance(idn_name, str) else None
    if m is None or not isinstance(model_reply, str):
        return None
    return m if model_reply.strip() in (m.name, m.display) else None


def is_generator_command(command):
    """Does this command read or drive the signal generator? Every :FUNCtion node (also
    :FUNCtion:BUZZer: the key click is kept in the generator's branch, so it counts), the output
    switch :CHANnel, the generator mode `:MODe AG`, and the patch's test frames `:DECode GEN ...`."""
    path = command.entry.path
    if path == ":FUNCtion" or path.startswith(":FUNCtion:") or path == ":CHANnel":
        return True
    word = (command.arg or "").partition(" ")[0]
    if command.kind == SET and path == ":MODe":
        return word == "AG"
    return command.kind == SET and path == ":DECode" and word == "GEN"


def refusal(model, command):
    """Why `command` (a table Command) must not go to a scope of this model, or "" when it may.
    model None: the model is not known, and nothing may go."""
    if model is None:
        return f"{command} not sent: the model of this scope is not known"
    if not model.generator and is_generator_command(command):
        return f"{command} not sent: the {model.display} has no signal generator"
    if command.kind == SET and command.entry.path == ":HORizontal:SCALe" and command.arg not in model.timebases:
        return (f"{command} not sent: the {model.display} has no {command.arg}/div; its timebases go "
                f"from {model.timebases[0]} to {model.timebases[-1]}")
    return ""


def has_generator(identity):
    """False when the scope of this Identity is known to have no generator; True otherwise (no
    scope, or one whose model is not known: what to show is then not decided here)."""
    spec = getattr(identity, "spec", None)
    return spec is None or spec.generator
