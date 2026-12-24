"""Would git commit this file? Asked before a .env full of secrets is written."""

import os

from .model import KeysError

# A repo's own settings can name a program for git to run, and a clone can
# hold a folder that git takes for a repo: neither gets a say here. Nor may git
# fetch what a repo lacks, which runs a program too.
GIT = ["git", "-c", "core.fsmonitor=false", "-c", "safe.bareRepository=explicit"]


def _git(directory, *args):
    import subprocess  # slow to load, and most commands never ask git
    try:
        return subprocess.run([*GIT, "-C", directory, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, errors="replace", env={**os.environ, "LC_ALL": "C", "GIT_NO_LAZY_FETCH": "1"})
    except FileNotFoundError:
        return None  # no git installed: nothing can be committed by it


def git_top(directory):
    top = _git(directory, "rev-parse", "--show-toplevel")
    return os.path.realpath(top.stdout.strip()) if top is not None and top.returncode == 0 else None


def repo_root():
    """The top of this git repository, or the current folder outside one."""
    return git_top(os.getcwd()) or os.getcwd()


def status(path):
    """'outside' (not in a git work tree), 'ignored', 'tracked' or 'exposed'."""
    path = os.path.abspath(path)
    directory, base = os.path.split(path)
    top = _git(directory, "rev-parse", "--show-toplevel")
    if top is None or (top.returncode != 0 and "not a git repository" in top.stderr):
        return "outside"
    if top.returncode != 0:
        return "exposed"  # git won't say (a repo that isn't yours, say)
    if _git(directory, "ls-files", "--error-unmatch", "--", base).returncode == 0:
        return "tracked"
    if _git(directory, "check-ignore", "-q", "--", base).returncode == 0:
        return "ignored"
    return "exposed"


def add_ignore(path):
    """Ignore `path` in the .gitignore beside it. Returns that .gitignore's path."""
    path = os.path.abspath(path)
    directory, base = os.path.split(path)
    gitignore = os.path.join(directory, ".gitignore")
    if os.path.islink(gitignore):
        raise KeysError("%s is a symlink: ignore %s in git yourself, then try again" % (os.path.relpath(gitignore), base))
    try:
        with open(gitignore, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        text = ""
    line = "/" + base
    if line not in text.splitlines():
        with open(gitignore, "a", encoding="utf-8") as f:
            if text and not text.endswith("\n"):
                f.write("\n")
            f.write("# Secrets written by `keys env`\n%s\n" % line)
    return gitignore


def ensure_safe(path, add_gitignore=False, force=False, say=print):
    """Refuse to put secrets where git would commit them, unless told to."""
    state = status(path)
    shown = os.path.relpath(path)
    if state in ("outside", "ignored") or force:
        return state
    if state == "tracked":
        raise KeysError("git already tracks %s, so its secrets would be committed. Untrack it first "
                        "(git rm --cached %s) and ignore it, or pass --force." % (shown, shown))
    if add_gitignore:
        gitignore = add_ignore(path)
        if status(path) != "ignored":
            raise KeysError("added %s to %s, but git still doesn't ignore it" % (shown, os.path.relpath(gitignore)))
        say("Ignored %s in %s" % (shown, os.path.relpath(gitignore)))
        return "ignored"
    raise KeysError("git would commit %s: it isn't in .gitignore. Pass --add-gitignore to ignore it, "
                    "or --force to write it anyway." % shown)
