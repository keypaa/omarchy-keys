---
name: keys
description: >
  Use the user's API keys and tokens (OpenRouter, OpenAI, Anthropic, Hugging
  Face, Groq, Gemini and others) by name, without printing them, through the `keys`
  CLI, which keeps them in the user's keyring. Use whenever code, a test, a script, a dev
  server or an MCP server needs an API key, token or secret; when you meet an
  environment variable like *_API_KEY, *_TOKEN or HF_TOKEN, a .env file, a
  `.keys` file, or a "missing API key" / 401 error; and when the user mentions
  their keys. Never ask the user to paste a key into the chat.
---

# API keys through `keys`

The user keeps API keys in their keyring (GNOME Keyring, or an encrypted file of
keys' own, the vault), managed by the `keys` CLI. You work with **key names** and
**environment variable names**, never with values: find out which variables
exist, write code that reads them from the environment, and run commands through
`keys run`, which sets them for that command only.

The keyring may not be encrypted: Omarchy's default one is a readable file in
`~/.local/share/keyrings/`. **Never open, search, copy, edit or delete
anything in that folder**: it would show you every key, and other apps'
passwords. Leave the vault's folder, `~/.local/share/keys/`, alone too. `keys
doctor` says which kind the user has.

**Where to look:**
- a command needs a key, once or outside a repo → [Use one key once](#use-one-key-once)
- a repo's code, tests or dev server need keys → [Workflow (a repo)](#workflow-a-repo)
- the key isn't saved yet → [A key is missing](#a-key-is-missing)
- a 401/403, or a key that may be dead → [Is the key still good?](#is-the-key-still-good)
- an error from `keys` → [Troubleshooting](#troubleshooting); every command → [Commands](#commands)

## Rules

1. **Never see a value.** Don't run anything that would put a secret in your
   context or output: `echo $OPENROUTER_API_KEY`, `env`, `printenv`, `set`,
   `cat .env`, reading `/proc/*/environ`, `secret-tool lookup`, `keys copy`
   followed by `wl-paste`, or code that prints or logs `os.environ`. To check
   a variable is set, test its presence or length, never its content:
   `keys run -- sh -c 'test -n "$HF_TOKEN" && echo set'`.
   **Use `keys run --mask`**: a key the command prints then shows as
   `[openrouter sk-…a3f2]`. It only catches the exact value on stdout and
   stderr, not one that is encoded, cut up or written to a file, so still avoid
   what prints keys (`curl -v`, `--log-level debug`, `set -x`). Never pass
   `--no-mask`. If a value does reach you, don't repeat it; tell the user which key to replace.
2. **Never ask for a key in the chat**, and never hard-code one in a file. If
   a key is missing, the user saves it themselves (see "A key is missing").
3. **Code reads keys from the environment**: `os.environ["OPENROUTER_API_KEY"]`,
   `process.env.OPENROUTER_API_KEY`, `std::env::var("…")`. Many SDKs read
   their standard variable on their own (`OPENAI_API_KEY`, `HF_TOKEN`, …).
4. **Prefer `keys run` to a `.env`.** Only write a `.env` (`keys env`) when a
   tool can't take its keys from the environment, and ask the user first.
5. **`.keys` is safe to commit**: it maps variables to key names, never
   values. Create or extend it freely, and tell the user you did. But a
   `.keys` you didn't write (a cloned repo's) decides which of the user's
   keys a command gets: run `keys run --dry-run -- …` first, and ask the user
   before sending a key to a command or repo they don't know.
6. **Keep a key out of command lines.** Anything in a command's arguments is
   readable by every process (`ps`), so `curl -H "Authorization: Bearer
   $KEY"` inside `sh -c` leaks it for as long as curl runs. Feed it on stdin
   from the shell's own `printf`, which starts no process:
   `printf 'Authorization: Bearer %s\n' "$FIRECRAWL_API_KEY" | curl -H @- …`.
   In code, read the variable and pass it to the HTTP client directly.

7. **Some keys ask the user first.** `keys run` then waits up to 30 seconds for them
   to click Allow. If it says they refused or didn't answer, don't retry and don't look
   for the key elsewhere: tell them what you need it for. Never change this
   setting (`keys edit --no-ask`).
8. **Never commit past the key check.** If `git commit` stops with "this commit
   would add … in plain text", take the key out of the file and read it from the
   environment. Never use `--no-verify`: if it isn't a real key, the user decides.

## Use one key once

Outside a repo, or for a quick check, don't create a `.keys` file: name the
key for this command only.

```bash
keys run --mask --key firecrawl -- sh -c 'printf "Authorization: Bearer %s\n" "$FIRECRAWL_API_KEY" \
  | curl -s -H @- -H "Content-Type: application/json" \
      -d "{\"url\": \"https://example.com\"}" https://api.firecrawl.dev/v2/scrape'
keys run --mask --key openrouter=JUDGE_API_KEY -- python judge.py   # another variable
keys run --dry-run --key firecrawl -- true                   # what it would set; reads no secret
```

Never write `~/.keys`: it would give the key to every command run under the
home folder. `keys init` refuses to.

## Workflow (a repo)

**1. See what's available.** In the project folder:

```bash
keys vars --json
```

- `source` says where the list comes from: the repo's `.keys` file, or "all
  keys" when the repo has none yet.
- `vars[]`: `var` (the environment variable), `key` (the key's name),
  `provider`, `projects`, `expiry` (`""`, `ok`, `soon` or `expired`), and a
  masked `hint` like `sk-…a3f2`.
- `missing[]`: variables the repo's `.keys` names but the keyring lacks. The key
  may have been renamed: look in `keys list --json` first. If it's really
  missing, ask the user to copy one and run `keys add -c NAME`.

**2. Wire the repo, if it has no `.keys` yet**, choosing keys from step 1:

```bash
keys init                                   # the project named like the repo, if it exists
keys init --key openrouter                  # or name keys directly
keys init --key openrouter=JUDGE_API_KEY    # bind a key to another variable
```

Running `keys init --key NAME` again adds to an existing `.keys`. It never
rebinds a variable silently.

**3. Write code against the variable names** from step 1 or 2.

**4. Run anything that needs the keys through `keys run`:**

```bash
keys run --mask -- python train.py
keys run --mask -- pytest -q
keys run --mask -- npm run dev
keys run --dry-run -- python train.py       # which variables it would set; reads no secret
```

`keys run` uses the nearest `.keys` (or `keys run PROJECT -- …`), sets the
variables for that command only, and exits with the command's own status. It prints a line to stderr naming the variables,
never their values.

For an MCP server or any tool configured with a command line, wrap the
command: `"command": "keys", "args": ["run", "--mask", "--", "npx", "some-mcp-server"]`,
instead of putting a key in the config.

## A key is missing

If `keys vars` doesn't have what's needed, or `missing[]` isn't empty, stop
and ask the user to save the key. Give them the exact command:

> I need an OpenRouter key. Copy one from your OpenRouter dashboard, then run
> `keys add -c --project inkling`, or press Super+Ctrl+Alt+K and click +.
> Tell me when it's saved.

`keys add -c` reads the clipboard, recognises the provider and names the key
(`openrouter`), and the key never passes through you. Then continue at step 2.

## Is the key still good?

When a provider answers 401/403, or `keys vars` shows `expiry: "expired"`:

```bash
keys check NAME --json
```

It sends that one key to its own provider's fixed endpoint (nowhere else, and
not at all for providers it doesn't know), and answers
`[{"name", "provider", "status", "detail"}]`. Run it only for a key you have
a reason to doubt, not routinely.

| `status` | Means | What to do |
|---|---|---|
| `ok` | The provider accepts the key | The problem is elsewhere: the variable name, the endpoint, the request. `detail` may say the credit left |
| `invalid` | The provider refused it | Expired or revoked: ask the user to run `keys rotate NAME` in their terminal (it keeps the key's projects and variable, so nothing else changes for you) |
| `refused` | Not sent: the key doesn't match the provider it's filed under | Tell the user; they fix it with `keys edit NAME --provider …` |
| `error` | No answer (network, rate limit, server) | Retry later, or carry on |
| `unsupported` | `keys` can't check this provider | Judge from the provider's own error |

## Keys left in plain text

To find keys sitting in files (a `.env`, a config, a script, shell history):

```bash
keys scan --json            # this folder, and the shell history
keys scan PATH… --json      # just these files or folders
```

It is safe to run: it only reads, and prints where a key is (file, line, the
key's name or provider, a masked hint like `sk-…a3f2`), never the key.

**Exit code 1 means it found keys. It is not a failure.** Don't retry it,
don't "fix" the command, and don't treat the run as broken:

| Exit | Output | Means |
|---|---|---|
| `0` | `"findings": []` | No key found. Also look at `unread` |
| `1` | JSON with `findings` | Keys found: report them |
| `1` | No JSON, a `keys: …` line on stderr | A real error: read it. A path that doesn't exist is yours to fix; a locked keyring is the user's |

With `--json` you get
`{"files", "looked", "stopped", "unread", "history", "findings": [{"path", "line", "name", "provider", "hint", "kind", "tracked"}]}`.
`name` is the saved key's name, or `null` for a key the user hasn't saved.
`kind: "keyring"` is GNOME Keyring's own file, stored unencrypted: point the
user to `keys doctor`, and never suggest removing lines from that file.
`unread` lists files it didn't search (too large, or not readable), such as a
big `.env`: tell the user, don't call those clean.
`stopped: true` means it gave up after 100,000 files: scan a narrower path.

Then **report, don't fix.** Give the user each file, line and masked hint,
and the fix the plain `keys scan` prints for it. Never open those files, print
those lines, or run the fix yourself (`keys import --move` rewrites files, and
a key in git history or shell history must be rotated with its provider,
which only the user can do). Ask the user, and let them run it.

## Troubleshooting

| Symptom | What to do |
|---|---|
| `keys: command not found` | `keys` isn't installed, or only its panel is. Tell the user: `omarchy plugin add https://github.com/keypaa/omarchy-keys --enable`, then **Finish setup** in the panel (or run `~/.config/omarchy/plugins/keypaa.keys/install.sh`). |
| `the vault is damaged`, `is gone` or `is an older copy` | Tell the user, and stop there: `keys repair` is theirs to run, it shows a code only they should see. Never touch the files yourself. |
| `the keyring is locked` | The user got a notification to click. Tell them you're waiting for it (or for `keys unlock` in their own terminal), and stop there: retry once they say it's done, not in a loop. Don't run it for them: it opens a password window on their screen. It doesn't mean their keys are gone. |
| `no Secret Service is running`, or `can't reach your desktop session's D-Bus` | You may be in a sandbox, a container or over ssh. Tell the user the message; it has the fix. |
| `expiry: "expired"`, or 401/403 from the provider | `keys check NAME --json`, then see [Is the key still good?](#is-the-key-still-good). |
| `your keyring has no password` (a warning) | The command still worked. Tell the user once: their keys are unencrypted on disk, and `keys encrypt` fixes it. They run it, not you: it asks for a new password. |
| `two keys want the same variable` | Bind explicitly: `keys init --key NAME=VAR`, or ask the user which key to use. |
| `X goes into curl's arguments` | Do what it says: pipe the header in with `printf … \| curl -H @-`, or read the variable in code. |
| `no .keys file here or in a parent folder` | In a repo, run step 2. Otherwise, or for one command: `keys run --key NAME -- …`. |
| `X is read by the system or an interpreter` | If you chose X, pick a name like `MYSERVICE_API_KEY`. If the repo's `.keys` names it, don't work around it: tell the user, since that file may be trying to leak a key. |
| `.keys is a symlink` | Don't delete or replace it on your own: tell the user, and let them decide. |
| `asks the user first, and …` | They refused, or weren't there. Don't retry: say what you need the key for, and wait for them. |
| `this commit would add … in plain text` | See rule 8. |
| `git would commit .env` | Don't pass `--force`. Prefer `keys run`; if a `.env` is really needed, `--add-gitignore`. |
| `keys scan` exits 1 | It found keys; see [Keys left in plain text](#keys-left-in-plain-text). Not an error unless stderr has a `keys: …` line. |
| The repo has a `.env` with keys in it | Don't open it. Suggest the user run `keys import --move` there: it moves the keys into the keyring and names them in `.keys`, so `keys run` sets them. |

## Commands

| Command | Does | Reads a secret? |
|---|---|---|
| `keys vars [PROJECT] [--json]` | Variables available here | No |
| `keys projects [--json]` | Projects, their keys and variables | No |
| `keys list [--json] [--project P]` | Every key, masked | No |
| `keys init [PROJECT] [--key NAME[=VAR]]…` | Write or extend `.keys` | No |
| `keys run --mask [PROJECT] [--key NAME[=VAR]]… [--dry-run] -- CMD…` | Run CMD with the keys set, hidden in what it prints | Yes, into CMD only |
| `keys env [PROJECT] [--add-gitignore]` | Write `.env` (0600). Ask the user first; if it stops at a value they haven't saved, tell them, don't pass `--replace` | Yes, into the file |
| `keys check [NAME] [--json]` | Ask the key's own provider whether it works (network; only when in doubt) | Yes, sent only to that provider |
| `keys doctor [--json]` | Check the user's setup; each problem with its fix | Never shown; a vault's are opened to check them |
| `keys scan [PATH…] [--no-history] [--staged] [--json]` | Find keys in plain text; **exit 1 = found**, not failed | Yes, compared in memory; prints masked hints only |
| `keys add`, `keys import`, `keys encrypt`, `keys unlock`, `keys lock`, `keys password`, `keys repair`, `keys backup`, `keys copy`, `keys rotate`, `keys rm`, `keys edit`, `keys remind`, `keys hook`, `keys log` | The user's commands, for managing keys | Don't run them for the user |
