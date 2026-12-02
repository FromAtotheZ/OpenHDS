"""The hardware around the MCU, as far as the firmware needs it to draw its screens. PC only.

Everything here is a stub with just enough behaviour for the stock code to run; none of it is the
scope. One line per stub (the README has the same list):

  Fpga         register bus 0x60000000 + (n << 17): keeps what is written, collects the picture pushed
               through registers 2 / 1, the palette 0xC0..0xCC, answers "ready" on the wait registers,
               a small acquisition state for 0x3E (stopped) and 0x3C (trigger status), flat-line data.
  Gpio         ports A..E as registers; the 4 x 4 key matrix + 2 direct keys as wires on PC0-2, PC13-15,
               PE0-1, so the firmware's own SysTick scan finds the keys; PA0 power key, PA1 power latch,
               PB0 charger.
  Dmm          the multimeter chip on USART1: answers 0xEE with 0xBB and then streams one fixed reading.
  Peripherals  RCU / PMU status bits that follow their enable bits, SPI and USART "ready" flags, ADC0
               (battery, drift sensor) with fixed values, FMC page erase, the watchdog's reload time.
  Disk         the 8 MB SPI flash behind drive "1:" (served at the driver's entry points by Machine);
               starts erased, so the firmware formats it and takes its factory defaults.
  Usb          EP1 OUT packets handed to the class driver, EP1 IN packets recorded and acknowledged
               (Machine); a start-of-frame interrupt whenever the firmware looks for the host, so it
               shows USB as connected.
"""
import struct
import sys

