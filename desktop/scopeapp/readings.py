"""The eight readings of the Readings tab: the levels of both wires, A - B at mark, at space and on
the idle bus, and the common mode - from the live trace (the mean of the last frames) or from the
capture on show (the levels of its packets). No Qt; the page lays the Reading cards out.
"""
from dataclasses import dataclass
from typing import Optional

import numpy as np

from . import limits, measure, theme, units


@dataclass
class Reading:
    name: str
    value: str
    colour: str = theme.TEXT
    note: str = ""
    state: Optional[str] = None         # ok: green with a tick, bad: red, None: grey


def cards(levels, idle, spread):
    """The eight cards for measure.Levels and measure.IdleLevels; spread: level name -> (min, max)."""
    def wire(name, key, colour):
        value = getattr(levels, key)
        lo_hi = spread.get(key)
        note = f"min {lo_hi[0]:.2f} · max {lo_hi[1]:.2f}" if lo_hi else ""
        return Reading(name, units.volts2(value) if value is not None else "–", colour,
                       note if value is not None else "no signal on this channel")

    def limited(name, value, limit, signed=True):
        if value is None:
            return Reading(name, "–", theme.TEXT, "needs both wires")
        ok = limit.judge(value) == "ok"
        return Reading(name, units.volts(value, signed=True) if signed else units.volts2(value), theme.TEXT,
                       limit.need, "ok" if ok else "bad")

    return [wire("A high (CH1)", "a_high", theme.CH1), wire("A low (CH1)", "a_low", theme.CH1),
            wire("B high (CH2)", "b_high", theme.CH2), wire("B low (CH2)", "b_low", theme.CH2),
            limited("A − B, mark", levels.diff_mark, limits.DIFF_MARK),
            limited("A − B, space", levels.diff_space, limits.DIFF_SPACE),
            limited("A − B, bus idle", idle.diff, limits.DIFF_IDLE) if idle.diff is not None or levels.diff_mark is None
            else Reading("A − B, bus idle", "–", theme.TEXT, "no idle bus in view"),
            limited("Common mode (A + B) / 2", levels.common, limits.COMMON_MODE, signed=False)]


def live(frames):
    """The cards for the live view. frames: (Levels, IdleLevels) of the last screen traces."""
    if not frames:
        return []
    keys = ("a_high", "a_low", "b_high", "b_low", "diff_mark", "diff_space", "common")
    mean, spread = measure.Levels(), {}
    for key in keys:
        values = [getattr(lv, key) for lv, _ in frames if getattr(lv, key) is not None]
        if values:
            setattr(mean, key, float(np.mean(values)))
            spread[key] = (min(values), max(values))
    idle = measure.IdleLevels()
    diffs = [i.diff for _, i in frames if i.diff is not None]
    if diffs:
        idle.diff = float(np.mean(diffs))
    return cards(mean, idle, spread)


def of_capture(result):
    """The cards for a capture (an analysis.Analysis): the levels over its packets."""
    spread = {}
    for key in ("a_high", "a_low", "b_high", "b_low"):
        values = [getattr(m.levels, key) for m in result.measured.packets if m.role != "fragment"
                  and getattr(m.levels, key) is not None]
        if values:
            spread[key] = (min(values), max(values))
    return cards(result.measured.overall, result.measured.idle, spread)
