# keys

[![test](https://github.com/keypaa/omarchy-keys/actions/workflows/test.yml/badge.svg)](https://github.com/keypaa/omarchy-keys/actions/workflows/test.yml)

**Your API keys, one keystroke away, and never in a plaintext file.**

![The keys panel in Omarchy's bar: seven keys with their providers, projects, credit left and a key expiring in 5 days](docs/panel.png)

An API key manager for [Omarchy](https://omarchy.org): a bar panel, a CLI
called `keys`, and a skill for coding agents. The repo is `omarchy-keys`;
everything inside it, the command included, is just `keys`.

Most providers show an API key once, at creation. Copy it, press Ctrl+V in
the panel (or run `keys add -c`), and `keys` saves it in GNOME Keyring,
recognising the provider. From then on it is:

- **copied** from a bar panel on Omarchy: Super+Ctrl+Alt+K, type a few
  letters, Enter. 30 seconds later the key leaves the clipboard, and what
  you had copied before is back;
- **injected** into a command: `keys run inkling -- python train.py`;
- **written** into a `.env` when a tool insists on one, `0600` and never
  where git would commit it;
- **used by coding agents** without them ever seeing it (`keys skill install`);
- **checked** with its own provider when you ask (`keys check`), with the
  credit left where the provider says;
- **remembered**: a notification a week before a key expires (`keys remind off`
  if you'd rather not).

```console
$ keys list
NAME        PROVIDER     PROJECTS           VAR                 HINT      EXPIRES
hf-main     HuggingFace  detector, inkling  HF_TOKEN            hf_…9k2c
openrouter  OpenRouter   inkling            OPENROUTER_API_KEY  sk-…a3f2  2027-06-30

$ keys run inkling -- python train.py
keys: HF_TOKEN, OPENROUTER_API_KEY -> python
```

## Install

Requires Python 3 with libsecret bindings (`python-gobject`), a running
Secret Service (GNOME Keyring, which Omarchy starts at login), and
`wl-clipboard`. The bar panel needs Omarchy.

```bash
git clone https://github.com/keypaa/omarchy-keys ~/Work/keys
cd ~/Work/keys && ./install.sh
omarchy bar put keypaa.keys --section right
```

`install.sh` checks the dependencies and links the CLI into `~/.local/bin`,
the plugin into `~/.config/omarchy/plugins/keypaa.keys` and the bash
completion into place. Everything links into the checkout, so `git pull`
updates it all. `./install.sh --uninstall` removes the links; your keys stay
in the keyring.

For the hotkey, add to `~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + CTRL + ALT + K", "API keys", { panel = "keypaa.keys" })
-- optional: save the key you just copied, in one keystroke
o.bind("SUPER + CTRL + ALT + SHIFT + K", "Save copied API key", "omarchy-shell keypaa.keys add")
```

Then check the whole setup, and again after each Omarchy update:

```bash
keys doctor
```

It checks the keyring (reachable, locked or not, expired keys), the
clipboard tools, the parts of Omarchy keys relies on (the shell's IPC socket
and the clipboard manager's methods it calls to clean the history), the
install, the panel, the agent skill, and the current repo's `.keys`. Each
problem comes with its fix. It reads no secret and changes nothing; `--json`
for scripts, and it exits 1 when something is broken.

## Save and copy keys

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
keys add openrouter --provider OpenRouter --project inkling --expires 2027-06-30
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
  which [reminders](#is-it-still-good) notify you of.

`keys edit` changes any of these, or renames the key, without touching the
secret.

### The bar panel

Click the key icon or press Super+Ctrl+Alt+K, then type to fuzzy-search by
name, provider, project or variable. ↑/↓ (or Ctrl+J/K) choose, Enter copies,
Ctrl+T tests the selected key with its provider (see `keys check`), Esc
clears the search and then closes. A key expiring within two weeks says so;
one its provider refused at the last check is marked invalid, and one it
accepted shows a ✓ with what the provider said (credit left, account).

To add a key you've just copied on a provider's site, press Ctrl+V in the
panel or click + (it adds a new key; the selected one isn't touched). The panel shows the key as it will be listed (name,
provider, variable, masked hint); type projects if you like, then Enter. The
key then leaves the clipboard and its history, as with `keys add -c`.
Paste never reaches the search line, so a key can't land there in plain text.

The panel never sees a secret: it lists keys through `keys list --json`,
copies through `keys copy`, asks `keys _sniff` only for the provider and
masked hint of what's on the clipboard, and saves through
`keys add --from-clipboard`, which reads the clipboard itself.

## Is it still good?

```console
$ keys check
– exa        no key check for Exa
✓ firecrawl  works, 1,007 credits left
✓ hf-main    works, as keypaa
✗ groq-old   api.groq.com refused it (HTTP 401)
```

`keys check [NAME…]` asks each key's own provider whether the key still
works, and shows what the provider adds: credit left (OpenRouter, Firecrawl,
DeepSeek), the account (Hugging Face, GitHub, Replicate), and for GitHub
tokens the expiry date, with the command to record it. It exits 1 when a key
was refused. It is the only command that uses the network, and only when you
run it (or press Ctrl+T in the panel): nothing checks in the background.

Sending a key somewhere is exactly what `keys` otherwise never does, so
`check` is strict about where:

- **Fixed endpoints.** Each provider's host and path are constants in
  [`keyslib/check.py`](keyslib/check.py); `keys check --providers` lists them.
  No setting, `.keys` file, environment variable or server answer can change
  where a key goes. Providers that aren't in the list (Exa, Tavily, …) are
  reported as "no key check", and their keys are never read.
- **Only to its own provider.** The key must carry its provider's prefix
  (`sk-or-` for OpenRouter, `fc-` for Firecrawl, …), and must not carry
  another provider's. A key filed under the wrong provider is refused, not
  sent.
- **One host, TLS, no detours.** The request goes straight to that host over
  HTTPS with certificate and hostname checks, ignores proxy variables, and
  never follows a redirect (which would carry the key's header elsewhere).
- **Nothing echoed.** Answers are capped at 64 KB and 10 s, and only numbers
  and a validated account name are read from them; no response text is
  printed, so an error page that echoes the key can't put it on screen.

Expiry reminders need no network at all: a systemd user timer runs
`keys remind now` once a day, reads only the stored expiry dates, and sends
a notification a week before a key expires, on the day, and once it has
(each once). `install.sh` turns them on;

```bash
keys remind off      # stop the timer and the notifications
keys remind on       # back on
keys remind          # are they on, and which keys expire when
```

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
itself with the command (exec): no process stays behind holding secrets, and
the exit status is the command's own. A variable you already have set is
replaced, and `keys` says so.

Keep a key out of the command's own arguments: anything there is readable by
every process (`ps`). `keys run` warns when a `sh -c` script would put one in
the arguments of curl, wget and the like. For curl, send the header on stdin.
`printf` is built into the shell, so it starts no process:

```bash
keys run --key firecrawl -- sh -c \
  'printf "Authorization: Bearer %s\n" "$FIRECRAWL_API_KEY" | curl -s -H @- https://api.firecrawl.dev/v2/...'
```

## Write a .env

```bash
keys env inkling                  # merge into ./.env
keys env inkling -o api/.env      # elsewhere
keys env inkling --remove         # take the project's variables back out
```

The rest of an existing `.env` is left alone (other variables, comments,
order, `export` prefixes). The file is written atomically and always `0600`.
If git would commit it, `keys env` refuses: `--add-gitignore` ignores it
first, and `--force` writes anyway. A `.env` git already tracks is refused
even with `--add-gitignore`, since ignoring it wouldn't untrack it.

## What can I use here?

```bash
keys vars             # in a repo with .keys: its variables; elsewhere: every key's
keys vars inkling     # a project's
keys vars --json      # for scripts and agents
keys projects         # every project, its keys and variables
```

None of these reads a secret.

## Project files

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
suspicion. The search stops at the top of the git repository, and skips
folders other users can write to, such as `/tmp`. A symlinked `.keys` is
refused, and `keys init` never writes through one. Variables the system or an
interpreter reads are refused too: `PATH`, `LD_*`, `PYTHON*`, `NODE_OPTIONS`,
`GIT_*` and the like. Many of them print a value they can't use, which would
put the whole key on screen. Still, a `.keys` decides which of your keys a
command gets, so check one you didn't write with `keys run --dry-run`.

`keys init` won't write `~/.keys`: it would give its keys to every command run
under your home folder outside a repo. Use `keys run --key` instead, or pass
`-o ~/.keys` if you really want one. `keys doctor` warns about an existing one.

## Coding agents

Agents need two things: to know a key exists and what it's called, and a way
to use it without seeing it. `keys` ships an [Agent Skill](skill/keys/SKILL.md)
that teaches them both: discover with `keys vars`, wire a repo with `keys init`,
run with `keys run -- …`, never print a value, and never ask you to paste a
key into the chat. When a key is missing, the agent asks you to save it with
`keys add -c` instead.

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

The skill keeps an honest agent from leaking keys by accident. It can't stop
one that has a shell as you and means to read them (see below).

## Security model

- **At rest**, secrets are only in GNOME Keyring, encrypted with your login
  password. Item attributes (name, provider, projects, variable, dates, the
  masked hint) are not secret, so `list`, `edit`, completion and the panel
  never decrypt anything.
- **In transit**, a secret moves through pipes or exec's environment, never
  argv (which any user can read in `ps`). No command prints one.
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
  `/proc/PID/environ`, as with any environment variable.
- **In a `.env`**, they are on disk, readable by you only. Prefer `keys run`
  where the tool allows it.
- **On the network**, a key goes only to its own provider's fixed endpoint,
  and only when you run `keys check` or press Ctrl+T in the panel (see
  [Is it still good?](#is-it-still-good)). Nothing else in `keys` opens a
  connection.
- **Against your own processes**, including coding agents, there is no wall:
  anything running as you can ask the keyring. `keys` prevents accidents
  (keys in files, git, logs, chat), not a determined program.

## Development

```bash
python3 -m unittest discover -s tests   # CLI, .env, git guard, .keys, completion, doctor, leaks
node tests/test_model.js                # the panel's search and parsing
```

The Python tests use an in-memory keyring and never touch yours. CI runs both
on every push.

`tests/test_leaks.py` saves a canary secret, runs every command (error paths
included), records every process they start, and fails if any 8-character
piece of the secret appears in output, in a process's argv, or in a file
other than the `.env` it was asked to write.

```
bin/keys              launcher
keyslib/              the CLI. cli (arguments and dispatch) calls the commands
                      in cmd_keys (add, list, copy, edit, rm), cmd_projects
                      (run, env, vars, projects, init), cmd_health (check,
                      remind) and cmd_tools (skill, doctor). Under them:
                      model, store (libsecret), clipboard, sysclip, omarchy
                      (shell IPC), inject, dotenv, gitguard, projectfile,
                      detect, check (the only network code), remind, skill,
                      doctor
docs/panel.png        the README screenshot (demo keys, not real ones)
skill/keys/SKILL.md   the agent skill
Panel.qml, Model.js   the Omarchy bar plugin (manifest.json, i18n/)
completions/          bash completion
install.sh            setup and teardown
```

The plugin folder is a symlink into this repo, and saving a QML file doesn't
hot-reload the bar through it. After editing the QML, run `omarchy restart
shell`.

See [CHANGELOG.md](CHANGELOG.md) for releases and [ROADMAP.md](ROADMAP.md)
for what's next.

## License

MIT
