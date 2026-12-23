"""Commands for managing keys: add, list, copy, edit, rm, and the panel's sniff."""

import datetime as dt
import getpass
import json
import os
import sys

from . import atrest, clipboard, detect, sysclip
from .model import (KeysError, case_twin, no_key, quoted, validate_new_name, display_provider, entry, format_projects, mask, parse_projects, validate_date, validate_name,
                    validate_provider, validate_var)
from .ui import say, warn


DEFAULT_TIMEOUT = 30
LAUNCHER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "keys")

def read_secret():
    if sys.stdin.isatty():
        secret = getpass.getpass("Secret (input hidden): ")
    else:
        secret = sys.stdin.readline()
        if secret.strip() and sys.stdin.read(4096).strip():
            raise KeysError("more than one line came in, and a key is one line; nothing was saved")
    secret = secret.strip()
    if not secret:
        raise KeysError("empty secret")
    if any(c.isspace() for c in secret):
        raise KeysError("the secret contains whitespace; paste only the key")
    return secret

def cmd_add(store, args):
    taken = {a.get("name") for a in store.list()}
    if args.name:
        if args.name not in taken:
            validate_new_name(args.name)
        if args.name in taken and not args.force:
            raise KeysError("a key named %r already exists (use --force to replace it)" % args.name)
        twin = None if args.name in taken else case_twin(args.name, taken)
        if twin:
            raise KeysError("a key named %r already exists; names differ only in case, so pick another name "
                            "(or keys add --force %s to replace it)" % (twin, twin))
    provider = validate_provider(args.provider) if args.provider else ""
    projects = parse_projects(args.project) if args.project is not None else None
    var = validate_var(args.var) if args.var else ""
    expires = validate_date(args.expires) if args.expires is not None else ""

    # The panel (the one caller of --expect-hint) shows this warning itself.
    if not args.expect_hint and not atrest.warn_before_saving():
        return 1
    secret = sysclip.read() if args.from_clipboard else read_secret()
    if args.from_clipboard and not detect.looks_like_key(secret):
        raise KeysError("the clipboard doesn't look like an API key (one word, 16 to 512 characters)")
    if args.expect_hint and mask(secret) != args.expect_hint:
        raise KeysError("the clipboard changed since it was checked; copy the key again")

    detected = detect.provider_for(secret)
    old = store.get(args.name) if args.name in taken else None
    if old:
        # Replacing (a rotated key): what the key is for stays, unless the
        # command says otherwise. The expiry belonged to the old secret.
        provider = provider or old.get("provider", "")
        if projects is None:
            projects = parse_projects(old.get("project", ""), strict=False)
        var = var or old.get("var", "")
        if detected and not args.provider and display_provider(detected) != display_provider(provider):
            warn("the new key looks like %s, but %s is filed under %s; kept %s "
                 "(change it with keys edit %s --provider %s)" % (detected, args.name, provider, provider,
                                                                   args.name, detected))
    if not provider:
        provider = detected or ask_provider()
    projects = projects or []
    name = args.name or detect.suggest_name(provider, taken)
    existing = name in taken

    attrs = {
        "name": name,
        "provider": provider,
        "project": format_projects(projects),
        "var": var,
        "created": dt.date.today().isoformat(),
        "expires": expires,
        "hint": mask(secret),
    }
    if existing:
        store.replace(name, attrs, secret)
        forget_check(name)  # a new secret: the old check says nothing about it
    else:
        store.store(attrs, secret)
    e = entry(attrs)
    how = " (recognised from the key)" if detected and not args.provider else ""
    say("%s %s: %s%s, %s, as %s" % ("Replaced" if existing else "Added", name, provider, how, e["hint"], e["var"]))
    if projects:
        say("  Projects: %s" % ", ".join(projects))
    if not args.name:
        say("  Rename it with: keys edit %s --rename NEW_NAME" % name)
    if old:
        say("  A .env that keys env wrote still has the old key: there, keys env --replace")
    if old and old.get("expires") and not expires:
        say("  The old key's expiry (%s) was cleared; if this one expires: keys edit %s --expires YYYY-MM-DD"
            % (old["expires"], name))

    if not args.from_clipboard and sys.stdin.isatty() and sysclip.in_history(secret):
        warn("Omarchy's clipboard history has this key from when you copied it. Open the history (Super+Ctrl+V), "
             "select it and press Delete. Next time, keys add -c does that for you.")
    if args.from_clipboard:
        removed, clip = sysclip.scrub(secret)
        if removed:
            say("  Removed it from Omarchy's clipboard history")
        if clip == "restored":
            say("  The clipboard holds what you copied before the key again")
        elif clip == "cleared":
            say("  Emptied the clipboard")
        if removed is None and sysclip.in_history(secret):
            warn("Omarchy's clipboard history recorded this key when you copied it. Open the history "
                 "(Super+Ctrl+V), select the entry and press Delete.")

