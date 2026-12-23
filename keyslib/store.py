"""GNOME Keyring through libsecret (PyGObject).

One keyring item per key. Its attributes hold the metadata and a masked hint,
so listing, editing and renaming never decrypt a secret; only `secret()` does.

A locked keyring that hasn't been opened this session doesn't say what's in
it: a search comes back empty, exactly as if no key were saved. So an empty
answer is only believed once the keyring is known to be unlocked.
"""

import contextlib
import fcntl
import hmac
import os

from . import vault
from .model import ATTRS, KeyringError, KeyringLocked, KeysError, item_label, no_key
from . import window
from .nudge import may_prompt
from .ui import warn

SCHEMA_NAME = "dev.keypaa.keys"
BUS_NAME = "org.freedesktop.secrets"
# The keyring `keys encrypt` makes. GNOME Keyring names its D-Bus path and its
# file (atrest.ENCRYPTED_FILE) after the label.
ENCRYPTED_LABEL = "API keys"
ENCRYPTED = "/org/freedesktop/secrets/collection/API_5fkeys"

# "Internal, unsupported": GNOME Keyring's PAM module and its tests use it.
INTERNAL = "org.gnome.keyring.InternalUnsupportedGuiltRiddenInterface"

# GDBusError: nobody owns the name (2, 3), or starting its owner failed (23-32).
NO_SERVICE = {2, 3} | set(range(23, 33))
# GDBusError: no such method (19), object, interface or property (41-43).
NO_OBJECT = {19, 41, 42, 43}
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


def is_encrypted_item(item):
    return item.get_object_path().startswith(ENCRYPTED + "/")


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


