# Changelog

All notable changes to `keys`. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-12

### Added

- Each key has an environment variable name, suggested from the provider
  (about 30 provider spellings known, e.g. `HF_TOKEN` for Hugging Face) or
  set with `--var`. Keys saved by 1.0 get the suggestion automatically.
- Keys can belong to several projects: `--project inkling,detector`, and
  `list --project` filters by any of them.
- `keys edit` changes the provider, projects, variable or expiry, or renames
  a key, by updating the keyring item in place. The secret is never read.
- `keys --version`, with examples in `keys --help`.

### Changed

- The CLI is now a small package (`keyslib/`); `bin/keys` is a launcher.
- `keys list` shows the projects and the variable of each key, and
  `--json` adds `projects` (a list) and `var`.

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

[1.1.0]: https://github.com/keypaa/keys/releases/tag/v1.1.0
[1.0.0]: https://github.com/keypaa/keys/releases/tag/v1.0.0
