"""Colour themes of the scope's own screen: what the Themes page works with (no Qt).

Not the app's own look (that is scopeapp.theme). The scope draws its bars, labels and menus from a
palette of 16 colours. Entries 0 (transparent), 1 (white) and 2 (black) are fixed; a theme is the
other thirteen, entries 3..15, and a name (analysis/theme_design.md, tools/theme_editor.html).

  Theme             name, author and the 13 colours as "#RRGGBB", entry 3 first: the editor's file
                    format, `parse_file_text` / `file_text` (the same JSON the scope keeps in
                    1:/THEMEn.TXT, so a file saved here can be copied onto its drive by hand)
  BUILTIN           the scope's eight built-in themes, theme numbers 0..7 (fw/theme.c PALETTE; the
                    files of themes/ in the project, which tests/test_theme_model.py compares)
  INFO              what each entry paints, in the editor's words
  readability()     the editor's warnings: text contrast on entries 3..7, the traces on black, and
                    channel 1 and 2 too close in lightness. Warnings only: nothing is refused for them
  *_word()          the :DECode arguments the page sends, each within the 35 characters of the scope

The scope side (builds from THEME_BUILD on): theme numbers 0..7 built in, 8..15 the own slots 1..8.
`THEme P` takes 1 to 3 colours here (the firmware takes 4; `:DECode THEme P 8 13 ` is already 21
characters), so a whole theme is 5 of them; `THEme N` sends a name of up to 15 characters of the
ones the link can carry (`name_problem`).

Colours: RGB888 -> RGB565 is (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3). Back to a file colour the
firmware repeats the top bits (`expand565`, as fw/theme.c theme_json); what the screen shows is
the 565 value with zeros below (`shown565`, white is #F8FCF8), which the preview draws.
"""
import json
import math
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Tuple

from scopelink.table import DecodeArg

FORMAT, VERSION = "hds2202s-theme", 1
FIRST, LAST = 3, 15
ENTRIES = tuple(range(FIRST, LAST + 1))
FILE_KEYS = ("format", "version", "name", "author", "colours")
TEXT_MAX = 60                       # characters of a name or an author in a file (the editor's limit)
NAME_MAX = DecodeArg.NAME_MAX       # characters of a name the scope keeps (15)
FILE_MAX = 65536                    # bytes; a theme file is about 400
SCOPE_FILE_MAX = 511                # bytes of a theme file the scope reads (fw/decode_ui.c theme_read): the rest is cut off
THEME_BUILD = 29184522              # the first build with 8 built-in themes and 8 own slots
OWN_SLOTS = 8
BUILTIN_COUNT = 8
PATH, QUERY_TEXT = ":DECode", "T"
WHITE = (0xF8, 0xFC, 0xF8)          # entry 1 as the screen shows it
BLACK = (0, 0, 0)                   # entry 2, and entry 0 (the black plot shows through)
_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
_SENDABLE = re.compile(r"[A-Za-z0-9.+-]+(?: [A-Za-z0-9.+-]+)*")      # what DecodeArg takes for a name

UNMAPPED = "Where the scope draws this one is not mapped yet. The Colour test screen here shows it."
INFO = {           # entry -> (title, what it paints): tools/theme_editor.html INFO
    3: ("Panel fill", "The area around the plot, the faces of the soft keys and the selected row of a list."),
    4: ("Button fill", "Status and channel boxes, the menu tab and the gaps between the soft keys."),
    5: ("Channel 1", "The CH1 trace and badge, large readout digits, the trigger readout for CH1, list titles, the "
                     "selected value and a switch that is on."),
    6: ("Channel 2", "The CH2 trace, badge and scale."),
    7: ("Run state", "The run state (Auto), the run arrow and the charging mark. Green on a stock scope."),
    8: ("Frames and highlights", "The box of the selected channel, the memory bar, list frames and counters, and the "
                                 "knob of a switch that is off."),
    9: ("Stock red", UNMAPPED),
    10: ("Plot frame", "The frame and tick marks around the plot, and the track of a switch that is off."),
    11: ("Stock slate", UNMAPPED),
    12: ("Stock grey", UNMAPPED),
    13: ("Trigger", "The trigger time readout and the trigger marker above the plot."),
    14: ("Stock cyan", UNMAPPED),
    15: ("Stock purple", UNMAPPED),
}


