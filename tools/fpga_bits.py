#!/usr/bin/env python3
"""Take apart the Anlogic EG4X20 bitstream from the HDS2202S .upp (extracted/fpga_bitstream.bin).

Format notes from Project Tang (github.com/mmicko/prjtang, libtang/src/Bitstream.cpp):
  preamble CC 55 AA 33, then commands: opcode, flag byte, [size16 if flag == 0], payload, CRC16.
  0xF0 device ID, 0xC2/0xC3 config words, 0xC7 frame count + frame size, 0xC8 BRAM frame size,
  0xC1 usercode, 0xEC fuse data: count16, then per frame 488 data bytes + CRC16 + 4 zero bytes.
  CRC16: poly 0x8005, init 0, MSB first, augmented with 16 zero bits; the first frame's CRC
  also covers the 0xEC command bytes, later frames only their own data.

  python fpga_bits.py extracted/fpga_bitstream.bin [out.png]
"""
import struct
import sys
import zlib

FRAMES, FRAME_BYTES = 1259, 488
CMD_NAMES = {0xF0: "DEVICEID", 0xC1: "VERSION/USERCODE", 0xC2: "CFG_1", 0xC3: "CFG_2",
             0xC7: "FRAMES", 0xC8: "MEM_FRAME", 0xF1: "RESET_CRC", 0xF3: "CMD_F3",
             0xF5: "CMD_F5", 0xC4: "CMD_C4", 0xCA: "CMD_CA", 0xF7: "PROGRAM_DONE"}


class Crc16:
    def __init__(self):
        self.crc = 0

    def update(self, data):
        c = self.crc
        for val in data:
            for i in range(7, -1, -1):
                flag = c >> 15
                c = ((c << 1) & 0xFFFF) | ((val >> i) & 1)
                if flag:
                    c ^= 0x8005
        self.crc = c

    def final(self):
        c = self.crc
        for _ in range(16):
            flag = c >> 15
            c = (c << 1) & 0xFFFF
            if flag:
                c ^= 0x8005
        return c


def crc16(data):
    c = Crc16()
    c.update(data)
    return c.final()


def parse_header(d):
    p = d.index(b"\xCC\x55\xAA\x33") + 4
    print(f"preamble at {p - 4:#x}")
    while d[p] not in (0xEC, 0xF1):
        op, flag = d[p], d[p + 1]
        size = struct.unpack(">H", d[p + 2:p + 4])[0] if flag == 0 else 0
        payload = d[p + 4:p + 4 + size - 2]
        crc_ok = crc16(d[p:p + 4 + size - 2]) == struct.unpack(">H", d[p + 2 + size:p + 4 + size])[0]
        desc = payload.hex() if len(payload) <= 8 else f"{len(payload)} bytes"
        print(f"  {p:#07x} {op:02X} {CMD_NAMES.get(op, '?'):17} {desc:20} crc {'ok' if crc_ok else 'BAD'}")
        p += 4 + size
    return p


def parse_fuse(d, p):
    """Parse one 0xEC block at p; returns (frames, next offset, crc failures)."""
    count = struct.unpack(">H", d[p + 2:p + 4])[0]
    running = Crc16()
    running.update(d[p:p + 4])
    q, frames, bad = p + 4, [], 0
    for k in range(count):
        data = d[q:q + FRAME_BYTES]
        c = Crc16() if k else running
        c.update(data)
        if c.final() != struct.unpack(">H", d[q + FRAME_BYTES:q + FRAME_BYTES + 2])[0]:
            bad += 1
        frames.append(data)
        q += FRAME_BYTES + 2 + 4
    return frames, q, bad


def write_png(path, rows, width):
    """1-bit PNG, one row per list entry (bytes, MSB = leftmost pixel); set bits drawn white."""
    raw = b"".join(b"\x00" + bytes(r) for r in rows)
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 1, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    open(path, "wb").write(png)


