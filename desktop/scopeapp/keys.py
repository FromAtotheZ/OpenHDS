"""The scope's panel keys as the Remote screen offers them.

A key is sent as `:DECode KEY <n>` (fw/decode_ui.c: one press and release; an arrow is one step).
Numbers and what each key does: analysis/device/mcu_peripherals.md 5.2.

Two rules, both taken from scopelink's command table rather than repeated here:
  - System (9) is not offered. Its menu holds the factory reset and the calibration, a long press
    of it arms a firmware update, the firmware refuses it over USB and the table cannot build it;
  - Mode (5) and Auto (16) change what the scope is doing, so the table marks them as needing a
    confirmation: the app asks first.
"""
from dataclasses import dataclass

from scopelink import table as command_table
from scopelink.errors import ScopeLinkError

PATH = ":DECode"
SYSTEM = 9


@dataclass(frozen=True)
class Key:
    number: int
    name: str           # as printed on the button
    what: str           # one line for the tool tip and the question
    group: str          # soft: under the screen; menu: the key block; arrow; run


KEYS = (
    Key(1, "F1", "Soft key 1, under the first label on the screen", "soft"),
    Key(2, "F2", "Soft key 2", "soft"),
    Key(3, "F3", "Soft key 3", "soft"),
    Key(4, "F4", "Soft key 4", "soft"),
    Key(5, "Mode", "Switches the scope on: oscilloscope, multimeter, generator", "menu"),
    Key(6, "CH", "Channel menu; pressed again it changes between CH1 and CH2", "menu"),
    Key(7, "Hori", "Horizontal and acquisition menu", "menu"),
    Key(17, "Trigger", "Trigger menu", "menu"),
    Key(15, "Measure", "Measurement menu", "menu"),
    Key(10, "Save", "Save menu", "menu"),
    Key(8, "Back", "One menu page up, or hide the menu", "menu"),
    Key(16, "Auto", "Autoset: the scope chooses volts per division and timebase and turns both channels on", "menu"),
    Key(18, "Run / Stop", "Run or stop the acquisition", "run"),
    Key(11, "Up", "One step up: position, timebase or level of the menu that is open", "arrow"),
    Key(12, "Down", "One step down", "arrow"),
    Key(13, "Left", "One step left: volts per division or horizontal position", "arrow"),
    Key(14, "Right", "One step right", "arrow"),
)
BY_NUMBER = {key.number: key for key in KEYS}
BY_NAME = {key.name: key for key in KEYS}
NOT_OFFERED = "System is not offered: its menu holds the factory reset and the calibration, and the firmware " \
              "refuses that key over USB."


def group(name):
    """The keys of one group, in the order they are laid out."""
    return [key for key in KEYS if key.group == name]


def value(number):
    """The :DECode argument that presses key `number`."""
    return f"KEY {int(number)}"


def refusal(number):
    """Why this key cannot be sent at all, or None. (The command table is asked: it does not know 9.)"""
    try:
        command_table.build_set(PATH, value(number))
    except (ScopeLinkError, ValueError, TypeError) as e:
        return str(e)
    return None if int(number) in BY_NUMBER else f"key {number} is not offered"


def asks_first(number):
    """Must the user agree before this key goes out? (The table's caution mark: Mode and Auto.)"""
    return bool(command_table.build_set(PATH, value(number)).caution)
