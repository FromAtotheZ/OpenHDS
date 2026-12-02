"""What leaves the app as a file: a capture's waveform and its decoded packets as CSV, and a report of
a session as one HTML file.

Everything here is text built from data that is handed in - no Qt, no clock, no file but the one
`write` is told to write - so that a given input gives the same bytes every time.

    waveform_csv(capture)             time_s, ch1_V, ch2_V: one line per sample of the record
    packets_csv(capture, analysis)    one line per decoded packet, its bytes last
    report_html(report)               the session report: summary, limits with pass / fail, device
                                      list, the worst captures as small pictures (`Report`,
                                      `picture_svg`)

The CSV files have a header line, commas, CRLF line ends (RFC 4180) and UTF-8. The report is one
file with nothing to fetch: its style is in it, its pictures are inline SVG, so it opens in any
browser without a network and can be mailed or archived as it is.
"""
import csv
import datetime
import html
import io
from dataclasses import dataclass, field

import numpy as np

from scopedecode import ByteFlag

from . import limits, units

CH1, CH2, PLOT, GRID = "#F8E400", "#68C4F0", "#020406", "#222d38"
BOXES = {"bad": ("#ff6b6b", "#3b1519", "#ffdede"), "rdm": ("#8f7be0", "#1d1838", "#e6dfff"),
         "mark": ("#7b8794", "#161d25", "#e8edf2"), "doubt": ("#7b8794", "none", "#9aa6b2")}


