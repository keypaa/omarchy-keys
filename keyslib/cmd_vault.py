"""keys encrypt --vault and --gnome, lock, password and repair.

The move: every key is read, and the vault is made with all of them in one
save, so there's never a vault with some. Then each is read back from it and
compared with the original again before that is removed.

And back: each key is written to GNOME Keyring's encrypted keyring and read
back while the vault is still the one in use. Setting the vault aside is the
last step, and the only one that changes where keys looks.
"""

import contextlib
import datetime as dt
import getpass
import hmac
import os
import re
import sys

from . import allow, atrest, cmd_backup, files, newpassword, nudge, omarchy, session, vault, window
from .cmd_encrypt import check_encrypted, go_ahead, one_move
from .model import KeyringLocked, KeysError, entry
from .stores import uses_vault
from .ui import count, say, tilde, warn, yes
from .vaultstore import LOCK_AFTER, VaultStore, lock_after

SCREEN = "lockWithScreen"  # in config.json


def _need_person():
    if nudge.by_agent() or not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise KeysError("this shows a recovery code only you should see: run it yourself, in a terminal")


def show_code():
    """A new recovery code, shown until the user has it written down, then
    wiped: the terminal's alternate screen leaves nothing in the scrollback."""
    code = vault.new_code()
    sys.stdout.write("\x1b[?1049h\x1b[2J\x1b[H")
    try:
        say("Your recovery code:\n\n    %s\n" % code)
        say("It opens your keys if you forget the password. Write it on paper, or save it in a password\n"
            "manager. Not beside the vault: together, they open it. It won't be shown again.\n")
        while True:
            typed = input("Written down? Type its first five characters: ")
            if typed.strip().upper().replace("O", "0").replace("I", "1").replace("L", "1") == code[:5]:
                return code
    except EOFError:
        raise KeysError("cancelled; nothing changed") from None
    finally:
        sys.stdout.write("\x1b[2J\x1b[?1049l")
        sys.stdout.flush()


def _keep_open(path, v):
    session.save(path, v.key, lock_after)
    nudge.just_unlocked()


# ---- keys encrypt --vault ---------------------------------------------------

def _gnome(prompt=None):
    from .store import KeyringStore
    return KeyringStore(prompt)  # asks for its password only in a person's terminal


@contextlib.contextmanager
def _gnome_open(again):
    """GNOME Keyring's own "locked" says to run keys unlock: here, that would
    open the vault."""
    try:
        yield
    except KeyringLocked:
        raise KeysError("GNOME Keyring stayed locked; nothing was changed. To try again: %s" % again) from None


def _originals(gnome, again="keys encrypt --vault"):
    with _gnome_open(again):
        gnome.list()  # opens it
    return [(dict(item.get_attributes()), item) for item in gnome.items()]


def cmd_to_vault(args, gnome=None):
    path = vault.default_path()
    gnome = gnome or _gnome()
    originals = _originals(gnome)
    if uses_vault():
        return _finish(path, gnome, originals, args)
    names = [a["name"] for a, _ in originals]
    twice = sorted({n for n in names if names.count(n) > 1}, key=str.lower)
    if twice:
        raise KeysError("%s is in the keyring twice. Finish the earlier move first: keys encrypt" % ", ".join(twice))
    say("%s to move into a vault: one encrypted file of keys' own, %s, instead of GNOME Keyring."
        % (count(len(names)), tilde(path)))
    for attrs, _ in sorted(originals, key=lambda o: o[0]["name"].lower()):
        e = entry(attrs)
        say("  %s  %s  %s" % (e["name"].ljust(max(map(len, names))), e["hint"], e["provider"]))
    say("\nThis is new. The file's design has had no outside review yet.")
    say("You'll get a recovery code to write down, then choose a password.")
    if args.dry_run:
        say("Dry run: nothing changed.")
        return 0
    _need_person()
    if not args.yes and not yes("Go ahead?"):
        say("Nothing changed.")
        return 0
    session.check(path)  # before anything: could it be opened here at all?
    code = show_code()
    password = newpassword.ask()
    if password is None:
        say("Cancelled; nothing changed. The recovery code you saw opens nothing.")
        return 1
    originals = _originals(gnome)  # again: that took a while
    values = [(gnome.clean(attrs), gnome.secret_of(item)) for attrs, item in originals]
    key = vault.create(path, password, code, values)
    _keep_open(path, vault.Vault(path, key))
    say("Copied and checked %s." % count(len(values)) if values else "Made the vault. New keys go there from now on.")
    if args.keep:
        say("The originals stay in GNOME Keyring, unused. To remove them later: keys encrypt --vault")
        say("To go back to GNOME Keyring: keys encrypt --gnome")
        return 0
    v = vault.Vault(path, key)
    for attrs, item in _originals(gnome):
        if _compare(gnome, v, attrs, item) == SAME:
            gnome.delete(item)
    left = [attrs["name"] for attrs, _ in _originals(gnome)]
    if left:
        warn("these were added or changed during the move, and are still in GNOME Keyring: %s. "
             "To finish: keys encrypt --vault" % ", ".join(sorted(left)))
        return 1
    if originals:
        say("Removed the originals from GNOME Keyring. Everything works as before, by the same names.")
    _tidy(gnome)
    return 0


