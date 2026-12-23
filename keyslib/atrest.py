"""Is the keyring encrypted on disk?

GNOME Keyring encrypts a keyring with its password. One with an empty password
is stored as readable text instead, secrets included, and that is the default
keyring Omarchy's installer creates (install/user/default-keyring.sh). The
daemon's D-Bus interface doesn't say which kind a keyring is, but the first
bytes of its file do.

Only file headers, and in a readable keyring the lines that name an item's
schema, are looked at. Nothing here returns, prints or keeps anything else.
"""

import os
import sys

from . import vault
from .ui import say, tilde, warn

PLAIN_HEADER = b"[keyring]"
ENCRYPTED_HEADER = b"GnomeKeyring\n\r\0\n"
ENCRYPTED_FILE = "API_keys.keyring"  # the keyring `keys encrypt` makes
SCHEMA_LINE = b"value=dev.keypaa.keys"
HELP_URL = "https://github.com/keypaa/omarchy-keys#is-your-keyring-encrypted"
FIX = "Omarchy sets it up this way. To encrypt your keys: keys encrypt (%s)" % HELP_URL


def keyring_dir():
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(data, "keyrings")


def file_format(path):
    """"plain", "encrypted", or None when it's neither or can't be read."""
    if path == vault.default_path():
        return "encrypted" if os.path.exists(path) else None  # there is no other kind
    try:
        with open(path, "rb") as f:
            head = f.read(len(ENCRYPTED_HEADER))
    except OSError:
        return None
    if head == ENCRYPTED_HEADER:
        return "encrypted"
    return "plain" if head.startswith(PLAIN_HEADER) else None


def default_file():
    """The desktop's default keyring: the one `default` names, else login."""
    try:
        with open(os.path.join(keyring_dir(), "default"), encoding="utf-8") as f:
            name = f.read(256).strip()
    except (OSError, UnicodeDecodeError):
        name = ""
    if not name or "/" in name:
        name = "login"
    return os.path.join(keyring_dir(), name + ".keyring")


def encrypted_file():
    """Where `keys encrypt` puts keys, whether or not it exists."""
    return os.path.join(keyring_dir(), ENCRYPTED_FILE)


def target_file():
    """The file a new key goes to."""
    if vault.exists(vault.default_path()):
        return vault.default_path()
    return encrypted_file() if os.path.exists(encrypted_file()) else default_file()


def _count_keys(path):
    try:
        with open(path, "rb") as f:
            return sum(line.rstrip(b"\r\n") == SCHEMA_LINE for line in f)
    except OSError:
        return 0


def plain_files():
    """[(path, number of keys saved by `keys`)] for each unencrypted keyring
    that matters: the one new keys go to, and any other that holds keys."""
    target = target_file()
    try:
        names = sorted(os.listdir(keyring_dir()))
    except OSError:
        return []
    out = []
    for name in names:
        path = os.path.join(keyring_dir(), name)
        if name.endswith(".keyring") and file_format(path) == "plain":
            count = _count_keys(path)
            if count or path == target:
                out.append((path, count))
    return out


def describe(path):
    return ("your keyring has no password, so GNOME Keyring stores it unencrypted: any program or backup that "
            "can read %s can read the keys in it" % tilde(path))


def warning():
    """One paragraph for install.sh and `keys add`, or "" when all is well."""
    found = plain_files()
    if not found:
        return ""
    return "%s. %s" % (describe(found[0][0]), FIX)


# ---- before saving a key --------------------------------------------------------

def _accepted_path():
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "keys", "plaintext-accepted")


def warn_before_saving():
    """Say so before a key goes into an unencrypted keyring. In a terminal, ask
    once, and remember a yes; anywhere else, warn and carry on.
    -> False when the answer was no."""
    target = target_file()
    if file_format(target) != "plain" or os.path.exists(_accepted_path()):
        return True
    warn("%s. %s" % (describe(target), FIX))
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        return True
    try:
        answer = input("Save keys there anyway? [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        say("Nothing saved.")
        return False
    try:
        os.makedirs(os.path.dirname(_accepted_path()), mode=0o700, exist_ok=True)
        with open(_accepted_path(), "w", encoding="utf-8") as f:
            f.write("Asked once by keys add; delete this file to be asked again.\n")
    except OSError:
        pass  # asked again next time
    return True
