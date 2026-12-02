"""Made-up logic signals of the other protocols, for the simulator and the tests: UART, LIN, I2C, SPI,
CAN, WS2812 and NEC infrared.

Every function returns levels, one per sample (numpy uint8, 1 = high), or a pair of them for the
protocols with two wires; `codes()` turns levels into the scope's signed 8-bit codes. With their
defaults i2c(), spi(), can(), ws2812() and nec() give the signals of fw/test/gen_proto.py sample for
sample (the tests hold them to the files that script wrote), so the decoder on the PC and the one
on the scope are tried on the same thing. Nothing here is measured data, and every address in it
is made up.
"""
import numpy as np

HIGH, LOW = 40, -40                 # the codes of fw/test/gen_proto.py


def codes(levels, high=HIGH, low=LOW):
    """Levels as signed 8-bit codes."""
    return np.where(np.asarray(levels) > 0, high, low).astype(np.int8)


def interleave(a, b):
    """Two channels as fw/test/data holds them: a0 b0 a1 b1 ..."""
    out = np.empty(2 * len(a), dtype=np.asarray(a).dtype)
    out[0::2], out[1::2] = a, b
    return out


def _stretch(bits, spb):
    """One level per sample from one level per bit; `spb` samples per bit need not be whole."""
    bits = np.asarray(bits, dtype=np.uint8)
    n = int(round(len(bits) * spb))
    return bits[np.minimum((np.arange(n) / spb).astype(int), len(bits) - 1)]


# ---- UART and LIN (one wire, idle high) ----

def uart_bits(data, data_bits=8, parity="N", stop_bits=1, lead_bits=12, tail_bits=12, gap_before=None, bad_parity=(),
              bad_stop=(), break_bits=0, mab_bits=2):
    """The line bit by bit: idle, an optional break (low) and mark, then every byte LSB first.

    gap_before   {byte index: idle bits in front of it}
    bad_parity   indexes of bytes sent with the wrong parity bit
    bad_stop     indexes of bytes whose first stop bit is low (a framing error)"""
    gap_before = gap_before or {}
    bits = [1] * lead_bits
    if break_bits:
        bits += [0] * break_bits + [1] * mab_bits
    for k, value in enumerate(data):
        bits += [1] * gap_before.get(k, 0)
        frame = [(value >> b) & 1 for b in range(data_bits)]
        if parity in ("E", "O"):
            bit = (sum(frame) + (parity == "O")) & 1
            frame.append(bit ^ (k in bad_parity))
        bits += [0] + frame + [0 if k in bad_stop else 1] + [1] * (stop_bits - 1)
    return bits + [1] * tail_bits


def uart(data, spb, inverted=False, **kw):
    """Levels of a UART line with `spb` samples per bit (see uart_bits for the rest)."""
    levels = _stretch(uart_bits(data, **kw), spb)
    return 1 - levels if inverted else levels


def lin_pid(ident):
    """The protected identifier of a LIN frame: the 6-bit id with its two parity bits."""
    b = [(ident >> k) & 1 for k in range(6)]
    return (ident & 0x3F) | (b[0] ^ b[1] ^ b[2] ^ b[4]) << 6 | (1 ^ b[1] ^ b[3] ^ b[4] ^ b[5]) << 7


def lin_checksum(data):
    total = 0
    for value in data:
        total += value
        if total > 255:
            total -= 255
    return ~total & 0xFF


def lin_bytes(ident, data, enhanced=False, bad_checksum=False, bad_parity=False):
    """Sync, protected id, data and checksum of a LIN frame (classic checksum: over the data alone)."""
    pid = lin_pid(ident) ^ (0x40 if bad_parity else 0)
    checksum = lin_checksum(([pid] if enhanced else []) + list(data)) ^ (0x01 if bad_checksum else 0)
    return bytes([0x55, pid]) + bytes(data) + (bytes([checksum]) if data else b"")


def lin(ident, data, spb, **kw):
    """Levels of one LIN frame: a break of 13 bits, then the bytes as 8N1."""
    return uart(lin_bytes(ident, data, **kw), spb, break_bits=13, mab_bits=2)


# ---- I2C (SCL, SDA) ----

