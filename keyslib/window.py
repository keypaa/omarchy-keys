"""The Omarchy-style password window (PasswordWindow.qml), from the CLI.

The running shell starts it, as a program of its own (`show`), which hands what's typed to `keys _unlock` or
`keys _create`; the command that asked only learns how it went.
"""

import os
import time

from .model import KeysError

TARGET = "keypaa.keys"
PR_SET_PDEATHSIG = 1
POLL = 0.15
LOST = 30  # unanswered polls in a row: the shell is gone, or restarting


MODES = ("unlock", "verify", "gnome", "create", "new")


def show(mode):
    """Become the program that shows the window (PasswordShell.qml), for the
    panel. A folder in the session's runtime folder gives it Omarchy's own look."""
    import ctypes
    import signal
    from . import files, memory
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if mode not in MODES or not runtime:
        return 2
    ours = os.getppid()
    # It ends with the shell that asked, and leaves no crash dump.
    ctypes.CDLL(None).prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
    if os.getppid() != ours:
        return 1
    memory.no_dump_after_exec()
    shell = os.path.join(os.environ.get("OMARCHY_PATH") or "/usr/share/omarchy", "shell")
    folder = os.path.join(runtime, "keys-window")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    links = {name: os.path.join(shell, name) for name in ("Commons", "Ui", "services")}
    links["shell.qml"] = os.path.join(files.REPO, "PasswordShell.qml")
    for name, target in links.items():
        path = os.path.join(folder, name)
        if not os.path.islink(path) or os.readlink(path) != target:
            tmp = "%s.%d" % (path, os.getpid())
            os.symlink(target, tmp)
            os.replace(tmp, path)
    os.environ.update(KEYS_WINDOW_FOLDER=files.REPO, KEYS_WINDOW_MODE=mode, QS_DISABLE_CRASH_HANDLER="1")
    try:
        os.execvp("quickshell", ["quickshell", "--no-color", "-p", folder])
    except OSError:
        return 1


def ask(mode, sleep=time.sleep):
    """Show the window (one of PasswordWindow.qml's modes) and wait for it to close. True
    when the password did what it was for, False when not, None when there's no such
    window: no Omarchy shell, one without this panel, or it couldn't open."""
    from . import omarchy
    if omarchy.request(TARGET, "askPassword", mode) != "ok":
        return None
    missed = 0
    while missed < LOST:
        state = omarchy.request(TARGET, "passwordState")
        if state in ("unlocked", "cancelled", "failed"):
            why = omarchy.request(TARGET, "passwordTrouble") if state == "failed" else None
            if why and why != "unknown":  # what `keys` itself said
                raise KeysError(why.removeprefix("keys: "))
            return state == "unlocked"
        if state == "broken":
            return None
        missed = 0 if state == "open" else missed + 1
        sleep(POLL)
    return False
