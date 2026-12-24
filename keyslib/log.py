"""What used your keys: one line per use, in ~/.local/state/keys/log.jsonl.

Key names, the program's name, who ran it, and the folder. Never a value, and
never a command's arguments, which can hold one. `keys log --off` stops it.
"""

import contextlib
import datetime as dt
import fcntl
import json
import os

from . import files
from .detect import looks_like_secret
from .nudge import PANEL, by_agent, may_prompt

SETTING = "log"
MAX_BYTES = 512 * 1024


def path():
    return os.path.join(files.state_home(), "keys", "log.jsonl")


def _safe(text):
    """A key typed in the wrong place, or `VAR=value`, isn't written down."""
    return "(not shown)" if looks_like_secret(text) or "=" in text or len(text.split()) > 1 else text[:64]


def enabled():
    return files.setting(SETTING) is not False


def who():
    return "the panel" if os.environ.get(PANEL) else by_agent() or ("you" if may_prompt() else "a program")


@contextlib.contextmanager
def _file():
    os.makedirs(os.path.dirname(path()), mode=0o700, exist_ok=True)
    fd = os.open(path(), os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield f


def record(did, names, program="", refused=False):
    """Never stops the command: a full disk mustn't keep a key from its user."""
    if not names or not enabled():
        return
    program = os.path.basename(program)
    entry = {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "did": did,
             "keys": sorted({_safe(n) for n in names}), "by": who()}
    if program:
        entry["program"] = _safe(program)
    if refused:
        entry["refused"] = True
    with contextlib.suppress(OSError):
        entry["folder"] = os.getcwd()
    line = json.dumps(entry).encode() + b"\n"
    with contextlib.suppress(OSError), _file() as f:
        if f.seek(0, os.SEEK_END) + len(line) > MAX_BYTES:  # the older half goes
            f.seek(MAX_BYTES // 2)
            f.readline()
            kept = f.read()
            f.truncate(0)
            f.write(kept)
        f.write(line)


def read():
    """The entries, oldest first. A line that can't be read is left out."""
    try:
        with open(path(), "rb") as f:
            lines = f.read(2 * MAX_BYTES).splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            e = json.loads(line)
            if isinstance(e, dict) and isinstance(e["keys"], list) and dt.datetime.fromisoformat(e["at"]):
                out.append(e)
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
    return out


def clear():
    try:
        os.unlink(path())
        return True
    except FileNotFoundError:
        return False
