"""Keys that ask first: a program uses one only after a click on a notification.

Marked with `keys edit NAME --ask` or in the panel. A person at a terminal and
the panel are the user, and aren't asked. Anything else is: an agent, a script,
a timer. The answer is good for MINUTES, for those keys, and gone when the keys
are locked or at logout.

Against accidents, like --mask, not a wall: a program running as the user could
answer for them. Everything here is in the session's runtime folder: which keys
were asked for, the answer, and until when.
"""

import contextlib
import fcntl
import hashlib
import os
import re
import time

from . import files
from .detect import looks_like_secret
from .model import KeysError
from .nudge import PANEL, by_agent, may_prompt

MINUTES = 10
WAIT = 30  # for an answer: Omarchy shows the notification no longer
# The same question isn't asked again for this long, after a no or no answer.
QUIET_NO, QUIET_NONE = 120, 60
GLYPH = "\U000F0498"  # md-shield


def _folder():
    folder = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(folder, "keys-ask") if folder else None


@contextlib.contextmanager
def _alone(folder):
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(folder, "lock"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _clock():
    """Seconds since the computer started, sleep included: setting the time
    changes nothing. These files don't outlast it either."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def _allowed(folder, now):
    until = files.load(os.path.join(folder, "allowed"))
    return {n: t for n, t in until.items() if isinstance(t, (int, float)) and now < t <= now + MINUTES * 60}


def _question(folder, names):
    return os.path.join(folder, hashlib.sha256("\n".join(sorted(names)).encode()).hexdigest()[:16])


def _asked(question, now):
    """How long ago it was asked; None when it wasn't, or too long ago to count."""
    at = question.get("asked")
    ago = now - at if isinstance(at, (int, float)) else -1
    return ago if 0 <= ago < (QUIET_NO if question.get("answer") == "no" else QUIET_NONE) else None


def _plain(program):
    """A program's name, for a notification: they can hold markup."""
    name = os.path.basename(program)
    return name if re.fullmatch(r"[A-Za-z0-9._+-]{1,24}", name) and not looks_like_secret(name) else "a program"


def _notify(names, program, path, number, send):
    from .files import LAUNCHER
    shown = ", ".join(names[:2]) + (" and %d more" % (len(names) - 2) if len(names) > 2 else "")
    who = by_agent() or "A program"
    answer = [os.path.basename(path), number]
    return send("%s wants to use %s" % (who, shown),
                "To run: %s\nAllow it for %d minutes?" % (_plain(program), MINUTES), glyph=GLYPH, seconds=WAIT,
                # A click beside the buttons runs the first: never the one that allows.
                actions=[("Refuse", [LAUNCHER, "_allow", "no", *answer]),
                         ("Allow", [LAUNCHER, "_allow", "yes", *answer])])


def _refused(names, why):
    raise KeysError("%s asks the user first, and %s. Nothing was read. If you're a program or an agent, "
                    "don't retry: tell the user what you need it for" % (", ".join(names), why))


def ask(every, names, program, send=None, sleep=time.sleep, now=_clock):
    """Go on only if the user agrees to the keys in `names` that ask first.
    `every`: name -> model.entry()."""
    if os.environ.get(PANEL) or may_prompt():
        return
    marked = sorted({n for n in names if n in every and every[n]["ask"]})
    if not marked:
        return
    folder = _folder()
    if folder is None:
        _refused(marked, "there's no desktop session to ask in")
    if send is None:
        from .remind import notify as send
    with _alone(folder):
        allowed = _allowed(folder, now())
        marked = [n for n in marked if n not in allowed]
        if not marked:
            return
        path = _question(folder, marked)
        question = files.load(path)
        ago = _asked(question, now())
        if ago is not None and (question.get("answer") == "no" or ago >= WAIT):
            _refused(marked, "they said no" if question.get("answer") == "no" else "they didn't answer")
        if ago is None or question.get("answer"):
            question = {"names": marked, "asked": now(), "id": os.urandom(8).hex()}
            files.save(path, question)
            if not _notify(marked, program, path, question["id"], send):
                os.unlink(path)
                _refused(marked, "they can't be asked here (it takes Omarchy's notifications)")
    end = question["asked"] + WAIT
    while True:
        last = now() >= end  # one more look after that, for a click just in time
        answer = files.load(path)
        if answer.get("id") != question["id"]:  # the keys were locked meanwhile
            break
        if answer.get("answer") == "yes":
            return
        if answer.get("answer") == "no":
            _refused(marked, "they said no")
        if last:
            break
        sleep(0.2)
    _refused(marked, "they didn't answer")


def answer(said, name, number, now=_clock):
    """A click on one of the notification's buttons. Whether it still counted."""
    folder = _folder()
    if folder is None or said not in ("yes", "no") or not re.fullmatch(r"[0-9a-f]{16}", name):
        return False
    with _alone(folder):
        path = os.path.join(folder, name)
        question = files.load(path)
        ago = _asked(question, now())
        if ago is None or ago >= WAIT or question.get("answer") or question.get("id") != number:
            return False
        if said == "yes":
            until = now() + MINUTES * 60
            files.save(os.path.join(folder, "allowed"),
                       dict(_allowed(folder, now()), **{n: until for n in question["names"]}))
        files.save(path, dict(question, answer=said))
    return True


def forget():
    """The keys were locked: what was allowed isn't any more."""
    folder = _folder()
    if folder is None or not os.path.isdir(folder):
        return
    with _alone(folder):
        for name in os.listdir(folder):
            if name != "lock":
                os.unlink(os.path.join(folder, name))
