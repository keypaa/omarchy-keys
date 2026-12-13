"""keys scan: report keys sitting in plain text, with the fix for each file."""

import json
import os

from . import scan
from .model import KeysError, display_provider
from .ui import say


def _shown(path):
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
    lines = []
    if kind == "env":
        lines.append("keys import --move %s" % shown)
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


def cmd_scan(store, args):
    roots = args.paths or ["."]
    for root in roots:
        if not os.path.exists(root):
            raise KeysError("no such file or folder: %s" % root)
    with_history = not args.paths and not args.no_history
    findings, state = scan.scan(roots, saved_secrets(store), include_history=with_history)

    if args.json:
        print(json.dumps({"files": state["files"], "looked": state["looked"], "stopped": state["stopped"], "history": with_history,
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
        say("%d key%s in plain text, in %d file%s (looked at %s):" % (
            len(findings), "" if len(findings) == 1 else "s", len(files), "" if len(files) == 1 else "s", where))
        for path in files:
            hits = [f for f in findings if f["path"] == path]
            say("")
            say("  %s%s" % (_shown(path), "  (shell history)" if hits[0]["kind"] == "history" else ""))
            width = max(len(str(h["line"])) for h in hits)
            for h in hits:
                what = h["name"] or "an unsaved %s key" % h["provider"]
                say("    line %*d  %s  %s" % (width, h["line"], what, h["hint"]))
            say("    Fix: %s" % fix_for(path, hits[0]["kind"], hits[0]["tracked"], hits))
    if state["stopped"]:
        say("Stopped after {:,} files; scan a narrower folder: keys scan PATH".format(scan.MAX_FILES))
    return 1 if findings else 0


__all__ = ["cmd_scan"]
