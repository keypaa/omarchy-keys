"""keys backup: a copy of the vault somewhere else, checked to open.

The vault is encrypted already, so the copy is the same bytes. What this adds to
`cp`: a damaged or older vault isn't copied, what was written is read back, no
earlier copy is lost, and `keys remind` says when the last one is out of date.
"""

import datetime as dt
import os

from . import files, vault
from .model import KeysError
from .stores import uses_vault
from .ui import count, say, tilde, warn

OLD = 30  # days, for a copy and between two reminders


def state_path():
    return os.path.join(files.state_home(), "keys", "backup.json")


def last():
    """{"folder", "file", "day", "id", "saves", maybe "reminded"} of the last one, or {}."""
    state = files.load(state_path())
    return state if all(isinstance(state.get(k), str) for k in ("folder", "file", "day")) else {}


def _days(since, today):
    try:
        return (today - dt.date.fromisoformat(since)).days
    except (TypeError, ValueError):
        return OLD


def outdated(today=None):
    """Whether the last copy is old, and the vault changed since. Asks nothing
    of the vault, which may be locked."""
    state = last()
    return bool(state) and uses_vault() and _days(state["day"], today or dt.date.today()) >= OLD and \
        vault.last_used() != (state.get("id"), state.get("saves"))


def remind(send, today=None):
    """What the daily timer runs. -> whether it reminded."""
    today, state = today or dt.date.today(), last()
    if not outdated(today) or ("reminded" in state and 0 <= _days(state["reminded"], today) < OLD):
        return False
    if not send("Back up your API keys", "They changed since the last copy, from %s. Run: keys backup\n"
                "Turn reminders off: keys remind off" % state["day"]):
        return False
    files.save(state_path(), dict(state, reminded=today.isoformat()))
    return True


def cmd_backup(store, args):
    if not uses_vault():
        raise KeysError("this copies keys' own vault, and your keys are in GNOME Keyring. To move them: "
                        "keys encrypt --vault")
    folder = args.folder or last().get("folder")
    if not folder:
        raise KeysError("say where to: keys backup FOLDER. Another disk, or a USB stick, is best")
    # Never made here: a stick that isn't connected would leave a folder on this disk.
    if not os.path.isdir(folder):
        raise KeysError("%s %s" % (tilde(folder), "is a file; give a folder" if os.path.exists(folder)
                                   else "isn't there. Is its disk connected?"))
    folder, today = os.path.realpath(folder), dt.date.today().isoformat()
    n = len(store.list())  # opens it
    target, vault_id, saves, others = store.backup(folder, "keys-backup-" + today)
    files.save(state_path(), {"folder": folder, "file": target, "day": today, "id": vault_id, "saves": saves})
    say("Copied the vault, with %s, and checked that the copy opens:\n  %s" % (count(n), tilde(target)))
    say("It's encrypted: only your password or recovery code opens it. To take keys from it, on any computer:\n"
        "  keys import FILE")
    if os.stat(folder).st_dev == os.stat(os.path.dirname(os.path.realpath(vault.default_path()))).st_dev:
        warn("that's on the same disk as your keys: if the disk fails, both are lost. A USB stick is safer")
    if others:
        warn("%s there with another password, maybe your old one: %s. Delete what you no longer need"
             % ("a copy is" if len(others) == 1 else "%d copies are" % len(others), ", ".join(others)))
    return 0
