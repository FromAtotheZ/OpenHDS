"""The simulated scope the app runs against: scopelink's SimScope with a DMX / RDM bus on its inputs.

BenchSim gives the simulator its records through scopelink's own way in (`load_records`) and
chooses among them through the two methods meant for that (`plan`, `live_record`). Everything
else - the command parser, the firmware quirks, the timing, how a record is redrawn for the
settings - is the unchanged simulator.

What it plays: a list of records, each (A wire, B wire) as 8000 codes at 1 MSa/s, taken with
1 V/div, the zero line of A at +22 counts and of B at -58 counts. Every single shot stops on the
next record of `plan`; the live screen shows a record that changes a few times a second.

  demo_records()   eight records of real RDM traffic (scopeapp/simdata, copies of
                   experiments/low_rate/device/bus_rdm_1M_*.bin) and made-up ones with one fault
                   each. The real records hold the A wire only: the B wire is its mirror image,
                   made up.

  long_records()   what the longer windows need, played only at 1 ms/div and slower (16 ms, 32 ms):
                   two made-up records of 32 ms (a 512-slot DMX frame; a 150-slot universe with RDM
                   between its frames), which the simulator thins to the rate asked for, and two
                   real records of the scope's generator playing a 180-slot DMX frame, sampled by
                   the scope at 500 kSa/s and at 250 kSa/s (copies of gen_dmx_inverted_500k_0 and
                   _250k_0). The generator output is one wire that rests low: it is put on the B
                   wire, and the A wire is its mirror image, made up.
                   At those timebases the plan goes round these and the eight real bus records; a
                   bus record then fills the middle of the window, thinned 2:1 or 4:1 as the
                   experiment thinned it, with a flat line on either side.

Channel settings act on what is served: V/div, position, coupling, timebase, horizontal position
and depth resample the record, so the app's controls can be tried.

Circuits for the Bode page (`sim.circuit = ...`, scopelink.sim: CH1 then plays the generator's
output and CH2 the circuit's), each a callable(frequency in Hz) -> complex gain with known figures:

  rc_lowpass(r, c)       1 / (1 + j f / fc), the -3 dB corner fc = 1 / (2 pi R C), -45 deg there
  rc_highpass(r, c)      (j f / fc) / (1 + j f / fc)
  twin_t(f0)             the passive twin-T notch (Q = 1/4): zero at f0, -3 dB at f0 (sqrt 5 -+ 2)
  loop_gain(k, poles)    k / ((1 + j f / p1) (1 + j f / p2) ...): a loop gain with margins to find
"""
import math
import os
import time

import numpy as np

from scopelink import Record, SimScope

from . import simscreen, synth

CURRENT_BUILD = 29362076           # the patch build the simulated scope of `--sim` reports: the latest release
#                                    (build-29362076, 2026-12-06): what the scope says it has (`:DECode? C`, menu rows
#                                    `:DECode? R`, from 29350435 on), the flash read named there (`:MEMory? F`, from
#                                    29359584 on), the mode Modbus (from 29355032 on), sensors (from 29202363 on), own
#                                    colour themes (`:DECode? T`, from 29184522 on), the packet log (`:DECode? L`, from
#                                    28915367 on), the multimeter in one line (`:DECode? M`, from 28899978 on).
#                                    BenchSim itself keeps the simulator's older default, so a test names the build it
#                                    means
RECORD_RATE = 1_000_000
RECORD_SCALE = 1.0                 # volts per division the records were made with
A_ZERO, B_ZERO = 22, -58           # their zero lines, counts
FILE_ZERO = -50                    # zero line of the real capture files (CH1 at -2.0 div)
SIMDATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "simdata")
REAL_NAMES = tuple(f"bus_rdm_1M_{k}" for k in range(1, 9))

