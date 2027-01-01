"""keys scan: where keys sit in plain text on disk.

Two kinds of finding, each reported as file, line, key and masked hint, never
the text around it:

- a saved key's exact secret, matched in memory;
- a string with a known provider's prefix that keys doesn't hold (an unsaved
  key), unless it looks like a placeholder from documentation.

The walk is bounded: it skips version-control, dependency, cache and browser
folders, binaries and large files (an encrypted keyring is a binary; one stored
as text is read, and first), follows no symlink out of the paths it was
given, and stops after MAX_FILES files. It reads only; nothing is sent
anywhere.
"""

import codecs
import os
import re
import stat

from . import atrest, gitguard
from .model import KeysError, mask

MAX_FILE = 1024 * 1024
MAX_KEYRING = 32 * 1024 * 1024  # a keyring holding a few certificates passes 1 MB
MAX_HISTORY = 64 * 1024 * 1024
MAX_STAGED = 32 * 1024 * 1024
MIN_SECRET = 8  # a shorter saved key would turn up everywhere
MAX_FILES = 100000
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", ".tox", ".cache", "site-packages", "dist", "build", "target", ".next", ".nuxt", ".gradle",
    ".cargo", ".rustup", ".npm", ".pnpm-store", ".yarn", "Trash", ".mozilla", "google-chrome",
    "chromium", "BraveSoftware", "Steam", ".steam",
}
HISTORY_FILES = (".bash_history", ".zsh_history", ".histfile", ".local/share/fish/fish_history",
                 ".python_history", ".node_repl_history", ".psql_history", ".mysql_history",
                 ".sqlite_history", ".irb_history")

KEY_CHARS = "A-Za-z0-9_-"
# Unsaved keys are recognised by their provider's whole format (prefix,
# alphabet, length), not the prefix alone: a short prefix like Voyage's `pa-`
# turns up in web pages, and `pplx-` starts model names. Providers whose keys
# have no distinctive format aren't looked for; their saved keys still are.
SHAPES = (
    (r"sk-or-v1-[0-9a-f]{64}", "OpenRouter"),
    (r"sk-ant-[a-z]+\d*-[A-Za-z0-9_-]{80,}", "Anthropic"),
    (r"sk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{40,}", "OpenAI"),
    (r"hf_[A-Za-z0-9]{30,}", "HuggingFace"),
    (r"gsk_[A-Za-z0-9]{40,}", "Groq"),
    (r"xai-[A-Za-z0-9]{60,}", "xAI"),
    (r"AIza[0-9A-Za-z_-]{35}", "Gemini"),
    (r"AQ\.Ab[0-9A-Za-z_-]{40,}", "Gemini"),
    (r"r8_[A-Za-z0-9]{30,}", "Replicate"),
    (r"pplx-[A-Za-z0-9]{40,}", "Perplexity"),
    (r"tvly-(?:dev-|prod-)?[A-Za-z0-9]{24,}", "Tavily"),
    (r"gh[pous]_[A-Za-z0-9]{36}", "GitHub"),
    (r"github_pat_[A-Za-z0-9_]{60,}", "GitHub"),
    (r"fw_[A-Za-z0-9]{20,}", "Fireworks"),
    (r"nvapi-[A-Za-z0-9_-]{50,}", "NVIDIA"),
    (r"csk-[a-z0-9]{40,}", "Cerebras"),
    (r"fc-[0-9a-f]{32}", "Firecrawl"),
    (r"kilo_(?:pat|bot)_[A-Za-z0-9_-]{49}", "Kilo"),
    (r"apify_api_[A-Za-z0-9]{36}", "Apify"),
    (r"b10_[A-Za-z0-9]{8}\.[A-Za-z0-9]{32}", "Baseten"),
    (r"xkeysib-[A-Za-z0-9_-]{81}", "Brevo"),
    (r"bkua_[a-z0-9]{40}", "Buildkite"),
    (r"CCIPAT_[A-Za-z0-9]{22}_[0-9a-fA-F]{40}", "CircleCI"),
    (r"dp\.(?:ct|pt|sa|scim|audit)\.[A-Za-z0-9]{40,44}", "Doppler"),
    (r"dp\.st\.(?:[a-z0-9_-]{2,35}\.)?[A-Za-z0-9]{40,44}", "Doppler"),
    (r"figd_[A-Za-z0-9_-]{40}", "Figma"),
    (r"HRKU-AA[A-Za-z0-9_-]{58}", "Heroku"),
    (r"lin_api_[A-Za-z0-9]{40}", "Linear"),
    (r"napi_[a-z0-9]{64}", "Neon"),
    (r"nfp_[A-Za-z0-9_]{36}", "Netlify"),
    (r"npm_[A-Za-z0-9]{36}", "npm"),
    (r"PMAK-[A-Za-z0-9-]{59}", "Postman"),
    (r"sntryu_[0-9a-f]{64}", "Sentry"),
    (r"sbp_[a-z0-9]{40}", "Supabase"),
)
# Files are searched as bytes (keys are ASCII): bytes.find runs at memchr
# speed, where a decoded page with one non-ASCII character becomes a wide
# string several times slower to search. A first pass finds each known prefix;
# only there is the whole format tried (a regex alternation over the prefixes,
# run at every position, is ~50x slower on a big tree).
PREFIXES = tuple(p.encode() for p in (
    "sk-or-v1-", "sk-ant-", "sk-proj-", "sk-svcacct-", "sk-admin-", "hf_", "gsk_", "xai-", "AIza", "AQ.Ab", "r8_",
    "pplx-", "tvly-", "ghp_", "gho_", "ghu_", "ghs_", "github_pat_", "fw_", "nvapi-", "csk-", "fc-",
    "kilo_pat_", "kilo_bot_", "apify_api_", "b10_", "xkeysib-", "bkua_", "CCIPAT_", "dp.", "figd_", "HRKU-AA",
    "lin_api_", "napi_", "nfp_", "npm_", "PMAK-", "sntryu_", "sbp_"))
