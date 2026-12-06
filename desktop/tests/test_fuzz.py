"""Fuzz: whatever a buggy caller does with the public API, the simulated scope never records a
crash, and nothing reaches it that is not in the table (analysis/desktop_app.md 5.1 - 5.4).

The check of "in the table" below is written out again here, by hand, from the table's data: it
does not call the validators or the gate, so a hole in those shows up as a difference."""
import dataclasses
import random
import re
import unittest

import helpers
from helpers import WAIT
from scopelink import LinkState, SimScope, SimTransport, gate, table
from scopelink.errors import GateError, ScopeLinkError
from scopelink.table import TABLE, build_query, build_set

DECODE_ARG = re.compile(
    r"RUN|HUNT|STOP|CH1|CH2|DIFF|TEST|LEARN|REBOOT|UPDATE( (1\d|[2-9]\d|1\d\d|2[0-3]\d|240))?|LOG (ON|OFF|CLEAR)"
    r"|FILTER (Any|RDM|Resp|NACK|Error|PID|UID|DMX|Disc)|PROTO (DMX|UART|LIN|I2C|SPI|CAN|WS2812|IR|Modbus|Meas|Math|FFT|Mask|Pulse)"
    r"|OPT [0-3]|GEN (DMX|RDM|INV|OFF)|BAUD (AUTO|9600|19200|38400|57600|115200|125000|250000|500000|1000000)"
    r"|FORMAT (8N1|8N2|8E1|8O1|7E1|7O1)I?"
    r"|THEme ([0-9]|1[0-5])|THEme (SAVE|DEL) [1-8]"
    r"|COLour ([3-9]|1[0-6]) [0-9A-F]{4}|KEY ([1-8]|1[0-8])|X [01]")       # no KEY 9: the System key
THEME_PUT = re.compile(r"THEme P [1-8] ([3-9]|1[0-5]) ((?:[0-9A-F]{4}){1,3})")     # 1 to 3 colours, all inside e..15
THEME_NAME = re.compile(r"THEme N [1-8] ([A-Za-z0-9.+-]+(?: [A-Za-z0-9.+-]+)*)")   # 1 to 15 characters
FLASH_READ = re.compile(r":MEMory\? F (0|[1-9]\d*) ([1-9]\d*)")       # `:MEMory? F <start> <count>`, decimal


# the sensors' words (docs/USING.md "Sensors"), written out here on their own, not taken from scopelink.sensors:
# a superset (the ranges of MVA and the 4-20 mA points are the firmware's to check), every value in one spelling
SENSOR_ARG = re.compile(r"SENsor (?:OFF|TC|CLAMP|SCALE|RTD|DB|LOOP|TYPE [KJTEN]|CJ (?:[0-9]|[1-4][0-9]|50)|UNIT [CFK]|PT 1000?"
                        r"|REF (?:600|50|75|8|4|V)|ALARM (?:OFF|ABOVE|BELOW|OUTSIDE)|SCOPE (?:ON|OFF)|SU [A-Za-z0-9.+-]{1,4}"
                        r"|(?:M|B|HI|LO) -?\d{1,9}(?:\.\d{1,6})?|MVA \d{1,5}(?:\.\d{1,3})?|MA(?:0|100) \d{1,2}(?:\.\d{1,3})?)")


