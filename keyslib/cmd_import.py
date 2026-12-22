"""keys import: move the keys in a .env file into the keyring.

Most keys start life in a plain `.env`. This reads one, keeps the values that
look like API keys, shows what it would do with masked hints only, and on a
yes saves each into GNOME Keyring. Then it can finish the move: take those
values out of the file and name the keys in the repo's `.keys`, so
`keys run` gives the same environment.

A value is never printed, and a key already in the keyring (the same secret)
is matched to its name rather than saved twice. Only keys whose masked hint
matches are decrypted for that comparison.
"""

import datetime as dt
import os
import re
import sys

from . import atrest, detect, dotenv, gitguard, projectfile
from .cmd_projects import add_to_keys_file
from .model import (KeysError, PROVIDER_NAMES, PROVIDER_VARS, default_var, display_provider, format_projects,
                    mask, parse_projects, reserved_var)
from .ui import say, warn

MAX_SIZE = 256 * 1024

# Variables that hold a credential, by their name.
SECRET_VAR_RE = re.compile(r"(?:^|_)(?:API_?KEY|KEY|TOKEN|SECRET|SECRET_KEY|ACCESS_KEY|PAT|AUTH)$")
SUFFIX_RE = re.compile(r"_(?:API_?KEY|API_TOKEN|ACCESS_TOKEN|ACCESS_KEY|SECRET_KEY|SECRET|TOKEN|KEY|PAT)$")

# OPENROUTER_API_KEY -> OpenRouter: the providers keys knows, by their variable.
_BY_VAR = {}
for _alias, _var in PROVIDER_VARS.items():
    _name = display_provider(_alias)
    if _name in PROVIDER_NAMES:
        _BY_VAR.setdefault(_var, _name)


def provider_for_var(var):
    """The provider a variable names: known (TAVILY_API_KEY -> Tavily), else
    from its stem (STRIPE_SECRET_KEY -> Stripe), else ''."""
    if var in _BY_VAR:
        return _BY_VAR[var]
    stem = SUFFIX_RE.sub("", var)
    if not stem or stem == var:
        return ""
    words = [w for w in stem.split("_") if w]
    return " ".join(w.capitalize() for w in words)[:64] if words else ""


class Item:
    """One assignment in the file, and what import does with it."""

    def __init__(self, line, var, value):
        self.line, self.var, self.value = line, var, value
        self.action = ""      # "new", "saved" (already in the keyring), "skip"
        self.why = ""         # for "skip"
        self.name = ""
        self.provider = ""
        self.hint = mask(value) if value else ""
        self.note = ""


def classify(items):
    for it in items:
        if it.value is None:
            it.action, it.why = "skip", "its quoting can't be read for sure"
        elif not it.value:
            it.action, it.why = "skip", "empty"
        elif reserved_var(it.var):
            it.action, it.why = "skip", "keys never sets this variable"
        elif not detect.looks_like_key(it.value):
            it.action, it.why = "skip", "not a key"
        else:
            by_prefix = detect.provider_for(it.value)
            by_var = provider_for_var(it.var)
            if not by_prefix and not SECRET_VAR_RE.search(it.var):
                it.action, it.why = "skip", "not a key"
                continue
            it.action = "new"
            it.provider = by_prefix or by_var
            if by_prefix and by_var and display_provider(by_var) != by_prefix and it.var in _BY_VAR:
                it.note = "the key looks like %s's, though the variable says %s; filed under %s" % (
                    by_prefix, by_var, by_prefix)
            if not it.provider:
                it.action, it.why = "skip", "couldn't tell its provider"
    return items


def match_saved(store, items):
    """Point items whose secret is already in the keyring at that key's name.
    Only keys with the same masked hint are decrypted to compare."""
    entries = store.list()
    for it in items:
        if it.action != "new":
            continue
        for attrs in entries:
            if attrs.get("hint") == it.hint and attrs.get("name"):
                try:
                    same = store.secret(attrs["name"]) == it.value
                except KeysError:
                    same = False
                if same:
                    it.action, it.name, it.provider = "saved", attrs["name"], attrs.get("provider", "")
                    break


def name_new(items, taken, project=""):
    taken = set(taken)
    by_value = {}
    for it in items:
        if it.action != "new":
            continue
        if it.value in by_value:  # the same key under two variables: one key
            it.name, it.action = by_value[it.value].name, "same"
            continue
        it.name = detect.suggest_name(it.provider, taken)
        taken.add(it.name)
        by_value[it.value] = it


