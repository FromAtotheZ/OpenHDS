"""Numbers as the UI prints them: `2.00 V`, `500 µs`, `1 MSa/s`, `27 305`, `14:03:05.204`."""
import math

MINUS = "−"
MICRO = "µ"


def thousands(n):
    """27305 -> `27 305`."""
    return f"{int(n):,}".replace(",", " ")


def _three(value):
    """Three significant digits the way the scope shows them: 2.00, 20.0, 200."""
    a = abs(value)
    if a >= 99.95:
        return f"{value:.0f}"
    if a >= 9.995:
        return f"{value:.1f}"
    return f"{value:.2f}"


def volts(value, signed=False):
    """`2.00 V`, `200 mV`, and with signed=True `+2.40 V`, `−1.58 V`; a dash for None."""
    if value is None or not math.isfinite(value):
        return "–"
    a = abs(value)
    if signed:
        return f"{MINUS if value < 0 else '+'}{a:.2f} V"
    text, unit = (_three(a * 1000), "mV") if 0 < a < 0.9995 else (_three(a), "V")
    return f"{MINUS if value < 0 else ''}{text} {unit}"


def volts2(value):
    """Volts with two decimals whatever the size: 0.30 V, −0.32 V (readings side by side)."""
    if value is None or not math.isfinite(value):
        return "–"
    return f"{MINUS if value < 0 else ''}{abs(value):.2f} V"


def seconds(value):
    """A duration with its natural unit: `500 µs`, `2.31 ms`, `1 s`."""
    if value is None or not math.isfinite(value):
        return "–"
    a = abs(value)
    for factor, unit in ((1.0, "s"), (1e-3, "ms"), (1e-6, f"{MICRO}s"), (1e-9, "ns")):
        if a >= factor * 0.9995 or unit == "ns":
            x = value / factor
            if abs(x - round(x)) < 1e-6 or abs(x) >= 99.95:
                text = f"{x:.0f}"
            else:
                text = f"{x:.2f}" if abs(x) < 9.995 else f"{x:.1f}"
            return f"{text.replace('-', MINUS)} {unit}"


def micros(us):
    """Microseconds as timing figures are shown: `180 µs`, `2.31 ms`."""
    if us is None:
        return "–"
    if abs(us) >= 1000:
        return f"{us / 1000:.2f} ms"
    return f"{us:.0f} {MICRO}s"


def millis(seconds_, digits=3):
    """Seconds as `0.400 ms`."""
    return f"{seconds_ * 1e3:.{digits}f} ms"


def sample_rate(value):
    """`1 MSa/s`, `250 kSa/s`."""
    for factor, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, "")):
        if value >= factor:
            return f"{value / factor:g} {prefix}Sa/s"
    return f"{value:g} Sa/s"


def hertz(value, digits=3):
    """A frequency with `digits` significant digits and its natural unit: `125 Hz`, `10.0 kHz`,
    `1.00 MHz`; hertz(10002.3, 5) is `10.002 kHz`. A dash for None."""
    if value is None or not math.isfinite(value):
        return "–"
    if value == 0:
        return "0 Hz"
    rounded = float(f"{abs(value):.{digits}g}")         # first to the digits, so 999.96 Hz becomes 1.00 kHz
    for factor, unit in ((1e6, "MHz"), (1e3, "kHz"), (1.0, "Hz")):
        if rounded >= factor or unit == "Hz":
            x = rounded / factor
            places = max(0, digits - 1 - int(math.floor(math.log10(x))))
            return f"{MINUS if value < 0 else ''}{x:.{places}f} {unit}"


def divisions(value):
    """`+1.00 div`, `−1.33 div`."""
    return f"{MINUS if value < 0 else '+'}{abs(value):.2f} div"


def clock(when, millis_=False):
    """A datetime as `14:03:05` or `14:03:05.204`."""
    text = when.strftime("%H:%M:%S")
    return f"{text}.{when.microsecond // 1000:03d}" if millis_ else text


def elapsed(seconds_):
    """`0:54`, `1:00:00`."""
    s = int(max(0, seconds_))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def megabytes(n):
    return f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n / 1e3:.0f} kB"


def depth(points):
    """4000 -> `4 k`."""
    return f"{points // 1000} k" if points % 1000 == 0 else str(points)