SHAPE_RES = tuple((re.compile((r"(?:%s)(?![%s])" % (p, KEY_CHARS)).encode()), provider) for p, provider in SHAPES)
_KEY_BYTES = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")


def unsaved_tokens(data):
    """-> [(offset, token, provider)] for whole-format keys in `data` (bytes)."""
    out, seen = [], set()
    for prefix in PREFIXES:
        i = data.find(prefix)
        while i != -1:
            if i not in seen and (i == 0 or data[i - 1] not in _KEY_BYTES):
                for shape, provider in SHAPE_RES:
                    hit = shape.match(data, i)
                    if hit:
                        seen.add(i)
                        out.append((i, hit.group(0).decode("ascii"), provider))
                        break
            i = data.find(prefix, i + 1)
    return sorted(out)

PLACEHOLDER_WORDS = ("xxxx", "your", "example", "placeholder", "redacted", "dummy", "changeme", "insert",
                     "here", "fake", "sample", "secret")


def history_files(home=None):
    home = home or os.path.expanduser("~")
    paths = [os.path.join(home, p) for p in HISTORY_FILES]
    histfile = os.environ.get("HISTFILE")
    if histfile:
        paths.insert(0, os.path.expanduser(histfile))
    seen, out = set(), []
    for p in paths:
        real = os.path.realpath(p)
        if real not in seen and os.path.isfile(p):
            seen.add(real)
            out.append(p)
    return out


def is_history(path):
    base = os.path.basename(path)
    return base.endswith("_history") or base in (".histfile", "fish_history")


def looks_real(token):
    """A key, not a placeholder: varied characters, some digits, no words."""
    lower = token.lower()
    if any(w in lower for w in PLACEHOLDER_WORDS):
        return False
    if re.search(r"(.)\1{4}", token) or re.search(r"(?:0123|1234|abcd)", lower):
        return False
    body = re.sub(r"^[A-Za-z]+[-_](?:[a-z0-9]+[-_])?", "", token)
    if len(body) < 16 or len(set(body)) < 10:
        return False
    digits = sum(c.isdigit() for c in body)
    letters = sum(c.isalpha() for c in body)
    return digits >= 2 and letters >= 4 and body.count("-") <= 3


def walk(roots, state, limit=MAX_FILES):
    """Yield files under `roots` (a file root is yielded as is). Sets
    state["stopped"] when it gave up at `limit` files."""
    count = 0
    for root in roots:
        root = os.path.abspath(root)
        top = os.path.realpath(root)
        if os.path.isfile(root):
            yield root
            continue
        for folder, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                path = os.path.join(folder, name)
                if os.path.islink(path):
                    real = os.path.realpath(path)
                    if not (real == top or real.startswith(top + os.sep)):
                        continue  # never out of the paths given
                count += 1
                if count > limit:
                    state["stopped"] = True
                    return
                yield path


def keyring_files(roots):
    """Keyring files under `roots`. They're looked at first, so the file limit
    can't leave out the one place every saved key may be in plain text."""
    folder = os.path.realpath(atrest.keyring_dir())
    out = []
    for root in roots:
        top = os.path.realpath(root)
        if os.path.isdir(top) and (folder == top or folder.startswith(top.rstrip(os.sep) + os.sep)):
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                continue
            # Named the way walk() names them, so none is counted twice.
            shown = os.path.normpath(os.path.join(os.path.abspath(root), os.path.relpath(folder, top)))
            out += [os.path.join(shown, n) for n in names if n.endswith(".keyring")]
    return out


