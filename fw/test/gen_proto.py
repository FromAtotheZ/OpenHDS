#!/usr/bin/env python3
"""Synthetic test signals for fw/proto.c (host test fw/test/test_proto.c).

Writes data/synth_<proto>.bin: int8 samples, +40 = high, -40 = low; two-channel protocols are
interleaved (a0 b0 a1 b1 ...). Prints the expected decode for each file.
"""
import os

HI, LO = 40, -40
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def save(name, samples):
    open(os.path.join(OUT, f"synth_{name}.bin"), "wb").write(bytes((s + 256) % 256 for s in samples))


def i2c(spb=10):
    """START, 0xA0 (write 0x50) ACK, 0x12 ACK, 0x34 NACK, STOP. SCL period = 2*spb samples."""
    scl, sda = [], []
    def hold(c, d, n):
        scl.extend([c] * n)
        sda.extend([d] * n)
    hold(1, 1, 20)
    hold(1, 0, spb)                              # START: SDA falls while SCL high
    hold(0, 0, spb // 2)
    for byte, ack in ((0xA0, 0), (0x12, 0), (0x34, 1)):
        for k in range(9):
            bit = (byte >> (7 - k)) & 1 if k < 8 else ack
            hold(0, bit, spb // 2)
            hold(1, bit, spb)
            hold(0, bit, spb // 2)
    hold(0, 0, spb // 2)
    hold(1, 0, spb)
    hold(1, 1, 20)                               # STOP: SDA rises while SCL high
    lv = lambda b: HI if b else LO
    save("i2c", [v for a, b in zip(scl, sda) for v in (lv(a), lv(b))])
    print("i2c: START A0 12 34! STOP")


def spi(half=5):
    clk, mosi = [], []
    def frame(bs):
        for byte in bs:
            for k in range(8):
                bit = (byte >> (7 - k)) & 1
                clk.extend([0] * half + [1] * half)
                mosi.extend([bit] * (2 * half))
    clk.extend([0] * 30); mosi.extend([0] * 30)
    frame([0x9F, 0x00, 0x00])
    clk.extend([0] * 200); mosi.extend([0] * 200)
    frame([0xEF, 0x40, 0x17])
    clk.extend([0] * 30); mosi.extend([0] * 30)
    lv = lambda b: HI if b else LO
    save("spi", [v for a, b in zip(clk, mosi) for v in (lv(a), lv(b))])
    print("spi: BRK 9F 00 00 BRK EF 40 17")


def crc15(bits):
    crc = 0
    for b in bits:
        nxt = b ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= 0x4599
    return crc


def can_frame(ident, data, ext=False):
    bits = [0]                                    # SOF
    if not ext:
        bits += [(ident >> (10 - k)) & 1 for k in range(11)] + [0, 0, 0]   # ID, RTR, IDE, r0
    else:
        base, extid = ident >> 18, ident & 0x3FFFF
        bits += [(base >> (10 - k)) & 1 for k in range(11)] + [1, 1]       # base ID, SRR, IDE
        bits += [(extid >> (17 - k)) & 1 for k in range(18)] + [0, 0, 0]  # ext ID, RTR, r1, r0
    dlc = len(data)
    bits += [(dlc >> (3 - k)) & 1 for k in range(4)]
    for byte in data:
        bits += [(byte >> (7 - k)) & 1 for k in range(8)]
    crc = crc15(bits)
    bits += [(crc >> (14 - k)) & 1 for k in range(15)]
    stuffed, run, last = [], 0, None              # stuff SOF..CRC
    for b in bits:
        stuffed.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            stuffed.append(1 - b)
            last, run = 1 - b, 1
    return stuffed + [1, 0, 1] + [1] * 7          # CRC delimiter, ACK (dominant), ACK delim, EOF


def can(spb=8):
    bits = [1] * 20 + can_frame(0x123, [0x11, 0x22, 0x33]) + [1] * 3 + can_frame(0x18DAF110, [0x02, 0x10, 0x03], ext=True) + [1] * 10
    save("can", [HI if b else LO for b in bits for _ in range(spb)])
    print("can: std 0x123 [3] 11 22 33 CRC OK ACK; ext 0x18DAF110 [3] 02 10 03 CRC OK ACK")


def ws2812(rate=50_000_000):
    t = lambda us: int(us * rate / 1e6)
    s = [LO] * t(60)
    for byte in (0x10, 0xFF, 0x00, 0x80, 0x01, 0x7F):   # 2 LEDs: G R B
        for k in range(8):
            one = (byte >> (7 - k)) & 1
            s += [HI] * t(0.8 if one else 0.4) + [LO] * t(0.45 if one else 0.85)
    s += [LO] * t(60)
    save("ws2812", s)
    print("ws2812 @ 50 MSa/s: BRK 10 FF 00 80 01 7F")


def nec(rate=100_000):
    t = lambda us: int(us * rate / 1e6)
    s = [HI] * t(2000)
    s += [LO] * t(9000) + [HI] * t(4500)
    code = 0x00 | 0xFF << 8 | 0x45 << 16 | 0xBA << 24
    for k in range(32):
        s += [LO] * t(562) + [HI] * t(1687 if (code >> k) & 1 else 562)
    s += [LO] * t(562) + [HI] * t(40000)
    s += [LO] * t(9000) + [HI] * t(2250) + [LO] * t(562) + [HI] * t(5000)   # repeat code
    save("ir", s)
    print("ir @ 100 kSa/s: BRK 00 FF 45 BA, BRK(1) 00 (repeat)")


if __name__ == "__main__":
    i2c(); spi(); can(); ws2812(); nec()
