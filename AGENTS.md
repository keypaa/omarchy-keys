# Working on keys

For agents (and people) changing this repo (CLAUDE.md imports this file). To
*use* keys from another project, read [skill/keys/SKILL.md](skill/keys/SKILL.md)
instead. What `keys` does for users is in [README.md](README.md).

## Layout

| Path | What |
|---|---|
| `bin/keys` | Launcher: the system's Python, isolated (`-I`); resolves the checkout, imports `keyslib.cli` |
| `keyslib/args.py` | The commands' arguments and help |
| `keyslib/cli.py` | Dispatch, hidden helpers (`_sniff`, `_hold`, `_complete`, `_installed`, `_atrest`, `_window`, `_unlock`, `_create`, `_new`, `_screen`, `_allow`) |
| `keyslib/cmd_keys.py` | `add`, `list`, `copy`, `edit`, `rm`, and the panel's sniff |
| `keyslib/cmd_projects.py` | `run`, `env`, `init`, `vars`, `projects` |
| `keyslib/cmd_health.py` | `check`, `remind` |
| `keyslib/cmd_rotate.py` | `rotate`, each provider's page, and its reminders |
| `keyslib/cmd_import.py` | `import` |
| `keyslib/cmd_scan.py`, `scan.py` | `scan`: the report, and the walk and matching |
| `keyslib/cmd_guard.py` | `hook` (the git pre-commit hook), `log` |
| `keyslib/allow.py`, `log.py` | Keys that ask first; what used your keys |
| `keyslib/cmd_encrypt.py` | `encrypt`, `unlock` |
| `keyslib/cmd_tools.py` | `skill`, `doctor` |
| `keyslib/model.py` | Pure logic: validation, masking, providers and their variables, `VERSION` |
| `keyslib/files.py` | Where things are; reading and writing the settings and other small JSON files |
| `keyslib/store.py` | GNOME Keyring through libsecret |
| `keyslib/atrest.py` | Is the keyring encrypted on disk? From the keyring files' headers, never their values |
| `keyslib/cmd_vault.py` | `encrypt --vault` and `--gnome`, `lock`, `password`, `repair` |
| `keyslib/cmd_backup.py` | `backup`, and its reminder |
| `keyslib/stores.py` | Which store is used: the vault once there is one, else GNOME Keyring |
| `keyslib/vault.py`, `sodium.py` | Our own encrypted file and the libsodium calls it needs ([design](docs/vault.md)) |
| `keyslib/vaultstore.py`, `session.py` | The vault with `KeyringStore`'s methods; its key while unlocked, in the kernel |
| `keyslib/newpassword.py` | A new password from the window (over a socket) or the terminal |
| `keyslib/check.py` | Provider endpoints; the only network code |
| `keyslib/strength.py` | Which new passwords are refused; `Model.js` has the same rules, held together by `tests/passwords.json` |
| `keyslib/memory.py` | Keeps `keys` out of crash dumps (`tests/test_passwords.py` covers both) |
| `keyslib/nudge.py` | Locked keyring: the notification asking the user, the file that tells the panel it opened |
| `keyslib/window.py` | Opens the password window from the CLI and waits for it; becomes it, for the panel |
| `keyslib/remind.py` | Expiry reminders and their systemd user timer |
| `keyslib/clipboard.py`, `sysclip.py`, `omarchy.py` | Clipboard holder, clipboard reads, Omarchy history cleanup over the shell's IPC socket |
| `keyslib/mask.py` | `run --mask`: the relay between a command and its output, its terminal and its signals |
| `keyslib/inject.py`, `dotenv.py`, `projectfile.py`, `gitguard.py` | `run` environment, `.env` reading and merging, `.keys` parsing, git checks |
| `keyslib/detect.py` | Provider from a key's prefix, suggested names |
| `keyslib/skill.py`, `doctor.py` | Skill install, `keys doctor` |
| `PasswordAsker.qml` | The panel's side of asking for the password: starts the window, holds the keyboard until it's there |
| `PasswordShell.qml`, `PasswordWindow.qml` | The window, in Omarchy's style, as a program of its own (`keys _window`) that ends with the password |
| `Panel.qml`, `Model.js`, `i18n/`, `manifest.json` | The Omarchy bar plugin; `Model.js` is its testable logic |
| `skill/keys/SKILL.md` | The agent skill shipped to users |
| `completions/keys.bash`, `install.sh` | Bash completion, setup and teardown |
| `keyslib/ui.py` | Messages, questions, plurals |
| `tests/test_mask.py` | Real commands, on pipes and on terminals, whose keys must not come through |
| `tests/test_hostile_git.py`, `test_loss.py`, `test_misplaced.py` | A cloned repo that runs code, lost keys, keys pasted in the wrong place |
| `tests/test_startup.py` | What a common command may load, and that a repo's code never runs in `keys` |
| `docs/` | The vault: its design, a brief for a reviewer, the research; the README's screenshot |
| `tests/test_rotate.py` | Replacing a key: nothing changes until the new one works |
| `tests/expiries.json` | What an expiry can be typed as: holds `model.py` and `Model.js` together |
| `tests/` | `python3 -m unittest discover -s tests`, `node tests/test_model.js` |

## Test

```bash
python3 -m unittest discover -s tests
node tests/test_model.js
omarchy plugin validate "$PWD"     # on Omarchy, after touching the plugin
```

