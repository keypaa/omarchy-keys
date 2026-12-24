# Roadmap

What `keys` promises, and what comes next. What each release changed, in detail,
is in [CHANGELOG.md](CHANGELOG.md).

## Principles

These hold in every version:

1. **Secrets stay in the store**: GNOME Keyring, or keys' own encrypted vault. A
   secret leaves it only when you ask, for one of these: the clipboard (`copy`), a
   command's environment (`run`), a `.env` file, written `0600` (`env`), its own
   provider's fixed endpoint (`check`), or the other store (`encrypt`).
2. **An unencrypted store is never passed off as a safe one.** Omarchy's default
   keyring has no password, so it's readable text on disk. `keys` says so, and
   `keys encrypt` fixes it.
3. **Never in full on screen.** `keys` itself never prints a key (a command it
   runs can, without `--mask`). The vault's recovery code is shown to you once, at a
   terminal. Listings show a masked hint (`sk-…a3f2`), and dry
   runs name variables and keys, not values.
4. **Never on a command line.** Every program can read those (`ps`), so secrets
   travel over pipes or through a command's environment instead.
5. **Safe by default, explicit to override.** Anything that could leak (a `.env`
   git would commit) or lose a key (a value you haven't saved) stops and explains,
   and a flag says you mean it.

## Next: the vault, reviewed

Someone other than its author reads the format before it's the default for
anyone. Until then it stays a choice, marked as new.
[What's left to do](docs/vault.md#before-it-becomes-the-default), and
[the brief for the reviewer](docs/vault-review.md).

## Next: a password window that forgets

The password is typed in a window of Omarchy's shell, which runs all day, and
parts of it stay in that program's memory after the window closes. A window in a
program of its own, which ends with it, would leave nothing.

## Later

- Notice that an older copy of the vault was put back, and export to KeePass's
  format.
- `keys rotate NAME`: replace a key at its provider, then everywhere it's used.

- Switch to a `forget(text)` IPC method on Omarchy's clipboard manager once
  it exists, so keys stops depending on setFilter / removeDisplayIndex.
  Proposed upstream on 2026-12-12:
  https://github.com/omacom/omarchy/discussions/22979 (related:
  omacom/omarchy#22778, #22788, #22567, discussion #17993).

- More providers in `keys check` as they publish a read-only key endpoint
  that refuses a bad key: Exa (admin keys only today), NVIDIA (its model list
  answers anyone), Voyage, WandB.

## Shipped

| Version | What |
|---|---|
| v3.10.0 | `keys run --mask`; a faster start |
| v3.9.0 | The vault: one encrypted file, without GNOME Keyring; a second review of the whole app |
| v3.8.0 | The password asked for in Omarchy's own style |
| v3.7.0 | `keys encrypt`: an encrypted keyring of their own |
| v3.6.0 | `keys scan`: keys left in plain text |
| v3.5.0 | `keys import`: keys out of a `.env` |
| v3.4.0 | Install and update through `omarchy plugin` |
| v3.3.0 | Five more providers in `keys check` |
| v3.2.0 | The bar icon shows when a key is refused or expired |
| v3.1.0 | The panel redesigned, in Omarchy's languages; replacing a key keeps its details |
| v3.0.0 | `keys check`, and expiry reminders |
| v2.9.0 | A warning when a script would put a key in a command line |
| v2.8.0 | `keys run --key`: one key, for one command |
| v2.7.0 | A security review of the whole app |
| v2.6.0 | `keys doctor`, and a test that no command leaks a key |
| v2.5.0 | The panel in Omarchy's style, with a + to add a key |
| v2.4.0 | The skill for coding agents |
| v2.3.0 | `keys add` recognises the provider; `keys vars` and `keys projects` |
| v2.2.0 | Tab completion, `install.sh`, tests on every push |
| v2.1.0 | Project files: `.keys` and `keys init` |
| v2.0.0 | `keys run` and `keys env` |
| v1.1.0 | A variable name and several projects per key; `keys edit` |
| v1.0.0 | Copy: the CLI and the bar panel, with a clipboard that clears itself |
