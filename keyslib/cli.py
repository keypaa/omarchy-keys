"""The `keys` command line."""

import argparse
import datetime as dt
import getpass
import json
import os
import sys

from . import clipboard, dotenv, gitguard, inject, projectfile
from .model import (KeysError, PROVIDER_NAMES, VERSION, entry, format_projects, mask, parse_projects,
                    validate_date, validate_name, validate_provider, validate_var)

DEFAULT_TIMEOUT = 30
LAUNCHER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "keys")

EPILOG = """examples:
  keys add openrouter --provider OpenRouter --project inkling,detector
  keys list --project inkling
  keys copy openrouter
  keys edit openrouter --add-project sightline --expires 2027-06-30
  keys rm openrouter

  keys run inkling -- python train.py     run with the project's keys set
  keys env inkling                        write them into ./.env (0600)
  keys init inkling                       write a .keys file naming them, then
  keys run -- python train.py             ...use it from anywhere in the repo

Secrets are read from a hidden prompt or stdin, never from arguments, and no
command prints one."""


def say(message):
    print(message)


def warn(message):
    print("keys: %s" % message, file=sys.stderr)


# ---- add / list / copy / rm ------------------------------------------------

def read_secret():
    if sys.stdin.isatty():
        secret = getpass.getpass("Secret (input hidden): ")
    else:
        secret = sys.stdin.readline()
    secret = secret.strip()
    if not secret:
        raise KeysError("empty secret")
    if any(c.isspace() for c in secret):
        raise KeysError("the secret contains whitespace; paste only the key")
    return secret


def cmd_add(store, args):
    name = validate_name(args.name)
    provider = validate_provider(args.provider)
    projects = parse_projects(args.project)
    var = validate_var(args.var) if args.var else ""
    expires = validate_date(args.expires)
    existing = store.get(name)
    if existing and not args.force:
        raise KeysError("a key named %r already exists (use --force to replace it)" % name)
    secret = read_secret()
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
        store.remove(name)
    store.store(attrs, secret)
    e = entry(attrs)
    say("%s %s (%s) as %s" % ("Replaced" if existing else "Added", name, e["hint"], e["var"]))
    if not var:
        say("  The variable name comes from the provider; change it with: keys edit %s --var NAME" % name)


def sorted_entries(store, project=None):
    entries = [entry(a) for a in store.list()]
    if project:
        entries = [e for e in entries if project in e["projects"]]
    return sorted(entries, key=lambda e: (e["provider"].lower(), e["name"].lower()))


def public(e):
    """What `list --json` exposes: no internal flags."""
    return {k: e[k] for k in ("name", "provider", "projects", "project", "var",
                              "created", "expires", "expiry", "hint")}