BOMS = ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),  # UTF-16's starts UTF-32's
        (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"))


def as_utf8(data):
    """`data`, in UTF-8 if it's text in UTF-16 or 32, which Windows programs
    write: it's full of zeros, so it passes for a binary."""
    encoding = next((name for bom, name in BOMS if data.startswith(bom)), None)
    if encoding is None:  # without its mark: every other byte is zero, for our letters
        head = data[:8192]
        zeros, half = (head[::2].count(0), head[1::2].count(0)), len(head) // 2
        if half >= MIN_SECRET and min(zeros) == 0 and max(zeros) >= half * 0.9:
            encoding = "utf-16-be" if zeros[0] else "utf-16-le"
    return data if encoding is None else data.decode(encoding, "replace").encode("utf-8", "replace")


def read_data(path, state=None):
    """The file's bytes, or None for a large, binary or unreadable file. One
    that should have been read is counted in state["unread"]."""
    expected = state is not None and (is_history(path) or path.endswith(".keyring") or ".env" in os.path.basename(path))
    try:
        limit = MAX_KEYRING if path.endswith(".keyring") else MAX_HISTORY if is_history(path) else MAX_FILE
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):  # a pipe would never end
            return None
        if st.st_size > limit:
            if expected:
                state["unread"].append(path)
            return None
        with open(path, "rb") as f:
            data = f.read(limit + 1)
    except OSError:
        if expected:
            state["unread"].append(path)
        return None
    data = as_utf8(data)
    if b"\0" in data[:8192]:
        return None  # binary
    return data


def _hits(data, secrets, shapes=True):
    """-> [(offset, name or None, provider, the key)] in `data` (bytes)."""
    found, spans = [], []
    for name, (secret, provider) in secrets.items():
        if len(secret) < MIN_SECRET:
            continue
        needle = secret.encode("utf-8")
        start = data.find(needle)
        while start != -1:
            found.append((start, name, provider, secret))
            spans.append((start, start + len(needle)))
            start = data.find(needle, start + len(needle))
    for start, token, provider in unsaved_tokens(data) if shapes else ():
        if not any(a <= start < b for a, b in spans) and looks_real(token):
            found.append((start, None, provider, token))
    return sorted(found, key=lambda f: f[0])


def scan_text(text, secrets):
    """-> [(line, name or None, provider, hint)] for `text` (str or bytes).
    `secrets`: name -> (secret, provider)."""
    data = text.encode("utf-8", "surrogateescape") if isinstance(text, str) else text
    return [(data.count(b"\n", 0, at) + 1, name, provider, mask(key)) for at, name, provider, key in _hits(data, secrets)]


def scan_staged(directory, secrets):
    """The keys a commit would add, as scan()'s findings and state. One that
    the files it changes already had isn't news."""
    staged = gitguard.staged(directory)
    if staged is None:
        raise KeysError("not in a git repository, or git can't say what's staged")
    added = [(path, blob) for path, blob, _ in staged if blob]
    new = gitguard.blobs(directory, [b for _, b in added], MAX_STAGED)
    found, state = [], {"files": 0, "looked": len(added), "stopped": False, "unread": []}
    for path, blob in added:
        data = new[blob]
        if data is None:
            state["unread"].append(path)
            continue
        state["files"] += 1
        data = as_utf8(data)
        found += [(path, data.count(b"\n", 0, at) + 1, name, provider, key)
                  for at, name, provider, key in _hits(data, secrets, shapes=b"\0" not in data[:8192])]
    if found:
        # Moved from another file, or coming from the branch being merged.
        before = [old for _, _, old in staged if old]
        if gitguard.merging(directory):
            before += ["MERGE_HEAD:" + path for path in {f[0] for f in found} if "\n" not in path]
        before = [as_utf8(data) for data in gitguard.blobs(directory, before, MAX_STAGED).values() if data]
        found = [f for f in found if not any(f[4].encode() in data for data in before)]
    return [{"path": path, "line": line, "name": name, "provider": provider, "hint": mask(key), "kind": "staged",
             "tracked": False} for path, line, name, provider, key in found], state


def kind_of(path, text):
    """How the file came to hold a key, for the fix to suggest."""
    base = os.path.basename(path)
    if is_history(path):
        return "history"
    if base.endswith(".keyring") and text.startswith(atrest.PLAIN_HEADER):
        return "keyring"
    if base == ".env" or base.startswith(".env.") or base.endswith(".env"):
        if b"# Added by keys" in text:
            return "keys-env"
        return "env"
    return "file"


def scan(roots, secrets, include_history=False, limit=MAX_FILES):
    """-> (findings, state). findings: dicts with path, line, name, provider,
    hint, kind, tracked. state: files read, and whether the limit stopped it."""
    findings, state = [], {"files": 0, "looked": 0, "stopped": False, "unread": []}
    first = keyring_files(roots)
    paths = first + [p for p in walk(roots, state, limit) if p not in first]
    state["looked"] = len(paths)
    if include_history:
        paths += [h for h in history_files() if h not in paths]
    for path in paths:
        text = read_data(path, state)
        if text is None:
            continue
        state["files"] += 1
        hits = scan_text(text, secrets)
        if not hits:
            continue
        kind = kind_of(path, text)
        tracked = kind != "history" and gitguard.status(path) == "tracked"
        for line, name, provider, hint in hits:
            findings.append({"path": path, "line": line, "name": name, "provider": provider, "hint": hint,
                             "kind": kind, "tracked": tracked})
    return findings, state
