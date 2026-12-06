#!/usr/bin/env python3
"""Self-test of the colour themes: themes/*.json, tools/theme_apply.py and the presets inside
tools/theme_editor.html.

    python -B tools/test_theme.py        prints `all passed`, or the failures (exit 1)

Standard library only. It talks to no USB device: the --send flow runs against a stand-in scope
on a fake clock, and scope_usb / pyusb are never imported.
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import traceback

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
THEMES = os.path.join(ROOT, "themes")
EDITOR = os.path.join(TOOLS, "theme_editor.html")
sys.path.insert(0, TOOLS)
import theme_apply as ta  # noqa: E402

USB_MODULES = {"usb", "libusb_package", "scope_usb"} & set(sys.modules)   # must be none: lazy imports

# name -> file, in the order of the editor's Presets menu (Stock, the four favourites, the rest)
PRESETS = [
    ("Stock", "stock.json"), ("Matrix", "matrix.json"), ("Synthwave", "synthwave.json"),
    ("Vaporwave", "vaporwave.json"), ("Game Boy", "game-boy.json"), ("Graphite", "graphite.json"),
    ("Midnight", "midnight.json"), ("Ember", "ember.json"), ("Signal", "signal.json"),
    ("High contrast", "high-contrast.json"), ("Amber terminal", "amber-terminal.json"),
    ("Ice", "ice.json"), ("Lava", "lava.json"), ("Cyberpunk", "cyberpunk.json"), ("Royal", "royal.json"),
]
# the palette measured on the device (analysis/NOTES.md), index 3..15, and its RGB565 values
STOCK = ["#384060", "#101418", "#F8E400", "#68C4F0", "#00FC00", "#C8D0D8", "#F81C00", "#484C48",
         "#203038", "#708488", "#F87C20", "#10F8F0", "#B83CB8"]
STOCK_565 = "3A0C 10A3 FF20 6E3E 07E0 CE9B F8E0 4A69 2187 7431 FBE4 17DE B9F7".split()
MIN_BUILD = 28859066                    # the first firmware build that knows :DECode COLour
STATUS_HEAD = (b"# proto=DMX status=ok spb=4.00 events=37 packets=2 hunt=off tries=1 logged=0 rate=1000000 "
               b"up=123456 src=CH1 pol=norm warn=0 build=")
STATUS = STATUS_HEAD + b"28859066\n"    # the oldest build that may get a theme


def check(cond, what):
    if not cond:
        raise AssertionError(what)


def raises(exc, fn, *args, **kw):
    try:
        fn(*args, **kw)
    except exc as e:
        return e
    raise AssertionError(f"{fn.__name__}{args!r} did not raise {exc.__name__}")


@contextlib.contextmanager
def captured():
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        yield out, err


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def theme_text(**changes):
    """A valid theme file as text; `changes` replace or (value ...) remove top-level entries."""
    data = {"format": "hds2202s-theme", "version": 1, "name": "Test", "author": "",
            "colours": {str(n): c for n, c in zip(range(3, 16), STOCK)}}
    for key, value in changes.items():
        if value is ...:
            del data[key]
        else:
            data[key] = value
    return json.dumps(data)


def colours_with(**changes):
    """The colours object of theme_text() with entries replaced (k3="#123456") or removed (k3=...)."""
    cols = {str(n): c for n, c in zip(range(3, 16), STOCK)}
    for key, value in changes.items():
        if value is ...:
            del cols[key[1:]]
        else:
            cols[key[1:]] = value
    return cols


def shown(value):
    """How the scope shows an RGB565 value: r5 << 3, g6 << 2, b5 << 3."""
    return f"#{(value >> 11) << 3:02X}{((value >> 5) & 63) << 2:02X}{(value & 31) << 3:02X}"


class Clock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, seconds):
        check(seconds >= 0, f"sleep({seconds})")
        self.now += seconds


class FakeScope:
    """Stand-in for scope_usb.Scope: records what goes out and when (on the fake clock)."""

    def __init__(self, clock, reply=STATUS, error=None):
        self.clock, self.reply, self.error, self.sent = clock, reply, error, []

    def query_text(self, cmd, gap_ms=300):
        self.sent.append((self.clock.now, cmd))
        if self.error:
            raise self.error
        return self.reply

    def send(self, cmd):
        self.sent.append((self.clock.now, cmd))


# ---------------------------------------------------------------------------------- the files

def test_theme_files():
    files = sorted(n for n in os.listdir(THEMES) if n.endswith(".json"))
    check(files == sorted(f for _, f in PRESETS), f"themes/ holds {files}")
    others = sorted(n for n in os.listdir(THEMES) if not n.endswith(".json"))
    check(others == ["README.md", "all_themes.png", "previews"], f"themes/ also holds {others}")
    shots = sorted(os.listdir(os.path.join(THEMES, "previews")))       # one picture per theme, as the README shows
    check(shots == sorted(f[:-5] + ".png" for _, f in PRESETS), f"themes/previews/ holds {shots}")
    readme = read(os.path.join(THEMES, "README.md"))
    for _, fname in PRESETS:
        check(f"]({fname})" in readme and f"](previews/{fname[:-5]}.png)" in readme, f"themes/README.md: {fname}")
    for name, fname in PRESETS:
        text = read(os.path.join(THEMES, fname))
        theme = ta.parse_theme(text)                        # the strict check of theme_apply.py
        raw = json.loads(text)
        check(list(raw) == ["format", "version", "name", "author", "colours"], f"{fname}: entries {list(raw)}")
        check(raw["format"] == "hds2202s-theme" and raw["version"] == 1, f"{fname}: format / version")
        check(raw["name"] == name == theme["name"], f"{fname}: name {raw['name']!r}")
        check(raw["author"] == "" == theme["author"], f"{fname}: author {raw['author']!r}")
        check(fname == name.lower().replace(" ", "-") + ".json", f"{fname}: file name for {name!r}")
        check(list(raw["colours"]) == [str(n) for n in range(3, 16)], f"{fname}: keys {list(raw['colours'])}")
        for key, colour in raw["colours"].items():
            check(re.fullmatch(r"#[0-9A-F]{6}", colour), f"{fname}: colour {key} = {colour!r}")
        check(theme["colours"] == {int(k): v for k, v in raw["colours"].items()}, f"{fname}: parsed colours")
        check(len(ta.command_lines(theme)) == 13, f"{fname}: thirteen commands")


def test_stock_theme():
    theme = ta.load_theme(os.path.join(THEMES, "stock.json"))
    check([theme["colours"][n] for n in range(3, 16)] == STOCK, "stock colours as measured on the device")
    values = [f"{ta.rgb565(theme['colours'][n]):04X}" for n in range(3, 16)]
    check(values == STOCK_565, f"stock RGB565 values {values}")
    # measured colours are what the scope shows for its own values: the round trip is exact
    check([shown(int(v, 16)) for v in STOCK_565] == STOCK, "stock colours survive RGB565")


def test_firmware_palettes():
    """fw/theme.c's built-in themes are these files, converted, in this order, under these names (the scope's
    Theme row). The firmware has the values written out; a preset changed in a file must change there too."""
    files = [("Stock", "stock.json"), ("Matrix", "matrix.json"), ("Synthwave", "synthwave.json"),
             ("Vaporwave", "vaporwave.json"), ("Game Boy", "game-boy.json"), ("Amber", "amber-terminal.json"),
             ("Ice", "ice.json"), ("High contrast", "high-contrast.json")]
    src = read(os.path.join(ROOT, "fw", "theme.c"))
    table = re.search(r"PALETTE\[THEME_BUILTIN\]\[13\] = \{(.*?)\n\};", src, re.S)
    check(table is not None, "fw/theme.c: the PALETTE[THEME_BUILTIN][13] table")
    if not table:
        return
    rows = [[int(v, 16) for v in re.findall(r"0x([0-9A-Fa-f]{4})", row)] for row in re.findall(r"\{([^{}]*)\}", table.group(1))]
    names = re.search(r"name\[THEME_BUILTIN\] = \{([^}]*)\}", src)
    check(names is not None and re.findall(r'"([^"]*)"', names.group(1)) == [n for n, _ in files], "fw/theme.c: the names of the built-in themes")
    check(len(rows) == len(files), f"fw/theme.c: {len(rows)} palettes, expected {len(files)}")
    for (name, fname), row in zip(files, rows):
        theme = ta.load_theme(os.path.join(THEMES, fname))
        check(row == [ta.rgb565(theme["colours"][n]) for n in range(3, 16)], f"fw/theme.c: the palette of {name} is not {fname}")


# --------------------------------------------------------------------------------- conversion

def test_rgb565():
    for colour, value in (("#FFFFFF", 0xFFFF), ("#384060", 0x3A0C), ("#101418", 0x10A3), ("#F8E400", 0xFF20),
                          ("#68C4F0", 0x6E3E), ("#000000", 0x0000), ("#F8FCF8", 0xFFFF), ("#FF0000", 0xF800),
                          ("#00FF00", 0x07E0), ("#0000FF", 0x001F), ("#070307", 0x0000), ("#080408", 0x0821)):
        check(ta.rgb565(colour) == value, f"{colour} -> {ta.rgb565(colour):04X}, expected {value:04X}")
    check(ta.rgb565("#f8e400") == 0xFF20, "lower-case hex digits are the same colour")
    check(shown(ta.rgb565("#FFFFFF")) == "#F8FCF8", "white reads back as #F8FCF8")
    for bad in ("F8E400", "#F8E40", "#F8E4000", "#F8E40G", "#FFF", "", " #F8E400", "#F8E400 ", "0xF8E400",
                "#F8E4\u0660\u0660", None, 0xF8E400, ["#F8E400"]):
        raises(ta.ThemeError, ta.rgb565, bad)


def test_command_lines():
    theme = ta.parse_theme(theme_text())
    lines = ta.command_lines(theme)
    check(lines == [f":DECode COLour {n} {v}" for n, v in zip(range(3, 16), STOCK_565)], lines)
    check(lines[0] == ":DECode COLour 3 3A0C" and lines[12] == ":DECode COLour 15 B9F7", lines)
    for line in lines:
        check(re.fullmatch(r":DECode COLour (?:[3-9]|1[0-5]) [0-9A-F]{4}", line), line)
    white = ta.parse_theme(theme_text(colours=colours_with(k5="#ffffff", k15="#000000")))
    lines = ta.command_lines(white)
    check(lines[2] == ":DECode COLour 5 FFFF" and lines[12] == ":DECode COLour 15 0000", lines)


# --------------------------------------------------------------------------------- validation

def test_valid_variants():
    theme = ta.parse_theme(theme_text(name="  Night shift  ", author="someone"))
    check(theme["name"] == "Night shift" and theme["author"] == "someone", theme)
    check(set(theme["colours"]) == set(range(3, 16)), theme["colours"])
    theme = ta.parse_theme(theme_text(author=...))                       # the author may be left out
    check(theme["author"] == "", theme)
    joined = "a" + chr(0x200D) + "b"                                     # 60 characters, not 60 bytes
    theme = ta.parse_theme(theme_text(name=chr(0x1F39B) * 60, author=joined))
    check(len(theme["name"]) == 60 and theme["author"] == joined, theme)
    theme = ta.parse_theme("\ufeff" + theme_text(colours=colours_with(k3="#abcdef")))   # BOM, lower case
    check(theme["colours"][3] == "#ABCDEF", theme["colours"][3])
    theme = ta.parse_theme(theme_text(name="Bl\u00e5b\u00e6r \u2603"))   # any printable text
    check(theme["name"] == "Bl\u00e5b\u00e6r \u2603", theme["name"])


def test_wrong_files_refused():
    bad = {
        "not JSON": "colours: 3 = #384060",
        "empty": "",
        "a list": json.dumps([theme_text()]),
        "a string": json.dumps("hds2202s-theme"),
        "another format": theme_text(format="hds2202s-themes"),
        "no format": theme_text(format=...),
        "format not text": theme_text(format=1),
        "version 2": theme_text(version=2),
        "version as text": theme_text(version="1"),
        "version true": theme_text(version=True),
        "version 1.5": theme_text(version=1.5),
        "no version": theme_text(version=...),
        "no name": theme_text(name=...),
        "name not text": theme_text(name=7),
        "empty name": theme_text(name="   "),
        "name too long": theme_text(name="x" * 61),
        "name with a line break": theme_text(name="a\nb"),
        "author not text": theme_text(author=None),
        "author too long": theme_text(author="y" * 61),
        "unknown entry": theme_text(colors={}),
        "no colours": theme_text(colours=...),
        "colours a list": theme_text(colours=STOCK),
        "colour 15 missing": theme_text(colours=colours_with(k15=...)),
        "colour 3 missing": theme_text(colours=colours_with(k3=...)),
        "colour 16": theme_text(colours=colours_with(k16="#000000")),
        "colour 2": theme_text(colours=colours_with(k2="#000000")),
        "colour 0": theme_text(colours=colours_with(k0="#000000")),
        "key 03": theme_text(colours=colours_with(k3=..., k03="#384060")),
        "key c3": theme_text(colours=colours_with(k3=..., kc3="#384060")),
        "no hash": theme_text(colours=colours_with(k4="101418")),
        "five digits": theme_text(colours=colours_with(k4="#10141")),
        "seven digits": theme_text(colours=colours_with(k4="#1014180")),
        "three digits": theme_text(colours=colours_with(k4="#FFF")),
        "not hex": theme_text(colours=colours_with(k4="#10141G")),
        "a number": theme_text(colours=colours_with(k4=0x101418)),
        "RGB565 instead of a colour": theme_text(colours=colours_with(k4="10A3")),
        "a colour name": theme_text(colours=colours_with(k4="black")),
        "null": theme_text(colours=colours_with(k4=None)),
        "duplicate key": theme_text().replace('"colours": {', '"colours": {"3": "#000000", ', 1),
        "duplicate entry": theme_text().replace('"version": 1', '"version": 1, "version": 1', 1),
        "NaN": theme_text().replace('"version": 1', '"version": NaN', 1),
    }
    check('"3": "#000000", "3":' in bad["duplicate key"], "the duplicate-key case is built as meant")
    for what, text in bad.items():
        e = raises(ta.ThemeError, ta.parse_theme, text)
        check(str(e).strip(), f"{what}: an error without a message")
    e = raises(ta.ThemeError, ta.parse_theme, theme_text(colours=colours_with(k9="#12345")))
    check("9" in str(e) and "#12345" in str(e), f"the message names the entry and the value: {e}")
    with tempfile.TemporaryDirectory() as tmp:
        raises(ta.ThemeError, ta.load_theme, os.path.join(tmp, "missing.json"))
        path = os.path.join(tmp, "latin1.json")
        with open(path, "wb") as f:
            f.write(theme_text(name="Bl@").encode("ascii").replace(b"@", b"\xe5"))    # Latin-1, not UTF-8
        raises(ta.ThemeError, ta.load_theme, path)
        with open(path, "wb") as f:
            f.write(b"\xef\xbb\xbf" + theme_text(name="Bl@").encode("ascii").replace(b"@", b"\xc3\xa5"))
        check(ta.load_theme(path)["name"] == "Bl\u00e5", "UTF-8 with a byte order mark is fine")


# ------------------------------------------------------------------------------- command line

def run(*argv, **kw):
    with captured() as (out, err):
        try:
            code = ta.main(list(argv), **kw)
        except SystemExit as e:                # argparse: usage errors
            code = e.code
    return code, out.getvalue(), err.getvalue()


def test_print_is_the_default():
    def no_scope():
        raise AssertionError("printing must not open the scope")

    code, out, err = run(os.path.join(THEMES, "matrix.json"), scope_factory=no_scope)
    theme = ta.load_theme(os.path.join(THEMES, "matrix.json"))
    check(code == 0 and err == "", f"{code} {err!r}")
    check(out.splitlines() == ta.command_lines(theme) and len(out.splitlines()) == 13, out)
    check(out.splitlines()[0] == ":DECode COLour 3 09C2", out.splitlines()[0])       # #0B3B17
    check(not {"usb", "libusb_package", "scope_usb"} & set(sys.modules) and not USB_MODULES,
          "printing must not import the USB modules")


def test_wrong_file_on_the_command_line():
    calls = []
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "bad.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(theme_text(colours=colours_with(k7="#00FC0")))
        for argv in ((path,), (path, "--send"), (os.path.join(tmp, "none.json"), "--send")):
            code, out, err = run(*argv, scope_factory=lambda: calls.append(1))
            check(code == 1 and out == "" and err.strip(), f"{argv}: {code} {out!r} {err!r}")
    check(calls == [], "a refused file must not open the scope")
    code, out, err = run()
    check(code not in (0, None) and out == "", f"no file given: {code} {out!r}")


def test_send():
    theme = ta.load_theme(os.path.join(THEMES, "stock.json"))
    lines = ta.command_lines(theme)
    clock = Clock()
    scope = FakeScope(clock)
    code, out, err = run(os.path.join(THEMES, "stock.json"), "--send", scope_factory=lambda: scope,
                         sleep=clock.sleep)
    check(code == 0, f"{code} {out!r} {err!r}")
    check([cmd for _, cmd in scope.sent] == [":DECode?"] + lines, scope.sent)
    times = [t for t, _ in scope.sent]
    gaps = [b - a for a, b in zip(times, times[1:])]
    check(len(gaps) == 13 and min(gaps) >= 0.02, f"at least 20 ms between packets: {gaps}")
    check("28859066" in out and "13" in out, out)                         # says what it did
    for _, cmd in scope.sent:
        check("\n" not in cmd and len(cmd.encode("ascii")) <= 64, f"one command per packet: {cmd!r}")


def test_send_needs_the_patched_firmware():
    path = os.path.join(THEMES, "stock.json")
    replies = (b"", b"1.000e-03\n", b"# safe mode: patch off until power-off\n", b"rebuild=5\nbuild 7\n",
               b"\xff\xfe\x00")
    for reply in replies:
        clock = Clock()
        scope = FakeScope(clock, reply=reply)
        code, out, err = run(path, "--send", scope_factory=lambda: scope, sleep=clock.sleep)
        check(code == 1 and [c for _, c in scope.sent] == [":DECode?"], f"{reply!r}: {code} {scope.sent}")
        check("build=" in err, f"{reply!r}: {err!r}")
    clock = Clock()
    scope = FakeScope(clock, error=OSError("timeout"))                    # pyusb's USBError is an OSError
    code, out, err = run(path, "--send", scope_factory=lambda: scope, sleep=clock.sleep)
    check(code == 1 and [c for _, c in scope.sent] == [":DECode?"] and err.strip(), f"{code} {scope.sent} {err!r}")
    # the status line may come second, and safe mode reports build= too
    for reply in (b"note\n" + STATUS, b"# safe mode: patch off until power-off build=28859066\n"):
        clock = Clock()
        scope = FakeScope(clock, reply=reply)
        code, out, err = run(path, "--send", scope_factory=lambda: scope, sleep=clock.sleep)
        check(code == 0 and len(scope.sent) == 14, f"{reply!r}: {code} {scope.sent}")


def test_send_needs_a_build_with_the_colour_command():
    path = os.path.join(THEMES, "stock.json")
    check(ta.MIN_BUILD == MIN_BUILD, f"the oldest build that takes colours is {MIN_BUILD}, not {ta.MIN_BUILD}")
    older = (STATUS_HEAD + b"28859065\n", STATUS_HEAD + b"28856937\n", STATUS_HEAD + b"1\n",
             b"# safe mode: patch off until power-off build=28771234\n",
             STATUS_HEAD + b"28856937\npacket text build=28859066\n")      # the first build= line is the status
    for reply in older:
        clock = Clock()
        scope = FakeScope(clock, reply=reply)
        code, out, err = run(path, "--send", scope_factory=lambda: scope, sleep=clock.sleep)
        check(code == 1 and out == "" and [c for _, c in scope.sent] == [":DECode?"],
              f"{reply!r}: {code} {out!r} {scope.sent}")
        found = re.search(rb"build=(\d+)", reply).group(1).decode()
        check(found in err and str(MIN_BUILD) in err and "nothing sent" in err, f"{reply!r}: {err!r}")
    for build in (MIN_BUILD, MIN_BUILD + 1, 30000000, 100000000):
        clock = Clock()
        scope = FakeScope(clock, reply=STATUS_HEAD + str(build).encode() + b"\n")
        code, out, err = run(path, "--send", scope_factory=lambda: scope, sleep=clock.sleep)
        check(code == 0 and len(scope.sent) == 14 and str(build) in out and err == "", f"{build}: {code} {err!r}")


# ----------------------------------------------------------------------------------- the page

def embedded_presets(html):
    m = re.findall(r'<script type="application/json" id="presets">(.*?)</script>', html, re.S)
    check(len(m) == 1, f"{len(m)} preset blocks in the page")
    return json.loads(m[0])


def test_page_presets_equal_the_files():
    presets = embedded_presets(read(EDITOR))
    check([p.get("name") for p in presets] == [name for name, _ in PRESETS], [p.get("name") for p in presets])
    for preset, (name, fname) in zip(presets, PRESETS):
        on_disk = json.loads(read(os.path.join(THEMES, fname)))
        check(preset == on_disk, f"{name}: the page has {preset}, {fname} has {on_disk}")
        check(list(preset["colours"]) == [str(n) for n in range(3, 16)], f"{name}: key order in the page")
        ta.parse_theme(json.dumps(preset))


def test_page_is_one_offline_file():
    html = read(EDITOR)
    check("http://" not in html and "https://" not in html, "the page names a network address")
    check(not re.search(r"""(?i)\b(?:src|href|action|poster|data|srcset)\s*=\s*["']?\s*(?!#|data:|blob:)[^"'\s>]""",
                        re.sub(r"(?s)<script\b.*?</script>", "", html)), "the page loads something by address")
    check(not re.search(r"(?i)<link\b|<script[^>]*\bsrc\b|@import|<iframe|<object|<embed", html), "an outside resource")
    check(not re.search(r"(?i)url\(\s*[\"']?(?!data:|#)", re.sub(r"(?s)<script\b.*?</script>", "", html)),
          "a CSS url() that is not inline data")
    check(not re.search(r"(?i)\b(?:fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts)\b", html),
          "the script talks to a network")
    check(html.lstrip().lower().startswith("<!doctype html>"), "the page starts with a doctype")
    check(":DECode COLour" in html, "the page writes the scope command")


def test_page_says_what_the_scope_needs():
    html = read(EDITOR)
    check(str(ta.MIN_BUILD) in html, "the page names the oldest firmware build that takes colours")
    check(not re.search(r"(?i)not confirmed|if traces follow|may stay yellow", html),
          "trace colours are confirmed on the scope: the page must not call them unconfirmed")


def main():
    tests = [(name, fn) for name, fn in globals().items() if name.startswith("test_") and callable(fn)]
    failed = []
    for name, fn in tests:
        try:
            fn()
        except Exception:
            failed.append(name)
            print(f"FAIL {name}\n{traceback.format_exc()}")
    if failed:
        print(f"{len(failed)} of {len(tests)} tests failed: {' '.join(failed)}")
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
