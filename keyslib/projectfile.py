"""`.keys` project files: which keys a repo needs, by name, never by value.

    # .keys: the API keys this project needs (names only, safe to commit)
    OPENROUTER_API_KEY=openrouter
    HF_TOKEN=hf-main

`keys run -- CMD` and `keys env` without a project use the nearest `.keys`,
searching up from the current folder to the top of the git repository, so a
repo carries its own wiring.

A cloned repo's `.keys` is someone else's file, so it is read with suspicion:
never through a symlink, never from a folder anyone can write to, never above
the repo, never into a variable the system reads (model.RESERVED_VARS), and a
value in it is never echoed back, since it might be a pasted key.
"""

import os
import re
import stat
import subprocess

from . import detect
from .inject import Binding
from .model import KeysError, entry, reserved_var

FILENAME = ".keys"
LINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\S*)\s*$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

HEADER = """\
# .keys: the API keys this project needs, by name. Safe to commit: it holds
# key names, never secrets. Use with `keys run -- COMMAND` or `keys env`.
"""


MAX_SIZE = 64 * 1024


def git_top(directory):
    try:
        top = subprocess.run(["git", "-C", directory, "rev-parse", "--show-toplevel"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return None
    return os.path.realpath(top.stdout.strip()) if top.returncode == 0 else None


def _shared(directory):
    """A folder someone else can write to (/tmp, say): a .keys there isn't yours."""
    try:
        st = os.stat(directory)
    except OSError:
        return True
    return bool(st.st_mode & stat.S_IWOTH) or st.st_uid != os.getuid()


def find(start=None):
    """The nearest .keys at or above `start` (default: the current folder).

    The search stops at the top of the git repository, so a .keys above a
    checkout never applies inside it, and skips folders other users can write.
    """
    directory = os.path.realpath(start or os.getcwd())
    top = git_top(directory)
    while True:
        candidate = os.path.join(directory, FILENAME)
        if os.path.lexists(candidate) and not _shared(directory):
            return candidate
        parent = os.path.dirname(directory)
        if directory == top or parent == directory:
            return None
        directory = parent


def looks_like_secret(value):
    """Probably a pasted key, not a key name: a known key prefix, a long
    random-looking value, or a mixed-case run of letters and digits."""
    if detect.provider_for(value):
        return True
    digits = sum(c.isdigit() for c in value)
    letters = sum(c.isalpha() for c in value)
    if len(value) >= 24 and digits >= 4 and letters >= 8:
        return True
    mixed = any(c.islower() for c in value) and any(c.isupper() for c in value)
    return len(value) >= 16 and digits >= 2 and mixed and not any(c in "-._" for c in value)


def parse(text, path=FILENAME):
    """-> [(VAR, key_name)] in file order. All problems are reported at once."""
    pairs, errors, seen = [], [], {}
    shown = os.path.relpath(path) if os.path.isabs(path) else path
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = LINE_RE.match(line)
        if not m:
            errors.append("%s:%d: expected VAR=key-name" % (shown, number))
            continue
        var, name = m.groups()
        if looks_like_secret(name):
            # Never echo it back: it may be a real key.
            errors.append("%s:%d: %s's value looks like a secret, not a key name. .keys must "
                          "only name keys; save the secret with keys add, and rotate it if "
                          "this file was ever committed" % (shown, number, var))
            continue
        if not NAME_RE.match(name):
            # Not echoed either: it could be a key that looks_like_secret missed.
            errors.append("%s:%d: %s's value isn't a key name (letters, digits, . _ -, up to 64)"
                          % (shown, number, var))
            continue
        if reserved_var(var):
            errors.append("%s:%d: %s is read by the system or an interpreter, so no key can go in it"
                          % (shown, number, var))
            continue
        if var in seen:
            errors.append("%s:%d: %s is already set on line %d" % (shown, number, var, seen[var]))
            continue
        seen[var] = number
        pairs.append((var, name))
    if errors:
        raise KeysError("\n  ".join(["problems in %s:" % shown] + errors))
    if not pairs:
        raise KeysError("%s names no keys; add lines like OPENROUTER_API_KEY=openrouter" % shown)
    return pairs


def load(path):
    shown = os.path.relpath(path)
    if os.path.islink(path):
        raise KeysError("%s is a symlink; keys only reads a real .keys file" % shown)
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_SIZE + 1)
    except OSError as e:
        raise KeysError("can't read %s: %s" % (shown, e.strerror or e))
    if len(data) > MAX_SIZE:
        raise KeysError("%s is too large for a .keys file" % shown)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise KeysError("%s isn't a text file" % shown)
    return parse(text, path)


def bindings(store, path):
    """Resolve a .keys file against the keyring; missing keys are one error."""
    by_name = {e["name"]: e for e in (entry(a) for a in store.list())}
    result, missing = [], []
    for var, name in load(path):
        e = by_name.get(name)
        if e is None:
            missing.append((var, name))
            continue
        result.append(Binding(var, name, e["hint"], e["expiry"], e["expires"]))
    if missing:
        lines = ["%s needs key %s: keys add %s --provider PROVIDER" % (v, n, n) for v, n in missing]
        raise KeysError("\n  ".join(["%s names keys that aren't in the keyring:" % os.path.relpath(path)] + lines))
    return result


def render(project_bindings):
    lines = ["%s=%s" % (b.var, b.name) for b in project_bindings]
    return HEADER + "\n" + "\n".join(lines) + "\n"
