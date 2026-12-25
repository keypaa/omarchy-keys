"""What `keys` can be asked: its commands, their options and their help."""

import argparse
import re

from .detect import looks_like_secret
from .model import VERSION

EPILOG = """examples:
  keys add                                paste a key; provider and name are recognised
  keys add --from-clipboard --project inkling   save the key you just copied
  keys add openrouter --provider OpenRouter --project inkling,detector
  keys list --project inkling
  keys copy openrouter
  keys edit openrouter --add-project sightline --expires 90d
  keys rm openrouter

  keys run inkling -- python train.py     run with the project's keys set
  keys env inkling                        write them into ./.env (0600)
  keys vars                               which variables this repo can use
  keys init --key openrouter              write a .keys file naming them, then
  keys run -- python train.py             ...use it from anywhere in the repo
  keys import --move                      move the keys in ./.env into the keyring
  keys scan ~/Work                        find keys left in plain text there
  keys hook install                       stop commits with a key in them, in this repo

  keys check                              ask each provider whether its key still works
  keys rotate openrouter                  replace it with a new key, tested first
  keys log                                which keys were used, when, and by what
  keys edit openrouter --ask              ask me before an agent uses this one
  keys remind off                         no expiry notifications or bar mark

  keys encrypt                            move your keys into an encrypted keyring
  keys unlock                             open it, once per session
  keys lock                               lock it again now
  keys backup FOLDER                      an encrypted copy of your vault, on a USB stick say

  keys skill install                      teach your coding agents to use keys

Secrets are read from a hidden prompt or stdin, never from arguments, and keys
never prints one. A command you run with a key can: keys run --mask hides them."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """argparse repeats what was typed: not if it's a key in the wrong place."""
        super().error(re.sub(r"[^\s'\",=]+", lambda m: "(not shown: it looks like a key)"
                             if looks_like_secret(m.group()) else m.group(), message))


def parser():
    p = Parser(
        prog="keys", description="Your API keys, one keystroke away.",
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
    a.add_argument("--expires", metavar="WHEN", help="how long it's valid (90d, 6m, 1y) or until when (2027-06-30)")
    a.add_argument("--ask", action="store_true", help="ask you, with a notification, before a program or an agent uses it")
    a.add_argument("--force", action="store_true", help="replace an existing key, keeping its provider, projects and variable")

    ls = sub.add_parser("list", aliases=["ls"], help="list keys, masked")
    ls.add_argument("--json", action="store_true", help="machine-readable output")
    ls.add_argument("--project", help="only keys in this project")

    c = sub.add_parser("copy", aliases=["cp"], help="copy a key to the clipboard")
    c.add_argument("name")
    c.add_argument("--timeout", type=int, default=30, metavar="SECONDS",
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
    x.add_argument("--expires", metavar="WHEN", help="90d, 6m, 1y, or a date like 2027-06-30: you're reminded before")
    x.add_argument("--no-expiry", action="store_true")
    e.add_argument("--ask", action=argparse.BooleanOptionalAction,
                   help="ask you, with a notification, before a program or an agent uses it")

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

    im = sub.add_parser("import", help="save the keys in a .env file, or in another vault")
    im.add_argument("file", nargs="?", help="a .env, or a vault (a backup, another computer's); default: ./.env")
    im.add_argument("--project", metavar="P,Q", help="tag the keys it saves with these projects")
    im.add_argument("-y", "--yes", action="store_true", help="save without asking")
    im.add_argument("--move", action="store_true",
                    help="then take the values out of the file and name the keys in .keys")
    im.add_argument("--dry-run", action="store_true", help="show what it would do, change nothing")

    sc = sub.add_parser("scan", help="find keys left in plain text on disk (masked; exits 1 if any)")
    sc.add_argument("paths", nargs="*", metavar="PATH",
                    help="files or folders (default: this folder, and your shell history)")
    sc.add_argument("--no-history", action="store_true", help="leave out the shell history")
    sc.add_argument("--staged", action="store_true", help="only what git would commit now (what keys hook runs)")
    sc.add_argument("--json", action="store_true")

    hk = sub.add_parser("hook", help="stop commits with a key in them, in this git repo")
    hk.add_argument("action", choices=["install", "status", "uninstall"])

    lg = sub.add_parser("log", help="which keys were used, when, and by what (no secrets)")
    lg.add_argument("name", nargs="?", help="only this key")
    lg.add_argument("-n", "--number", type=int, default=20, help="how many, the latest last (default 20; 0: all)")
    lg.add_argument("--json", action="store_true")
    w = lg.add_mutually_exclusive_group()
    w.add_argument("--clear", action="store_true", help="forget what was written down")
    w.add_argument("--off", action="store_true", help="stop writing it down")
    w.add_argument("--on", action="store_true", help="start again")

    vs = sub.add_parser("vars", help="which variables are available here (no secrets)")
    vs.add_argument("project", nargs="?", help="default: the nearest .keys, else every key")
    vs.add_argument("--json", action="store_true")

    pj = sub.add_parser("projects", help="list projects and their keys")
    pj.add_argument("--json", action="store_true")

    ck = sub.add_parser("check", help="ask each key's own provider whether it still works (network)")
    ck.add_argument("names", nargs="*", metavar="NAME", help="default: every key")
    ck.add_argument("--json", action="store_true")
    ck.add_argument("--providers", action="store_true", help="list the providers and hosts keys can check")

    ro = sub.add_parser("rotate", help="replace a key with a new one, tested first (network); without a name: which need it")
    ro.add_argument("name", nargs="?")
    ro.add_argument("-c", "--from-clipboard", action="store_true", help="the new key is on the clipboard")
    ro.add_argument("--expires", metavar="WHEN", help="how long the new one is valid (90d, 6m, 1y) or until when")
    ro.add_argument("--search", action="append", metavar="FOLDER",
                    help="also look here for .env files that hold the old key (repeatable)")
    ro.add_argument("--no-check", action="store_true", help="don't ask the provider whether the new key works")
    ro.add_argument("--done", action="store_true", help="you deleted the old key at its provider: stop reminding")
    ro.add_argument("--json", action="store_true", help="without a name: as JSON")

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

    bk = sub.add_parser("backup", help="copy the vault somewhere else, encrypted, and check that the copy opens")
    bk.add_argument("folder", nargs="?", help="where, a USB stick for example (default: the same as last time)")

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
