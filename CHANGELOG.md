# Changelog

All notable changes to `keys`. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-12

### Added

- `keys add`, `list`, `copy`, `rm`, backed by GNOME Keyring through
  libsecret. Metadata and a masked hint live in item attributes, so listing
  never decrypts a secret.
- `keys copy` serves the secret with `wl-copy --sensitive`, which keeps it
  out of clipboard history, and clears the clipboard after 30s unless
  something newer was copied.
- Omarchy bar plugin `keypaa.keys`: a key icon and a keyboard-driven panel
  with fuzzy search; Enter copies. Hotkey: Super+Ctrl+Alt+K.
- English and French strings.

[1.0.0]: https://github.com/keypaa/keys/releases/tag/v1.0.0