CONTROLLER = "7FF2:00000045"
FIXTURE = "7FF1:00000101"
# driven levels as codes above the A zero line (25 per volt): the controller as on the real bus, the
# made-up fixture a little weaker
_CTL = dict(high=76 + A_ZERO, low=8 + A_ZERO)
_FIX = dict(high=68 + A_ZERO, low=16 + A_ZERO)
_IDLE = 40 + A_ZERO


IDLE_BIAS = 8                      # codes: the made-up B wire rests this far under A on the idle bus (0.32 V)
DRIVER_MARGIN = 60                 # samples around a packet in which its driver is taken to be on


def pair_from_file(codes):
    """(A, B) in the simulator's set-up from the codes of a real capture file (the A wire).

    The B wire is made up, since the real captures hold one wire. While a driver is on (every
    decoded packet with DRIVER_MARGIN samples around it) B is the mirror image of A about the
    middle of that packet's own swing, so each sender's mark and space lie equally far from zero
    in A - B, as they would for a balanced driver. Everywhere else B follows A at IDLE_BIAS codes
    below it: the idle bus rests at +0.32 V, and whatever disturbs it there is common mode. A real
    B wire would be less tidy than this."""
    from . import decoding, measure
    from .capture import Capture
    a = np.asarray(codes, dtype=np.int8)
    wide = a.astype(np.int16)
    b = wide - IDLE_BIAS
    capture = Capture.from_codes(a, offset=FILE_ZERO)
    decoded = decoding.decode_capture(capture, "A")
    for p in decoded.packets:
        lo, hi = max(0, p.start - DRIVER_MARGIN), min(len(a), p.end + 1 + DRIVER_MARGIN)
        high, low = measure.two_levels(wide[max(p.start, 0):p.end + 1].astype(float))
        if high is None:
            continue
        b[lo:hi] = 2 * int(round((high + low) / 2)) - wide[lo:hi]
    b = np.clip(b, -128, 127).astype(np.int8)
    return synth.shift(a, A_ZERO - FILE_ZERO), synth.shift(b, B_ZERO - FILE_ZERO)


def pair_from_bursts(bursts, seed=1, n=8000):
    """(A, B) of a made-up record."""
    a = synth.record(bursts, n=n, idle=_IDLE, seed=seed)
    return a, synth.shift(synth.other_wire(a, _IDLE), B_ZERO - A_ZERO)


def pair_from_generator(codes):
    """(A, B) in the simulator's set-up from a capture of the scope's generator output: one wire
    that rests low, so it is the B wire here (the real samples, moved to B's place on the screen);
    the A wire is its mirror image, made up."""
    wide = np.asarray(codes, dtype=np.int8).astype(np.int16)
    low, high = int(np.percentile(wide, 2)), int(np.percentile(wide, 98))
    b = wide - low + 8 + B_ZERO                     # its low level 0.32 V above B's zero line
    a = (high + low) - wide - low + 8 + A_ZERO      # the mirror image, as far above A's zero line
    return np.clip(a, -128, 127).astype(np.int8), np.clip(b, -128, 127).astype(np.int8)


def real_records():
    """The eight real captures as (name, A, B); empty when the files are not there."""
    out = []
    for name in REAL_NAMES:
        path = os.path.join(SIMDATA, name + ".bin")
        if os.path.isfile(path):
            out.append((name, *pair_from_file(np.fromfile(path, dtype=np.int8))))
    return out


def _get(pid, tn, pd=b""):
    return synth.rdm_packet(FIXTURE, CONTROLLER, tn, 1, 0x20, pid, pd)


def _reply(pid, tn, pd=b"", response=0):
    return synth.rdm_packet(CONTROLLER, FIXTURE, tn, response, 0x21, pid, pd)


_DEVICE_INFO = bytes.fromhex("01000102010500000001000C00010001000100")           # 19 bytes
_DMX = synth.dmx_packet([(7 * k) & 0xFF for k in range(1, 201)])


