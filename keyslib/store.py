"""GNOME Keyring through libsecret (PyGObject).

One keyring item per key. Its attributes hold the metadata and a masked hint,
so listing, editing and renaming never decrypt a secret; only `secret()` does.

A locked keyring that hasn't been opened this session doesn't say what's in
it: a search comes back empty, exactly as if no key were saved. So an empty
answer is only believed once the keyring is known to be unlocked.
"""

import contextlib
import sys

from .model import ATTRS, KeyringError, KeyringLocked, KeysError, item_label
from .ui import warn

SCHEMA_NAME = "dev.keypaa.keys"

# GDBusError: nobody owns the name (2, 3), or starting its owner failed (23-32).
NO_SERVICE = {2, 3} | set(range(23, 33))
SECRET_IS_LOCKED = 2


def explain(domain, code, message):
    """A GLib error from libsecret, as one of ours."""
    text = (str(message or "").strip().splitlines() or ["no reason given"])[0]
    remote = "GDBus.Error:" in text
    if domain == "secret-error" and code == SECRET_IS_LOCKED:
        return KeyringLocked()
    if domain == "g-dbus-error-quark" and code in NO_SERVICE:
        return KeyringError("no Secret Service is running, so there is no keyring to use",
                            "Start it: systemctl --user start gnome-keyring-daemon.service")
    if domain == "g-io-error-quark" and not remote:  # the session bus itself
        return KeyringError("can't reach your desktop session's D-Bus",
                            "Run keys from a terminal in your desktop session, not over ssh, sudo or cron")
    return KeyringError("the keyring answered with an error: %s" % text.replace("GDBus.Error:", "")[:160],
                        "Check it with: keys doctor")


@contextlib.contextmanager
def keyring_errors():
    """Turn GLib errors into KeysErrors: a message and a fix, no traceback."""
    try:
        yield
    except KeysError:
        raise
    except Exception as e:
        if not hasattr(e, "domain"):  # not a GLib.Error: a bug, so let it show
            raise
        raise explain(e.domain, e.code, e.message) from None


class KeyringStore:
    def __init__(self, prompt=None):
        """`prompt`: whether a locked keyring may ask for its password. By
        default only in a terminal, never for the panel, a timer or an agent."""
        self.prompt = sys.stdin.isatty() and sys.stderr.isatty() if prompt is None else prompt
        try:
            import gi
            gi.require_version("Secret", "1")
            from gi.repository import GLib, Secret
        except (ImportError, ValueError) as e:
            raise KeysError("libsecret's Python bindings are missing (install python-gobject and libsecret): %s" % e)
        self.Secret, self.GLib = Secret, GLib
        S = Secret.SchemaAttributeType.STRING
        self.schema = Secret.Schema.new(SCHEMA_NAME, Secret.SchemaFlags.NONE, {k: S for k in ATTRS})

    def _clean(self, attrs):
        # libsecret matches attributes exactly, so never store empty strings
        # (an empty `var` means "derived from the provider").
        return {k: v for k, v in attrs.items() if k in ATTRS and v}

    def _default_collection(self):
        service = self.Secret.Service.get_sync(self.Secret.ServiceFlags.NONE, None)
        return service, self.Secret.Collection.for_alias_sync(
            service, "default", self.Secret.CollectionFlags.NONE, None)

    def locked(self):
        """Whether the default keyring is locked. Never unlocks it."""
        with keyring_errors():
            _, collection = self._default_collection()
            return collection is not None and bool(collection.get_locked())

    def _open(self):
        """Return with the default keyring unlocked, or raise KeyringLocked."""
        if not self.locked():
            return
        # A keyring without a password (Omarchy's default) also says it's locked
        # until something opens it. The service's Unlock opens it at once; for
        # one with a password it only returns a prompt, which isn't shown
        # unless it's asked for.
        with keyring_errors():
            service, collection = self._default_collection()
            service.call_sync("Unlock", self.GLib.Variant("(ao)", ([collection.get_object_path()],)),
                              0, -1, None)
        if not self.locked():
            return
        if self.prompt:
            warn("the keyring is locked: type its password in the window that opens")
            with contextlib.suppress(KeyringError), keyring_errors():
                service, collection = self._default_collection()
                service.unlock_sync([collection], None)
            if not self.locked():
                return
        raise KeyringLocked()

    def _search(self):
        # No LOAD_SECRETS flag: only attributes come back, nothing is decrypted.
        with keyring_errors():
            items = self.Secret.password_search_sync(self.schema, {}, self.Secret.SearchFlags.ALL, None)
            return [dict(item.get_attributes()) for item in items]

    def list(self):
        found = self._search()
        if found:
            return found
        self._open()
        return self._search()

    def get(self, name):
        for attrs in self.list():
            if attrs.get("name") == name:
                return attrs
        return None

    def secret(self, name):
        with keyring_errors():
            value = self.Secret.password_lookup_sync(self.schema, {"name": name}, None)
        if value is None:
            if self.locked():  # the password prompt was dismissed
                raise KeyringLocked()
            raise KeysError("no key named %r" % name)
        return value

    def store(self, attrs, secret):
        attrs = self._clean(attrs)
        self._open()
        with keyring_errors():
            ok = self.Secret.password_store_sync(
                self.schema, attrs, self.Secret.COLLECTION_DEFAULT, item_label(attrs), secret, None)
        if not ok:
            raise KeysError("the keyring refused to store the key")

    def _items(self, name):
        with keyring_errors():
            service = self.Secret.Service.get_sync(self.Secret.ServiceFlags.NONE, None)
            return service.search_sync(self.schema, {"name": name}, self.Secret.SearchFlags.ALL, None)

    def replace(self, name, attrs, secret):
        """Store the new secret, and only then delete the old item: if storing
        fails (a locked keyring, a dismissed prompt), the old key survives."""
        before = {i.get_object_path(): i for i in self._items(name)}
        self.store(attrs, secret)
        after = {i.get_object_path() for i in self._items(name)}
        if after - set(before):  # a new item: the old ones go
            for path, item in before.items():
                with keyring_errors():
                    item.delete_sync(None)
        # Otherwise libsecret replaced the item in place (same attributes).

    def update(self, name, attrs):
        """Replace an item's attributes in place. The secret is not touched."""
        self._open()
        items = self._items(name)
        if len(items) != 1:
            raise KeysError("expected one keyring item named %r, found %d" % (name, len(items)))
        attrs = self._clean(attrs)
        with keyring_errors():
            items[0].set_attributes_sync(self.schema, attrs, None)
            items[0].set_label_sync(item_label(attrs), None)

    def remove(self, name):
        self._open()
        with keyring_errors():
            return self.Secret.password_clear_sync(self.schema, {"name": name}, None)
