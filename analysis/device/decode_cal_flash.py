#!/usr/bin/env python3
"""Decode the HDS2202S settings/calibration storage (firmware V2.5.1 layout).

Accepted inputs (detected by size):
  * 12288 bytes   - dump of internal flash 0x0807D000-0x0807FFFF
  * 524288 bytes  - full internal-flash dump (the same region is taken from offset 0x7D000)
  * 2156 bytes    - 1:/system/table.bin (settings struct 0x20001C60 + checksum)

usage:
  python decode_cal_flash.py FILE [FILE2] [--fpga extracted/fpga_bitstream.bin] [--app extracted/mcu_app.bin]

With two files the second decode is followed by a list of the rows that differ.
--fpga: verify word 0 of the 0x0807D000 block (CRC-32 of app region + 1.5 MB FPGA flash) for full dumps.
--app : app image used to print the ADC gain words behind the gain indices (default: ../../extracted/mcu_app.bin).

Layout and meanings: analysis/device/storage_and_calibration.md. Read-only; stdlib only.
"""
import argparse
import os
import struct
import zlib

CAL_RAM = 0x20001E50          # factory/calibration block in RAM (settings struct + 0x1F0)
CAL_LEN = 0x674
SET_RAM = 0x20001C60          # settings struct
SET_LEN = 0x868
APP_BASE = 0x0800C800

# Constant tables from the app image (copied here so the script works without it)
VDIV_UV_PER_COUNT = (200, 200, 200, 200, 400, 800, 2000, 4000, 8000, 20000, 40000, 80000,
                     200000, 400000, 400000, 400000)          # 0x08047F94, 25 counts per div
ZIP_RATIOS = (2, 3, 4, 5, 8, 10, 13, 20, 25, 40, 50, 80, 100, 125, 200, 250, 400, 500, 800,
              1000, 1250, 2000)                                 # 0x08047E54 -> entries 0..21
INTERP_RATIOS = (0, 1, 2, 3, 4, 5, 7, 8, 10, 13, 20, 25, 40, 50, 80, 100)  # 0x08047E44 -> 22..37
ADC_PER_CLK = (0, 1, 2, 4)                                      # 0x08047E80 -> table 0..3, 4 = other
TRIG_TABLES = ((0x2BA, 'adc/clk=0'), (0x34A, 'adc/clk=1'), (0x3DA, 'adc/clk=2'),
               (0x53C, 'adc/clk=4'), (0x5CC, 'other'))
LANGS = ('zh-CN', 'en', 'ru', 'eu3', 'eu4', 'eu5', 'eu6', 'ja')


def vdiv_label(i):
    v = VDIV_UV_PER_COUNT[i] * 25e-6
    return '%gmV' % (v * 1e3) if v < 1 else '%gV' % v


def owon_sum(data):
    """FUN_08015C14: CRC-16/XMODEM steps on sign-extended bytes, 32-bit register never truncated."""
    r = 0
    for b in data:
        r ^= ((b - 256 if b > 127 else b) << 8) & 0xFFFFFFFF
        for _ in range(8):
            r = ((r << 1) ^ 0x1021) if r & 0x8000 else (r << 1)
            r &= 0xFFFFFFFF
    return r


class Blob:
    def __init__(self, b):
        self.b = b

    def u8(self, o): return self.b[o]
    def s8(self, o): return struct.unpack_from('<b', self.b, o)[0]
    def u16(self, o): return struct.unpack_from('<H', self.b, o)[0]
    def s16(self, o): return struct.unpack_from('<h', self.b, o)[0]
    def u32(self, o): return struct.unpack_from('<I', self.b, o)[0]
    def s32(self, o): return struct.unpack_from('<i', self.b, o)[0]
    def f32(self, o): return struct.unpack_from('<f', self.b, o)[0]
    def f64(self, o): return struct.unpack_from('<d', self.b, o)[0]

    def s(self, o, n):
        raw = self.b[o:o + n].split(b'\0')[0]
        return raw.decode('latin-1')


def load_gain_tables(app_path):
    if not app_path or not os.path.exists(app_path):
        return None
    img = open(app_path, 'rb').read()
    def tab(a):
        return struct.unpack_from('<128H', img, a - APP_BASE)
    return tab(0x080487E8), tab(0x080486E8)   # regs 2/5/8/0xB/0xE, reg 0x11