def _transaction(pid=0x0060, tn=0x4A, pd=b"", reply_pd=_DEVICE_INFO, response=0, delay_us=412.0, dmx_at=5100.0,
                 request_at=400.0, reply_kw=None, dmx_kw=None, with_reply=True, reply_data=None):
    request = _get(pid, tn, pd)
    bursts = [synth.Burst(request_at, request, **_CTL)]
    end = request_at + 180 + 20 + 44 * len(request)
    if with_reply:
        data = reply_data if reply_data is not None else _reply(pid, tn, reply_pd, response)
        bursts.append(synth.Burst(end + delay_us, data, break_us=204.0, mab_us=16.0, **{**_FIX, **(reply_kw or {})}))
    if dmx_at is not None:
        bursts.append(synth.Burst(dmx_at, _DMX, **{**_CTL, **(dmx_kw or {})}))
    return bursts


def fault_records():
    """Made-up records, one fault each: (name, A, B)."""
    bad = bytearray(_reply(0x0060, 0x4B, _DEVICE_INFO))
    bad[0], bad[1] = 0x4C, 0x81                                    # the fixture's first two bytes arrive wrong
    made = [
        ("sim ok transaction", _transaction()),
        ("sim NACK", _transaction(pid=0x0201, tn=0x51, pd=b"\x09", reply_pd=b"\x00\x06", response=2)),
        ("sim bad reply", _transaction(tn=0x4B, reply_data=bytes(bad), delay_us=396.0,
                                       reply_kw=dict(weak={0: (_IDLE + 14, _FIX["low"]), 1: (_IDLE + 14, _FIX["low"])}))),
        ("sim short break", _transaction(with_reply=False, pid=0x0001, dmx_at=2600.0, dmx_kw=dict(break_us=84.0))),
        ("sim framing error", [synth.Burst(400.0, _DMX, stop_low=(37,), **_CTL)]),
        ("sim late reply", _transaction(tn=0x4C, delay_us=2310.0, dmx_at=6600.0)),
        ("sim no reply", _transaction(pid=0x0201, tn=0x4D, pd=b"\x00", with_reply=False, dmx_at=4200.0)),
    ]
    return [(name, *pair_from_bursts(bursts, seed=k + 1)) for k, (name, bursts) in enumerate(made)]


LONG_SAMPLES = 32_000              # a made-up long record: 32 ms at RECORD_RATE
SLOW_TIMEBASE = 18                 # index of 1 ms/div in the simulator's table: from there on the long records play
UNIVERSE = [(7 * k) & 0xFF for k in range(1, 151)]
FULL_UNIVERSE = [(3 * k) & 0xFF for k in range(1, 513)]
_LABEL = b"FRONT WASH 3"


def _pair(at_us, pid, tn, reply_pd, delay_us=412.0):
    """A GET and its reply as bursts, the request's break at at_us."""
    request = _get(pid, tn)
    end = at_us + 180 + 20 + 44 * len(request)
    return [synth.Burst(at_us, request, **_CTL),
            synth.Burst(end + delay_us, _reply(pid, tn, reply_pd), break_us=204.0, mab_us=16.0, **_FIX)]


def long_records():
    """(name, A, B, sample rate) of the records for the 16 ms and 32 ms windows (module text)."""
    frame = synth.dmx_packet(UNIVERSE)
    made = [
        # a whole 512-slot frame (22.8 ms), then a transaction: fits 32 ms only
        ("sim long 512 slots", [synth.Burst(2000.0, synth.dmx_packet(FULL_UNIVERSE), **_CTL)]
         + _pair(25600.0, 0x0060, 0x52, _DEVICE_INFO)),
        # a 150-slot universe three times, RDM in between: the middle 16 ms hold one whole frame and
        # both transactions, the middle 8 ms that frame alone
        ("sim long universe", [synth.Burst(500.0, frame, **_CTL)] + _pair(8300.0, 0x0082, 0x60, _LABEL, 456.0)
         + [synth.Burst(12600.0, frame, **_CTL)] + _pair(20000.0, 0x00F0, 0x61, b"\x00\x01")
         + [synth.Burst(24000.0, frame, **_CTL)]),
    ]
    out = [(name, *pair_from_bursts(bursts, seed=20 + k, n=LONG_SAMPLES), RECORD_RATE)
           for k, (name, bursts) in enumerate(made)]
    for rate, tag in ((500_000, "500k"), (250_000, "250k")):
        path = os.path.join(SIMDATA, f"gen_dmx_inverted_{tag}_0.bin")
        if os.path.isfile(path):
            out.append((f"gen_dmx_inverted_{tag}_0", *pair_from_generator(np.fromfile(path, dtype=np.int8)), rate))
    return out


