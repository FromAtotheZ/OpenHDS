"""Session files: the kept captures of a session with their settings, pins and labels, the session
log and the statistics, in one file that opens again without the scope.

Format (version 1), a numpy `.npz` archive (a zip file; `numpy.load` reads it, pickle is not used):

    meta            one string: JSON, described below
    c<number>_1     the CH1 record of capture <number>, signed 8-bit codes   (absent if not read)
    c<number>_2     the CH2 record

    meta = {
      "format": "scopeapp-session", "version": 1,
      "name": "2026-12-01 bench", "started": ISO time, "saved": ISO time,
      "taken": captures taken in the session (more than were kept),
      "captures": [ { "number", "time" (ISO), "sample_rate", "timebase", "read" ("pair" / "single"),
                      "hoffset", "trigger": {"channel", "level", "edge"}, "pinned", "label", "extra",
                      "channels": [ {"on", "scale", "offset", "coupling", "probe"}, {...} ] }, ... ],
      "log":   the session log (sessionlog.SessionLog.to_json),
      "stats": the statistics (stats.SessionStats.to_json),
      "decoder": {"signal", "polarity"}, "hunt": hunt.HuntSettings.to_json,
      "rdm":   the RDM transactions and the device list (transactions.Book.to_json),
      "recorder": the long-run recorder's settings and counts (recorder.Recorder.to_json)
    }

"rdm" and "recorder" came later; a file without them opens with both empty. A capture's "extra" may
carry "kept": why the recorder kept it (`hit: NACK`, `error`, `sample`).

Volts of a sample = (code - offset) * scale / 25; time of sample k = k / sample_rate.
"""
import datetime
import json
import os
from dataclasses import asdict, dataclass, field

import numpy as np

from .capture import Capture, ChannelSetup

FORMAT, VERSION = "scopeapp-session", 1
SUFFIX = ".scopesession.npz"
DEFAULT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sessions")


class SessionError(ValueError):
    """Not a session file this version can read."""


@dataclass
class Session:
    name: str
    started: datetime.datetime
    captures: list = field(default_factory=list)
    taken: int = 0
    log: dict = field(default_factory=dict)         # SessionLog.to_json()
    stats: dict = field(default_factory=dict)       # SessionStats.to_json()
    decoder: dict = field(default_factory=dict)
    hunt: dict = field(default_factory=dict)
    path: str = ""
    rdm: dict = field(default_factory=dict)         # transactions.Book.to_json()
    recorder: dict = field(default_factory=dict)    # recorder.Recorder.to_json()
    saved: object = None                            # when the file was written (set by load)


def default_name(now=None):
    return f"{(now or datetime.datetime.now()):%Y-%m-%d} bench"


def path_for(name, folder=None):
    safe = "".join(ch if ch.isalnum() or ch in " -_." else "_" for ch in name).strip() or "session"
    return os.path.join(folder or DEFAULT_DIR, safe + SUFFIX)


def _capture_meta(c):
    return {"number": c.number, "time": c.time.isoformat(), "sample_rate": c.sample_rate, "timebase": c.timebase,
            "read": c.read, "hoffset": c.hoffset,
            "trigger": {"channel": c.trigger_channel, "level": c.trigger_level, "edge": c.trigger_edge},
            "pinned": c.pinned, "label": c.label, "extra": c.extra, "channels": [asdict(ch) for ch in c.channels]}


def save(path, session):
    """Write the session to `path` (the folder is made if needed). Returns the path."""
    arrays = {}
    for c in session.captures:
        for channel, codes in ((1, c.ch1), (2, c.ch2)):
            if codes is not None:
                arrays[f"c{c.number}_{channel}"] = np.asarray(codes, dtype=np.int8)
    meta = {"format": FORMAT, "version": VERSION, "name": session.name, "started": session.started.isoformat(),
            "saved": datetime.datetime.now().isoformat(), "taken": session.taken,
            "captures": [_capture_meta(c) for c in session.captures], "log": session.log, "stats": session.stats,
            "decoder": session.decoder, "hunt": session.hunt, "rdm": session.rdm, "recorder": session.recorder}
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    temp = path + ".part"
    with open(temp, "wb") as f:
        np.savez_compressed(f, meta=np.array(json.dumps(meta)), **arrays)
    os.replace(temp, path)
    return path


def _meta(archive, path):
    try:
        meta = json.loads(str(archive["meta"][()]))
    except (KeyError, ValueError) as e:
        raise SessionError(f"{os.path.basename(path)} is not a session file: {e}") from None
    if meta.get("format") != FORMAT:
        raise SessionError(f"{os.path.basename(path)} is not a session file")
    if int(meta.get("version", 0)) > VERSION:
        raise SessionError(f"{os.path.basename(path)} was written by a newer version (format {meta.get('version')})")
    return meta


def load(path):
    """Read a session file. Raises SessionError for anything that is not one."""
    try:
        archive = np.load(path, allow_pickle=False)
    except (OSError, ValueError) as e:
        raise SessionError(f"{os.path.basename(path)} cannot be read: {e}") from None
    with archive:
        meta = _meta(archive, path)
        captures = []
        for m in meta.get("captures", []):
            number = int(m["number"])
            codes = [np.array(archive[key], dtype=np.int8) if key in archive.files else None
                     for key in (f"c{number}_1", f"c{number}_2")]
            trigger = m.get("trigger", {})
            captures.append(Capture(number, datetime.datetime.fromisoformat(m["time"]), float(m["sample_rate"]),
                                    float(m["timebase"]), tuple(ChannelSetup(**ch) for ch in m["channels"]),
                                    codes[0], codes[1], read=m.get("read", "pair"), hoffset=int(m.get("hoffset", 0)),
                                    trigger_channel=trigger.get("channel", "CH1"), trigger_level=trigger.get("level"),
                                    trigger_edge=trigger.get("edge", "RISe"), pinned=bool(m.get("pinned")),
                                    label=m.get("label", ""), extra=m.get("extra", {})))
    return Session(meta.get("name", ""), datetime.datetime.fromisoformat(meta["started"]), captures,
                   int(meta.get("taken", len(captures))), meta.get("log", {}), meta.get("stats", {}),
                   meta.get("decoder", {}), meta.get("hunt", {}), path, meta.get("rdm", {}), meta.get("recorder", {}),
                   datetime.datetime.fromisoformat(meta["saved"]) if meta.get("saved") else None)


@dataclass
class Listing:
    """One line of the list of saved sessions."""
    path: str
    name: str
    started: datetime.datetime
    seconds: float
    kept: int
    errors: int
    coverage: float             # 0..1, or None


def describe(path):
    """The Listing of a session file without loading its captures."""
    with np.load(path, allow_pickle=False) as archive:
        meta = _meta(archive, path)
    log, stats = meta.get("log", {}), meta.get("stats", {})
    wall = float(stats.get("wall_seconds", 0))
    return Listing(path, meta.get("name", os.path.basename(path)), datetime.datetime.fromisoformat(meta["started"]),
                   wall or float(log.get("seconds", 0)), len(meta.get("captures", [])), int(log.get("errors", 0)),
                   float(stats.get("bus_seconds", 0)) / wall if wall > 0 else None)


def saved_sessions(folder=None):
    """The session files of a folder, newest first. Files that are not sessions are left out."""
    folder = folder or DEFAULT_DIR
    out = []
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.endswith(SUFFIX):
                try:
                    out.append(describe(os.path.join(folder, name)))
                except (SessionError, OSError, ValueError, KeyError):
                    continue
    return sorted(out, key=lambda s: s.started, reverse=True)