def write(path, text):
    """Write an export as it is (UTF-8, its own line ends)."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


# ---- CSV ----

def _number(value):
    return "%.7g" % value


def waveform_csv(capture):
    """The valid samples of a capture: time from the start of the record in seconds, and the volts
    at the probe tip of each channel that was read."""
    names, columns = ["time_s"], [np.arange(capture.valid) / capture.sample_rate]
    for channel, name in ((1, "ch1_V"), (2, "ch2_V")):
        volts = capture.volts(channel)
        if volts is not None:
            names.append(name)
            columns.append(volts)
    lines = [",".join(names)]
    lines += [",".join(_number(v) for v in row) for row in zip(*columns)]
    return "\r\n".join(lines) + "\r\n"


PACKET_COLUMNS = ("capture", "capture_time", "packet", "time_ms", "check", "kind", "route", "content", "measured",
                  "samples_per_bit", "uncertain_bytes", "bytes")


def packets_csv(capture, analysis):
    """The decoded packets of one capture (an analysis.Analysis of it). `uncertain_bytes` lists the
    positions (0 = the start code) of the bytes a 2 or 1 sample-per-bit decoder marked."""
    out = io.StringIO(newline="")
    table = csv.writer(out)
    table.writerow(PACKET_COLUMNS)
    spb = analysis.decoded.samples_per_bit
    for row, p in zip(analysis.rows, analysis.decoded.packets):
        marked = " ".join(str(k) for k, flag in enumerate(p.packet.flags) if flag is not ByteFlag.OK) if 0 < spb < 4 else ""
        table.writerow([capture.number, capture.time.isoformat(timespec="milliseconds"), row.n, row.time.replace(" ms", ""),
                        row.check, row.kind, row.route, row.content, row.measured, spb or "", marked,
                        p.packet.data.hex(" ").upper()])
    return out.getvalue()


# ---- the picture of a capture ----

def _envelope(codes, columns):
    """(top, bottom) of the codes in each of `columns` equal stretches."""
    edges = np.linspace(0, len(codes), columns + 1).astype(int)
    top = np.maximum.reduceat(codes, edges[:-1])
    bottom = np.minimum.reduceat(codes, edges[:-1])
    return top, bottom


def picture_svg(capture, analysis=None, width=560, height=132):
    """A capture as a small inline SVG: both traces as the scope's screen shows them (8 divisions
    high), and under them one box per decoded packet in the colours of the app - red where a limit
    is broken, dashed where a reading is in doubt."""
    n = capture.valid
    plot_h = height - 22
    columns = min(width // 2, max(1, n))
    parts = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" '
             f'aria-label="capture {capture.number}">',
             f'<rect width="{width}" height="{height}" fill="{PLOT}"/>']
    for k in range(1, 8):
        y = round(plot_h * k / 8, 1)
        parts.append(f'<path d="M0 {y}H{width}" stroke="{GRID}" stroke-width="1"/>')
    for channel, colour in ((1, CH1), (2, CH2)):
        codes = capture.codes(channel)
        if codes is None or not capture.channels[channel - 1].on or n == 0:
            continue
        top, bottom = _envelope(codes[:n].astype(np.int32), columns)
        step = width / columns
        points = []
        for k in range(columns):
            x = round((k + 0.5) * step, 1)
            points.append(f"{x:g},{round((100 - int(top[k])) * plot_h / 200, 1):g}")
            points.append(f"{x:g},{round((100 - int(bottom[k])) * plot_h / 200, 1):g}")
        parts.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="{colour}" stroke-width="1"/>')
    if analysis is not None and n:
        for box in analysis.lane.packets:
            border, fill, ink = BOXES.get(box.style, BOXES["mark"])
            x0, x1 = box.start / n * width, min(box.end, n) / n * width
            w = max(2.0, x1 - x0)
            dash = ' stroke-dasharray="3 2"' if box.style == "doubt" else ""
            parts.append(f'<rect x="{x0:.1f}" y="{plot_h + 3}" width="{w:.1f}" height="16" fill="{fill}" stroke="{border}"{dash}/>')
            room = int(w / 6.2)
            if room >= 4:
                text = box.text if len(box.text) <= room else box.text[:room - 1] + "…"
                parts.append(f'<text x="{x0 + 4:.1f}" y="{plot_h + 15}" fill="{ink}" font-family="Consolas,monospace" '
                             f'font-size="10">{html.escape(text)}</text>')
    parts.append("</svg>")
    return "".join(parts)


# ---- the report ----

@dataclass
class LimitRow:
    sender: str                 # `Controller 7FF2:00000045`, `Fixture 7FF1:00000101`
    measure: str
    lowest: str
    mean: str
    highest: str
    limit: str
    count: int
    ok: bool
    result: str                 # `in limits`, `2 too late`


@dataclass
class LevelRow:
    name: str
    source: str
    levels: str
    note: str
    ok: object                  # True, False, or None where there is nothing to check against


@dataclass
class DeviceRow:
    uid: str
    manufacturer: str
    last_seen: str
    good: int
    bad: int
    missed: int
    nacks: int
    delay: str                  # `412 µs / 412 µs / 2.31 ms` (minimum / last / maximum), or a dash
    ok: object                  # True, False, or None before the first delay
    result: str
    levels: str


@dataclass
class Worst:
    number: int
    when: str
    what: str                   # what is wrong with it, in words
    svg: str                    # picture_svg of it
    packets: list = field(default_factory=list)     # (check, kind, text, in error) per packet


@dataclass
class Report:
    title: str
    generated: datetime.datetime
    source: str                 # where the captures came from: `simulated scope`, `OWON HDS2202S on USB`, a file
    summary: list = field(default_factory=list)     # (name, value)
    limits: list = field(default_factory=list)      # LimitRow
    levels: list = field(default_factory=list)      # LevelRow
    devices: list = field(default_factory=list)     # DeviceRow
    rdm: str = ""                                   # the RDM book's headline
    worst: list = field(default_factory=list)       # Worst
    notes: list = field(default_factory=list)       # what a reader has to know to read it right

    @property
    def failed(self):
        return [r for r in self.limits if not r.ok] + [r for r in self.levels if r.ok is False] + \
            [d for d in self.devices if d.ok is False or d.bad or d.missed]


STYLE = """
body{margin:0;background:#f4f6f8;color:#1b2430;font:14px/1.45 "Segoe UI",Inter,Helvetica,Arial,sans-serif}
main{max-width:1000px;margin:0 auto;padding:28px 24px 40px;background:#fff}
h1{font-size:22px;margin:0 0 2px}h2{font-size:12px;letter-spacing:.06em;text-transform:uppercase;margin:30px 0 8px;color:#1b2430}
p{margin:6px 0}.muted{color:#5b6875}.mono,td.n,th.n{font-family:Consolas,"Cascadia Mono","DejaVu Sans Mono",monospace;font-size:12.5px}
.verdict{margin:16px 0 0;padding:10px 14px;border-radius:6px;font-weight:600;border:1px solid}
.pass{color:#11632b;background:#e8f6ec;border-color:#9ad3aa}.fail{color:#9b1c1c;background:#fdecec;border-color:#f0a8a8}
table{border-collapse:collapse;width:100%;margin:4px 0}th,td{text-align:left;padding:5px 10px 5px 0;border-top:1px solid #dde3e9;vertical-align:top}
th{font-weight:600;font-size:12px;color:#5b6875;border-top:0}td.n,th.n{text-align:right}
td.ok{color:#11632b}td.bad{color:#9b1c1c;font-weight:600}td.none{color:#5b6875}
dl{display:grid;grid-template-columns:220px 1fr;gap:3px 12px;margin:8px 0}dt{color:#5b6875}dd{margin:0}
figure{margin:14px 0 18px;page-break-inside:avoid}figcaption{margin:0 0 5px}figure svg{display:block;max-width:100%;height:auto;border-radius:4px}
figure ul{margin:5px 0 0;padding:0;list-style:none;font-family:Consolas,monospace;font-size:12px;color:#5b6875}
li.bad{color:#9b1c1c}footer{margin-top:30px;border-top:1px solid #dde3e9;padding-top:10px;font-size:12.5px;color:#5b6875}
@media print{body{background:#fff}main{padding:0}}
""".strip()


def _cell(text, kind=""):
    attribute = f' class="{kind}"' if kind else ""
    return f"<td{attribute}>{html.escape(str(text))}</td>"


def _result(ok, text):
    if ok is None:
        return _cell(text, "none")
    return _cell(("✓ " if ok else "✗ ") + text, "ok" if ok else "bad")


def _table(head, rows):
    cells = "".join(("<th class=\"n\">" if right else "<th>") + html.escape(name) + "</th>" for name, right in head)
    return f"<table><thead><tr>{cells}</tr></thead><tbody>{''.join(f'<tr>{row}</tr>' for row in rows)}</tbody></table>"


def report_html(report):
    """The report as one HTML document (see the module text)."""
    e = html.escape
    failed = report.failed
    out = ['<!DOCTYPE html>', '<html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           f"<title>{e(report.title)} · bus report</title>", f"<style>{STYLE}</style></head><body><main>",
           f"<h1>{e(report.title)}</h1>",
           f'<p class="muted">DMX512 / RDM bus report · {e(report.source)} · written {report.generated:%Y-%m-%d %H:%M}</p>']
    if not report.limits and not report.devices and not report.levels:
        out.append('<p class="verdict fail">Nothing to judge: no packet with a break was captured in this session.</p>')
    elif failed:
        out.append(f'<p class="verdict fail">✗ {len(failed)} check{"" if len(failed) == 1 else "s"} outside the limits in '
                   'what was captured. See the rows marked below.</p>')
    else:
        out.append('<p class="verdict pass">✓ Nothing outside the limits in what was captured.</p>')
    out.append("<h2>Summary</h2><dl>" + "".join(f"<dt>{e(name)}</dt><dd>{e(str(value))}</dd>" for name, value in report.summary)
               + "</dl>")
    out.append("<h2>Timing against the DMX and RDM limits</h2>")
    if report.limits:
        out.append(_table((("Sender", 0), ("Measure", 0), ("Min", 1), ("Mean", 1), ("Max", 1), ("Limit", 0), ("Values", 1),
                           ("Result", 0)),
                          [_cell(r.sender) + _cell(r.measure) + _cell(r.lowest, "n") + _cell(r.mean, "n") + _cell(r.highest, "n")
                           + _cell(r.limit) + _cell(units.thousands(r.count), "n") + _result(r.ok, "pass · " + r.result if r.ok
                                                                                            else "FAIL · " + r.result)
                           for r in report.limits]))
    else:
        out.append('<p class="muted">No timing value was recorded.</p>')
    out.append("<h2>Levels per sender</h2>")
    if report.levels:
        out.append(_table((("Sender", 0), ("", 0), ("Levels", 0), ("Result", 0)),
                          [_cell(r.name) + _cell(r.source, "mono") + _cell(r.levels, "mono") +
                           _result(r.ok, ("pass · " if r.ok else "FAIL · " if r.ok is False else "") + r.note)
                           for r in report.levels]))
    else:
        out.append('<p class="muted">No level was measured.</p>')
    out.append("<h2>RDM devices seen answering</h2>")
    if report.rdm:
        out.append(f'<p class="muted">{e(report.rdm)}</p>')
    if report.devices:
        out.append(_table((("Responder", 0), ("Mfr", 0), ("Last seen", 0), ("Good", 1), ("Bad", 1), ("No reply", 1), ("NACK", 1),
                           ("Delay min / last / max", 0), ("Result", 0), ("Levels", 0)),
                          [_cell(d.uid, "mono") + _cell(d.manufacturer, "mono") + _cell(d.last_seen) + _cell(d.good, "n")
                           + _cell(d.bad, "n bad" if d.bad else "n") + _cell(d.missed, "n bad" if d.missed else "n")
                           + _cell(d.nacks, "n") + _cell(d.delay, "mono")
                           + _result(d.ok, ("pass · " if d.ok else "FAIL · " if d.ok is False else "") + d.result)
                           + _cell(d.levels, "mono") for d in report.devices]))
    else:
        out.append('<p class="muted">No device was seen answering with a reply that could be relied on.</p>')
    out.append("<h2>The worst captures</h2>")
    if report.worst:
        for w in report.worst:
            packets = "".join(("<li class=\"bad\">" if bad else "<li>") + f"{e(check)} · {e(kind)} · {e(text)}</li>"
                              for check, kind, text, bad in w.packets)
            out.append(f"<figure><figcaption><strong>Capture {units.thousands(w.number)}</strong> · {e(w.when)} · {e(w.what)}"
                       f"</figcaption>{w.svg}<ul>{packets}</ul></figure>")
    else:
        out.append('<p class="muted">No kept capture carries an error.</p>')
    out.append("<footer>" + "".join(f"<p>{e(note)}</p>" for note in report.notes) + "</footer>")
    out.append("</main></body></html>")
    return "\n".join(out) + "\n"


LIMITS_NOTE = ("Limits: controller break " + limits.CONTROLLER_BREAK.text + ", mark after break " + limits.CONTROLLER_MAB.text +
               ", bit rate " + limits.BIT_RATE.text + "; responder delay " + limits.RESPONSE_DELAY.text + ", break " +
               limits.RESPONDER_BREAK.text + ", mark after break " + limits.RESPONDER_MAB.text + "; A − B " +
               limits.DIFF_MARK.text + " when driven, " + limits.DIFF_IDLE.text + " on the idle bus. They come from "
               "published summaries of E1.11 and E1.20, not from the standards themselves.")