_demo = None
_long = None


def demo_long_records():
    """long_records(), worked out once; the arrays are shared, so treat them as read-only."""
    global _long
    if _long is None:
        _long = long_records()
    return list(_long)


def demo_records():
    """What `--sim` plays: the made-up healthy transaction, the real captures, then the faults.
    Worked out once; the arrays are shared, so treat them as read-only."""
    global _demo
    if _demo is None:
        made = fault_records()
        _demo = made[:1] + real_records() + made[1:]
    return list(_demo)


def rc_lowpass(r, c):
    """An RC low-pass: R in ohms, C in farads."""
    fc = 1 / (2 * math.pi * r * c)
    return lambda f: 1 / (1 + 1j * f / fc)


def rc_highpass(r, c):
    fc = 1 / (2 * math.pi * r * c)
    return lambda f: (1j * f / fc) / (1 + 1j * f / fc)


def twin_t(f0):
    """The passive twin-T notch with its centre at f0 (R, C and R/2, 2C): (w0² - w²) / (w0² - w² + 4j w0 w)."""
    return lambda f: (f0 * f0 - f * f) / (f0 * f0 - f * f + 4j * f0 * f)


def loop_gain(k, poles):
    def h(f):
        out = complex(k)
        for p in poles:
            out /= 1 + 1j * f / p
        return out
    return h


def _ripple(t, size):
    """A little movement that repeats only after a long while."""
    return size * (0.6 * math.sin(t * 2.1) + 0.3 * math.sin(t * 7.3 + 1.0) + 0.1 * math.sin(t * 23.9 + 2.0))


def meter_input(function, t):
    """What the simulated multimeter has on its leads, by function (1 ACV .. 8 continuity) and time:
    made-up bench values that move, so that the numbers, the trend and the log have something to
    show, with now and then a stretch of overload or open leads."""
    if function == 2:                               # DC volts: a 12 V battery that sags under a load switching on and off
        return 12.42 - 0.18 * (1 - math.exp(-(t % 90) / 25)) - (0.11 if t % 30 > 18 else 0.0) + _ripple(t, 0.006)
    if function == 1:                               # AC volts: the mains
        return 230.4 + _ripple(t, 0.8)
    if function == 7:                               # DC amperes: that load; every two minutes a few seconds over 11 A
        if 70 <= t % 120 < 74:
            return 12.6
        return 0.412 + (0.865 if t % 30 > 18 else 0.0) + _ripple(t, 0.004)
    if function == 6:
        return 0.455 + _ripple(t, 0.003)
    if function == 5:                               # ohms: a DMX line with its terminator; the leads come off now and then
        return math.inf if 25 <= t % 40 < 31 else 119.6 + _ripple(t, 0.05)
    if function == 8:                               # continuity: touching and letting go
        return 0.4 + _ripple(t, 0.05) if t % 8 < 5 else math.inf
    if function == 3:
        return 0.612 + _ripple(t, 0.0004)
    return 4.7e-8 + _ripple(t, 2e-11)               # a 47 nF capacitor


