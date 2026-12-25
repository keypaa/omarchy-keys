"""The `keys` command line: dispatch, and the hidden helpers the panel,
install.sh and shell completion call (_sniff, _hold, _complete, _installed,
_atrest, _window, _unlock, _create, _new, _screen), or a notification (_allow).

The commands themselves live in the cmd_ modules, their options in args.py.
"""

import importlib
import json
import os
import re
import sys

from . import nudge
from .model import KeyringLocked, KeysError, PROVIDER_NAMES, entries, projects_of
from .stores import open_store, uses_vault
from .ui import warn

# Command -> the module its cmd_ function is in. Only that one is loaded: most
# of the time `keys` takes to start is spent loading modules.
COMMANDS = {
    "add": "cmd_keys", "list": "cmd_keys", "copy": "cmd_keys", "edit": "cmd_keys", "rm": "cmd_keys",
    "run": "cmd_projects", "env": "cmd_projects", "vars": "cmd_projects", "projects": "cmd_projects",
    "init": "cmd_projects",
    "import": "cmd_import", "scan": "cmd_scan", "hook": "cmd_guard", "log": "cmd_guard", "check": "cmd_health", "rotate": "cmd_rotate", "remind": "cmd_health",
    "encrypt": "cmd_encrypt", "unlock": "cmd_encrypt",
    "lock": "cmd_vault", "password": "cmd_vault", "repair": "cmd_vault", "backup": "cmd_backup",
    "skill": "cmd_tools", "doctor": "cmd_tools",
}
ALIASES = {"ls": "list", "cp": "copy", "remove": "rm"}


def handler_of(command):
    return getattr(importlib.import_module("." + COMMANDS[command], __package__), "cmd_" + command)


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
            every = entries(store)
            words = sorted(every) if what == "names" else projects_of(every.values()) if what == "projects" else []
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
        from . import clipboard
        clipboard.hold(timeout)
        return 0
    if argv[:1] == ["_complete"]:
        return complete(store, argv[1] if len(argv) > 1 else "")
    if argv[:1] == ["_installed"]:
        # For the panel: has install.sh linked this checkout's CLI yet, and
        # is the keyring stored unencrypted?
        from .atrest import encrypted_file, plain_files
        from .files import installed
        from .vaultstore import locks_in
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
        from .cmd_keys import sniff
        print(json.dumps(sniff(), ensure_ascii=False))
        return 0
    if argv[:1] == ["_screen"]:
        # For the panel: the screen locked. Lock the keys too, if they should.
        from .cmd_vault import screen_locked
        try:
            return screen_locked(lambda: store or open_store(prompt=False))
        except KeysError as e:
            warn(str(e))
            return 1
    if argv[:1] == ["_window"]:
        # For the panel: the password window, as a program of its own.
        from .window import show
        return show("".join(argv[1:2]))
    if argv[:1] in (["_unlock"], ["_create"], ["_new"]):
        # For the password window, which types into stdin.
        from .cmd_encrypt import with_typed_password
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
    if argv[:1] == ["_allow"]:
        # A button of the notification allow.py sends.
        from .allow import answer
        return 0 if len(argv) == 4 and answer(*argv[1:]) else 1
    argv, command = split_command(argv)
    from .args import parser
    p = parser()
    args = p.parse_args(argv)
    name = ALIASES.get(args.cmd, args.cmd)
    if name == "run":
        if command is None:
            p.error("keys run needs `--` before the command: keys run [PROJECT] -- COMMAND [ARGS...]")
        args.command = command
    try:
        # The doctor opens the keyring itself: it must run, and say why, when
        # the keyring is what's broken.
        if store is None and name not in ("doctor", "password", "repair", "hook", "log") and not (
                name == "scan" and args.staged) and not (  # it does without, if it must
                name == "encrypt" and (args.vault or args.gnome or uses_vault())):
            store = open_store()
            store.on_unlock = nudge.just_unlocked
        code = handler_of(name)(store, args)
        if isinstance(code, int):
            return code
    except KeyringLocked as e:
        warn(str(e))
        if not getattr(store, "prompt", True) and nudge.ask(args.cmd):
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
