"""The limits packets are checked against.

E1.11 (DMX512-A) and E1.20 (RDM) are not freely available; these are the figures of
analysis/desktop_app_features.md section 3 (from the Open Lighting and Swisson summaries), which
are also the limits of the scope's own decoder. A controller is held to the transmit figures.

    controller   break 92 µs or more, mark after break 12 µs or more, bit rate 250 000 ± 2 %
    DMX frame    BREAK-to-BREAK 1196 µs or more (E1.11; the shortest packet a receiver must take: a
                 break of 88, a mark of 8 and 25 slots), so 836 Hz or less; at most 512 slots
    responder    reply starts 176 µs to 2.0 ms after the request ends, break 88 to 352 µs,
                 mark after break 88 µs or less
    levels       A − B at least 1.5 V when driven (RS-485 driver into 54 ohm), at least 0.2 V on
                 the idle bus (the receiver threshold), common mode −7 to +12 V (the last from a
                 TI excerpt only)

A timing value is measured in whole samples, so it counts as outside a limit only when it is
outside by more than one sample period (the `tolerance` of `judge`).
"""
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Limit:
    lo: Optional[float]
    hi: Optional[float]
    text: str                   # as the statistics table shows it
    need: str = ""              # as a reading shows it (`needs 1.5 V or more`)

    def judge(self, value, tolerance=0.0):
        """"ok", "low" or "high"; None for no value."""
        if value is None:
            return None
        if self.lo is not None and value < self.lo - tolerance:
            return "low"
        if self.hi is not None and value > self.hi + tolerance:
            return "high"
        return "ok"

    def margin(self, value):
        """How far inside the nearest limit the value lies (negative: outside); None without limits."""
        gaps = [value - self.lo] if self.lo is not None else []
        if self.hi is not None:
            gaps.append(self.hi - value)
        return min(gaps) if gaps else None


CONTROLLER_BREAK = Limit(92.0, None, "92 µs or more")
CONTROLLER_MAB = Limit(12.0, None, "12 µs or more")
BIT_RATE = Limit(245_000.0, 255_000.0, "250 000 ± 2 %")
RESPONSE_DELAY = Limit(176.0, 2000.0, "176 µs – 2.0 ms")
BREAK_TO_BREAK = Limit(1196.0, None, "1196 µs or more")
REFRESH = Limit(None, 1e6 / 1196.0, "836 Hz or less")
DMX_SLOTS = 512                 # slots after the start code a DMX512 packet may have
RESPONDER_BREAK = Limit(88.0, 352.0, "88 to 352 µs")
RESPONDER_MAB = Limit(None, 88.0, "88 µs or less")
NO_REPLY_WINDOW_US = 2000.0     # a request with this much record after it and no reply has none

DIFF_MARK = Limit(1.5, None, "1.5 V or more", "needs 1.5 V or more")
DIFF_SPACE = Limit(None, -1.5, "−1.5 V or less", "needs −1.5 V or less")
DIFF_IDLE = Limit(0.2, None, "0.2 V or more", "needs 0.2 V or more")
COMMON_MODE = Limit(-7.0, 12.0, "−7 to +12 V", "allowed −7 to +12 V")
