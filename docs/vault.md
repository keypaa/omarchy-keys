# The vault: design

`keys` can keep your keys in one encrypted file of its own, the **vault**,
instead of GNOME Keyring. This page says why, how it works, and what comes next.
To use it, see [the README](../README.md#a-vault-instead-of-gnome-keyring).

**Status:** shipped in v3.9.0 as a choice. GNOME Keyring stays the default. The
design has had no outside review yet.

| Document | For |
|---|---|
| This page | The design and the decisions |
| [vault-review.md](vault-review.md) | An outside reviewer: the exact format, the known limits, the questions |
| [vault-research.md](vault-research.md) | The comparison with GNOME Keyring and others, with sources (December 2026) |

## Why leave GNOME Keyring

- Its daemon can be crashed by an ordinary question from any program
  (gnome-keyring 51.1), and every keyring locks again when it is.
- Asking for the password in our own window relies on an interface it calls
  "internal, unsupported".
- It can't lock by itself after a while, and a locked keyring looks empty.

What we give up: its years of use. An error in our own format can lose or expose
every key, so the format stays small, uses no cryptography of ours, and is a
choice until others have checked it.

## The file

`~/.local/share/keys/vault`, readable by your user only:

| Part | Holds | Readable without the password |
|---|---|---|
| Header | The format's version, the password settings, and one *slot* per way to unlock | Yes; nothing private |
| Index | Names, providers, projects, variables, dates, masked hints | No, but its length is, to the next 64 bytes |
| Secrets | Each key's value, sealed on its own | No, but how many there are, and each one's length to the next 64 bytes |

- A random **data key** seals the index and the secrets. Each **slot** holds that
  data key, sealed by the password or by the recovery code.
- **Changing the password makes a new data key and a new recovery code**, and
  seals everything again. Otherwise an old copy of the file, with its old
  password, would open every later version too. That old copy itself stays
  readable with its old password: if it leaked, make new API keys.
- Values are sealed one by one, so `keys list` and the panel never decrypt one.
  Saving any change does open every value, to check that none is damaged. Each
  is tied to its key's name, so two can't be swapped.
- **libsodium** does the password hashing (Argon2id) and the sealing
  (XChaCha20-Poly1305). Two plain hashes come from Python's `hashlib`, and
  randomness from the kernel. Argon2id with 256 MiB takes about half a
  second on the development machine: slow enough to hinder guessing.

## While it's unlocked

There is no process of ours to crash. The data key is split in two halves, and
neither says anything alone:

- one is in the **Linux kernel's keyring** for your user. The kernel forgets it
  once no key was used for 4 hours (`keys lock --after` changes that), so locking
  needs nothing of ours to be running. Reading or saving a key starts the time
  again; listing them doesn't.
- the other is a file in the session's runtime folder, which is removed when your
  last session ends (never, for a user set to linger).

A terminal, the panel and the reminder timer can all read both, and so can **any
other program running as you**: the same limit as GNOME Keyring's.

## Never losing a key

- Every save writes a new file, flushes it to disk, reads it back, and only then
  replaces the old one. The previous file is kept as `vault.bak`, and never
  replaced by a damaged one. After a password change, `vault.bak` is a copy of the
  new vault, so the old password doesn't open it.
- If some values are damaged, the others stay readable, and nothing else can be
  saved until the damaged ones are restored, replaced or removed.
- The index holds a hash of the sealed values, so damage is told at the next
  command, without opening any of them.
- The index also counts the saves, and a note in `~/.local/state/keys` remembers
  the count of the vault last used. One with a lower count is refused until you
  say in `keys repair` which to use. The note isn't protected: it catches a
  backup, a sync or someone who only reached the vault, not someone who can
  change all your files.
- Restoring the backup keeps the damaged file. It still opens with the password
  of its time, and `keys password` says so.
- One writer at a time, with a file lock.
- Moving in copies, reads back and compares every key before removing any
  original. It moves from both GNOME keyrings.
- Going back (`keys encrypt --gnome`) works the same way: written, read back and
  compared in GNOME Keyring while the vault is still in use. The last step renames
  the vault to `vault.old-1`; it refuses if anything changed meanwhile.
- `keys backup` copies the file elsewhere. It's encrypted already, so the copy is
  the same bytes; damaged and older vaults are refused, and the copy is read back.
- An unknown format version is refused, never guessed at.

## Decided

- **It locks when your last session ends**, after 4 hours without use, and
  with your screen if you turn that on (`keys lock --with-screen on`).
- **There is a recovery code.** Without one, a forgotten password means making
  every key again. It's shown before the vault is made or its password changed,
  so an error can't lose it.
- **It isn't unlocked at login**, neither by the TPM nor by the disk's password.
- **It holds the keys in `keys` only.** Other apps' passwords stay in GNOME
  Keyring: [why](vault-research.md#decision).

## Before it becomes the default

1. Someone independent reviews the format and the code
   ([the brief](vault-review.md)). If that goes badly, or never happens, the way
   out is KeePass's format.
2. It has held real keys for some months.

GNOME Keyring stays supported even then, for whoever prefers it or has no
libsodium.