def plan_lines(items, shown):
    width = max([len(it.var) for it in items if it.action != "skip"] + [8])
    lines = ["From %s:" % shown]
    for it in items:
        if it.action == "new":
            what = "new key %s (%s)" % (it.name, it.provider)
        elif it.action == "saved":
            what = "already saved as %s" % it.name
        elif it.action == "same":
            what = "the same key as above, %s" % it.name
        else:
            continue
        lines.append("  %-*s  %-12s  %s" % (width, it.var, it.hint, what))
        if it.note:
            lines.append("  %-*s  %-12s  (%s)" % (width, "", "", it.note))
    skipped = [it for it in items if it.action == "skip"]
    if skipped:
        reasons = {}
        for it in skipped:
            reasons.setdefault(it.why, []).append(it.var)
        for why, names in reasons.items():
            lines.append("  left alone (%s): %s" % (why, ", ".join(names)))
    return lines


def confirm(question, default=False):
    if not sys.stdin.isatty():
        return None
    answer = input("%s [%s] " % (question, "Y/n" if default else "y/N")).strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def read_env(path):
    shown = os.path.relpath(path)
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_SIZE + 1)
    except FileNotFoundError:
        raise KeysError("no %s here; give the file: keys import path/to/.env" % shown)
    except OSError as e:
        raise KeysError("can't read %s: %s" % (shown, e.strerror or e))
    if len(data) > MAX_SIZE:
        raise KeysError("%s is too large for a .env file" % shown)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise KeysError("%s isn't a text file" % shown)


def cmd_import(store, args):
    path = os.path.abspath(args.file or ".env")
    shown = os.path.relpath(path)
    projects = parse_projects(args.project) if args.project else []
    text = read_env(path)

    items = classify([Item(*t) for t in dotenv.values(text)])
    keys = [it for it in items if it.action != "skip"]
    if not keys:
        say("No keys in %s to import." % shown)
        for line in plan_lines(items, shown)[1:]:
            say(line)
        return 0
    match_saved(store, items)
    name_new(items, [a.get("name") for a in store.list()])
    for line in plan_lines(items, shown):
        say(line)

    tracked = gitguard.status(path) == "tracked"
    if tracked:
        warn("git tracks %s, so these keys may already be in its history. Rotate them with each "
             "provider, then keys add -c --force NAME." % shown)

    new = [it for it in items if it.action == "new"]
    if args.dry_run:
        say("Dry run: nothing saved%s." % (", nothing changed in %s" % shown if args.move else ""))
        return 0

    if new:
        if not atrest.warn_before_saving():
            return 1
        if not args.yes:
            answer = confirm("Save %d key%s to GNOME Keyring?" % (len(new), "" if len(new) == 1 else "s"))
            if answer is None:
                raise KeysError("not a terminal: pass --yes to save them")
            if not answer:
                say("Nothing saved.")
                return 0
        for it in new:
            attrs = {"name": it.name, "provider": it.provider, "project": format_projects(projects),
                     "var": "" if it.var == default_var(it.provider) else it.var,
                     "created": dt.date.today().isoformat(), "expires": "", "hint": it.hint}
            store.store(attrs, it.value)
        say("Saved %s." % ", ".join(it.name for it in new))
    else:
        say("Every key here is already saved.")

    move = args.move
    if not move:
        move = bool(confirm("Take them out of %s, and name them in .keys so `keys run` sets them?" % shown))
    if not move:
        say("Left %s as it is. To finish the move later: keys import --move %s" % (shown, shown))
        return 0
    finish_move(path, text, [it for it in items if it.action != "skip"])
    return 0


def finish_move(path, text, moved):
    """Bind the moved variables in .keys beside the .env, then take their
    lines out of it. .keys first: if it can't be written, the .env stays."""
    shown = os.path.relpath(path)
    if os.path.islink(path):
        raise KeysError("%s is a symlink; the keys are saved, but take the values out of the file it points "
                        "to yourself" % shown)
    keys_path = os.path.join(os.path.dirname(path), projectfile.FILENAME)
    pairs = []
    for it in moved:
        if (it.var, it.name) not in pairs:
            pairs.append((it.var, it.name))
    added = add_to_keys_file(keys_path, pairs)
    if added:
        say("Named them in %s: %s" % (os.path.relpath(keys_path), ", ".join("%s=%s" % p for p in added)))
    new_text, removed = dotenv.remove(text, {it.var for it in moved})
    if new_text.strip():
        dotenv.write_private(path, new_text)
        say("Took %s out of %s." % (", ".join(removed), shown))
    else:
        os.unlink(path)
        say("Removed %s: nothing else was in it." % shown)
    say("Run with them: keys run -- COMMAND (or keys env to write a .env again)")


__all__ = ["cmd_import", "provider_for_var"]
