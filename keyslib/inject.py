"""Which keys go into which variables, and running a command with them."""

import os
import re
import signal
import sys

from .detect import looks_like_secret
from .model import KeysError, entries, projects_of, quoted, reserved_var


class Binding:
    """One variable to set: VAR <- key NAME."""

    def __init__(self, var, name, hint="", expiry="", expires=""):
        self.var, self.name, self.hint, self.expiry, self.expires = var, name, hint, expiry, expires

    @classmethod
    def of(cls, e, var=None):
        """The key `e` (model.entry), in its own variable or in `var`."""
        return cls(var or e["var"], e["name"], e["hint"], e["expiry"], e["expires"])

    def __repr__(self):
        return "Binding(%s <- %s)" % (self.var, self.name)


def from_project(store, project):
    """The keys tagged with `project`, as bindings sorted by variable."""
    every = entries(store).values()
    tagged = [e for e in every if project in e["projects"]]
    if not tagged:
        known = projects_of(every)
        hint = (" Known projects: %s." % ", ".join(known)) if known else ""
        raise KeysError("no keys in project %s. Tag one with: keys edit NAME --add-project PROJECT.%s"
                        % (quoted(project), hint))
    bindings = [Binding.of(e) for e in tagged]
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


SHELLS = {"sh", "bash", "dash", "zsh", "ksh", "mksh"}
# Programs that take a key as a command-line argument (a header, a URL).
ARGV_TOOLS = {"curl", "wget", "http", "https", "xh", "xhs", "httpie", "aria2c"}
WRAPPERS = {"exec", "command", "time", "env", "nohup", "nice", "timeout", "stdbuf"}


def _shell_script(command):
    """The script of `sh -c SCRIPT ...`, or None."""
    if not command or os.path.basename(command[0]) not in SHELLS:
        return None
    for i, arg in enumerate(command[1:], 1):
        if arg == "--":
            return None
        if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
            return command[i + 1] if i + 1 < len(command) else None
        if not arg.startswith("-"):
            return None
    return None


def argv_exposures(bindings, command):
    """[(VAR, tool)] for each key a `sh -c` script would expand into the
    arguments of curl, wget and the like, where every process can read it in
    `ps`. Piping it in (`printf ... "$VAR" | curl -H @-`) is fine: printf is a
    shell builtin, so no process ever has it as an argument."""
    script = _shell_script(command)
    if not script:
        return []
    found = []
    for words in _segments(script):
        while words and (words[0] in WRAPPERS or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0])):
            words.pop(0)
        if not words or os.path.basename(words[0]) not in ARGV_TOOLS:
            continue
        tool = os.path.basename(words[0])
        for b in bindings:
            pattern = re.compile(r"\$\{?%s\b" % re.escape(b.var))
            if any(pattern.search(w) for w in words[1:]) and (b.var, tool) not in found:
                found.append((b.var, tool))
    return found


def _segments(script):
    """The script's simple commands, as word lists. Quotes are respected, so
    a `|` or newline inside a string doesn't split; `$VAR` is left as text."""
    import shlex
    lexer = shlex.shlex(script, posix=True, punctuation_chars="();<>|&\n`")
    lexer.whitespace = " \t\r"
    lexer.commenters = ""
    segments, words = [], []
    try:
        for token in lexer:
            if token and all(c in "();<>|&\n`" for c in token):
                segments.append(words)
                words = []
            else:
                words.append(token)
    except ValueError:  # unbalanced quotes: the shell will complain itself
        return []
    segments.append(words)
    return [w for w in segments if w]


def warn_argv(bindings, command, warn):
    for var, tool in argv_exposures(bindings, command):
        if tool == "curl":
            fix = "send it on stdin: printf 'Authorization: Bearer %%s\\n' \"$%s\" | curl -H @- ..." % var
        else:
            fix = "use curl with the header on stdin (printf ... | curl -H @-), or code that reads $%s" % var
        warn("%s goes into %s's arguments, where any process can read it (ps). Instead, %s" % (var, tool, fix))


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


def program_name(command, whole=False):
    """What's run, to say it, unless a key was typed in its place."""
    name = os.path.basename(command[0])
    return "(not shown: it looks like a key)" if looks_like_secret(name) else command[0] if whole else name


def run(store, bindings, command, quiet, warn, masked=False):
    """Replace this process with `command`, the keys in its environment.

    exec means no `keys` process stays behind holding the secrets, and the
    command gets this terminal, its signals and its exit status as if it had
    been run directly. Masked, `keys` has to stay, to read what it prints.
    """
    if not command:
        raise KeysError("no command to run; usage: keys run [PROJECT] -- COMMAND [ARGS...]")
    env = dict(os.environ)
    replaced = sorted(b.var for b in bindings if b.var in env)
    values = secrets(store, bindings)
    env.update(values)
    if masked:
        from . import mask
        labels, short = mask.labels(bindings, values)
        if short:
            warn("%s is too short to be masked: what the command prints of it will show" % ", ".join(short))
        masked = bool(labels)
    if not quiet:
        note = " (replacing %s from your environment)" % ", ".join(replaced) if replaced else ""
        warn("%s -> %s%s" % (", ".join("%s (%s)" % (b.var, b.name) for b in bindings), program_name(command),
                              (", masked" if masked else "") + note))
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        if masked:
            return mask.run(command, env, labels)
        for s in (signal.SIGPIPE, signal.SIGXFSZ):  # Python ignores them, and the command would too
            signal.signal(s, signal.SIG_DFL)
        os.execvpe(command[0], command, env)
    except FileNotFoundError:
        raise KeysError("command not found: %s" % program_name(command, whole=True))
    except PermissionError:
        raise KeysError("permission denied: %s" % program_name(command, whole=True))
