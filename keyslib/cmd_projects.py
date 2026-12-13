"""Commands that use keys in projects: run, env, vars, projects, init."""

import json
import os
import sys

from . import dotenv, gitguard, inject, projectfile
from .model import KeysError, entry, validate_name, validate_var
from .ui import say, warn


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
        inject.warn_argv(bindings, args.command, warn)
        return
    if not args.quiet:
        inject.warn_expiry(bindings, warn)
        inject.warn_argv(bindings, args.command, warn)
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

def add_to_keys_file(path, pairs, hint="edit it, or bind another variable"):
    """Add VAR=name pairs to a .keys file (created if missing). Appends what's
    new, never silently rebinds a variable. Returns the pairs added."""
    shown = os.path.relpath(path)
    if os.path.islink(path):
        # A repo could ship .keys -> ~/.bashrc; writing through it would clobber that.
        raise KeysError("%s is a symlink; remove it, then try again" % shown)
    for var, _ in pairs:
        if projectfile.reserved_var(var):
            raise KeysError("%s can't go in %s: the system or an interpreter reads it" % (var, shown))
    if not os.path.exists(path):
        write_keys_file(path, projectfile.HEADER + "\n" + "".join("%s=%s\n" % p for p in pairs))
        return list(pairs)
    current = dict(projectfile.load(path))
    clashes = [(v, n) for v, n in pairs if v in current and current[v] != n]
    if clashes:
        raise KeysError("%s already binds %s; %s" % (
            shown, ", ".join("%s to %s" % (v, current[v]) for v, _ in clashes), hint))
    new = [(v, n) for v, n in pairs if v not in current]
    if new:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if text and not text.endswith("\n"):
            text += "\n"
        write_keys_file(path, text + "".join("%s=%s\n" % p for p in new))
    return new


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
        new = add_to_keys_file(path, [(b.var, b.name) for b in bindings], hint="use --force to rewrite the file")
        if not new:
            say("%s already has %s" % (shown, ", ".join(b.var for b in bindings)))
        else:
            say("Added to %s: %s" % (shown, ", ".join("%s=%s" % p for p in new)))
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
