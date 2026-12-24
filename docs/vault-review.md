# Vault review: a brief for the reviewer

Thank you for looking at this. `keys` is an API key manager for the Omarchy
Linux desktop. By default it stores keys in GNOME Keyring. Since v3.9.0 it can
use an encrypted file of its own instead, the **vault**. Its design hasn't been
reviewed by anyone outside the project: the tests and earlier reviews were done
by its author and AI tools. Until someone independent has read it, it stays
optional and marked as new.

**The question:** is this format, and the way its key is held while unlocked,
sound enough to become the default for API keys, and later perhaps passwords?
"No, use KDBX or age instead" is a useful answer.

## What to read

Please review [v3.10.0](https://github.com/keypaa/omarchy-keys/tree/v3.10.0),
so that we talk about the same code.

| File | Lines | What | Priority |
|---|---|---|---|
| [`keyslib/vault.py`](../keyslib/vault.py) | 701 | The format, saving, changing the password, restoring | First |
| [`keyslib/sodium.py`](../keyslib/sodium.py) | 82 | The three libsodium calls, through ctypes | First |
| [`keyslib/session.py`](../keyslib/session.py) | 195 | The data key while unlocked | First |
| [`keyslib/vaultstore.py`](../keyslib/vaultstore.py) | 137 | When it locks, and when it asks for the password | Then |
| [`keyslib/newpassword.py`](../keyslib/newpassword.py), [`strength.py`](../keyslib/strength.py) | 209 | A new password's path, and which are refused | Then |
| [`keyslib/cmd_vault.py`](../keyslib/cmd_vault.py) | 597 | Moving keys in and out, repair | If time allows |

Out of scope: GNOME Keyring, the provider checks, the panel's looks. Why the
vault exists, and its design in plain words, are in [vault.md](vault.md); how it
compares, with sources, in [vault-research.md](vault-research.md).

## Who it should stop

| Attacker | Goal |
|---|---|
| Has a copy of the file (backup, stolen disk, synced folder) | Learns how many keys there are and roughly how long each part is, but no value, name or detail. Only guessing the password helps, at Argon2id's price |
| Has several copies over time | Also learns which values were added, changed or removed between them |
| Can change the file, without the password | Can destroy it or put back an older one, but not forge, swap or edit a key |
| Has an old copy **and** its old password | Reads that copy, but nothing saved after the password changed ([one exception](#known-limits)) |
| Reads what's left after the user's last session ends | The unlocked key is gone ([unless the user lingers](#known-limits)) |

**Not stopped, by design:** a program already running as the user while the
vault is unlocked, root, or a hardware attack. GNOME Keyring has the same limit.

## The format, version 1

One JSON file, `~/.local/share/keys/vault`, mode 0600. Binary fields are in
standard base64. This section should be enough to write a decryptor: we wrote a
separate one from it, and it opens the example below.

```
{
  "keys-vault": 1,
  "id":      base64(BLAKE2b(data key, 16 bytes, personal = "keys-vault id")),
  "slots": {
    "password": {"ops", "mem", "salt", "nonce", "sealed"},
    "recovery": {"ops", "mem", "salt", "nonce", "sealed"}
  },
  "check":   base64(SHA-256(JSON of [1, id, slots])),
  "index":   {"nonce", "sealed"},
  "secrets": {"<16 hex digits>": {"nonce", "sealed"}, ...}
}
```

**Keys**

- The *data key* is 32 random bytes. It seals the index and every secret.
- Each *slot* seals the data key under Argon2id (version 1.3, one lane, 32
  bytes out) of what was typed, with its own random 16-byte salt. New vaults use
  3 passes and 256 MiB, about half a second on the development machine.
- The password is normalized to NFC, then encoded in UTF-8. New ones need 15
  characters, and obvious ones are refused.
- The recovery code is 26 random characters of Crockford's base32 (130 bits),
  hashed without its dashes, in capitals.

The hashes for `id` and `check` come from Python's `hashlib`, random bytes from the
kernel (`os.urandom`), and the rest from libsodium.

**Sealing** is XChaCha20-Poly1305 (IETF) with a random 24-byte nonce. The
plaintext gets a `0x80` byte, then zeros up to a multiple of 64. The associated
data says what the part is, as lines joined by `\n`, with nothing after the last:

| Part | Lines |
|---|---|
| Slot | `keys-vault 1`, id, `slot`, `password` or `recovery`, `argon2id13`, ops, mem |
| Index | `keys-vault 1`, id, `index` |
| Secret | `keys-vault 1`, id, `secret`, the secret's 16 hex digits |

Here, `id` is its base64 text, and ops and mem are decimal numbers, mem in bytes.

**The index**, once opened, is JSON:

```
{"slots": <check>, "keys": [{"id": <16 hex digits>, "nonce": <that secret's nonce>, "attrs": {...}}]}
```

- `attrs` holds the name, provider, projects, variable, dates and masked hint.
- The nonce ties each name to one exact sealed value, so a value can't be
  swapped for another key's, or for an older one of its own.
- `check` has no secret in it: anyone can recompute it. In the header, it only
  tells damage from a wrong password. The copy in the sealed index is what shows
  that the slots were changed.
- The JSON hashed for `check` has sorted keys, `", "` and `": "` as separators,
  and only ASCII (Python's `json.dumps(..., sort_keys=True)`).

**After v3.10.0**, the index has two more fields, which older versions of `keys`
ignore and drop when they save: `saves`, one more at each save, password changes
included; and `values`, a SHA-256 of the sealed values it names (sorted by id,
each as `id nonce length\n`, then the sealed bytes), or `""` while one of them is
damaged.

**Example.** [`tests/vault-v1.json`](../tests/vault-v1.json) holds one fake key.
Its Argon2id settings are deliberately light (1 pass, 8 KiB).

| | |
|---|---|
| Password | `a fake password` |
| Recovery code | `00000-11111-22222-33333-44444-5` |
| Argon2id of the password | `e177bcb37068a350a0a7126ee8193fa38064f0cb2c0c431bdd8fdec06598f88a` |
| Argon2id of the code | `d5edb2fb1afc330de7fb7cd00c75e1d62a4ee643343e831ce8339c34048b4608` |
| Data key | `dea3defc407bae885e63231e151e2f81c1a1a1a04855102c05fdf0a1c02bef0a` |
| The key's value | `sk-or-v1-0123456789abcdefa3f2` |

## What happens to it

- **Unlocking** opens one slot, then compares the data key's hash with `id`.
- **Saving a key** seals it under a new nonce and a new random id, and seals the
  index again. The data key and the slots stay the same. Every other value is
  opened first, to check that none is damaged.
- **Changing the password** makes a new data key, a new recovery code and new
  slots, and seals everything again. The old password opens neither the new file
  nor its backup.
- **Writing** takes a lock, writes a new file, flushes it, reads it back and
  opens it, then renames it into place. The version before stays
  as `vault.bak`, except after a password change, when that is a copy of the new
  vault, and while values are damaged, when it's left alone.
- **Other copies:** `vault.damaged-N` (kept by a repair) and `vault.old-N` (set
  aside) still open with the password of their time.

## While it's unlocked

The data key is split in two: a random half, and that half XORed with the key.

- One is in the kernel's keyring for the user (a `user` key in
  `KEY_SPEC_USER_KEYRING`), with every permission for the possessor and the user,
  and none for others. The kernel drops it after 4 hours without use, by default.
- The other is a 0600 file in `$XDG_RUNTIME_DIR`, which systemd removes when the
  user's last session ends.

Losing either half locks the vault. The split is there for that, **not** to stop
a program running as the user, which can read both.

`keys` turns off crash dumps for itself. It doesn't wipe memory: Python can't do
it reliably. Most commands live briefly, but
`keys run --mask` holds the keys it hides for as long as the command runs, and
`keys copy` holds one until the clipboard clears. In v3.10.0 the password is typed in a
window inside Omarchy's long-running desktop shell; since then, in a program that
ends with it ([limit 7](#known-limits)).

## Known limits

We tried those marked † on throwaway vaults. Telling us that one of these
matters more than we think is as useful as finding a new one.

1. **An older copy of the whole file can be put back †.** With the same data
   key, it opens and nothing warns: a replaced key returns to its old value.
   After v3.10.0, `keys` refuses a vault with fewer `saves` than the last one it
   used, which it notes in `~/.local/state/keys/vault-seen.json`. Whoever can also
   write there, or delete that note, still isn't noticed.
2. **That can also undo a password change †.** Whoever has the old password and
   can write the file puts the old vault back. The current password then fails.
   If the user tries the old one, it opens, and **keys saved from then on can be
   read by the attacker**. This is the exception in the table above.
   The same note now stops this, with the same limit; a wrong password also
   warns when the vault isn't the one last used.
3. **The index's length shows †.** With the number of secrets, it hints at how
   much detail is kept (names, projects), to the next 64 bytes.
4. **Some details exist outside the vault.** `keys check` and the expiry reminders
   keep key names, dates and what the provider answered (the account's name, the
   credit left) in clear text in `~/.local/state/keys`. After v3.10.0, `keys log`
   also writes down there which key was used, when, by what and in which folder.
5. **Locking doesn't change the data key.** Whoever took it once can read every
   version of the vault until the password is changed.
6. **Changed slots are noticed late †**, up to v3.10.0. They stop the next save, and `keys
   doctor` and `keys repair` report them, but listing and reading keys go on.
   Since then, any command says so, for slots and values.
   Unknown extra fields and entries that don't open are ignored, and nothing
   reports them.
7. **The password was left in the shell's memory †**, up to v3.10.0: its window was
   part of Omarchy's shell, which runs all day, and Qt gives no way to wipe what
   was typed. Since then the window is a program of its own that ends with the
   answer, without crash dumps. We searched the shell's memory again and found
   nothing; `tests/test_password_window.py` does so whenever it runs
   (on Omarchy, not in CI). While the window is open, its own memory holds the password.
8. **Other traces in memory and on disk.** Python's copies of secrets aren't wiped and
   could be swapped. We expect hibernation to write both halves of the unlocked
   key to disk; we haven't tested it.
9. **The password rules know obvious patterns**, not lists of leaked passwords.
10. **A user set to linger never has a last session**, so their runtime folder
   stays. Only the time without use, the screen lock if it's on, or `keys lock`
   locks the vault then.

## Questions for you

**The format**

1. XChaCha20-Poly1305 doesn't commit to its key. After opening a slot we compare
   a 128-bit hash of the data key with `id`. Is that enough here, where an
   attacker may write the file but gets no answers from a remote service?
2. Is it a problem to publish a hash of the data key as `id`, to use it in the
   associated data, and to use one key for both the index and the secrets?
3. Does the associated data, with the nonces in the index, rule out every
   exchange of parts? Can you build a file that opens but that `keys` never wrote?
4. Are Argon2id's settings right for a file that can be attacked offline? The
   reader accepts from 1 pass and 8 KiB up to 8 passes and 1 GiB. We think a
   low minimum is harmless, as the settings are part of what is sealed. Is it?
5. Is there an affordable way to notice limits 1 and 2, such as remembering the
   last `id` or a counter outside the file? Would it be worth its false alarms?

**The unlocked key**

6. Does splitting the key achieve what we claim, and is the user keyring the
   right one? Could a sandboxed app with the same user id reach both halves?
7. Could the halves outlive a logout, a lock or the 4 hours in some other way?

**The code**

8. Are the ctypes declarations and buffer sizes in `sodium.py` right on every
   64-bit Linux, and are its errors all handled?
9. Can a hostile file make `_parse`, `_open_slot` or `restore` do harm before
   anything is authenticated?
10. Can a stop at any point of `_write`, `set_password` or `restore` lose keys,
    or leave the old password opening more than it should?

**The choice**

11. What does this offer over KDBX 4 or age that justifies a format of our own?

## Trying it

You need Linux, Python 3.11 or later, and libsodium. The tests use fake keys in
throwaway folders:

```bash
git clone --branch v3.10.0 https://github.com/keypaa/omarchy-keys.git
cd omarchy-keys
python3 -m unittest discover -s tests -p test_vault.py -v
```

They flip a bit in every byte of a vault, exchange its parts, stop a save at
each step, fill the disk, and run several writers at once. Please don't try the
`keys` command itself with your own keys for this: the tests don't need it.

## Telling us

For anything already listed here, or that puts nobody's keys at risk, open an
[issue](https://github.com/keypaa/omarchy-keys/issues).

**If you find a way to read or forge keys, please don't post the details.** Open
an issue that only asks for a private channel, and we'll arrange one.

For each finding, the most useful things are what an attacker needs, what they
gain, and how to reproduce it. Please also say what you did *not* look at: we'll
publish the scope with the result, and credit you if you'd like.
