# Changelog

All notable changes to `keys`. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [3.14.0] - 2027-01-01

### Added

- **Kilo**: its keys (`kilo_pat_`, `kilo_bot_`) are recognised, checked by
  `keys check`, replaced by `keys rotate` and found by `keys scan`.
- **44 more providers**, each with its variable, its page for `keys rotate`, and a
  check. AI: Apify, Baseten, Browserbase, Cartesia, DeepInfra, E2B, fal,
  Featherless, Lambda, Linkup, MiniMax, Nebius, Novita, Poe, Requesty, Runway,
  Stability, Vast, Venice and Vercel's AI Gateway. Others: Airtable, Asana, Brevo,
  Buildkite, CircleCI, ClickUp, Discord, Doppler, Figma, Heroku, Hetzner, Linear,
  Linode, Neon, Netlify, npm, Postman, Render, Sentry, Supabase, Tailscale,
  Terraform, Todoist and Vultr. Where the provider tells it, the check shows the
  credit left, the account or the expiry date. They were only tried with bad keys:
  if one refuses a key that works, please open an issue.

### Changed

- Keys filed under one of these go by default in the variable it uses, such as
  `APIFY_TOKEN` instead of `APIFY_API_KEY`. A `.keys` file, or a variable you set
  yourself, isn't affected. To keep the old one: `keys edit NAME --var APIFY_API_KEY`.

### Fixed

- `keys run --mask`: after Ctrl+Z, a very quick `fg` could leave the command
  suspended until the next one.

## [3.13.0] - 2026-12-25

### Added

- **`keys rotate NAME`** replaces a key: it opens the provider's page, tests the new
  key before the old one goes, puts it in the `.env` files that had the old one,
  and checks that you deleted that one, or reminds you to. `keys rotate` alone
  lists the keys worth replacing: expired, refused, a year old, or unused.
- **`keys check` knows 17 more providers**: Exa, NVIDIA, Voyage, WandB, Cloudflare,
  Vercel, Stripe, Slack, DigitalOcean, SendGrid, Resend, Notion, Pinecone,
  Deepgram, AssemblyAI, Moonshot and TokenRouter. It also reads the expiry date from
  OpenRouter, Hugging Face, Cloudflare, Vercel and TokenRouter, which reminders then use.
  Exa, NVIDIA and TokenRouter were tried with keys that work, the others only with
  bad ones: if one refuses a key that works, please open an issue.

### Changed

- Keys filed under Stripe, Slack, Cloudflare, DigitalOcean, Vercel or Notion now go
  by default in the variable those providers use, such as `STRIPE_SECRET_KEY`
  instead of `STRIPE_API_KEY`. A `.keys` file, or a variable you set yourself,
  isn't affected. To keep the old one: `keys edit NAME --var STRIPE_API_KEY`.

### Fixed

- Gemini's new keys, which start with `AQ.`, are recognised, checked and found by
  `keys scan`. `keys check` refused to send them.
- A bad Gemini or xAI key is reported as refused, not as "answered HTTP 400".
- An OpenAI key that isn't allowed to list the models is no longer reported as
  refused.

## [3.12.0] - 2026-12-25

With what was planned as 3.11, which wasn't released by itself.

### Added

- **Say how long a key is valid, in the panel**: while adding it (↑ ↓), or later
  with Ctrl+E or the calendar on its row. Reminders need that date, and only
  the terminal could set it. `--expires` also takes `90d`, `6w`, `6m` and `1y`.
- **`keys hook install`**: in a git repo, a commit that would add a key stops.
  `keys scan --staged` is the check it runs.
- **Keys that ask first** (`keys edit NAME --ask`, or the shield in the panel): a
  program or an agent can use one only after you click Allow, for 10 minutes.
- **`keys log`**: which keys were used, when, and by what. Names only, on this
  computer; `keys log --off` stops it.
- **`keys backup FOLDER`**: an encrypted copy of your vault on a USB stick or
  another disk, checked to open, and a reminder when it gets old. `keys import`
  brings the keys back, on a new computer too.

### Security

- **The password window is a program of its own now**, and ends once you've typed
  the password. It was part of Omarchy's shell, which runs all day and kept the
  password in its memory: a crash report of the shell could have held it.
