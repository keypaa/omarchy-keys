"""The Omarchy-style password window (PasswordWindow.qml), from the CLI.

The running shell shows it and hands what's typed to `keys _unlock` or
`keys _create`; the command that asked only learns how it went.
"""

import time

from .model import KeysError

TARGET = "keypaa.keys"
POLL = 0.15
LOST = 30  # unanswered polls in a row: the shell is gone, or restarting


def ask(mode, sleep=time.sleep):
    """Show the window (one of PasswordWindow.qml's modes) and wait for it to close. True
    when the password did what it was for, False when not, None when there's no such
    window: no Omarchy shell, or one without this panel."""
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
        missed = 0 if state == "open" else missed + 1
        sleep(POLL)
    return False