def listed(packet):
    """Is this exact packet one the table allows? (independent of the validators and the gate)"""
    try:
        text = packet.decode("ascii")
    except UnicodeDecodeError:
        return False
    if text in (":DECode? M", ":DECode? L", ":DECode? T", ":DECode? S", ":DECode? C", ":DECode? R"):   # the queries with
        return True                                                # a text: these spellings only, and R with a list:
    if text in tuple(":DECode? R " + name for name in ("TRIGGER", "CH", "HORIZONTAL", "MEASURE", "ITEMS", "MULTIMETER",
                                                       "SAVE", "REFERENCES", "SYSTEM", "ABOUT", "DECODE", "METER")):
        return True
    flash = FLASH_READ.fullmatch(text)                             # the backup's flash read: 1 to 32768 bytes of 512 KB
    if flash:
        start, count = int(flash.group(1)), int(flash.group(2))
        return 1 <= count <= 32768 and start + count <= 0x80000
    if " " in text:
        path, _, arg = text.partition(" ")
        kind = "set"
    elif text.endswith("?"):
        path, kind, arg = text[:-1], "query", None
    else:
        path, kind, arg = text, "set", None
    e = TABLE.get(path)
    if e is None:
        return False
    if kind == "query":
        return e.can_query
    if not e.can_set:
        return False
    if arg is None or e.arg is None:
        return arg is None and e.arg is None                       # only *RST goes without an argument
    v = e.arg
    if isinstance(v, (table.Keywords, table.Timebase)):
        return arg in v.choices
    if isinstance(v, table.Volts):                                 # plain volts, one spelling per value
        return (bool(re.fullmatch(r"-?(0|[1-9]\d*)(\.\d{0,5}[1-9])?V", arg)) and arg != "-0V"
                and v.lo <= float(arg[:-1]) <= v.hi)
    if isinstance(v, table.Number):                                # exactly the printf form of the entry
        return (bool(re.fullmatch(r"-?\d+\.\d+(e[+-]\d\d)?", arg)) and v.lo <= float(arg) <= v.hi
                and arg == v.fmt % float(arg))
    if isinstance(v, table.Load):
        return arg == "INF" or (bool(re.fullmatch(r"[1-9]\d*", arg)) and 1 <= int(arg) <= 10000)
    if isinstance(v, table.DecodeArg):
        put, name = THEME_PUT.fullmatch(arg), THEME_NAME.fullmatch(arg)
        if put:
            return int(put.group(1)) + len(put.group(2)) // 4 <= 16
        if name:
            return len(name.group(1)) <= 15
        if SENSOR_ARG.fullmatch(arg):
            return len(arg.split(" ")[-1]) <= 13
        return bool(DECODE_ARG.fullmatch(arg))
    return False