- **An older copy of the vault, put back in its place, is noticed**: `keys`
  stops using it and says so, instead of quietly giving a replaced key its old
  value. If your password changed since, it also tells you not to try the older
  one. `keys repair` goes back to the newer one, or keeps the copy if you put it
  there.

### Fixed

- `keys scan` said nothing was found when the keyring locked while it was
  looking. It now says it's locked.
- A key typed in the place of a command (`keys run -- sk-…`) was repeated on
  screen.
- In the panel, a project typed for one new key could also be given to the next.
- In the panel, the time a key has left could be cut off at the end of its row.
  It now comes right after the provider, and the selected key says so when it has
  no expiry date.
- A damaged vault said nothing while you listed or used its other keys: you
  learned of it at the next save, or from `keys doctor`. Now every command says
  so, and the panel too.
- `keys scan` and the commit hook skipped text in UTF-16 or UTF-32, which some
  Windows programs write.

## [3.10.0] - 2026-12-24

**Update if you run `keys` in repos that aren't yours**: one could run its code
inside `keys`. See Security.

### Added

- **`keys run --mask`** hides the keys a command prints: `[openrouter sk-…a3f2]`
  instead of the key. `KEYS_MASK=agent` does it whenever a coding agent runs
  `keys`, `KEYS_MASK=1` always. Against accidents: a key that is encoded or
  written to a file isn't hidden.

### Security

- With `PYTHONPATH=.` set, or a project's own `python3` first in `PATH`, a
  repo made for it could run its code inside `keys`, which holds your keys.
  `keys` now always uses the system's Python, and ignores `PYTHONPATH`. The
  programs it starts, like `git` and `wl-copy`, are still found through `PATH`.

### Changed

- `keys` starts faster: a third less time for `list` and `run`, half for Tab
  completion and the panel's checks.

### Fixed

- `keys run -- yes | head` printed an error instead of stopping quietly.
- `keys` crashed when started with its output closed (`>&-`).

## [3.9.0] - 2026-12-24

**Update if you use `keys scan`, `keys env` or `keys import --move`**: a repo
made for it could run a command on your computer, and a key could be lost. See
Security and Fixed.

### Added

- **`keys encrypt --vault`**: your keys in one encrypted file of keys' own,
  without GNOME Keyring. New, and not reviewed by anyone outside yet, so it's
  a choice, not the default; `--keep` leaves the originals where they are.
  While locked, not even the names of your keys can be read in it. It comes with a
  recovery code, `keys password` and `keys repair`, and `keys encrypt --gnome`
  brings your keys back to GNOME Keyring.
- **`keys lock`**, and a lock in the panel (Ctrl+L): lock your keys again
  without logging out. `keys lock --with-screen on` does it with your screen.
- **The vault locks by itself** once no key was used for 4 hours. Pick another
  time with `keys lock --after 30m` (or `2d`, or `never`).
- **A way on when a password is forgotten**: `keys password --start-over` sets
  aside a vault or an encrypted keyring nobody can open. Before, `keys` was
  stuck.
- **`keys import` takes a vault too**: a backup, or another computer's.
- **Reminders that found the keyring locked come once you unlock it.** Before,
  they were lost.

### Changed

- **`keys env` asks before replacing or removing a key you haven't saved**, and
  leaves a symlinked `.env` alone. In a script: `--replace`.
- `keys run` says which key goes in each variable, and warns when a repo's
  `.keys` puts one provider's key where another's belongs.
- Agents can't run `keys encrypt` or open the password window with `keys unlock`.
- **If you use a vault, run `keys encrypt --gnome` before going back to an older
  version**: v3.8.0 doesn't know about vaults, and would show no keys.

### Fixed

- **`keys import --move` could delete a key it hadn't saved**, when a variable
  was in the file twice, and undo changes made to the file while it asked.
- **`keys add --force` could keep the old key** though it said "Replaced", in
  GNOME Keyring, after an earlier one was interrupted.
- **Enter in the panel could copy another key** than the one highlighted, when
  the list changed at that moment.
- Unplugging the monitor that shows the password window left it open, unseen.
- Values over several lines in a `.env` were cut by `keys env`.
- A `.keys` file couldn't use a key named like `xai-2`.
- `keys scan` skipped a shell history over 1 MB without saying so.
- A key replaced while `keys check` ran got the old one's result.
- A `keys` that hangs no longer freezes the panel.
- Outside Omarchy, GNOME Keyring sometimes takes the new password and makes
  nothing. `keys encrypt` called that "Cancelled"; it now says to run it again.

