"""Output for the CLI: results on stdout, problems on stderr."""

import os
import sys


def say(message):
    print(message)


def tilde(path):
    """`path` with the home folder as ~."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def warn(message):
    print("keys: %s" % message, file=sys.stderr)