class ThemeFileError(ValueError):
    """A file that is not a theme this page reads; the message is for the person who has it."""


# ---- colours ----

def rgb565(colour):
    """'#RRGGBB' -> the 16-bit value the scope takes."""
    if not isinstance(colour, str) or not _COLOUR.fullmatch(colour):
        raise ValueError(f"{colour!r} is not a colour: write # and six hex digits, like #F8E400")
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)


def expand565(value):
    """The 16-bit value -> '#RRGGBB' as the firmware writes it to a theme file (top bits repeated)."""
    r, g, b = value >> 11 & 31, value >> 5 & 63, value & 31
    return "#%02X%02X%02X" % (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)


def shown565(value):
    """The 16-bit value -> (r, g, b) as the screen shows it (r5 << 3, g6 << 2, b5 << 3)."""
    return (value >> 11 & 31) << 3, (value >> 5 & 63) << 2, (value & 31) << 3


def shown(colour):
    """'#RRGGBB' -> (r, g, b) as the scope shows it after the rounding to RGB565."""
    return shown565(rgb565(colour))


def hex_of(rgb):
    return "#%02X%02X%02X" % tuple(rgb)


def read_colour(text):
    """What a person typed -> '#RRGGBB' (upper case), or None. Also takes the three-digit short form."""
    t = text.strip().lstrip("#") if isinstance(text, str) else ""
    if re.fullmatch(r"[0-9A-Fa-f]{6}", t):
        return "#" + t.upper()
    if re.fullmatch(r"[0-9A-Fa-f]{3}", t):
        return "#" + "".join(c * 2 for c in t).upper()
    return None


# ---- a theme ----

@dataclass(frozen=True)
class Theme:
    name: str
    colours: Tuple[str, ...]            # 13 x "#RRGGBB", upper case, entry 3 first
    author: str = ""

    def __post_init__(self):
        if len(self.colours) != len(ENTRIES) or not all(_COLOUR.fullmatch(c or "") for c in self.colours):
            raise ValueError(f"a theme has 13 colours of the form #RRGGBB, not {self.colours!r}")
        object.__setattr__(self, "colours", tuple(c.upper() for c in self.colours))

    def colour(self, entry):
        return self.colours[entry - FIRST]

    def value(self, entry):
        return rgb565(self.colour(entry))

    @property
    def values(self):
        """The 13 colours as the scope takes them (RGB565), entry 3 first."""
        return tuple(rgb565(c) for c in self.colours)

    def with_colour(self, entry, colour):
        colours = list(self.colours)
        colours[entry - FIRST] = colour.upper()
        return Theme(self.name, tuple(colours), self.author)

    def with_name(self, name):
        return Theme(name, self.colours, self.author)

    def same_on_scope(self, other):
        """Do the two look the same on the scope (equal after the rounding to RGB565, the same name)?"""
        return other is not None and self.values == other.values and self.name == other.name


def theme_of(name, colours, author=""):
    """A Theme from 13 colours given as '#RRGGBB' texts or as RGB565 values."""
    return Theme(name, tuple(c if isinstance(c, str) else expand565(c) for c in colours), author)


# the built-in themes: fw/theme.c, in the order of the scope's Theme row; the colours are the files of themes/
BUILTIN = (
    theme_of("Stock", "#384060 #101418 #F8E400 #68C4F0 #00FC00 #C8D0D8 #F81C00 #484C48 #203038 #708488 #F87C20 "
                      "#10F8F0 #B83CB8".split()),
    theme_of("Matrix", "#0B3B17 #031A09 #39FF14 #B6FFC9 #00FF41 #2FBF4F #FF4D4D #145C26 #06250E #1F8F3A #C8FF6A "
                       "#7CFFB2 #9AFF9A".split()),
    theme_of("Synthwave", "#3A1466 #160A2E #FF4FB8 #2DE2FF #6CFFB5 #D2B8FF #FF5470 #5B3A8C #1F0D3D #9A7CC8 #FFE14A "
                          "#5CF2FF #FF8AE2".split()),
    theme_of("Vaporwave", "#3B2F63 #1B1530 #FF9ECF #9EF0FF #B8FFB0 #E6D6FF #FF7A90 #5E4E8C #241C40 #A493D6 #FFE08A "
                          "#A6FFF2 #D6A6FF".split()),
    theme_of("Game Boy", "#306230 #0F380F #9BBC0F #E0F8CF #8BAC0F #8BAC0F #D05A30 #306230 #0F380F #5A8A2A #CADC9F "
                         "#9BBC0F #CADC9F".split()),
    theme_of("Amber", "#3A2203 #170D01 #FFB000 #FFE7B3 #FFC53D #D99A2B #FF5533 #6B4410 #241503 #A8742A #FF7A1A "
                      "#FFD98A #E8A06A".split()),
    theme_of("Ice", "#0E3247 #061A27 #E8FAFF #2AA8FF #7CF0E0 #9FD4EE #FF4B3A #2A5870 #0A2433 #5F9AB8 #FF6A3D "
                    "#B5F3FF #B9A7FF".split()),
    theme_of("High contrast", "#0A3FA8 #000000 #FFEE00 #00D8FF #00FF5A #FFFFFF #FF2D2D #6E6E6E #1C1C1C #A0A0A0 "
                              "#FF9A00 #00FFE0 #FF5CF0".split()),
)
BUILTIN_FILES = ("stock.json", "matrix.json", "synthwave.json", "vaporwave.json", "game-boy.json",
                 "amber-terminal.json", "ice.json", "high-contrast.json")
