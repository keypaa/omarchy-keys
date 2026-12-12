"""Reading the clipboard, for saving a key you just copied on a provider's site.

The browser that copied it didn't mark it sensitive, so the clipboard history
may have recorded it. Omarchy keeps that history in a JSON file; `in_history`
checks it (comparing in memory, printing nothing) so `keys` can say exactly
what to delete.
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


def clear_if(secret):
    """Empty the clipboard if it still holds `secret`. Returns whether it did.

    Not `wl-copy --clear`: Omarchy's clipboard manager re-offers the last
    history entry as soon as the clipboard is empty, which would put the key
    straight back. An empty copy marked sensitive keeps the clipboard owned,
    empty, and out of the history.
    """
    try:
        if read() != secret:
            return False
    except KeysError:
        return False
    subprocess.run(["wl-copy", "--sensitive", "--type", "text/plain"], input=b"",
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def in_history(secret, path=HISTORY):
    """Whether Omarchy's clipboard history holds `secret`."""
    try:
        with open(path, encoding="utf-8") as f:
            entries = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(entries, list):
        return False
    return any(isinstance(e, dict) and isinstance(e.get("text"), str) and e["text"].strip() == secret
               for e in entries)
