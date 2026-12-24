# Research: the vault, GNOME Keyring, and what a password store must respect

23 December 2026. Sources: GNOME Keyring's code (`main`, December 2026, after
51.1), oo7's code and docs, the Secret Service standard, and security guidance
from OWASP, NIST, BSI, ANSSI and published reviews. "Checked" means the source
was read. Nothing here was an attack test, and it isn't an outside review.

This is the research behind v3.9.0, kept for its comparison and sources. The
design as it is now, and what's left to do, are in [vault.md](vault.md).

## Decision

1. **The vault stays inside `keys`**, as a part with a clear edge: `vault.py`,
   `sodium.py` and `session.py` know nothing about commands, panels or providers.
2. **It doesn't become a replacement for GNOME Keyring for other apps.** That
   replacement exists: oo7. GNOME 51 uses it, Fedora 45 accepted it, Arch
   packages it, and [a pull request](https://github.com/omacom/omarchy/pull/17502)
   proposes it for Omarchy (open, not reviewed).
3. **No passwords in it, and not the default, until [the list in
   vault.md](vault.md#before-it-becomes-the-default) is done.**

Make it separate software only if a second program needs it. Serving other apps
through the Secret Service would bring an always-on service, prompts, a Flatpak
portal, and the risk of losing their data: Chromium keeps the key to its saved
logins there.

## Compared with GNOME Keyring

| | GNOME Keyring | Our vault | Better |
|---|---|---|---|
| Guessing the password from a stolen file | SHA-256, 1,000 to 4,095 rounds [1] | Argon2id, 3 passes, 256 MB | **Vault**: about 340 times slower per guess on one core here |
| Noticing a changed file | MD5 inside the encrypted part; the readable part isn't covered [1] | Names, details and values authenticated; the header checked when saving | **Vault** |
| Readable without the password | Keyring name, dates, attribute names, plain MD5 of their values [1][2] | How many keys, their rough length and that of their details | **Vault** |
| A blank password | Everything stored as plain text; Omarchy's default | Refused | **Vault** |
| Safe saves | New file, flushed, then renamed; no copy kept | The same, plus read back, and a copy kept | **Vault** |
| Crashes | Open reports of the service aborting ([195], [203]) | No service to crash | **Vault** |
| Forgotten password | Keys lost | Recovery code | **Vault** |
| Locking after a while | No | After 4 hours without use, or a time you pick | **Vault** |
| Secrets in memory | Locked in memory, left out of crash dumps, wiped; but there all session | Left out of crash dumps, and only while a command runs; not wiped | Each in part |
| Unlocks at login | Yes, and follows password changes | No | **GNOME** |
| Works with other apps | Yes | No | **GNOME** |
| Years of use, many eyes | Yes | No: one author, AI review only | **GNOME** |
| Another program running as you | Can read everything once unlocked [3] | The same | Same |

The last row matters most, so never claim otherwise. GNOME's maintainers closed
that report ([CVE-2018-19358][5]) as intended: such a program could also watch
the password being typed. oo7 doesn't separate ordinary apps either.
Splitting the unlocked key in two protects against leftovers after logout, not
against this.

## What must be respected

| Requirement | Source | Now |
|---|---|---|
| Slow, memory-hard password hashing | OWASP, RFC 9106 | Yes |
| Encrypt details, not only values | BSI 2025; LastPass 2022 left web addresses readable | Yes |
| Notice any change to the file | Gasti & Rasmussen | Yes for names, details and values; a changed header at the next save, and after v3.10.0 at the next command; not an older copy of the whole file (below) |
| New encryption when the password changes | BSI, NIST 800-132 | Yes |
| Recovery code of 64 random bits or more | NIST 800-63B-4 | Yes, 130 |
| Nothing left in memory when locked | ISE 2019 | Mostly: no service stays, but the password window isn't tested |
| A strong password: 15 characters or more, known ones refused, strength shown | NIST 800-63B-4, ANSSI, BSI | Yes, but it knows the obvious kinds, not every leaked password |
| Locks by itself after a while | BSI | Yes, 4 hours without use |
| No crash dumps with secrets in them | KeePass CVE-2023-32784 | Yes for `keys`; after v3.10.0 for its password window too |
| Reviewed by someone independent | Our own plan | **No** |
| Warn when an older copy of the file is put back | KeePassXC review | After v3.10.0, unless the note it relies on was changed too ([how](vault-review.md#known-limits)) |

## What it led to

**In v3.9.0:** password strength shown while typing (`strength.py`), no crash dumps
for `keys` commands (`memory.py`; it can't cover the program `keys run` starts,
which holds its key in its environment), and locking after 4 hours without use. A
sealed slot of another length is refused. Refusing weaker password settings was
dropped: they're part of what is sealed, so changing them already fails.

**Still to do:** see [vault.md](vault.md#before-it-becomes-the-default). For the
review, KeePassXC's took one reviewer 32 hours. Ways there: a volunteer
cryptographer, or an NLnet grant (5,000 to 50,000 euros; next deadline 3 January
2027).

**For Omarchy's possible move to oo7:** test `keys` with it. oo7 offers the same
unlock calls our window uses (`server/src/gnome/internal.rs`), but keeps its files
in `keyrings/v1/`, where `atrest.py` doesn't look, and messages name
gnome-keyring.

## Why not build on something else

- **oo7's file**: shared and maintained, but PBKDF2 (at least 100,000 rounds)
  resists guessing less than Argon2id. We found no audit. It's the right choice
  for other apps, and `keys` should work with it.
- **KeePass's file (KDBX4)**: the serious alternative. Argon2, well studied,
  opens in KeePassXC. It needs more dependencies, and we don't know of a clean
  fit for a recovery code. **If the outside review goes badly or never
  happens, switch to this.**
- **KeePassXC itself**: better than `keys` for website passwords today. Its app
  has to be running.

## Not established

- Whether oo7, GNOME Keyring or KDE's service was ever audited.
- What Omarchy's maintainers will decide about oo7.
- How `keys` behaves with oo7: read in code, not tried.
- The 340 times is one CPU core here. Graphics cards should widen it, as they
  suffer more from Argon2id's memory use; we didn't measure that.

## Sources

[1]: https://gitlab.gnome.org/GNOME/gnome-keyring/-/blob/main/pkcs11/secret-store/gkm-secret-binary.c
[2]: https://gitlab.gnome.org/GNOME/gnome-keyring/-/blob/main/pkcs11/secret-store/gkm-secret-fields.c
[3]: https://gitlab.gnome.org/GNOME/gnome-keyring/-/blob/main/daemon/dbus/gkd-secret-objects.c
[5]: https://gitlab.gnome.org/GNOME/gnome-keyring/-/issues/5
[195]: https://gitlab.gnome.org/GNOME/gnome-keyring/-/issues/195
[203]: https://gitlab.gnome.org/GNOME/gnome-keyring/-/issues/203

- GNOME Keyring: [file][1], [readable fields][2], [access][3], [CVE-2018-19358][5]
- [GNOME 51 release notes](https://release.gnome.org/51/), [Fedora's oo7
  change](https://fedoraproject.org/wiki/Changes/oo7_Secrets_Service_Provider),
  [oo7's
  format](https://github.com/linux-credentials/oo7/blob/main/client/src/file/mod.rs)
- [Secret Service
  standard](https://gitlab.freedesktop.org/xdg/xdg-specs/-/tree/master/secret-service),
  [Chromium and the
  keyring](https://chromium.googlesource.com/chromium/src/+/HEAD/docs/linux/password_storage.md)
- [OWASP on
  passwords](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html),
  [RFC 9106](https://www.rfc-editor.org/rfc/rfc9106.txt), [NIST
  800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b.html), [NIST
  800-132](https://nvlpubs.nist.gov/nistpubs/Legacy/SP/nistspecialpublication800-132.pdf)
- [BSI's 2025 password manager
  study](https://wohnungswirtschaft-heute.de/wp-content/uploads/2026/02/passwortmanager.pdf)
  (a copy), [ANSSI
  PG-078](https://messervices.cyber.gouv.fr/documents-guides/anssi-guide-authentification_multifacteur_et_mots_de_passe.pdf)
- [Gasti & Rasmussen on vault
  formats](https://www.cs.ox.ac.uk/files/6487/pwvault.pdf), [ISE
  2019](https://ise.io/casestudies/password-manager-hacking/), [KeePassXC
  review](https://keepassxc.org/assets/pdf/KeePassXC-Review-V1-Molotnikov.pdf),
  [CVE-2023-32784](https://nvd.nist.gov/vuln/detail/CVE-2023-32784)
- [KDBX format](https://keepass.info/help/kb/kdbx.html), [NLnet Commons
  Fund](https://nlnet.nl/commonsfund/)
