"""The `keys` command line: arguments, dispatch, and the hidden helpers the
panel, install.sh and shell completion call (_sniff, _hold, _complete,
_installed, _atrest, _unlock, _create, _new, _screen).

The commands themselves live in cmd_keys (managing keys), cmd_projects
(using them: run, env, vars, projects, init) and cmd_tools (skill, doctor).
"""

import argparse
import json
import os
import re
import sys

from . import clipboard, nudge, remind
from .detect import looks_like_secret
from .cmd_keys import DEFAULT_TIMEOUT, cmd_add, cmd_list, cmd_rm, cmd_copy, cmd_edit, sniff
from .cmd_projects import cmd_run, cmd_env, cmd_vars, cmd_projects, cmd_init
from .cmd_tools import cmd_skill, cmd_doctor
from .cmd_health import LAUNCHER, cmd_check, cmd_remind
from .cmd_import import cmd_import
from .cmd_scan import cmd_scan
from .cmd_vault import cmd_lock, cmd_password, cmd_repair, screen_locked
from .cmd_encrypt import cmd_encrypt, cmd_unlock, with_typed_password
from .vaultstore import locks_in
from .stores import open_store, uses_vault
from .model import KeyringLocked, KeysError, PROVIDER_NAMES, VERSION, entry, validate_name  # noqa: F401 (validate_name: re-exported)
from .ui import warn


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
  keys import --move                      move the keys in ./.env into the keyring
  keys scan ~/Work                        find keys left in plain text there

  keys check                              ask each provider whether its key still works
  keys remind off                         no expiry notifications or bar mark

  keys encrypt                            move your keys into an encrypted keyring
  keys unlock                             open it, once per session
  keys lock                               lock it again now

  keys skill install                      teach your coding agents to use keys

Secrets are read from a hidden prompt or stdin, never from arguments, and keys
never prints one. A command you run with a key can: its output isn't filtered."""


# ---- parser -----------------------------------------------------------------

class Parser(argparse.ArgumentParser):
    def error(self, message):
        """argparse repeats what was typed: not if it's a key in the wrong place."""
        super().error(re.sub(r"[^\s'\",=]+", lambda m: "(not shown: it looks like a key)"
                             if looks_like_secret(m.group()) else m.group(), message))