def cmd_list(store, args):
    entries = sorted_entries(store, args.project)
    if args.json:
        json.dump([public(e) for e in entries], sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
        return
    if not entries:
        if args.project:
            say("No keys in project %r. Tag one with: keys edit NAME --add-project %s" % (args.project, args.project))
        else:
            say("No keys yet. Add one with: keys add NAME --provider PROVIDER")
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
        raise KeysError("no key named %r" % name)
    if not args.yes:
        if not sys.stdin.isatty():
            raise KeysError("refusing to remove without --yes when not interactive")
        answer = input("Remove %s (%s, %s)? [y/N] " % (name, attrs.get("provider"), attrs.get("hint")))
        if answer.strip().lower() not in ("y", "yes"):
            say("Kept.")
            return
    store.remove(name)
    say("Removed %s" % name)


def cmd_copy(store, args):
    name = validate_name(args.name)
    timeout = max(5, min(args.timeout, 600))
    secret = store.secret(name)
    clipboard.copy(secret, timeout, LAUNCHER)
    hint = (store.get(name) or {}).get("hint", "")
    say("Copied %s (%s); the clipboard clears in %ds" % (name, hint, timeout))


# ---- edit -------------------------------------------------------------------

def cmd_edit(store, args):
    name = validate_name(args.name)
    attrs = store.get(name)
    if not attrs:
        raise KeysError("no key named %r" % name)
    new = dict(attrs)
    changes = []

    if args.rename:
        validate_name(args.rename)
        if args.rename != name and store.get(args.rename):
            raise KeysError("a key named %r already exists" % args.rename)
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
    store.update(name, new)
    say("Updated %s: %s" % (name, "; ".join(changes)))


# ---- run / env ----------------------------------------------------------------

def resolve(store, project):
    """-> (bindings, keys_file). A named project wins; otherwise the nearest .keys."""
    if project:
        return inject.from_project(store, project), None
    path = projectfile.find()
    if path is None:
        raise KeysError("no project given, and no %s file here or in a parent folder. Name a project "
                        "(keys run PROJECT -- ...), or create one with: keys init PROJECT" % projectfile.FILENAME)
    return projectfile.bindings(store, path), path


def cmd_run(store, args):
    bindings, keys_file = resolve(store, args.project)
    if args.dry_run:
        if keys_file:
            say("From %s:" % os.path.relpath(keys_file))
        for line in inject.describe(bindings):
            say(line)
        say("-> %s" % " ".join(args.command) if args.command else "(no command given)")
        return
    if not args.quiet:
        inject.warn_expiry(bindings, warn)
    inject.run(store, bindings, args.command, args.quiet, warn)


def cmd_env(store, args):
    bindings, keys_file = resolve(store, args.project)
    # With a .keys file, the .env goes beside it (the project root), not in
    # whatever subfolder you happen to be in.
    path = args.output or os.path.join(os.path.dirname(keys_file) if keys_file else ".", ".env")
    source = "keys env %s" % args.project if args.project else os.path.relpath(keys_file)
    shown = os.path.relpath(path)
    variables = [b.var for b in bindings]

    if args.remove:
        text = dotenv.read(path)
        new, removed = dotenv.remove(text or "", set(variables))
        if not removed:
            say("Nothing to remove: %s has none of %s" % (shown, ", ".join(variables)))
            return
        dotenv.write_private(path, new)
        say("Removed %s from %s" % (", ".join(removed), shown))
        return

    if args.dry_run:
        say("Would write to %s, from %s:" % (shown, source))
        for line in inject.describe(bindings):
            say("  " + line)
        state = gitguard.status(path)
        say({"outside": "Not in a git repository.",
             "ignored": "git ignores it.",
             "tracked": "git TRACKS it: refused unless --force.",
             "exposed": "git would commit it: refused unless --add-gitignore or --force."}[state])
        return

    gitguard.ensure_safe(path, add_gitignore=args.add_gitignore, force=args.force, say=say)
    inject.warn_expiry(bindings, warn)
    values = inject.secrets(store, bindings)
    text = dotenv.read(path) or ""
    new, updated, added = dotenv.merge(text, values, "# Added by keys (%s)" % source)
    try:
        loose = dotenv.write_private(path, new)
    except FileNotFoundError:
        raise KeysError("no such directory: %s" % os.path.dirname(shown))
    parts = (["added " + ", ".join(added)] if added else []) + (["updated " + ", ".join(updated)] if updated else [])
    say("Wrote %s: %s" % (shown, "; ".join(parts)))
    if loose is not None:
        say("  Tightened its permissions from %o to 600" % loose)


def cmd_init(store, args):
    path = args.output
    shown = os.path.relpath(path)
    if os.path.exists(path) and not args.force:
        raise KeysError("%s already exists (use --force to replace it)" % shown)
    bindings = inject.from_project(store, args.project)
    with open(path, "w", encoding="utf-8") as f:
        f.write(projectfile.render(bindings))
    say("Wrote %s with %s" % (shown, ", ".join("%s=%s" % (b.var, b.name) for b in bindings)))
    say("  It names keys, never secrets: commit it. Then: keys run -- COMMAND, or keys env")


# ---- parser -----------------------------------------------------------------

def parser():
    p = argparse.ArgumentParser(
        prog="keys", description="API keys in GNOME Keyring, one keystroke away.",
        epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version="keys %s" % VERSION)
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    a = sub.add_parser("add", help="save a key (secret from a hidden prompt or stdin)")
    a.add_argument("name")
    a.add_argument("--provider", required=True, help="e.g. OpenRouter, OpenAI, HuggingFace")
    a.add_argument("--project", default="", help="comma-separated projects that use the key")
    a.add_argument("--var", help="environment variable name (default: from the provider)")
    a.add_argument("--expires", default="", metavar="YYYY-MM-DD")
    a.add_argument("--force", action="store_true", help="replace an existing key")

    ls = sub.add_parser("list", aliases=["ls"], help="list keys, masked")
    ls.add_argument("--json", action="store_true", help="machine-readable output")
    ls.add_argument("--project", help="only keys in this project")

    c = sub.add_parser("copy", aliases=["cp"], help="copy a key to the clipboard")
    c.add_argument("name")
    c.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, metavar="SECONDS",
                   help="clear the clipboard after this long (default 30)")

    e = sub.add_parser("edit", help="change a key's metadata (the secret is not touched)")
    e.add_argument("name")
    e.add_argument("--rename", metavar="NEW_NAME")
    e.add_argument("--provider")
    e.add_argument("--project", help="replace the projects (comma-separated; '' for none)")
    e.add_argument("--add-project", action="append", metavar="PROJECT")
    e.add_argument("--remove-project", action="append", metavar="PROJECT")
    e.add_argument("--var", help="environment variable name, or 'auto' to follow the provider")
    x = e.add_mutually_exclusive_group()
    x.add_argument("--expires", metavar="YYYY-MM-DD")
    x.add_argument("--no-expiry", action="store_true")

    rn = sub.add_parser("run", help="run a command with a project's keys in its environment",
                        usage="keys run [PROJECT] [--dry-run] [-q] -- COMMAND [ARGS...]")
    rn.add_argument("project", nargs="?", help="default: the nearest .keys file")
    rn.add_argument("--dry-run", action="store_true", help="show which keys would be set, read none")
    rn.add_argument("-q", "--quiet", action="store_true", help="say nothing on stderr")

    ev = sub.add_parser("env", help="write a project's keys into a .env file")
    ev.add_argument("project", nargs="?", help="default: the nearest .keys file")
    ev.add_argument("-o", "--output", metavar="PATH",
                    help="default: .env beside the .keys file, or in the current folder")
    ev.add_argument("--remove", action="store_true", help="take the project's variables out instead")
    ev.add_argument("--add-gitignore", action="store_true", help="ignore the file in git if it isn't")
    ev.add_argument("--force", action="store_true", help="write even where git would commit it")
    ev.add_argument("--dry-run", action="store_true", help="show what would be written, read no secret")

    it = sub.add_parser("init", help="write a .keys project file from a project's keys")
    it.add_argument("project")
    it.add_argument("-o", "--output", default=projectfile.FILENAME, metavar="PATH", help="default: ./.keys")
    it.add_argument("--force", action="store_true", help="replace an existing file")

    r = sub.add_parser("rm", aliases=["remove"], help="remove a key")
    r.add_argument("name")
    r.add_argument("-y", "--yes", action="store_true", help="don't ask")
    return p