def _tidy(gnome):
    with contextlib.suppress(KeysError):  # the keys are moved; this is housekeeping
        gnome.drop_emptied()


SAME, DETAILS, OTHER, MISSING = "same", "details", "other", "missing"


def _compare(gnome, v, attrs, item):
    """What the vault has by that name: this very key, the same value with
    other details, another value, or nothing."""
    held = next((a for a in v.list() if a["name"] == attrs["name"]), None)
    if held is None:
        return MISSING
    if not hmac.compare_digest(v.secret(attrs["name"]).encode(), gnome.secret_of(item).encode()):
        return OTHER
    return SAME if held == gnome.clean(attrs) else DETAILS


def _finish(path, gnome, originals, args):
    """The vault is there: what GNOME Keyring still holds."""
    store = VaultStore()
    store.list()  # opens it
    v = vault.Vault(path, session.load(path))
    if not originals:
        say("Your keys are already in the vault (%s)." % tilde(path))
        return 0
    groups = {SAME: [], DETAILS: [], OTHER: [], MISSING: []}
    for attrs, item in originals:
        groups[_compare(gnome, v, attrs, item)].append((attrs, item))

    def names(kind):
        return ", ".join(sorted(a["name"] for a, _ in groups[kind]))
    for kind, what in ((SAME, "the same in the vault: to remove from GNOME Keyring"),
                       (DETAILS, "the same with other details (projects, dates...): the vault's stay"),
                       (MISSING, "not in the vault: to copy there first (rm it after if you had removed it)"),
                       (OTHER, "changed since: the vault has another value")):
        if groups[kind]:
            say("%s, %s:\n  %s" % (count(len(groups[kind])), what, names(kind)))
    if args.dry_run or args.keep:
        say("Nothing changed.")
        return 0
    if not go_ahead(args):
        return 0
    if not args.yes:  # which value is right, only the user knows
        if groups[OTHER] and yes("Also remove GNOME Keyring's older value of %s? The vault's stays." % names(OTHER)):
            for _, item in groups[OTHER]:
                gnome.delete(item)
            groups[OTHER] = []
    kept = []
    for kind in (SAME, DETAILS, MISSING):
        for attrs, item in groups[kind]:
            if kind == MISSING:
                try:
                    v.put(gnome.clean(attrs), gnome.secret_of(item), new=True)
                except vault.VaultError as e:  # perhaps it's there since: compared below
                    warn(str(e))
            # Compared again: asking took a while. Never removed unless the
            # vault gives this very value back.
            if _compare(gnome, v, attrs, item) in ((SAME, DETAILS) if kind == DETAILS else (SAME,)):
                gnome.delete(item)
            else:
                kept.append(attrs["name"])
    kept += [a["name"] for a, _ in groups[OTHER]]
    if kept:
        warn("GNOME Keyring still holds: %s. The vault has another value, or couldn't take it" % ", ".join(sorted(kept)))
        return 1
    say("Removed them from GNOME Keyring.")
    _tidy(gnome)
    return 0


