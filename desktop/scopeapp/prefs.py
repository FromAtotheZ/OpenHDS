"""The app's own settings that outlive a run: one JSON file next to the sessions folder (settings.json). First user
(2026-12-07): what compact mode shows, per page. Read when needed, written when a setting changes; a file that cannot
be read or written counts as none - the app then shows its defaults and goes on."""
import json
import os

from . import session

PATH = os.path.join(os.path.dirname(session.DEFAULT_DIR), "settings.json")


def load():
    """Everything in the file, {} when there is none or it is not ours."""
    try:
        with open(PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(data):
    """Write it whole (through a temporary file: a crash leaves the old one). False when it cannot be written."""
    tmp = PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, PATH)
        return True
    except OSError:
        return False


def compact_parts(page, keys):
    """The parts of `page` compact mode shows: the saved ones it knows, in `keys`' order; all of them when none is
    saved (or none of the saved ones is a part any more)."""
    saved = load().get("compact", {})
    chosen = saved.get(page) if isinstance(saved, dict) else None
    kept = [k for k in keys if isinstance(chosen, list) and k in chosen]
    return kept or list(keys)


def set_compact_parts(page, parts):
    data = load()
    compact = data.get("compact") if isinstance(data.get("compact"), dict) else {}
    compact[page] = list(parts)
    data["compact"] = compact
    return save(data)
