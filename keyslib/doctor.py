"""`keys doctor`: is everything keys relies on in place?

Each check says ok, warn (keys works, something is missing or worse than it
could be) or fail (something keys needs is broken), and how to fix it.

The checks have no side effects: no secret is shown or sent (with a vault, each
is decrypted, to see that none is damaged), no unlock prompt
appears, and the clipboard manager is only asked `inHistory`, which changes
nothing. Its other methods, the ones keys calls to clean the history, are
checked by reading Omarchy's source, because calling them would act.
"""

import json
import os
import re
import shutil
import subprocess

from . import vault
from .gitguard import git_top
from . import atrest, omarchy, projectfile, skill, sysclip
from .stores import uses_vault
from .vaultstore import lock_after
from .model import KeyringError, KeyringLocked, KeysError, VERSION, entry
from .ui import tilde as _tilde

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_ID = "keypaa.keys"


def _install_cmd():
    return os.path.join(_tilde(REPO), "install.sh")


def bin_link():
    return os.path.join(os.environ.get("XDG_BIN_HOME") or _home(".local", "bin"), "keys")


def installed():
    """Whether install.sh has linked this checkout's CLI (the panel asks)."""
    return os.path.realpath(bin_link()) == os.path.realpath(os.path.join(REPO, "bin", "keys"))
CLIPBOARD_METHODS = ("setFilter", "removeDisplayIndex", "copyIndex", "inHistory")

OK, WARN, FAIL = "ok", "warn", "fail"


class Finding:
    def __init__(self, section, status, message, fix=""):
        self.section, self.status, self.message, self.fix = section, status, message, fix

    def as_dict(self):
        return {"section": self.section, "status": self.status, "message": self.message, "fix": self.fix}


def _home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def omarchy_root():
    root = os.environ.get("OMARCHY_PATH") or "/usr/share/omarchy"
    return root if os.path.isdir(os.path.join(root, "shell")) else None


# ---- the checks ---------------------------------------------------------------

def check_keyring(store_factory):
    s = "Keyring"
    try:
        store = store_factory()
        entries = [entry(a) for a in store.list()]
    except KeyringLocked as e:
        if uses_vault() or os.path.exists(atrest.encrypted_file()):  # its normal state until first used
            yield Finding(s, OK, "your keys' own %s, locked until you use a key (keys unlock)"
                          % ("vault" if uses_vault() else "keyring"))
            return
        yield Finding(s, WARN, e.problem, e.fix + ". Normally your login unlocks it; if it asks every time, "
                      "its password isn't your login password.")
        return
    except KeyringError as e:
        yield Finding(s, FAIL, e.problem, e.fix)
        return
    except KeysError as e:
        yield Finding(s, FAIL, str(e), "" if uses_vault() else "Install python-gobject and libsecret.")
        return
    locked = collection_locked(store)
    count = len(entries)
    text = "%s: %d key%s" % ("keys' own vault" if uses_vault() else "GNOME Keyring", count, "" if count == 1 else "s")
    if locked:
        yield Finding(s, WARN, text + ", locked", "It unlocks with your password the first time a key is "
                      "read. Normally your login unlocks it; check Seahorse if it asks every time.")
    else:
        yield Finding(s, OK, text + (", unlocked" if locked is False else ""))
        if uses_vault() and not lock_after():
            yield Finding(s, WARN, "your vault never locks by itself while you're logged in",
                          "To lock it after 4 hours without use: keys lock --after 4h")
    if uses_vault():
        lost, slots, unlisted = store.damage()
        if lost or unlisted or not slots:
            yield Finding(s, FAIL, "the vault is damaged%s" % (": lost " + ", ".join(lost) if lost else ""),
                          "Mend it, or go back to its last version: keys repair")
        kept = [n for n in sorted(os.listdir(os.path.dirname(vault.default_path())))
                if ".old-" in n or ".damaged-" in n or n.startswith("forgotten-")]
        if kept:
            yield Finding(s, OK, "kept beside the vault, still encrypted: %s. Delete them once you don't need them"
                          % ", ".join(kept))
    for e in entries:
        if e["expiry"] == "expired":
            yield Finding(s, WARN, "%s expired on %s" % (e["name"], e["expires"]),
                          "Replace it: copy a new key, then keys add -c --force %s" % e["name"])
        elif e["expiry"] == "soon":
            yield Finding(s, WARN, "%s expires on %s" % (e["name"], e["expires"]),
                          "Make a new key at the provider before then.")