STOCK = BUILTIN[0]
PRESETS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "themes")


def theme_number_name(number, themes=None):
    """The name of theme number 0..15 as the scope's Theme row has it; themes: the last parsed list."""
    if 0 <= number < BUILTIN_COUNT:
        return BUILTIN[number].name
    slot = number - BUILTIN_COUNT + 1
    own = themes.slot(slot) if themes is not None and 1 <= slot <= OWN_SLOTS else None
    if own is not None and own.used:
        return own.name
    return f"Own {slot}" + (" (empty: Stock colours)" if own is not None else "")


def from_slot(own):
    """An own slot of the scope (parsers.OwnTheme, used) as a Theme: colours as the firmware writes its file."""
    return theme_of(own.name, own.colours)


# ---- the file ----

def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ThemeFileError(f'"{key}" is there twice')
        seen[key] = value
    return seen


def _text(data, key, required):
    value = data.get(key, None if required else "")
    if not isinstance(value, str):
        raise ThemeFileError(f'"{key}" is missing' if key not in data else f'"{key}" must be text in quotes')
    value = value.strip()
    if required and not value:
        raise ThemeFileError(f'"{key}" is empty')
    if len(value) > TEXT_MAX or any(unicodedata.category(ch) in ("Cc", "Zl", "Zp") for ch in value):
        raise ThemeFileError(f'"{key}" must be one line of at most {TEXT_MAX} characters')
    return value


def parse_file_text(text):
    """The text of a theme file -> Theme. The checks of tools/theme_apply.py parse_theme: the format
    name, version 1, no unknown entry, a name, all thirteen colours as #RRGGBB. Raises ThemeFileError."""
    if not isinstance(text, str):
        raise ThemeFileError("not text")
    try:
        data = json.loads(text.lstrip("﻿"), object_pairs_hook=_no_duplicates)
    except ThemeFileError:
        raise
    except (ValueError, RecursionError) as e:
        raise ThemeFileError(f"not JSON ({e})") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ThemeFileError(f'not a theme file: it must be {{ ... }} with "format": "{FORMAT}"')
    version = data.get("version")
    if type(version) is not int or version != VERSION:
        raise ThemeFileError(f'"version" is {version!r}: this page reads version {VERSION} themes')
    unknown = [key for key in data if key not in FILE_KEYS]
    if unknown:
        raise ThemeFileError(f"unknown entry {', '.join(repr(k) for k in unknown)}: a theme has only "
                             f"{', '.join(FILE_KEYS)}")
    name, author = _text(data, "name", True), _text(data, "author", False)
    colours = data.get("colours")
    if not isinstance(colours, dict):
        raise ThemeFileError('"colours" is missing' if "colours" not in data else '"colours" must be { ... }')
    wanted = [str(n) for n in ENTRIES]
    extra = [key for key in colours if key not in wanted]
    if extra:
        raise ThemeFileError(f"colours has {', '.join(repr(k) for k in extra)}: only \"3\" to \"15\" can be set "
                             "(0, 1 and 2 are fixed)")
    missing = [key for key in wanted if key not in colours]
    if missing:
        raise ThemeFileError(f"colours {', '.join(missing)} missing: a theme sets all thirteen, 3 to 15")
    out = []
    for key in wanted:
        if not (isinstance(colours[key], str) and _COLOUR.fullmatch(colours[key])):
            raise ThemeFileError(f"colour {key} is {colours[key]!r}: write # and six hex digits, like #F8E400")
        out.append(colours[key].upper())
    return Theme(name, tuple(out), author)


