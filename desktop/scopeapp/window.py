"""The window length: how much time one capture holds, and what that costs.

The scope records 8000 samples whatever the timebase, so a longer window means fewer samples per
bit of DMX / RDM (250 000 bit/s), and the decoder that goes with them:

    8 ms     500 µs/div   1 MSa/s     4 samples per bit   the full-rate decoder ("reference")
    16 ms    1 ms/div     500 kSa/s   2 samples per bit   "amp2"
    32 ms    2 ms/div     250 kSa/s   1 sample per bit    "mid1"

Each choice carries one honest line about its cost (`note`) and the same at more length
(`detail`). The figures in them are the measured ones of analysis/low_rate_decode.md (the tables "Short answer" and "Real bus captures, samples
dropped"; live bus with interference, decoders frozen before those captures were opened) and, for
the 177 slots of the 8 ms window, of analysis/desktop_app_features.md section 0. `SOURCES` says
which line rests on what.

Choosing a window is a user's action. `requests(window, state)` gives the settings to ask the scope
for - the timebase, and 8 k of memory where the scope is at 4 k - and nothing here sends them: the
Bench hands them to ScopeState.request, the one way a setting is written, so each is shown with
its read-back. What the scope is set to right now is read from its header: `current(head)`.

No Qt.
"""
from dataclasses import dataclass

import scopedecode

from . import units

DEPTH = 8000                    # samples of a record the windows are worked out for (memory 8 k)
DEPTH_WORD = "8K"
TIMEBASE, MEMORY = ":HORizontal:SCALe", ":ACQuire:DEPMem"


@dataclass(frozen=True)
class Window:
    key: str                    # "8ms", "16ms", "32ms"
    seconds: float              # the length of a record
    timebase: float             # the scope's seconds per division
    timebase_text: str          # as the command table spells it
    title: str                  # the choice as the user reads it
    note: str                   # what it costs, in one line
    detail: str                 # the same at more length (the tooltip, the report)

    @property
    def sample_rate(self):
        return DEPTH / self.seconds

    @property
    def samples_per_bit(self):
        return int(round(self.sample_rate / scopedecode.BIT_RATE))

    @property
    def decoder(self):
        """scopedecode's name for the decoder this window's records get."""
        return scopedecode.decoder_for(self.sample_rate)[0]

    @property
    def short(self):
        return f"{units.seconds(self.seconds)} · {per_bit(self.samples_per_bit)}"


def per_bit(n):
    return f"{n} sample{'' if n == 1 else 's'} per bit"


WINDOWS = (
    Window("8ms", 0.008, 500e-6, "500us", "8 ms, full detail",
           "Every byte and limit is checked. Holds about 177 DMX slots: a longer frame is cut off.",
           "4 samples per bit: every byte is checked and every limit judged. It costs length: about 177 DMX slots "
           "after a break, so a longer frame is cut off (a full 512-slot frame lasts 22.7 ms)."),
    Window("16ms", 0.016, 1e-3, "1.0ms", "16 ms, 2 samples per bit",
           "Live bus: 98.5 % of bytes right, 1.4 % flagged, none wrong without a flag.",
           "On the live bus 98.5 % of the bytes read right, 1.4 % were flagged (0.4 % wrong), none wrong without a "
           "flag, 0.08 % missing; 21 of 22 RDM messages. So flagged bytes are uncertain, and checksum and framing "
           "faults are shown but not counted as bus errors."),
    Window("32ms", 0.032, 2e-3, "2.0ms", "32 ms, whole DMX frame, clean signals only",
           "Live bus: 5.4 % of bytes flagged, 0.16 % wrong unflagged, 1 % missing. Not for RDM.",
           "1 sample per bit: a noise spike is a wrong value. Generator frames read 3583 of 3583 slots; on the live "
           "bus 5.4 % of the bytes were flagged, 0.16 % wrong without a flag, 1 % missing, 32 of 44 RDM messages "
           "right. Not for RDM replies; nothing is counted as a bus error and no limit is judged."),
)
BY_KEY = {w.key: w for w in WINDOWS}
SOURCES = {
    "8ms": "desktop_app_features.md section 0: 8K at 1 MSa/s = 8 ms, about 177 DMX slots after a break; "
           "low_rate_decode.md: a 512-slot frame lasts 22.7 ms",
    "16ms": "low_rate_decode.md, 2 samples per bit, amp2, live bus (NEW, frozen decoders): 98.5 / 1.0 / 0.4 / 0 / 0.08 % "
            "right / right but flagged / wrong and flagged / wrong unflagged / missing; 21 of 22 RDM messages",
    "32ms": "low_rate_decode.md, 1 sample per bit, mid1: generator 3583 of 3583 slots; live bus (NEW, frozen decoders) "
            "93.5 / 5.0 / 0.4 / 0.16 / 1.0 %; 'not for RDM replies'",
}


@dataclass(frozen=True)
class Current:
    """What the scope is set to, as its header says."""
    seconds: float              # length of a record
    sample_rate: float
    depth: int
    samples_per_bit: float      # 4.0, 2.0, 1.0, or whatever the settings give (5.0, 2.5, ...)
    window: object              # the Window these settings are, or None for any other setting
    decoder: str                # scopedecode's decoder for that rate, or "" where there is none

    @property
    def text(self):
        """`16 ms · 2 samples per bit`; for a setting no decoder takes, that is said."""
        n = self.samples_per_bit
        whole = abs(n - round(n)) < 1e-6
        rate = per_bit(int(round(n))) if whole else f"{n:.3g} samples per bit"
        return f"{units.seconds(self.seconds)} · {rate}" + ("" if self.decoder else ", no decoder")


def current(head):
    """The Current of a parsed header (scopelink.parsers.Head), or None when nothing is known."""
    if head is None or not head.sample_rate:
        return None
    return describe(head.sample_rate, head.depth, head.timebase)


def describe(sample_rate, depth, timebase=None):
    seconds = depth / sample_rate
    try:
        decoder = scopedecode.decoder_for(sample_rate)[0]
    except scopedecode.UnsupportedRate:
        decoder = ""
    match = next((w for w in WINDOWS if depth == DEPTH and abs(w.sample_rate - sample_rate) < 1e-6 * sample_rate
                  and (timebase is None or abs(w.timebase - timebase) < 1e-6 * w.timebase)), None)
    return Current(seconds, float(sample_rate), int(depth), sample_rate / scopedecode.BIT_RATE, match, decoder)


def requests(window, state):
    """The settings to ask the scope for so that it records this window: [(path, value), ...] in the
    order to send them. `state` is the ScopeState (what the scope last said). The memory depth is
    asked for only where the scope is known not to be at 8 k; the timebase always, so that a click
    is always answered by a read-back."""
    out = []
    if state.value(MEMORY) not in (None, DEPTH_WORD):
        out.append((MEMORY, DEPTH_WORD))
    out.append((TIMEBASE, window.timebase_text))
    return out


def caution(samples_per_bit):
    """What a capture read at a reduced rate must say about itself, or "" at full rate."""
    if samples_per_bit == 2:
        return ("2 samples per bit: flagged bytes are uncertain. Checksum and framing faults are shown but not "
                "counted as bus errors; timing limits are judged on packets without a flag.")
    if samples_per_bit == 1:
        return ("1 sample per bit: values only, for a clean DMX source. Flagged bytes are uncertain, nothing is "
                "counted as a bus error, and no limit is judged.")
    return ""
