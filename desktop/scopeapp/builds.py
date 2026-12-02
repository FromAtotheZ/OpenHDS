"""Build numbers of the patched firmware, read as dates.

tools/build_patch.py numbers a build with the seconds since 2026-01-01 00:00 UTC at the time it
was built; the scope reports it as `build=` in its `:DECode?` report. So the number says when a
build was made, and of two builds the larger number is the later one.
"""
import datetime

EPOCH = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
PLAUSIBLE = (86400, 50 * 366 * 86400)           # a day .. fifty years after the epoch: else no date is shown
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def when(build):
    """The moment (UTC) a build number stands for, or None when it cannot be one."""
    if isinstance(build, bool) or not isinstance(build, int) or not PLAUSIBLE[0] <= build < PLAUSIBLE[1]:
        return None
    return EPOCH + datetime.timedelta(seconds=build)


def day(build):
    """`30 Nov 2026` (the UTC day), or "" when the number gives no date."""
    moment = when(build)
    return f"{moment.day} {MONTHS[moment.month - 1]} {moment.year}" if moment else ""


def text(build):
    """`28853997 · 30 Nov 2026`, the bare number where it gives no date, `none reported` for None."""
    if build is None:
        return "none reported"
    return f"{build} · {day(build)}" if day(build) else str(build)


def compare(build, other):
    """How `build` stands to `other`: newer, older, same build; "" when one of them is unknown."""
    if build is None or other is None:
        return ""
    return "same build" if build == other else "newer" if build > other else "older"
