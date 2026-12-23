"""Keep what `keys` holds in memory out of crash dumps.

systemd-coredump saves a crashed program's memory to disk, where a key or the
vault's password would stay for weeks.
"""

import contextlib
import resource

PR_SET_DUMPABLE = 4


def private():
    """For this process: no dump, and no reading its memory or attaching to it
    by the user's other programs. A program it becomes (`keys run`) starts
    afresh: that one is the user's, and theirs to debug."""
    with contextlib.suppress(Exception):
        import ctypes
        ctypes.CDLL(None).prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)


def no_dump_after_exec():
    """For a helper about to start with a secret in its memory (wl-copy)."""
    with contextlib.suppress(OSError, ValueError):
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
