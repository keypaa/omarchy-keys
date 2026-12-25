"""keys check (ask providers whether keys work) and keys remind (expiry notifications)."""

import json
import sys

from . import check as checks, cmd_backup, cmd_rotate, log, remind
from .cmd_keys import sorted_entries
from .files import LAUNCHER
from .model import KeyringLocked, KeysError, may_be, quoted, validate_name
from .ui import say, warn

MARKS = {checks.OK: "✓", checks.INVALID: "✗", checks.ERROR: "!", checks.UNSUPPORTED: "–", checks.REFUSED: "✗"}


def cmd_check(store, args, connect=None):
    if args.providers:
        say("keys check sends a key only to its own provider, at:")
        for name, host in checks.describe():
            say("  %-12s https://%s" % (name, host))
        say("Other providers can't be checked; their keys are never sent anywhere.")
        return 0

    entries = sorted_entries(store)
    if args.names:
        wanted = [validate_name(n) for n in args.names]
        known = {e["name"]: e for e in entries}
        missing = [n for n in wanted if n not in known]
        if missing:
            raise KeysError("no key named %s" % ", ".join(quoted(n) for n in missing))
        entries = [known[n] for n in wanted]
    if not entries:
        say("No keys to check.")
        return 0

    rows = []
    for e in entries:
        if not checks.can_check(e["provider"]):
            # Never read from the keyring: there's nowhere safe to send it.
            result = {"status": checks.UNSUPPORTED,
                      "detail": "no key check for %s" % (e["provider"] or "this provider")}
        else:
            log.record("check", [e["name"]])
            secret = store.secret(e["name"])
            result = checks.check(e["provider"], secret, connect=connect)
            now = store.get(e["name"])
            # Replaced or removed while the provider answered?
            if now is None or not (may_be(now["hint"], secret) if now.get("hint") else store.secret(e["name"]) == secret):
                result = {"status": checks.ERROR, "detail": "changed meanwhile; check it again"}
            if result["status"] in (checks.OK, checks.INVALID, checks.REFUSED):
                checks.record(e["name"], result)
            # The provider knows when the key expires (GitHub does): record it,
            # so reminders work without the user typing the date.
            if result.get("expires") and result["expires"] != e["expires"]:
                attrs = store.get(e["name"])
                if attrs is not None:
                    attrs["expires"] = result["expires"]
                    store.update(e["name"], attrs)
                    result["recorded"] = True
        rows.append((e, result))

    if args.json:
        out = [{"name": e["name"], "provider": e["provider"], "status": r["status"], "detail": r.get("detail", ""),
                **({"expires": r["expires"]} if r.get("expires") else {})} for e, r in rows]
        json.dump(out, sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
    else:
        width = max(len(e["name"]) for e, _ in rows)
        for e, r in rows:
            say("%s %s  %s" % (MARKS[r["status"]], e["name"].ljust(width), r.get("detail", "")))
        for e, r in rows:
            if r.get("recorded"):
                say("\n%s says %s expires on %s; recorded, so you'll get a reminder before then."
                    % (e["provider"], e["name"], r["expires"]))
    return 1 if any(r["status"] == checks.INVALID for _, r in rows) else 0


def cmd_remind(store, args):
    action = args.action or "status"
    if action == "on":
        remind.set_setting(True)
        if remind.enable(LAUNCHER):
            say("Reminders on: a notification a week before a key expires, on the day, and once it has.")
        else:
            say("Reminders on, but systemd couldn't start the daily timer; run `keys remind now` yourself.")
        say("Turn them off with: keys remind off")
        return 0
    if action == "off":
        remind.set_setting(False)
        remind.disable()
        say("Reminders off. Expiry dates still show in `keys list` and the panel.")
        return 0
    if action == "status" and args.json:
        # For the panel, which hides its bar mark when reminders are off.
        on = remind.setting()
        print(json.dumps({"reminders": on, "timer": bool(on) and remind.timer_active()}))
        return 0
    if action == "now":
        if remind.setting() is not False and cmd_backup.remind(remind.notify) and not args.quiet:
            say("Reminded: back up the vault")
        if remind.setting() is not False:
            for name in cmd_rotate.remind(remind.notify):
                if not args.quiet:
                    say("Reminded: delete the old key of %s" % name)
        try:
            entries = sorted_entries(store)
            sent = remind.run_now(entries)
            if remind.setting() is not False:
                sent += [(name, "over a year old") for name in cmd_rotate.remind_aged(entries, remind.notify)]
        except KeyringLocked as e:
            # Every morning until a key is first used: not a failed timer.
            warn("%s; no expiry date was checked" % e.problem)
            return 0
        if not args.quiet:
            for name, stage in sent:
                say("Reminded: %s (%s)" % (name, stage))
            if remind.setting() is False:
                say("Reminders are off (keys remind on).")
            elif not sent:
                say("Nothing to remind about.")
        return 0
    # status
    on = remind.setting()
    say("Reminders: %s" % ("on" if on else "off" if on is False else "not set up (keys remind on)"))
    if on:
        say("Daily timer: %s" % ("running" if remind.timer_active() else
                                  "installed, not running" if remind.timer_installed() else "missing (keys remind on)"))
    # Last: the lines above don't need the keyring, and install.sh reads them.
    dated = [e for e in sorted_entries(store) if e["expires"]]
    if not dated:
        say("No key has an expiry date. Set one with: keys edit NAME --expires YYYY-MM-DD")
    else:
        for e in sorted(dated, key=lambda e: e["expires"]):
            flag = {"expired": "  EXPIRED", "soon": "  soon"}.get(e["expiry"], "")
            say("  %s  %s%s" % (e["expires"], e["name"], flag))
    return 0
