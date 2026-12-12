# keys

API keys one click away on Omarchy: a small CLI plus a Quickshell bar panel.
Most providers show a key only once, so `keys` doesn't scrape websites: you
save each key once, and from then on it is a search and an Enter away.

- **Storage:** GNOME Keyring (libsecret). Each key is one keyring item; its
  metadata (provider, project, dates, a masked hint like `sk-…a3f2`) lives in
  the item's attributes, so listing never decrypts anything.
- **Clipboard:** copies are marked sensitive (`wl-copy --sensitive`), so
  Omarchy's clipboard history skips them, and the clipboard clears after 30s
  unless you have copied something else since.
- **Never in full:** secrets are read from a hidden prompt or stdin, never
  argv; they are never printed, logged, or handed to QML.

## CLI

```bash
keys add openrouter --provider OpenRouter --project inkling --expires 2027-06-30
keys list                 # masked table; --json for scripts; --project X to filter
keys copy openrouter      # clipboard, cleared after 30s (--timeout N)
keys rm openrouter
```

### Run with keys, or write a .env

```bash
keys edit openrouter --add-project inkling   # tag keys with the projects that use them
keys run inkling -- python train.py          # the project's keys in the command's environment
keys run inkling --dry-run -- python train.py  # which variables, from which keys (no secrets)
keys env inkling                             # merge them into ./.env, mode 0600
keys env inkling --remove                    # take them back out
```

Each key has a variable name, suggested from the provider (`OPENROUTER_API_KEY`,
`HF_TOKEN`, …) and changeable with `keys edit NAME --var OTHER`. `keys env`
refuses to write a `.env` that git would commit; `--add-gitignore` fixes that.

### Project files

A repo can say which keys it needs in a committed `.keys` file. It holds key
names, never secrets:

```bash
keys init inkling          # writes .keys from the keys tagged "inkling"
git add .keys
keys run -- python train.py  # from anywhere in the repo: uses the nearest .keys
keys env                   # writes .env beside .keys
```

```ini
# .keys
OPENROUTER_API_KEY=openrouter
HF_TOKEN=hf-main
JUDGE_API_KEY=openrouter     # any variable name, the same key twice is fine
```

`keys add` prompts for the secret with input hidden; you can also pipe it in
(`wl-paste | keys add …`). `--force` replaces an existing key.

## Bar panel

The repo root is the Omarchy plugin `keypaa.keys`. Click the key icon in the
bar (or press **Super+Ctrl+Alt+K**), type to fuzzy-search by name, provider or
project, and press **Enter** to copy. The panel runs `bin/keys` from this repo,
so the secret goes from the keyring to the clipboard without passing through
the shell.

## Install (development)

```bash
git clone https://github.com/keypaa/keys ~/Work/keys
ln -s ~/Work/keys ~/.config/omarchy/plugins/keypaa.keys
ln -s ~/Work/keys/bin/keys ~/.local/bin/keys
omarchy bar put keypaa.keys --section right
```

Hotkey, in `~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + CTRL + ALT + K", "API keys", { panel = "keypaa.keys" })
```

Because the plugin folder is a symlink into this repo, saving a file does not
hot-reload the bar (Quickshell keeps serving the files it first read from
outside its config folder, and `omarchy-shell shell reloadPlugins` doesn't
refresh them either). After editing the QML, run:

```bash
omarchy restart shell
```

## Tests

```bash
python3 -m unittest discover -s tests   # CLI, against an in-memory store
node tests/test_model.js                # fuzzy search
```

## Roadmap (v2)

- `keys env myproject` writes a `.env`; `keys run myproject -- npm dev` runs a
  command with the project's keys injected.
- Expiry reminders (the metadata is already stored).
- Health check: call each provider's API to test the key and show remaining
  credit or spend.