### Security

- **`keys scan` and `keys env` could run a command hidden in a repo you cloned
  or downloaded**, through that repo's git settings. Update if you use either on
  code that isn't yours.
- **A key typed or pasted where a name goes** is no longer saved as a name or
  shown in an error.
- Variables that would send or print a key (`https_proxy`, `CC`, `*_BASE_URL`...)
  can't hold one. A `.keys` that uses one is refused until you rename it.
- Masks show a prefix only if it's a provider's.
- `keys check` refuses keys that are clearly another service's for providers
  whose keys have no prefix, and ignores `SSLKEYLOGFILE` and `SSL_CERT_FILE`.
- **New passwords must be hard to guess**: 15 characters or more, and none of the
  most obvious kinds, like common words, repeats or keys in a row. The password window shows it as you
  type. For the vault and for `keys encrypt`; passwords you already have still
  work.
- **A crash of `keys` never leaves a key on disk**: its memory is kept out of
  crash dumps, and closed to your other programs.

## [3.8.0] - 2026-12-23

### Changed

- **The keyring's password is asked for in Omarchy's own style**, in the panel's
  theme and your language, instead of GNOME's gray window. The same window lets
  you choose it in `keys encrypt`. Outside Omarchy, GNOME's window still opens.
- While the keyring is locked, the bar icon and the hotkey go straight to the
  password. The panel opens after it, and adding a key carries on.

## [3.7.0] - 2026-12-23

**Update, then run `keys doctor`.** If it says your keyring isn't encrypted, as
on a stock Omarchy, `keys encrypt` fixes it.

### Added

- **`keys encrypt`** moves your keys out of an unencrypted keyring into one of
  their own, “API keys”, with a password you choose. Every key is copied, read
  back and compared before any original is removed, and an interrupted move
  carries on when run again. Other apps' passwords aren't touched. A blank
  password is refused.
- **`keys unlock`**, and **Unlock your keys** in the panel, open that keyring,
  once per session. The bar icon is a lock until then.
- **A script or an agent that meets the locked keyring** gets an error telling
  it to wait, and you get a notification that opens the password window when
  you click it. The window never opens by itself, not even for an agent running
  in a pseudo-terminal.

### Security

- **Omarchy's default keyring isn't encrypted, and `keys` now says so.**
  Omarchy creates it without a password, and GNOME Keyring stores such a
  keyring as readable text, secrets included. The README said keys were
  encrypted with your login password; on a stock Omarchy that was wrong.
  `keys doctor`, `install.sh`, the panel (at setup and when adding a key),
  `keys add` and `keys import` now warn. In a terminal, `keys add` asks once
  before saving there. It's told from the file's header, and no value is ever
  shown.

### Changed

- The README and the skill no longer say agents never see a key. `keys run`
  gives the command the real key and doesn't filter its output, so
  `keys run -- printenv OPENROUTER_API_KEY` prints it. A masking mode is
  designed in the roadmap, not built.

### Fixed

- Without a Secret Service or a D-Bus session, every command printed a Python
  traceback. It's now one line with the fix.
- A locked keyring looked empty: `keys list` said "No keys yet" and
  `keys scan` "No keys in plain text". Every command now says it's locked. In
  a terminal it opens the password window; the panel, scripts and timers never
  do.
- `keys scan` on the home folder skipped the keyring folder, so it missed an
  unencrypted keyring. It now reads those files, before the rest.
