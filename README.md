# keys

[![test](https://github.com/keypaa/omarchy-keys/actions/workflows/test.yml/badge.svg)](https://github.com/keypaa/omarchy-keys/actions/workflows/test.yml)

**Your API keys, one keystroke away, and out of your `.env` files.**

![The keys panel in Omarchy's bar: seven keys with their providers, projects,
credit left and a key expiring in 5 days](docs/panel.png)

An API key manager for [Omarchy](https://omarchy.org): a bar panel, a CLI
called `keys`, and a skill for coding agents. The repo is `omarchy-keys`;
everything inside it, the command included, is just `keys`.

> **On a stock Omarchy, the keyring isn't encrypted.** Omarchy sets GNOME
> Keyring up without a password, and a keyring without one is a readable file.
> `keys encrypt` moves your keys into one that is. See
> [Is your keyring encrypted?](#is-your-keyring-encrypted)

Most providers show an API key once, at creation. Copy it, press Ctrl+V in
the panel (or run `keys add -c`), and `keys` saves it in your keyring,
recognising the provider. From then on it is:

- **copied** from a bar panel on Omarchy: Super+Ctrl+Alt+K, type a few
  letters, Enter. 30 seconds later the key leaves the clipboard, and what
  you had copied before is back;
- **injected** into a command: `keys run inkling -- python train.py`;
- **written** into a `.env` when a tool insists on one, `0600` and never
  where git would commit it;
- **used by coding agents** by name, without the key being pasted into the
  chat (`keys skill install`). They're told not to print it; nothing stops a
  command that does;
- **checked** with its own provider when you ask (`keys check`), with the
  credit left where the provider says;
- **imported** from the `.env` files they started in (`keys import --move`),
  and **found** wherever else they were left in plain text (`keys scan`), or
  stopped on their way into a commit (`keys hook install`);
- **watched**: `keys log` says what used them, and a key can [ask you
  first](#ask-before-an-agent-uses-a-key);
- **remembered**: a notification a week before a key expires, and a mark on the
  bar icon once one has expired or stopped working (`keys remind off` if you'd
  rather not).

**“Your keyring”** below means wherever `keys` keeps your keys: GNOME Keyring by
default, or keys' own encrypted file, [the
vault](#a-vault-instead-of-gnome-keyring), if you chose it. Commands work the
same with both.

Coding agents: read [skill/keys/SKILL.md](skill/keys/SKILL.md) to use keys,
and [AGENTS.md](AGENTS.md) to work on this repo.

```console
$ keys list
NAME        PROVIDER     PROJECTS           VAR                 HINT      EXPIRES
hf-main     HuggingFace  detector, inkling  HF_TOKEN            hf_…9k2c
openrouter  OpenRouter   inkling            OPENROUTER_API_KEY  sk-…a3f2  2027-06-30

$ keys run inkling -- python train.py
keys: HF_TOKEN (hf-main), OPENROUTER_API_KEY (openrouter) -> python
```

**Contents:** [Install](#install) ·
[Quick reference](#quick-reference) ·
[Save, copy and replace keys](#save-copy-and-replace-keys) ·
[The bar panel](#the-bar-panel) ·
[Run a command with keys](#run-a-command-with-keys) ·
[Write a .env](#write-a-env) ·
[Move keys out of a .env](#move-keys-out-of-a-env) ·
[Find keys left in plain text](#find-keys-left-in-plain-text) ·
[What can I use here?](#what-can-i-use-here) ·
[Project files (.keys)](#project-files-keys) ·
[Check a key with its provider](#check-a-key-with-its-provider) ·
[Replace a key](#replace-a-key) ·
[Expiry reminders](#expiry-reminders) ·
[Coding agents](#coding-agents) ·
[Providers](#providers) ·
[Where keys keeps things](#where-keys-keeps-things) ·
[Is your keyring encrypted?](#is-your-keyring-encrypted) ·
[Security model](#security-model) ·
[Development](#development)

## Install

Requires the system's Python, 3.11 or later, with libsecret bindings
(`python-gobject`), a running Secret Service (GNOME Keyring, which Omarchy starts
at login), and `wl-clipboard`. The vault needs `libsodium` and `keyutils` too.
Omarchy has all of these. The bar panel needs Omarchy.

```bash
omarchy plugin add https://github.com/keypaa/omarchy-keys --enable
```

Omarchy clones the repo into `~/.config/omarchy/plugins/keypaa.keys`,
validates it, and puts the key icon on the bar. Open the panel and pick
**Finish setup** (or Ctrl+S): that runs the checkout's `install.sh`, which
checks the dependencies, links the CLI into `~/.local/bin` and the bash
completion into place, and turns on [expiry reminders](#expiry-reminders)
(unless you turned them off before). From a terminal, it's the same as:

```bash
~/.config/omarchy/plugins/keypaa.keys/install.sh
```

Updates come from GitHub, with the changes shown before they apply:

```bash
omarchy plugin update keypaa.keys
```

Everything links into that one git checkout, so the update covers the CLI
too. It's safe to run `install.sh` again.

**To work on keys**, clone it wherever you like and run `./install.sh` there:
it links the plugin folder to your clone instead, so `git pull` (or your own
edits) update it all; after a change to the panel, run `omarchy restart
shell`. Then `omarchy bar put keypaa.keys --section right`.

For the hotkeys, add to `~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + CTRL + ALT + K", "API keys", { panel = "keypaa.keys" })
-- optional: save the key you just copied, in one keystroke
o.bind("SUPER + CTRL + ALT + SHIFT + K", "Save copied API key", "omarchy-shell keypaa.keys add")
```

Then check the whole setup, and again after each Omarchy update:

```bash
keys doctor
```

It checks the keyring (reachable, locked or not, encrypted on disk or not,
expired keys), the clipboard tools, the parts of Omarchy keys relies on (the
shell's IPC socket and the clipboard manager's methods it calls to clean the
history), the install, the panel, the agent skill, the reminder timer, and the
current repo's `.keys`. Each problem comes with its fix. It shows no secret and
changes nothing; `--json` for scripts, and it exits 1 when something is broken.

To uninstall, `install.sh --uninstall` (from the checkout) removes the links,
the agent skill's included, and the reminder timer; then, if you added it with
`omarchy plugin add`, `omarchy plugin remove keypaa.keys` removes the checkout
itself. Your keys stay where they are: `keys rm NAME` first if you want them
gone. **If they're in a vault, run `keys encrypt --gnome` first**: no other app
opens one.

## Quick reference

| Command | Does | Reads a secret? |
|---|---|---|
| `keys add [NAME] [-c] [--provider P] [--project P,Q] [--var V] [--expires WHEN] [--ask] [--force]` | Save a key from a hidden prompt, stdin or the clipboard (`-c`); `--force` replaces one, keeping its details | Stores one |
| `keys list [--project P] [--json]` | Every key, masked | No |
| `keys copy NAME [--timeout S]` | To the clipboard, cleared after 30 s (5–600) | Yes, to the clipboard |
| `keys edit NAME [--rename N] [--provider P] [--project P,Q] [--add-project P] [--remove-project P] [--var V\|auto] [--expires WHEN\|--no-expiry] [--ask\|--no-ask]` | Change metadata; the secret isn't touched | No |
| `keys rm NAME [-y]` | Remove a key | No |
| `keys run [PROJECT] [--key NAME[=VAR]]… [--mask] [--dry-run] [-q] -- CMD…` | Run CMD with keys in its environment; `--mask` hides them in what it prints | Yes, into CMD only |
| `keys env [PROJECT] [--key NAME[=VAR]]… [-o PATH] [--remove] [--add-gitignore] [--force] [--replace] [--dry-run]` | Merge keys into a `.env` (`0600`) | Yes, into the file |
| `keys init [PROJECT] [--key NAME[=VAR]]… [-o PATH] [--force]` | Write or extend the repo's `.keys` | No |
| `keys scan [PATH…] [--no-history] [--staged] [--json]` | Find keys left in plain text on disk, or in what git would commit; exits 1 if any | Yes, compared in memory |
| `keys hook install\|status\|uninstall` | Stop commits with a key in them, in this repo | When you commit, compared in memory |
| `keys log [NAME] [-n N] [--json] [--clear] [--off\|--on]` | Which keys were used, when, and by what | No |
| `keys encrypt [-y] [--dry-run]` | Move your keys into an encrypted keyring of their own | Yes, from one keyring to the other |
| `keys encrypt --vault [--keep] [-y] [--dry-run]` | Move them into one encrypted file instead, without GNOME Keyring ([new](#a-vault-instead-of-gnome-keyring)) | Yes, from the keyring to the file |
| `keys encrypt --gnome [-y] [--dry-run]` | Bring them back from the vault into GNOME Keyring; the vault is kept, unused | Yes, from the file to the keyring |
| `keys unlock` | Type the keyring's password, in Omarchy's style of window | No |
| `keys lock [--with-screen on\|off] [--after TIME]` | Lock your keys now, whenever your screen locks, or (the vault) after a time without use | No |
| `keys password [--forgot]` | Change the vault's password and recovery code | Yes, to encrypt them again |
| `keys password --start-over [gnome]` | Set aside a vault, or the encrypted keyring, that nobody can open any more | No |
| `keys backup [FOLDER]` | Copy the vault somewhere else, encrypted, and check that the copy opens | Yes, to check them |
| `keys repair` | Mend a damaged vault, or go back to its last version | Yes, to check them |
| `keys import [FILE] [--project P,Q] [-y] [--move] [--dry-run]` | Save the keys in a `.env`, or in [another vault](#back-up-restore-change-computers); `--move` also takes them out of the `.env` and names them in `.keys` | Stores them |
| `keys vars [PROJECT] [--json]` | Variables available here | No |
| `keys projects [--json]` | Projects, their keys and variables | No |
| `keys check [NAME…] [--json] [--providers]` | Ask each key's own provider whether it works | Yes, sent only to its provider |
| `keys rotate NAME [-c] [--expires WHEN] [--search FOLDER]… [--no-check]` | [Replace a key](#replace-a-key) with a new one, tested first | Yes: the old and the new, sent only to their provider |
| `keys rotate [--json]`, `keys rotate NAME --done` | Which keys need replacing; the old one is deleted | No |
| `keys remind [on\|off\|status\|now] [--json]` | Expiry notifications and the bar mark; `--json` gives the status for scripts | No |
| `keys doctor [--json]` | Check the setup | No |
| `keys skill install\|status\|uninstall [--project] [--harness LIST]` | Teach coding agents to use keys | No |

With a vault, saving any change (`edit` and `rm` included) and `keys doctor` also
open every value for a moment, to check that none is damaged.

`keys COMMAND --help` has the details. Every command's Tab completion offers
key names, projects and providers, never values.

## Save, copy and replace keys

The moment a provider shows you a new key, copy it, then:

```bash
keys add -c --project inkling   # from the clipboard; provider and name recognised
```

`keys` recognises OpenRouter, Anthropic, OpenAI, Hugging Face, Groq, xAI,
Gemini and other providers from the key's prefix, names the key after the
provider, then takes the key out of the clipboard, and only the key: it
leaves Omarchy's clipboard history (where the browser's copy was recorded),
and what you had copied before comes back. Anything you've copied since is
left alone. Otherwise:

```bash
keys add                        # paste at the hidden prompt
keys add openrouter --provider OpenRouter --project inkling --expires 90d
keys list                       # masked; --project X to filter, --json for scripts
keys copy openrouter            # clipboard, cleared after 30s (--timeout N)
keys edit openrouter --add-project detector
keys rm openrouter
```

`keys add` asks for the secret at a hidden prompt, or reads it from stdin
(`wl-paste | keys add …`). Each key has:

- a **provider**;
- **projects**, any number of them: the tags `run` and `env` select by;
- a **variable name**, suggested from the provider (`OPENROUTER_API_KEY`,
  `HF_TOKEN`, `ANTHROPIC_API_KEY`, …; `--var` to choose your own);
- an optional **expiry date**, which `list`, `run` and `env` warn about, and
  which [reminders](#expiry-reminders) notify you of: `--expires` takes a time
  from today (`90d`, `6w`, `6m`, `1y`) or a date (`2027-06-30`);
- whether it [asks you first](#ask-before-an-agent-uses-a-key) (`--ask`).

`keys edit` changes any of these, or renames the key, without touching the
secret.

Names are unique, ignoring case: with `openai` saved, `keys add OpenAI` is
refused rather than creating a second key that looks like the first.

To replace a key (it expired, leaked, or is old), use
[`keys rotate openrouter`](#replace-a-key), which tests the new one first. To
only save another under the same name: `keys add -c --force openrouter`. The new key is
stored first, and the old one goes only once that worked. It keeps the old
key's provider, projects and variable (flags still override them); the expiry
date is cleared, since it was the old key's, and `keys` says so. If the new key
looks like another provider's, it's kept under the old one with a warning.

## The bar panel

Click the key icon or press Super+Ctrl+Alt+K, then type to fuzzy-search by
name, provider, project or variable.

| Key | Does |
|---|---|
| ↑ ↓, Ctrl+J/K, Ctrl+N/P | Choose a key |
| Page Up / Page Down | Move a page |
| Enter, or click | Copy it; the clipboard clears after 30 s |
| Ctrl+T | Test it with its provider ([`keys check`](#check-a-key-with-its-provider)) |
| Ctrl+V, or + | Add the key you just copied; ↑ ↓ choose how long it's valid |
| Ctrl+E, or the calendar | Say when it expires: a time (`90d`, `6m`, `1y`), a date, or nothing |
| Ctrl+G, or the shield | [Ask you](#ask-before-an-agent-uses-a-key) before a program uses it, or stop asking |
| Ctrl+L, or the lock | Lock your keys, if they have a password of their own |
| Ctrl+S | Finish the setup, when the panel offers it |
| Tab / Shift+Tab | Move to the neighbouring panel in the bar |
| Esc | Clear the search, then close (cancels an add or an expiry) |

Each row shows the name and masked hint, and under them the provider,
projects, what the provider said at the last check (a ✓ with the credit
left or the account), whether it asks first, and when it expires. The key glyph is lit for keys that passed a check and
dimmed for the rest.

Keys that need attention come first, with a key-and-alert glyph and a line
saying why: refused by their provider or expired (in the theme's urgent
colour), or expiring within two weeks (in its warning colour). The header
counts them ("1 key refused · 1 key expiring soon") in place of its rotating
tagline.

You see it without opening the panel too: while a key is refused or expired,
the bar icon turns to the key-and-alert glyph in the urgent colour, and its
tooltip says how many. Keys merely expiring soon don't mark the bar. The icon
reads the list (names and dates, nothing decrypted) when the shell starts,
each time the panel opens, and every hour; `keys remind off` turns the mark
off along with the notifications.

The stethoscope on the selected row (or under the pointer) tests the key with
its provider, like Ctrl+T; it shows only for [providers keys can
check](#providers). The row says "Asking OpenRouter…" until the answer comes
back, then shows it.

To add a key you've just copied on a provider's site, press Ctrl+V or click
+ (it adds a new key; the selected one isn't touched). The panel shows the
key as it will be listed (name, provider, variable, masked hint); type
projects if you like, then Enter. The key then leaves the clipboard and its
history, as with `keys add -c`. Paste never reaches the search line, so a
key can't land there in plain text.

The panel never sees a key: it lists them through `keys list --json`,
copies through `keys copy`, tests through `keys check`, asks `keys _sniff`
only for the provider and masked hint of what's on the clipboard, and saves
through `keys add --from-clipboard`, which reads the clipboard itself. The one
secret typed in it is your keyring's password, handed to `keys` and cleared at
once.

## Run a command with keys

```bash
keys run inkling -- python train.py --lr 3e-4
keys run inkling --dry-run -- python train.py   # which variables, from which keys
keys run --key firecrawl -- python scrape.py    # one key, for this command only
keys run --key openrouter=JUDGE_API_KEY -- python judge.py
```

`--key` needs no project and no `.keys` file, so it's the way to use a key
once, from any folder. It works with `keys env` too.

The project's keys are set in the command's environment, and `keys` replaces
itself with the command (exec), so no process of its own stays behind holding
them. With [`--mask`](#hide-the-keys-it-prints), it stays to read the output.
Either way the exit status is the command's own. A variable you already have set
is replaced, and `keys` says so.

Keep a key out of the command's own arguments: anything there is readable by
every process (`ps`). `keys run` warns when a `sh -c` script would put one in
the arguments of curl, wget and the like. For curl, send the header on stdin.
`printf` is built into the shell, so it starts no process:

```bash
keys run --key firecrawl -- sh -c \
  'printf "Authorization: Bearer %s\n" "$FIRECRAWL_API_KEY" | curl -s -H @- https://api.firecrawl.dev/v2/...'
```

### Hide the keys it prints

```console
$ keys run --mask --key openrouter -- printenv OPENROUTER_API_KEY
[openrouter sk-…a3f2]
```

With `--mask`, a key in what the command prints becomes its name, so a debug
flag or an error message doesn't put it on your screen, in a log or in an
agent's chat. To have it always, set `KEYS_MASK` where your programs get their
environment (`export KEYS_MASK=agent` in `~/.bashrc`, say):

| `KEYS_MASK` | Masks |
|---|---|
| `agent` | when a coding agent `keys` recognises runs it (Claude Code, Codex, Cursor, Gemini CLI, OpenCode, Pi) |
| `1` | always; `--no-mask` for once without |

The command behaves as usual: colours, prompts, full-screen programs, Ctrl+C,
Ctrl+Z, pipes and its exit code. `keys` stays running beside it to read its
output, with the keys in its memory. Three things differ:

- A program the command leaves running in the background loses its output once
  the command ends, and may stop.
- With its output in a pipe or a file, the command's errors aren't on a
  terminal either: some programs drop their colours or progress bar.
- What you type ahead for the shell while the command runs is lost.

**It prevents accidents; it isn't a wall.** It finds the exact key, in what goes
through stdout and stderr. A key that was encoded, cut in pieces, written to a
file or sent over the network isn't hidden, nor is one under 8 characters. An
agent can leave `--mask` out, too.

## Write a .env

```bash
keys env inkling                  # merge into ./.env
keys env inkling -o api/.env      # elsewhere
keys env inkling --remove         # take the project's variables back out
```

The rest of an existing `.env` is left alone (other variables, comments,
order, `export` prefixes). The file is written atomically and always `0600`.
A key already in the file that you haven't saved isn't overwritten or removed
without asking (`--replace` says yes), and a `.env` that is a symlink is left
alone.

If git would commit it, `keys env` refuses: `--add-gitignore` ignores it
first, and `--force` writes anyway. A `.env` git already tracks is refused
even with `--add-gitignore`, since ignoring it wouldn't untrack it.

## Move keys out of a .env

Most keys start in a plain `.env`. `keys import` saves them in your keyring:

```bash
keys import                # ./.env: show the plan, ask, save
keys import --move         # then take the values out, and name the keys in .keys
keys import api/.env --project inkling --dry-run
```

```text
From .env:
  OPENROUTER_API_KEY  sk-…a3f2      new key openrouter (OpenRouter)
  HF_TOKEN            hf_…9k2c      already saved as hf-main
  JUDGE_KEY           sk-…a3f2      the same key as above, openrouter
  left alone (not a key): DEBUG, PORT, DATABASE_URL
Save 1 key to GNOME Keyring? [y/N]
```

It keeps only values that look like API keys, under a variable that names
one (`*_API_KEY`, `*_TOKEN`, `*_SECRET`…) or with a provider's prefix. The
provider comes from the prefix, else from the variable (`TAVILY_API_KEY` is
Tavily, `STRIPE_SECRET_KEY` is Stripe), and the variable is kept. A key you
already saved, compared in memory, is matched to its name rather than saved
twice; only keys with the same masked hint are decrypted for that. A value
whose quoting a dotenv reader could take two ways (`$` interpolation,
escapes) is left alone rather than guessed, and so is a variable `keys`
never sets (`GIT_TOKEN`, `PATH`…).

Then it offers to finish the move, or does it with `--move`: the keys are
named in the `.keys` beside the file, and their lines leave the `.env`, which
keeps everything else (and goes if nothing else was in it). Afterwards
`keys run -- COMMAND` gives the same environment, and `keys env` writes a
`.env` again for a tool that insists on one. If the `.env` was ever
committed, `keys import` says so: those keys are in git's history, so rotate
them. Nothing is printed but masked hints.

## Find keys left in plain text

```bash
keys scan                  # this folder, and your shell history
keys scan ~/Work ~/.config # just these
keys scan --json           # for scripts; exits 1 when it finds any
```

```text
3 keys in plain text, in 2 files (looked at 2,274 files (1,910 of them text), and your shell history):

  api/.env
    line 3  hf-main  hf_…9k2c
    line 4  an unsaved Tavily key  tvly-…5f99
    Fix: keys import --move api/.env

  ~/.bash_history  (shell history)
    line 1042  openrouter  sk-…a3f2
    Fix: Shell history keeps what you typed: rotate this key with its provider
    (then keys add -c --force NAME), and delete that line from ~/.bash_history.
```

It looks for two things: each saved key's exact secret, from 8 characters
(decrypted and compared in memory, never written anywhere), and keys you haven't
saved, recognised by their provider's whole format, not just the prefix
(OpenRouter, Anthropic, OpenAI, Hugging Face, Groq, xAI, Gemini, Replicate,
Perplexity, Tavily, GitHub, Fireworks, NVIDIA, Cerebras, Firecrawl,
Kilo, Apify, Baseten, Brevo, Buildkite, CircleCI, Doppler, Figma, Heroku, Linear,
Neon, Netlify, npm, Postman, Sentry, Supabase).
Placeholders from documentation (`sk-or-v1-xxxx…`, `your-key-here`) don't count.
Each finding is the file, the line, the key's name or provider, and its masked
hint, never the text around it, and each file gets its fix: `keys import --move`
for a `.env`, `keys env --remove` for one `keys env` wrote, rotating a key that
git tracks or your shell history kept. Files over 1 MB are skipped; if one is a
`.env`, a keyring or a very large history, the scan says so.

A scan that covers your home folder also reads GNOME Keyring's files. If yours
isn't encrypted, every key saved in it shows up there. Don't take them out
of that file, which could break the keyring: see
[Is your keyring encrypted?](#is-your-keyring-encrypted).

The walk only reads. It skips `.git`, `node_modules`, virtualenvs, caches,
build output and browser profiles, binaries and files over 1 MB, follows no
symlink out of the paths you gave, and stops after 100,000 files. A large
tree takes a while (about 15 s for 80,000 files); a project, under a second.

### Before they're committed

```bash
keys hook install     # in a git repo: status and uninstall do what they say
```

From then on, a commit that adds a key stops, and says where it is:

```
keys: this commit would add 1 key in plain text:
keys:   src/config.py line 12  openrouter  sk-…a3f2
```

It looks at what's staged, not at the whole folder, for your saved keys and for
unsaved ones in a known provider's format. While your keys are locked, only for
the formats, and it says so. A key the file already had in the last commit
doesn't stop you, nor one that comes with a branch you merge: it's in the
history, so replace it with its provider.

The hook is a file in `.git/hooks`, on this computer only: a new clone needs its
own. If the repo has a `pre-commit` hook already, or keeps its hooks elsewhere
(husky, `core.hooksPath`), `keys` changes nothing and gives you the line to add.
When it's wrong, `git commit --no-verify` commits anyway.

## What can I use here?

```bash
keys vars             # in a repo with .keys: its variables; elsewhere: every key's
keys vars inkling     # a project's
keys vars --json      # for scripts and agents
keys projects         # every project, its keys and variables
```

None of these reads a secret.

## Project files (.keys)

A repo can declare the keys it needs in a committed `.keys` file. It names
keys and never holds secrets:

```ini
# .keys
OPENROUTER_API_KEY=openrouter
HF_TOKEN=hf-main
JUDGE_API_KEY=openrouter
```

```bash
keys init                     # the project named like the repo, if there is one
keys init inkling             # write .keys from the keys tagged "inkling"
keys init --key openrouter --key hf-main=HF_TOKEN   # or pick keys directly
keys run -- python train.py   # anywhere in the repo: uses the nearest .keys
keys env                      # writes .env beside .keys, at the project root
```

A `.keys` file picks its own variable names and may use one key twice. A
value that looks like a pasted secret is refused, without being printed.

A cloned repo's `.keys` is someone else's file, so `keys` reads it with
suspicion. The search stops at the top of the git repository, and skips folders
that anyone can write to, such as `/tmp`, or that aren't yours. A symlinked
`.keys` is refused, and `keys init` never writes through one. Variables the
system or an interpreter reads are refused too: `PATH`, `LD_*`, `PYTHON*`,
`NODE_OPTIONS`, `GIT_*` and the like. Many of them print a value they can't use,
which would put the whole key on screen. Still, a `.keys` decides which of your
keys a command gets, so check one you didn't write with `keys run --dry-run`.

`keys init` won't write `~/.keys`: it would give its keys to every command run
under your home folder outside a repo. Use `keys run --key` instead, or pass
`-o ~/.keys` if you really want one. `keys doctor` warns about an existing one.

## Check a key with its provider

```console
$ keys check
– modal      no key check for Modal
✓ firecrawl  works, 1,007 credits left
✗ groq-old   api.groq.com refused it (HTTP 401)
✓ hf-main    works, as keypaa
```

`keys check [NAME…]` asks each key's own provider whether the key still works,
and shows what the provider adds: credit left (OpenRouter, Firecrawl, DeepSeek,
Tavily, TokenRouter and others), the account (Hugging Face, GitHub, npm, Apify and
others), and the expiry date where the provider tells it (GitHub, OpenRouter,
Hugging Face, Cloudflare, Vercel, TokenRouter, Venice, Buildkite), which `check` records on the key so
[reminders](#expiry-reminders) cover it. [Providers](#providers) lists which
ones can be checked. Only `keys check`, the panel's test and
[`keys rotate`](#replace-a-key) use the network, and only when you run them:
nothing checks in the background.

| Mark | Status (`--json`) | Means |
|---|---|---|
| ✓ | `ok` | The provider accepted the key |
| ✗ | `invalid` | The provider refused it: expired, revoked or wrong. Exit status 1 |
| ✗ | `refused` | Not sent: the key doesn't look like one from the provider it's filed under (`keys edit NAME --provider …`) |
| ! | `error` | No answer: network, timeout, rate limit, server error |
| – | `unsupported` | No safe endpoint for this provider; the key isn't read |

The last `ok`, `invalid` or `refused` result shows in the panel and in
`keys list --json` (as `check`).

Sending a key somewhere is exactly what `keys` otherwise never does, so
`check` is strict about where:

- **Fixed endpoints.** Each provider's host and path are constants in
  [`keyslib/check.py`](keyslib/check.py); `keys check --providers` lists them.
  No setting, `.keys` file, environment variable or server answer can change
  where a key goes. Providers that aren't in the list (Modal, your own services…) are
  reported as "no key check", and their keys are never read.
- **Only to its own provider.** The key must carry its provider's prefix
  (`sk-or-` for OpenRouter, `fc-` for Firecrawl, …), and must not carry
  another provider's. One filed under the wrong provider is then refused, not
  sent. Keys that look alike can't be told apart: some providers (Mistral,
  Together, Cohere, ElevenLabs, Hetzner, Todoist…) have no prefix `keys` can
  require, and the `sk-` of DeepSeek, Moonshot, MiniMax and others is also that
  of old OpenAI keys. For those, the provider you gave is trusted.
- **It only asks.** Every request reads something (the plan, the models, who the
  key belongs to), or for Exa is a search for nothing, which it turns down; none runs a model, spends credit or changes anything.
- **One host, TLS, no detours.** The request goes straight to that host over
  HTTPS with certificate and hostname checks, ignores proxy variables, and
  never follows a redirect (which would carry the key's header elsewhere).
- **Nothing echoed.** Answers are capped at 64 KB and 10 s, and only numbers,
  dates and a validated account name are read from them; no response text is
  printed, so an error page that echoes the key can't put it on screen.

## Replace a key

```console
$ keys rotate openrouter
1. Make a new key at https://openrouter.ai/settings/keys
   Press Enter to open it in your browser, or n if you have the key:
2. Copy the new key and press Enter, or paste it here (hidden):
   The new key works, $5 left
Saved: openrouter is now sk-…7d6c
The old key is still in:
  ~/Work/inkling/.env
Put the new key in it? [y/N] y
  Updated ~/Work/inkling/.env
3. Last: delete the old key (sk-…cd34) at https://openrouter.ai/settings/keys. It still works
   Press Enter once it's deleted, or type later:
   The old key no longer works. All done.
```

You make the new key and delete the old one on the provider's site: `keys` has
no right to, and asks for none. It does what's between:

- **The new key is tested before the old one goes.** If the provider refuses it,
  if it's the old one again, one saved under another name or another provider's,
  nothing changes. For a provider [`keys check`](#providers) doesn't know, it's
  saved untested, and `keys` says so.
- **The details stay**: projects, variable, asking first. The expiry date is the
  new key's, if its provider tells it; or give it, with `--expires 90d`.
- **It finds the `.env` files that still hold the old key**, in this folder and in
  those where [`keys log`](#see-what-used-your-keys) says it was used. `--search FOLDER`
  looks in others. Files git tracks, and code, are listed for you to change.
- **It checks that the old key is dead.** If you leave that for later, you're
  reminded the next day and after a week; `keys rotate openrouter --done` says it's
  done. `keys` keeps no copy of the old key, only its masked hint.

`keys rotate` alone lists the keys worth replacing: expired or about to, refused
at their last check, saved over a year ago, or not used through `keys` for 6
months (once the log goes back that far). With [reminders](#expiry-reminders) on,
you're also told once when a key without an expiry date is a year old.

Scripts can pass the new key on stdin. Without a terminal nothing is asked, so
the `.env` files are only listed.

## Expiry reminders

Reminders need no network: a systemd user timer runs `keys remind now` once
a day (and two minutes after login), reads only the stored expiry dates, and
sends a notification a week before a key expires, on the day, and once it
has, each only once. Giving the key a new date starts over. They only
concern keys with an expiry date. Most providers show one when they make the key:
give it to `keys` as you add it, or later, with Ctrl+E in the panel or
`keys edit NAME --expires 90d`. For some providers, `keys check` finds it out.
`install.sh` turns reminders on:

```bash
keys remind off      # stop the timer, the notifications and the bar mark
keys remind on       # back on
keys remind          # are they on, and which keys expire when
```

## Coding agents

Agents need two things: to know a key exists and what it's called, and a way to
use it without the value passing through the chat. `keys` ships an [Agent
Skill](skill/keys/SKILL.md) that teaches them both: discover with `keys vars`,
wire a repo with `keys init`, run with `keys run -- …`, never print a value, and
never ask you to paste a key into the chat. When a key is missing, the agent
asks you to save it with `keys add -c` instead.

```bash
keys skill install              # user-wide: every harness you use
keys skill install --project    # this repo only, committed for everyone in it
keys skill status
keys skill uninstall [--project]
```

User-wide, the skill is linked into the skills folder of each harness Omarchy
supports (`~/.agents/skills`, read by OpenCode, Pi and Codex, plus Claude Code,
Codex, Pi, Gemini and Hermes folders), so `git pull` updates it everywhere. A
skill of your own named `keys` is never replaced. In a repo, it is copied into
`.agents/skills/keys/` with a relative link from `.claude/skills/keys`, both
meant to be committed; re-run the command to update the copy.

Working on this repo itself? [AGENTS.md](AGENTS.md) is the map: layout,
tests, and the rules a change must keep.

The skill asks an agent not to look, and to use `keys run --mask`; it isn't a
wall. Without `--mask`, `keys run -- printenv OPENROUTER_API_KEY`, a verbose
HTTP client or a crash dump puts the full key in the agent's context, and from
there with the agent's provider. If that happens, replace the key. With
`KEYS_MASK=agent`, [masking](#hide-the-keys-it-prints) doesn't depend on the
agent remembering it. Nothing here stops an agent that means to read your keys
(see below).

### Ask before an agent uses a key

```bash
keys edit openrouter --ask       # --no-ask to stop; or the shield in the panel
```

When a program wants that key (`keys run`, `env` or `copy`), Omarchy shows you
who and what for, with **Refuse** and **Allow**:

```
Claude Code wants to use openrouter
To run: python
Allow it for 10 minutes?
```

It waits 30 seconds. Without an answer, or with a click beside the buttons, the
command stops and no key was read. The same question isn't asked again for a
minute, or two after a no. Allowed, the key can be used for
10 minutes, by any program, or until you lock your keys. You aren't asked for what you
do yourself in a terminal or in the panel, nor for `keys check` and `keys scan`,
which don't hand the key to a program.

Like `--mask`, it's against accidents. A program running as you that sets out to
get round it can, and a `.env` you allowed keeps its keys after the 10 minutes.

### See what used your keys

```bash
keys log                  # the latest 20; keys log openrouter for one key
```

```
today 14:02  openrouter           Claude Code ran python  in ~/Work/inkling
today 14:10  hf-main, openrouter  you ran npm             in ~/Work/detector
```

Each line has the key's name, the program's name, who ran it, and the folder.
Never a value, nor the command's arguments, which could hold one. It stays on
this computer, and keeps some thousands of uses. `keys log --off` stops it, and
`keys log --clear` forgets it. It records what goes through `keys`: not a program
that reads a `.env`, or the keyring itself.

## Providers

`keys` recognises these from the key's prefix when you save it, suggests the
variable their SDKs read, and can check the ones marked ✓. Any other
provider works too: name it with `--provider`, and the variable defaults to
`PROVIDER_API_KEY`.

| Provider | Recognised from | Variable | `keys check` |
|---|---|---|---|
| Airtable | `pat….` | `AIRTABLE_API_KEY` | ✓ |
| Anthropic | `sk-ant-` | `ANTHROPIC_API_KEY` | ✓ |
| Apify | `apify_api_` | `APIFY_TOKEN` | ✓ account |
| Asana | – | `ASANA_ACCESS_TOKEN` | ✓ |
| AssemblyAI | – | `ASSEMBLYAI_API_KEY` | ✓ |
| Baseten | `b10_` | `BASETEN_API_KEY` | ✓ |
| Brevo | `xkeysib-` | `BREVO_API_KEY` | ✓ |
| Browserbase | `bb_live_` | `BROWSERBASE_API_KEY` | ✓ |
| Buildkite | `bkua_` | `BUILDKITE_API_TOKEN` | ✓ expiry |
| Cartesia | `sk_car_` | `CARTESIA_API_KEY` | ✓ |
| Cerebras | `csk-` | `CEREBRAS_API_KEY` | ✓ |
| CircleCI | `CCIPAT_` | `CIRCLE_TOKEN` | ✓ account |
| ClickUp | `pk_` and a number | `CLICKUP_API_KEY` | ✓ account |
| Cloudflare | `cfut_`, `cfat_` | `CLOUDFLARE_API_TOKEN` | ✓ expiry (user tokens) |
| Cohere | – | `CO_API_KEY` | ✓ |
| Deepgram | – | `DEEPGRAM_API_KEY` | ✓ |
| DeepInfra | – | `DEEPINFRA_API_KEY` | ✓ |
| DeepSeek | – | `DEEPSEEK_API_KEY` | ✓ balance |
| DigitalOcean | `dop_v1_`, `doo_v1_` | `DIGITALOCEAN_TOKEN` | ✓ |
| Discord | – | `DISCORD_TOKEN` | ✓ account |
| Doppler | `dp.pt.`, `dp.st.`… | `DOPPLER_TOKEN` | ✓ |
| E2B | `e2b_` | `E2B_API_KEY` | ✓ |
| ElevenLabs | – | `ELEVENLABS_API_KEY` | ✓ credits left |
| Exa | – | `EXA_API_KEY` | ✓ |
| fal | – | `FAL_KEY` | ✓ |
| Featherless | – | `FEATHERLESS_API_KEY` | ✓ |
| Figma | `figd_` | `FIGMA_API_KEY` | ✓ |
| Firecrawl | `fc-` | `FIRECRAWL_API_KEY` | ✓ credits left |
| Fireworks | `fw_` | `FIREWORKS_API_KEY` | ✓ |
| Gemini | `AIza`, `AQ.` | `GEMINI_API_KEY` | ✓ |
| GitHub | `ghp_`, `gho_`, `github_pat_` | `GITHUB_TOKEN` | ✓ account, expiry |
| Groq | `gsk_` | `GROQ_API_KEY` | ✓ |
| Heroku | `HRKU-` | `HEROKU_API_KEY` | ✓ |
| Hetzner | – | `HCLOUD_TOKEN` | ✓ |
| HuggingFace | `hf_` | `HF_TOKEN` | ✓ account, expiry |
| Kilo | `kilo_pat_`, `kilo_bot_` | `KILO_API_KEY` | ✓ |
| Lambda | – | `LAMBDA_API_KEY` | ✓ |
| Linear | `lin_api_` | `LINEAR_API_KEY` | ✓ |
| Linkup | – | `LINKUP_API_KEY` | ✓ credits left |
| Linode | – | `LINODE_TOKEN` | ✓ account |
| MiniMax | – | `MINIMAX_API_KEY` | ✓ |
| Mistral | – | `MISTRAL_API_KEY` | ✓ |
| Moonshot (Kimi) | – | `MOONSHOT_API_KEY` | ✓ balance |
| Nebius | – | `NEBIUS_API_KEY` | ✓ |
| Neon | `napi_` | `NEON_API_KEY` | ✓ |
| Netlify | `nfp_` | `NETLIFY_AUTH_TOKEN` | ✓ |
| Notion | `ntn_` | `NOTION_TOKEN` | ✓ |
| Novita | – | `NOVITA_API_KEY` | ✓ balance |
| npm | `npm_` | `NPM_TOKEN` | ✓ account |
| NVIDIA | `nvapi-` | `NVIDIA_API_KEY` | ✓ |
| OpenAI | `sk-proj-`, `sk-svcacct-`, `sk-admin-` | `OPENAI_API_KEY` | ✓ |
| OpenRouter | `sk-or-` | `OPENROUTER_API_KEY` | ✓ credit left, expiry |
| Perplexity | `pplx-` | `PERPLEXITY_API_KEY` | ✓ |
| Pinecone | `pcsk_` | `PINECONE_API_KEY` | ✓ |
| Poe | – | `POE_API_KEY` | ✓ points left |
| Postman | `PMAK-` | `POSTMAN_API_KEY` | ✓ |
| Render | `rnd_` | `RENDER_API_KEY` | ✓ |
| Replicate | `r8_` | `REPLICATE_API_TOKEN` | ✓ account |
| Requesty | `rqsty-sk-` | `REQUESTY_API_KEY` | ✓ |
| Resend | – | `RESEND_API_KEY` | ✓ |
| Runway | `key_` and 128 hex digits | `RUNWAYML_API_SECRET` | ✓ credits left |
| SendGrid | `SG.` | `SENDGRID_API_KEY` | ✓ |
| Sentry | `sntryu_` | `SENTRY_AUTH_TOKEN` | ✓ |
| Slack | `xoxb-`, `xoxp-`… | `SLACK_BOT_TOKEN` | ✓ account |
| Stability | – | `STABILITY_API_KEY` | ✓ credits left |
| Stripe | `sk_live_`, `rk_live_`, `sk_test_`… | `STRIPE_SECRET_KEY` | ✓ |
| Supabase | `sbp_` | `SUPABASE_ACCESS_TOKEN` | ✓ |
| Tailscale | `tskey-api-` | `TAILSCALE_API_KEY` | ✓ |
| Tavily | `tvly-` | `TAVILY_API_KEY` | ✓ credits left |
| Terraform | `….atlasv1.` | `TF_TOKEN_app_terraform_io` | ✓ account |
| Todoist | – | `TODOIST_API_TOKEN` | ✓ |
| Together | – | `TOGETHER_API_KEY` | ✓ |
| TokenRouter | – | `TOKENROUTER_API_KEY` | ✓ credit left, expiry |
| Vast | – | `VAST_API_KEY` | ✓ |
| Venice | `VENICE_INFERENCE_KEY_`… | `VENICE_API_KEY` | ✓ credit left, expiry |
| Vercel | – | `VERCEL_TOKEN` | ✓ expiry |
| Vercel-AI-Gateway | `vck_` | `AI_GATEWAY_API_KEY` | ✓ credit left |
| Voyage | `pa-` | `VOYAGE_API_KEY` | ✓ |
| Vultr | – | `VULTR_API_KEY` | ✓ |
| WandB | – | `WANDB_API_KEY` | ✓ account |
| xAI | `xai-` | `XAI_API_KEY` | ✓ |

A bare `sk-` identifies nothing (OpenAI's older keys, DeepSeek and others all
use it), so for those `keys` asks rather than guesses.

Few providers tell a key more than whether it works. The credit left and the
expiry date show where the table says so; OpenAI, Anthropic, xAI and others give
those only to an admin key, or only on their site.

- A key with limited permissions (ElevenLabs, OpenAI, Stripe, DigitalOcean,
  Resend…) checks as working when the provider says it knows the key but won't
  let it look.
- NVIDIA and TokenRouter document no call that tells a good key from a bad one.
  The ones used are their own but undocumented, so they may change.
- Kilo's older keys, the 30-day ones it now calls legacy, can't be checked: Kilo
  doesn't say when one is bad. Make a personal access token instead.
- Brevo and Vultr can refuse a key that works because of your IP address; `keys`
  then says so, and doesn't call the key bad.
- Sentry's organization tokens (`sntrys_`) and CircleCI's project tokens
  (`CCIPRJ_`) can't be checked, only personal ones.
- Not checked: Modal, whose tokens only work through its own program, and GitLab,
  since `keys` can't tell whether a token is for gitlab.com or for your company's
  own server.

## Where keys keeps things

| What | Where | Secret? |
|---|---|---|
| Keys, by default | GNOME Keyring's default keyring, one item per key, schema `dev.keypaa.keys`; Seahorse (`sudo pacman -S seahorse`) shows them as "API key: NAME (Provider)" | Yes, [encrypted only if it has a password](#is-your-keyring-encrypted) |
| Keys, after `keys encrypt` | GNOME Keyring's “API keys” keyring, `~/.local/share/keyrings/API_keys.keyring` | Yes, encrypted |
| Keys, after `keys encrypt --vault` | `~/.local/share/keys/vault`, and its last version, `vault.bak`, beside it | Yes, encrypted |
| The vault's key while it's unlocked | half in the kernel's keyring, half in `$XDG_RUNTIME_DIR/keys-vault-…`; the second goes when your last session ends, and one half alone opens nothing | Yes, in halves |
| Last check results | `~/.local/state/keys/checks.json` | No: names, statuses, dates, the account's name or credit left |
| Reminders already sent | `~/.local/state/keys/reminded.json` | No |
| Old keys still to delete, keys a year old | `~/.local/state/keys/rotated.json` | No: names, masked hints, dates |
| Which vault was used last | `~/.local/state/keys/vault-seen.json` | No: how many times it was saved |
| Your vault's backups | `keys-backup-DATE.vault`, in the folder you gave | Yes, encrypted |
| When and where the last backup was made | `~/.local/state/keys/backup.json` | No |
| Vaults and keyrings set aside | `vault.old-1`, `vault.damaged-1`, `forgotten-1.keyring`…, beside the vault | Yes, encrypted |
| What's going on: a key being saved, a move, a request to unlock | `keys-saving`, `keys-moving`, `keys-asked` and `keys-unlocked` in `$XDG_RUNTIME_DIR`: empty files, gone at logout | No |
| What the password window is started from | `$XDG_RUNTIME_DIR/keys-window/`: links to its files and to Omarchy's style | No |
| A new password on its way from the window | `$XDG_RUNTIME_DIR/keys-new-password`, a socket, only while you're asked for one | In passing |
| Locks, so two commands don't write at once | `vault.lock`, `reminded.json.lock`…, empty files beside what they protect | No |
| What used your keys | `~/.local/state/keys/log.jsonl`, `0600` | No: names, programs, folders, times |
| Questions about keys that ask first | `$XDG_RUNTIME_DIR/keys-ask/`, gone at logout | No: key names |
| The commit hook | `.git/hooks/pre-commit`, in repos where you installed it | No |
| Reminders on or off, the log on or off, when to lock | `~/.config/keys/config.json` | No |
| Your yes to saving in an unencrypted keyring | `~/.local/state/keys/plaintext-accepted` | No |
| Reminder timer | `~/.config/systemd/user/keys-remind.{service,timer}` | No |
| A repo's key names | `.keys` at the repo root, committed | No |
| A `.env` you asked for | where `keys env` wrote it, `0600` | Yes |

## Is your keyring encrypted?

```bash
keys doctor
```

GNOME Keyring encrypts a keyring with its password. When the password is
empty, it doesn't encrypt at all: the file is readable text, with each secret
on a line of its own. Omarchy creates the default keyring that way
(`install/user/default-keyring.sh`), so that logging in automatically never
stops to ask for a password. Unless you changed it, your keys, and whatever
other apps keep in that keyring, are in
`~/.local/share/keyrings/Default_keyring.keyring` in plain text.

`keys doctor` tells you which kind you have. `install.sh`, the panel and
`keys add` warn you too, before a key goes in; in a terminal, `keys add` asks
once and remembers a yes.

**What still protects the file:** its permissions (only your user can read
it), and your disk encryption, if you have it, while the computer is off.
**What doesn't:** any program running as you can read it, a sandboxed one
with access to your home folder included, and so can whoever gets a backup or
a copy of your home folder.

### Encrypt your keys

```bash
keys encrypt --dry-run    # what would move
keys encrypt
```

It makes a second keyring, “API keys”, with a password you choose in a
window like Omarchy's own, and moves your keys into it. Nothing else changes:
same names, same commands, same panel. Other apps' passwords stay where they are,
and those apps won't ask for anything new.

- **Once per session**, the first time you use a key, you type that password.
  Nobody can recover it: forget it, and you make new keys at the providers.
- **Nothing is lost on the way.** Every key is copied, read back and compared
  before any original is removed. If it's interrupted, both copies are there
  and running it again finishes the move.
- **A weak password is refused**: blank (it would mean no encryption), under 15
  characters, or one of the obvious kinds. Four or five unrelated words do well.
  Omarchy's window shows how far along you are; without it, GNOME asks, and only
  refuses a blank one.
- **Old copies** may survive in backups, snapshots and free disk space. If one
  of those worries you, make new keys at the providers.

It protects the file, not an open keyring: once unlocked, any program running
as you can ask for the keys, as with every keyring.

Don't edit or delete the old keyring file yourself, or take lines out of it:
the keyring service owns it, and other apps' passwords are in it.

### When the keyring is locked

The bar icon is a lock instead of a key, and `keys` says so rather than showing
an empty list. Type the password from:

- **the bar**: click the lock, or use the panel's hotkey;
- **a terminal**: `keys unlock`, or just use a key and it asks.

A script, or an agent `keys` recognises (Claude Code, Codex, Cursor, Gemini CLI,
OpenCode, Pi), that needs a key can't open the password window. It gets an error
telling it to wait, and you get a notification: click it to type the password.
It stays for 30 seconds, and retrying never piles up more. If you weren't
expecting it, ignore it: nothing was given. Expiry reminders and the bar mark
wait until you've unlocked it. A script that runs `keys unlock` itself, or an
agent `keys` doesn't recognise, can open it; the window still only takes a
password from the keyboard.

To lock your keys again, press the lock in the panel (or Ctrl+L there), or run
`keys lock`. `keys lock --with-screen on` locks them whenever your screen does.

### A vault instead of GNOME Keyring

**New, and its design has had no outside review yet.** `keys` can keep your
keys in one encrypted file of its own:

```bash
keys encrypt --vault --dry-run   # what would move
keys encrypt --vault --keep      # try it: the originals stay in GNOME Keyring
keys encrypt --vault             # move, or finish the move
keys encrypt --gnome             # changed your mind: back to GNOME Keyring
```

- **You get a recovery code** to write down, then choose a password. Either one
  opens the vault; if you lose both, nobody can. Forgot the password? `keys
  password --forgot` takes the code and lets you choose a new one.
- **Nothing in it can be read while it's locked**, names and projects included.
  What shows is how many keys there are, roughly how long each one is, and
  roughly how much their names and details take. (`keys check` and the reminders
  keep names, dates and the provider's answer outside it, in
  `~/.local/state/keys`.)
- **It locks by itself** once no key was used for 4 hours, the computer's sleep
  included. `keys lock --after 30m` (or `2d`, or `never`) changes that. Listing
  your keys doesn't count as using one.
- **No service to crash**, and none to run: while it's unlocked, the kernel
  holds the key to it until it locks, or your last session ends (an open ssh
  session counts, and a user set to linger never logs out).
- **Changing the password** (`keys password`) also changes the recovery code,
  and encrypts everything again. A copy of the vault from before still opens
  with the password of its time: if one leaked, make new API keys.
- **You can go back.** `keys encrypt --gnome` copies every key into GNOME
  Keyring's encrypted keyring, changes made since included, and reads each one
  back before it stops using the vault. That file stays beside, encrypted, as
  `vault.old-1` (and `vault.old-1.bak`), until you delete it.
- **If the file is damaged**, `keys` says so. `keys repair` goes back to the
  last version, or saves what can still be read.
- **If an older copy takes its place** (a backup, a synced folder, or someone
  else), `keys` stops using it and says so. `keys repair` goes back to the newer
  one if it's still there, or keeps the copy if you put it there yourself. What
  `keys` compares it with is a small note in `~/.local/state/keys`: someone who
  can change all your files can change that too.
- **If your password suddenly fails**, don't try an older one: whoever put an old
  copy back may know that password, and could read what you save next. Run `keys
  repair` with your current password.

#### Back it up

The vault and its last version are on the same disk. To have a copy elsewhere:

```bash
keys backup /run/media/$USER/STICK   # a USB stick, another disk, a synced folder
keys backup                          # later: the same place again
```

- **It's checked**: every key in it opens, and what was written is read back. A
  damaged vault isn't copied.
- **It's encrypted**, with the password and recovery code of that day. After
  `keys password`, make a new one, and delete the copies the old password opens.
- **Nothing there is lost**: each day has its own file, and another vault's file
  is never replaced. Old copies are yours to delete.
- **You're reminded** when the last copy is 30 days old and your keys changed
  since. `keys remind off` stops that too.

To get your keys back, or bring them to a new computer: `keys encrypt --vault`
there, then `keys import` with the copy's path. It asks for the copy's password
or recovery code, and only ever adds keys.

It uses [libsodium](https://doc.libsodium.org/): Argon2id for the password,
XChaCha20-Poly1305 for the rest. [The design](docs/vault.md), and [its known
limits](docs/vault-review.md#known-limits).

### Back up, restore, change computers

| Your keys are in | Back up | On the other computer |
|---|---|---|
| a vault | copy `~/.local/share/keys/vault`; it's encrypted | `keys import path/to/that/vault`, and type its password or recovery code |
| the “API keys” keyring | copy `~/.local/share/keyrings/API_keys.keyring`; it's encrypted | put it in the same folder, then log out and in. Only if there is no `API_keys.keyring` there yet: it would replace those keys |
| the desktop's default keyring | don't: on Omarchy it's plain text. `keys encrypt` first | |

`keys import` of a vault only adds. A key you already have isn't added twice,
and one with the same name but another value comes in as `name-2`. It also
brings back keys from `vault.old-1`, or from the vault of another computer.

### Forgotten passwords

| Forgotten | What to do |
|---|---|
| The vault's password | `keys password --forgot`, with the recovery code |
| That and the recovery code | `keys encrypt --gnome` if it's still unlocked right now. Else `keys password --start-over` |
| The “API keys” keyring's password | `keys encrypt --vault` if it's still unlocked right now. Else `keys password --start-over gnome` |

Starting over loses the keys, as nobody can open them: make new ones at the
providers. The file is only set aside, still encrypted, in case you find the
password.

## Security model

- **At rest**, secrets are in GNOME Keyring, which encrypts them if your keyring
  has a password. **Omarchy's default keyring has none, so there they are plain
  text on disk** until you run `keys encrypt`: see
  [Is your keyring encrypted?](#is-your-keyring-encrypted). Or they're in your
  vault, which is always encrypted.
- **Names and details** (provider, projects, variable, dates, the masked hint)
  aren't treated as secret: `list`, completion and the panel show them without
  opening any key. A locked vault hides them. An encrypted GNOME keyring leaves
  a plain MD5 of each in its file, enough to confirm a guess.
- **In transit**, a secret moves through pipes, your session's D-Bus (to and from
  GNOME Keyring) or a command's environment, never its arguments (which any
  program can read in `ps`). `keys` itself never prints a key. The vault's
  recovery code is shown once, to a person at a terminal.
- **On the clipboard**, copies are marked sensitive (`wl-copy --sensitive`),
  so clipboard managers, including Omarchy's history, skip them. After 30s
  the key leaves the clipboard and what you had before comes back, unless
  you have copied something since, which is left alone. If the holder is
  stopped early, it clears the clipboard first. If it's killed outright, the
  kernel stops `wl-copy` with it.
- **In the clipboard history**, a key you copied from a web page was
  recorded. Saving it with `keys add -c` (or the panel) removes those exact
  copies from Omarchy's history, through the shell's IPC socket so the key
  never appears in a command line. Entries that merely contain the key, and
  everything else, are kept. When `keys` can't be sure the manager lists the
  history the same way it does, it removes nothing, and tells you to delete
  the key by hand.
- **In a child's environment** (`keys run`), the secrets are visible to that
  process and its children, and to your own user through
  `/proc/PID/environ`, as with any environment variable. What the command
  prints is only filtered with `--mask`: otherwise, a key it prints is on your
  screen, in your log or in your agent's context.
- **In a crash dump**: Linux saves a crashed program's memory to disk. `keys`,
  its password window and the `wl-copy` it starts are left out of that, and your
  other programs can't read `keys`' memory. A program started with `keys run`
  isn't covered.
- **In a `.env`**, they are on disk, readable by you only. Prefer `keys run`
  where the tool allows it.
- **On a scan**, `keys scan` decrypts every saved key to look for it in your
  files, in memory only; it prints masked hints and writes nothing.
- **On the network**, a key goes only to its own provider's fixed endpoint,
  and only when you run `keys check` or `keys rotate`, or test it in the panel (see
  [Check a key with its provider](#check-a-key-with-its-provider)). Nothing else in
  `keys` opens a connection.
- **Against your own processes**, including coding agents, there is no wall:
  while your keyring is unlocked, anything running as you can read it. `keys`
  prevents accidents (keys in files, git, logs, chat), not a determined program.

## Development

```bash
python3 -m unittest discover -s tests   # CLI, .env, git guard, .keys, check, reminders, doctor, leaks
node tests/test_model.js                # the panel's search and parsing
```

The Python tests use an in-memory keyring, a fake network and a throwaway
state folder, and never touch your keys, the network or your settings. One
file, `tests/test_keyring_integration.py`, starts a real
`gnome-keyring-daemon` with fake keys, on a private D-Bus and home, with and
without a password; the vault's and the password window's tests use one too.
CI runs them on every push, but for those that need Omarchy itself (the
password window, on an invisible desktop). [AGENTS.md](AGENTS.md) has the layout
of the code and the rules a change must keep.

`tests/test_leaks.py` saves a canary secret, runs the commands (error paths
included; the vault's have the same check in their own tests), records every
process they start, and fails if any 8-character piece of the secret appears
in output, in a process's argv, or in a file other than the `.env` it was asked
to write.

If you cloned the repo yourself, the plugin folder is a link to your clone.
Either way, saving a QML file doesn't reload the bar: run `omarchy restart shell`
after editing one.

See [CHANGELOG.md](CHANGELOG.md) for releases and [ROADMAP.md](ROADMAP.md)
for what's next.

## License

MIT