BAD_PATHS = [
    ":MEAS", ":MEASurement", ":MEASurement:CH1", ":TRIGger", ":TRIG", ":CH1", ":CH2", ":CH3:SCALe", ":DATa", ":DATa:WAVe",
    ":DATa:WAVe:SCReen", ":HORizontal", ":HOR", ":ACQuire", ":SHUTdown", ":DISPlay", ":TRIGger:SINGle",
    ":TRIGger:SINGle:SWEep", ":TRIGger:SINGle:EDGe", ":SECurity", ":SEC", ":SERial", ":VIDEO", ":VOLFULL", ":Selfcorrec",
    ":S", ":AUT", ":AUTocalibration", ":DOWNload", ":DOWNload:TXT", ":DOWNload:STARt", ":INTernal:SOFTWARERESET",
    ":INTernal", ":PRACTISE", ":PRACTISE:BEEP", ":PRACTISE:DMMCAL", ":PRACTISE:ADCTest", ":PRACTISE:CRC", ":PRACTISE:TXT",
    ":PRACTISE:KEY", ":PRACTISE:BNESS", ":PRACTISE:LANGE", "end", "*ODN", "*RST?", "*IDN?", "#", "", " ", "STARTCLCS", "DMM",
    "CLCG", ":DMM", ":DMM:RANGe", ":FUNC", ":CHAN", ":CH1:SCALe 1V", ":RUNNing RUN", ":DECode UPDATE", ":DECode?",
    ":MEMory?", ":SNAP?", None, 5, 1.5, True, b":CH1:SCALe", (":CH1:SCALe",), ":CH1:SCALe\n", ":CH1:SCALe;*RST",
]
NEAR_MISSES = [
    "U", "UP", "UPD", "UPDATE ", "UPDATE 5", "UPDATE 9", "UPDATE 241", "UPDATE 999", "UPDATE 045", "UPDATE  45",
    "UPDATE 45 ", "UPDATE x", "UPDATE -45", "UPDATE 4.5", "update", "Update", "uPDATE", "UPGRADE", "UPDATES", "UNDO", "UART",
    "UID", "RE", "REB", "REBOOT ", " REBOOT", "REBOOT 1", "REBOOT NOW", "RESET", "RESTART", "RELOAD", "reboot", "Reboot",
    "R", "RU", "RUNN", "run", "Run", "RDM", "G", "GE", "GEN", "GEN ", "GEN ON", "GEN dmx", "GEN DMX ", "GENERATE", "GO",
    "gen dmx", "H", "HUNTING", "hunt", "HALT", "S", "ST", "START", "SPI", "stop", "C", "CH", "CH3", "CH12", "ch1", "CAN",
    "D", "DIF", "DIFFS", "DMX", "diff", "T", "TEST ", "TRIG", "test", "L", "LOG", "LOG  ON", "LOG on", "LOG 1", "LOGON",
    "LIN", "LEARNED", "learn", "F", "FILTER", "FILTER nack", "FILTER NAK", "FILTER  NACK", "FORMAT", "FORMAT 8n1",
    "FORMAT 9N1", "FORMAT 8N1X", "FFT", "P", "PROTO", "PROTO uart", "PROTO RS485", "PROTO  UART", "PID", "O", "OPT",
    "OPT 4", "OPT 9", "OPT -1", "OPT 01", "OFF", "ON", "B", "BAUD", "BAUD 1200", "BAUD auto", "BAUD 9600 ", "BAUD 0",
    "1", "0", "?", "RUN;REBOOT", "RUN\nUPDATE", "RUN#", "RUN UPDATE", "STOP REBOOT", "HUNT;UPDATE 10",
    "KEY 9", "KEY 09", "KEY 009", "KEY 0", "KEY 19", "KEY 90", "KEY 01", "KEY", "KEY ", "KEY 1 ", "KEY  1", "key 9",
    "key 18", "Key 1", "KEYS 1", "KEYSET 9", "KEY 9;KEY 1", "KEY 1.0", "KEY -9", "K", "KE", "THEme", "THEme 16", "THEme 01",
    "THEME 1", "THE 1", "theme 1", "THEme 1 ", "THEme  1", "COLour", "COLour 5", "COLour 2 F800", "COLour 17 F800",
    "COLour 5 f800", "COLour 5 F80", "COLour 5 F8000", "COLour 05 F800", "COLOUR 5 F800", "COL 5 F800", "COLour 5  F800",
    "GEN INVERT", "GEN inv", "INV", "both", "BOTH ", "BOT", "W", "W 0 100",
    "THEme P 1 3 f800", "THEme P 1 3 0000111122223333", "THEme P 1 14 000011112222", "THEme PUT 1 3 F800",
    "THEme N 1 Bob's", "THEme N 1 1234567890123456", "THEme NAME 1 x", "THEme N 9 x", "THEme SAVE 9", "THEme DEL 0",
    "THEme DEL 1 ", "THEme S 1",
]
JUNK = [None, True, False, 0, -1, 1, 7, 11, 13, 19, 55, 10 ** 9, -10 ** 9, 0.005, 1e-9, 1e9, float("nan"), float("inf"),
        float("-inf"), "", " ", "#", ";", "\n", "\r\n", "\0", "ON;:SECurity ON", "1#", "ON\n:SERial x", "1e", "0x10",
        "1_000", "++1", "--", "5mV", "200MV", "1G", "20", "0.5ms", "3ms", "2000s", "A", "X", "µ", "{", "~", b"ON", ["ON"],
        {"a": 1}, object(), "ON" * 30, "9" * 40]


def mutate_path(rng, path):
    return rng.choice([
        path.lower(), path.upper(), path.swapcase(), path[:-1], path + "?", path + " ", " " + path, path + ":X",
        path[1:], path + ";*RST", path + "#", path + "\n", path.replace("1", "4"), path.replace(":", "::", 1),
        path.rsplit(":", 1)[0], re.sub(r"[a-z]", "", path), path + " 1", path.replace("e", "E", 1), "*" + path[1:],
    ])


