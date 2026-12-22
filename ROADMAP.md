# Roadmap

`keys` grows in small, tagged releases. Each one ships with tests, a
CHANGELOG entry and a GitHub release.

## Principles

These hold in every version:

1. **Secrets live in the keyring.** A secret leaves GNOME Keyring for exactly
   one of these destinations: the clipboard (`copy`), a child process's
   environment (`run`), a `.env` file you asked for (`env`), written `0600`,
   or, since v3, its own provider's fixed endpoint when you run `keys check`.
   The keyring itself is only encrypted if it has a password, and Omarchy's
   default one has none: see "To decide" below.
2. **Never in full on screen.** `keys` itself never prints a secret (a
   command it runs can: see "Next"). Listings show a
   masked hint (`sk-…a3f2`), and dry runs name variables and keys, not values.
3. **Never on argv.** Secrets travel over pipes or through `exec`'s
   environment, never as command-line arguments (argv is world-readable in
   `ps`).
4. **Safe by default, explicit to override.** Anything that could leak (a
   `.env` git would commit, overwriting a value you set yourself) stops and
   explains, and a flag says you mean it.

## Versions

### v1.0.0: copy (shipped)

The CLI (`add`, `list`, `copy`, `rm`) and the bar panel with fuzzy search,
Enter to copy, and a clipboard that clears itself after 30s.

### v1.1.0: groundwork for injection (shipped)

To inject a key, `keys` must know the environment variable it goes in, and
which projects use it.

- An **env var name** per key (`OPENROUTER_API_KEY`), suggested from the
  provider when you add it (about 30 provider spellings known), overridable with
  `--var`. Keys saved by v1.0 get the suggestion automatically.
- **Several projects per key** (`--project inkling,detector`), since one
  OpenRouter key often serves many projects.
- **`keys edit`** changes metadata (provider, projects, var, expiry) or
  renames a key without re-entering the secret: the keyring item is updated
  in place, and the secret is never read.
- `keys --version`; the plugin manifest's version is kept in step by a test.

### v2.0.0: `keys run` and `keys env` (shipped)

- **`keys run PROJECT -- CMD…`** runs a command with the project's keys in
  its environment. `keys` replaces itself with the command (`exec`), so no
  process stays behind holding the secrets. The variable names go to
  stderr; `--dry-run` shows the plan without reading any secret.