def i2c(transfers=(((0xA0, False), (0x12, False), (0x34, True)),), spb=10, stop=True):
    """(SCL, SDA) levels. Each transfer is a row of (byte, nack) that begins with a START; between
    two transfers stands a repeated START, behind the last one a STOP (unless stop=False). The SCL
    period is 2 x spb samples. The default is gen_proto's: START, A0 ACK, 12 ACK, 34 NACK, STOP."""
    scl, sda = [], []

    def hold(c, d, n):
        scl.extend([c] * n)
        sda.extend([d] * n)

    hold(1, 1, 20)
    for k, transfer in enumerate(transfers):
        if k:                                   # repeated START: SDA up while SCL is low, then down while it is high
            hold(0, 1, spb // 2)
            hold(1, 1, spb)
        hold(1, 0, spb)
        hold(0, 0, spb // 2)
        for byte, nack in transfer:
            for j in range(9):
                bit = (byte >> (7 - j)) & 1 if j < 8 else int(bool(nack))
                hold(0, bit, spb // 2)
                hold(1, bit, spb)
                hold(0, bit, spb // 2)
    if stop:
        hold(0, 0, spb // 2)
        hold(1, 0, spb)
    hold(1, 1, 20)
    return np.array(scl, dtype=np.uint8), np.array(sda, dtype=np.uint8)


# ---- SPI mode 0 (clock, MOSI) ----

def spi(frames=((0x9F, 0x00, 0x00), (0xEF, 0x40, 0x17)), half=5, lead=30, gap=200, tail=30):
    """(clock, MOSI) levels: the frames with a pause of `gap` samples in the clock between them.
    A byte may be given as (value, bits) to send only its first few bits (a partial byte)."""
    clk, mosi = [0] * lead, [0] * lead
    for k, frame in enumerate(frames):
        if k:
            clk += [0] * gap
            mosi += [0] * gap
        for item in frame:
            value, count = item if isinstance(item, tuple) else (item, 8)
            for j in range(count):
                bit = (value >> (count - 1 - j)) & 1
                clk += [0] * half + [1] * half
                mosi += [bit] * (2 * half)
    clk += [0] * tail
    mosi += [0] * tail
    return np.array(clk, dtype=np.uint8), np.array(mosi, dtype=np.uint8)


# ---- CAN (one logic signal, 0 = dominant) ----

def crc15(bits):
    crc = 0
    for b in bits:
        nxt = b ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= 0x4599
    return crc


def can_frame(ident, data=(), ext=False, rtr=False, ack=True, bad_crc=False, stuff_error=False):
    """The bits of one CAN frame, SOF to the end of frame, stuffed.

    bad_crc      the CRC field is sent with its last bit turned over
    stuff_error  the first stuff bit of the frame is sent with the level of the five bits before it"""
    bits = [0]                                    # SOF
    if not ext:
        bits += [(ident >> (10 - k)) & 1 for k in range(11)] + [int(rtr), 0, 0]      # ID, RTR, IDE, r0
    else:
        base, extid = ident >> 18, ident & 0x3FFFF
        bits += [(base >> (10 - k)) & 1 for k in range(11)] + [1, 1]                 # base ID, SRR, IDE
        bits += [(extid >> (17 - k)) & 1 for k in range(18)] + [int(rtr), 0, 0]      # ext ID, RTR, r1, r0
    dlc = len(data)
    bits += [(dlc >> (3 - k)) & 1 for k in range(4)]
    for byte in ([] if rtr else data):
        bits += [(byte >> (7 - k)) & 1 for k in range(8)]
    crc = crc15(bits) ^ (1 if bad_crc else 0)
    bits += [(crc >> (14 - k)) & 1 for k in range(15)]
    stuffed, run, last, spoiled = [], 0, None, not stuff_error
    for b in bits:
        stuffed.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            if not spoiled:
                stuffed.append(b)
                spoiled = True
            else:
                stuffed.append(1 - b)
            last, run = 1 - b, 1
    return stuffed + [1, 0 if ack else 1, 1] + [1] * 7        # CRC delimiter, ACK, ACK delimiter, EOF


def can_bits(frames, lead=20, gap=3, tail=10):
    bits = [1] * lead
    for k, frame in enumerate(frames):
        bits += ([1] * gap if k else []) + list(frame)
    return bits + [1] * tail


def can(frames=None, spb=8, inverted=False, **kw):
    """Levels of a CAN bus with `spb` samples per bit. The default is gen_proto's two frames:
    0x123 with 11 22 33, then extended 0x18DAF110 with 02 10 03."""
    if frames is None:
        frames = (can_frame(0x123, [0x11, 0x22, 0x33]), can_frame(0x18DAF110, [0x02, 0x10, 0x03], ext=True))
    levels = _stretch(can_bits(frames, **kw), spb)
    return 1 - levels if inverted else levels


# ---- WS2812 (the data line) ----

def ws2812(frames=((0x10, 0xFF, 0x00, 0x80, 0x01, 0x7F),), rate=50_000_000, reset_us=60.0):
    """Levels of a WS2812 data line: every frame is the colour bytes in wire order (green, red,
    blue per LED), with a reset gap in front of each and behind the last."""
    def t(us):
        return int(us * rate / 1e6)

    out = [0] * t(reset_us)
    for frame in frames:
        for byte in frame:
            for k in range(8):
                one = (byte >> (7 - k)) & 1
                out += [1] * t(0.8 if one else 0.4) + [0] * t(0.45 if one else 0.85)
        out += [0] * t(reset_us)
    return np.array(out, dtype=np.uint8)


# ---- NEC infrared (the receiver's output: low while it sees the carrier) ----

def nec_code(address, command, bad_check=False):
    """The 32 bits of a NEC frame, as the four bytes on the air: address, its complement (or the
    high byte of a 16-bit address), command, its complement."""
    low, high = address & 0xFF, (address >> 8) & 0xFF if address > 0xFF else ~address & 0xFF
    return bytes([low, high, command & 0xFF, (~command & 0xFF) ^ (0x01 if bad_check else 0)])


def nec(address=0x00, command=0x45, rate=100_000, repeats=1, lead_us=2000.0, gap_us=40000.0, tail_us=5000.0,
        bad_check=False):
    """Levels of a NEC frame and `repeats` repeat codes behind it. The default is gen_proto's:
    address 00, command 45, one repeat code."""
    def t(us):
        return int(us * rate / 1e6)

    out = [1] * t(lead_us) + [0] * t(9000) + [1] * t(4500)
    code = int.from_bytes(nec_code(address, command, bad_check), "little")
    for k in range(32):
        out += [0] * t(562) + [1] * t(1687 if (code >> k) & 1 else 562)
    out += [0] * t(562)
    for _ in range(repeats):
        out += [1] * t(gap_us) + [0] * t(9000) + [1] * t(2250) + [0] * t(562)
    out += [1] * t(tail_us)
    return np.array(out, dtype=np.uint8)