# ---- FPGA ------------------------------------------------------------------------------------
# analysis/fpga_map.md. Read and write decoders are separate on the real bus too.
FPGA_WRITE_REGS = {
    0x01: "picture data port", 0x02: "picture push (1 before, 0 after)", 0x03: "re-arm control",
    0x10: "arm a new acquisition", 0x11: "re-read stored memory", 0x12: "sample-clock divider", 0x13: "",
    0x14: "ADC lane multiplier", 0x15: "pre-trigger samples", 0x16: "", 0x17: "post-trigger samples", 0x18: "",
    0x1A: "memory depth", 0x1B: "", 0x1C: "window start", 0x1D: "", 0x1E: "window step", 0x1F: "",
    0x20: "window count", 0x21: "", 0x22: "window phase", 0x23: "", 0x24: "fine trigger position",
    0x25: "window mode + apply", 0x26: "roll mode", 0x27: "channel enable", 0x29: "input relays",
    0x2A: "range bit", 0x2B: "peak detect", 0x2C: "XY mode", 0x2D: "0 = run, 1 = stop",
    0x2E: "bandwidth limit", 0x2F: "trigger coupling AC", 0x30: "force trigger", 0x31: "trigger control", 0x32: "",
    0x33: "CH1 trigger threshold upper", 0x34: "CH1 trigger threshold lower",
    0x35: "CH2 trigger threshold upper", 0x36: "CH2 trigger threshold lower",
    0x37: "CH1 zero line", 0x38: "CH2 zero line", 0x39: "readout mode", 0x3A: "readout start", 0x4D: "readout end",
    0x50: "CH1 position DAC", 0x51: "CH2 position DAC", 0x54: "generator range", 0x56: "generator offset DAC",
    0x58: "gain", 0x59: "CH1 gain trim", 0x5A: "CH2 gain trim", 0x5B: "generator amplitude DAC",
    0x60: "first screen column", 0x61: "last screen column", 0x6C: "CH1 stored-trace rescale",
    0x6D: "CH2 stored-trace rescale", 0x6E: "stored-trace position", 0x6F: "", 0x70: "", 0x71: "",
    0x72: "reference slot", 0x73: "reference write window", 0x74: "reference data", 0x75: "references shown",
    0x76: "refresh rate", 0x77: "reference header", 0x78: "", 0x79: "", 0x7A: "", 0x7B: "", 0x7C: "", 0x7D: "", 0x7E: "",
    0x7F: "set with the acquisition hold", 0x80: "DDS phase increment", 0x81: "", 0x82: "",
    0x83: "waveform table reset", 0x84: "waveform table data", 0x85: "square / pulse word", 0x86: "", 0x87: "",
    0x88: "square / pulse word", 0x89: "", 0x8A: "", 0x8B: "generator mode", 0x8C: "pulse / duty word", 0x8D: "", 0x8E: "",
    0x90: "generator output on", 0xA0: "screen readback request", 0xA1: "screen readback offset", 0xA2: "",
    0xA5: "screen readback enable", 0xA6: "progress bar", 0xAA: "DMM board control", 0xAB: "buzzer",
    0xAD: "backlight PWM", 0xAE: "acquisition hold", 0xB2: "ADC core trim", 0xB3: "", 0xB4: "", 0xB5: "", 0xB6: "", 0xB7: "",
    0xB8: "generator output mute", 0xCD: "palette (no framebuffer index)", 0xD0: "ADC capture delay",
    0xD1: "ADC capture delay load", 0xD6: "CH1 timing hysteresis", 0xD7: "", 0xD8: "CH2 timing hysteresis", 0xD9: "",
    0xF2: "CH1 timing levels", 0xF3: "CH2 timing levels", 0xF8: "written 1 at start-up", 0xF9: "clock chip control",
    0xFA: "clock synthesizer word", 0xFB: "", 0xFC: "LCD controller SPI", 0xFD: "", 0xFE: "ADC serial word", 0xFF: "",
}
FPGA_WRITE_REGS.update({0xC0 + k: f"palette, framebuffer index {k + 3}" for k in range(13)})
FPGA_READ_REGS = {
    0x0B: "always 1", 0x3B: "readout data ready", 0x3C: "trigger status", 0x3D: "0", 0x3E: "acquisition stopped",
    0x3F: "samples so far", 0x40: "0", 0x49: "ready", 0x4A: "ready", 0x4B: "sample FIFO CH1", 0x4C: "sample FIFO CH2",
    0x4E: "readout-mode acknowledge", 0xA3: "screen readback pixels", 0xA4: "screen readback ready",
}
FPGA_READ_REGS.update({r: "frequency counter" for r in range(0x41, 0x49)})
FPGA_READ_REGS.update({r: "screen record max / min / sum" for r in range(0x62, 0x6C)})
FPGA_READ_REGS.update({r: "amplitude / mean" for r in range(0xB0, 0xB4)})
FPGA_READ_REGS.update({r: "frequency / second-window max, min" for r in (0xD4, 0xD5, 0xDA, 0xDB, 0xDC, 0xDD, 0xDE, 0xDF)})
FPGA_READ_REGS.update({r: "timing pairs / levels" for r in range(0xE0, 0xF2)})
FPGA_READ_REGS.update({r: "sum of squares" for r in range(0xF4, 0xF8)})
FPGA_READY = (0x0B, 0x3B, 0x49, 0x4A, 0x4E, 0xA4)
# what the stock palette loader FUN_0802FD38 writes to 0xC0..0xCC (fw/theme.c, row 0)
STOCK_PALETTE = (0x3A0C, 0x10A3, 0xFF20, 0x6E3E, 0x07E0, 0xCE9B, 0xF8E0, 0x4A69, 0x2187, 0x7431, 0xFBE4, 0x17DE, 0xB9F7)


