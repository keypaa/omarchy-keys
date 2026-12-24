#!/usr/bin/env bash
# Set up keys from this checkout, or take it down again.
#
#   ./install.sh               check dependencies, link the CLI, plugin and completion,
#                              and turn on expiry reminders (unless turned off before)
#   ./install.sh --uninstall   remove those links, the agent skill's and the reminder timer (your keys stay)
#
# Everything is a symlink into this repo, so `git pull` (or `omarchy plugin
# update keypaa.keys`) updates it all. The script is idempotent, and never
# replaces a file or folder it didn't make.

set -euo pipefail

REPO=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)
BIN_DIR=${XDG_BIN_HOME:-$HOME/.local/bin}
PLUGIN_DIR=$HOME/.config/omarchy/plugins
COMPLETION_DIR=${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion/completions

LINKS=(
  "$BIN_DIR/keys|$REPO/bin/keys"
  "$COMPLETION_DIR/keys|$REPO/completions/keys.bash"
)
# Added with `omarchy plugin add`, this checkout *is* the plugin folder: there
# is nothing to link. Cloned anywhere else, the plugin folder links here.
if [[ $(readlink -f "$REPO") == "$(readlink -f "$PLUGIN_DIR/keypaa.keys" 2>/dev/null)" && ! -L $PLUGIN_DIR/keypaa.keys ]]; then
  IN_PLUGINS=1
else
  IN_PLUGINS=0
  LINKS+=("$PLUGIN_DIR/keypaa.keys|$REPO")
fi

if [[ -t 1 ]]; then
  bold=$'\e[1m' green=$'\e[32m' yellow=$'\e[33m' red=$'\e[31m' reset=$'\e[0m'
else
  bold="" green="" yellow="" red="" reset=""
fi
ok() { printf '  %s✓%s %s\n' "$green" "$reset" "$1"; }
note() { printf '  %s!%s %s\n' "$yellow" "$reset" "$1"; }
fail() { printf '  %s✗%s %s\n' "$red" "$reset" "$1"; }

uninstall() {
  local data=${XDG_DATA_HOME:-$HOME/.local/share}/keys
  "$REPO/bin/keys" skill uninstall 2>/dev/null || true  # only links to this checkout
  printf '%sRemoving keys links%s\n' "$bold" "$reset"
  for pair in "${LINKS[@]}"; do
    link=${pair%%|*} target=${pair#*|}
    if [[ -L $link && $(readlink -f "$link") == "$(readlink -f "$target")" ]]; then
      rm -- "$link"
      ok "removed $link"
    elif [[ -e $link || -L $link ]]; then
      note "left $link alone: it isn't a link to this repo"
    fi
  done
  # The reminder timer runs this checkout's keys: stop it and remove its
  # units. The on/off setting in ~/.config/keys stays, for a reinstall.
  local unit_dir=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
  if [[ -f $unit_dir/keys-remind.timer ]]; then
    systemctl --user disable --now keys-remind.timer >/dev/null 2>&1 || true
    rm -f -- "$unit_dir/keys-remind.timer" "$unit_dir/keys-remind.service"
    systemctl --user daemon-reload >/dev/null 2>&1 || true
    ok "removed the expiry reminder timer"
  fi
  if ((IN_PLUGINS)); then
    echo "The panel is this folder itself; remove it with: omarchy plugin remove keypaa.keys"
  fi
  if [[ -e $data/vault ]]; then
    note "Your keys are in a vault that only keys can open: $data/vault"
    echo "  To take them with you, before you remove this checkout: $REPO/bin/keys encrypt --gnome"
  else
    echo "Your keys are still in GNOME Keyring. To remove one: $REPO/bin/keys rm NAME"
  fi
  echo "Settings and backups stay in ~/.config/keys, ~/.local/state/keys and $data."
}

check_dependencies() {
  printf '%sChecking dependencies%s\n' "$bold" "$reset"
  local missing=0
  if [[ -x /usr/bin/python3 ]]; then ok "python3"; else fail "python3: sudo pacman -S python"; missing=1; fi
  if /usr/bin/python3 -I -c 'import gi; gi.require_version("Secret", "1"); from gi.repository import Secret' 2>/dev/null; then
    ok "libsecret for Python"
  else
    fail "libsecret for Python: sudo pacman -S python-gobject libsecret"
    missing=1
  fi
  if busctl --user status org.freedesktop.secrets >/dev/null 2>&1; then
    ok "a Secret Service (GNOME Keyring) on the session bus"
  elif [[ -e ${XDG_DATA_HOME:-$HOME/.local/share}/keys/vault ]]; then
    note "no Secret Service running: fine, your keys are in a vault"
  else
    fail "no Secret Service running: start gnome-keyring-daemon (Omarchy runs it at login)"
    missing=1
  fi
  if command -v wl-copy >/dev/null; then ok "wl-clipboard"; else fail "wl-clipboard: sudo pacman -S wl-clipboard"; missing=1; fi
  if [[ -f /usr/share/bash-completion/bash_completion ]]; then
    ok "bash-completion"
  else
    note "bash-completion isn't installed: Tab completion won't work (sudo pacman -S bash-completion)"
  fi
  if ! command -v omarchy >/dev/null; then
    note "omarchy not found: the CLI works, the bar panel needs Omarchy"
  fi
  return $missing
}

link() {
  local link=$1 target=$2
  mkdir -p "$(dirname "$link")"
  if [[ -L $link ]]; then
    if [[ $(readlink -f "$link") == "$(readlink -f "$target")" ]]; then
      ok "$link (already linked)"
      return
    fi
    # Only a link to a keys checkout (this one moved, or another clone) or a
    # dead one is ours to replace; anything else is the user's.
    local old
    old=$(readlink -f "$link" || true)
    if [[ -e $link && ! -d $old/keyslib && ! -d $(dirname "$old")/../keyslib ]]; then
      fail "$link links to $old, which isn't keys: move it away, then run again"
      return 1
    fi
    ln -sfn "$target" "$link"
    note "$link pointed elsewhere; now links to $target"
  elif [[ -e $link ]]; then
    fail "$link exists and isn't a link: move it away, then run again"
    return 1
  else
    ln -s "$target" "$link"
    ok "$link"
  fi
}

install() {
  check_dependencies || { echo; echo "Install what's missing, then run ./install.sh again."; exit 1; }
  echo
  printf '%sLinking%s\n' "$bold" "$reset"
  local failed=0
  for pair in "${LINKS[@]}"; do
    link "${pair%%|*}" "${pair#*|}" || failed=1
  done
  ((failed)) && exit 1
  # Expiry reminders: on by default, unless they were turned off before.
  local reminders
  reminders=$("$REPO/bin/keys" remind status 2>/dev/null | head -1 || true)
  if [[ $reminders == "Reminders: not set up"* || $reminders == "Reminders: on" ]]; then
    "$REPO/bin/keys" remind on >/dev/null 2>&1 && ok "expiry reminders (turn off: keys remind off)" \
      || note "couldn't start the reminder timer: keys remind on"
  else
    ok "expiry reminders are off (turn on: keys remind on)"
  fi
  case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) note "$BIN_DIR isn't on your PATH" ;;
  esac
  echo
  local unencrypted
  unencrypted=$("$REPO/bin/keys" _atrest 2>/dev/null || true)
  if [[ -n $unencrypted ]]; then
    note "$unencrypted"
    echo
  fi
  printf '%sDone.%s keys %s\n' "$bold" "$reset" "$("$REPO/bin/keys" --version | cut -d' ' -f2)"
  if command -v omarchy >/dev/null && ((IN_PLUGINS)); then
    cat <<'EOF'

Updates come with: omarchy plugin update keypaa.keys
A hotkey for the panel, in ~/.config/hypr/bindings.lua:
  o.bind("SUPER + CTRL + ALT + K", "API keys", { panel = "keypaa.keys" })
EOF
  elif command -v omarchy >/dev/null; then
    cat <<'EOF'

Next, if you haven't already:
  omarchy bar put keypaa.keys --section right    # the key icon in the bar
  # and in ~/.config/hypr/bindings.lua, a hotkey for the panel:
  o.bind("SUPER + CTRL + ALT + K", "API keys", { panel = "keypaa.keys" })
EOF
  fi
  echo
  echo "Teach your coding agents to use keys: keys skill install"
  echo "Open a new terminal for Tab completion, then copy a key and: keys add -c"
}

case "${1:-}" in
  --uninstall) uninstall ;;
  "") install ;;
  -h | --help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//' ;;
  *) echo "usage: ./install.sh [--uninstall]" >&2; exit 2 ;;
esac
