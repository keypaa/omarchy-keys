"""Merging variables into a .env file without disturbing the rest of it.

The file is the user's: lines `keys` doesn't manage, comments, blank lines
and order all stay as they are. A variable that is already there is updated
on its own line (keeping an `export ` prefix); a new one is appended.
Writes are atomic and always leave the file 0600.
"""

import os
import re
import stat
import tempfile

from .model import KeysError

LINE_RE = re.compile(r"^(\s*)(export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
# Values made only of these need no quotes in any dotenv dialect.
# No ~: bash expands it after `=` or `:` when the file is sourced.
PLAIN_RE = re.compile(r"^[A-Za-z0-9_\-.:/+=@%,]+$")


def format_value(value):
    if PLAIN_RE.match(value):
        return value
    if "'" in value or "\n" in value or "\\" in value:
        # python-dotenv unescapes \\ and \' even in single quotes, so these
        # can't be written in a form every reader gets back unchanged.
        raise KeysError("a secret contains a quote, backslash or newline and can't be written "
                        "to a .env safely; use keys run instead")
    # Single quotes: no interpolation of $ or escapes in dotenv parsers.
    return "'%s'" % value


ASSIGN_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def values(text):
    """-> [(line_number, VAR, value or None)] for each assignment, in order.

    The value is None when it can't be read for sure the way every dotenv
    reader would (a double-quoted value with escapes or $-interpolation, an
    unclosed quote, a value running over several lines): `keys import`
    leaves those alone rather than guess. Comments after a space are dropped.
    """
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        m = ASSIGN_RE.match(line)
        if not m:
            continue
        var, raw = m.groups()
        value = None
        if raw[:1] in ("'", '"'):
            quote = raw[0]
            end = raw.find(quote, 1)
            rest = raw[end + 1:].strip() if end > 0 else None
            if end > 0 and (rest == "" or rest.startswith("#")):
                inner = raw[1:end]
                if quote == "'" or not any(c in inner for c in "\\$`"):
                    value = inner
        else:
            value = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
            if any(c in value for c in "$`\\'\""):
                value = None  # interpolation or escapes: what a reader makes of it varies
        out.append((number, var, value))
    return out


def merge(text, values, header):
    """Return (new_text, updated_vars, added_vars)."""
    lines = text.splitlines()
    seen, updated, out = set(), [], []
    for line in lines:
        m = LINE_RE.match(line)
        if m and m.group(3) in values:
            var = m.group(3)
            if var in seen:
                continue  # a duplicate line would shadow or be shadowed: drop it
            seen.add(var)
            updated.append(var)
            out.append("%s%s%s=%s" % (m.group(1), m.group(2) or "", var, format_value(values[var])))
        else:
            out.append(line)
    added = [v for v in values if v not in seen]
    if added:
        if out and out[-1].strip():
            out.append("")
        out.append(header)
        out.extend("%s=%s" % (v, format_value(values[v])) for v in added)
    return "\n".join(out) + "\n", updated, added


def remove(text, variables):
    """Return (new_text, removed_vars). Our header comment goes too when empty."""
    out, removed = [], []
    for line in text.splitlines():
        m = LINE_RE.match(line)
        if m and m.group(3) in variables:
            removed.append(m.group(3))
            continue
        out.append(line)
    # Drop header comments of ours that no longer head anything.
    cleaned = []
    for i, line in enumerate(out):
        nxt = out[i + 1] if i + 1 < len(out) else ""
        if line.startswith("# Added by keys") and not LINE_RE.match(nxt):
            continue
        cleaned.append(line)
    while cleaned and not cleaned[-1].strip():
        cleaned.pop()
    return ("\n".join(cleaned) + "\n") if cleaned else "", sorted(set(removed))


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write_private(path, text):
    """Atomically replace `path` with `text`, mode 0600.

    The temporary file is created 0600 in the same directory (so the rename
    is atomic and the secret never sits in a world-readable file), synced,
    then renamed over the target. Returns the previous mode when it was
    looser than 0600, so the caller can say it was tightened.
    """
    path = os.path.abspath(path)
    directory = os.path.dirname(path)
    old_mode = None
    try:
        st = os.stat(path)
        old_mode = stat.S_IMODE(st.st_mode)
    except FileNotFoundError:
        pass
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".keys-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return old_mode if old_mode is not None and old_mode & 0o077 else None
