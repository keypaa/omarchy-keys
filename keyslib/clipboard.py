"""Put a secret on the Wayland clipboard, and take it off again."""

import os
import shutil
import signal
import subprocess
import sys

from . import memory
from .model import KeysError


def copy(secret, timeout, launcher):
    """Hand the secret to a detached holder and return at once.

    The holder is `launcher _hold TIMEOUT` in a new session, so it outlives
    this command and the panel that ran it. The secret goes over its stdin.
    """
    # The holder can't report back once detached, so check what it needs now
    # rather than say "Copied" when nothing was.
    if not shutil.which("wl-copy"):
        raise KeysError("wl-copy isn't installed (it comes with wl-clipboard)")
    if not os.environ.get("WAYLAND_DISPLAY"):
        raise KeysError("no Wayland session here (WAYLAND_DISPLAY is unset), so no clipboard")
    holder = subprocess.Popen(
        [sys.executable, "-I", launcher, "_hold", str(timeout)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    holder.stdin.write(secret.encode())
    holder.stdin.close()


class _Stopped(Exception):
    pass


def _stop(signum, frame):
    raise _Stopped()


def _die_with_parent():
    """In the wl-copy child: if the holder dies without clearing (SIGKILL, the
    OOM killer), the kernel stops wl-copy too, so the key leaves the clipboard."""
    memory.no_dump_after_exec()
    try:
        import ctypes
        PR_SET_PDEATHSIG = 1
        ctypes.CDLL(None, use_errno=True).prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
    except Exception:
        pass


def hold(timeout):
    old = {sig: signal.getsignal(sig) for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)}
    try:
        _hold(timeout)
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


def _hold(timeout):
    """Serve the secret on the clipboard, and clear it after `timeout` seconds.

    `wl-copy --foreground` keeps running for as long as it owns the
    clipboard and exits as soon as anything else is copied. So if it is still
    running when the timer ends, the key is still on the clipboard: stop it
    and clear. If it already exited, the user copied something else, which
    is left alone. `--sensitive` tells clipboard managers (Omarchy's included)
    not to record it.

    On Omarchy, what you had copied before the key comes back afterwards, so
    the key leaves the clipboard rather than emptying it.
    """
    secret = sys.stdin.buffer.read()
    text = secret.decode("utf-8", "replace")
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    # Stopped early (a kill, a logout): clear now rather than leave the key.
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    copier = subprocess.Popen(
        ["wl-copy", "--foreground", "--sensitive", "--type", "text/plain"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        preexec_fn=_die_with_parent)
    copier.stdin.write(secret)
    copier.stdin.close()
    del secret
    try:
        copier.wait(timeout=timeout)
        return  # replaced by another copy before the timeout
    except subprocess.TimeoutExpired:
        pass
    except _Stopped:
        pass
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if copier.poll() is not None:
        return  # it had already lost the clipboard to another copy
    copier.terminate()
    try:
        copier.wait(timeout=2)
    except subprocess.TimeoutExpired:
        copier.kill()
    from . import omarchy
    try:
        if omarchy.restore_previous(text):
            return
    except Exception:
        pass
    subprocess.run(["wl-copy", "--clear"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
