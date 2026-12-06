"""The simulated scope with one of the other protocols on its inputs: `--sim uart`, `--sim modbus`,
`--sim lin`, `--sim i2c`, `--sim spi`, `--sim can`, `--sim ws2812`, `--sim nec`.

Every record is computed here from scopeapp.synthproto when it is asked for - logic signals of
3.3 V, 8000 samples, CH1 in the upper half of the screen and CH2 in the lower - and nothing in
them is measured: the addresses, identifiers and bytes are made up. Each protocol has a good
record and one with a fault, which the simulator plays in turn; the scope starts at the time base
the records were made for, with both channels at 1 V/div.

    protocol   sample rate   time base    CH1 / CH2            the records
    uart       1 MSa/s       500 µs/div   A / B of an RS-485 pair   two messages; a framing error
    modbus     100 kSa/s     5 ms/div     A / B of an RS-485 pair   a request, its reply and a broadcast at
                                                                    19200 bit/s 8E1; an exception and a wrong CRC
    lin        1 MSa/s       500 µs/div   the bus / -          a frame; a wrong checksum
    i2c        1 MSa/s       500 µs/div   SCL / SDA            a write and a read; nobody at the address
    spi        1 MSa/s       500 µs/div   clock / MOSI         two frames; a partial byte
    can        1 MSa/s       500 µs/div   CAN RX / -           two frames; a wrong CRC
    ws2812     25 MSa/s      20 µs/div    the data line / -    two frames of two LEDs; (the same)
    nec        50 kSa/s      10 ms/div    the receiver / -     a code and a repeat; a wrong check byte

`decoder_settings(protocol)` is what the Decoder section has to be set to for them; the app does
that at the start when it is run with one of these.
"""
import numpy as np

from scopelink import Record

from . import simbench, synthproto as sp
from .decoding import DecoderSettings

SAMPLES = 8000
A_ZERO, B_ZERO = 10, -100          # the zero lines of CH1 and CH2, counts
HIGH = 82                          # 3.3 V at 1 V/div, counts above the zero line
RATES = {"uart": 1_000_000, "modbus": 100_000, "lin": 1_000_000, "i2c": 1_000_000, "spi": 1_000_000, "can": 1_000_000,
         "ws2812": 25_000_000, "nec": 50_000}
TIMEBASE = {1_000_000: 17, 25_000_000: 13, 100_000: 20, 50_000: 21}    # index of 500 µs, 20 µs, 5 ms and 10 ms per division
PROTOCOLS = tuple(RATES)
PAIRS = ("uart", "modbus")         # on an RS-485 pair: CH2 is the B wire, the mirror image of A
UART_BAUD, MODBUS_BAUD, LIN_BAUD, CAN_BIT_RATE = 115_200, 19_200, 19_200, 125_000


def _fit(levels, rest):
    """The levels in the middle of a record of SAMPLES, the line at `rest` on either side."""
    levels = np.asarray(levels, dtype=np.uint8)[:SAMPLES]
    out = np.full(SAMPLES, rest, dtype=np.uint8)
    at = (SAMPLES - len(levels)) // 2
    out[at:at + len(levels)] = levels
    return out


def _wire(levels, zero, seed, rest=1):
    """A wire as codes: 0 V and 3.3 V around its zero line, with a little noise."""
    volts = _fit(levels, rest).astype(float) * HIGH + zero
    noisy = volts + np.random.default_rng(seed).normal(0.0, 0.6, SAMPLES)
    return np.clip(np.round(noisy), -128, 127).astype(np.int8)


