"""Would git commit this file? Asked before a .env full of secrets is written."""

import os

from .model import KeysError

# A repo's own settings can name a program for git to run, and a clone can
# hold a folder that git takes for a repo: neither gets a say here. Nor may git
# fetch what a repo lacks, which runs a program too.
GIT = ["git", "-c", "core.fsmonitor=false", "-c", "safe.bareRepository=explicit"]


def _git(directory, *args, errors="replace"):
    import subprocess  # slow to load, and most commands never ask git
    try:
        return subprocess.run([*GIT, "-C", directory, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, errors=errors, env={**os.environ, "LC_ALL": "C", "GIT_NO_LAZY_FETCH": "1"})
    except FileNotFoundError:
        return None  # no git installed: nothing can be committed by it


def git_top(directory):
    top = _git(directory, "rev-parse", "--show-toplevel")
    return os.path.realpath(top.stdout.strip()) if top is not None and top.returncode == 0 else None


def hooks_folder(top):
    """Where git looks for this repo's hooks, and whether a setting moved it."""
    moved = _git(top, "config", "--type=path", "--get", "core.hooksPath")
    found = _git(top, "rev-parse", "--git-path", "hooks")
    if found is None or found.returncode != 0:
        raise KeysError("git didn't say where this repo's hooks are")
    return (os.path.normpath(os.path.join(top, found.stdout.rstrip("\n"))),
            moved.returncode == 0)  # set to nothing, git runs no hook at all


def staged(directory):
    """What a commit would hold that the last one doesn't:
    [(path, blob, the blob it replaces)], or None outside a repo. A deleted file
    has no blob, a new one replaces none."""
    out = _git(directory, "diff", "--cached", "--raw", "-z", "--no-renames", "--no-abbrev", "--no-ext-diff",
               "--no-relative", "--ignore-submodules", errors="surrogateescape")
    if out is None or out.returncode != 0:
        return None
    parts, found = out.stdout.split("\0"), []
    for about, path in zip(parts[::2], parts[1::2]):
        _, mode, old, new, status = about.split(" ")
        if mode != "160000" and about[1:7] != "160000":
            found.append((path, None if status == "D" else new, None if status == "A" else old))
    return found


def merging(directory):
    """Whether the commit being made is a merge."""
    found = _git(directory, "rev-parse", "-q", "--verify", "MERGE_HEAD")
    return found is not None and found.returncode == 0


def blobs(directory, names, limit):
    """name -> its content, for git objects (or COMMIT:PATH); None past `limit` bytes."""
    import subprocess
    names, out = sorted(set(names)), {}
    if not names:
        return out
    with subprocess.Popen([*GIT, "-C", directory, "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={**os.environ, "LC_ALL": "C", "GIT_NO_LAZY_FETCH": "1"}) as git:
        for name in names:
            git.stdin.write(name.encode("utf-8", "surrogateescape") + b"\n")
            git.stdin.flush()
            about = git.stdout.readline().split()
            if len(about) != 3 or about[1] != b"blob":  # missing: a partial clone, say
                out[name] = None
                continue
            left = int(about[2])
            keep = left <= limit
            data = []
            while left:
                part = git.stdout.read(min(left, 1 << 20))
                if not part:
                    raise KeysError("git stopped before the end of a staged file")
                left -= len(part)
                if keep:
                    data.append(part)
            git.stdout.read(1)  # the newline after it
            out[name] = b"".join(data) if keep else None
        git.stdin.close()
    return out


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
