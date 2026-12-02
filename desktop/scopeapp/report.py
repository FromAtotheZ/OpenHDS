"""The session report's content: gathers an export.Report from the objects of a session - the kept
captures, the statistics, the session log, the RDM book, the recorder. `export.report_html` turns
it into the file.

    report = build(title, generated, source, started, captures, taken, stats, log, book, recorder, analyse)

`analyse(capture)` gives the analysis.Analysis of a kept capture; it is asked only for the few
captures that are shown as pictures. The worst captures are those with the most packets in error,
the earliest first among equals.

What the report says is what the app shows: the same rows as the Statistics tab, the same device
list as the RDM tab, the same words. It adds the sentences a reader needs who was not there: how
much of the bus time was seen, where the limits come from, what a longer window costs.

No Qt, no clock: the time of writing is handed in.
"""
import collections

from . import export, units, window
from .rows import BAD

WORST = 6                           # pictures in a report at most


def _windows(captures):
    """`8 ms · 4 samples per bit (115 captures)`, one entry per setting that was used."""
    counts = collections.Counter()
    for c in captures:
        counts[window.describe(c.sample_rate, c.depth).text] += 1
    return ", ".join(f"{text} ({units.thousands(n)} capture{'' if n == 1 else 's'})" for text, n in counts.items()) or "–"


def _device(d):
    delay = d.delay
    figures = f"{units.micros(delay.lo)} / {units.micros(delay.last)} / {units.micros(delay.hi)}" if delay.n else "–"
    return export.DeviceRow(d.uid, d.manufacturer, f"{d.last_seen:%H:%M:%S}" if d.last_seen else "–", d.good, d.bad,
                            d.missed, d.nacks, figures, delay.ok if delay.n else None, delay.verdict or "no delay seen",
                            d.levels_text)


def worst_captures(captures, count=WORST):
    """The kept captures with packets in error, the most errors first, then the earliest."""
    bad = [c for c in captures if c.extra.get("errors")]
    return sorted(bad, key=lambda c: (-int(c.extra["errors"]), c.number))[:count]


def build(title, generated, source, started, captures, taken, stats, log, book, recorder, analyse, notes=()):
    """The export.Report of a session (see the module text)."""
    captures = list(captures)
    with_errors = sum(1 for c in captures if c.extra.get("errors"))
    first, odds = stats.headline()
    summary = [("Session started", f"{started:%Y-%m-%d %H:%M:%S}"),
               ("Captures", f"{units.thousands(taken)} taken, {units.thousands(len(captures))} kept "
                            f"({units.megabytes(sum(c.nbytes for c in captures))})"),
               ("Examined", first),
               ("Window", _windows(captures)),
               ("Packets measured", units.thousands(stats.packets)),
               ("Kept captures with an error", f"{units.thousands(with_errors)} of {units.thousands(len(captures))}")]
    if log.started is not None:
        summary.append(("Session log", f"{units.thousands(log.packets)} packets, {units.thousands(log.errors)} errors, "
                                       f"{units.thousands(log.nacks)} NACK in {units.elapsed(log.elapsed(generated))}"))
    if recorder is not None and recorder.started is not None:
        text, _ = recorder.status(generated)
        coverage = recorder.coverage(generated)
        summary.append(("Long-run recorder", f"{text} of {units.thousands(recorder.seen)} seen · "
                                             f"{units.thousands(recorder.errors)} with an error"
                                             + (f" · {coverage * 100:.1f} % of bus time" if coverage is not None else "")))
    out = export.Report(title, generated, source, summary)
    for key, sender in stats.senders.items():
        name = f"{sender.title} {sender.uid or ''}".strip()
        for r in stats.timing_rows(key):
            out.limits.append(export.LimitRow(name, r.name, r.min, r.mean, r.max, r.limit, r.n, r.ok, r.check))
    out.levels = [export.LevelRow(card.name, card.source, card.levels, card.note, card.ok) for card in stats.level_cards()]
    out.rdm = book.headline()
    out.devices = [_device(d) for d in book.devices.values()]
    for capture in worst_captures(captures):
        result = analyse(capture)
        problems = []
        for m in result.measured.packets:
            problems += [f"{q.text}{f' ({q.measured})' if q.measured else ''}" for q in m.problems if q.text not in problems]
        out.worst.append(export.Worst(capture.number, f"{capture.time:%H:%M:%S}", "; ".join(dict.fromkeys(problems)),
                                      export.picture_svg(capture, result),
                                      [(row.check, row.kind, row.text, row.state == BAD) for row in result.rows]))
    out.notes = ["Counts are of what was captured, not of all traffic. " + odds]
    if stats.uncertain_text():
        out.notes.append(stats.uncertain_text() + ".")
    out.notes.append(export.LIMITS_NOTE)
    out.notes += list(notes)
    return out