class Fpga:
    def __init__(self, log=None):
        self.log = log if log is not None else sys.stderr
        self.w = [0] * 256              # last value written to each register
        self.writes = 0                 # bus writes in all (data port included)
        self.frame = None               # the last complete picture pushed: 38400 bytes
        self.frames = 0                 # complete pictures pushed so far
        self.partial = 0                # pushes that did not carry 19200 words
        self._push = None               # words of the push in progress
        self.palette_written = False
        for k, v in enumerate(STOCK_PALETTE):
            self.w[0xC0 + k] = v
        self.unknown = set()            # ("r" | "w", register) already reported
        self.odd_push = False           # a push of another length has been reported
        self.trigger = False            # is there a signal that crosses the trigger level?
        self.sample = 0                 # the flat line both sample FIFOs return (signed 8 bit)
        self.armed = False              # a Single acquisition has been armed and not yet taken
        self.single_done = False
        self.forced = 0                 # status reads left that still see a forced trigger
        self.watch = None               # set -> every register write is appended as (register, value)
        self._readback = None           # iterator over the composed screen (register 0xA3)
        self.compose = None             # set by Machine: () -> list of 76800 RGB565 values

    # -- state for a snapshot ----------------------------------------------------------------
    STATE = ("w", "writes", "frame", "frames", "partial", "_push", "palette_written", "unknown", "trigger",
             "sample", "armed", "single_done", "forced")

    def get_state(self):
        return {k: (list(v) if isinstance(v, list) else set(v) if isinstance(v, set) else v)
                for k, v in ((k, getattr(self, k)) for k in self.STATE)}

    def set_state(self, st):
        for k in self.STATE:
            v = st[k]
            setattr(self, k, list(v) if isinstance(v, list) else set(v) if isinstance(v, set) else v)
        self._readback = None

    # -- what the model knows ----------------------------------------------------------------
    @property
    def palette(self):
        """RGB565 for framebuffer indices 3..15, as last written to 0xC0..0xCC."""
        return tuple(self.w[0xC0:0xCD])

    @property
    def running(self):
        return self.w[0x2D] == 0 and not self.single_done

    @property
    def sweep(self):
        """0 auto, 1 normal, 2 single (trigger control 0x31: bit 12 Normal, bit 13 Single)."""
        return 2 if self.w[0x31] & 0x2000 else 1 if self.w[0x31] & 0x1000 else 0

    def _note(self, kind, reg):
        if (kind, reg) not in self.unknown:
            self.unknown.add((kind, reg))
            print(f"emu: FPGA register {reg:#04x} {'read' if kind == 'r' else 'written'} "
                  f"- not in the model ({'answers 0xFFFF' if kind == 'r' else 'kept, no effect'})", file=self.log)

    # -- bus -----------------------------------------------------------------------------------
    def write(self, reg, value):
        self.writes += 1
        if reg == 1:                                # picture data, 19200 halfwords per push
            if self._push is not None:
                self._push.append(value)
            return
        self.w[reg] = value
        if self.watch is not None:
            self.watch.append((reg, value))
        if reg == 2:
            if value == 1:
                self._push = []
            elif self._push is not None:
                words, self._push = self._push, None
                if len(words) == 19200:
                    self.push(struct.pack("<19200H", *words))
                elif words:                         # not what the stock flush does
                    self.partial += 1
                    if not self.odd_push:
                        self.odd_push = True
                        print(f"emu: a picture push of {len(words)} halfwords (a whole picture is 19200): taken as "
                              f"the first words of the picture - how the FPGA takes it is not known", file=self.log)
                    part = struct.pack(f"<{min(len(words), 19200)}H", *words[:19200])
                    self.push(part + (self.frame or bytes(38400))[len(part):])
        elif reg == 0x10:                           # arm a new acquisition
            if value & 1:
                self.armed, self.single_done = True, False
        elif reg == 0x2D:
            if value == 0:
                self.single_done = False
        elif reg == 0x30:                           # force trigger
            self.forced = 2
            if self.sweep == 2 and self.armed:
                self.armed, self.single_done = False, True
        elif reg == 0xA0:                           # screen readback: one chunk from the offset in 0xA1 / 0xA2
            if value & 1 and self.compose is not None:
                pix = self.compose()
                self._readback = iter(pix[self.w[0xA1] | self.w[0xA2] << 16:])
        elif 0xC0 <= reg <= 0xCC:
            self.palette_written = True
        elif reg not in FPGA_WRITE_REGS:
            self._note("w", reg)

    def push(self, picture):
        """A complete picture has arrived (38400 bytes, as the firmware's buffer holds them)."""
        self.frame = bytes(picture)
        self.frames += 1

    def read(self, reg):
        if reg in FPGA_READY:
            return 1
        if reg == 0x3E:                             # acquisition stopped
            if self.sweep == 2 and self.armed and self.trigger:
                self.armed, self.single_done = False, True      # the single shot is taken
            return 0 if self.running else 1
        if reg == 0x3C:                             # trigger status: 0 = none, 3 seen live with a signal
            if self.forced:
                self.forced -= 1
                return 3
            return 3 if self.trigger and self.w[0x2D] == 0 else 0
        if reg == 0x3F:                             # samples so far: the whole record
            return self.w[0x1A] & 0xFFFF
        if reg in (0x4B, 0x4C):
            return self.sample & 0xFF
        if reg in (0x46, 0x48):                     # frequency counter B, high half: 0x0400 = gate expired
            return 0x0400
        if reg == 0xA3:
            return next(self._readback, 0) if self._readback is not None else 0
        if reg in FPGA_READ_REGS:
            return 0                                # no signal: measurements and counters read zero
        self._note("r", reg)
        return 0xFFFF                               # what an address without a register reads on an idle bus


