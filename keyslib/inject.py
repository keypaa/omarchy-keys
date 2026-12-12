"""Which keys go into which variables, and running a command with them."""

import os
import sys

from .model import KeysError, entry, reserved_var


class Binding:
    """One variable to set: VAR <- key NAME."""

    def __init__(self, var, name, hint="", expiry="", expires=""):
        self.var, self.name, self.hint, self.expiry, self.expires = var, name, hint, expiry, expires

    def __repr__(self):
        return "Binding(%s <- %s)" % (self.var, self.name)


def from_project(store, project):
    """The keys tagged with `project`, as bindings sorted by variable."""
    entries = [entry(a) for a in store.list()]
    tagged = [e for e in entries if project in e["projects"]]
    if not tagged:
        known = sorted({p for e in entries for p in e["projects"]}, key=str.lower)
        hint = (" Known projects: %s." % ", ".join(known)) if known else ""
        raise KeysError("no keys in project %r. Tag one with: keys edit NAME --add-project %s.%s"
                        % (project, project, hint))
    bindings = [Binding(e["var"], e["name"], e["hint"], e["expiry"], e["expires"]) for e in tagged]
    check_conflicts(bindings)
    return sorted(bindings, key=lambda b: b.var)


def check_conflicts(bindings):
    """Two keys for one variable is an error, never a silent pick."""
    by_var = {}
    for b in bindings:
        by_var.setdefault(b.var, []).append(b.name)
    clashes = {v: names for v, names in by_var.items() if len(names) > 1}
    if clashes:
        lines = ["%s is wanted by %s" % (v, " and ".join(sorted(n))) for v, n in sorted(clashes.items())]
        raise KeysError("two keys want the same variable: %s. Give one another variable "
                        "(keys edit NAME --var OTHER) or take it out of the project." % "; ".join(lines))


def warn_expiry(bindings, warn):
    for b in bindings:
        if b.expiry == "expired":
            warn("%s (%s) expired on %s; using it anyway" % (b.name, b.var, b.expires))
        elif b.expiry == "soon":
            warn("%s (%s) expires on %s" % (b.name, b.var, b.expires))


def describe(bindings):
    """Lines for --dry-run: variables and key names, never values."""
    width = max(len(b.var) for b in bindings)
    return ["%s  <- %s (%s)" % (b.var.ljust(width), b.name, b.hint) for b in bindings]


def secrets(store, bindings):
    """The values, read only after every variable is checked: a key never goes
    into a variable the loader or an interpreter would echo or execute."""
    refused = sorted({b.var for b in bindings if reserved_var(b.var)})
    if refused:
        raise KeysError("refusing to put a key in %s: the system or an interpreter reads it, and may "
                        "print it. Use a name like MYSERVICE_API_KEY" % ", ".join(refused))
    return {b.var: store.secret(b.name) for b in bindings}


def run(store, bindings, command, quiet, warn):
    """Replace this process with `command`, the keys in its environment.

    exec means no `keys` process stays behind holding the secrets, and the
    command gets this terminal, its signals and its exit status as if it had
    been run directly.
    """
    if not command:
        raise KeysError("no command to run; usage: keys run [PROJECT] -- COMMAND [ARGS...]")
    env = dict(os.environ)
    replaced = sorted(b.var for b in bindings if b.var in env)
    env.update(secrets(store, bindings))
    if not quiet:
        note = " (replacing %s from your environment)" % ", ".join(replaced) if replaced else ""
        warn("%s -> %s%s" % (", ".join(b.var for b in bindings), os.path.basename(command[0]), note))
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execvpe(command[0], command, env)
    except FileNotFoundError:
        raise KeysError("command not found: %s" % command[0])
    except PermissionError:
        raise KeysError("permission denied: %s" % command[0])
