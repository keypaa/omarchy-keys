"""Put a secret on the Wayland clipboard, and take it off again."""

import signal
import subprocess
import sys


def copy(secret, timeout, launcher):
    """Hand the secret to a detached holder and return at once.

    The holder is `launcher _hold TIMEOUT` in a new session, so it outlives
    this command and the panel that ran it. The secret goes over its stdin.
    """
    holder = subprocess.Popen(
        [sys.executable, launcher, "_hold", str(timeout)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    holder.stdin.write(secret.encode())
    holder.stdin.close()


def hold(timeout):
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
    copier = subprocess.Popen(
        ["wl-copy", "--foreground", "--sensitive", "--type", "text/plain"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    copier.stdin.write(secret)
    copier.stdin.close()
    del secret
    try:
        copier.wait(timeout=timeout)
        return  # replaced by another copy before the timeout
    except subprocess.TimeoutExpired:
        pass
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
