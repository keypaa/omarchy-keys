"""GNOME Keyring through libsecret (PyGObject).

One keyring item per key. Its attributes hold the metadata and a masked hint,
so listing, editing and renaming never decrypt a secret; only `secret()` does.
"""

from .model import ATTRS, KeysError, item_label

SCHEMA_NAME = "dev.keypaa.keys"


class KeyringStore:
    def __init__(self):
        try:
            import gi
            gi.require_version("Secret", "1")
            from gi.repository import Secret
        except (ImportError, ValueError) as e:
            raise KeysError("libsecret's Python bindings are missing (install python-gobject and libsecret): %s" % e)
        self.Secret = Secret
        S = Secret.SchemaAttributeType.STRING
        self.schema = Secret.Schema.new(SCHEMA_NAME, Secret.SchemaFlags.NONE, {k: S for k in ATTRS})

    def _clean(self, attrs):
        # libsecret matches attributes exactly, so never store empty strings
        # (an empty `var` means "derived from the provider").
        return {k: v for k, v in attrs.items() if k in ATTRS and v}

    def list(self):
        # No LOAD_SECRETS flag: only attributes come back, nothing is decrypted.
        items = self.Secret.password_search_sync(self.schema, {}, self.Secret.SearchFlags.ALL, None)
        return [dict(item.get_attributes()) for item in items]

    def get(self, name):
        for attrs in self.list():
            if attrs.get("name") == name:
                return attrs
        return None

    def secret(self, name):
        value = self.Secret.password_lookup_sync(self.schema, {"name": name}, None)
        if value is None:
            raise KeysError("no key named %r" % name)
        return value

    def store(self, attrs, secret):
        attrs = self._clean(attrs)
        try:
            ok = self.Secret.password_store_sync(
                self.schema, attrs, self.Secret.COLLECTION_DEFAULT, item_label(attrs), secret, None)
        except Exception as e:  # GLib.Error: a dismissed unlock prompt, no keyring daemon
            raise KeysError("the keyring refused to store the key: %s" % getattr(e, "message", e))
        if not ok:
            raise KeysError("the keyring refused to store the key")

    def _items(self, name):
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
                item.delete_sync(None)
        # Otherwise libsecret replaced the item in place (same attributes).

    def update(self, name, attrs):
        """Replace an item's attributes in place. The secret is not touched."""
        service = self.Secret.Service.get_sync(self.Secret.ServiceFlags.NONE, None)
        flags = self.Secret.SearchFlags.ALL | self.Secret.SearchFlags.UNLOCK
        items = service.search_sync(self.schema, {"name": name}, flags, None)
        if len(items) != 1:
            raise KeysError("expected one keyring item named %r, found %d" % (name, len(items)))
        attrs = self._clean(attrs)
        items[0].set_attributes_sync(self.schema, attrs, None)
        items[0].set_label_sync(item_label(attrs), None)

    def remove(self, name):
        return self.Secret.password_clear_sync(self.schema, {"name": name}, None)
