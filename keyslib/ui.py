"""Output for the CLI: results on stdout, problems on stderr."""

import os
import sys


def say(message):
    print(message)


def tilde(path):
    """`path` with the home folder as ~."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def count(n, what="key"):
    """"1 key", "2 keys"."""
    return "%d %s%s" % (n, what, "" if n == 1 else "s")


def yes(question):
    return input(question + " [y/N] ").strip().lower() in ("y", "yes")


def warn(message):
    print("keys: %s" % message, file=sys.stderr)