def check_encryption():
    """Works from the keyring files, so it answers even when the keyring doesn't."""
    s = "Keyring"
    plain = atrest.plain_files()
    for path, count in plain:
        held = "" if not count else " (%d key%s now)" % (count, "" if count == 1 else "s")
        yield Finding(s, WARN, atrest.describe(path) + held,
                      atrest.FIX + ". Don't edit or delete that file yourself.")
    if not plain and atrest.file_format(atrest.target_file()) == "encrypted":
        yield Finding(s, OK, "encrypted on disk with its password")


def collection_locked(store):
    """True/False for the keyring keys go to, None if it can't tell. Never unlocks."""
    try:
        return store.locked()
    except (AttributeError, KeysError):
        return None


def check_clipboard():
    s = "Clipboard"
    missing = [t for t in ("wl-copy", "wl-paste") if shutil.which(t) is None]
    if missing:
        yield Finding(s, FAIL, "%s not found: keys can't copy" % " and ".join(missing),
                      "sudo pacman -S wl-clipboard")
    else:
        yield Finding(s, OK, "wl-copy and wl-paste")
    if not os.environ.get("WAYLAND_DISPLAY"):
        yield Finding(s, WARN, "no Wayland session here (WAYLAND_DISPLAY unset): copying won't work "
                      "from this terminal", "Run keys copy from a terminal in your desktop session.")

    root = omarchy_root()
    if root is None:
        yield Finding(s, OK, "not on Omarchy: no clipboard history to clean")
        return

    history = omarchy.load_history()
    if history is None:
        yield Finding(s, WARN, "Omarchy's clipboard history file isn't readable (%s)" % sysclip.HISTORY,
                      "Open the clipboard manager once (Super+Ctrl+V) so it creates it.")
    else:
        yield Finding(s, OK, "Omarchy's clipboard history: %d entries" % len(history))

    source = os.path.join(root, "shell", "plugins", "clipboard", "Clipboard.qml")
    try:
        with open(source, encoding="utf-8") as f:
            code = f.read()
    except OSError:
        code = None
    gone = [m for m in CLIPBOARD_METHODS
            if code is None or not re.search(r"\bfunction %s\s*\(" % m, code)]
    if gone:
        yield Finding(s, WARN, "Omarchy's clipboard manager no longer has %s: keys can't take a saved key "
                      "out of the history, and will tell you to delete it by hand" % ", ".join(gone),
                      "An Omarchy update changed it. Please report it: github.com/keypaa/omarchy-keys/issues")
    else:
        yield Finding(s, OK, "clipboard manager has %s" % ", ".join(CLIPBOARD_METHODS))

    if omarchy.socket_path() is None:
        yield Finding(s, WARN, "the Omarchy shell's IPC socket wasn't found: history cleanup is off",
                      "Is the shell running? omarchy restart shell")
    elif omarchy.call("inHistory", "text:") not in ("true", "false"):
        yield Finding(s, WARN, "the Omarchy shell didn't answer for omarchy.clipboard: history cleanup is off",
                      "omarchy restart shell, then keys doctor again")
    else:
        yield Finding(s, OK, "the Omarchy shell answers on its IPC socket")