# ---- keys encrypt --gnome ---------------------------------------------------

BACK = "keys encrypt --gnome"


def cmd_to_gnome(args, gnome=None):
    path = vault.default_path()
    if not uses_vault():
        say("Your keys are in GNOME Keyring already; there is no vault to come back from.")
        return 0
    if nudge.by_agent():
        raise KeysError("this moves all your keys: run it yourself, in a terminal")
    VaultStore().list()  # opens it
    v = vault.Vault(path, session.load(path))
    before = v.everything()  # or it says what's damaged
    gnome = gnome or _gnome()
    exists = gnome.has_encrypted()
    hidden = gnome.hidden_default()
    there = {}
    for attrs, item in _originals(gnome, BACK):
        there.setdefault(attrs["name"], []).append(gnome.secret_of(item))
    older = sorted(a["name"] for a, secret in before if any(
        not hmac.compare_digest(secret.encode(), other.encode()) for other in there.get(a["name"], ())))
    only_there = sorted(there.keys() - {a["name"] for a, _ in before})

    say("%s to bring back from the vault into GNOME Keyring, in its encrypted keyring, “API keys”." % count(len(before)))
    for attrs, _ in sorted(before, key=lambda b: b[0]["name"].lower()):
        e = entry(attrs)
        say("  %s  %s  %s" % (e["name"].ljust(max(len(a["name"]) for a, _ in before)), e["hint"], e["provider"]))
    if older:
        say("GNOME Keyring has another value, from before, for %s: the vault's takes its place." % ", ".join(older))
    if only_there:
        say("Only in GNOME Keyring, so they'll be back too: %s. If you had removed them, remove them again after "
            "(keys rm)." % ", ".join(only_there))
    say("The vault stays beside it, encrypted and unused, until you delete it." if exists else
        "You'll choose a password for that keyring. The vault stays, encrypted and unused, until you delete it.")
    if hidden:
        warn("your desktop's default keyring is locked, so older copies of your keys in it, if any, can't be seen. "
             "To be sure, unlock it first in Seahorse (Passwords and Keys; to install it: sudo pacman -S seahorse)")
    if args.dry_run:
        say("Dry run: nothing changed.")
        return 0
    if args.yes and hidden:
        raise KeysError("can't tell what would be replaced: run this without --yes")
    if args.yes and older:
        raise KeysError("GNOME Keyring's older values would be replaced: run this without --yes")
    if not go_ahead(args):
        return 0

    if not exists and not gnome.create_encrypted():
        say("Cancelled; nothing changed.")
        return 1
    with _gnome_open(BACK):
        gnome.unlock()
    check_encrypted(gnome, not exists, BACK)
    copied = v.everything()  # again: that took a while
    for attrs, secret in copied:
        gnome.take_back(attrs, secret)
    try:
        kept = vault.set_aside(path, v.key, copied, lambda: gnome.has_all(copied))
    except vault.VaultError as e:
        if not uses_vault():
            raise
        raise KeysError("%s. Your keys are still in the vault, and it's the one in use. To finish: "
                        "keys encrypt --gnome" % e) from None
    session.forget(v.path)  # where it was: a link to it is gone by now
    nudge.unlocked()
    say("Brought back and checked %s. Everything works as before, by the same names." % count(len(copied)))
    say("GNOME Keyring's own password opens them now, not the vault's." +
        (" It doesn't lock by itself after a while, as the vault did." if lock_after() else ""))
    say("The vault is kept, still encrypted: %s. Delete it, and its .bak, once you've used a key or two." % tilde(kept))
    if any(held for _, held in atrest.plain_files()):
        warn("some keys are still in a keyring without a password. To move them too: keys encrypt")
    return 0


# ---- keys lock --------------------------------------------------------------

def lock_with_screen():
    return files.setting(SCREEN) is True


UNITS = {"m": (60, "minute"), "h": (3600, "hour"), "d": (86400, "day")}


