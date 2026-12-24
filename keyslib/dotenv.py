"""Merging variables into a .env file without disturbing the rest of it.

The file is the user's: lines `keys` doesn't manage, comments, blank lines
and order all stay as they are. A variable that is already there is updated
on its own line (keeping an `export ` prefix); a new one is appended.
Writes are atomic and always leave the file 0600.
"""

import os
import re
import stat

from . import detect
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


def split(text):
    """Lines, by the ends .env readers know: str.splitlines() knows more, and
    would break a value that holds one."""
    lines = re.split("\r\n|\n|\r", text)
    return lines[:-1] if lines[-1] == "" else lines


def _closes(raw, quote, start):
    """Whether `raw` has a closing quote from `start`. One after a backslash
    doesn't count: readers don't agree on it."""
    return re.search(r"(?<!\\)" + quote, raw[start:]) is not None


def _open_quotes(lines):
    """{line number: the line its value starts on}, for values that run over
    several lines, or whose quote never closes."""
    out, i = {}, 0
    while i < len(lines):
        m = ASSIGN_RE.match(lines[i])
        raw = m.group(2) if m else ""
        if raw[:1] in ("'", '"') and not _closes(raw, raw[0], 1):
            end = next((j for j in range(i + 1, len(lines)) if _closes(lines[j], raw[0], 0)), i)
            out.update((n + 1, i + 1) for n in range(i, end + 1))
            i = end
        i += 1
    return out


def refuse_unclear(text, variables):
    """Never change a file where it isn't sure which lines are whose."""
    lines = split(text)
    for number in _open_quotes(lines):
        m = LINE_RE.match(lines[number - 1])
        if m and m.group(3) in variables:
            raise KeysError("line %d: %s is in a value that runs over several lines, or its quote isn't closed. "
                            "Nothing was changed; edit that by hand first" % (number, m.group(3)))


def unknown(text, variables):
    """[(VAR, value or None)]: what `variables` hold that may be a key. Those
    under keys' own comment count too: someone may have pasted over one."""
    return [(var, value) for _, var, value in values(text)
            if var in variables and (value is None or detect.looks_like_key(value))]


def values(text):
    """-> [(line_number, VAR, value or None)] for each assignment, in order.

    The value is None when it can't be read for sure the way every dotenv
    reader would (a double-quoted value with escapes or $-interpolation, an
    unclosed quote, a value running over several lines): `keys import`
    leaves those alone rather than guess. Comments after a space are dropped.
    """
    out, lines = [], split(text)
    running = _open_quotes(lines)
    for number, line in enumerate(lines, 1):
        m = ASSIGN_RE.match(line)
        if not m or running.get(number, number) != number:  # inside another value: not a variable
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
    refuse_unclear(text, values)
    lines = split(text)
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


def remove(text, variables, only=None):
    """Return (new_text, removed_vars). Our header comment goes too when empty.
    `only`: the numbers of the lines that may go."""
    refuse_unclear(text, variables)
    out, removed = [], []
    for number, line in enumerate(split(text), 1):
        m = LINE_RE.match(line)
        if m and m.group(3) in variables and (only is None or number in only):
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
    shown = os.path.relpath(path)
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8-sig")  # some editors put a mark first
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise KeysError("%s isn't a text file" % shown) from None
    except OSError as e:
        raise KeysError("can't read %s: %s" % (shown, e.strerror)) from None


def refuse_link(path):
    if os.path.islink(path):
        raise KeysError("%s is a symlink, and other things may use the file it points to. To change that one: "
                        "-o %s" % (os.path.relpath(path), os.path.relpath(os.path.realpath(path))))


def write_private(path, text):
    """Atomically replace `path` with `text`, mode 0600.

    The temporary file is created 0600 in the same directory (so the rename
    is atomic and the secret never sits in a world-readable file), synced,
    then renamed over the target. Returns the previous mode when it was
    looser than 0600, so the caller can say it was tightened.
    """
    import tempfile  # slow to load, and only used here
    path = os.path.abspath(path)
    directory = os.path.dirname(path)
    old_mode = None
    try:
        st = os.stat(path)
        old_mode = stat.S_IMODE(st.st_mode)
    except FileNotFoundError:
        pass
    try:
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".keys-", suffix=".tmp")
    except FileNotFoundError:
        raise
    except OSError as e:
        raise KeysError("can't write in %s: %s. %s wasn't changed"
                        % (os.path.relpath(directory), e.strerror, os.path.basename(path))) from None
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException as e:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        if isinstance(e, OSError):
            raise KeysError("can't write %s: %s. It wasn't changed" % (os.path.relpath(path), e.strerror)) from None
        raise
    return old_mode if old_mode is not None and old_mode & 0o077 else None
