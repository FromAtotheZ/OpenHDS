"""The stock firmware images the patch can be built for: one table module per image (a05.py is the model).

    import targets
    T = targets.load("a05")        # the module: T.BASE, T.REGIONS, T.KEY_SITE, T.SCPI_EMU.BUILDER ...
    targets.names()                # ["a05", ...]

tools/build_patch.py --target NAME builds for one of them; experiments/ram/scpi_table (scpi_emu, ram_scpi,
static_scan) take their addresses from the same table. A table holds facts about the stock image only.
"""
import importlib
import os
import re

DEFAULT = "a05"
HERE = os.path.dirname(os.path.abspath(__file__))


class TargetError(ValueError):
    pass


def names():
    return sorted(f[:-3] for f in os.listdir(HERE) if re.fullmatch(r"[a-z][a-z0-9]*\.py", f))


def _facts(obj):
    return {n for n in vars(obj) if n.isupper()}


def load(name):
    """The table module of target `name`. TargetError (one line) if there is none, or if it lacks a name that the
    model table a05 has (also inside the SCPI_EMU and SCPI_REWORK groups)."""
    if name not in names():
        raise TargetError(f"no target {name!r}: tools/targets has {', '.join(names())}")
    mod = importlib.import_module(f"{__name__}.{name}")
    model = importlib.import_module(f"{__name__}.{DEFAULT}")
    missing = sorted(_facts(model) - _facts(mod))
    for group in ("SCPI_EMU", "SCPI_REWORK"):
        if hasattr(mod, group):
            missing += sorted(f"{group}.{n}" for n in _facts(getattr(model, group)) - _facts(getattr(mod, group)))
    if missing:
        raise TargetError(f"target {name!r} (tools/targets/{name}.py) lacks: {', '.join(missing)}")
    if mod.NAME != name:
        raise TargetError(f"tools/targets/{name}.py says NAME = {mod.NAME!r}")
    return mod
