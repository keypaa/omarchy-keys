"""Reading the clipboard, for saving a key you just copied on a provider's site.

The browser that copied it didn't mark it sensitive, so Omarchy's clipboard
history recorded it. `scrub` takes it out of the history and, if the key is
still on the clipboard, puts back what you had copied before it.
"""

import json
import os
import subprocess

from .model import KeysError

HISTORY = os.path.expanduser("~/.local/state/omarchy/clipboard-history.json")


def read():
    try:
        out = subprocess.run(["wl-paste", "--no-newline", "--type", "text/plain"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
    except FileNotFoundError:
        raise KeysError("wl-paste not found (install wl-clipboard)")
    except subprocess.TimeoutExpired:
        raise KeysError("the clipboard didn't answer")
    if out.returncode != 0:
        raise KeysError("the clipboard is empty")
    try:
        return out.stdout.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise KeysError("the clipboard doesn't hold text")


def holds(secret):
    try:
        return read() == secret
    except KeysError:
        return False


def clear():
    """Empty the clipboard with an empty copy marked sensitive.

    Not `wl-copy --clear`: a clipboard manager may put its last entry back as
    soon as the clipboard is empty, and that could be the key.
    """
    subprocess.run(["wl-copy", "--sensitive", "--type", "text/plain"], input=b"",
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def scrub(secret):
    """Take the key out of the clipboard, and only the key.

    -> (removed, clipboard): how many copies left Omarchy's history (None if
    it couldn't ask), and "restored" (what you copied before is back),
    "cleared", or "untouched" (you've copied something else since: left alone).
    """
    from . import omarchy
    was_there = holds(secret)
    removed = omarchy.forget(secret)
    if not was_there:
        return removed, "untouched"
    if removed is not None and omarchy.restore_previous(secret):
        return removed, "restored"
    clear()
    return removed, "cleared"


def load_history(path=HISTORY):
    """Omarchy's clipboard history, or None when it can't be read."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, list) else None


def in_history(secret, path=HISTORY):
    """Whether Omarchy's clipboard history holds `secret`."""
    return any(isinstance(e, dict) and isinstance(e.get("text"), str) and e["text"].strip() == secret
               for e in load_history(path) or ())