def forget_check(name, rename=None):
    from . import check
    try:
        check.forget(name, rename=rename)
    except OSError as e:
        warn("couldn't update the last check of %s (%s): keys check says how it is now" % (name, e.strerror))

def ask_provider():
    if not sys.stdin.isatty():
        raise KeysError("couldn't tell the provider from the key; pass --provider")
    answer = input("Provider (not recognised from the key): ").strip()
    return validate_provider(answer)

def sorted_entries(store, project=None):
    entries = [entry(a) for a in store.list()]
    if project:
        entries = [e for e in entries if project in e["projects"]]
    return sorted(entries, key=lambda e: (e["provider"].lower(), e["name"].lower()))

def public(e, checked=None):
    """What `list --json` exposes: no internal flags. `check`: the last
    `keys check` result (status, detail, date), when there is one."""
    out = {k: e[k] for k in ("name", "provider", "projects", "project", "var",
                             "created", "expires", "expiry", "hint")}
    from .check import can_check
    out["checkable"] = can_check(e["provider"])
    result = (checked or {}).get(e["name"])
    if isinstance(result, dict) and result.get("status") in ("ok", "invalid", "refused"):
        out["check"] = {k: str(result.get(k, ""))[:120] for k in ("status", "detail", "checked")}
    return out

def cmd_list(store, args):
    entries = sorted_entries(store, args.project)
    if args.json:
        from .check import load_results
        checked = load_results()
        json.dump([public(e, checked) for e in entries], sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
        return
    if not entries:
        if args.project:
            say("No keys in project %s. Tag one with: keys edit NAME --add-project PROJECT" % quoted(args.project))
        else:
            say("No keys yet. Copy one from your provider, then: keys add -c")
        return
    rows = [{
        "name": e["name"], "provider": e["provider"], "projects": ", ".join(e["projects"]),
        "var": e["var"], "hint": e["hint"], "expires": e["expires"],
        "_flag": {"expired": "EXPIRED", "soon": "expires soon"}.get(e["expiry"], ""),
    } for e in entries]
    cols = ("name", "provider", "projects", "var", "hint", "expires")
    widths = {c: max(len(c), *(len(r[c]) for r in rows)) for c in cols}
    say("  ".join(c.upper().ljust(widths[c]) for c in cols).rstrip())
    for r in rows:
        line = "  ".join(r[c].ljust(widths[c]) for c in cols).rstrip()
        say(line + ("  " + r["_flag"] if r["_flag"] else ""))

def cmd_rm(store, args):
    name = validate_name(args.name)
    attrs = store.get(name)
    if not attrs:
        raise no_key(name)
    if not args.yes:
        if not sys.stdin.isatty():
            raise KeysError("refusing to remove without --yes when not interactive")
        answer = input("Remove %s (%s, %s)? [y/N] " % (name, attrs.get("provider"), attrs.get("hint")))
        if answer.strip().lower() not in ("y", "yes"):
            say("Kept.")
            return
    store.remove(name)
    forget_check(name)
    say("Removed %s" % name)
    say("  It still works at its provider until you delete it there. Repos whose .keys names it need another.")

def cmd_copy(store, args):
    name = validate_name(args.name)
    timeout = max(5, min(args.timeout, 600))
    secret = store.secret(name)
    clipboard.copy(secret, timeout, LAUNCHER)
    hint = (store.get(name) or {}).get("hint", "")
    say("Copied %s (%s); it leaves the clipboard in %ds" % (name, hint, timeout))

def cmd_edit(store, args):
    name = validate_name(args.name)
    attrs = store.get(name)
    if not attrs:
        raise no_key(name)
    new = dict(attrs)
    changes = []

    if args.rename:
        validate_new_name(args.rename)
        if args.rename != name and store.get(args.rename):
            raise KeysError("a key named %r already exists" % args.rename)
        twin = case_twin(args.rename, {a.get("name") for a in store.list()} - {name})
        if twin:
            raise KeysError("a key named %r already exists; names that differ only in case would look like one key"
                            % twin)
        new["name"] = args.rename
        changes.append("renamed to %s" % args.rename)
    if args.provider:
        new["provider"] = validate_provider(args.provider)
        changes.append("provider %s" % args.provider)

    if args.project is not None or args.add_project or args.remove_project:
        tags = parse_projects(args.project) if args.project is not None \
            else parse_projects(attrs.get("project", ""), strict=False)
        for tag in parse_projects(",".join(args.add_project or [])):
            if tag not in tags:
                tags.append(tag)
        for tag in parse_projects(",".join(args.remove_project or [])):
            if tag in tags:
                tags.remove(tag)
        new["project"] = format_projects(sorted(tags, key=str.lower))
        changes.append("projects: %s" % (", ".join(parse_projects(new["project"])) or "none"))

    if args.var is not None:
        new["var"] = "" if args.var == "auto" else validate_var(args.var)
        changes.append("variable %s" % entry(new)["var"] + (" (from the provider)" if args.var == "auto" else ""))

    if args.no_expiry:
        new["expires"] = ""
        changes.append("no expiry")
    elif args.expires:
        new["expires"] = validate_date(args.expires)
        changes.append("expires %s" % new["expires"])

    if not changes:
        raise KeysError("nothing to change; see keys edit --help")
    if store.get(name) != attrs:
        raise KeysError("%s changed meanwhile; nothing was changed here. Try again" % name)
    store.update(name, new)
    if new.get("provider") != attrs.get("provider"):
        forget_check(name)  # it was asked of another provider
    if new["name"] != name:
        forget_check(name, rename=new["name"])
    say("Updated %s: %s" % (name, "; ".join(changes)))
    if new["name"] != name:
        say("  Repos whose .keys says %s need the new name there" % name)

def sniff():
    """For the panel: what's on the clipboard, as a would-be key. No secret out.

    {"ok": true, "provider": "OpenRouter", "name": "openrouter",
     "hint": "sk-…a3f2", "var": "OPENROUTER_API_KEY"}, or {"ok": false, "reason": ...}
    """
    from .stores import open_store
    try:
        secret = sysclip.read()
    except KeysError as e:
        return {"ok": False, "reason": "empty", "message": str(e)}
    if not secret:
        return {"ok": False, "reason": "empty"}
    if not detect.looks_like_key(secret):
        return {"ok": False, "reason": "not-a-key"}
    provider = detect.provider_for(secret) or ""
    try:
        taken = {a.get("name") for a in open_store(prompt=False).list()}
    except Exception:
        taken = set()
    from .model import default_var
    return {"ok": True, "provider": provider, "hint": mask(secret),
            "name": detect.suggest_name(provider, taken) if provider else "",
            "var": default_var(provider) if provider else ""}