def mutate_value(rng, value):
    if isinstance(value, str) and value:
        return rng.choice([value.lower(), value.upper(), value.swapcase(), value + " ", " " + value, value + ";",
                           value[:1], value[:2], value[:-1], value + "X", value + "#", value * 2, value + "\n",
                           value.replace(" ", "  "), value + " 1"])
    if isinstance(value, (int, float)):
        return rng.choice([value * 1e9, -abs(value) * 1e9 - 1e9, str(value) + "x", str(value) + ";", float("nan")])
    return rng.choice(JUNK)


class PublicApi(helpers.LinkCase):
    CALLS = 2500

    def run_fuzz(self, firmware, seed):
        rng = random.Random(seed)
        sim = SimScope(firmware=firmware)
        sim.hunt_seconds = 0.005
        link, sim = self.make(sim, time_scale=0.002, text_gap=0.002, min_gap=0.0, drain_quiet=0.0)
        gate_packets = len(sim.received)
        paths = list(TABLE)
        refused = sent_ok = gen_sent = 0
        for _ in range(self.CALLS):
            # a path: right, slightly wrong, or one that must never be sent
            roll = rng.random()
            path = rng.choice(paths)
            entry = TABLE[path]
            if roll < 0.25:
                path = mutate_path(rng, path)
            elif roll < 0.40:
                path = rng.choice(BAD_PATHS)
            # a value: right, slightly wrong, a near-miss decoder word, or junk
            roll = rng.random()
            samples = table.sample_arguments(entry) if entry.can_set else [None]
            value = rng.choice(samples)
            if roll < 0.30:
                value = mutate_value(rng, value)
            elif roll < 0.45:
                value = rng.choice(NEAR_MISSES)
            elif roll < 0.55:
                value = rng.choice(JUNK)
            confirmed = rng.random() < 0.5
            action = rng.choice(("set", "set", "query", "poll"))
            try:
                # this run must not really restart the scope: a correct UPDATE / REBOOT stays unconfirmed
                if action == "set" and confirmed and build_set(path, value).final:
                    confirmed = False
            except ScopeLinkError:
                pass
            try:
                if action == "set":
                    future = link.set(path, value, confirmed=confirmed)
                elif action == "query":
                    future = link.query(path)
                else:
                    link.poll(path, 0.0, lambda *a: None).cancel()
                    continue
            except ScopeLinkError:
                refused += 1
                continue
            try:
                future.result(WAIT)
                sent_ok += 1
                if action == "set" and path == ":DECode" and str(value).startswith("GEN"):
                    gen_sent += 1
            except ScopeLinkError:
                pass
        self.assertEqual(sim.crashes, [])
        self.assertEqual(sim.rejected, [b":DECode?"] if firmware == "stock" else [])    # stock: the identity gate
        unlisted = [p for p in sim.received if not listed(p)]
        self.assertEqual(unlisted, [])
        self.assertEqual((sim.updates_armed, sim.reboots), (0, 0))
        self.assertNotIn(9, sim.keys)                                      # the System key was never pressed
        self.assertFalse([p for p in sim.received if p.upper().startswith(b":DECODE KEY") and p.split()[-1] == b"9"])
        if firmware == "patched":
            self.assertEqual(sim.gen_changes, gen_sent)
        self.assertEqual(link.state, LinkState.CONNECTED)
        self.assertGreater(refused, self.CALLS // 5)                       # the fuzz did try bad things ...
        self.assertGreater(len(sim.received) - gate_packets, 300)          # ... and good ones did go out
        self.assertGreater(sent_ok, 200)

    def test_patched(self):
        for seed in (1, 2):
            self.run_fuzz("patched", seed)

    def test_safe_mode(self):
        self.run_fuzz("safe", 3)

    def test_stock(self):
        self.run_fuzz("stock", 4)

    def test_near_miss_decode_words_one_by_one(self):
        """Each near-miss, confirmed or not, is refused before the queue; the scope sees none of them."""
        link, sim = self.make()
        before = list(sim.received)
        for word in NEAR_MISSES:
            for confirmed in (False, True):
                with self.assertRaises(ScopeLinkError, msg=repr(word)):
                    link.set(":DECode", word, confirmed=confirmed)
                with self.assertRaises(ScopeLinkError, msg=repr(word)):
                    link.set(":MEMory", word, confirmed=confirmed)
        self.assertEqual(sim.received, before)
        self.assertEqual((sim.updates_armed, sim.reboots, sim.gen_changes), (0, 0, 0))
        self.assertEqual((sim.keys, sim.palette, sim.dec["theme"], sim.dec["mem_both"]), ([], {}, 0, False))


class GateAgainstSimulator(unittest.TestCase):
    """Mutated packets straight at the gate and at a transport: whatever gets through must be in
    the table, and the simulator (written from scpi.md, not from the table) must not mind it."""

    def packets(self):
        for start, count in ((0, 32768), (491520, 32768), (524287, 1), (100000, 999)):     # the flash read (the backup's)
            yield table.build_flash_read(start, count).data
        for path, e in TABLE.items():
            for text in table.query_arguments(e):
                yield build_query(path, text).data
            if e.can_set:
                for a in table.sample_arguments(e):
                    yield build_set(path, a).data

    def mutations(self, rng, data):
        alphabet = b":*? #;\r\n\0ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.+-,_{}~\xb5"
        i = rng.randrange(len(data) + 1)
        c = bytes([rng.choice(alphabet)])
        yield data[:i] + c + data[i:]                                   # insert
        yield data[:i] + c + data[i + 1:]                               # replace
        yield data[:i] + data[i + 1:]                                   # delete
        yield data.upper()
        yield data.lower()
        yield data.swapcase()
        yield data + b"?"
        yield data.rstrip(b"?")
        yield data.split(b" ")[0]
        yield data.split(b" ")[0] + b"?"
        yield data.rsplit(b":", 1)[0] + b"?"
        yield data.rsplit(b":", 1)[0] + b" ON"
        yield data + b" 1"
        yield data + b";" + data
        yield data[:rng.randrange(len(data) + 1)]

    def test_what_passes_the_gate_is_listed_and_harmless(self):
        rng = random.Random(7)
        sims = {fw: SimScope(firmware=fw) for fw in ("patched", "safe", "stock")}
        originals = list(self.packets())
        tried = passed = 0
        for _ in range(12):
            for data in originals:
                for candidate in self.mutations(rng, data):
                    tried += 1
                    try:
                        gate.check(candidate)
                    except GateError:
                        self.assertFalse(listed(candidate), candidate)   # the gate is not stricter than the table
                        continue
                    passed += 1
                    self.assertTrue(listed(candidate), candidate)
                    for fw in sims:
                        if sims[fw].gone:                                # a correct UPDATE / REBOOT took it away
                            sims[fw] = SimScope(firmware=fw)
                        sims[fw].feed(candidate)
                        sims[fw].take()
                        self.assertEqual(sims[fw].crashes, [], (fw, candidate))
                    self.assertEqual(sims["patched"].rejected, [], candidate)
        self.assertGreater(tried, 50000)
        self.assertGreater(passed, 1000)
        self.assertGreater(tried - passed, 20000)

    def test_a_transport_writes_nothing_else(self):
        rng = random.Random(8)
        sim = SimScope()
        transport = SimTransport(sim)
        good = build_query(":MODel")
        for data in self.packets():
            for candidate in self.mutations(rng, data):
                if sim.gone:
                    sim = SimScope()
                    transport = SimTransport(sim)
                for attempt in (candidate, candidate.decode("latin-1"), bytearray(candidate)):
                    with self.assertRaises(GateError):                   # raw bytes and strings: never
                        transport.write(attempt)
                try:
                    transport.write(dataclasses.replace(good, data=candidate))
                except GateError:
                    continue
                self.assertTrue(listed(candidate), candidate)
                self.assertEqual(sim.crashes, [], candidate)
        self.assertEqual(sim.crashes, [])


if __name__ == "__main__":
    unittest.main()
