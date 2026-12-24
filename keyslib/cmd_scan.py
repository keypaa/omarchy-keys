"""keys scan: report keys sitting in plain text, with the fix for each file."""

import json
import os
import shlex

from . import atrest, detect, nudge, scan
from .model import KeyringLocked, KeysError, display_provider, quoted
from .ui import count, printable, say, warn


def _shown(path):
    return printable(_short(path))


def _short(path):
    rel = os.path.relpath(path)
    if not rel.startswith(".."):
        return rel
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def saved_secrets(store):
    """name -> (secret, provider), in memory only, for exact matching."""
    out = {}
    for attrs in store.list():
        name = attrs.get("name")
        if not name:
            continue
        try:
            out[name] = (store.secret(name), display_provider(attrs.get("provider", "")))
        except KeyringLocked:
            raise  # not "no keys found": it couldn't look
        except KeysError:
            continue
    return out


def fix_for(path, kind, tracked, hits):
    shown = _shown(path)
    unsaved = any(h["name"] is None for h in hits)
    if kind == "history":
        return ("Shell history keeps what you typed: rotate %s with %s provider (then keys add -c --force "
                "NAME), and delete %s from %s." % ("this key" if len(hits) == 1 else "these keys",
                                                    "its" if len(hits) == 1 else "each",
                                                    "that line" if len(hits) == 1 else "those lines", shown))
    if kind == "keyring":
        fix = ("Don't edit or delete this file: it is GNOME Keyring's own, and taking lines out can break it, "
               "with every app's passwords in it. The keys show because the keyring has no password, so it isn't "
               "encrypted. To encrypt your keys: keys encrypt (%s)" % atrest.HELP_URL)
        return fix + (" git tracks this file, so everything in it is in its history: stop tracking it, and "
                      "replace those keys with their providers." if tracked else "")
    lines = []
    if kind == "env":
        lines.append("keys import --move %s" % shlex.quote(shown.replace("~", os.path.expanduser("~"), 1) if shown.startswith("~/") else shown))
    elif kind == "keys-env":
        lines.append("Written by keys env: keys env --remove when done with it, or use keys run instead.")
    else:
        lines.append("Read %s from the environment instead (keys run), and take %s out of this file%s." % (
            "it" if len(hits) == 1 else "them", "it" if len(hits) == 1 else "them",
            "; save an unsaved key first with keys add" if unsaved else ""))
    if tracked:
        lines.append("git tracks this file, so %s in its history: rotate %s." % (
            "the key is" if len(hits) == 1 else "the keys are", "it" if len(hits) == 1 else "them"))
    return " ".join(lines)


def scan_commit(store, as_json):
    """For the git hook: exits 1, which stops the commit, when it adds a key."""
    try:
        if store is None:
            from .stores import open_store
            store = open_store()
            store.on_unlock = nudge.just_unlocked
        secrets = saved_secrets(store)
    except KeysError as e:  # it mustn't stop every commit
        secrets = {}
        warn("%s, so only keys in a known format were looked for"
             % ("your keys are locked (keys unlock)" if isinstance(e, KeyringLocked) else e))
    findings, state = scan.scan_staged(os.getcwd(), secrets)
    if as_json:
        print(json.dumps({"files": state["files"], "looked": state["looked"], "unread": state["unread"],
                          "findings": findings}, indent=2))
        return 1 if findings else 0
    for path in state["unread"]:
        warn("not searched, too large or unreadable: %s" % printable(path))
    if findings:
        # On stderr: some programs that commit show only that.
        warn("this commit would add %s in plain text:" % count(len(findings)))
        for f in findings:
            warn("  %s line %d  %s  %s" % (printable(f["path"]), f["line"], f["name"] or "an unsaved %s key" % f["provider"],
                                          f["hint"]))
        warn("Take %s out, read %s from the environment (keys run), then git add the file again. "
             "If it isn't a real key: git commit --no-verify"
             % (("it", "it") if len(findings) == 1 else ("them", "them")))
        return 1
    return 0


def cmd_scan(store, args):
    if args.staged:
        if args.paths:
            raise KeysError("--staged looks at what git would commit, so it takes no path")
        return scan_commit(store, args.json)
    roots = args.paths or ["."]
    for root in roots:
        if not os.path.exists(root):
            raise KeysError("no such file or folder: %s" % (quoted(root) if detect.looks_like_secret(root) else root))
    with_history = not args.paths and not args.no_history
    findings, state = scan.scan(roots, saved_secrets(store), include_history=with_history)

    if args.json:
        print(json.dumps({"files": state["files"], "looked": state["looked"], "stopped": state["stopped"], "history": with_history,
                          "unread": state["unread"],
                          "findings": findings}, indent=2))
        return 1 if findings else 0

    where = "{:,} file{} ({:,} of them text){}".format(
        state["looked"], "" if state["looked"] == 1 else "s", state["files"],
        ", and your shell history" if with_history else "")
    if not findings:
        say("No keys in plain text (looked at %s)." % where)
    else:
        files = []
        for f in findings:
            if f["path"] not in files:
                files.append(f["path"])
        say("%s in plain text, in %s (looked at %s):" % (count(len(findings)), count(len(files), "file"), where))
        for path in files:
            hits = [f for f in findings if f["path"] == path]
            say("")
            say("  %s%s" % (_shown(path), {"history": "  (shell history)",
                                               "keyring": "  (the keyring itself)"}.get(hits[0]["kind"], "")))
            width = max(len(str(h["line"])) for h in hits)
            for h in hits:
                what = h["name"] or "an unsaved %s key" % h["provider"]
                say("    line %*d  %s  %s" % (width, h["line"], what, h["hint"]))
            say("    Fix: %s" % fix_for(path, hits[0]["kind"], hits[0]["tracked"], hits))
    for path in state["unread"]:
        say("Not searched, too large or unreadable: %s" % _shown(path))
    if state["stopped"]:
        say("Stopped after {:,} files; scan a narrower folder: keys scan PATH".format(scan.MAX_FILES))
    return 1 if findings else 0