# ----------------------------------------------------------------------------------------------
def decode_param_block(b, rows):
    """16 bytes at 0x0807D000 (app: 12 bytes at 0x200019E8; bootloader: 16 bytes at 0x2000F58C)."""
    w = struct.unpack_from('<4I', b, 0)
    sec = '0x0807D000 block'
    rows.append((sec, 'word0 CRC-32 (app 0x0800C800-0x0807CFFF + FPGA flash 0-0x176FFF)', '0x%08X' % w[0]))
    rows.append((sec, 'word1 re-init flag (DAT_200019EC; 1 = reload cal from flash + defaults + format drive)', w[1]))
    rows.append((sec, 'word2 upgrade flag (DAT_200019F0; 1 = bootloader installs 1:/Scope.upp)', w[2]))
    rows.append((sec, 'word3 bootloader serial hook (0xFFFFFFFF = none)', '0x%08X' % w[3]))
    rest = b[0x10:0x800]
    rows.append((sec, 'bytes 0x010-0x7FF', 'all 0xFF' if rest == b'\xff' * len(rest)
                 else '%d non-FF bytes' % sum(1 for x in rest if x != 0xFF)))


def decode_cal(c, rows, gains):
    """0x674-byte block: RAM 0x20001E50 = flash 0x0807D800 = table.bin + 0x1F0."""
    sec = 'identity'
    rows.append((sec, '+000 magic', repr(c.s(0x000, 8))))
    rows.append((sec, '+008 6 x u16 (unreferenced)', ' '.join('%04X' % c.u16(0x8 + 2 * i) for i in range(6))
                 + '  as text: ' + repr(''.join(chr(c.u16(0x8 + 2 * i)) for i in range(6)))))
    rows.append((sec, '+014 firmware version (*IDN?, About)', repr(c.s(0x014, 20))))
    rows.append((sec, '+028 serial', repr(c.s(0x028, 20))))
    rows.append((sec, '+03C hardware model (variant checks)', repr(c.s(0x03C, 20))))
    rows.append((sec, '+050 display model', repr(c.s(0x050, 20))))
    rows.append((sec, '+064 vendor', repr(c.s(0x064, 20))))
    rows.append((sec, '+119 "V1"/"V2" variant text', repr(c.s(0x119, 20))))
    rows.append((sec, '+12D unreferenced bytes', c.b[0x12D:0x133].hex(' ')))
    rows.append((sec, '+133 alternate version text', repr(c.s(0x133, 20))))
    rows.append((sec, '+147 alternate CRC text', repr(c.s(0x147, 20))))

    sec = 'flags'
    for off, name in ((0x078, 'About shows alt CRC text'), (0x079, 'use alt version text'),
                      (0x07A, 'hide model line in About'), (0x07B, 'LS ADC alignment at boot (FUN_080282B8)'),
                      (0x07C, 'display init A (FUN_08041F50(0))'), (0x07D, 'display init B'),
                      (0x07E, 'AWG flatness mode (1 = multiplicative)'), (0x07F, 'math feature flag (models 4/5/7/-5)'),
                      (0x080, 'temperature-comp override'), (0x082, 'flag set by FUN_08016DC4'),
                      (0x08C, 'unreferenced byte')):
        rows.append((sec, '+%03X %s' % (off, name), c.u8(off)))
    rows.append((sec, '+0C8 languages enabled', ' '.join('%s=%d' % (LANGS[i], c.u8(0xC8 + i)) for i in range(8))))
    rows.append((sec, '+118 factory default language', c.u8(0x118)))
    v = c.u8(0x1E6); rows.append((sec, "+1E6 'U' variant byte", '0x%02X %r' % (v, chr(v))))
    v = c.u8(0x1E7); rows.append((sec, '+1E7 LCD variant', '0x%02X %r' % (v, chr(v))))
    rows.append((sec, '+1E8 LCD register 0x1E value', '0x%02X' % c.u8(0x1E8)))
    v = c.u8(0x1E9); rows.append((sec, "+1E9 frequency-counter variant ('U' = 0xD4/0xDE pair)", '0x%02X %r' % (v, chr(v))))
    v = c.s8(0x1EA)
    rows.append((sec, '+1EA ADC capture delay (FPGA 0xD0), packed hi3:lo3', '%d  (hi %d, lo %d)' % (v, (v & 0x3F) >> 3, v & 7)))

    sec = 'front end per V/div (u16; index 4..13 used)'
    hdr = 'idx V/div    CH1@-3  CH1@+3  span  CH2@-3  CH2@+3  span | gainidx CH1 CH2'
    if gains:
        hdr += ' | CH1 g2/g11   CH2 g2/g11'
    rows.append((sec, 'header', hdr))
    for i in range(16):
        lo1, lo2 = c.u16(0x1FA + 2 * i), c.u16(0x21A + 2 * i)
        hi1, hi2 = c.u16(0x23A + 2 * i), c.u16(0x25A + 2 * i)
        g1, g2 = c.u16(0x27A + 2 * i), c.u16(0x29A + 2 * i)
        line = '%2d  %-7s %6d  %6d  %5d  %6d  %6d  %5d | %5d %5d' % (
            i, vdiv_label(i), lo1, hi1, hi1 - lo1, lo2, hi2, hi2 - lo2, g1, g2)
        if gains:
            t2, t11 = gains
            line += ' | %5d/%5d  %5d/%5d' % (t2[min(g1 & 0xFF, 0x7F)], t11[min(g1 & 0xFF, 0x7F)],
                                              t2[min(g2 & 0xFF, 0x7F)], t11[min(g2 & 0xFF, 0x7F)])
        rows.append((sec, 'vdiv[%02d]' % i, line))

    sec = 'non-LS tables (not used on _LS boards)'
    for off, name in ((0x4BC, 'CH1 alt offset @-3div (1 ch on)'), (0x4DC, 'CH2 alt offset @-3div'),
                      (0x4FC, 'CH1 gain trim FPGA 0x59'), (0x51C, 'CH2 gain trim FPGA 0x5A')):
        rows.append((sec, '+%03X %s' % (off, name), ' '.join('%d' % c.s16(off + 2 * i) for i in range(16))))
    rows.append((sec, '+4BA / +4BB ADC param (both ch / one ch)', '%d / %d' % (c.u8(0x4BA), c.u8(0x4BB))))

    sec = 'interleave / channel matching'
    rows.append((sec, '+4B0 one-channel core offset trim @-3div (s16)', c.s16(0x4B0)))
    rows.append((sec, '+4B8 one-channel core offset trim @+3div (s16)', c.s16(0x4B8)))
    rows.append((sec, '+668 CH2-CH1 gain difference (s16, U variant)', c.s16(0x668)))

    sec = 'trigger-position tables {coarse, fine} (s16)'
    for base, name in TRIG_TABLES:
        cells = []
        for e in range(36):
            co, fi = c.s16(base + 4 * e), c.s16(base + 4 * e + 2)
            if e < 22:
                lab = 'z%d' % ZIP_RATIOS[e]
            else:
                lab = 'i%d' % INTERP_RATIOS[e - 22]
            cells.append('%s:%d/%d' % (lab, co, fi))
        for k in range(0, 36, 9):
            rows.append((sec, '+%03X %s [%02d..%02d]' % (base, name, k, k + 8), '  '.join(cells[k:k + 9])))

    sec = 'signal generator'
    fl = [c.s16(0x1EE + 2 * i) for i in range(6)] + [c.s16(0x1EC)]
    rows.append((sec, 'flatness 1/5/10/15/20/25/30 MHz (0.01 %)', ' '.join(str(x) for x in fl)))
    n = c.u16(0x46A)
    rows.append((sec, '+46A range count', n))
    rows.append((sec, '+46C range codes FPGA 0x54 (u16[5])', ' '.join(str(c.u16(0x46C + 2 * i)) for i in range(5))))
    pts = ['%d mVpp->%d' % (c.u16(0x476 + 4 * i), c.u16(0x478 + 4 * i)) for i in range(10)]
    rows.append((sec, '+476 amplitude points (first 2n used)', ', '.join(pts[:max(2 * n, 0)] if 0 < n <= 5 else pts)))
    p0, c0, p1, c1 = (c.s32(0x4A0 + 4 * i) for i in range(4))
    zero = int(-p0 * (c1 - c0) / (p1 - p0)) + c0 if p1 != p0 else None   # C division truncates
    rows.append((sec, '+4A0 offset points (mV->DAC)', '%d->%d, %d->%d, 0 V -> %s' % (p0, c0, p1, c1, zero)))
    rows.append((sec, '+4B4 square edge N (samples)', c.s32(0x4B4)))

    sec = 'temperature / DMM / misc'
    rows.append((sec, '+65C temperature reference (raw, at last auto-cal)', c.s32(0x65C)))
    rows.append((sec, '+660 / +664 offset-DAC temp coefficient CH1 / CH2 (x1000 per raw unit)',
                 '%d / %d' % (c.s32(0x660), c.s32(0x664))))
    rows.append((sec, '+66C DMM capacitance zero (x1e-4)', c.s32(0x66C)))
    rows.append((sec, '+670 ADC timing select (0x55 = use high field)', '0x%X' % c.u32(0x670)))