- For a key found in a keyring file, `keys scan` no longer says to take it out
  of the file, which could break the keyring. It points to
  [Is your keyring encrypted?](README.md#is-your-keyring-encrypted) instead.

## [3.6.0] - 2026-12-13

### Added

- **`keys scan [PATH…]`** finds keys left in plain text: this folder and
  your shell history by default, or the paths given. It matches each saved
  key's exact secret in memory, and keys you haven't saved by their
  provider's whole format (15 providers), skipping documentation
  placeholders. It reports file, line, key and masked hint, never the text
  around it, with a fix per file (`keys import --move` for a `.env`, rotating
  a key that git tracks or the shell history kept), and exits 1 when it finds
  any. `--json` for scripts, `--no-history` to leave the history out.
- The walk is bounded: no `.git`, dependencies, caches or browser profiles,
  no binaries or files over 1 MB, no symlink out of the paths given, at most
  100,000 files.

## [3.5.0] - 2026-12-13

### Added

- **`keys import [FILE]`** moves the keys in a `.env` (default `./.env`) into
  the keyring. It shows the plan with masked hints only (new key, already
  saved, the same key under two variables, what it leaves alone and why),
  asks, then saves. A key already in the keyring is matched by its secret,
  compared in memory, and only keys with the same masked hint are decrypted.
  The provider comes from the key's prefix or its variable, and the variable
  is kept.
- `keys import --move` (or a yes to its question) finishes the move: names
  the keys in the `.keys` beside the file, then takes their lines out of the
  `.env` (removed if nothing else was in it). `.keys` is written first, so a
  clash leaves the `.env` as it was.
- It warns when git tracks the `.env`: those keys are in the history, rotate
  them.

### Changed

- `keys init` and `keys import` share the code that adds to a `.keys`.

## [3.4.0] - 2026-12-13

### Added

- **Install with Omarchy's own plugin command:**
  `omarchy plugin add https://github.com/keypaa/omarchy-keys --enable` clones
  the repo as the plugin folder and puts the key on the bar, and
  `omarchy plugin update keypaa.keys` brings new versions from GitHub (CLI
  included), showing the changes first.
- **Finish setup** in the panel (or Ctrl+S): when `keys` isn't in the terminal
  yet, a row runs the checkout's `install.sh` (dependency checks, CLI and
  completion links, reminders) and says what's missing if something is.

### Changed

- `install.sh` works from inside the plugin folder: it links the CLI and
  completion there and leaves the folder itself alone. A clone elsewhere is
  linked as before, for working on keys.
- `keys doctor` accepts a plugin folder that is the checkout itself, and its
  fixes name this checkout's `install.sh`.
- The reminder service runs only while its checkout exists, so removing the
  plugin leaves a quiet timer rather than a daily failure.

## [3.3.0] - 2026-12-13

### Added

- `keys check` (and Ctrl+T in the panel) checks five more providers, each at
  a documented read-only endpoint, tested live to refuse a bad key:
  **Cohere**, **Fireworks**, **Perplexity** (`pplx-` keys only), **Tavily**
  (`tvly-` keys only, with the credits left) and **ElevenLabs** (with the
  credits left). ElevenLabs keys are restricted by default, so one without
  the "User" permission checks as working rather than refused.
- The README says why Exa, NVIDIA, Voyage and WandB still can't be checked.

## [3.2.0] - 2026-12-13

### Added

- **A mark on the bar icon.** While a key is refused by its provider or has
  expired, the bar icon turns to the key-and-alert glyph in the urgent colour,
  and its tooltip says which ("API keys · 1 key expired"). Keys expiring soon
  only show in the panel. The icon reads the list when the shell starts, when
  the panel opens and every hour; nothing is decrypted, and a locked keyring
  isn't prompted for. `keys remind off` turns the mark off too.
- `keys remind status --json`, for the panel and scripts.

## [3.1.2] - 2026-12-13

### Fixed

- Two keys could have names that differ only in case (`openai` and `OpenAI`),
  which list and copy as different keys but look like one. `keys add` and
  `keys edit --rename` now refuse such a name, and the name `keys` picks for a
  new key skips it (`openrouter-2` when `OpenRouter` exists). A key can still
  change its own case; keys saved before keep their names.

## [3.1.1] - 2026-12-12

### Changed

- The panel's search is a softly tinted, rounded field with a magnifier (a
  pencil while naming a new key), instead of a line between two rules. Its
  text is body-sized and lines up with the key names below.

## [3.1.0] - 2026-12-12

### Added

- **The panel in Omarchy's 50 languages.** Machine-translated, checked for
  every string, placeholder, shortcut and plural form (a test keeps it so);
  native speakers' corrections welcome, especially for Arabic and Irish
  plurals.
- `keys check` records the expiry date a provider reports (GitHub tokens), so
  reminders cover the key without typing the date.
