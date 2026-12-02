"""One capture: the record of both channels and the settings it was taken with.

A capture is plain data (numpy int8 codes, a few numbers); no Qt, no link. The capture loop makes
them from a header and a :MEMory? reply, the session file stores them, and tests make them from
files with `Capture.from_codes`.

Two facts of the installed firmware are kept here, so nothing else has to know them:
  - a record read with both channels (:MEMory BOTH, "pair") is the true record, but its last 32
    samples do not continue the signal; a record read one channel at a time ("single") starts 312
    samples late and its last 312 samples are not part of the record (NOTES, 2026-12-01).
    `valid` is the number of samples that count.
  - the trigger sits 64 samples before the middle at 8K / 1 MSa/s and 48 before at 4K / 500 kSa/s
    (measured); at other settings it is taken to be the middle (not measured).
"""
import datetime
from dataclasses import dataclass, field
from typing import Optional, Tuple

import numpy as np

COUNTS_PER_DIV = 25
PAIR_TAIL = 32                 # scopedecode.TAIL_SAMPLES
SINGLE_TAIL = 312
TRIGGER_BEFORE_MIDDLE = {(8000, 1_000_000): 64, (4000, 500_000): 48}


@dataclass(frozen=True)
class ChannelSetup:
    on: bool = True
    scale: float = 1.0          # volts per division at the probe tip
    offset: int = 0             # zero line, counts from the screen centre
    coupling: str = "DC"
    probe: str = "10X"

    def volts(self, codes):
        return (np.asarray(codes).astype(np.float64) - self.offset) * (self.scale / COUNTS_PER_DIV)

    @property
    def volts_per_code(self):
        return self.scale / COUNTS_PER_DIV


@dataclass
class Capture:
    number: int                             # 1, 2, ... in the order they were taken in a session
    time: datetime.datetime
    sample_rate: float
    timebase: float                         # the scope's seconds per division when it was taken
    channels: Tuple[ChannelSetup, ChannelSetup]
    ch1: Optional[np.ndarray]               # int8 codes; None when the channel was not read
    ch2: Optional[np.ndarray]
    read: str = "pair"                      # "pair" or "single" (see the module text)
    hoffset: int = 0                        # horizontal position, counts (25 per division)
    trigger_channel: str = "CH1"
    trigger_level: Optional[float] = None   # volts
    trigger_edge: str = "RISe"
    pinned: bool = False
    label: str = ""
    extra: dict = field(default_factory=dict)       # free notes (the simulator's record name, ...)

    @classmethod
    def from_codes(cls, ch1, ch2=None, sample_rate=1_000_000, number=1, time=None, scale=1.0, offset=-50,
                   scale2=None, offset2=None, timebase=None, **kw):
        """A capture from arrays of codes (tests, files): CH1 and optionally CH2."""
        ch1 = None if ch1 is None else np.asarray(ch1, dtype=np.int8)
        ch2 = None if ch2 is None else np.asarray(ch2, dtype=np.int8)
        depth = len(ch1 if ch1 is not None else ch2)
        channels = (ChannelSetup(ch1 is not None, scale, offset),
                    ChannelSetup(ch2 is not None, scale if scale2 is None else scale2,
                                 offset if offset2 is None else offset2))
        return cls(number, time or datetime.datetime.now(), float(sample_rate),
                   timebase if timebase is not None else depth / 16 / sample_rate, channels, ch1, ch2, **kw)

    @classmethod
    def from_head(cls, number, time, head, ch1, ch2, read="pair"):
        """A capture from the header that was read with it (scopelink.parsers.Head)."""
        channels = tuple(ChannelSetup(c.display, c.scale, c.offset, c.coupling, c.probe) for c in head.channels)
        t = head.trigger
        return cls(number, time, float(head.sample_rate), float(head.timebase), channels,
                   None if ch1 is None else np.asarray(ch1, dtype=np.int8),
                   None if ch2 is None else np.asarray(ch2, dtype=np.int8), read=read, hoffset=head.hoffset,
                   trigger_channel=t.channel, trigger_level=t.level, trigger_edge=t.edge)

    # ---- sizes and times ----

    @property
    def depth(self):
        for codes in (self.ch1, self.ch2):
            if codes is not None:
                return len(codes)
        return 0

    @property
    def valid(self):
        """Samples that are part of the record (the tail the firmware leaves is not)."""
        return max(0, self.depth - (PAIR_TAIL if self.read == "pair" else SINGLE_TAIL))

    @property
    def duration(self):
        """Seconds of signal in the record."""
        return self.valid / self.sample_rate if self.sample_rate else 0.0

    @property
    def nbytes(self):
        return sum(len(c) for c in (self.ch1, self.ch2) if c is not None)

    @property
    def trigger_index(self):
        """Sample index of the trigger (see the module text for how sure this is)."""
        before = TRIGGER_BEFORE_MIDDLE.get((self.depth, int(round(self.sample_rate))), 0)
        shift = self.hoffset * self.timebase / COUNTS_PER_DIV * self.sample_rate
        return int(round(self.depth / 2 - before - shift))

    def codes(self, channel):
        return self.ch1 if channel == 1 else self.ch2

    def volts(self, channel):
        """The valid samples of a channel in volts, or None."""
        codes = self.codes(channel)
        return None if codes is None else self.channels[channel - 1].volts(codes[:self.valid])

    @property
    def has_a(self):
        return self.ch1 is not None and self.channels[0].on

    @property
    def has_b(self):
        return self.ch2 is not None and self.channels[1].on

    def has_signal(self, channel, least=12):
        """Does the channel show more than noise (a spread of at least `least` codes)?"""
        codes = self.codes(channel)
        if codes is None or not self.channels[channel - 1].on:
            return False
        part = codes[:self.valid]
        return len(part) > 0 and int(part.max()) - int(part.min()) >= least