def check_install():
    s = "Install"
    found = shutil.which("keys")
    ours = os.path.join(REPO, "bin", "keys")
    if found is None:
        yield Finding(s, WARN, "keys isn't on your PATH", "%s (it links ~/.local/bin/keys)" % _install_cmd())
    elif os.path.realpath(found) != os.path.realpath(ours):
        yield Finding(s, WARN, "`keys` on your PATH is %s, not this checkout" % found,
                      "Remove the other one, or run %s" % _install_cmd())
    else:
        yield Finding(s, OK, "keys %s on your PATH, from %s" % (VERSION, _tilde(REPO)))

    completion = os.path.join(os.environ.get("XDG_DATA_HOME") or _home(".local", "share"),
                              "bash-completion", "completions", "keys")
    if os.path.exists(completion):
        yield Finding(s, OK, "bash completion")
    else:
        yield Finding(s, WARN, "bash completion isn't installed", _install_cmd())

    try:
        with open(os.path.join(REPO, "manifest.json"), encoding="utf-8") as f:
            manifest_version = json.load(f).get("version")
    except (OSError, ValueError):
        manifest_version = None
    if manifest_version != VERSION:
        yield Finding(s, FAIL, "the CLI is %s but the panel's manifest says %s" % (VERSION, manifest_version),
                      "The checkout is inconsistent: git status, then git pull")


def check_panel():
    s = "Panel"
    if omarchy_root() is None:
        return
    link = _home(".config", "omarchy", "plugins", PLUGIN_ID)
    if not os.path.lexists(link):
        yield Finding(s, WARN, "the plugin isn't installed", _install_cmd())
    elif os.path.realpath(link) != os.path.realpath(REPO):
        yield Finding(s, WARN, "%s isn't this checkout, so updating it won't update the panel"
                      % _tilde(link), "Move it away, then %s" % _install_cmd())
    elif os.path.islink(link):
        yield Finding(s, OK, "plugin linked to %s" % _tilde(REPO))
    else:
        yield Finding(s, OK, "plugin is a git checkout (omarchy plugin update %s)" % PLUGIN_ID)

    shell_json = _home(".config", "omarchy", "shell.json")
    try:
        with open(shell_json, encoding="utf-8") as f:
            on_bar = PLUGIN_ID in f.read()
    except OSError:
        on_bar = False
    if on_bar:
        yield Finding(s, OK, "on the bar")
    else:
        yield Finding(s, WARN, "not on the bar", "omarchy bar put %s --section right" % PLUGIN_ID)

    bindings = _home(".config", "hypr", "bindings.lua")
    try:
        with open(bindings, encoding="utf-8") as f:
            hotkey = '"%s"' % PLUGIN_ID in f.read()
    except OSError:
        hotkey = False
    if hotkey:
        yield Finding(s, OK, "hotkey in bindings.lua")
    else:
        yield Finding(s, WARN, "no hotkey for the panel",
                      'Add to ~/.config/hypr/bindings.lua: o.bind("SUPER + CTRL + ALT + K", "API keys", '
                      '{ panel = "%s" })' % PLUGIN_ID)


def check_agents(root):
    s = "Agents"
    rows = skill.status(root)
    linked = [w.split()[-1] for w, state in rows if w.startswith("user") and state == "linked"]
    foreign = [w.split()[-1] for w, state in rows if w.startswith("user") and state.startswith("another")]
    if linked:
        yield Finding(s, OK, "skill linked for %s" % ", ".join(linked))
    else:
        yield Finding(s, WARN, "coding agents don't know about keys", "keys skill install")
    stale = [w.split()[-1] for w, state in rows if w.startswith("user") and state.startswith("dead link")]
    if stale:
        yield Finding(s, WARN, "the skill link for %s points to where keys used to be" % ", ".join(stale),
                      "keys skill install")
    if foreign:
        yield Finding(s, WARN, "another skill named keys is installed for %s; keys left it alone"
                      % ", ".join(foreign), "Rename or remove it if it isn't yours on purpose.")
    version = skill.installed_version(skill.project_paths(root)[0])
    if version and version != VERSION:
        yield Finding(s, WARN, "this repo's copy of the skill is from keys %s" % version,
                      "keys skill install --project, then commit it")


