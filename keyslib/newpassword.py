"""A new vault password: from the Omarchy window, or the terminal.

The window's `keys _new` hands what was typed to the `keys` that asked, over
a socket in the session's runtime folder, and only that one uses it.
"""

import contextlib
import fcntl
import getpass
import os
import socket
import sys
import threading

from . import strength, window
from .model import KeysError
from .ui import warn

LIMIT = 4096


def _path():
    folder = os.environ.get("XDG_RUNTIME_DIR")
    if not folder:
        raise KeysError("run this in your desktop session (XDG_RUNTIME_DIR is unset)")
    return os.path.join(folder, "keys-new-password")


def _connect(path):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(5)
    try:
        s.connect(path)
    except OSError:
        s.close()
        return None
    return s


def deliver(password):
    """From the window, to whoever is waiting."""
    s = _connect(_path())
    if s is None:
        raise KeysError("the command that asked for a password is gone; nothing was changed")
    with s:
        try:
            s.sendall(password.encode("utf-8"))
            s.shutdown(socket.SHUT_WR)
            if s.recv(2) == b"ok":
                return
        except OSError:
            pass
    raise KeysError("the command that asked didn't take the password; nothing was changed")


@contextlib.contextmanager
def _waiting():
    path, got = _path(), []
    lock = os.open(path + ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lock)
        raise KeysError("another keys command is asking for a new password; finish that one first") from None
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    server = socket.socket(socket.AF_UNIX)
    server.bind(path)
    os.chmod(path, 0o600)
    server.listen()

    def take():
        while not got:
            try:
                client = server.accept()[0]
            except OSError:
                return  # closed below
            with client:
                client.settimeout(5)
                data = b""
                with contextlib.suppress(OSError):
                    while len(data) <= LIMIT:
                        chunk = client.recv(LIMIT)
                        if not chunk:
                            break
                        data += chunk
                    if 0 < len(data) <= LIMIT:
                        got.append(data.decode("utf-8"))
                        client.sendall(b"ok")
    thread = threading.Thread(target=take, daemon=True)
    thread.start()
    try:
        yield got
    finally:
        with contextlib.suppress(OSError):
            server.shutdown(socket.SHUT_RDWR)
        server.close()
        thread.join(6)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
        os.close(lock)


def ask():
    """-> the password, or None when that was cancelled."""
    with _waiting() as got:
        asked = window.ask("new")
    if asked is not None:
        return got[0] if asked and got else None
    if not sys.stdin.isatty():
        raise KeysError("not a terminal: run this in one")
    while True:
        try:
            typed = getpass.getpass("New password (typing is hidden): ")
            if not typed:
                return None
            try:
                strength.refuse_weak(typed)
            except KeysError as e:
                warn("%s. Try again, or press Enter to cancel" % e)
                continue
            if getpass.getpass("Again: ") == typed:
                return typed
        except EOFError:
            return None
        warn("they weren't the same; try again, or press Enter to cancel")
