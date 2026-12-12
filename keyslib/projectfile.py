"""`.keys` project files: which keys a repo needs, by name, never by value.

    # .keys: the API keys this project needs (names only, safe to commit)
    OPENROUTER_API_KEY=openrouter
    HF_TOKEN=hf-main

`keys run -- CMD` and `keys env` without a project use the nearest `.keys`,
searching up from the current folder, so a repo carries its own wiring.
"""

import os
import re

from .inject import Binding
from .model import KeysError, entry

FILENAME = ".keys"
LINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\S*)\s*$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

HEADER = """\
# .keys: the API keys this project needs, by name. Safe to commit: it holds
# key names, never secrets. Use with `keys run -- COMMAND` or `keys env`.
"""


def find(start=None):
    """The nearest .keys at or above `start` (default: the current folder)."""
    directory = os.path.abspath(start or os.getcwd())
    while True:
        candidate = os.path.join(directory, FILENAME)
        if os.path.isfile(candidate):
            return candidate
        parent = os.path.dirname(directory)
        if parent == directory:
            return None
        directory = parent


def looks_like_secret(value):
    """A long, random-looking value: probably a pasted key, not a key name."""
    digits = sum(c.isdigit() for c in value)
    letters = sum(c.isalpha() for c in value)
    return len(value) >= 24 and digits >= 4 and letters >= 8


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
            errors.append("%s:%d: %r is not a valid key name" % (shown, number, name))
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
    with open(path, encoding="utf-8") as f:
        return parse(f.read(), path)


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
