#!/usr/bin/env python3
"""Turn a colour theme file into scope commands.

    python tools/theme_apply.py themes/matrix.json            print the thirteen commands (no device)
    python tools/theme_apply.py themes/matrix.json --send     send them to the scope over USB

A theme file (made with tools/theme_editor.html, or by hand) is JSON:

    {"format": "hds2202s-theme", "version": 1, "name": "Matrix", "author": "",
     "colours": {"3": "#0B3B17", "4": "#031A09", ... "15": "#9AFF9A"}}

The scope draws its bars, labels and menus from a 16-entry palette. Entries 0 (transparent),
1 (white) and 2 (black) are fixed; 3..15 take any RGB565 colour, set one at a time with

    :DECode COLour <n> <hhhh>      n = 3..15, hhhh = four hex digits of (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)

so a theme is the thirteen colours 3..15 and nothing else. The file is checked in full before a
single command is printed or sent: the format name, the version, every entry and every colour.

--send goes through tools/scope_usb.py (it needs pyusb and libusb-package: run it with the Python
environment named there). It first asks `:DECode?` and goes on only if the answer has a `build=`
field of MIN_BUILD or later: the stock firmware and the oldest patch builds give no such field, and
builds before MIN_BUILD do not know `:DECode COLour`. Then it sends one command per USB packet,
GAP_S apart. Nothing is read back: settings do not answer.

The scope forgets colours set this way when it is switched off or when its Auto key is pressed:
send the theme again afterwards.
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata

FORMAT = "hds2202s-theme"
VERSION = 1
INDICES = range(3, 16)                 # the programmable palette entries
ENTRIES = ("format", "version", "name", "author", "colours")
TEXT_MAX = 60                          # characters in a name or an author
FILE_MAX = 65536                       # bytes; a theme file is about 400
GAP_S = 0.03                           # between packets: the scope wants 20 ms, sleep() may be coarse
MIN_BUILD = 28859066                   # the first firmware build that knows :DECode COLour

_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
_BUILD = re.compile(r"(?:^|\s)build=(\d+)")


class ThemeError(ValueError):
    """The file is not a theme this script accepts."""


class ScopeError(Exception):
    """The scope cannot take the theme; nothing more is sent."""


def rgb565(colour):
    """'#RRGGBB' -> the 16-bit value the scope takes."""
    if not isinstance(colour, str) or not _COLOUR.fullmatch(colour):
        raise ThemeError(f"{colour!a} is not a colour: write # and six hex digits, like #F8E400")
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)


def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ThemeError(f'"{key}" is there twice')
        seen[key] = value
    return seen


def _text(data, key, required):
    value = data.get(key, None if required else "")
    if not isinstance(value, str):
        raise ThemeError(f'"{key}" is missing' if key not in data else f'"{key}" must be text in quotes')
    value = value.strip()
    if required and not value:
        raise ThemeError(f'"{key}" is empty')
    if len(value) > TEXT_MAX or any(unicodedata.category(ch) in ("Cc", "Zl", "Zp") for ch in value):
        raise ThemeError(f'"{key}" must be one line of at most {TEXT_MAX} characters')
    return value


def parse_theme(text):
    """The text of a theme file -> {"name", "author", "colours": {3: "#RRGGBB", ... 15: ...}}.

    Raises ThemeError, with a message for the person who wrote the file, on anything else.
    """
    try:
        data = json.loads(text.lstrip("\ufeff"), object_pairs_hook=_no_duplicates)
    except (ValueError, RecursionError) as e:
        if isinstance(e, ThemeError):
            raise
        raise ThemeError(f"not JSON ({e})") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ThemeError(f'not a theme file: it must be {{ ... }} with "format": "{FORMAT}"')
    version = data.get("version")
    if type(version) is not int or version != VERSION:
        raise ThemeError(f'"version" is {version!a}: this script reads version {VERSION} themes')
    unknown = [key for key in data if key not in ENTRIES]
    if unknown:
        raise ThemeError(f"unknown entry {', '.join(f'{k!a}' for k in unknown)}: "
                         f"a theme has only {', '.join(ENTRIES)}")
    name, author = _text(data, "name", True), _text(data, "author", False)
    colours = data.get("colours")
    if not isinstance(colours, dict):
        raise ThemeError('"colours" is missing' if "colours" not in data else '"colours" must be { ... }')
    wanted = [str(n) for n in INDICES]
    missing = [key for key in wanted if key not in colours]
    extra = [key for key in colours if key not in wanted]
    if extra:
        raise ThemeError(f"colours has {', '.join(f'{k!a}' for k in extra)}: "
                         f"only \"3\" to \"15\" can be set (0, 1 and 2 are fixed)")
    if missing:
        raise ThemeError(f"colours {', '.join(missing)} missing: a theme sets all thirteen, 3 to 15")
    out = {}
    for n in INDICES:
        try:
            rgb565(colours[str(n)])
        except ThemeError as e:
            raise ThemeError(f"colour {n}: {e}") from None
        out[n] = colours[str(n)].upper()
    return {"name": name, "author": author, "colours": out}


def load_theme(path):
    try:
        with open(path, "rb") as f:
            raw = f.read(FILE_MAX + 1)
    except OSError as e:
        raise ThemeError(f"cannot read it ({e.strerror or e})") from None
    if len(raw) > FILE_MAX:
        raise ThemeError("too large for a theme file")
    try:
        return parse_theme(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise ThemeError("not UTF-8 text") from None


def command_lines(theme):
    """The thirteen commands of a parsed theme, entry 3 first."""
    return [f":DECode COLour {n} {rgb565(theme['colours'][n]):04X}" for n in INDICES]


def send_lines(scope, lines, sleep=time.sleep):
    """Send the commands through a scope_usb.Scope; returns the build that took them."""
    try:
        reply = scope.query_text(":DECode?")
    except OSError as e:                                   # pyusb's USBError: the stock firmware is silent
        raise ScopeError(f"no answer to :DECode? ({e}), so no build= either: nothing sent. "
                         "Is the patched firmware running?") from None
    text = reply.decode("ascii", "replace") if isinstance(reply, (bytes, bytearray)) else str(reply)
    build = next((m.group(1) for m in map(_BUILD.search, text.splitlines()) if m), None)
    if build is None:
        raise ScopeError("no build= in the answer to :DECode?: nothing sent. This firmware build "
                         "is too old for colour commands, or it is not the patched firmware.")
    if int(build) < MIN_BUILD:
        raise ScopeError(f"the scope runs firmware build {build}, and colour commands need build "
                         f"{MIN_BUILD} or later: nothing sent. Update the firmware first.")
    for count, line in enumerate(lines):
        sleep(GAP_S)
        try:
            scope.send(line)
        except OSError as e:
            raise ScopeError(f"USB error after {count} of {len(lines)} commands ({e})") from None
    return build


def _open_scope():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from scope_usb import Scope
    except ImportError as e:
        raise ScopeError(f"--send needs pyusb and libusb-package ({e}): "
                         "run it with the Python environment named in tools/scope_usb.py") from None
    return Scope()


def main(argv=None, scope_factory=None, sleep=time.sleep):
    ap = argparse.ArgumentParser(description="Turn a colour theme file into scope commands.",
                                 epilog="Without --send it only prints; no scope is needed.")
    ap.add_argument("theme", help="theme file, for example themes/matrix.json")
    ap.add_argument("--send", action="store_true", help="send the commands to the scope over USB")
    args = ap.parse_args(argv)
    try:
        theme = load_theme(args.theme)
    except ThemeError as e:
        print(f"theme_apply: {args.theme}: {e}", file=sys.stderr)
        return 1
    lines = command_lines(theme)
    if not args.send:
        print("\n".join(lines))
        return 0
    try:
        build = send_lines((scope_factory or _open_scope)(), lines, sleep)
    except ScopeError as e:
        print(f"theme_apply: {e}", file=sys.stderr)
        return 1
    print(f"sent the {len(lines)} colours of {theme['name']!a} to build {build}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
