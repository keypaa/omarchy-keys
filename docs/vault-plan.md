# Plan: a keyring of our own

Status: a plan, nothing built. For the keys in `keys` only; other apps'
passwords stay in GNOME Keyring.

## Why leave GNOME Keyring

- Its daemon can be crashed by an ordinary question from any program
  (gnome-keyring 51.1), and every keyring locks again when it is.
- Asking for the password in our own window relies on an interface it calls
  "internal, unsupported".
- It can't lock by itself after a while, and a locked keyring looks empty.

What we'd give up: its years of use. An error in our own format can lose or
expose every key, so the format stays small, uses no cryptography of ours, and
ships as a choice before it becomes the default.

## The file

`~/.local/share/keys/vault`, mode 0600, one file:

| Part | Holds | Readable without the password |
|---|---|---|
| Header | format version, Argon2id settings and salt, one slot per way to unlock | Yes, nothing private |
| Index | names, providers, projects, expiry dates, masked hints | No |
| Secrets | each key's value, sealed on its own | No |

- A random **data key** seals the index and the secrets. Each **slot** holds
  that data key sealed by something else: the password, a recovery code, later
  the TPM. Changing the password rewrites one slot, not the keys.
- Values are sealed one by one so `keys list` and the panel still never decrypt
  one. Each is bound to its key's identity, so two can't be swapped.
- **libsodium** does all of it: Argon2id for the password, XChaCha20-Poly1305
  for the sealing. Argon2id with 256 MB takes 0.7 s on the development machine:
  slow enough to hinder guessing, and felt once per session.

## While it's unlocked

The data key sits in the **Linux kernel's keyring** for your user, not in a
process of ours: nothing to crash, never written to swap, gone when your
session ends, and able to expire by itself. Tried: a terminal and a systemd
user service can both read it, which the panel and the reminder timer need.

The limit is the same as today: once unlocked, any program running as you can
read the keys.

## Never losing a key

- Every save writes a new file, flushes it to disk, reads it back, and only
  then replaces the old one. The previous file is kept as `vault.bak`.
- One writer at a time, with a file lock.
- Moving in copies, reads back and compares every key before removing any
  original, as `keys encrypt` does. It moves from both GNOME keyrings.
- `keys export` writes an encrypted copy for backups.
- An unknown format version is refused, never guessed at.

## What you'd see

The same password window, panel, commands and names. New: **Lock now** in the
panel, `keys lock`, `keys password` to change it, and a recovery code shown
once when the vault is made.

## Steps

1. **The window** (built, on a branch): Omarchy's look, for GNOME Keyring now
   and for the vault later. It only knows two commands, `_unlock` and `_create`.
2. **The vault file**: `vault.py` alone, with tests that stop it at every step
   of a save, fill the disk, corrupt each byte, and run two writers at once.
3. **The store**: `VaultStore`, with the methods `KeyringStore` has, and the
   existing tests run against both.
4. **Opt-in release**: `keys encrypt --vault`. GNOME Keyring stays the default.
   Someone other than its author reviews the format first.
5. **Default**, once it has held real keys for a while. GNOME Keyring stays
   supported where libsodium is missing.
6. **Other apps**, separately: they'd need a full Secret Service. Chromium
   keeps the key to its saved logins there, so a mistake costs people those.

## To decide

- **When it locks.** Suggested: when the session ends, with an option to lock
  with the screen or after some hours.
- **The recovery code.** Suggested: yes. Without one, a forgotten password means
  making every key again.