def walk(d, p):
    """Walk every command after the header: padding, F1/F3 groups, EC frame blocks, ED memory."""
    blocks, mem, last_f3 = [], [], b""
    while p < len(d):
        op = d[p]
        if op in (0x00, 0xFF):                          # padding between groups
            p += 1
            continue
        if op == 0xEC:
            frames, q, bad = parse_fuse(d, p)
            nz = [i for i, b in enumerate(last_f3) if b]
            blocks.append((p, frames, last_f3))
            print(f"  {p:#07x} EC FUSE_DATA        {len(frames):4} frame(s), "
                  f"{'crc ok' if not bad else f'{bad} CRC FAIL'}; preceding F3 non-zero bytes "
                  f"{[(i, last_f3[i]) for i in nz]}")
            p = q
            continue
        if op == 0xED:                                 # block RAM / PLL init: type, id, 1152 bytes, crc
            typ, bid = struct.unpack(">H", d[p + 1:p + 3])[0], d[p + 3]
            body = d[p + 4:p + 4 + 1152]
            ok = crc16(d[p:p + 4 + 1152]) == struct.unpack(">H", d[p + 4 + 1152:p + 6 + 1152])[0]
            mem.append((typ, bid, body))
            p += 6 + 1152
            continue
        flag = d[p + 1]
        if flag:
            print(f"  {p:#07x} {op:02X} unknown command with flag {flag:#x}; stopping")
            break
        size = struct.unpack(">H", d[p + 2:p + 4])[0]
        if op == 0xF3:
            last_f3 = d[p + 4:p + 4 + size - 2]
        elif op not in (0xF1,):
            print(f"  {p:#07x} {op:02X} {CMD_NAMES.get(op, '?')} {d[p + 4:p + 2 + size].hex()}")
        p += 4 + size
    if mem:
        brams = [m for m in mem if m[0] != 1]
        print(f"  memory data: {len(brams)} block-RAM blocks "
              f"({sum(1 for m in brams if any(m[2]))} non-empty), {len(mem) - len(brams)} PLL blocks")
    print(f"stopped at {p:#x} of {len(d):#x}")
    return blocks, mem


def main():
    d = open(sys.argv[1], "rb").read()
    p = parse_header(d)
    blocks, mem = walk(d, p)
    main_frames = max(blocks, key=lambda b: len(b[1]))[1]
    if len(main_frames) == FRAMES and len(sys.argv) > 2:
        # one image column per frame: transpose so the chip's frames run left to right
        bits = [[(f[j >> 3] >> (7 - (j & 7))) & 1 for j in range(FRAME_BYTES * 8)] for f in main_frames]
        rows = []
        for j in range(FRAME_BYTES * 8):
            row = bytearray((FRAMES + 7) // 8)
            for i in range(FRAMES):
                if bits[i][j]:
                    row[i >> 3] |= 0x80 >> (i & 7)
            rows.append(row)
        write_png(sys.argv[2], rows, FRAMES)
        used = sum(map(sum, bits))
        total = FRAMES * FRAME_BYTES * 8
        print(f"wrote {sys.argv[2]}: {FRAMES} x {FRAME_BYTES * 8} pixels, "
              f"{used} of {total} configuration bits set ({100 * used / total:.1f}%)")
        # density map: one column per frame, one row per 8 bits, brightness = bits set (x32)
        dens = [bytes(min(255, bin(main_frames[i][r]).count("1") * 32) for i in range(FRAMES))
                for r in range(FRAME_BYTES)]
        write_png_gray(sys.argv[2].replace(".png", "_density.png"), dens, FRAMES)
        print(f"wrote {sys.argv[2].replace('.png', '_density.png')}: {FRAMES} x {FRAME_BYTES}")


def write_png_gray(path, rows, width):
    raw = b"".join(b"\x00" + bytes(r) for r in rows)
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 8, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    open(path, "wb").write(png)


if __name__ == "__main__":
    main()