def decode_tail(b, rows):
    """Flash 0x0807D800+0x674 .. 0x0807FFFF: written but never read back."""
    sec = 'tail 0x0807DE74-0x0807FFFF (not read by either firmware)'
    fs = Blob(b[0x8B0:0x8E0])
    if fs.u8(0) in (1, 2, 3) and fs.u8(1) == 1 and fs.u16(0xA) in (512, 1024, 2048, 4096):
        rows.append((sec, 'origin', 'bootloader info_save (RAM 0x20000DC0 + 10 KB): FATFS object at +0x8B0'))
        rows.append((sec, 'FATFS @0x0807E0B0', 'fs_type %d drv %d csize %d n_fats %d n_rootdir %d ssize %d '
                     'n_fatent %d fsize %d volbase %d fatbase %d dirbase %d database %d winsect %d' % (
                         fs.u8(0), fs.u8(1), fs.u8(2), fs.u8(3), fs.u16(8), fs.u16(0xA), fs.u32(0x14),
                         fs.u32(0x18), fs.u32(0x1C), fs.u32(0x20), fs.u32(0x24), fs.u32(0x28), fs.u32(0x2C))))
        fil = Blob(b[0x18E0:0x1904])
        rows.append((sec, 'FIL @0x0807F0E0', 'flag 0x%02X fptr %d fsize %d sclust %d clust %d dsect %d dir_sect %d' % (
            fil.u8(6), fil.u32(8), fil.u32(0xC), fil.u32(0x10), fil.u32(0x14), fil.u32(0x18), fil.u32(0x1C))))
    else:
        rows.append((sec, 'origin', 'app FUN_0804069C: RAM 0x20001E50-0x2000464F image (stale app RAM)'))
    rows.append((sec, 'size', '%d bytes' % (len(b) - CAL_LEN)))