def _levels(protocol):
    """Per record of a protocol: (name, CH1 levels, CH2 levels or None, the level of a resting line)."""
    if protocol == "uart":
        spb = RATES[protocol] / UART_BAUD
        good = sp.uart(b"ID 17 ok\r\n" + b"TEMP 21.5\r\n", spb, gap_before={10: 80})
        bad = sp.uart(b"STATUS ?\r\n", spb, bad_stop=(4,), gap_before={5: 4})
        return [("sim uart two messages", good, 1 - good, 1), ("sim uart framing error", bad, 1 - bad, 1)]
    if protocol == "modbus":
        spb = RATES[protocol] / MODBUS_BAUD
        read = sp.modbus_frame(0x11, 0x03, bytes.fromhex("006B0003"))         # 3 holding registers from 107
        good = sp.modbus([read, sp.modbus_frame(0x11, 0x03, bytes.fromhex("06022B00000064")),
                          sp.modbus_frame(0x00, 0x06, bytes.fromhex("00010003"))], spb, gaps=[8, 20])
        bad = sp.modbus([sp.modbus_frame(0x11, 0x06, bytes.fromhex("01000005")), sp.modbus_frame(0x11, 0x86, bytes([0x02])),
                         sp.modbus_frame(0x11, 0x03, bytes.fromhex("006B0003"), bad_crc=True)], spb, gaps=[8, 20])
        return [("sim modbus read and broadcast", good, 1 - good, 1), ("sim modbus exception and bad crc", bad, 1 - bad, 1)]
    if protocol == "lin":
        spb = RATES[protocol] / LIN_BAUD
        return [("sim lin frame", sp.lin(0x12, [0x01, 0x02, 0x03, 0x04], spb), None, 1),
                ("sim lin bad checksum", sp.lin(0x2A, [0x10, 0x20], spb, bad_checksum=True), None, 1)]
    if protocol == "i2c":
        good = sp.i2c([((0x50 << 1, False), (0x00, False), (0x10, False)),
                       ((0x50 << 1 | 1, False), (0xDE, False), (0xAD, False), (0xBE, False), (0xEF, True))], spb=10)
        bad = sp.i2c([((0x3C << 1, True),)], spb=10)
        return [("sim i2c write and read", good[0], good[1], 1), ("sim i2c no answer", bad[0], bad[1], 1)]
    if protocol == "spi":
        good = sp.spi(((0x9F, 0x00, 0x00, 0x00), (0x03, 0x00, 0x10, 0x00, 0xA5, 0x5A)), half=5, gap=400)
        bad = sp.spi(((0x06,), (0x02, 0x00, 0x10, (0b1011, 4)), (0x05, 0x00)), half=5, gap=400)
        return [("sim spi two frames", good[0], good[1], 0), ("sim spi partial byte", bad[0], bad[1], 0)]
    if protocol == "can":
        spb = RATES[protocol] / CAN_BIT_RATE
        good = sp.can([sp.can_frame(0x123, [0x11, 0x22, 0x33]), sp.can_frame(0x18DAF110, [0x02, 0x10, 0x03], ext=True)],
                      spb, gap=40)
        bad = sp.can([sp.can_frame(0x2A0, [0xDE, 0xAD], bad_crc=True), sp.can_frame(0x123, [0x11, 0x22, 0x33])], spb, gap=40)
        return [("sim can two frames", good, None, 1), ("sim can bad crc", bad, None, 1)]
    if protocol == "ws2812":
        frames = ((0x10, 0xFF, 0x00, 0x80, 0x01, 0x7F), (0x00, 0x20, 0x00, 0x20, 0x00, 0x00))
        return [("sim ws2812 two frames", sp.ws2812(frames, RATES[protocol], reset_us=50.0), None, 0),
                ("sim ws2812 two frames again", sp.ws2812(frames[::-1], RATES[protocol], reset_us=50.0), None, 0)]
    if protocol == "nec":
        return [("sim nec code and repeat", sp.nec(0x04, 0x45, RATES[protocol]), None, 1),
                ("sim nec bad check byte", sp.nec(0x04, 0x46, RATES[protocol], repeats=0, bad_check=True), None, 1)]
    raise ValueError(f"no simulated records for {protocol!r}")


def records(protocol):
    """The made-up records of a protocol: (name, CH1 codes, CH2 codes or None, sample rate)."""
    out = []
    for k, (name, one, two, rest) in enumerate(_levels(protocol)):
        rest2 = (1 - rest) if protocol in PAIRS else rest if protocol == "i2c" else 0
        out.append((name, _wire(one, A_ZERO, 2 * k + 1, rest),
                    None if two is None else _wire(two, B_ZERO, 2 * k + 2, rest2), RATES[protocol]))
    return out


def decoder_settings(protocol):
    """The Decoder section's settings for the records of a protocol (bit rates are left on auto)."""
    return DecoderSettings(protocol=protocol)


class ProtocolSim(simbench.BenchSim):
    """A simulated HDS2202S with the made-up records of one protocol on its inputs. Single shots
    stop on the records in turn; `fixed_record` serves one always."""

    def __init__(self, protocol, **kw):
        self.protocol = protocol
        made = records(protocol)
        super().__init__(records=[(name, a, a if b is None else b) for name, a, b, rate in made], **kw)
        self._faults, self._healthy = [], list(range(len(made)))
        self.load_records([Record(a, b, rate, (simbench.RECORD_SCALE, simbench.RECORD_SCALE), (A_ZERO, B_ZERO), name)
                           for name, a, b, rate in made])
        s = self.s
        s.update(tb=TIMEBASE[RATES[protocol]], trig_edge="RISe" if protocol in ("spi", "ws2812") else "FALL")
        s["levels"][("CH1", "DC")] = 1.6
        s["ch"][0].update(offset=A_ZERO)
        s["ch"][1].update(offset=B_ZERO)
