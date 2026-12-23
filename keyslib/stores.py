"""Where the user's keys are: the vault once there is one, else GNOME Keyring."""

from . import vault


def uses_vault():
    return vault.exists(vault.default_path())


def open_store(prompt=None):
    if uses_vault():
        from .vaultstore import VaultStore
        return VaultStore(prompt)
    from .store import KeyringStore
    return KeyringStore(prompt)