def check_reminders():
    from . import remind
    s = "Reminders"
    on = remind.setting()
    if on is None:
        yield Finding(s, WARN, "no notification before a key expires", "keys remind on")
        return
    if on is False:
        yield Finding(s, OK, "off (expiry dates still show in keys list and the panel)")
        return
    unit = os.path.join(remind.unit_dir(), remind.UNIT + ".service")
    try:
        with open(unit, encoding="utf-8") as f:
            launcher = re.search(r"^ExecStart=(.*) remind now$", f.read(), re.M)
    except OSError:
        launcher = None
    if not launcher or not os.path.exists(launcher.group(1)):
        yield Finding(s, WARN, "on, but the daily timer is missing or points to where keys used to be",
                      "keys remind on")
    elif not remind.timer_active():
        yield Finding(s, WARN, "on, but the daily timer isn't running", "keys remind on")
    else:
        yield Finding(s, OK, "a notification a week before a key expires (keys remind off to stop)")


def check_project(store_factory):
    s = "This repo"
    path = projectfile.find()
    if path is None:
        return
    home_keys = os.path.join(os.path.realpath(os.path.expanduser("~")), projectfile.FILENAME)
    if os.path.realpath(path) == home_keys and projectfile.git_top(os.getcwd()) is None:
        yield Finding(s, WARN, "~/.keys gives its keys to every command run under your home folder "
                      "outside a repo", "Remove it (rm ~/.keys); for one command use keys run --key NAME -- …")
    try:
        bindings = projectfile.load(path)
    except KeysError as e:
        lines = [l.strip() for l in str(e).splitlines() if l.strip()]
        yield Finding(s, FAIL, " ".join(lines[:1]) + ("" if len(lines) < 2 else " " + "; ".join(lines[1:])),
                      "Fix %s" % os.path.relpath(path))
        return
    try:
        names = {a.get("name") for a in store_factory().list()}
    except Exception:
        return  # the keyring check already said why
    missing = [(v, n) for v, n in bindings if n not in names]
    if missing:
        for var, name in missing:
            yield Finding(s, WARN, "%s names %s for %s, which isn't in the keyring"
                          % (os.path.relpath(path), name, var), "Copy the key, then keys add -c %s" % name)
    else:
        yield Finding(s, OK, "%s: %d variable%s, all in the keyring"
                      % (os.path.relpath(path), len(bindings), "" if len(bindings) == 1 else "s"))


def repo_root():
    return git_top(os.getcwd()) or os.getcwd()


def run_checks(store_factory):
    findings = []
    for check in (lambda: check_keyring(store_factory), check_encryption, check_clipboard, check_install, check_panel,
                  lambda: check_agents(repo_root()), check_reminders, lambda: check_project(store_factory)):
        findings.extend(check())
    return findings


# ---- output -------------------------------------------------------------------

def report(findings, say, color=False):
    marks = {OK: ("✓", "\033[32m"), WARN: ("!", "\033[33m"), FAIL: ("✗", "\033[31m")}
    section = None
    for f in findings:
        if f.section != section:
            if section is not None:
                say("")
            section = f.section
            say(("\033[1m%s\033[0m" if color else "%s") % section)
        mark, code = marks[f.status]
        say("  %s %s" % ((code + mark + "\033[0m") if color else mark, f.message))
        if f.fix and f.status != OK:
            say("      %s" % f.fix)
    warns = sum(f.status == WARN for f in findings)
    fails = sum(f.status == FAIL for f in findings)
    say("")
    if not warns and not fails:
        say("All good.")
    else:
        parts = (["%d problem%s" % (fails, "" if fails == 1 else "s")] if fails else []) + \
                (["%d warning%s" % (warns, "" if warns == 1 else "s")] if warns else [])
        say(", ".join(parts) + ".")
    return 1 if fails else 0