- `keys list --json` says whether each key can be checked (`checkable`).
- `AGENTS.md`, for agents working on this repo: layout, tests, the rules a
  change must keep, what to update with each change, and the release steps.
  `CLAUDE.md` imports it.

### Changed

- **Replacing a key keeps what it's for.** `keys add --force NAME` keeps the
  old key's provider, projects and variable unless flags say otherwise, and
  clears the expiry date (it was the old key's), saying so. A new key that
  looks like another provider's is kept under the old one, with a warning.
- **The panel, redesigned on Omarchy's list-panel pattern:**
  - 380 wide instead of 520, like Omarchy's own panels;
  - two-line rows: name and masked hint, then provider, projects and the
    last check;
  - a key glyph lit for keys that passed a check, and a key-and-alert glyph,
    in the theme's urgent or warning colour, for keys refused, expired or
    expiring;
  - keys that need attention come first, and the header counts them
    ("1 key refused · 1 key expiring soon") instead of its rotating tagline;
  - a stethoscope button on the selected row tests the key (Ctrl+T still
    works), shown only for providers keys can check, and the row says
    "Asking OpenRouter…" while it waits;
  - no shortcut footer, as in Omarchy's own panels: the shortcuts are in
    tooltips and the README.
- The README is laid out for lookup: a contents line, a quick reference of
  every command and flag, tables for panel shortcuts, `keys check` statuses,
  providers, and where `keys` keeps things. The skill opens with where to
  look and explains each `keys check` status.

### Fixed

- `./install.sh --uninstall` also stops and removes the reminder timer.
- The repo holds no symlink, which Omarchy refuses in a plugin folder (a test
  checks).

## [3.0.0] - 2026-12-12

`keys` now talks to the network, which is why this is 3.0: only in
`keys check`, only when asked, and only to each key's own provider.

### Added

- **`keys check [NAME…]`** asks each key's provider whether it still works,
  and reports credit left (OpenRouter, Firecrawl, DeepSeek), the account
  (Hugging Face, GitHub, Replicate) and, for GitHub tokens, the expiry date.
  14 providers; `keys check --providers` lists their hosts. Safeguards: the
  endpoints are constants, a key is sent only when it carries its provider's
  prefix and no other provider's, the request goes over verified TLS to that
  one host with no proxy and no redirect, and nothing from the answer is
  printed but numbers and a validated account name. Exit 1 when a key was
  refused. Results are kept (no secrets) in `~/.local/state/keys/checks.json`
  for `keys list --json` and the panel.
- **Expiry reminders.** A systemd user timer runs `keys remind now` daily
  and notifies a week before a key expires, on the day, and once it has,
  each once. `keys remind off` / `on` / `status`; `install.sh` turns them on
  unless you turned them off. `keys doctor` checks the timer.
- **Panel:** Ctrl+T tests the selected key; a ✓ and what the provider said
  (credit, account) under keys that passed, "invalid" on keys that were
  refused, and "expires in 5 days" instead of a bare date.
- A screenshot of the panel in the README.

### Changed

- Providers show in their own spelling (`FireCrawl` is listed as
  `Firecrawl`); what's stored is unchanged.
- The panel is a little wider, so credit and projects fit on one line.
- Replacing a key (`add --force`) forgets its last check; renaming carries
  it over.

## [2.9.0] - 2026-12-12

### Added

- `keys run` warns when a `sh -c` script would put a key into the arguments
  of curl, wget and the like, where any process can read it in `ps`. It
  names the variable and the tool, and shows the fix (`printf … | curl -H
  @-`). An agent re-testing v2.8 still built the curl header that way; a
  warning from the command it just ran is harder to miss than a skill rule.
  It's a warning only, the command still runs, and `-q` silences it.

### Changed

- `cli.py` is split: it keeps the arguments and dispatch, and the commands
  live in `cmd_keys.py`, `cmd_projects.py` and `cmd_tools.py`. Nothing
  changes for users.

## [2.8.0] - 2026-12-12

From watching a coding agent use `keys` for the first time: it got the job
done, but left a `~/.keys` behind and put the key in curl's arguments.

### Added

- `keys run --key NAME[=VAR] -- …` and `keys env --key …`: one key for one
  command, without a project or a `.keys` file. It works from any folder,
  and replaces the `.keys` file for that command.
- Firecrawl keys (`fc-…`) are recognised, and go into `FIRECRAWL_API_KEY`.
- The skill has a "Use one key once" section, and a rule to keep keys out of
  command lines, with the `printf … | curl -H @-` pattern for HTTP headers.

### Changed

- `keys init` won't write `~/.keys`, which would give its keys to every
  command run under your home folder outside a repo. Use `--key`, or `-o
  ~/.keys` to do it anyway. `keys doctor` warns about an existing one.
- Outside a git repository, `keys init` no longer says to commit the file.
- With no `.keys` file, `keys run` suggests `--key` first.

## [2.7.0] - 2026-12-12

A security audit of the whole app: three independent reviews, every finding
checked, and a regression test for each one (tests/test_hardening.py).

### Security

- A `.keys` file can no longer put a key into a variable the system or an
  interpreter reads (`PATH`, `LD_*`, `PYTHON*`, `NODE_OPTIONS`, `GIT_*`, …).
  A cloned repo's `.keys` naming `LD_PRELOAD` made the loader print the
  whole key. `keys run` and `keys env` check again before reading any secret,
  and `--var` refuses these names.
- The search for `.keys` stops at the top of the git repository, and skips
  folders other users can write to, such as `/tmp`.
- `.keys` is never read or written through a symlink. A repo shipping
  `.keys -> ~/.bashrc` could have had `keys init --force` overwrite it.
- Errors about `.keys` never echo a value, since it may be a pasted key.
- `keys skill install --project` and `uninstall --project` refuse a repo whose
  `.agents` or `.claude` folders are symlinks. Uninstalling could delete files
  in the folder a link pointed to.
- If the clipboard holder is stopped early, it clears the clipboard. If it's
  killed outright, the kernel stops `wl-copy` with it, instead of leaving the
  key on the clipboard.
- The panel ignores a middle-click in its search line (which would paste the
  primary selection), and clears anything that reaches the line looking like
  a key.
- Shell completion only offers names that can't hold shell syntax.
- Masked hints shown in notifications can't carry markup.

### Fixed

- `keys add --force` stores the new key before deleting the old one, so a
  locked keyring or a dismissed prompt no longer loses both.
- Removing a key from Omarchy's clipboard history follows Omarchy's own rules
  exactly, including how it cuts long entries. After a copy of over 8,192
  characters, the wrong entry could be removed. When keys can't be sure, it
  removes nothing and says so.
- Pressing Esc or closing the panel while a key is saving no longer drops the
  result. The notification still comes, and a failed save is reported.
- The panel refreshes after a save even when a list was already running, and
  checks the clipboard again when it changed during a save.
- `keys init` appends on a new line to a `.keys` without a final newline.
- An unreadable or binary `.keys` is an error message, not a traceback, and
  `keys doctor` shows the whole problem.
- `keys copy` says why it can't copy (no wl-copy, no Wayland session) instead
  of reporting success.
- `keys env` quotes a value containing `~`, and refuses a backslash, which
  dotenv readers don't agree on.
- `keys skill install` relinks a dead link left by a moved checkout, and
  `keys doctor` points it out. `install.sh` only replaces links to a keys
  checkout.

## [2.6.1] - 2026-12-12

### Fixed

- The doctor's tests no longer depend on the machine running them having
  wl-clipboard (CI's runner doesn't, so v2.6.0's CI run failed; the code
  itself was fine).
- CI uses the Node 24 versions of its actions (checkout, setup-python and
  setup-node v7); GitHub deprecated Node 20.

## [2.6.0] - 2026-12-12

### Added

- `keys doctor`: checks the keyring (reachable, locked, expired keys), the
  clipboard tools, the Omarchy shell's IPC socket and the clipboard
  manager's methods keys calls, the install, the panel (linked to this
  checkout, on the bar, hotkey), the agent skill, and the current repo's
  `.keys`. Every problem comes with its fix. It reads no secret, changes
  nothing, runs even when the keyring can't open, has `--json`, and exits 1
  on a failure.
