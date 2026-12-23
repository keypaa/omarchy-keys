"""Expiry reminders: a desktop notification before a key expires.

A systemd user timer runs `keys remind now` once a day (and shortly after
login). It reads only the expiry dates stored with the keys, never a secret,
and notifies at most once per stage for each key: a week before, on the day,
and once it has expired. `keys remind off` stops the timer and the
notifications; nothing else in keys depends on them.

State: ~/.config/keys/config.json holds {"reminders": true|false};
~/.local/state/keys/reminded.json holds name -> {expires, stage} so the same
reminder isn't sent twice. Neither holds a secret.
"""

import contextlib
import datetime as dt
import fcntl
import json
import os
import shutil
import subprocess
import tempfile

WEEK = 7
STAGES = ("", "week", "today", "expired")
UNIT = "keys-remind"
GLYPH = "\U000F0306"  # md-key, as the panel uses


def _config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")


def _state_home():
    return os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")


def config_path():
    return os.path.join(_config_home(), "keys", "config.json")


def reminded_path():
    return os.path.join(_state_home(), "keys", "reminded.json")


def unit_dir():
    return os.path.join(_config_home(), "systemd", "user")


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".")  # 0600
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def setting():
    """True, False, or None when never chosen (install.sh turns it on then)."""
    value = _load(config_path()).get("reminders")
    return value if isinstance(value, bool) else None


def set_setting(on):
    config = _load(config_path())
    config["reminders"] = bool(on)
    _save(config_path(), config)


def stage(expires, today):
    if not expires:
        return ""
    try:
        days = (dt.date.fromisoformat(expires) - today).days
    except ValueError:
        return ""
    if days < 0:
        return "expired"
    if days == 0:
        return "today"
    return "week" if days <= WEEK else ""


def due(entries, reminded, today):
    """The reminders to send now: [(entry, stage, days)], and the new state.

    A key is reminded once per stage. Renewing it (a new expiry date) starts
    over; a key that was removed is dropped from the state.
    """
    out, state = [], {}
    for e in entries:
        s = stage(e.get("expires", ""), today)
        if not s:
            continue
        before = reminded.get(e["name"])
        last = before.get("stage", "") if isinstance(before, dict) and before.get("expires") == e["expires"] else ""
        if last not in STAGES:
            last = ""
        if STAGES.index(s) > STAGES.index(last):
            days = (dt.date.fromisoformat(e["expires"]) - today).days
            out.append((e, s, days))
            last = s
        state[e["name"]] = {"expires": e["expires"], "stage": last}
    return out, state


def message(e, s, days):
    """(title, body) for a notification. Names and dates only."""
    who = "%s (%s)" % (e["name"], e["provider"]) if e.get("provider") else e["name"]
    if s == "expired":
        title = "API key %s has expired" % e["name"]
        body = "%s expired on %s. Renew it, then: keys add %s --force" % (who, e["expires"], e["name"])
    elif s == "today":
        title = "API key %s expires today" % e["name"]
        body = "Renew %s, then: keys add %s --force" % (who, e["name"])
    else:
        title = "API key %s expires in %d day%s" % (e["name"], days, "" if days == 1 else "s")
        body = "%s expires on %s. Renew it, then: keys add %s --force" % (who, e["expires"], e["name"])
    return title, body + "\nTurn reminders off: keys remind off"


def notify(title, body, run=None, glyph=GLYPH, seconds=0, command=()):
    """Send a desktop notification; False when there's no way to. On Omarchy,
    it stays for `seconds` (0: as usual) and clicking it runs `command`."""
    if shutil.which("omarchy-notification-send"):
        argv = ["omarchy-notification-send", "-g", glyph] + (["-t", str(seconds * 1000)] if seconds else []) + [title, body]
        if command:
            argv += ["--exec", *command]
    elif shutil.which("notify-send"):
        argv = ["notify-send", "--app-name=keys", title, body]
    else:
        return False
    run = run or subprocess.run
    try:
        return run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def catch_up(launcher):
    """The keys were just unlocked: the timer may have found them locked."""
    if setting() is not True:
        return
    try:
        subprocess.Popen([launcher, "remind", "now", "--quiet"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


@contextlib.contextmanager
def _alone():
    """Whether no other `remind now` is at it, so none is sent twice."""
    try:
        os.makedirs(os.path.dirname(reminded_path()), mode=0o700, exist_ok=True)
        fd = os.open(reminded_path() + ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    except OSError:
        yield True
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


def run_now(entries, today=None, send=notify):
    with _alone() as alone:
        return _run_now(entries, today, send) if alone else []


def _run_now(entries, today, send):
    """What the timer runs. Returns the reminders sent."""
    if setting() is False:
        return []
    today = today or dt.date.today()
    todo, state = due(entries, _load(reminded_path()), today)
    sent = []
    for e, s, days in todo:
        title, body = message(e, s, days)
        if send(title, body):
            sent.append((e["name"], s))
        else:  # not sent: try again next time
            state.pop(e["name"], None)
    _save(reminded_path(), state)
    return sent


# ---- the systemd user timer -------------------------------------------------

def units(launcher):
    # The condition: if the checkout is removed (omarchy plugin remove), the
    # timer finds nothing to run and stays quiet instead of failing daily.
    service = """[Unit]
Description=keys: remind before an API key expires
ConditionPathExists=%s

[Service]
Type=oneshot
ExecStart=%s remind now
""" % (launcher, launcher)
    timer = """[Unit]
Description=keys: check API key expiry dates daily

[Timer]
OnStartupSec=2min
OnCalendar=*-*-* 10:00
Persistent=true

[Install]
WantedBy=timers.target
"""
    return {UNIT + ".service": service, UNIT + ".timer": timer}


def _systemctl(*args, run=None):
    if not shutil.which("systemctl"):
        return False
    run = run or subprocess.run
    try:
        return run(["systemctl", "--user"] + list(args), stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def enable(launcher, run=None):
    """Write the units and start the timer. True when systemd took it."""
    os.makedirs(unit_dir(), exist_ok=True)
    for name, text in units(launcher).items():
        path = os.path.join(unit_dir(), name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return _systemctl("daemon-reload", run=run) and _systemctl("enable", "--now", UNIT + ".timer", run=run)


def disable(run=None):
    _systemctl("disable", "--now", UNIT + ".timer", run=run)
    removed = False
    for name in units("").keys():
        path = os.path.join(unit_dir(), name)
        if os.path.isfile(path) and not os.path.islink(path):
            os.remove(path)
            removed = True
    if removed:
        _systemctl("daemon-reload", run=run)


def timer_active(run=None):
    return _systemctl("is-active", "--quiet", UNIT + ".timer", run=run)


def timer_installed():
    return os.path.isfile(os.path.join(unit_dir(), UNIT + ".timer"))