SETTINGS_FIELDS = [
    # (offset, type, name)   offsets relative to 0x20001C60
    (0x000, 'u8', 'device mode (0 scope, 1 generator, 2 DMM)'),
    (0x008, 'u8', 'language (0 zh-CN, 1 en, 2 ru, 3-6 European, 7 ja)'),
    (0x070, 'u8', 'trigger source (0 CH1, 1 CH2)'),
    (0x071, 'u8', 'trigger coupling (0 DC, 1 AC)'),
    (0x072, 'u8', 'trigger edge (0 rise, 1 fall)'),
    (0x073, 'u8', 'trigger sweep (0 auto, 1 normal, 2 single)'),
    (0x074, 's32', 'trigger level counts [CH1][DC]'), (0x078, 's32', 'trigger level counts [CH1][AC]'),
    (0x07C, 's32', 'trigger level counts [CH2][DC]'), (0x080, 's32', 'trigger level counts [CH2][AC]'),
    (0x088, 'f64', 'trigger level V [CH1][DC]'), (0x090, 'f64', 'trigger level V [CH1][AC]'),
    (0x098, 'f64', 'trigger level V [CH2][DC]'), (0x0A0, 'f64', 'trigger level V [CH2][AC]'),
    (0x0A8, 'u8', 'acquire mode (0 sample, 1 peak)'),
    (0x0A9, 'u8', 'memory depth (0 4K, 1 8K)'),
    (0x0B0, 's32', 'horizontal offset (counts, 25/div)'),
    (0x0B8, 's64', 'horizontal offset x samples per count (derived)'),
    (0x0C0, 'u8', 'timebase index'),
    (0x0C8, 'u64', 'readout-window cache (FUN_0803C608)'),
    (0x0D0, 'u8', 'XY mode'),
    (0x0D4, 's32', 'refresh (0 high, 1 low)'),
    (0x0D8, 's32', 'frequency counter shown'),
    (0x0E0, 's32', 'cursor Y1 (1..199)'), (0x0E4, 's32', 'cursor Y2'),
    (0x0E8, 's32', 'cursor X1 (0..300)'), (0x0EC, 's32', 'cursor X2'),
    (0x0F0, 'u8', 'cursor selected (0/1/2)'), (0x0F1, 'u8', 'cursor type (3 = off)'),
    (0x0F4, 's32', 'measurement panel shown'),
    (0x158, 'u8', 'math setting 0 (0..1)'), (0x159, 'u8', 'math setting 1 (0..1)'),
    (0x15A, 'u8', 'math setting 2 (0..4)'), (0x15B, 'u8', 'math setting 3 (0..7)'),
    (0x15C, 'u8', 'R1 shown'), (0x15D, 'u8', 'R2 shown'), (0x15E, 'u8', 'R3 shown'), (0x15F, 'u8', 'R4 shown'),
    (0x160, 'u8', 'brightness index (n -> (n+1)*10 %)'),
    (0x161, 'u8', 'backlight time index'), (0x162, 'u8', 'menu time index'),
    (0x163, 'u8', 'buzzer'), (0x164, 'u8', 'auto power-off index'),
    (0x165, 'u8', 'USB mode (1 SCPI 5345:1234, 0 drive 28E9:0285)'),
    (0x166, 'u8', 'DMM flag (FUN_080196E4)'), (0x167, 'u8', 'DMM flag (cleared on entry)'),
    (0x168, 'u8', 'DMM voltage function (0 mV, 1 V)'), (0x169, 'u8', 'DMM current function (0 uA, 1 mA, 2 A)'),
    (0x170, 'u8', 'AWG waveform (0 sine, 1 square, 2 ramp, 3 pulse, 4 arb)'),
    (0x178, 'f64', 'AWG frequency (uHz)'), (0x180, 'f64', 'AWG period (ns)'),
    (0x188, 's32', 'AWG amplitude (mVpp)'), (0x18C, 's32', 'AWG amplitude (mVrms)'),
    (0x194, 's32', 'AWG offset (mV)'), (0x198, 's32', 'AWG high (mV)'), (0x19C, 's32', 'AWG low (mV)'),
    (0x1B0, 's32', 'AWG ramp symmetry'), (0x1B4, 's32', 'AWG pulse duty (default 5000)'),
    (0x1B8, 'f64', 'AWG pulse width (ns)'), (0x1C0, 'f64', 'AWG rise (ns)'), (0x1C8, 'f64', 'AWG fall (ns)'),
    (0x1D0, 'u32', 'AWG output on'), (0x1D4, 'u32', 'AWG High-Z load'),
    (0x1D8, 's32', 'AWG square duty (unused)'), (0x1DC, 's32', 'AWG load (ohm)'),
    (0x1E1, 'u8', 'AWG arbitrary index'),
    (0x1E8, 'u32', 'checksum of S*.bin copy (+0x000..0x1E7)'),
    (0x864, 'u32', 'save counter (factory mode only)'),
]
CH_FIELDS = [
    (0x00, 'u8', 'display on'), (0x04, 's32', 'zero position (counts, 25/div)'),
    (0x08, 's32', 'coupling (0 DC, 1 AC, 2 GND)'), (0x0C, 's32', 'bandwidth limit'),
    (0x10, 'u8', 'voltage probe index (1X,10X,100X,1000X,10000X)'), (0x14, 'f32', '1/probe or A-mode V/A'),
    (0x18, 'f64', 'V/div at the probe tip'), (0x20, 'u8', 'V/div index (4..13)'),
    (0x24, 'u32', 'uV per count x probe (derived)'), (0x28, 'u8', 'current-probe index'),
    (0x29, 'u8', 'probe unit (0 V, 1 A)'),
]