def duration(text):
    """"30m", "4h", "2d" or "never" -> seconds, 0 for never."""
    if text == "never":
        return 0
    m = re.fullmatch(r"([1-9][0-9]{0,3})([mhd])", text, re.ASCII)
    seconds = int(m[1]) * UNITS[m[2]][0] if m else 0
    if not 0 < seconds <= 30 * 86400:
        raise KeysError("--after takes a time like 30m, 4h or 2d (30 days at most), or never")
    return seconds


def in_words(seconds):
    for size, word in sorted(UNITS.values(), reverse=True):
        if seconds % size == 0:
            break
    return "%d %s%s" % (seconds // size, word, "" if seconds == size else "s")


def _lock_after(text):
    seconds = duration(text)
    if not uses_vault():
        raise KeysError("GNOME Keyring can't lock by itself after a while; keys' own vault can (keys encrypt --vault)")
    files.set_setting(LOCK_AFTER, seconds)
    session.used(vault.default_path(), seconds)  # from now, if it's open
    nudge.unlocked()  # the panel looks again
    say("Your keys lock once none was used for %s." % in_words(seconds) if seconds
        else "Your keys stay unlocked however long they aren't used.")


def cmd_lock(store, args):
    if args.after:
        _lock_after(args.after)
        if not args.with_screen:
            return 0
    if args.with_screen:
        if args.with_screen == "on":
            if not store.has_encrypted():
                raise KeysError("your keys share the desktop's keyring, which keys doesn't lock. "
                                "To give them one of their own: keys encrypt")
            if omarchy.request(window.TARGET, "passwordState") is None:
                warn("Omarchy's bar with the keys panel does this, and it isn't answering: "
                     "without it, your keys stay unlocked")
        files.set_setting(SCREEN, args.with_screen == "on")
        say("Your keys lock with your screen from now on." if args.with_screen == "on"
            else "Your keys stay unlocked when your screen locks.")
        return 0
    store.lock()
    allow.forget()
    nudge.unlocked()  # tells the panel to look again
    say("Locked.")
    return 0


def screen_locked(store_factory):
    """From the panel, when the screen locks."""
    if lock_with_screen():
        store_factory().lock()
        allow.forget()
        nudge.unlocked()
    return 0


# ---- keys password ----------------------------------------------------------

def _need_vault():
    if not uses_vault():
        raise KeysError("this is for keys' own vault (keys encrypt --vault). GNOME Keyring's password is changed "
                        "in Seahorse (Passwords and Keys; to install it: sudo pacman -S seahorse)")


def _with_current(path):
    """The vault, after typing its password now: unlocked isn't enough."""
    asked = window.ask("verify")
    if asked is None:
        key = vault.unlock(path, getpass.getpass("Current password (typing is hidden): "))
    elif not asked:
        return None
    else:
        key = session.load(path)
    return vault.Vault(path, key) if key else None


def _new_password(path, v, drop=(), found=None):
    code = show_code()
    password = newpassword.ask()
    if password is None:
        say("Cancelled; nothing changed. Your old password and recovery code still work, not the new code.")
        return 1
    try:
        v.set_password(password, code, drop, found)
    except vault.SavedAnyway:
        _keep_open(path, v)
        raise
    _keep_open(path, v)
    say("Done. The new password and recovery code work from now on, the old ones don't.")
    if cmd_backup.last():
        warn("your backups still open with the old ones. For a new one: keys backup")
    kept = vault.damaged_copies(path)
    if kept:
        warn("the old password still opens the damaged copies kept beside the vault. Delete them once you don't "
             "need them: %s" % ", ".join(tilde(p) for p in kept))
    return 0


def _start_over(which):
    """For a password nobody remembers. Nothing is destroyed: what can't be
    opened is set aside, still encrypted."""
    if nudge.by_agent() or not sys.stdin.isatty():
        raise KeysError("this gives up your keys: run it yourself, in a terminal")
    with one_move():
        if which != "gnome" and uses_vault():
            return _start_over_vault(vault.default_path())
        return _start_over_gnome(_gnome(prompt=False))


def _is_open(path):
    key = session.load(path)
    try:
        return key is not None and vault.Vault(path, key, any_age=True).list() is not None
    except KeysError:  # a key left from before, or a damaged file, opens nothing
        return False


def _sure():
    if input("To go on, type: start over\n> ").strip().lower() == "start over":
        return True
    say("Nothing changed.")
    return False


def _start_over_vault(path):
    if _is_open(path):
        raise KeysError("the vault is open right now, so nothing is lost: take your keys out while it is, with "
                        "keys encrypt --gnome. Then keys encrypt --vault makes a new one")
    say("Without its password or recovery code, nobody can open the vault, and its keys must be made again at their "
        "providers.\nThe file is kept, still encrypted, in case one of them turns up. After that, keys starts empty, or "
        "with what GNOME Keyring still has. With the recovery code, use this instead: keys password --forgot")
    if not _sure():
        return 1
    real = os.path.realpath(path)
    kept = vault.give_up(path)
    session.forget(real)
    nudge.unlocked()
    say("Done. The old vault: %s. If you find the password: keys import %s" % (tilde(kept), tilde(kept)))
    say("For a new one: keys encrypt --vault")
    return 0


def _start_over_gnome(gnome):
    if not gnome.has_encrypted():
        raise KeysError("your keys share the desktop's keyring; there is nothing of their own to start over")
    if not gnome.locked():
        raise KeysError("the “API keys” keyring is open right now, so nothing is lost: move your keys out of it while "
                        "it is, with keys encrypt --vault")
    say("Without its password, nobody can open the “API keys” keyring, and its keys must be made again at their "
        "providers.\nA copy of it is kept, still encrypted. Other apps' passwords aren't in it, and stay.")
    if not _sure():
        return 1
    kept = _keep_keyring(atrest.encrypted_file())
    gnome.give_up()
    nudge.unlocked()
    say("Done. The copy: %s. If you remember the password: move away any new %s, put the copy there, and log out "
        "and in." % (tilde(kept), tilde(atrest.encrypted_file())))
    say("For a new keyring: keys encrypt")
    return 0


def _keep_keyring(path):
    folder = os.path.dirname(vault.default_path())
    try:
        with open(path, "rb") as f:
            data = f.read()
        os.makedirs(folder, mode=0o700, exist_ok=True)
        n = 1
        while os.path.lexists(os.path.join(folder, "forgotten-%d.keyring" % n)):
            n += 1
        kept = os.path.join(folder, "forgotten-%d.keyring" % n)
        with os.fdopen(os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        with open(kept, "rb") as f:
            if data and f.read() == data:
                return kept
    except OSError as e:
        raise KeysError("couldn't keep a copy (%s), so nothing was changed" % e.strerror) from None
    raise KeysError("couldn't keep a copy, so nothing was changed")


def cmd_password(store, args):
    if args.start_over is not None:
        return _start_over(args.start_over)
    _need_vault()
    _need_person()
    path = vault.default_path()
    if args.forgot:
        v = vault.Vault(path, vault.unlock_with_code(path, getpass.getpass("Recovery code (typing is hidden): ")))
    else:
        v = _with_current(path)
        if v is None:
            say("Cancelled; nothing changed.")
            return 1
    v.list()  # says what's wrong with it before a new code is shown
    return _new_password(path, v)


# ---- keys repair ------------------------------------------------------------

def _opens(path, typed):
    for way in (vault.unlock, vault.unlock_with_code):
        try:
            return way(path, typed)
        except KeysError:
            continue
    return None


def _state(path, key):
    """(what's wrong, or "" ; names of lost values; whether it can be mended)"""
    if key is None:
        return "it doesn't open", [], False
    try:
        bad, slots, unlisted = vault.Vault(path, key, any_age=True).damage()
    except KeysError as e:
        return str(e), [], False
    wrong = (["lost: " + ", ".join(bad)] if bad else []) + ([] if slots else ["its password part was changed"]) + \
        (["%d without a name" % unlisted] if unlisted else [])
    return "; ".join(wrong), bad, True


def cmd_repair(store, args):
    _need_vault()
    _need_person()
    path = vault.default_path()
    backup = os.path.realpath(path) + ".bak"  # beside the file itself, if this is a link
    typed = getpass.getpass("Password or recovery code (typing is hidden): ")
    key, old = _opens(path, typed) or session.load(path), _opens(backup, typed)
    try:
        if key is not None:
            vault.Vault(path, key, any_age=True).list()
    except vault.KeyChanged:
        key = None  # left from before the password changed
    except KeysError:
        pass  # damaged, which _state tells
    if key is None and old is None:
        raise KeysError("that opens neither the vault nor its backup; nothing was changed")
    wrong, lost, mendable = _state(path, key)
    older = mendable and vault.Vault(path, key).missing()
    if not wrong and not older:
        say("Nothing is wrong with the vault.")
        return 0
    if wrong:
        say("The vault: %s." % wrong)
    if older:
        say("The vault is an older copy, without the last %s made here." % count(older, "change"))
    if old is not None and not _state(backup, old)[0] and (wrong or vault.Vault(backup, old).saves() > vault.Vault(
            path, key, any_age=True).saves()):
        n = len(vault.Vault(backup, old).list())
        when = dt.datetime.fromtimestamp(os.stat(backup).st_mtime).strftime("%Y-%m-%d %H:%M")
        say("Its last version, from %s, is fine: %s.%s" % (when, count(n), _differences(path, key, backup, old)))
        if key is None:
            say("What you typed opens that version, not the vault itself: the vault may just have another password. "
                "If you know it, answer no, and run this again with it.")
        if yes("Go back to it? The %s one is kept beside it." % ("damaged" if wrong and key is not None else "other")):
            kept = vault.restore(path, old, force=key is None)
            _keep_open(path, vault.Vault(path, old))
            say("Done.%s" % (" The other one: %s" % tilde(kept) if kept else ""))
            return 0
    if older:
        say("If you put that copy there yourself, from a backup or another computer, you can keep it. If you didn't, "
            "whoever did may know its password, and could read what you save in it.")
        if not yes("Use this older copy from now on?"):
            say("Nothing changed.")
            return 1
        vault.Vault(path, key).accept()
        if not wrong:
            _keep_open(path, vault.Vault(path, key))
            say("Done.")
            return 0
    if not mendable:
        raise KeysError("nothing else can be done with it here; nothing was changed")
    found = _from_backup(backup, old, lost)
    gone = [name for name in lost if name not in found]
    say("It can be mended with a new password and recovery code.")
    if found:
        say("From the last version, maybe older than what was lost: %s." % ", ".join(sorted(found)))
    if gone:
        say("Lost in both, so dropped: %s. Make them again at their providers." % ", ".join(sorted(gone)))
    if not yes("Mend it?"):
        say("Nothing changed.")
        return 1
    return _new_password(path, vault.Vault(path, key), gone, found)


def _from_backup(backup, key, names):
    """The values vault.bak still has of these keys."""
    found = {}
    for name in names if key is not None else ():
        try:
            found[name] = vault.Vault(backup, key).secret(name)
        except KeysError:
            continue
    return found


def _differences(path, key, backup, old):
    """What going back would undo, in words."""
    try:
        now, before = vault.Vault(path, key, any_age=True), vault.Vault(backup, old)
        have = {a["name"]: a for a in now.list()}
        had = {a["name"]: a for a in before.list()}
    except (KeysError, TypeError, ValueError):
        return "\nKeys added or changed after that would be lost: the vault can't be read to say which."

    def changed(name):
        try:
            return have[name] != had[name] or now.secret(name) != before.secret(name)
        except KeysError:
            return False  # the lost one: that's what going back is for
    out = ""
    for what, names in (("doesn't have", have.keys() - had.keys()), ("still has", had.keys() - have.keys()),
                        ("has an older version of", {n for n in have.keys() & had.keys() if changed(n)})):
        if names:
            out += "\nIt %s: %s." % (what, ", ".join(sorted(names)))
    return out