def parser():
    p = Parser(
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
    a.add_argument("--project", help="comma-separated projects that use the key (with --force: replaces the old key's)")
    a.add_argument("--var", help="environment variable name (default: from the provider)")
    a.add_argument("--expires", metavar="YYYY-MM-DD")
    a.add_argument("--force", action="store_true", help="replace an existing key, keeping its provider, projects and variable")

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
                        usage="keys run [PROJECT] [--key NAME[=VAR]]... [--mask] [--dry-run] [-q] -- COMMAND [ARGS...]")
    rn.add_argument("project", nargs="?", help="default: the nearest .keys file")
    rn.add_argument("--key", action="append", metavar="NAME[=VAR]",
                    help="this key, for this command only; no .keys needed (repeatable)")
    rn.add_argument("--mask", action=argparse.BooleanOptionalAction,
                    help="hide the keys in what the command prints: against accidents, not a wall "
                         "(KEYS_MASK=1, or KEYS_MASK=agent for agents only, makes it the default)")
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
    ev.add_argument("--replace", action="store_true",
                    help="even a key in the file that isn't saved, without asking")
    ev.add_argument("--dry-run", action="store_true", help="show what would be written, read no secret")

    it = sub.add_parser("init", help="write (or add to) this repo's .keys file")
    it.add_argument("project", nargs="?", help="a project's keys (default: the project named like the repo)")
    it.add_argument("--key", action="append", metavar="NAME[=VAR]",
                    help="a key to bind, optionally to another variable (repeatable)")
    it.add_argument("-o", "--output", metavar="PATH", help="default: .keys at the repo root")
    it.add_argument("--force", action="store_true", help="rewrite an existing file instead of adding to it")

    im = sub.add_parser("import", help="move the keys in a .env file into the keyring")
    im.add_argument("file", nargs="?", help="default: ./.env")
    im.add_argument("--project", metavar="P,Q", help="tag the keys it saves with these projects")
    im.add_argument("-y", "--yes", action="store_true", help="save without asking")
    im.add_argument("--move", action="store_true",
                    help="then take the values out of the file and name the keys in .keys")
    im.add_argument("--dry-run", action="store_true", help="show what it would do, change nothing")

    sc = sub.add_parser("scan", help="find keys left in plain text on disk (masked; exits 1 if any)")
    sc.add_argument("paths", nargs="*", metavar="PATH",
                    help="files or folders (default: this folder, and your shell history)")
    sc.add_argument("--no-history", action="store_true", help="leave out the shell history")
    sc.add_argument("--json", action="store_true")

    vs = sub.add_parser("vars", help="which variables are available here (no secrets)")
    vs.add_argument("project", nargs="?", help="default: the nearest .keys, else every key")
    vs.add_argument("--json", action="store_true")

    pj = sub.add_parser("projects", help="list projects and their keys")
    pj.add_argument("--json", action="store_true")

    ck = sub.add_parser("check", help="ask each key's own provider whether it still works (network)")
    ck.add_argument("names", nargs="*", metavar="NAME", help="default: every key")
    ck.add_argument("--json", action="store_true")
    ck.add_argument("--providers", action="store_true", help="list the providers and hosts keys can check")

    rm_ = sub.add_parser("remind", help="notifications and a bar mark for expiring keys (on, off, status, now)")
    rm_.add_argument("action", nargs="?", choices=["on", "off", "status", "now"])
    rm_.add_argument("-q", "--quiet", action="store_true")
    rm_.add_argument("--json", action="store_true", help="status as JSON")

    en = sub.add_parser("encrypt", help="move your keys into an encrypted keyring of their own")
    en.add_argument("-y", "--yes", action="store_true", help="don't ask before starting")
    en.add_argument("--dry-run", action="store_true", help="show what would move; change nothing")

    en.add_argument("--vault", action="store_true",
                    help="into one encrypted file of keys' own, without GNOME Keyring (new)")
    en.add_argument("--gnome", action="store_true",
                    help="back from the vault into GNOME Keyring; the vault is kept, unused")
    en.add_argument("--keep", action="store_true", help="with --vault: leave the originals in GNOME Keyring, unused")

    sub.add_parser("unlock", help="type the keyring's password now, in your desktop's window")

    lk = sub.add_parser("lock", help="lock your keys now, until the password is typed again")
    lk.add_argument("--with-screen", choices=["on", "off"], help="also whenever your screen locks (default: off)")
    lk.add_argument("--after", metavar="TIME",
                    help="the vault: also once no key was used for this long: 30m, 4h, 2d or never (default: 4h)")

    pw = sub.add_parser("password", help="change the vault's password and recovery code")
    pw.add_argument("--forgot", action="store_true", help="with the recovery code instead of the password")
    pw.add_argument("--start-over", nargs="?", const="", choices=["", "gnome"], metavar="gnome",
                    help="nothing opens it any more: set it aside, still encrypted, and begin again")

    sub.add_parser("repair", help="mend a damaged vault, or go back to its last version")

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
            "edit": cmd_edit, "run": cmd_run, "env": cmd_env, "init": cmd_init, "import": cmd_import, "scan": cmd_scan, "encrypt": cmd_encrypt, "unlock": cmd_unlock, "lock": cmd_lock, "password": cmd_password, "repair": cmd_repair, "vars": cmd_vars, "projects": cmd_projects, "skill": cmd_skill, "doctor": cmd_doctor, "check": cmd_check, "remind": cmd_remind, "rm": cmd_rm, "remove": cmd_rm}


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
                store = open_store(prompt=False)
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
    if argv[:1] == ["_installed"]:
        # For the panel: has install.sh linked this checkout's CLI yet, and
        # is the keyring stored unencrypted?
        from .atrest import encrypted_file, plain_files
        from .doctor import installed
        in_vault = uses_vault()
        print(json.dumps({"installed": installed(), "plaintext": bool(plain_files()),
                          "lockable": in_vault or os.path.exists(encrypted_file()), "vault": in_vault,
                          "locksIn": locks_in() if in_vault else None}))
        return 0
    if argv[:1] == ["_atrest"]:
        # For install.sh: the unencrypted-keyring warning, or nothing.
        from .atrest import warning
        text = warning()
        if text:
            print(text)
        return 0
    if argv[:1] == ["_sniff"]:
        print(json.dumps(sniff(), ensure_ascii=False))
        return 0
    if argv[:1] == ["_screen"]:
        # For the panel: the screen locked. Lock the keys too, if they should.
        try:
            return screen_locked(lambda: store or open_store(prompt=False))
        except KeysError as e:
            warn(str(e))
            return 1
    if argv[:1] in (["_unlock"], ["_create"], ["_new"]):
        # For the password window, which types into stdin.
        try:
            if store is None and argv[0] != "_new":
                if argv[0] == "_create" or argv[1:] == ["gnome"]:  # that one, vault or not
                    from .store import KeyringStore
                    store = KeyringStore(prompt=False)
                else:
                    store = open_store(prompt=False)
            return with_typed_password(store, argv[0])
        except (KeysError, UnicodeDecodeError) as e:
            warn(str(e) if isinstance(e, KeysError) else "that password isn't valid text")
            return 1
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
        if store is None and handler not in (cmd_doctor, cmd_password, cmd_repair) and not (
                handler is cmd_encrypt and (args.vault or args.gnome or uses_vault())):
            store = open_store()
            store.on_unlock = lambda: (nudge.unlocked(), remind.catch_up(LAUNCHER))
        code = handler(store, args)
        if isinstance(code, int):
            return code
    except KeyringLocked as e:
        warn(str(e))
        if not getattr(store, "prompt", True) and nudge.ask(args.cmd, LAUNCHER):
            warn("the user has just been asked to unlock it, with a notification. Only they can: "
                 "if you're a program or an agent, wait for them, then try again")
        return 1
    except KeysError as e:
        warn(str(e))
        return 1
    except BrokenPipeError:
        raise
    except OSError as e:  # a full disk, a folder that can't be written
        warn("%s: %s" % (e.filename, e.strerror) if e.filename else str(e.strerror or e))
        return 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    return 0
