"""Made-up logic signals of the other protocols, for the simulator and the tests: UART, Modbus RTU,
LIN, I2C, SPI, CAN, WS2812 and NEC infrared.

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
              bad_stop=(), break_bits=0, mab_bits=2, msb_first=False):
    """The line bit by bit: idle, an optional break (low) and mark, then every byte LSB first (or
    MSB first). `data`: bytes, or whole numbers for 9 data bits. Parity N, E, O, M (always 1) or
    S (always 0).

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
        if msb_first:
            frame.reverse()
        if parity in ("E", "O", "M", "S"):
            bit = {"E": sum(frame) & 1, "O": (sum(frame) + 1) & 1, "M": 1, "S": 0}[parity]
            frame.append(bit ^ (k in bad_parity))
        bits += [0] + frame + [0 if k in bad_stop else 1] + [1] * (stop_bits - 1)
    return bits + [1] * tail_bits


def uart(data, spb, inverted=False, **kw):
    """Levels of a UART line with `spb` samples per bit (see uart_bits for the rest)."""
    levels = _stretch(uart_bits(data, **kw), spb)
    return 1 - levels if inverted else levels


def modbus_crc(data):
    """CRC-16 of Modbus RTU: polynomial 0xA001 (reflected 0x8005), starting at 0xFFFF."""
    crc = 0xFFFF
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def modbus_frame(address, function, payload=b"", bad_crc=False):
    """The bytes of a Modbus RTU frame: address, function code, payload, CRC low byte first.
    bad_crc: one bit of the CRC turned over."""
    body = bytes([address & 0xFF, function & 0xFF]) + bytes(payload)
    crc = modbus_crc(body) ^ (0x0100 if bad_crc else 0)
    return body + bytes([crc & 0xFF, crc >> 8])


def modbus(frames, spb, fmt="8E1", gap_chars=4.0, gaps=None, inverted=False, lead_chars=4.0, tail_chars=4.0):
    """Levels of Modbus RTU frames on one line, each byte a UART character of `fmt`, the bytes of a
    frame back to back and `gap_chars` characters of silence between two frames (`gaps`: one
    figure per gap instead), as much in front of the first and behind the last."""
    data_bits, parity, stop_bits = int(fmt[0]), fmt[1], int(fmt[2])
    char = 1 + data_bits + (parity != "N") + stop_bits
    gap_before, at = {}, 0
    for k, frame in enumerate(frames):
        if k:
            gap_before[at] = int(round((gaps[k - 1] if gaps else gap_chars) * char))
        at += len(frame)
    return uart(b"".join(frames), spb, inverted, data_bits=data_bits, parity=parity, stop_bits=stop_bits,
                gap_before=gap_before, lead_bits=int(round(lead_chars * char)), tail_bits=int(round(tail_chars * char)))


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


# ---- SPI (clock, MOSI) ----

def spi(frames=((0x9F, 0x00, 0x00), (0xEF, 0x40, 0x17)), half=5, lead=30, gap=200, tail=30, mode=0, bits=8,
        msb_first=True):
    """(clock, MOSI) levels: the frames with a pause of `gap` samples in the clock between them.
    A word may be given as (value, count) to send only its first `count` bits (a partial word).
    mode 0-3: the clock rests at CPOL (mode >> 1); with CPHA (mode & 1) 0 the data is taken on the
    first edge of each clock, with 1 on the second; then the data changes one sample after the
    first edge, as a sender's output does. `bits`: the word size."""
    cpol, cpha = mode >> 1, mode & 1
    clk, mosi = [cpol] * lead, [0] * lead
    for k, frame in enumerate(frames):
        if k:
            clk += [cpol] * gap
            mosi += [0] * gap
        for item in frame:
            value, count = item if isinstance(item, tuple) else (item, bits)
            for j in range(count):
                bit = (value >> (count - 1 - j)) & 1 if msb_first else (value >> j) & 1
                clk += ([cpol] * half + [1 - cpol] * half) if not cpha else ([1 - cpol] * half + [cpol] * half)
                mosi += [bit] * (2 * half) if not cpha else [mosi[-1]] + [bit] * (2 * half - 1)
    clk += [cpol] * tail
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


ERROR_FLAG = [0] * 6 + [1] * 8          # an active error flag (or an overload flag) and its delimiter


def can_broken(frame, at, flag=ERROR_FLAG):
    """A frame's bits up to bit `at` (counted from the start of frame, stuff bits included), then an
    error flag and its delimiter: a node saw an error there. at=-7 puts the flag in the end of
    frame, behind the ACK delimiter (a receiver that found the CRC wrong)."""
    return list(frame[:at]) + list(flag)


def can_bits(frames, lead=20, gap=3, tail=10):
    bits = [1] * lead
    for k, frame in enumerate(frames):
        bits += ([1] * gap if k else []) + list(frame)
    return bits + [1] * tail


def can(frames=None, spb=8, inverted=False, slow_rise=0.0, **kw):
    """Levels of a CAN bus with `spb` samples per bit. The default is gen_proto's two frames:
    0x123 with 11 22 33, then extended 0x18DAF110 with 02 10 03. A frame may also be a list of bits
    (can_broken, an overload flag). slow_rise: every change to recessive comes this share of a bit
    late (a bus that is slow to let go)."""
    if frames is None:
        frames = (can_frame(0x123, [0x11, 0x22, 0x33]), can_frame(0x18DAF110, [0x02, 0x10, 0x03], ext=True))
    levels = _stretch(can_bits(frames, **kw), spb)
    if slow_rise:
        late = int(round(slow_rise * spb))
        for r in np.flatnonzero(np.diff(levels.astype(np.int8)) > 0) + 1:
            levels[r:r + late] = 0
    return 1 - levels if inverted else levels


# ---- WS2812 (the data line) ----

def ws2812(frames=((0x10, 0xFF, 0x00, 0x80, 0x01, 0x7F),), rate=50_000_000, reset_us=60.0, odd=None):
    """Levels of a WS2812 data line: every frame is the colour bytes in wire order (green, red,
    blue per LED), with a reset gap in front of each and behind the last. odd: {(frame, byte, bit):
    high time in µs} for pulses of another length."""
    def t(us):
        return int(us * rate / 1e6)

    odd = odd or {}
    out = [0] * t(reset_us)
    for f, frame in enumerate(frames):
        for b, byte in enumerate(frame):
            for k in range(8):
                one = (byte >> (7 - k)) & 1
                if (f, b, k) in odd:
                    out += [1] * round(odd[f, b, k] * rate / 1e6) + [0] * round((1.25 - odd[f, b, k]) * rate / 1e6)
                else:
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
