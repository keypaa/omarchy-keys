"""The `keys` command line."""

import argparse
import datetime as dt
import getpass
import json
import os
import re
import sys

from . import clipboard, detect, dotenv, gitguard, inject, projectfile, skill, sysclip
from .model import (KeysError, PROVIDER_NAMES, VERSION, entry, format_projects, mask, parse_projects,
                    validate_date, validate_name, validate_provider, validate_var)

DEFAULT_TIMEOUT = 30
LAUNCHER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "keys")

EPILOG = """examples:
  keys add                                paste a key; provider and name are recognised
  keys add --from-clipboard --project inkling   save the key you just copied
  keys add openrouter --provider OpenRouter --project inkling,detector
  keys list --project inkling
  keys copy openrouter
  keys edit openrouter --add-project sightline --expires 2027-06-30
  keys rm openrouter

  keys run inkling -- python train.py     run with the project's keys set
  keys env inkling                        write them into ./.env (0600)
  keys vars                               which variables this repo can use
  keys init --key openrouter              write a .keys file naming them, then
  keys run -- python train.py             ...use it from anywhere in the repo

  keys skill install                      teach your coding agents to use keys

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
    taken = {a.get("name") for a in store.list()}
    if args.name:
        validate_name(args.name)
        if args.name in taken and not args.force:
            raise KeysError("a key named %r already exists (use --force to replace it)" % args.name)
    provider = validate_provider(args.provider) if args.provider else ""
    projects = parse_projects(args.project)
    var = validate_var(args.var) if args.var else ""
    expires = validate_date(args.expires)

    secret = sysclip.read() if args.from_clipboard else read_secret()
    if args.from_clipboard and not detect.looks_like_key(secret):
        raise KeysError("the clipboard doesn't look like an API key (one word, 16 to 512 characters)")
    if args.expect_hint and mask(secret) != args.expect_hint:
        raise KeysError("the clipboard changed since it was checked; copy the key again")

    detected = detect.provider_for(secret)
    if not provider:
        provider = detected or ask_provider()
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
    else:
        store.store(attrs, secret)
    e = entry(attrs)
    how = " (recognised from the key)" if detected and not args.provider else ""
    say("%s %s: %s%s, %s, as %s" % ("Replaced" if existing else "Added", name, provider, how, e["hint"], e["var"]))
    if projects:
        say("  Projects: %s" % ", ".join(projects))
    if not args.name:
        say("  Rename it with: keys edit %s --rename NEW_NAME" % name)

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
    say("Copied %s (%s); it leaves the clipboard in %ds" % (name, hint, timeout))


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

def resolve(store, project, keys=None):
    """-> (bindings, keys_file). --key and a named project win; otherwise the nearest .keys."""
    if project or keys:
        bindings = inject.from_project(store, project) if project else []
        bindings += key_bindings(store, keys)
        inject.check_conflicts(bindings)
        return sorted(bindings, key=lambda b: b.var), None
    path = projectfile.find()
    if path is None:
        raise KeysError("no .keys file here or in a parent folder. For this command only: "
                        "keys run --key NAME -- COMMAND (names: keys vars). For a repo: keys init --key NAME")
    return projectfile.bindings(store, path), path


def cmd_run(store, args):
    bindings, keys_file = resolve(store, args.project, args.key)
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
    bindings, keys_file = resolve(store, args.project, args.key)
    # With a .keys file, the .env goes beside it (the project root), not in
    # whatever subfolder you happen to be in.
    path = args.output or os.path.join(os.path.dirname(keys_file) if keys_file else ".", ".env")
    source = ("keys env %s" % " ".join(([args.project] if args.project else []) +
                                       ["--key " + k for k in args.key or []])
              if not keys_file else os.path.relpath(keys_file))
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


def cmd_vars(store, args):
    """Which variables are available here, and from which keys. Reads no secret."""
    entries = {e["name"]: e for e in (entry(a) for a in store.list())}
    keys_file = None
    if args.project:
        source = "project %s" % args.project
        rows = [(b.var, entries[b.name]) for b in inject.from_project(store, args.project)]
        missing = []
    else:
        keys_file = projectfile.find()
        if keys_file:
            source = os.path.relpath(keys_file)
            pairs = projectfile.load(keys_file)
            rows = [(v, entries[n]) for v, n in pairs if n in entries]
            missing = [(v, n) for v, n in pairs if n not in entries]
        else:
            source = "all keys (no .keys file here or above)"
            rows = sorted(((e["var"], e) for e in entries.values()), key=lambda r: (r[0], r[1]["name"]))
            missing = []

    if args.json:
        json.dump({
            "source": source,
            "keys_file": keys_file,
            "vars": [{"var": v, "key": e["name"], "provider": e["provider"], "projects": e["projects"],
                      "hint": e["hint"], "expiry": e["expiry"]} for v, e in rows],
            "missing": [{"var": v, "key": n} for v, n in missing],
        }, sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
        return

    say("From %s:" % source)
    if not rows and not missing:
        say("  No keys yet. Add one with: keys add")
        return
    width = max([len(v) for v, _ in rows] + [len(v) for v, _ in missing] + [3])
    for v, e in rows:
        flag = {"expired": "  EXPIRED", "soon": "  expires soon"}.get(e["expiry"], "")
        tags = "  [%s]" % ", ".join(e["projects"]) if not keys_file and not args.project and e["projects"] else ""
        say("  %s  <- %s (%s)%s%s" % (v.ljust(width), e["name"], e["provider"], tags, flag))
    for v, n in missing:
        say("  %s  <- %s  MISSING: add it with keys add %s" % (v.ljust(width), n, n))
    if not keys_file and not args.project:
        say("Wire a repo to some of them with: keys init --key NAME [--key NAME=VAR ...]")


def cmd_projects(store, args):
    entries = [entry(a) for a in store.list()]
    projects = {}
    for e in entries:
        for p in e["projects"]:
            projects.setdefault(p, []).append(e)
    names = sorted(projects, key=str.lower)
    if args.json:
        json.dump([{"project": p, "keys": sorted(e["name"] for e in projects[p]),
                    "vars": sorted(e["var"] for e in projects[p])} for p in names], sys.stdout)
        sys.stdout.write("\n")
        return
    if not names:
        say("No projects yet. Tag a key with: keys edit NAME --add-project PROJECT")
        return
    width = max(len(p) for p in names)
    for p in names:
        say("%s  %s" % (p.ljust(width), ", ".join("%s (%s)" % (e["name"], e["var"])
                                                   for e in sorted(projects[p], key=lambda e: e["var"]))))


def repo_root():
    top = gitguard._git(os.getcwd(), "rev-parse", "--show-toplevel")
    return top.stdout.strip() if top is not None and top.returncode == 0 else os.getcwd()


def write_keys_file(path, text):
    """Write .keys through a new file renamed into place: a symlink planted at
    the path is replaced, never followed."""
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileNotFoundError:
        raise KeysError("no such directory: %s" % os.path.dirname(os.path.relpath(path)))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def key_bindings(store, specs, entries=None):
    """`--key NAME[=VAR]` options -> bindings. Reads no secret."""
    if entries is None:
        entries = {e["name"]: e for e in (entry(a) for a in store.list())}
    bindings = []
    for spec in specs or []:
        name, _, var = spec.partition("=")
        validate_name(name)
        if name not in entries:
            raise KeysError("no key named %r (see keys list)" % name)
        e = entries[name]
        var = validate_var(var) if var else e["var"]
        bindings.append(inject.Binding(var, name, e["hint"], e["expiry"], e["expires"]))
    return bindings


def init_bindings(store, args, root):
    """The bindings `keys init` writes: a project, --key options, or a guess."""
    entries = {e["name"]: e for e in (entry(a) for a in store.list())}
    bindings = []
    if args.project:
        bindings += inject.from_project(store, args.project)
    bindings += key_bindings(store, args.key, entries)
    if bindings:
        return bindings, None

    # Neither: a project named like the repo is almost certainly the one.
    folder = os.path.basename(root)
    known = sorted({p for e in entries.values() for p in e["projects"]}, key=str.lower)
    match = next((p for p in known if p.lower() == folder.lower()), None)
    if match:
        return inject.from_project(store, match), match
    raise KeysError("which keys does this project need? Either:\n"
                    "  keys init PROJECT                 (projects: %s)\n"
                    "  keys init --key NAME [--key NAME=VAR ...]   (see keys vars)"
                    % (", ".join(known) or "none yet"))


def cmd_init(store, args):
    root = repo_root()
    in_repo = projectfile.git_top(os.getcwd()) is not None
    path = args.output or os.path.join(root, projectfile.FILENAME)
    shown = os.path.relpath(path)
    bindings, guessed = init_bindings(store, args, root)
    inject.check_conflicts(bindings)

    home = os.path.realpath(os.path.expanduser("~"))
    if not args.output and not in_repo and os.path.realpath(root) == home:
        # ~/.keys would apply to every folder under home that isn't a repo.
        raise KeysError("not writing ~/.keys: it would give these keys to every command run under your "
                        "home folder outside a repo. For one command: keys run --key NAME -- COMMAND. "
                        "To do it anyway: keys init ... -o ~/.keys")

    if os.path.islink(path):
        # A repo could ship .keys -> ~/.bashrc; writing through it would clobber that.
        raise KeysError("%s is a symlink; remove it, then run keys init again" % shown)
    if os.path.exists(path) and not args.force:
        # Adding to an existing file: append what's new, never silently rebind.
        current = dict(projectfile.load(path))
        clashes = [b for b in bindings if b.var in current and current[b.var] != b.name]
        if clashes:
            raise KeysError("%s already binds %s; use --force to rewrite the file" % (
                shown, ", ".join("%s to %s" % (b.var, current[b.var]) for b in clashes)))
        new = [b for b in bindings if b.var not in current]
        if not new:
            say("%s already has %s" % (shown, ", ".join(b.var for b in bindings)))
            return
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if text and not text.endswith("\n"):
            text += "\n"
        write_keys_file(path, text + "".join("%s=%s\n" % (b.var, b.name) for b in new))
        say("Added to %s: %s" % (shown, ", ".join("%s=%s" % (b.var, b.name) for b in new)))
        return

    if guessed:
        say("Using project %r, named like this folder" % guessed)
    write_keys_file(path, projectfile.render(bindings))
    say("Wrote %s with %s" % (shown, ", ".join("%s=%s" % (b.var, b.name) for b in bindings)))
    if in_repo:
        say("  It names keys, never secrets: commit it. Then: keys run -- COMMAND, or keys env")
    else:
        say("  Not in a git repository: it applies here and in every folder below. "
            "Then: keys run -- COMMAND, or keys env")


def cmd_skill(store, args):
    if args.action == "status":
        rows = skill.status(repo_root())
        width = max(len(w) for w, _ in rows)
        for where, state in rows:
            say("%s  %s" % (where.ljust(width), state))
        return
    root = repo_root()
    if args.action == "install":
        if args.project:
            say("Installing the keys skill into %s:" % root)
            skill.install_project(root, say=say)
            say("Commit .agents/skills/keys and .claude/skills/keys so every agent in this repo gets it.")
        else:
            only = set(args.harness.split(",")) if args.harness else None
            say("Linking the keys skill into your agent harnesses:")
            skill.install_user(only, say=say)
            say("Agents pick it up in their next session.")
    else:
        if args.project:
            skill.uninstall_project(root, say=say)
        else:
            skill.uninstall_user(say=say)


def cmd_doctor(store, args):
    from . import doctor

    def factory():
        if store is not None:
            return store
        from .store import KeyringStore
        return KeyringStore()

    findings = doctor.run_checks(factory)
    if args.json:
        json.dump([f.as_dict() for f in findings], sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
        return 1 if any(f.status == doctor.FAIL for f in findings) else 0
    say("keys %s doctor\n" % VERSION)
    return doctor.report(findings, say, color=sys.stdout.isatty())


def sniff():
    """For the panel: what's on the clipboard, as a would-be key. No secret out.

    {"ok": true, "provider": "OpenRouter", "name": "openrouter",
     "hint": "sk-…a3f2", "var": "OPENROUTER_API_KEY"}, or {"ok": false, "reason": ...}
    """
    from .store import KeyringStore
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
        taken = {a.get("name") for a in KeyringStore().list()}
    except Exception:
        taken = set()
    from .model import default_var
    return {"ok": True, "provider": provider, "hint": mask(secret),
            "name": detect.suggest_name(provider, taken) if provider else "",
            "var": default_var(provider) if provider else ""}


# ---- parser -----------------------------------------------------------------

def parser():
    p = argparse.ArgumentParser(
        prog="keys", description="API keys in GNOME Keyring, one keystroke away.",
        epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version="keys %s" % VERSION)
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    a = sub.add_parser("add", help="save a key (from a hidden prompt, stdin or the clipboard)")
    a.add_argument("name", nargs="?", help="default: from the provider, e.g. openrouter")
    a.add_argument("--provider", help="default: recognised from the key's prefix")
    a.add_argument("-c", "--from-clipboard", action="store_true",
                   help="read the key from the clipboard, then clear it")
    a.add_argument("--expect-hint", help=argparse.SUPPRESS)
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
                        usage="keys run [PROJECT] [--key NAME[=VAR]]... [--dry-run] [-q] -- COMMAND [ARGS...]")
    rn.add_argument("project", nargs="?", help="default: the nearest .keys file")
    rn.add_argument("--key", action="append", metavar="NAME[=VAR]",
                    help="this key, for this command only; no .keys needed (repeatable)")
    rn.add_argument("--dry-run", action="store_true", help="show which keys would be set, read none")
    rn.add_argument("-q", "--quiet", action="store_true", help="say nothing on stderr")

    ev = sub.add_parser("env", help="write a project's keys into a .env file")
    ev.add_argument("project", nargs="?", help="default: the nearest .keys file")
    ev.add_argument("--key", action="append", metavar="NAME[=VAR]",
                    help="this key, without a .keys file (repeatable)")
    ev.add_argument("-o", "--output", metavar="PATH",
                    help="default: .env beside the .keys file, or in the current folder")
    ev.add_argument("--remove", action="store_true", help="take the project's variables out instead")
    ev.add_argument("--add-gitignore", action="store_true", help="ignore the file in git if it isn't")
    ev.add_argument("--force", action="store_true", help="write even where git would commit it")
    ev.add_argument("--dry-run", action="store_true", help="show what would be written, read no secret")

    it = sub.add_parser("init", help="write (or add to) this repo's .keys file")
    it.add_argument("project", nargs="?", help="a project's keys (default: the project named like the repo)")
    it.add_argument("--key", action="append", metavar="NAME[=VAR]",
                    help="a key to bind, optionally to another variable (repeatable)")
    it.add_argument("-o", "--output", metavar="PATH", help="default: .keys at the repo root")
    it.add_argument("--force", action="store_true", help="rewrite an existing file instead of adding to it")

    vs = sub.add_parser("vars", help="which variables are available here (no secrets)")
    vs.add_argument("project", nargs="?", help="default: the nearest .keys, else every key")
    vs.add_argument("--json", action="store_true")

    pj = sub.add_parser("projects", help="list projects and their keys")
    pj.add_argument("--json", action="store_true")

    dr = sub.add_parser("doctor", help="check that everything keys relies on is in place")
    dr.add_argument("--json", action="store_true")

    sk = sub.add_parser("skill", help="teach coding agents to use keys (install, status, uninstall)")
    sk.add_argument("action", choices=["install", "status", "uninstall"])
    sk.add_argument("--project", action="store_true",
                    help="into this repo (committed, for every agent in it) instead of user-wide")
    sk.add_argument("--harness", metavar="LIST",
                    help="user-wide: only these, comma-separated (agents, claude, codex, pi, gemini, hermes)")

    r = sub.add_parser("rm", aliases=["remove"], help="remove a key")
    r.add_argument("name")
    r.add_argument("-y", "--yes", action="store_true", help="don't ask")
    return p


COMMANDS = {"add": cmd_add, "list": cmd_list, "ls": cmd_list, "copy": cmd_copy, "cp": cmd_copy,
            "edit": cmd_edit, "run": cmd_run, "env": cmd_env, "init": cmd_init, "vars": cmd_vars, "projects": cmd_projects, "skill": cmd_skill, "doctor": cmd_doctor, "rm": cmd_rm, "remove": cmd_rm}


COMPLETION_WORD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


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
            # Bash's compgen -W expands $(...) in its word list, so only names
            # that can't hold shell syntax are offered, whatever the keyring holds.
            if COMPLETION_WORD_RE.match(word):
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
        try:
            timeout = int(argv[1])
        except (IndexError, ValueError):
            return 2
        clipboard.hold(timeout)
        return 0
    if argv[:1] == ["_complete"]:
        return complete(store, argv[1] if len(argv) > 1 else "")
    if argv[:1] == ["_sniff"]:
        print(json.dumps(sniff(), ensure_ascii=False))
        return 0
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
        # The doctor opens the keyring itself: it must run, and say why, when
        # the keyring is what's broken.
        if store is None and handler is not cmd_doctor:
            from .store import KeyringStore
            store = KeyringStore()
        code = handler(store, args)
        if isinstance(code, int):
            return code
    except KeysError as e:
        warn(str(e))
        return 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    return 0