def get(blob, off, typ):
    return {'u8': blob.u8, 's32': blob.s32, 'u32': blob.u32, 'f32': blob.f32, 'f64': blob.f64,
            'u64': lambda o: struct.unpack_from('<Q', blob.b, o)[0],
            's64': lambda o: struct.unpack_from('<q', blob.b, o)[0]}[typ](off)


def decode_settings(s, rows):
    sec = 'settings struct 0x20001C60'
    out = []
    for ch in range(2):
        for off, typ, name in CH_FIELDS:
            o = 0x10 + 0x30 * ch + off
            out.append((o, '+%03X CH%d %s' % (o, ch + 1, name), get(s, o, typ)))
    for off, typ, name in SETTINGS_FIELDS:
        out.append((off, '+%03X %s' % (off, name), get(s, off, typ)))
    for ch in range(2):
        o = 0xF8 + 0x30 * ch
        out.append((o, '+%03X CH%d measurement items[12]' % (o, ch + 1),
                    ' '.join(str(s.u32(o + 4 * i)) for i in range(12))))
    for _, key, val in sorted(out):
        rows.append((sec, key, val))


# ----------------------------------------------------------------------------------------------
def decode_file(path, fpga, gains):
    data = open(path, 'rb').read()
    rows = []
    if len(data) == 0x86C:                       # table.bin
        s = Blob(data)
        stored, calc = s.u32(0x868), owon_sum(data[:0x868])
        rows.append(('file', 'type', '1:/system/table.bin'))
        rows.append(('file', 'checksum stored / computed', '0x%08X / 0x%08X %s' % (
            stored, calc, 'OK' if stored == calc else 'BAD')))
        decode_settings(s, rows)
        decode_cal(Blob(data[0x1F0:0x1F0 + CAL_LEN]), rows, gains)
        return rows
    full = None
    if len(data) == 0x80000:
        full, data = data, data[0x7D000:0x80000]
    if len(data) != 0x3000:
        raise SystemExit('%s: unexpected size %d' % (path, len(data)))
    rows.append(('file', 'type', 'internal flash 0x0807D000-0x0807FFFF' + (' (from full dump)' if full else '')))
    decode_param_block(data, rows)
    if full and fpga:
        bit = open(fpga, 'rb').read()
        bit += b'\xff' * (0x177000 - len(bit))
        crc = zlib.crc32(bit, zlib.crc32(full[0xC800:0x7D000]))
        rows.append(('0x0807D000 block', 'word0 check vs app region + %s' % os.path.basename(fpga),
                     '0x%08X %s' % (crc, 'MATCH' if crc == struct.unpack_from('<I', data, 0)[0] else 'differs')))
    if full:
        rows.append(('0x0807D000 block', 'CRC-32 of app region alone (bootloader-style)',
                     '0x%08X' % zlib.crc32(full[0xC800:0x7D000])))
    cal = data[0x800:0x800 + CAL_LEN]
    decode_cal(Blob(cal), rows, gains)
    decode_tail(data[0x800:], rows)
    return rows


def show(rows):
    cur = None
    for sec, key, val in rows:
        if sec != cur:
            print('\n== %s' % sec)
            cur = sec
        if key == 'header' or key.startswith('vdiv['):
            print('  ' + str(val))
        else:
            print('  %-62s %s' % (key, val))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='+')
    ap.add_argument('--fpga')
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument('--app', default=os.path.join(here, '..', '..', 'extracted', 'mcu_app.bin'))
    a = ap.parse_args()
    gains = load_gain_tables(a.app)
    decoded = []
    for f in a.files[:2]:
        print('#' * 100)
        print('# %s' % f)
        rows = decode_file(f, a.fpga, gains)
        show(rows)
        decoded.append(rows)
    if len(decoded) == 2:
        print('\n' + '#' * 100)
        print('# rows that differ: %s -> %s' % tuple(os.path.basename(f) for f in a.files[:2]))
        old = {(s, k): v for s, k, v in decoded[0]}
        for s, k, v in decoded[1]:
            if (s, k) in old and old[(s, k)] != v:
                print('  [%s] %s\n      old: %s\n      new: %s' % (s, k, old[(s, k)], v))


if __name__ == '__main__':
    main()