COMMANDS = {"add": cmd_add, "list": cmd_list, "ls": cmd_list, "copy": cmd_copy, "cp": cmd_copy,
            "edit": cmd_edit, "run": cmd_run, "env": cmd_env, "init": cmd_init, "rm": cmd_rm, "remove": cmd_rm}


def complete(store, what):
    """Words for shell completion, one per line: names, never values.

    Silent on any failure (a locked keyring, no D-Bus): a completion that
    prints an error into the user's command line is worse than none.
    """
    try:
        if what == "providers":
            words = PROVIDER_NAMES
        else:
            if store is None:
                from .store import KeyringStore
                store = KeyringStore()
            entries = [entry(a) for a in store.list()]
            if what == "names":
                words = sorted(e["name"] for e in entries)
            elif what == "projects":
                words = sorted({p for e in entries for p in e["projects"]}, key=str.lower)
            else:
                words = []
        for word in words:
            print(word)
    except Exception:
        pass
    return 0


def split_command(argv):
    """`keys run inkling -- npm dev` -> (['run', 'inkling'], ['npm', 'dev']).

    Everything after the first `--` is the command, untouched, so its own
    flags never reach keys' parser.
    """
    if argv[:1] == ["run"] and "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1:]
    return argv, None


def main(argv=None, store=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["_hold"]:
        clipboard.hold(int(argv[1]))
        return 0
    if argv[:1] == ["_complete"]:
        return complete(store, argv[1] if len(argv) > 1 else "")
    argv, command = split_command(argv)
    p = parser()
    args = p.parse_args(argv)
    if args.cmd == "run":
        if command is None:
            p.error("keys run needs `--` before the command: keys run [PROJECT] -- COMMAND [ARGS...]")
        args.command = command
        handler = cmd_run
    else:
        handler = COMMANDS[args.cmd]
    try:
        if store is None:
            from .store import KeyringStore
            store = KeyringStore()
        handler(store, args)
    except KeysError as e:
        warn(str(e))
        return 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    return 0