- **`keys env PROJECT`** writes the project's keys into `./.env` (or `-o
  PATH`):
  - merges into an existing file: lines it doesn't manage, comments and
    order are kept, and an `export ` prefix stays;
  - is written atomically and always `0600`;
  - **refuses** when git would commit the file, unless you pass
    `--add-gitignore` (or `--force`);
  - `--remove` takes the project's variables back out.
- Two keys in one project that want the same variable are a clear error,
  never a silent pick. Expired keys produce a warning but are still used.

### v2.1.0: project files (shipped)

A repo can say which keys it needs in a committed **`.keys`** file, with
names only and never secrets:

```
# .keys: the API keys this project needs
OPENROUTER_API_KEY=openrouter
HF_TOKEN=hf-main
```

- `keys run -- CMD` and `keys env` without a project use the nearest
  `.keys` file, searching up from the current folder.
- `keys init PROJECT` writes a `.keys` file from the keys tagged with that
  project.
- Lines that name missing keys are reported together, with the command that
  adds them.

### v2.2.0: polish (shipped)

- **Bash completion** for commands, key names, projects and flags.
- **`./install.sh`**: idempotent setup of the CLI, the plugin link and the
  completion, after checking the dependencies.
- **Panel:** search also matches env var names, and rows show every project
  a key belongs to.
- README rewritten around the workflows, with the security model spelled out.
- CI: the tests run on GitHub Actions on every push.

### v2.3.0: discoverable, for humans and agents (shipped)

- `keys add` recognises the provider from the key and names it; `-c` saves
  straight from the clipboard.
- `keys vars` and `keys projects` answer "what can I use here?".
- `keys init` guesses the project from the repo, or takes `--key`.

### v2.4.0: an agent skill (shipped)

`keys skill install` teaches coding agents (Claude Code, Codex, OpenCode,
Pi, Gemini, Hermes) to use keys: discover with `keys vars`, wire with
`keys init`, run with `keys run`, never read or print a value, and never ask
for a key in the chat. User-wide (linked into every harness's skills folder,
the way Omarchy links its own), or `--project` into one repo.

### v2.5.0: panel (shipped)

- The hero header of Omarchy's own panels, with rotating phrases.
- A `+` that saves the key on the clipboard. The panel shows only the
  provider and masked hint it was told, and never holds the secret.

### v2.6.0: sturdy (shipped)

- `keys doctor` checks everything keys relies on, Omarchy's internals
  included, so an Omarchy update that breaks history cleanup shows up.
- A leak test runs every command with a canary secret.

### v2.7.0: audited (shipped)

- A security review of the whole app; every finding fixed with a test.

### v2.8.0: one-off (shipped)

- `keys run --key NAME`: a key for one command, no `.keys` needed. Found by
  watching an agent use keys for the first time.

### v2.9.0: watchful (shipped)

- `keys run` warns when a script would put a key in a command line.
- `cli.py` split into command modules, ready for v3.

### v3.0.0: checked (shipped)

- `keys check`: each key's own provider says whether it works, and how much
  credit is left. The first and only network access, opt-in, to fixed
  endpoints.
- Expiry reminders, a daily systemd user timer, with `keys remind off`.
- Panel: Ctrl+T to test, ✓ and credit under keys, "expires in N days".

### v3.1.0: at a glance (shipped)

- Replacing a key (`add --force`) keeps its provider, projects and variable.
- `keys check` records the expiry a provider reports (GitHub).
- Panel redesigned on Omarchy's list-panel pattern: narrower, two-line rows,
  attention first, a header that counts what needs it, a test button.
- The panel in Omarchy's languages.

### v3.2.0: marked (shipped)

- The bar icon turns to an alert, in the urgent colour, while a key is refused
  or expired; `keys remind off` turns it off with the notifications.

### v3.3.0: more checks (shipped)

- `keys check` covers Cohere, Fireworks, Perplexity, Tavily and ElevenLabs.

### v3.4.0: one-line install (shipped)

- `omarchy plugin add` installs keys from GitHub, `omarchy plugin update`
  updates it, and the panel finishes the setup.

### v3.5.0: imported (shipped)

Most keys start life in a plain `.env`. `keys import [FILE]` (default
`./.env`) moves them into the keyring:

- Reads the file with the same parser as `keys env`, and keeps only values
  that look like keys. Each gets a provider (from its prefix, else from its
  variable: `TAVILY_API_KEY` is Tavily), a suggested name, and its variable.
- Shows the plan with masked hints only, and asks before saving (`--yes` to
  skip). A key already in the keyring (the same secret, compared in memory) is
  matched to its name rather than saved twice; a name that's taken is never
  overwritten.
- Then offers to finish the move: take the values out of the file, and write
  the repo's `.keys` so `keys run` gives the same environment. Never prints a
  value, and `test_leaks.py` covers every path.

### v3.6.0: scanned (shipped)

`keys scan [PATH]…` finds where keys sit in plain text on disk: old `.env`
files, shell history, config files and scripts.

- Looks for each saved key's exact secret, matched in memory, and for strings
  with a known provider's prefix that `keys` doesn't hold.
- Reports file, line, key name and masked hint, never the text around it,
  with the fix for each: `keys import` for a `.env`, rotating a key found in
  shell history or a committed file.
- Bounded: skips `.git`, `node_modules`, binaries and large files, follows no
  symlinks out of the paths given, and reads nothing over the network.

## To decide: encrypted at rest

Omarchy's default keyring has no password, so GNOME Keyring keeps it as
readable text. `keys` now detects that and warns; it doesn't fix it yet. All
three options encrypt the keys on disk, and none stops a program running as
you from asking the unlocked keyring.

| | A. Password on the default keyring | B. A separate encrypted keyring for keys | C. As B, unlocked by the TPM |
|---|---|---|---|
| Protects | Every app's secrets | Only keys saved by `keys` | Only keys saved by `keys` |
| With autologin | One password prompt per session, from the first app that needs a secret | One prompt per session, the first time you use a key | No prompt |
| Without autologin | No prompt, if it becomes the login keyring with the login password | One prompt per session | No prompt |
| Other apps | Browsers, chat and mail apps wait for that prompt | Unaffected | Unaffected |
| Weak point | Everything waits on one prompt | One more password to remember | A program running as you can ask for the unsealing too; firmware or board changes need a recovery password |

Whichever is built, moving the keys follows the same order: save each key in
its encrypted place, read it back and compare in memory, and only then remove
that one old item through the keyring service. Never edit the keyring file,
never touch another app's items, stop at the first mismatch with the old copy
intact, and be safe to run again. The old text may survive in free disk
blocks and backups, so it ends by listing the keys worth replacing.

## Next: masked output

`keys run demo -- printenv OPENROUTER_API_KEY` prints the full key. That's the
command's own output, and today `keys run` can't touch it: it *becomes* the
command (`exec`), so nothing is left to filter. A coding agent that runs it has
the key in its context.

**The mode:** `keys run --mask … -- COMMAND`, or `KEYS_MASK=1` to make it the
default for an agent's shell (`--no-mask` overrides). Each injected value in
the command's stdout or stderr becomes `[openrouter sk-…a3f2]`. Off by
default, where `keys run` stays a plain `exec`.

**How:** `keys` stays as the parent, starts the command, and relays its output.

- *Terminal or not:* when stdout and stderr are both a terminal, the command
  gets a pseudo-terminal, so colours, prompts, line editing and full-screen
  programs work, and window resizes are passed on. Otherwise each stream gets
  its own pipe, so stdout and stderr stay apart and the command still sees that
  it isn't on a terminal. A redirected stream never goes through the terminal.
- *Matching:* exact bytes, across writes. Output that could be the start of a
  value is held until it's settled. So a prompt ending in "s" isn't stuck, up
  to 3 held bytes are let out after 50 ms, and the matcher still masks the rest
  if the value follows.
- *Exit codes and signals:* the command's exit code is `keys`' own. Killed by
  a signal, `keys` dies by the same one, so `$?` is unchanged. TERM, HUP, INT
  and QUIT are passed on; on a terminal Ctrl+C goes through the
  pseudo-terminal, and Ctrl+Z suspends both. The terminal's settings are
  restored on every way out but SIGKILL.
- *If `keys` is killed*, the command loses its output and gets SIGHUP or
  SIGPIPE, never an unmasked stream.

A throwaway prototype held up on split writes, exit codes, TERM, Ctrl+C and a
typed prompt on a pseudo-terminal, and added no visible delay on 50 MB. Ctrl+Z,
resizing and full-screen programs are still to be tried.

**What it won't do.** It prevents accidents; it isn't a wall, and the docs and
`--help` must say so:

- Only the exact value is masked. Base64, URL-encoding, JSON escapes, a value
  reversed, cut in pieces or interleaved with colour codes all get through.
- Only stdout and stderr: not files the command writes, `/dev/tty`, the
  network, `/proc/PID/environ`, or a background process that outlives it.
- An agent can leave the flag out, or ask the keyring itself.
- `keys` stays in memory holding the values while the command runs, which the
  plain `exec` avoids.
- A value under 8 characters isn't masked: it would match ordinary text.

**Tests it needs:** `test_leaks.py` with a real child printing the canary whole,
split at every position, on both streams, at the end of output with no newline,
and on a pseudo-terminal; exit codes 0 to 255, each fatal signal, stdin passed
through, and a full-screen program resized.

## Later

- Switch to a `forget(text)` IPC method on Omarchy's clipboard manager once
  it exists, so keys stops depending on setFilter / removeDisplayIndex.
  Proposed upstream on 2026-12-12:
  https://github.com/omacom/omarchy/discussions/22979 (related:
  omacom/omarchy#22778, #22788, #22567, discussion #17993).

- More providers in `keys check` as they publish a read-only key endpoint
  that refuses a bad key: Exa (admin keys only today), NVIDIA (its model list
  answers anyone), Voyage, WandB.
