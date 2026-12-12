"""Output for the CLI: results on stdout, problems on stderr."""

import sys


def say(message):
    print(message)


def warn(message):
    print("keys: %s" % message, file=sys.stderr)