def file_text(theme):
    """A theme as the editor and the scope write it: fixed order of entries, two blanks of indent. It is a file the
    scope reads right when it is copied onto its drive: the name as the page keeps one (clean_name: printable ASCII,
    the 15 characters the scope shows), UTF-8 and no \\u escapes (fw/theme.c reads `\\u00e9` as "u00e9"), and never
    more than SCOPE_FILE_MAX bytes (the scope cuts the rest off, and the theme fails): an author too long for that is
    cut (the scope does not show it). With an empty author every theme fits (about 400 bytes)."""
    name, author = clean_name(theme.name).strip() or "Untitled theme", theme.author.strip()
    while True:
        data = {"format": FORMAT, "version": VERSION, "name": name, "author": author,
                "colours": {str(n): theme.colour(n) for n in ENTRIES}}
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        if not author or len(text.encode("utf-8")) <= SCOPE_FILE_MAX:
            return text
        author = author[:-1].rstrip()


def load_file(path):
    try:
        with open(path, "rb") as f:
            raw = f.read(FILE_MAX + 1)
    except OSError as e:
        raise ThemeFileError(f"cannot read it ({e.strerror or e})") from None
    if len(raw) > FILE_MAX:
        raise ThemeFileError("too large for a theme file")
    try:
        return parse_file_text(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise ThemeFileError("not UTF-8 text") from None


def save_file(path, theme):
    """Write file_text(theme); returns the Theme as the file holds it (its name and author may differ: file_text)."""
    text = file_text(theme)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return parse_file_text(text)


def file_name(name):
    """A file name for a theme: `night-shift.json`."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (slug or "theme") + ".json"


def load_presets(folder=PRESETS_DIR):
    """The theme files of a folder (the project's themes/) that are not one of the built-in themes,
    as [(Theme, path)], by name. Files that are no theme are left out; a missing folder gives []."""
    try:
        names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".json"))
    except OSError:
        return []
    out = []
    builtin = {(t.name, t.values) for t in BUILTIN}
    for n in names:
        path = os.path.join(folder, n)
        try:
            theme = load_file(path)
        except ThemeFileError:
            continue
        if n in BUILTIN_FILES or (theme.name, theme.values) in builtin:
            continue
        out.append((theme, path))
    return sorted(out, key=lambda item: item[0].name.lower())


# ---- names ----

def name_problem(name):
    """Why this name cannot go to the scope as it is, or "". The scope keeps 15 characters, and the
    link carries letters, digits, `. + -` and one blank between two words (what the gate lets through:
    an apostrophe, `#`, `;` or `?` could change what the scope's parser reads)."""
    if not name:
        return "Give the theme a name first."
    if len(name) > NAME_MAX:
        return f"The scope keeps {NAME_MAX} characters of a name; this one has {len(name)}."
    if name != name.strip():
        return "No blank at the start or the end of the name."
    if "  " in name:
        return "One blank between two words, not two."
    if not _SENDABLE.fullmatch(name):
        bad = sorted({c for c in name if not (c.isascii() and (c.isalnum() or c in ".+- "))})
        return (f"The link to the scope does not carry {' '.join(repr(c) for c in bad)}: use {DecodeArg.NAME_CHARS}.")
    return ""


def clean_name(text):
    """What the name field keeps of a text: printable ASCII, NAME_MAX characters."""
    return "".join(c for c in text if " " <= c <= "~")[:NAME_MAX]


# ---- readability (tools/theme_editor.html readability(): warnings only) ----

def _linear(v):
    v /= 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def luminance(rgb):
    r, g, b = (_linear(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def lightness(rgb):
    """CIE L*, 0 (black) to 100 (white)."""
    y = luminance(rgb)
    return 116 * math.copysign(abs(y) ** (1 / 3), y) - 16 if y > 216 / 24389 else y * 24389 / 27


def screen_palette(theme):
    """The 16 colours of the screen for a theme, as it shows them: (r, g, b) for entries 0..15."""
    return [BLACK, WHITE, BLACK] + [shown565(v) for v in theme.values]


@dataclass(frozen=True)
class Check:
    kind: str                   # "contrast" or "lightness"
    fg: int                     # palette entries compared
    bg: int
    value: float                # contrast ratio, or L* apart
    least: float                # what passes
    title: str
    problem: str
    entries: Tuple[int, ...] = field(default=())

    @property
    def ok(self):
        return self.value >= self.least

    @property
    def measured(self):
        """Rounded down, so a value that fails never reads as one that passes."""
        v = math.floor(self.value * 10) / 10
        return f"{v:.1f}:1" if self.kind == "contrast" else f"{v:.1f} L*"

    @property
    def wanted(self):
        return f"{self.least:g}:1" if self.kind == "contrast" else f"{self.least:g} L* apart"

    def text_for(self, entry):
        """The warning as the row of `entry` says it."""
        if self.kind == "lightness":
            other = self.bg if entry == self.fg else self.fg
            what = f"Almost as light as colour {other}, so the two channels are hard to tell apart"
        else:
            what = self.problem
        return f"{what} ({self.measured}, aim for {self.wanted})."


def readability(theme):
    """The editor's checks: white text on entries 3 and 4, black text on 5, 6 and 7, the two traces on
    black, and the two channels apart in lightness."""
    pal = screen_palette(theme)
    out = []
    for fg, bg, least, entry, title, problem in (
            (1, 3, 4.5, 3, "White text on colour 3", "White text on this colour is hard to read"),
            (1, 4, 4.5, 4, "White text on colour 4", "White text on this colour is hard to read"),
            (2, 5, 4.5, 5, "Black text on colour 5", "Black text on this colour is hard to read"),
            (2, 6, 4.5, 6, "Black text on colour 6", "Black text on this colour is hard to read"),
            (2, 7, 4.5, 7, "Black text on colour 7", "Black text on this colour is hard to read"),
            (5, 2, 3.0, 5, "Colour 5 on black", "This colour is hard to see on black"),
            (6, 2, 3.0, 6, "Colour 6 on black", "This colour is hard to see on black")):
        out.append(Check("contrast", fg, bg, contrast(pal[fg], pal[bg]), least, title, problem, (entry,)))
    apart = abs(lightness(pal[5]) - lightness(pal[6]))
    out.append(Check("lightness", 5, 6, apart, 10.0, "Colour 5 beside colour 6", "The two channels are hard to tell apart",
                     (5, 6)))
    return out


def warnings_by_entry(checks):
    """{entry: [the row's warning texts]} of the checks that fail."""
    out = {}
    for c in checks:
        if not c.ok:
            for entry in c.entries:
                out.setdefault(entry, []).append(c.text_for(entry))
    return out


# ---- what goes to the scope ----

def has_themes(identity):
    """Has the connected firmware the own slots, the 16 theme numbers and `:DECode? T`? The patch in
    use (not stock, not safe mode) saying it has `themes` (`:DECode? C`), or - a build that does not
    say - of build THEME_BUILD or later. identity: scopelink's Identity or None."""
    from . import features                      # (features reads THEME_BUILD from here)
    return features.has(identity, "themes")


def use_word(number):
    """Choose theme number 0..15."""
    return f"THEme {int(number)}"


def put_words(slot, values):
    """`THEme P` arguments that set palette entries of own slot `slot` (1..8). values: {entry: RGB565}.
    Runs of neighbouring entries go together, at most DecodeArg.PUT_MAX in one: a whole theme is 5."""
    out, run = [], []
    for entry in sorted(values):
        if run and (entry != run[-1] + 1 or len(run) == DecodeArg.PUT_MAX):
            out.append(run)
            run = []
        run.append(entry)
    if run:
        out.append(run)
    return [f"THEme P {slot} {r[0]} " + "".join("%04X" % values[e] for e in r) for r in out]


def all_put_words(slot, theme):
    return put_words(slot, dict(zip(ENTRIES, theme.values)))


def name_word(slot, name):
    return f"THEme N {slot} {name}"


def save_word(slot):
    return f"THEme SAVE {slot}"


def delete_word(slot):
    return f"THEme DEL {slot}"


def theme_words(slot, theme):
    """The words that put a whole theme into own slot `slot`, in RAM: its name, then its colours."""
    return [name_word(slot, theme.name)] + all_put_words(slot, theme)
