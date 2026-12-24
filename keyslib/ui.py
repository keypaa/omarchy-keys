"""Output for the CLI: results on stdout, problems on stderr."""

import os
import sys


def say(message):
    print(message)


def tilde(path):
    """`path` with the home folder as ~."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def printable(text):
    """For the screen: a file's name can hold anything, escape codes too."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape", "surrogatepass").decode() for c in text)


def count(n, what="key"):
    """"1 key", "2 keys"."""
    return "%d %s%s" % (n, what, "" if n == 1 else "s")


def yes(question):
    return input(question + " [y/N] ").strip().lower() in ("y", "yes")


def warn(message):
    print("keys: %s" % message, file=sys.stderr)
