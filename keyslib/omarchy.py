"""Talk to the running Omarchy shell, for its clipboard history.

Omarchy's clipboard manager records every copy that isn't marked sensitive,
and a key copied from a provider's web page isn't. It keeps the history in
memory (its file is written, never re-read), so the only way to take a key
out is to ask the running manager.

That goes over the shell's IPC socket, the one `omarchy-shell` uses, and
not through `omarchy-shell` itself: its arguments would put the key in argv,
where any process can read it in `ps`.

The manager has no "remove this text", so: filter its list to the key,
remove the rows that are exactly the key, clear the filter. Every step is
checked against the history file, and nothing else is ever removed.
"""

import hashlib
import json
import os
import socket
import time

from . import sysclip

TARGET = "omarchy.clipboard"
ROWS = 50            # the manager shows at most 50 rows for a filter
TEXT_LIMIT = 8192    # and searches only the first 8192 characters of an entry


def socket_path():
    """The shell's IPC socket, located the way omarchy-shell does."""
    root = os.environ.get("OMARCHY_PATH") or "/usr/share/omarchy"
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    display = os.environ.get("WAYLAND_DISPLAY", "")
    full = display if display.startswith("/") else os.path.join(runtime, display)
    if not display or not os.path.exists(full):
        sockets = [p for p in os.listdir(runtime) if p.startswith("wayland-") and not p.endswith(".lock")] \
            if os.path.isdir(runtime) else []
        if not sockets:
            return None
        display = max(sockets, key=lambda p: os.path.getmtime(os.path.join(runtime, p)))
    digest = hashlib.md5(("%s/shell\n%s" % (root, display)).encode()).hexdigest()
    path = os.path.join(runtime, "omarchy-shell-%s.sock" % digest[:16])
    return path if os.path.exists(path) else None


def call(method, arg="", timeout=2.0):
    """`shell call omarchy.clipboard METHOD ARG` -> its answer, or None."""
    path = socket_path()
    fields = ["shell", "call", TARGET, method, arg]
    if path is None or any("\x1e" in f or "\x1f" in f for f in fields):
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(path)
            s.sendall(("\x1f".join(fields) + "\x1e").encode())
            reply = b""
            while not reply.endswith(b"\x1e"):
                chunk = s.recv(4096)
                if not chunk:
                    break
                reply += chunk
    except OSError:
        return None
    reply = reply.decode("utf-8", "replace")
    if not reply.startswith("OK\x1f") or not reply.endswith("\x1e"):
        return None
    answer = reply[3:-1]
    return None if answer in ("unknown", "error") else answer


def load_history(path=sysclip.HISTORY):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) else None


def _entries(history):
    """The history as the manager lists it: (type, text) for every valid entry."""
    out = []
    for e in history:
        if isinstance(e, str):
            if e.strip():
                out.append(("text", e))
        elif isinstance(e, dict) and e.get("type") == "text" and isinstance(e.get("text"), str):
            if e["text"].strip():
                out.append(("text", e["text"]))
        elif isinstance(e, dict) and e.get("type") == "image" and e.get("path"):
            out.append(("image", ""))
    return out


def rows_to_remove(history, secret):
    """Indices, among the rows the manager shows for the filter `secret`, of
    the entries that are exactly the key."""
    needle = secret.strip().lower()
    rows = []
    for kind, text in _entries(history):
        if kind != "text" or needle not in text[:TEXT_LIMIT].lower():
            continue
        if len(rows) >= ROWS:
            break
        rows.append(text.strip() == secret)
    return [i for i, exact in enumerate(rows) if exact]


def _wait_for(predicate, timeout=1.5):
    end = time.monotonic() + timeout
    while True:
        if predicate():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)


def forget(secret, history_path=sysclip.HISTORY):
    """Remove every copy of `secret` from Omarchy's clipboard history.

    Returns how many it removed, or None if it couldn't (no Omarchy shell, or
    the history didn't change as expected).
    """
    history = load_history(history_path)
    if history is None:
        return None
    rows = rows_to_remove(history, secret)
    if not rows:
        return 0
    if call("setFilter", secret) is None:
        return None
    try:
        # Highest first, so the rows still to remove keep their positions.
        for row in reversed(rows):
            if call("removeDisplayIndex", str(row)) is None:
                return None
    finally:
        call("setFilter", "")
    gone = _wait_for(lambda: not sysclip.in_history(secret, history_path))
    return len(rows) if gone else None


def restore_previous(secret, history_path=sysclip.HISTORY):
    """Put the newest history entry back on the clipboard, if there is one and
    it isn't (and doesn't contain) the key. Returns whether it did."""
    history = load_history(history_path)
    entries = _entries(history or [])
    if not entries or secret in entries[0][1]:
        return False
    if call("setFilter", "") is None or call("copyIndex", "0") is None:
        return False

    def replaced():
        try:
            return sysclip.read() != secret
        except Exception:
            return True
    return _wait_for(replaced)
