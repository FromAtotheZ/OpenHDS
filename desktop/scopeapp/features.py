"""What the connected firmware can do, asked by name: `features.has(identity, "plog")`. No Qt, nothing is sent.

From build 29350435 on the scope says it itself: the link asks `:DECode? C` once at connect and keeps the answer
as `Identity.caps` (scopelink.parsers.parse_caps). Its `has=` names are then what counts, whatever the build number
would say: a later build may leave something out, or add names this app does not know yet.

An older build answers that question with its report, so the link does not ask it; for such a build the number
tells. SINCE names, for each feature the app asks about, the first build that had it - the constants the app
compared builds with before. A name that is not in SINCE (the Lane view, the high-voltage warning, ...) is not
claimed for a build that did not say it has it.

Either way nothing is claimed unless the patch is in use: not the stock firmware, not safe mode, not a build the
link refused (Identity.patch). `identity` is scopelink's Identity, None, or anything with `patch` and `build`
(and optionally `caps`).
"""
from dataclasses import dataclass
from typing import FrozenSet, Tuple

from scopelink import sensors as link_sensors
from scopelink.parsers import CAPS_BUILD
from scopelink.sim import MODBUS_BUILD, MODES, PULSE_BUILD, STRIPS_BUILD
from scopelink.table import FLASH_BUILD

from . import meterread, scopelog, scopethemes

# the first build of each feature, for builds that do not say what they have (the names of `:DECode? C` has=)
SINCE = {
    "strips": STRIPS_BUILD,                     # Screen memory = Strips (`:DECode X 1`)
    "meter": meterread.COMBINED_BUILD,          # the multimeter in one line (`:DECode? M`)
    "plog": scopelog.LOG_BUILD,                 # the packet log (`:DECode? L`)
    "themes": scopethemes.THEME_BUILD,          # 16 themes, 8 own slots (`:DECode? T`)
    "sensors": link_sensors.SENSOR_BUILD,       # the meter's sensors and limit alarm (`:DECode? S`)
    "scope": link_sensors.SCOPE_BUILD,          # the meter's line on the scope screen (SENsor SCOPE)
    "rows": CAPS_BUILD,                         # the list menus' rows (`:DECode? R`)
    "flash": FLASH_BUILD,                       # the flash read, the backup (`:MEMory? F`; named in caps from 29359584)
}
CAPS, BUILD = "caps", "build"


@dataclass(frozen=True)
class Features:
    names: FrozenSet[str]       # what the connected firmware has
    source: str                 # CAPS: the scope said so; BUILD: worked out from its build number; "": no patch in use
    modes: Tuple[str, ...] = () # the Mode row's choices in the order of `:DECode PROTO` (caps `modes=`, else by build)

    def has(self, name):
        return name in self.names


NONE = Features(frozenset(), "")


def of(identity):
    """The Features of a connected scope's identity (NONE for None, the stock firmware, safe mode, a refused build)."""
    if identity is None or not getattr(identity, "patch", False):
        return NONE
    caps = getattr(identity, "caps", None)
    if caps is not None:
        return Features(frozenset(caps.has), CAPS, tuple(caps.modes))
    build = getattr(identity, "build", None)
    if not isinstance(build, int) or isinstance(build, bool):
        return NONE
    return Features(frozenset(name for name, first in SINCE.items() if build >= first), BUILD, modes_of(build))


def modes_of(build):
    """The Mode row's choices of a build that does not say them: Modbus after IR from MODBUS_BUILD on, Pulse last from
    PULSE_BUILD on (the simulator's constants, the only ones there are for these)."""
    modes = MODES[:8] + ("Modbus",) + MODES[8:] if build >= MODBUS_BUILD else MODES
    return modes + ("Pulse",) if build >= PULSE_BUILD else modes


def has(identity, name):
    """Has the firmware of `identity` the feature `name` (a name of `:DECode? C` has=)?"""
    return of(identity).has(name)
