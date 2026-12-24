"""The vault (vault.py) with the methods of KeyringStore, so the commands
don't know which they use. stores.py picks."""

import contextlib
import getpass
import os
import sys

from . import files, nudge, session, vault, window
from .model import KeyringLocked, KeysError
from .ui import warn

LOCK_AFTER = "lockAfter"  # in config.json, seconds; 0: never


def lock_after():
    """Seconds without a key being used before the vault locks."""
    value = files.setting(LOCK_AFTER)
    return value if type(value) is int and 0 <= value <= 30 * 86400 else session.TIMEOUT


def locks_in():
    """For the panel: seconds until the vault locks by itself, or None."""
    try:
        return session.locks_in(vault.default_path(), lock_after())
    except KeysError:
        return None


class VaultStore:
    damage_told = False
    on_unlock = None  # called when the user has just typed the password

    def __init__(self, prompt=None, path=None):
        """`prompt`: as for KeyringStore."""
        self.prompt = nudge.may_prompt() if prompt is None else prompt
        self.path = path or vault.default_path()

    # -- open or not

    def locked(self):
        return session.load(self.path) is None

    def lock(self):
        session.forget(self.path)

    def open_with(self, password):
        """Unlock with this password. -> False when it's wrong, even if the
        vault was open already."""
        try:
            key = vault.unlock(self.path, password)
        except vault.WrongPassword:
            return False
        with contextlib.suppress(vault.Damaged):  # some of it may still be read
            vault.Vault(self.path, key).list()  # an older copy stays shut
        session.save(self.path, key, lock_after)
        return True

    def create_with(self, password):
        raise KeysError("your keys are in a vault already")

    def has_encrypted(self):
        return True

    def _ask(self):
        warn("the keyring is locked: type its password")
        if window.ask("unlock") is None and sys.stdin.isatty():  # not on Omarchy
            for _ in range(3):
                try:
                    typed = getpass.getpass("Password (typing is hidden): ")
                except EOFError:
                    return
                if not typed or self.open_with(typed):
                    return
                warn("wrong password. With the recovery code: keys password --forgot")

    def _open(self):
        key = session.load(self.path)
        if key is None and not os.path.exists(self.path):
            vault.unlock(self.path, "-")  # says what's missing, before a password is asked for
        if key is None and self.prompt:
            self._ask()
            key = session.load(self.path)
            if key is not None and self.on_unlock:
                self.on_unlock()
        if key is None:
            raise KeyringLocked()
        return vault.Vault(self.path, key)

    def _with(self, use):
        v = self._open()
        try:
            result = use(v)
        except vault.KeyChanged:  # in another session, or a vault put in its place
            if session.load(self.path) == v.key:
                self.lock()
            v = self._open()
            result = use(v)
        if not v.sound and not self.damage_told:
            self.damage_told = True
            warn("the vault is damaged, though it still opens. To see what's wrong, and mend it: keys repair")
        return result

    def _use(self, use):
        """The same for what counts as using a key: listing them doesn't, or
        the panel would keep the vault open all day."""
        result = self._with(use)
        session.used(self.path, lock_after)
        return result

    def unlock(self):
        """Ask for the password, wherever this runs: the user just asked to."""
        self.prompt = True
        self._with(lambda v: v.list())

    # -- keys

    def list(self):
        return self._with(lambda v: v.list())

    def get(self, name):
        return next((a for a in self.list() if a["name"] == name), None)

    def secret(self, name):
        return self._use(lambda v: v.secret(name))

    def store(self, attrs, secret):
        """A new key: one another program just saved by that name stays."""
        self._use(lambda v: v.put(attrs, secret, new=True))

    def replace(self, name, attrs, secret):
        self._use(lambda v: v.put(attrs, secret, new=attrs["name"] != name))
        if attrs["name"] != name:
            self.remove(name)

    def update(self, name, attrs):
        self._use(lambda v: v.update(name, attrs))

    def remove(self, name):
        if self.get(name) is None:
            return False
        self._use(lambda v: v.remove(name))
        return True

    def backup(self, folder, name):
        return self._with(lambda v: v.backup(folder, name))

    def damage(self):
        return self._with(lambda v: v.damage())