- A leak test: a canary secret through every command, error paths included,
  checking output, every launched process's argv, and the files written.

## [2.5.2] - 2026-12-12

### Changed

- The key count moves from a pill in the header, which sat at a different
  height from the + button, into the search line: "Search 3 keys…".
- Ctrl+V and + are called "Add from clipboard" ("New key from the
  clipboard" while adding), so it's clear they add a new key and leave the
  selected one alone.

## [2.5.1] - 2026-12-12

### Fixed

- A key saved from the clipboard stayed in Omarchy's clipboard history,
  where the browser's copy was recorded. `keys add -c` and the panel now
  remove those exact copies from the history, through the shell's IPC socket
  (never a command line, where `ps` would show the key). Entries that only
  contain the key, and everything else, are left as they were.
- Saving no longer empties the clipboard: the key leaves it, and what you
  had copied before it comes back. If you've copied something since, that
  is left alone.
- The same when `keys copy` times out: what you had before the key comes
  back, instead of an empty clipboard.

## [2.5.0] - 2026-12-12

### Added

- The panel opens with the header of Omarchy's own panels: the key icon, a
  title, a phrase that changes every few seconds ("Guarding secrets",
  "Rotating nothing", …), and the key count.
- Save the copied key from the panel: Ctrl+V or +. It shows the key as it
  will be listed (name, provider, variable, masked hint) and takes optional
  projects, or the provider when the key's prefix doesn't say. Enter saves
  through `keys add --from-clipboard`; the clipboard is emptied, and a
  notification says if the clipboard history recorded the key.
- `omarchy-shell keypaa.keys add` opens the panel straight on saving, for a
  hotkey of its own.

### Security

- Paste never reaches the search line, where a key would show in plain text.
- The panel still never holds a secret: `keys _sniff` gives it the provider
  and the masked hint only, and `--expect-hint` makes the save refuse if the
  clipboard changed after the panel looked.

## [2.4.0] - 2026-12-12

### Added

- An Agent Skill, `skill/keys/SKILL.md`, that teaches coding agents to use
  keys without seeing them: `keys vars` to discover, `keys init` to wire a
  repo, `keys run` to run, what never to run, and to ask the user to save a
  missing key rather than paste it into the chat.
- `keys skill install | status | uninstall`. User-wide, links the skill into
  every harness's skills folder (the same list as Omarchy's own skills), and
  never replaces a skill of the user's named `keys`. With `--project`, copies
  it into the repo's `.agents/skills/keys/`, version-stamped, with a relative
  `.claude/skills/keys` link, to be committed.

