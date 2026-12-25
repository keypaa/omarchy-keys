"""keys hook: stop a key before it's committed. keys log: what used your keys."""

import datetime as dt
import json
import os
import re
import shlex
import sys

from . import files, gitguard, log
from .model import KeysError, validate_name
from .ui import count, printable, say, tilde

MARK = "# Added by keys hook install"
LINE = "keys scan --staged || exit 1"


def _script(launcher):
    return """#!/bin/sh
%s: a commit with a key in it stops here.
# Take it out with: keys hook uninstall
if [ ! -x %s ]; then
  echo "keys: not found, so this commit wasn't searched for keys (.git/hooks/pre-commit)" >&2
  exit 0
fi
exec %s scan --staged
""" % (MARK, launcher, launcher)


def _hook():
    """This repo's pre-commit file, and why it isn't ours to write, or ''."""
    top = gitguard.git_top(os.getcwd())
    if top is None:
        raise KeysError("not in a git repository")
    folder, moved = gitguard.hooks_folder(top)
    path = os.path.join(folder, "pre-commit")
    if moved:
        return path, "this repo's git hooks are in %s (core.hooksPath), which another tool looks after" % printable(tilde(folder))
    if os.path.islink(path) or os.path.lexists(path) and not _ours(path):
        return path, "this repo already has a pre-commit hook"
    return path, ""


def _ours(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(4096)
        launcher = re.search(r"^exec (.+) scan --staged$", text, re.M)
        return bool(launcher) and text == _script(launcher[1])  # nothing added to it since
    except OSError:
        return False


def _calls_us(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return any("scan --staged" in line and not line.lstrip().startswith("#") for line in f.read(65536).splitlines())
    except OSError:
        return False


def cmd_hook(store, args):
    path, taken = _hook()
    if args.action == "status":
        on = _calls_us(path) and os.access(path, os.X_OK)
        say("On: a commit with a key in it stops." if on else "Off. Turn it on with: keys hook install")
        return 0 if on else 1
    if args.action == "uninstall":
        if taken or not os.path.lexists(path):
            say("The pre-commit hook here isn't as keys wrote it, so nothing was changed." if taken else "Not installed here.")
            return 0
        os.unlink(path)
        say("Removed. Commits in this repo aren't searched for keys any more.")
        return 0
    if taken:
        if _calls_us(path):
            say("Already on: this repo's own pre-commit hook does it.")
            return 0
        raise KeysError("%s, so nothing was changed. Add this line to it: %s" % (taken, LINE))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(_script(shlex.quote(files.LAUNCHER)))
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    say("On for this repo, on this computer: a commit with a key in it stops.")
    say("  It isn't part of the repo, so a new clone needs its own. To commit anyway, once: git commit --no-verify")
    return 0


def _when(at, now):
    then = dt.datetime.fromisoformat(at).astimezone()
    days = (now.date() - then.date()).days
    day = "today" if days == 0 else "yesterday" if days == 1 else then.strftime("%Y-%m-%d")
    return "%s %s" % (day, then.strftime("%H:%M"))


def _line(e, now):
    by, did, program = str(e.get("by", "?")), str(e.get("did", "?")), str(e.get("program", ""))
    what = {"run": "ran %s" % (program or "a command"), "env": "wrote a .env", "copy": "copied it",
            "check": "checked it", "rotate": "replaced it"}.get(did, did)
    if e.get("refused"):
        what = "was refused (%s)" % (program or did)
    folder = e.get("folder")
    return tuple(printable(x) for x in (_when(e["at"], now), ", ".join(map(str, e["keys"])), "%s %s" % (by, what),
                                        "in %s" % tilde(folder) if isinstance(folder, str) and did != "copy" else ""))


def cmd_log(store, args):
    if args.on or args.off:
        files.set_setting(log.SETTING, bool(args.on))
        say("keys writes down which key was used, when and by what. Never its value." if args.on
            else "keys no longer writes down what uses your keys. What it had is still there: keys log --clear")
        return 0
    if args.clear:
        say("Cleared." if log.clear() else "There was nothing to clear.")
        return 0
    if args.name:
        validate_name(args.name)
    entries = [e for e in log.read() if not args.name or args.name in e["keys"]]
    shown = entries[-args.number:] if args.number > 0 else entries
    if args.json:
        json.dump(shown, sys.stdout)
        sys.stdout.write("\n")
        return 0
    if not entries:
        say("Nothing yet%s." % (" for %s" % args.name if args.name else ""))
    rows = [_line(e, dt.datetime.now().astimezone()) for e in shown]
    widths = [max(map(len, column)) for column in zip(*rows)]
    for row in rows:
        say("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip())
    if len(shown) < len(entries):
        say("%s older: keys log -n 0 shows all" % count(len(entries) - len(shown), "use"))
    if not log.enabled():
        say("It's off: new uses aren't written down. Turn it on with: keys log --on")
    return 0