Run from the repo root (`discover -s tests`; a single module needs the same
form: `-p 'test_health.py'`). `tests/helpers.py` gives an in-memory keyring
(`FakeStore`) and points `XDG_STATE_HOME` and `XDG_CONFIG_HOME` at a throwaway
folder; network tests use the fake connection in `tests/test_health.py`.
`tests/test_keyring_integration.py` runs the CLI against a real
`gnome-keyring-daemon`, passwordless, password-protected and locked, on a D-Bus
and home of its own; it's skipped where the daemon is missing, and
`KEYS_INTEGRATION=1` (its CI job) makes that a failure. Run it after touching
`store.py` or `atrest.py`: the fakes don't know the daemon's quirks.
`tests/test_password_window.py` types into the real window on an invisible
desktop (headless sway); run it after touching either QML file.
`tests/test_vault.py` and `test_vault_commands.py` need libsodium;
`tests/vault-v1.json` is a vault every later version must open. Never let a test
reach the real keyring, the network, the clipboard, systemd or `~/.config`.

The plugin is loaded through a symlink and isn't hot-reloaded by saving:
after editing QML or `Model.js`, run `omarchy restart shell`.

## Rules a change must keep

1. **No secret on screen, in argv, in logs or in files** other than the vault,
   encrypted, and a `.env` the user asked for. Secrets move in memory, over
   pipes, or through `exec`'s environment. `tests/test_leaks.py` runs the
   commands with a canary key and fails on any 8-character piece of it (the
   vault's: `test_vault_commands.py`): **add every new command and code path to
   it.**
2. **Only `check.py` talks to the network**, only on `keys check`, `keys rotate` (or the
   panel's Ctrl+T), and only to the constant endpoint of the key's own
   provider, asking a constant question that changes nothing and costs nothing, after `refusal()` passed: verified TLS, no proxy, no redirect,
   bounded reads, nothing from the response printed but numbers, dates and a
   validated account name. A new provider needs a documented, read-only
   endpoint (NVIDIA's and TokenRouter's aren't documented, and README says so) and its prefix, tests in
   `test_health.py`, and a try with a made-up key: some answer 200 or 400 to one.
3. **The panel never holds a secret.** Not even the password: it's typed in
   `PasswordWindow.qml`, in a program of its own, which gives it to `keys` over
   stdin and ends. The panel only runs `keys` commands that
   return names and masked hints. Every `Text` is `Text.PlainText`; anything
   parsed from command output is validated in `Model.js` (with a node test).
   The vault's recovery code is the one thing `keys` shows: only to a person at
   a terminal, on its alternate screen, wiped after (`cmd_vault.show_code`).
4. **Anything from a repo is untrusted**: `.keys` files, folder names,
   symlinks. See `projectfile.py` and the reserved variables in `model.py`.
5. **The plugin and links always point into a git checkout of the GitHub
   repo**, never to a copied plugin folder: either `omarchy plugin add`'s
   clone (the plugin folder itself; `omarchy plugin update` pulls it) or a
   clone of yours that `install.sh` links the plugin folder to.
   Never say the keyring is encrypted without checking: Omarchy's default one
   isn't (`atrest.py`).
   And never move or delete a key without reading its copy back first
   (`cmd_encrypt.py`), nor open a password window the user didn't ask for.
6. **No real key data in the repo**: the README screenshot uses demo keys.
7. **No symlinks in the repo.** The checkout is the plugin folder, and
   `omarchy plugin validate` refuses a plugin folder that holds one (a test
   checks).
8. **Call git only through `gitguard.GIT`.** A repo's own config can make a
   plain `git` run a command.
9. **Start fast, and with nobody else's code.** The panel, Tab completion and
   every `keys run` wait for Python to load: import a slow module (`subprocess`,
   `tempfile`, `ssl`...) in the function that uses it if a common command
   doesn't need it. The Python in `bin/keys` stays the system's, and
   isolated from `PYTHONPATH`, which a repo can set (`git` and `wl-copy` are still
   found through `PATH`). `tests/test_startup.py` checks both.

10. **A command that hands a key to a program** calls `allow_and_log`
    (`cmd_keys.py`) before reading it: some keys ask the user first, and `keys log`
    says what used them. The log never gets a command's arguments.

## When you change something, update

| Change | Also update |
|---|---|
| A command or flag | `args.py`, `COMMANDS` in `cli.py`, `completions/keys.bash`, README "Quick reference" and its section, SKILL "Commands" if agents use it, `test_leaks.py` |
| What a user or agent sees | README; SKILL.md if agents meet it (rules, troubleshooting rows) |
| Panel text | Every file in `i18n/`: a test compares them |
| A provider | `model.py` (`PROVIDER_VARS`, `PROVIDER_NAMES`), `detect.py`, `check.py` if checkable, `PAGES` in `cmd_rotate.py`, README "Providers" |
| Files `keys` writes | README "Where keys keeps things" |
| The vault's format or how it's unlocked | `docs/vault.md`, `docs/vault-review.md`; a new format version, and `tests/vault-v1.json` must still open |

## Release

1. `VERSION` in `keyslib/model.py` and `version` in `manifest.json` (a test
   keeps them equal).
2. A `CHANGELOG.md` entry and its link at the bottom; add the version to
   "Shipped" in `ROADMAP.md`.
3. Tests pass, commit, push, wait for CI (`.github/workflows/test.yml`).
4. `git tag -a vX.Y.Z -m "vX.Y.Z: name"`, push the tag, then `gh release create
   vX.Y.Z --title "vX.Y.Z: name" --notes-file <the changelog entry>`.
