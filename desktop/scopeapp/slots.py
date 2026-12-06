"""DMX slots of a capture: every frame with a break as a table of slot, value and flag, and one
honest sentence about which slots were inside the window.

A frame is a DMX packet (a break, start code 0): its bytes after the start code are slots 1, 2, ...
Only a frame whose break is in the record has slot numbers. What the record holds before its first
break is the end of a frame that began earlier; its bytes are counted (`before`) and nothing more
is claimed about them.

    view = slots.view(decoded, measured)
    view.frames         every frame of the capture, in order
    view.chosen         the one a slot table shows: the first whole frame, else the one with most slots
    view.lines          what to say about it, most important first

A slot the 2 or 1 sample-per-bit decoder marked is `flagged`: its value is shown and is not to be
trusted. With the measurements at hand the lines also give the frame's refresh rate (when the next
DMX frame's break is in the record) and say so when it has more slots than the 512 of DMX512. No Qt.
"""
from dataclasses import dataclass, field
from typing import Optional

from scopedecode import ByteFlag, PacketKind

from . import limits, units, window

FLAG_WORDS = {ByteFlag.OK: "", ByteFlag.UNCERTAIN: "uncertain", ByteFlag.FRAMING_ERROR: "stop bit low"}


@dataclass(frozen=True)
class SlotRow:
    slot: int                   # 1, 2, ...
    value: int
    flagged: bool
    flag: str                   # "", "uncertain" or "stop bit low"
    start: int                  # samples: where the slot lies in the record
    end: int


@dataclass
class Frame:
    packet: int                 # index of the packet in its capture
    start_code: int
    rows: list                  # SlotRow, slot 1 first
    whole: bool                 # the frame ends inside the window
    start: int                  # samples: the break
    end: int
    seconds: float = 0.0        # length of the record it is in

    @property
    def slots(self):
        return len(self.rows)

    @property
    def flagged(self):
        return sum(1 for r in self.rows if r.flagged)

    @property
    def values(self):
        return bytes(r.value for r in self.rows)

    @property
    def window_text(self):
        length = units.seconds(self.seconds)
        if not self.rows:
            return f"Only the start code of this frame is inside this {length} window."
        if self.whole:
            return f"Slots 1–{self.slots} of {self.slots}: the whole frame is inside this {length} window."
        return f"Slots 1–{self.slots} are inside this {length} window; the frame runs on past its end."


@dataclass
class SlotView:
    frames: list = field(default_factory=list)
    chosen: Optional[Frame] = None
    before: int = 0             # bytes ahead of the first break of the record: slots of a frame that began earlier
    lines: list = field(default_factory=list)


def _listed(numbers, limit=8):
    """`10 and 31`, `3, 10 and 31`, `3, 10, 31, ... and 5 more`."""
    words = [str(n) for n in numbers[:limit]]
    if len(numbers) > limit:
        return ", ".join(words) + f", ... and {len(numbers) - limit} more"
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def frame_of(p, seconds=0.0):
    """The Frame of a decoded DMX packet (decoding.DecodedPacket)."""
    rows = [SlotRow(k, b.value, b.flag is not ByteFlag.OK, FLAG_WORDS[b.flag], b.start, b.end)
            for k, b in enumerate(p.bytes) if k]
    return Frame(p.index, p.packet.data[0], rows, p.packet.complete, p.start, p.end, seconds)


def view(decoded, measured=None):
    """The SlotView of a decoded capture (decoding.Decoded; `measured`, its measure.CaptureMeasure, adds
    the refresh rate and may be left out)."""
    out = SlotView()
    seconds = len(decoded.codes) / decoded.sample_rate if decoded.codes is not None and decoded.sample_rate else 0.0
    seconds = _nominal(seconds)
    first_break = None
    for p in decoded.packets:
        if p.packet.kind is PacketKind.NO_BREAK:
            if first_break is None:
                out.before += len(p.packet.data)
            continue
        if first_break is None:
            first_break = p.index
        if p.packet.kind is PacketKind.DMX:
            out.frames.append(frame_of(p, seconds))
    before = (f"{out.before} byte{'' if out.before == 1 else 's'} came before the first break: the window opens "
              "inside a frame, their slot numbers are not known.")
    if not out.frames:
        out.lines = ["No DMX frame with a break in this capture."]
        if out.before and first_break is None:
            out.lines.append(f"{out.before} byte{'' if out.before == 1 else 's'} with no break in front: if this is DMX, the "
                             "window lies inside a frame and their slot numbers are not known.")
        elif out.before:
            out.lines.append(before)
        return out
    whole = [f for f in out.frames if f.whole]
    out.chosen = whole[0] if whole else max(out.frames, key=lambda f: f.slots)
    out.lines = [out.chosen.window_text]
    if len(out.frames) > 1:
        text = f"{len(out.frames)} frames in this window, {len(whole)} of them whole"
        if len(whole) > 1:
            longest = max(f.slots for f in whole)
            differ = sum(1 for k in range(longest) if len({f.values[k:k + 1] for f in whole}) > 1)
            text += f", all {len(whole)} with the same values" if not differ else \
                f"; {differ} slot{'' if differ == 1 else 's'} differ between them"
        out.lines.append(text + ".")
    if out.before:
        out.lines.append(before)
    chosen = measured.packets[out.chosen.packet - 1] if measured is not None else None
    if chosen is not None and chosen.refresh_hz is not None:
        out.lines.append(f"Refresh rate {units.hertz(chosen.refresh_hz)}: {units.micros(1e6 / chosen.refresh_hz)} from this "
                         "frame's break to the next frame's.")
    if out.chosen.slots > limits.DMX_SLOTS:
        out.lines.append(f"This frame has {out.chosen.slots} slots: DMX512 allows {limits.DMX_SLOTS}.")
    spb = decoded.samples_per_bit
    if 0 < spb < 4:
        marked = [r.slot for r in out.chosen.rows if r.flagged]
        rate = window.per_bit(spb)
        if marked:
            one = len(marked) == 1
            out.lines.append(f"Read at {rate}: slot{'' if one else 's'} {_listed(marked)} {'is' if one else 'are'} flagged, "
                             f"{'its value is' if one else 'their values are'} not to be trusted.")
        else:
            out.lines.append(f"Read at {rate}: no slot of this frame is flagged.")
    return out


def _nominal(seconds):
    """The record length as the window is named: the decode leaves the last 32 samples out, so
    7968 samples at 1 MSa/s are the 8 ms window."""
    for w in window.WINDOWS:
        if 0 <= w.seconds - seconds <= 0.01 * w.seconds:
            return w.seconds
    return seconds