class BenchSim(SimScope):
    """A simulated HDS2202S probing a DMX / RDM bus: A on CH1, B on CH2.

    records       list of (name, A codes, B codes); None: the demo set, with the long records
                  (`long`: name, A, B, sample rate) behind it for 1 ms/div and slower
    fault_every   in the default plan, every this many single shots stops on one of the fault
                  records (those named `sim ...` other than the first); the rest go round the others
    fixed_record  index of the record to serve always (tests, screenshots), or None
    triggers      False: an armed single shot never fires (a bus with nothing on it)
    """

    def __init__(self, records=None, fault_every=25, **kw):
        kw.setdefault("realistic", True)
        super().__init__(**kw)
        self.records = list(demo_records() if records is None else records)
        self.long = demo_long_records() if records is None else []
        self.fault_every = fault_every
        self.fixed_record = None
        names = [r[0] for r in self.records]
        self._faults = [k for k, n in enumerate(names) if n.startswith("sim ") and n != "sim ok transaction"]
        self._healthy = [k for k in range(len(names)) if k not in self._faults] or list(range(len(names)))
        self._real = [k for k, n in enumerate(names) if n in REAL_NAMES]
        self.load_records([Record(a, b, RECORD_RATE, (RECORD_SCALE, RECORD_SCALE), (A_ZERO, B_ZERO), name)
                           for name, a, b in self.records] +
                          [Record(a, b, rate, (RECORD_SCALE, RECORD_SCALE), (A_ZERO, B_ZERO), name)
                           for name, a, b, rate in self.long])
        self.screen = simscreen.render      # what :SNAP? shows (colour bars where it cannot be drawn)
        self.dmm_input = meter_input        # something that moves on the multimeter's input
        self._bus_setup()

    def _bus_setup(self):
        """The settings a user would have made for this bus (the state the simulator starts in)."""
        s = self.s
        s.update(tb=17, depth="8K", trig_src="CH1", trig_edge="FALL", sweep="AUTo")
        s["levels"][("CH1", "DC")] = 0.8
        s["ch"][0].update(idx=7, probe="10X", offset=A_ZERO)
        s["ch"][1].update(idx=7, probe="10X", offset=B_ZERO)
        # the generator as somebody has used it before: 1 V of sine around 0 V (scopelink's plain simulator
        # starts as the untouched real scope answered, with an amplitude of 0 V and a duty cycle of 500 %)
        s["gen"].update(amp=1.0, high=0.5, low=-0.5, symm=50.0, duty=50.0, width=5e-4)

    # ---- which record ----

    def plan(self, shot):
        """Index of the record that single shot number `shot` (1, 2, ...) stops on."""
        if self.fixed_record is not None:
            return self.fixed_record % len(self.loaded)
        slow = self.slow_plan()
        if slow:
            return slow[(shot - 1) % len(slow)]
        if self._faults and self.fault_every and shot % self.fault_every == 0:
            return self._faults[(shot // self.fault_every - 1) % len(self._faults)]
        return self._healthy[(shot - 1) % len(self._healthy)]

    def slow_plan(self):
        """The records that go round at 1 ms/div and slower: the made-up long ones, the generator
        record taken at the rate the scope is set to, then the real bus records. Empty at faster
        timebases, and for a simulator that was given its own records."""
        if not self.long or self.s["tb"] < SLOW_TIMEBASE:
            return []
        first = len(self.records)
        rate = self._rate()
        return [first + k for k, r in enumerate(self.long) if r[3] in (RECORD_RATE, rate)] + self._real

    def index_of(self, name):
        """Index of the record with this name among all that are loaded (for `fixed_record`)."""
        return [r.name for r in self.loaded].index(name)

    def live_record(self):
        """Index of the record on the live screen: the fixed one, or the healthy ones in turn."""
        if self.fixed_record is not None:
            return self.fixed_record % len(self.loaded)
        return self._healthy[int(time.perf_counter() / self.live_period) % len(self._healthy)]
