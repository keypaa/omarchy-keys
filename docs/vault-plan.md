# Plan: a keyring of our own

Status: steps 1 to 4 are done: `keys encrypt --vault` makes one, and GNOME
Keyring stays the default. Next is an outside review:
[a brief for the reviewer](vault-review.md). For the keys in `keys` only; other
apps' passwords stay in GNOME Keyring.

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
| Index | names, providers, projects, expiry dates, masked hints | No, but its length to the next 64 bytes |
| Secrets | each key's value, sealed on its own | No, but how many, and each one's length to the next 64 bytes |

- A random **data key** seals the index and the secrets. Each **slot** holds
  that data key sealed by something else: the password, a recovery code, later
  the TPM.
- **Changing the password makes a new data key and a new recovery code**, and
  seals everything again. Otherwise an old copy of the file with its old
  password would open every later version too. That old copy itself stays
  readable with its old password: if it leaked, make new API keys.
- Values are sealed one by one so `keys list` and the panel still never decrypt
  one. Each is bound to its key's identity, so two can't be swapped.
- **libsodium** does all of it: Argon2id for the password, XChaCha20-Poly1305
  for the sealing. Argon2id with 256 MB takes 0.7 s on the development machine:
  slow enough to hinder guessing, and felt once per session.

## While it's unlocked

The data key sits in the **Linux kernel's keyring** for your user, not in a
process of ours: nothing to crash. The kernel never writes it to swap (what a
command holds for a moment could be). That's one half of
it; the other is a file in the session's runtime folder, which is removed
when your last session ends, so the kernel's half is useless after. Tried: a terminal and a systemd
user service can both read it, which the panel and the reminder timer need.

The kernel forgets its half once no key was used for 4 hours (`keys lock
--after`), so locking needs nothing of ours to be running. Reading or saving a
key starts the time again; listing them doesn't.

The limit is the same as today: once unlocked, any program running as you can
read the keys.

## Never losing a key

- Every save writes a new file, flushes it to disk, reads it back, and only
  then replaces the old one. The previous file is kept as `vault.bak`, and
  never replaced by a damaged one.
- If some values are damaged, the others stay readable, and nothing else can be
  saved until the damaged ones are restored, replaced or removed.
- Restoring the backup keeps the damaged file. It still opens with the password
  of its time, and `keys password` says so.
- One writer at a time, with a file lock.
- Moving in copies, reads back and compares every key before removing any
  original, as `keys encrypt` does. It moves from both GNOME keyrings.
- Going back (`keys encrypt --gnome`) works the same way: written, read back and
  compared in GNOME Keyring while the vault is still in use. The last step renames
  the vault to `vault.old-1`; it refuses if anything changed meanwhile.
- For backups, copy the file: it's encrypted already.
- An unknown format version is refused, never guessed at.

## What you'd see

The same password window, panel, commands and names. New: **Lock now** in the
panel, `keys lock`, `keys password` to change it, and a recovery code shown
before the vault is made or its password changed, so an error can't lose it.

## Steps

1. **The window** (shipped in v3.8.0): Omarchy's look, for GNOME Keyring now
   and for the vault later. It only knows two commands, `_unlock` and `_create`.
2. **The vault file**: `vault.py` alone, with tests that stop it at every step
   of a save, fill the disk, corrupt each byte, and run two writers at once.
3. **The store**: `VaultStore`, with the methods `KeyringStore` has, and
   tests of its own that run the commands on it.
4. **Opt-in release**: `keys encrypt --vault`. GNOME Keyring stays the default.
   Shipped in v3.9.0, marked as not reviewed outside yet. The review was meant
   to come first; it now has to come before step 5.
5. **Default**, once it has held real keys for a while. GNOME Keyring stays
   supported where libsodium is missing.
6. **Other apps**, separately: they'd need a full Secret Service. Chromium
   keeps the key to its saved logins there, so a mistake costs people those.

## Decided

- **It locks when your last session ends**, or after 4 hours without use, with an option to lock with the screen.
- **There is a recovery code.** Without one, a forgotten password means making
  every key again.