@contextlib.contextmanager
def _one_writer():
    """GNOME Keyring takes two keys by one name, so looking and saving must
    not mix with another keys doing the same."""
    folder = os.environ.get("XDG_RUNTIME_DIR")
    fd = None
    try:
        if folder:
            with contextlib.suppress(OSError):
                fd = os.open(os.path.join(folder, "keys-saving"),
                             os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
                fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        if fd is not None:
            os.close(fd)


class KeyringStore:
    """Keys live in the encrypted keyring `keys encrypt` makes, once it exists,
    and in the desktop's default keyring until then. While a move between the
    two is unfinished a key can be in both; the encrypted copy is the one used."""

    on_unlock = None  # called when the user has just typed the password

    def __init__(self, prompt=None):
        """`prompt`: whether a locked keyring may ask for its password. By
        default only in a terminal, never for the panel, a timer or an agent."""
        self.prompt = may_prompt() if prompt is None else prompt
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

    # -- which keyring, and is it open

    _held = None

    def _service(self):
        # Held here: libsecret only keeps a weak reference, and an item whose
        # service is gone hangs when its secret is asked for.
        # Always go through it before asking D-Bus for a property: getting it
        # makes a first call, without which gnome-keyring-daemon can abort (it
        # doesn't know the client yet), locking every keyring.
        if self._held is None:
            self._held = self.Secret.Service.get_sync(self.Secret.ServiceFlags.NONE, None)
        return self._held

    def _locked_at(self, path):
        """Whether the keyring at `path` is locked, asked afresh; None when
        there is no such keyring. Never unlocks it."""
        with keyring_errors():
            try:
                reply = self._service().get_connection().call_sync(
                    BUS_NAME, path, "org.freedesktop.DBus.Properties", "Get",
                    self.GLib.Variant("(ss)", ("org.freedesktop.Secret.Collection", "Locked")),
                    None, 0, -1, None)
            except Exception as e:
                if getattr(e, "domain", "") == "g-dbus-error-quark" and e.code in NO_OBJECT:
                    return None
                raise
            return bool(reply.unpack()[0])

    def has_encrypted(self):
        """Whether `keys encrypt` made its keyring."""
        return self._locked_at(ENCRYPTED) is not None

    def _home(self):
        """The path of the keyring new keys go to; None before there is any."""
        if self.has_encrypted():
            return ENCRYPTED
        with keyring_errors():
            collection = self.Secret.Collection.for_alias_sync(
                self._service(), "default", self.Secret.CollectionFlags.NONE, None)
            return collection.get_object_path() if collection else None

    def locked(self):
        home = self._home()
        return home is not None and bool(self._locked_at(home))

    def _open(self, path=None):
        """Return with the keyring (by default, the one keys go to) unlocked,
        or raise KeyringLocked."""
        path = path or self._home()
        if path is None or not self._locked_at(path):
            return
        # A keyring without a password (Omarchy's default) also says it's locked
        # until something opens it. The service's Unlock opens it at once; for
        # one with a password it only returns a prompt, which isn't shown
        # unless it's asked for.
        with keyring_errors():
            self._service().call_sync("Unlock", self.GLib.Variant("(ao)", ([path],)), 0, -1, None)
        if self._opened(path):
            return
        if self.prompt:
            warn("the keyring is locked: type its password in the window that opens")
            # With a vault, "unlock" would be about that one.
            if window.ask("gnome" if vault.exists(vault.default_path()) else "unlock") is None:  # not on Omarchy: GNOME's own
                with contextlib.suppress(KeyringError), keyring_errors():
                    service = self._service()
                    service.load_collections_sync(None)
                    service.unlock_sync([c for c in service.get_collections() if c.get_object_path() == path], None)
            if self._opened(path):
                if self.on_unlock:
                    self.on_unlock()
                return
        raise KeyringLocked()

    def _opened(self, path):
        if self._locked_at(path):
            return False
        # libsecret keeps the items it met while the keyring was locked, with
        # no names on them: start over with a fresh connection. Items fetched
        # before this are dead, hence _ready().
        self.Secret.Service.disconnect()
        self._held = None
        return True

    def unlock(self):
        """Ask for the password, wherever this runs: the user just asked to."""
        self.prompt = True
        self._open()

    def lock(self):
        """Lock the keys' own keyring; the desktop's isn't ours to lock."""
        if not self.has_encrypted():
            raise KeysError("your keys share the desktop's keyring, which keys doesn't lock. "
                            "To give them one of their own: keys encrypt")
        with keyring_errors():
            self._service().call_sync("Lock", self.GLib.Variant("(ao)", ([ENCRYPTED],)), 0, -1, None)
        if not self._locked_at(ENCRYPTED):
            raise KeysError("the keyring didn't lock")

    def _with_password(self, method, before, password):
        """GNOME Keyring's own way in for a password that isn't typed in its
        window. Encrypted for the session, so not readable on the bus.
        -> its answer, or None when the password is wrong."""
        service = self._service()
        with keyring_errors():
            service.ensure_session_sync(None)
            secret = service.encode_dbus_secret(self.Secret.Value.new(password, -1, "text/plain"))
            try:
                return service.get_connection().call_sync(
                    BUS_NAME, "/org/freedesktop/secrets", INTERNAL, method,
                    self.GLib.Variant.new_tuple(before, secret), None, 0, -1, None)
            except Exception as e:
                if "org.gnome.keyring.Error.Denied" in str(getattr(e, "message", "")):
                    return None
                if getattr(e, "domain", "") == "g-dbus-error-quark" and e.code in NO_OBJECT:
                    raise KeyringError("this Secret Service only takes a password in its own window",
                                       "Unlock it there, then try again") from None
                raise

    def open_with(self, password):
        """Unlock with this password. -> False when it's wrong."""
        path = self._home()
        if path is None or not self._locked_at(path):
            return True
        if self._with_password("UnlockWithMasterPassword", self.GLib.Variant("o", path), password) is None:
            return False
        return self._opened(path)

    def create_with(self, password):
        """Make the encrypted keyring, with this password."""
        if not password:
            raise KeysError("a blank password means no encryption")
        if self.has_encrypted():
            raise KeysError("the “%s” keyring is already there" % ENCRYPTED_LABEL)
        label = {"org.freedesktop.Secret.Collection.Label": self.GLib.Variant("s", ENCRYPTED_LABEL)}
        self._with_password("CreateWithMasterPassword", self.GLib.Variant("a{sv}", label), password)
        if not self.has_encrypted():
            raise KeysError("the keyring service didn't make the “%s” keyring; nothing was changed" % ENCRYPTED_LABEL)

    @staticmethod
    def _still_used():
        """Refuse to change GNOME Keyring once the keys left it: this command
        may have started, and asked something, before they did."""
        if vault.exists(vault.default_path()):
            raise KeysError("your keys moved to a vault meanwhile; nothing was changed. Run this again")

    # -- items

    def _items(self, name=None):
        """The keyring items for one key, or all; the encrypted keyring's first.
        No LOAD_SECRETS flag: only attributes come back, nothing is decrypted."""
        with keyring_errors():
            items = self._service().search_sync(self.schema, {"name": name} if name else {},
                                                self.Secret.SearchFlags.ALL, None)
        # Then the newest: if saving a new value was cut short, that one counts.
        return sorted(items, key=lambda i: (not is_encrypted_item(i), -i.get_modified()))

    def list(self):
        # A locked encrypted keyring must open first: with a move unfinished,
        # what the old one still holds would pass for the whole list.
        if self.has_encrypted():
            self._open()
        items = self._items()
        if not items:
            self._open()
            items = self._items()
        found = {}
        for item in items:
            attrs = dict(item.get_attributes())
            found.setdefault(attrs.get("name"), attrs)
        return list(found.values())

    def get(self, name):
        for attrs in self.list():
            if attrs.get("name") == name:
                return attrs
        return None

    def _ready(self, item):
        """`item`, with its keyring open and fetched afresh."""
        path, name = item.get_object_path(), item.get_attributes().get("name")
        self._open(path.rsplit("/", 1)[0])
        for fresh in self._items(name):
            if fresh.get_object_path() == path:
                return fresh
        raise KeysError("%s changed in the keyring meanwhile; try again" % name)

    def _secret_of(self, item):
        item = self._ready(item)
        with keyring_errors():
            item.load_secret_sync(None)
            value = item.get_secret()
        text = value.get_text() if value else None
        if text is None:
            raise KeysError("the keyring returned no secret for %r" % item.get_attributes().get("name"))
        return text

    def secret(self, name):
        if self.has_encrypted():
            self._open()
            items = self._items(name)
            if not items:
                raise no_key(name)
            return self._secret_of(items[0])
        items = self._items(name)
        if items:
            return self._secret_of(items[0])
        with keyring_errors():
            value = self.Secret.password_lookup_sync(self.schema, {"name": name}, None)
        if value is None:
            if self.locked():  # the password prompt was dismissed
                raise KeyringLocked()
            raise no_key(name)
        return value

    def store(self, attrs, secret, collection=None):
        """A new key. Not over one that another program just saved."""
        attrs = self._clean(attrs)
        with _one_writer():
            self._still_used()
            self._open()
            if collection is None and self._items(attrs["name"]):
                raise KeysError("there is already a key named %r; nothing was changed" % attrs["name"])
            self._store(attrs, secret, collection)

    def _store(self, attrs, secret, collection=None):
        self._open()
        collection = collection or (ENCRYPTED if self.has_encrypted() else self.Secret.COLLECTION_DEFAULT)
        with keyring_errors():
            ok = self.Secret.password_store_sync(self.schema, attrs, collection, item_label(attrs), secret, None)
        if not ok:
            raise KeysError("the keyring refused to store the key")

    def replace(self, name, attrs, secret):
        """Store the new secret, and only then delete the old item: if storing
        fails (a locked keyring, a dismissed prompt), the old key survives."""
        attrs = self._clean(attrs)
        with _one_writer():
            self._still_used()
            self._store(attrs, secret)
            kept = self._copy_of(attrs, secret, ENCRYPTED if self.has_encrypted() else None)
            if kept is None:
                raise KeysError("the keyring didn't give %s back as it was saved; the old one is still there" % name)
            for item in self._items(name):
                if item.get_object_path() != kept.get_object_path():
                    self._delete(item)

    def _delete(self, item):
        item = self._ready(item)
        with keyring_errors():
            item.delete_sync(None)

    def update(self, name, attrs):
        """Replace an item's attributes in place. The secret is not touched."""
        self._still_used()
        self._open()
        items = self._items(name)
        if len(items) > 1 and is_encrypted_item(items[0]):
            raise KeysError("%s is still in the old keyring too. Finish the move first: keys encrypt" % name)
        if len(items) != 1:
            raise no_key(name) if not items else KeysError(
                "%s is in the keyring %d times. To have only the right one: keys add --force %s" % (name, len(items), name))
        item = self._ready(items[0])
        attrs = self._clean(attrs)
        with keyring_errors():
            item.set_attributes_sync(self.schema, attrs, None)
            item.set_label_sync(item_label(attrs), None)

    def remove(self, name):
        self._still_used()
        self._open()
        items = self._items(name)
        for item in items:
            self._delete(item)
        return bool(items)

    # -- keys encrypt --vault: out of GNOME Keyring altogether

    def items(self):
        """Every item, in either keyring."""
        return self._items()

    def clean(self, attrs):
        return self._clean(attrs)

    def secret_of(self, item):
        return self._secret_of(item)

    def delete(self, item):
        self._delete(item)

    # -- keys encrypt --gnome: back from the vault

    def take_back(self, attrs, secret):
        """This key, with this value, in the encrypted keyring: written if it
        isn't there, read back and compared. Only then do any others by that
        name go, in either keyring."""
        attrs = self._clean(attrs)
        copy = self._copy_of(attrs, secret)
        if copy is None:
            self._store(attrs, secret, ENCRYPTED)
            copy = self._copy_of(attrs, secret)
            if copy is None:
                raise KeysError("the copy of %s didn't come back the same; your keys are still in the vault"
                                % attrs["name"])
        for item in self._items(attrs["name"]):
            if item.get_object_path() != copy.get_object_path():
                self._delete(item)

    def has_all(self, copied):
        """Whether take_back()'s copies are all still what is used."""
        return all(self._copy_of(self._clean(a), s) is not None and len(self._items(a["name"])) == 1 for a, s in copied)

    def hidden_default(self):
        """Whether the desktop's default keyring stays locked: keys saved in
        it before wouldn't be seen."""
        with keyring_errors():
            default = self.Secret.Collection.for_alias_sync(
                self._service(), "default", self.Secret.CollectionFlags.NONE, None)
            path = default.get_object_path() if default else None
            if path is None or path == ENCRYPTED or not self._locked_at(path):
                return False
            # Opens one without a password; only returns a prompt otherwise.
            self._service().call_sync("Unlock", self.GLib.Variant("(ao)", ([path],)), 0, -1, None)
        return bool(self._locked_at(path))

    def _copy_of(self, attrs, secret, where=ENCRYPTED):
        for item in self._items(attrs["name"]):
            if (where is None or is_encrypted_item(item)) and self._clean(dict(item.get_attributes())) == attrs and \
                    hmac.compare_digest(self._secret_of(item).encode(), secret.encode()):
                return item
        return None

    # -- keys encrypt: from the old keyring into the encrypted one

    def create_encrypted(self):
        """Make the encrypted keyring; the desktop asks for its password.
        -> False when that was cancelled."""
        asked = window.ask("create")
        if asked is not None:
            if asked:
                self._find_made()
            return asked
        with keyring_errors():
            try:
                made = self.Secret.Collection.create_sync(self._service(), ENCRYPTED_LABEL, None,
                                                          self.Secret.CollectionCreateFlags.NONE, None)
            except Exception as e:
                # Cancelled: libsecret then looks for a keyring at "/".
                if getattr(e, "domain", "") == "g-dbus-error-quark" and e.code in NO_OBJECT:
                    if not self.has_encrypted():
                        # Or, about once in 250, it took the password and made nothing.
                        warn("GNOME Keyring made no keyring. If you did choose a password, run this again")
                        return False
                    # Now and then it says that of one it did make.
                    self._find_made()
                    return True
                raise
        if made is None:
            return False
        self._made = made
        if made.get_object_path() != ENCRYPTED:
            with keyring_errors():
                made.delete_sync(None)  # just made, and empty
            raise KeysError("this Secret Service names keyrings in a way keys doesn't know, so nothing was "
                            "changed. keys encrypt needs GNOME Keyring")
        return True

    def _find_made(self):
        """The keyring just made, by another process: this connection's list
        is older than it."""
        self.Secret.Service.disconnect()
        self._held = None
        with keyring_errors():
            self._service().load_collections_sync(None)
            self._made = next(c for c in self._service().get_collections() if c.get_object_path() == ENCRYPTED)

    def _delete_encrypted(self):
        with keyring_errors():
            self._service().get_connection().call_sync(
                BUS_NAME, ENCRYPTED, "org.freedesktop.Secret.Collection", "Delete", None, None, 0, -1, None)
        self.Secret.Service.disconnect()
        self._held = None
        return not self.has_encrypted()

    def drop_emptied(self):
        """After a move to the vault: a keyring left with nothing in it would
        only ask for its password if the keys ever came back."""
        if self._locked_at(ENCRYPTED) is not False:
            return
        with keyring_errors():
            items = self._service().get_connection().call_sync(
                BUS_NAME, ENCRYPTED, "org.freedesktop.DBus.Properties", "Get",
                self.GLib.Variant("(ss)", ("org.freedesktop.Secret.Collection", "Items")), None, 0, -1, None).unpack()[0]
        if not items:
            self._delete_encrypted()

    def give_up(self):
        """Remove the encrypted keyring though nobody can open it."""
        if not self._delete_encrypted():
            raise KeysError("the keyring service didn't remove it")

    def drop_empty_encrypted(self):
        """Take back a keyring create_encrypted() just made. Refuses one that
        holds anything."""
        with keyring_errors():
            self._made.load_items_sync(None)
            if self._made.get_items():
                raise KeysError("the “%s” keyring isn't empty; left it alone" % ENCRYPTED_LABEL)
            self._made.delete_sync(None)

    def outside_encrypted(self):
        """The items still in another keyring."""
        return [i for i in self._items() if not is_encrypted_item(i)]

    def copy_in(self, item):
        """Put a copy of `item` in the encrypted keyring, then check it: read
        back from the keyring, secret and details must be the same. The
        original isn't touched. -> False when it was there already."""
        attrs, secret = self._clean(dict(item.get_attributes())), self._secret_of(item)
        name = attrs.get("name")
        self._open()
        existing = [i for i in self._items(name) if is_encrypted_item(i)]
        if existing:
            self._same(existing[0], secret, name)
            return False
        self.store(attrs, secret, ENCRYPTED)
        copies = [i for i in self._items(name) if is_encrypted_item(i)]
        if len(copies) != 1 or self._clean(dict(copies[0].get_attributes())) != attrs:
            raise KeysError("the copy of %s didn't come back the same; nothing was removed" % name)
        self._same(copies[0], secret, name)
        return True

    def _same(self, copy, secret, name):
        if not hmac.compare_digest(self._secret_of(copy).encode(), secret.encode()):
            raise KeysError("%s is in both keyrings with different values; nothing was removed. Copy the right "
                            "one from its provider, then: keys add -c --force %s" % (name, name))

    def remove_original(self, item):
        """Delete an item copy_in() copied, after checking the copy once more."""
        name = item.get_attributes().get("name")
        copies = [i for i in self._items(name) if is_encrypted_item(i)]
        if is_encrypted_item(item) or len(copies) != 1:
            raise KeysError("%s has no copy in the encrypted keyring; kept it where it is" % name)
        self._same(copies[0], self._secret_of(item), name)
        self._delete(item)