# ---- GPIO and the keys ---------------------------------------------------------------------------
PORT_A, PORT_B, PORT_C, PORT_D, PORT_E = 0x10800, 0x10C00, 0x11000, 0x11400, 0x11800     # offsets in the APB area
PORT_NAMES = {PORT_A: "A", PORT_B: "B", PORT_C: "C", PORT_D: "D", PORT_E: "E"}
# key code -> the two lines it joins (matrix) or the line it pulls to ground (direct); mcu_peripherals.md 5.2
ROWS = {0: ("C", 14), 1: ("C", 13), 2: ("E", 1), 3: ("E", 0)}
COLS = {0: ("C", 0), 1: ("C", 1), 2: ("C", 2), 3: ("C", 15)}
KEY_WIRES = {1: (2, 3), 2: (2, 2), 3: (2, 1), 4: (2, 0), 5: (3, 3), 6: (3, 2), 7: (3, 1), 8: (3, 0),
             11: (0, 2), 12: (1, 2), 13: (0, 3), 14: (0, 1), 15: (0, 0), 16: (1, 0), 17: (1, 3), 18: (1, 1)}
KEY_DIRECT = {9: ("C", 14), 10: ("C", 13)}
KEY_CHORDS = {19: (13, 14), 20: (11, 12)}


