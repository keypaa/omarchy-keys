"""When the keyring is locked: ask the user, and tell the panel once it's open.

A program that isn't in a terminal (an agent, a script) never opens the
password window: it gets an error, and the user gets a notification that opens
the window when clicked. It stays for SECONDS and there's none within SECONDS
of the last, so however often the program retries, one is on screen at most.

Both are empty files in the session's runtime folder, gone at logout:
keys-asked (a notification was sent) and keys-unlocked (the panel watches it,
to turn its lock back into a key).
"""

import os
import sys
import time

from .files import LAUNCHER

# The commands a program uses keys with. The rest are the user's own, or run
# by a timer, and an error is enough.
COMMANDS = {"run", "env", "list", "ls", "vars", "projects", "check", "init", "scan", "unlock"}
SECONDS = 30  # the longest Omarchy shows one that closes by itself
# Set by coding agents in the commands they run, some of them in a pseudo-
# terminal, which would pass for the user's.
AGENTS = {"CLAUDECODE": "Claude Code", "CODEX_THREAD_ID": "Codex", "CURSOR_AGENT": "Cursor",
          "GEMINI_CLI": "Gemini CLI", "OPENCODE": "OpenCode", "PI_CODING_AGENT": "Pi", "AI_AGENT": "An agent"}
# Set by Panel.qml, which shows the lock itself.
PANEL = "KEYS_PANEL"
GLYPH = "\U000F033E"  # md-lock


def _path(name):
    folder = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(folder, name) if folder else None


def _touch(path):
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600))
        os.utime(path)
        return True
    except OSError:
        return False


def by_agent():
    """The coding agent running this, or None."""
    return next((agent for name, agent in AGENTS.items() if os.environ.get(name)), None)


def may_prompt():
    """Whether a locked keyring may ask for its password: only a person at a
    terminal, never the panel, a timer or an agent."""
    return sys.stdin.isatty() and sys.stderr.isatty() and not by_agent()


def ask(command, send=None):
    """Notify the user that `command` met a locked keyring. Whether they've
    been asked, now or in the last SECONDS."""
    if command not in COMMANDS or os.environ.get(PANEL):
        return False
    path = _path("keys-asked")
    if path is None:
        return False
    try:
        if 0 <= time.time() - os.stat(path).st_mtime < SECONDS:
            return True
    except OSError:
        pass
    # Marked first: if that fails, a retrying script would notify every time.
    if not _touch(path):
        return False
    if send is None:
        from .remind import notify as send
    # Omarchy shows two lines of about 45 characters, and cuts the rest.
    if send("A program needs your API keys", "`keys %s` stopped. Click to unlock,\n"
            "or ignore this if you didn't expect it." % command, glyph=GLYPH, seconds=SECONDS,
            command=[LAUNCHER, "unlock"]):
        return True
    os.unlink(path)
    return False


def just_unlocked():
    """The user just typed the password: tell the panel, and send the reminders
    that couldn't be while the keys were locked."""
    from . import remind
    unlocked()
    remind.catch_up(LAUNCHER)


def unlocked():
    """Something about the lock changed: every panel looks again."""
    asked, mark = _path("keys-asked"), _path("keys-unlocked")
    if mark is None:
        return
    try:
        os.unlink(asked)
    except OSError:
        pass
    _touch(mark)