## [2.3.0] - 2026-12-12

### Added

- `keys add` recognises the provider from the key's prefix (`sk-or-`
  OpenRouter, `sk-ant-` Anthropic, `hf_` Hugging Face, and 12 more) and
  names the key after it, so `keys add` alone is enough for most keys.
  Ambiguous prefixes such as a bare `sk-` are never guessed.
- `keys add --from-clipboard` (`-c`) saves the key you just copied on the
  provider's site, then empties the clipboard. If Omarchy's clipboard
  history recorded the key, it says so and how to delete it.
- `keys vars [PROJECT]`: the variables available here, from the nearest
  `.keys`, a project, or every key. `--json` for agents. Reads no secret.
- `keys projects`: each project with its keys and variables.
- `keys init` knows what to write without a project: the project named like
  the repo, or `--key NAME[=VAR]` for any keys. It writes at the repo root,
  and on an existing `.keys` it adds the new lines, never silently rebinding
  a variable.

### Fixed

- Emptying the clipboard after saving from it: `wl-copy --clear` let
  Omarchy's clipboard manager put the last history entry, the key, straight
  back. `keys` now leaves an empty copy marked sensitive instead.

## [2.2.0] - 2026-12-12

### Added

- Bash completion for commands, flags, key names, projects and providers,
  and for the command after `keys run … --`. Names come from the keyring's
  attributes; completion never reads a secret.
- `install.sh`: checks the dependencies, links the CLI, plugin and
  completion, and is idempotent. It never replaces a file it didn't create,
  and `--uninstall` removes only its own links.
- CI on GitHub Actions: Python 3.11 and 3.13, the panel model under node,
  and a syntax check of the shell scripts.

### Changed

- Panel: rows show every project a key belongs to, and search also matches
  variable names (`HF_TOKEN` finds hf-main). It still reads keys saved by
  1.0.
- README rewritten around the three workflows (copy, run, env), with a
  section on the security model.