class Gpio:
    """Ports A..E. A pin reads its output latch when it drives, else what is outside: a key wire, a
    level set in `ext`, or its pull resistor."""

    def __init__(self):
        self.ctl = {p: [0x44444444, 0x44444444] for p in PORT_NAMES.values()}     # reset: floating inputs
        self.octl = {p: 0 for p in PORT_NAMES.values()}
        self.keys = set()               # key codes held down (1..18)
        # levels driven from outside: the power key is up (PA0, high = pressed), the charger is charging
        # (PB0 low: a USB cable is in, as whenever the scope is driven from a PC), idle UART and SPI
        # inputs high
        self.ext = {("A", 0): 0, ("B", 0): 0, ("A", 3): 1, ("A", 10): 1, ("A", 6): 1, ("B", 14): 1}
        self.latched = False            # PA1 has been driven high: the scope holds its own power
        self.power_off = False          # ... and low again: the firmware has switched the scope off

    def get_state(self):
        return {"ctl": {p: list(v) for p, v in self.ctl.items()}, "octl": dict(self.octl), "keys": set(self.keys),
                "ext": dict(self.ext), "latched": self.latched, "power_off": self.power_off}

    def set_state(self, st):
        self.ctl = {p: list(v) for p, v in st["ctl"].items()}
        self.octl, self.keys, self.ext = dict(st["octl"]), set(st["keys"]), dict(st["ext"])
        self.latched, self.power_off = st["latched"], st["power_off"]

    def mode(self, port, pin):
        """The pin's 4 configuration bits: MD (bits 1:0, 0 = input) and CTL (bits 3:2)."""
        return self.ctl[port][pin >> 3] >> 4 * (pin & 7) & 15

    def drives_low(self, port, pin):
        m = self.mode(port, pin)
        return m & 3 != 0 and m & 8 == 0 and not self.octl[port] >> pin & 1     # an output (not alternate) at 0

    def level(self, port, pin):
        m = self.mode(port, pin)
        line = (port, pin)
        if line in _KEY_LINES:
            return self._key_line(line)
        if m & 3:                                   # output: its own latch (alternate function: high)
            return 1 if m & 8 else self.octl[port] >> pin & 1
        if line in self.ext:
            return self.ext[line]
        if m == 8:                                  # input with pull-up / pull-down: the latch chooses
            return self.octl[port] >> pin & 1
        return 0

    def _key_line(self, line):
        """A wire of the key matrix: low if anything on its net drives low or a direct key grounds it."""
        net, grew = {line}, True
        down = set(self.keys)
        for chord, pair in KEY_CHORDS.items():
            if chord in down:
                down |= set(pair)
        while grew:
            grew = False
            for k in down:
                if k in KEY_WIRES:
                    a, b = ROWS[KEY_WIRES[k][0]], COLS[KEY_WIRES[k][1]]
                    if (a in net) != (b in net):
                        net |= {a, b}
                        grew = True
        for k in down:
            if k in KEY_DIRECT and KEY_DIRECT[k] in net:
                return 0
        return 0 if any(self.drives_low(*pin) for pin in net) else 1

    def read(self, port, off):
        if off == 0x00 or off == 0x04:
            return self.ctl[port][off >> 2]
        if off == 0x08:                             # ISTAT
            return sum(self.level(port, pin) << pin for pin in range(16))
        if off == 0x0C:
            return self.octl[port]
        return 0

    def write(self, port, off, value):
        if off == 0x00 or off == 0x04:
            self.ctl[port][off >> 2] = value
        elif off == 0x0C:
            self.octl[port] = value & 0xFFFF
        elif off == 0x10:                           # BOP: set bits 15:0, clear bits 31:16
            self.octl[port] = (self.octl[port] | value & 0xFFFF) & ~(value >> 16) & 0xFFFF
        elif off == 0x14:                           # BC
            self.octl[port] &= ~value & 0xFFFF
        if port == "A":                             # the power latch
            high = self.mode("A", 1) & 3 != 0 and self.octl["A"] >> 1 & 1
            if high:
                self.latched = True
            elif self.latched and self.mode("A", 1) & 3:
                self.power_off = True


_KEY_LINES = set(ROWS.values()) | set(COLS.values())


# ---- the multimeter chip ---------------------------------------------------------------------------
class Dmm:
    """U56 on USART1 (9600 baud). The MCU sends single command bytes; the chip streams readings
    `f <8 bytes>\\r\\n` on its own (analysis/device/dmm_and_generator.md 1.2, 1.3)."""
    PERIOD_MS = 300

    def __init__(self):
        self.commands = []              # bytes the MCU has sent
        self.started = False
        self.next_ms = 0
        # 1.234 V DC, auto range: function 3 (V), range 1, count 1234, decimal point /1000, DC, AUTO
        self.reading = bytes([0x31, 0x04, 0xD2, 0x10, 0x01, 0x20, 0x00, 0x00])

    def get_state(self):
        return {"commands": list(self.commands), "started": self.started, "next_ms": self.next_ms,
                "reading": self.reading}

    def set_state(self, st):
        self.commands, self.started = list(st["commands"]), st["started"]
        self.next_ms, self.reading = st["next_ms"], st["reading"]

    def command(self, byte, now_ms):
        """A byte from the MCU; returns the bytes the chip answers with."""
        self.commands.append(byte)
        if byte in (0xEE, 0xCC):                    # start / calibration entry: "ready"
            self.started = True
            self.next_ms = now_ms + self.PERIOD_MS
            return b"\xbb"
        return b""

    def poll(self, now_ms, powered):
        """The frame due at this time, if any."""
        if not self.started or not powered or now_ms < self.next_ms:
            return b""
        self.next_ms = now_ms + self.PERIOD_MS
        return b"f " + self.reading + b"\r\n"


