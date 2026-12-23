"""keys encrypt and keys unlock.

`encrypt` moves the user's keys out of an unencrypted keyring into one of their
own, with a password. In this order, so that stopping anywhere loses nothing:

1. make the keyring (the desktop asks for the password), and check on disk that
   it really is encrypted;
2. copy every key, reading each copy back and comparing it in memory;
3. only once all are there, delete the originals one by one, each compared
   again first.

Only items `keys` saved are touched, always through the keyring service. Run
again after an interruption, it carries on where it stopped.
"""

import contextlib
import fcntl
import os
import sys

from . import atrest, newpassword, nudge, remind, strength
from .cmd_keys import LAUNCHER
from .model import KeysError, entry
from .stores import open_store, uses_vault
from .ui import say, tilde, warn


def _count(n):
    return "%d key%s" % (n, "" if n == 1 else "s")


def check_encrypted(store, just_made, again="keys encrypt"):
    """Go on only if the file says it's encrypted: a blank password is allowed
    by the desktop's window, and would change nothing."""
    path = atrest.encrypted_file()
    if atrest.file_format(path) == "encrypted":
        return
    blank = atrest.file_format(path) == "plain"
    if just_made:
        store.drop_empty_encrypted()
    if blank and just_made:
        raise KeysError("a blank password means no encryption, so nothing was changed. "
                        "Run %s again and choose one" % again)
    if blank:
        raise KeysError("the “API keys” keyring has a blank password, so it isn't encrypted; nothing was moved. "
                        "Set one in Seahorse (Passwords and Keys; to install it: sudo pacman -S seahorse), then run %s again" % again)
    raise KeysError("couldn't check on disk that %s is encrypted, so nothing was moved" % tilde(path))


@contextlib.contextmanager
def one_move():
    """One at a time, whichever way, its questions included: a move that
    removes what's in both places mustn't meet one going the other way."""
    folder = os.environ.get("XDG_RUNTIME_DIR")
    if not folder:
        raise KeysError("run this in your desktop session (XDG_RUNTIME_DIR is unset)")
    try:
        fd = os.open(os.path.join(folder, "keys-moving"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    except OSError as e:
        raise KeysError("can't write in %s: %s" % (folder, e.strerror)) from None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise KeysError("another keys encrypt is running; finish that one first") from None
        yield
    finally:
        os.close(fd)


def cmd_encrypt(store, args):
    if nudge.by_agent() and not args.dry_run:
        raise KeysError("this moves all your keys and asks for a password: run it yourself, in a terminal")
    if args.dry_run:  # changes nothing, so it can't get in the way
        return _encrypt(store, args)
    with one_move():
        return _encrypt(store, args)


def _encrypt(store, args):
    if args.gnome:
        if args.vault or args.keep:
            raise KeysError("--gnome goes with neither --vault nor --keep")
        from .cmd_vault import cmd_to_gnome
        return cmd_to_gnome(args)
    if args.vault or uses_vault():
        from .cmd_vault import cmd_to_vault
        return cmd_to_vault(args)
    if args.keep:
        raise KeysError("--keep goes with --vault")
    store = store or open_store()  # none was opened if a move back has only just ended
    if not args.dry_run:
        store.prompt = True  # the user is here, and about to type a password anyway
    entries = {a.get("name"): entry(a) for a in store.list()}  # opens the keyring too
    exists = store.has_encrypted()
    old = store.outside_encrypted()
    if exists and not old:
        check_encrypted(store, just_made=False)
        say("Your keys are already in their own encrypted keyring (%s)." % tilde(atrest.encrypted_file()))
        return 0
    if not exists and not atrest.plain_files():
        say("Your keyring is already encrypted; there is nothing to do.")
        return 0

    names = sorted((i.get_attributes().get("name") for i in old), key=str.lower)
    if names:
        say("%s to move into an encrypted keyring of their own, “API keys”:" % _count(len(names)))
        width = max(len(n) for n in names)
        for n in names:
            say("  %s  %s  %s" % (n.ljust(width), entries[n]["hint"], entries[n]["provider"]))
    else:
        say("No keys yet: this makes the encrypted keyring, “API keys”, that new ones will go to.")
    if exists:
        say("The keyring is there already; this finishes the move.")
    else:
        say("\nYour desktop will ask you to choose its password. You'll type it once per session, the first "
            "time you use a key. Nobody can recover it: forget it, and you make new keys at the providers.")
    say("Other apps' passwords stay where they are.")
    if args.dry_run:
        say("Dry run: nothing changed.")
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            raise KeysError("not a terminal: run keys encrypt in one")
        if input("Go ahead? [y/N] ").strip().lower() not in ("y", "yes"):
            say("Nothing changed.")
            return 0

    if not exists:
        if not store.create_encrypted():
            say("Cancelled; nothing changed.")
            return 1
    store.unlock()
    check_encrypted(store, just_made=not exists)

    for item in old:
        store.copy_in(item)
    if old:
        say("Copied and checked %s." % _count(len(old)))
    for item in old:
        store.remove_original(item)

    left = [path for path, count in atrest.plain_files() if count]
    if left:
        warn("%s still holds keys in plain text; run keys encrypt again" % tilde(left[0]))
        return 1
    if not old:
        say("Done. New keys go there from now on.")
        return 0
    say("Removed the unencrypted originals. Everything works as before, by the same names.")
    say("\nThe old copies may survive in backups, snapshots and free disk space. If your disk isn't encrypted, "
        "or a backup of your home folder is somewhere you don't trust, replace the keys that matter most: "
        "make a new one at the provider, then keys add -c --force NAME.")
    return 0


MAX_PASSWORD = 4096


def with_typed_password(store, mode):
    """What PasswordWindow.qml runs, with the password on stdin. Exits 0 when
    the keyring is open (or, for "_new", the password was handed over), 2 when
    the password is wrong, 3 when a new one is too weak."""
    typed = sys.stdin.buffer.read(MAX_PASSWORD + 1)
    if len(typed) > MAX_PASSWORD or b"\0" in typed:
        raise KeysError("that password is too long, or holds a character it can't")
    password = typed.decode("utf-8", "strict")
    if mode in ("_new", "_create"):
        try:
            strength.refuse_weak(password)  # the window did too, as it was typed
        except strength.Weak as e:
            warn(str(e))
            return 3
    if mode == "_new":
        newpassword.deliver(password)
        return 0
    if mode == "_create":
        store.create_with(password)
    elif not store.open_with(password):
        return 2
    nudge.unlocked()
    remind.catch_up(LAUNCHER)
    return 0


def cmd_unlock(store, args):
    if nudge.by_agent():
        store.list()  # locked: an error, and a notification for the user to click
    else:
        store.unlock()
    say("Unlocked: %s." % _count(len(store.list())))
    return 0