## [2.1.0] - 2026-12-12

### Added

- `.keys` project files: a committed file mapping variables to key names
  (`HF_TOKEN=hf-main`), never secrets. `keys run -- CMD` and `keys env`
  without a project use the nearest `.keys`, searching up from the current
  folder, so they work from anywhere inside the repo.
- A `.keys` file can choose its own variable names, and can bind one key to
  several variables (`LLM_API_KEY=openrouter`, `JUDGE_API_KEY=openrouter`).
- `keys init PROJECT` writes a `.keys` file from a project's keys.
- With a `.keys` file, `keys env` writes `.env` beside it, at the project
  root.
- Every problem in a `.keys` file is reported at once, with line numbers;
  keys missing from the keyring are listed with the `keys add` that fixes
  them.
- A value in `.keys` that looks like a pasted secret is refused, and is not
  echoed back.

## [2.0.0] - 2026-12-12

### Added

- `keys run PROJECT -- COMMAND` runs a command with the project's keys in
  its environment. `keys` replaces itself with the command (exec), so no
  process stays behind holding secrets, and the command's exit status is
  returned as is. Variable names go to stderr (`-q` to silence), and a
  variable already set in your environment is replaced and named.
- `keys env PROJECT` writes the project's keys into `./.env` (`-o PATH`):
  - merged into an existing file: other lines, comments and order are kept,
    an `export ` prefix stays, and duplicate lines for a managed variable go;
  - written atomically through a 0600 temporary file, and any looser mode
    on an existing file is tightened (and reported);
  - refused when git would commit the file: `--add-gitignore` ignores it,
    `--force` writes anyway; a file git already tracks is refused even with
    `--add-gitignore`;
  - `--remove` takes the project's variables back out.
- `--dry-run` on both shows variables, key names and masked hints, and reads
  no secret.
- Two keys in one project wanting the same variable is an error naming
  both; expired keys and keys expiring within 14 days produce a warning.

## [1.1.0] - 2026-12-12

### Added

- Each key has an environment variable name, suggested from the provider
  (about 30 provider spellings known, e.g. `HF_TOKEN` for Hugging Face) or
  set with `--var`. Keys saved by 1.0 get the suggestion automatically.
- Keys can belong to several projects: `--project inkling,detector`, and
  `list --project` filters by any of them.
- `keys edit` changes the provider, projects, variable or expiry, or renames
  a key, by updating the keyring item in place. The secret is never read.
- `keys --version`, with examples in `keys --help`.

### Changed

- The CLI is now a small package (`keyslib/`); `bin/keys` is a launcher.
- `keys list` shows the projects and the variable of each key, and
  `--json` adds `projects` (a list) and `var`.

## [1.0.0] - 2026-12-12

### Added

- `keys add`, `list`, `copy`, `rm`, backed by GNOME Keyring through
  libsecret. Metadata and a masked hint live in item attributes, so listing
  never decrypts a secret.
- `keys copy` serves the secret with `wl-copy --sensitive`, which keeps it
  out of clipboard history, and clears the clipboard after 30s unless
  something newer was copied.
- Omarchy bar plugin `keypaa.keys`: a key icon and a keyboard-driven panel
  with fuzzy search; Enter copies. Hotkey: Super+Ctrl+Alt+K.
- English and French strings.

[3.14.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.14.0
[3.13.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.13.0
[3.12.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.12.0
[3.10.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.10.0
[3.9.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.9.0
[3.8.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.8.0
[3.7.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.7.0
[3.6.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.6.0
[3.5.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.5.0
[3.4.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.4.0
[3.3.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.3.0
[3.2.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.2.0
[3.1.2]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.1.2
[3.1.1]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.1.1
[3.1.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.1.0
[3.0.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v3.0.0
[2.9.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.9.0
[2.8.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.8.0
[2.7.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.7.0
[2.6.1]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.6.1
[2.6.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.6.0
[2.5.2]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.5.2
[2.5.1]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.5.1
[2.5.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.5.0
[2.4.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.4.0
[2.3.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.3.0
[2.2.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.2.0
[2.1.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.1.0
[2.0.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v2.0.0
[1.1.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v1.1.0
[1.0.0]: https://github.com/keypaa/omarchy-keys/releases/tag/v1.0.0