# ---- MCU peripherals ---------------------------------------------------------------------------------
RCU, PMU, FMC, FWDGT = 0x21000, 0x07000, 0x22000, 0x03000
SPI0, SPI1, SPI2 = 0x13000, 0x03800, 0x03C00
USART0, USART1, USART2 = 0x13800, 0x04400, 0x04800
ADC0, ADC1, ADC2 = 0x12400, 0x12800, 0x13C00
USBD = 0x05C00
WATCHDOG_MS = 19200                     # the bootloader's setting: IRC40K / 256, reload 3000 (12.8 .. 25.6 s)


class Peripherals:
    """The APB / AHB peripheral area 0x40000000..0x400FFFFF as a register file with a few live bits."""

    def __init__(self, machine):
        self.m = machine
        self.reg = {}                   # word offset -> value, for every register without behaviour
        self.gpio = Gpio()
        self.dmm = Dmm()
        self.adc_battery = 3300         # ADC0 inserted rank 0 (PC5): above the top threshold 3146 = full
        self.adc_drift = 2048           # rank 1 (PC3): the drift sensor at mid scale
        self.rx = {USART0: [], USART1: []}      # bytes waiting to be received
        self.tx = {USART0: bytearray(), USART1: bytearray()}
        self.usb_sof = False            # USBD_INTF shows a start of frame (while Machine runs the USB interrupt for it)
        self.kick_ms = 0                # firmware time of the last watchdog reload
        self.reset_request = False      # SYSRESETREQ written

    def get_state(self):
        return {"reg": dict(self.reg), "gpio": self.gpio.get_state(), "dmm": self.dmm.get_state(),
                "adc": (self.adc_battery, self.adc_drift), "rx": {k: list(v) for k, v in self.rx.items()},
                "tx": {k: bytes(v) for k, v in self.tx.items()}, "kick_ms": self.kick_ms}

    def set_state(self, st):
        self.reg = dict(st["reg"])
        self.gpio.set_state(st["gpio"])
        self.dmm.set_state(st["dmm"])
        self.adc_battery, self.adc_drift = st["adc"]
        self.rx = {k: list(v) for k, v in st["rx"].items()}
        self.tx = {k: bytearray(v) for k, v in st["tx"].items()}
        self.kick_ms = st["kick_ms"]
        self.usb_sof = self.reset_request = False

    # -- words ---------------------------------------------------------------------------------
    def read_word(self, off):
        reg = self.reg
        base = off & ~0x3FF
        if base in PORT_NAMES:
            return self.gpio.read(PORT_NAMES[base], off & 0x3FF)
        if off == RCU:                              # RCU_CTL: every "stable" bit follows its enable bit
            v = reg.get(off, 0x83)
            return v | (v & 0x15010001) << 1
        if off == RCU + 4:                          # RCU_CFG0: the clock switch status follows the switch
            v = reg.get(off, 0)
            return v & ~0xC | (v & 3) << 2
        if off == RCU + 0x24:                       # RCU_RSTSCK: IRC40K stable
            return reg.get(off, 0) | 2
        if off == PMU + 4:                          # PMU_CS: high-drive flags follow the PMU_CTL bits
            return reg.get(off, 0) & ~0x30000 | reg.get(PMU, 0) & 0x30000
        if off in (SPI0 + 8, SPI1 + 8, SPI2 + 8):   # SPI_STAT: receive buffer full, transmit buffer empty
            return 3
        if off in (SPI0 + 12, SPI1 + 12, SPI2 + 12):    # SPI_DATA: an erased flash
            return 0xFF
        if off in (USART0, USART1, USART2):         # USART_STAT: transmitter free, a byte if one waits
            return 0xC0 | (0x20 if self.rx.get(off) else 0)
        if off in (USART0 + 4, USART1 + 4):         # USART_DATA
            return self.rx[off - 4].pop(0) if self.rx[off - 4] else 0
        if off in (ADC0, ADC1, ADC2):               # ADC_STAT: every conversion has ended
            return 0x1E
        if off in (ADC0 + 8, ADC1 + 8, ADC2 + 8):   # ADC_CTL1: the calibration bits clear themselves
            return reg.get(off, 0) & ~0xC
        if off == ADC0 + 0x3C:
            return self.adc_battery
        if off == ADC0 + 0x40:
            return self.adc_drift
        if off == FMC + 0x0C:                       # FMC_STAT: never busy, no error
            return 0
        if off == USBD + 0x44:                      # USBD_INTF
            return 0x0200 if self.usb_sof else 0
        return reg.get(off, 0)

    def write_word(self, off, value):
        base = off & ~0x3FF
        if base in PORT_NAMES:
            self.gpio.write(PORT_NAMES[base], off & 0x3FF, value)
            return
        if off == FWDGT:
            if value == 0xAAAA:
                self.kick_ms = self.m.ms
            return
        if off in (USART0 + 4, USART1 + 4):
            self.tx[off - 4].append(value & 0xFF)
            if off == USART1 + 4:
                self.rx[USART1] += self.dmm.command(value & 0xFF, self.m.ms)
            return
        if off == FMC + 0x10:                       # FMC_CTL: page erase = PER (bit 1) + START (bit 6)
            if value & 0x42 == 0x42:
                self.m.erase_flash_page(self.reg.get(FMC + 0x14, 0))
            value &= ~0x40
        if off == USBD + 0x44:                      # USBD_INTF: flags are cleared by writing 0
            self.usb_sof = self.usb_sof and bool(value & 0x0200)
            return
        self.reg[off] = value

    # -- bus (any width, any alignment inside a word) ------------------------------------------------
    def read(self, off, size):
        word = self.read_word(off & ~3)
        return word >> 8 * (off & 3) & (1 << 8 * size) - 1

    def write(self, off, size, value):
        if size == 4 and not off & 3:
            self.write_word(off, value)
            return
        shift, mask = 8 * (off & 3), (1 << 8 * size) - 1
        base = off & ~0x3FF
        # a narrow write: merge into what the register holds (for write-only registers that is the value alone)
        old = 0 if base in PORT_NAMES and off & 0x3FF >= 0x10 or off & ~3 in (FWDGT, USART0 + 4, USART1 + 4) else \
            self.gpio.read(PORT_NAMES[base], off & 0x3FC) if base in PORT_NAMES else self.reg.get(off & ~3, 0)
        self.write_word(off & ~3, old & ~(mask << shift) | (value & mask) << shift)


class SystemControl:
    """0xE0000000..: SysTick, NVIC, SCB as plain registers; a write of SYSRESETREQ is noted."""

    def __init__(self, periph):
        self.p = periph
        self.reg = {}

    def read(self, off, size):
        return self.reg.get(off & ~3, 0) >> 8 * (off & 3) & (1 << 8 * size) - 1

    def write(self, off, size, value):
        shift, mask = 8 * (off & 3), (1 << 8 * size) - 1
        word = self.reg.get(off & ~3, 0) & ~(mask << shift) | (value & mask) << shift
        self.reg[off & ~3] = word
        if off & ~3 == 0xED0C and word >> 16 == 0x05FA and word & 4:      # AIRCR: SYSRESETREQ
            self.p.reset_request = True
