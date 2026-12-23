"""The vault's data key while it's unlocked, for every `keys` of this session.

Half of it is in the Linux kernel's keyring for this user, which is never
swapped and needs no process of ours. The other half is a file in the
session's runtime folder, which systemd removes when the user's last session
ends (never, for a user set to linger), even if something keeps running and the
kernel keeps its half. Neither says anything alone.

The kernel forgets its half once no key was used for a while, the computer's
sleep included, so nothing of ours has to be running for that. The file's
date says when one last was.

Any program running as the user can read both, as with GNOME Keyring.
"""

import contextlib
import ctypes
import fcntl
import hashlib
import os
import time

from .model import KeysError

PROCESS_KEYRING = -2         # KEY_SPEC_PROCESS_KEYRING: gone with this process
USER_KEYRING = -4            # KEY_SPEC_USER_KEYRING
# Everything for this user's processes, nothing for others: a systemd service
# doesn't "possess" what a terminal put there.
PERMISSIONS = 0x3f3f0000
SIZE = 32
TIMEOUT = 4 * 3600           # seconds without use until the kernel forgets it; 0: never

_lib = None


def _keyutils():
    global _lib
    if _lib is None:
        try:
            _lib = ctypes.CDLL("libkeyutils.so.1", use_errno=True)
        except OSError:
            raise KeysError("libkeyutils is missing (install keyutils)") from None
        serial, text = ctypes.c_int32, ctypes.c_char_p
        _lib.add_key.argtypes = [text, text, text, ctypes.c_size_t, serial]
        _lib.add_key.restype = serial
        _lib.keyctl_search.argtypes = [serial, text, text, serial]
        _lib.keyctl_read.argtypes = [serial, text, ctypes.c_size_t]
        _lib.keyctl_setperm.argtypes = [serial, ctypes.c_uint32]
        _lib.keyctl_set_timeout.argtypes = [serial, ctypes.c_uint]
        _lib.keyctl_revoke.argtypes = [serial]
        _lib.keyctl_unlink.argtypes = [serial, serial]
        _lib.keyctl_link.argtypes = [serial, serial]
        for name in ("search", "read", "setperm", "set_timeout", "revoke", "unlink", "link"):
            getattr(_lib, "keyctl_" + name).restype = ctypes.c_long
    return _lib


def _names(path):
    """What the two halves are called: one pair per vault."""
    name = "keys-vault-" + hashlib.sha256(os.path.realpath(path).encode("utf-8", "surrogateescape")).hexdigest()[:16]
    folder = os.environ.get("XDG_RUNTIME_DIR")
    return name.encode(), os.path.join(folder, name) if folder else None


@contextlib.contextmanager
def _alone(file):
    """The two halves change together, whoever else is at it."""
    try:
        fd = os.open(file + ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    except OSError as e:
        raise KeysError("can't use %s: %s" % (os.path.dirname(file), e.strerror)) from None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def check(path):
    """Raise unless a vault at `path` could be kept unlocked here."""
    probe, key = path + "-check", os.urandom(SIZE)
    save(probe, key)
    try:
        if load(probe) != key:
            raise KeysError("the kernel didn't keep a test key, so a vault couldn't stay unlocked")
    finally:
        forget(probe)
        with contextlib.suppress(OSError):
            os.unlink(_names(probe)[1] + ".lock")


def save(path, key, after=None):
    """Keep it unlocked, until no key was used for `after` seconds (0: never
    mind that). `after` may be a function, called once nothing else can
    change the setting's effect."""
    name, file = _names(path)
    if file is None:
        raise KeysError("there is no desktop session here to keep the vault unlocked in (XDG_RUNTIME_DIR is unset)")
    with _alone(file):
        _save(name, file, key, TIMEOUT if after is None else _seconds(after))


def _save(name, file, key, after):
    lib, half = _keyutils(), os.urandom(SIZE)
    _forget(name, file)
    try:
        fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(half)
    except OSError as e:
        raise KeysError("can't keep the vault unlocked: %s" % e.strerror) from None
    # Some services start without the user's keyring among theirs; then the
    # kernel lets them add a key, but not say who may use it.
    lib.keyctl_link(USER_KEYRING, PROCESS_KEYRING)
    kept = lib.add_key(b"user", name, _xor(key, half), SIZE, USER_KEYRING)
    if kept < 0 or lib.keyctl_setperm(kept, PERMISSIONS) < 0 or lib.keyctl_set_timeout(kept, after) < 0:
        why = os.strerror(ctypes.get_errno())
        _forget(name, file)
        raise KeysError("the kernel wouldn't keep the vault unlocked: %s" % why)


def _seconds(after):
    return after() if callable(after) else after


def used(path, after):
    """A key was just used: `after` seconds from now, then."""
    name, file = _names(path)
    if file is None or not os.path.exists(file):
        return
    with _alone(file):
        lib = _keyutils()
        kept = lib.keyctl_search(USER_KEYRING, b"user", name, 0)
        if kept >= 0 and lib.keyctl_set_timeout(kept, _seconds(after)) == 0:
            with contextlib.suppress(OSError):
                os.utime(file)


def locks_in(path, after):
    """Seconds until it locks by itself if nothing is used, or None: it's
    locked (now, if its time has passed), or it won't."""
    if not after or load(path) is None:
        return None
    try:
        left = os.stat(_names(path)[1]).st_mtime + after - time.time()
    except OSError:
        return None
    if left <= 0:  # the kernel was told a longer time than is set now
        forget(path)
        return None
    return int(left) + 1


def load(path):
    """The data key, or None: locked."""
    name, file = _names(path)
    if file is None or not os.path.exists(file):
        return None
    with _alone(file):
        return _load(name, file)


def _load(name, file):
    try:
        with open(file, "rb") as f:
            half = f.read(SIZE + 1)
    except OSError:
        return None
    lib, found = _keyutils(), ctypes.create_string_buffer(SIZE)
    kept = lib.keyctl_search(USER_KEYRING, b"user", name, 0)
    if len(half) != SIZE or kept < 0 or lib.keyctl_read(kept, found, SIZE) != SIZE:
        return None
    return _xor(found.raw, half)


def forget(path):
    """Lock it. Either half going is enough."""
    name, file = _names(path)
    with _alone(file) if file else contextlib.nullcontext():
        _forget(name, file)


def _forget(name, file):
    if file is not None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(file)
    lib = _keyutils()
    kept = lib.keyctl_search(USER_KEYRING, b"user", name, 0)
    if kept >= 0:
        lib.keyctl_revoke(kept)
        lib.keyctl_unlink(kept, USER_KEYRING)
