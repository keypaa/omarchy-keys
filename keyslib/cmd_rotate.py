"""keys rotate: replace a key with a new one, and what's left to do after.

You make the new key and delete the old one on the provider's site; keys does
what's between. Nothing changes until the provider has accepted the new key,
and the old one is only forgotten once the new one is saved. keys keeps no copy
of it: ~/.local/state/keys/rotated.json has its masked hint and the day, so you
can be reminded to delete it.
"""

import datetime as dt
import json
import os
import subprocess
import sys

from . import atrest, check, detect, dotenv, files, log, scan
from .cmd_keys import forget_check, read_secret, sorted_entries, tidy_clipboard
from .model import KeysError, display_provider, entry, mask, may_be, no_key, quoted, validate_expiry, validate_name
from .ui import printable, say, tilde, warn, yes

OLD = 365     # days: worth replacing
UNUSED = 180  # days without a use: worth deleting
REMIND = (1, 7)  # days after, when the old key wasn't deleted
MAX_FILES = 20000

# Where each provider makes and deletes its keys. Constants: they're opened in
# your browser, so nothing stored or received may change them.
PAGES = {
    "airtable": "https://airtable.com/create/tokens",
    "anthropic": "https://platform.claude.com/settings/keys",
    "apify": "https://console.apify.com/settings/integrations",
    "asana": "https://app.asana.com/0/my-apps",
    "assemblyai": "https://www.assemblyai.com/dashboard/api-keys",
    "baseten": "https://app.baseten.co/settings/api_keys",
    "brevo": "https://app.brevo.com/settings/keys/api",
    "browserbase": "https://www.browserbase.com/overview",
    "buildkite": "https://buildkite.com/user/api-access-tokens",
    "cartesia": "https://play.cartesia.ai/keys",
    "cerebras": "https://cloud.cerebras.ai/platform/",
    "circleci": "https://app.circleci.com/settings/user/tokens",
    "clickup": "https://app.clickup.com/settings/apps",
    "cloudflare": "https://dash.cloudflare.com/profile/api-tokens",
    "cohere": "https://dashboard.cohere.com/api-keys",
    "deepgram": "https://console.deepgram.com/",
    "deepinfra": "https://deepinfra.com/dash/keys",
    "deepseek": "https://platform.deepseek.com/api_keys",
    "digitalocean": "https://cloud.digitalocean.com/account/api/tokens",
    "discord": "https://discord.com/developers/applications",
    "doppler": "https://dashboard.doppler.com/",
    "e2b": "https://console.e2b.dev/",
    "elevenlabs": "https://elevenlabs.io/app/settings/api-keys",
    "exa": "https://dashboard.exa.ai/api-keys",
    "fal": "https://fal.ai/dashboard/keys",
    "featherless": "https://featherless.ai/",
    "figma": "https://www.figma.com/settings",
    "firecrawl": "https://www.firecrawl.dev/app/api-keys",
    "fireworks": "https://app.fireworks.ai/settings/users/api-keys",
    "gemini": "https://aistudio.google.com/apikey",
    "github": "https://github.com/settings/tokens",
    "groq": "https://console.groq.com/keys",
    "heroku": "https://dashboard.heroku.com/account",
    "hetzner": "https://console.hetzner.cloud/",
    "huggingface": "https://huggingface.co/settings/tokens",
    "kilo": "https://app.kilo.ai/profile",
    "lambda": "https://cloud.lambda.ai/api-keys",
    "linear": "https://linear.app/settings/account/security",
    "linkup": "https://app.linkup.so/",
    "linode": "https://cloud.linode.com/profile/tokens",
    "minimax": "https://platform.minimax.io/user-center/basic-information/interface-key",
    "mistral": "https://console.mistral.ai/api-keys",
    "modal": "https://modal.com/settings/tokens",
    "moonshot": "https://platform.moonshot.ai/console/api-keys",
    "nebius": "https://tokenfactory.nebius.com/",
    "neon": "https://console.neon.tech/app/settings/api-keys",
    "netlify": "https://app.netlify.com/user/applications",
    "notion": "https://www.notion.so/profile/integrations",
    "novita": "https://novita.ai/settings/key-management",
    "npm": "https://www.npmjs.com/",
    "nvidia": "https://build.nvidia.com/settings/api-keys",
    "openai": "https://platform.openai.com/api-keys",
    "openrouter": "https://openrouter.ai/settings/keys",
    "perplexity": "https://console.perplexity.ai/",
    "pinecone": "https://app.pinecone.io/",
    "poe": "https://poe.com/api/keys",
    "postman": "https://go.postman.co/settings/me/api-keys",
    "render": "https://dashboard.render.com/u/settings",
    "replicate": "https://replicate.com/account/api-tokens",
    "requesty": "https://app.requesty.ai/",
    "resend": "https://resend.com/api-keys",
    "runway": "https://dev.runwayml.com/",
    "sendgrid": "https://app.sendgrid.com/settings/api_keys",
    "sentry": "https://sentry.io/settings/account/api/auth-tokens/",
    "slack": "https://api.slack.com/apps",
    "stability": "https://platform.stability.ai/account/keys",
    "stripe": "https://dashboard.stripe.com/apikeys",
    "supabase": "https://supabase.com/dashboard/account/tokens",
    "tailscale": "https://console.tailscale.com/admin/settings/keys",
    "tavily": "https://app.tavily.com/home",
    "terraform": "https://app.terraform.io/app/settings/tokens",
    "todoist": "https://app.todoist.com/app/settings/integrations",
    "together": "https://api.together.ai/settings/api-keys",
    "tokenrouter": "https://www.tokenrouter.com/",
    "vast": "https://cloud.vast.ai/manage-keys/",
    "venice": "https://venice.ai/settings/api",
    "vercel": "https://vercel.com/account/tokens",
    "vercelaigateway": "https://vercel.com/dashboard/ai-gateway/api-keys",
    "voyage": "https://dashboard.voyageai.com/",
    "vultr": "https://my.vultr.com/settings/",
    "wandb": "https://wandb.ai/settings",
    "xai": "https://console.x.ai/",
}


def page(provider):
    return PAGES.get(check.canonical(provider))


def at_provider(provider):
    return page(provider) or "%s's site" % (provider or "its provider")


# ---- old keys still to delete -----------------------------------------------

def state_path():
    return os.path.join(files.state_home(), "keys", "rotated.json")


def _days(day, today):
    """Days since `day`, or None for what isn't one."""
    try:
        return (today - dt.date.fromisoformat(day)).days
    except (TypeError, ValueError):
        return None


def pending():
    """[{name, provider, old, day, reminded}]: replaced, not known to be deleted."""
    out = files.load(state_path()).get("waiting")
    return [p for p in out if isinstance(p, dict) and _days(p.get("day"), dt.date.today()) is not None
            and all(isinstance(p.get(k), str) for k in ("name", "provider", "old"))] if isinstance(out, list) else []


def _keep(waiting):
    files.save(state_path(), dict(files.load(state_path()), waiting=waiting))


def deleted(name, hint=None):
    """Forget the old key(s) of `name`. -> how many there were."""
    before = pending()
    after = [p for p in before if p["name"] != name or hint and p["old"] != hint]
    if len(after) != len(before):
        _keep(after)
    return len(before) - len(after)


def remind(send, today=None):
    """What the daily timer runs; it needs no key, so it works while they're
    locked. -> the names it reminded about."""
    today, waiting, sent = today or dt.date.today(), pending(), []
    for p in waiting:
        reminded = p.get("reminded") if p.get("reminded") in (0, *REMIND) else 0
        stage = max([d for d in REMIND if d <= _days(p["day"], today)], default=0)
        if stage > reminded and send(
                "Delete the old %s key" % p["name"],
                "It may still work. Delete %s at %s, then: keys rotate --done %s\nTurn reminders off: keys remind off"
                % (p["old"], at_provider(p["provider"]), p["name"])):
            p["reminded"] = stage
            sent.append(p["name"])
    if sent:
        _keep(waiting)
    return sent


def remind_aged(entries, send, today=None):
    """Once for each key that has been the same for a year."""
    today, state = today or dt.date.today(), files.load(state_path())
    known = state.get("aged") if isinstance(state.get("aged"), dict) else {}
    aged = {e["name"]: e["created"] for e in entries if _aged(e, today)}
    new = sorted(n for n, day in aged.items() if known.get(n) != day)
    if new and not send("%s over a year old" % ("API key %s is" % new[0] if len(new) == 1 else "%d API keys are" % len(new)),
                        "Worth replacing: %s. To do it: keys rotate %s\nTurn reminders off: keys remind off"
                        % (", ".join(new[:5]) + (" and more" if len(new) > 5 else ""), new[0] if len(new) == 1 else "NAME")):
        return []
    if aged != known:
        files.save(state_path(), dict(state, aged=aged))
    return new


# ---- which keys need it -----------------------------------------------------

def _aged(e, today):
    """An old key, unless it has a date of its own, which has its reminders."""
    return not e["expires"] and (_days(e["created"], today) or 0) >= OLD


def _unused(entries, today):
    """Names not used through keys for UNUSED days, as far as the log goes."""
    if not log.enabled():
        return set()
    uses = log.read()
    since = lambda e: _days(e["at"][:10], today) or 0
    if not uses or since(uses[0]) < UNUSED:
        return set()
    recent = {n for u in uses if since(u) < UNUSED and u.get("did") != "check" for n in u["keys"]}
    return {e["name"] for e in entries if e["name"] not in recent and (_days(e["created"], today) or 0) >= UNUSED}


def reasons(entries, today=None):
    """[(entry, [why])]: the keys worth replacing, or deleting."""
    today, checked = today or dt.date.today(), check.load_results()
    unused, out = _unused(entries, today), []
    for e in entries:
        why, last = [], checked.get(e["name"])
        if e["expiry"] == "expired":
            why.append("expired on %s" % e["expires"])
        elif e["expiry"] == "soon":
            why.append("expires on %s" % e["expires"])
        if isinstance(last, dict) and last.get("status") == "invalid":
            why.append("its provider refused it on %s" % str(last.get("checked", "?"))[:10])
        if _aged(e, today):
            why.append("saved %s, over a year ago" % e["created"])
        if e["name"] in unused:
            why.append("not used through keys for 6 months: if nothing needs it, delete it")
        if why:
            out.append((e, why))
    return out


def report(store, as_json):
    entries, waiting = sorted_entries(store), pending()
    found = reasons(entries)
    if as_json:
        print(json.dumps({"rotate": [{"name": e["name"], "provider": e["provider"], "why": why} for e, why in found],
                          "delete": [{k: p[k] for k in ("name", "provider", "old", "day")} for p in waiting]},
                         ensure_ascii=False))
        return 0
    if found:
        width = max(len(e["name"]) for e, _ in found)
        say("Worth replacing:")
        for e, why in found:
            say("  %s  %s" % (e["name"].ljust(width), "; ".join(why)))
        say("To replace one: keys rotate NAME")
    if waiting:
        say("%sReplaced, but the old key may still work:" % ("\n" if found else ""))
        for p in waiting:
            say("  %s  %s, replaced %s. Delete it at %s" % (p["name"], p["old"], p["day"], at_provider(p["provider"])))
        say("Once deleted: keys rotate --done NAME")
    if not found and not waiting:
        say("No key needs replacing: none is expired, refused or over a year old. To replace one anyway: keys rotate NAME"
            if entries else "No keys yet. Copy one from your provider, then: keys add -c")
    return 0


# ---- replacing one ----------------------------------------------------------

def open_page(url):
    try:
        subprocess.Popen(["xdg-open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        warn("couldn't open your browser")


def new_key(e, from_clipboard, person):
    """-> (the new key, whether it came from the clipboard)."""
    from . import sysclip
    if person and not from_clipboard:
        import getpass
        say("1. Make a new key at %s" % at_provider(e["provider"]))
        if page(e["provider"]) and input("   Press Enter to open it in your browser, or n if you have the key: ").strip() == "":
            open_page(page(e["provider"]))
        typed = getpass.getpass("2. Copy the new key and press Enter, or paste it here (hidden): ").strip()
        if typed:
            secret = typed
        else:
            secret, from_clipboard = sysclip.read(), True
    else:
        secret = sysclip.read() if from_clipboard else read_secret()
    if not detect.looks_like_key(secret):
        raise KeysError("%s doesn't look like an API key (one word, 16 to 512 characters). Nothing was changed"
                        % ("the clipboard" if from_clipboard else "that"))
    return secret, from_clipboard


def refuse_wrong(store, e, secret, old):
    """The mistakes a clipboard makes: the old key, or another one."""
    if secret == old:
        raise KeysError("that's the key %s already has. Copy the new one, then try again" % e["name"])
    for other in sorted_entries(store):
        if other["name"] != e["name"] and may_be(other["hint"], secret) and store.secret(other["name"]) == secret:
            raise KeysError("that key is already saved, as %s. Nothing was changed" % other["name"])
    found = detect.provider_for(secret)
    if found and check.canonical(found) != check.canonical(e["provider"]) and (
            check.can_check(e["provider"]) or detect.provider_for(old)):
        raise KeysError("that looks like a key from %s, and %s is from %s. Nothing was changed"
                        % (found, e["name"], e["provider"]))


def tested(e, secret, person):
    """The provider's answer about the new key; raises unless it may be saved."""
    if not check.can_check(e["provider"]):
        say("   %s has no way to test a key, so this one is saved untested" % (e["provider"] or "Its provider"))
        return None
    result = check.check(e["provider"], secret)
    if result["status"] == check.OK:
        say("   The new key %s" % result["detail"])
        return result
    what = "The new key wasn't accepted: %s" if result["status"] != check.ERROR else "Couldn't test the new key: %s"
    if result["status"] == check.ERROR and person:
        say("   " + what % result["detail"])
        if yes("   Save it anyway?"):
            return None
        raise KeysError("nothing was changed: %s still has the old key" % e["name"])
    raise KeysError("%s. Nothing was changed: %s still has the old key%s" % (
        (what % result["detail"])[0].lower() + (what % result["detail"])[1:], e["name"],
        " (to save it untested: --no-check)" if result["status"] == check.ERROR else ""))


def folders(name, extra):
    """Where the old key may be in a file: here, and where the log says it was
    used. Not the whole home folder: that takes minutes."""
    home, out = os.path.realpath(os.path.expanduser("~")), []
    used = [u.get("folder") for u in log.read() if name in u["keys"] and u.get("did") in ("run", "env")]
    for path in [os.getcwd()] + used:
        real = os.path.realpath(path) if isinstance(path, str) else ""
        if os.path.isdir(real) and not (home + os.sep).startswith(real.rstrip(os.sep) + os.sep):
            out.append(real)
    out += [os.path.realpath(p) for p in extra]
    out = sorted(set(out))
    return [p for p in out if not any(p != q and p.startswith(q.rstrip(os.sep) + os.sep) for q in out)]


def update_files(name, provider, old, new, extra, person):
    """The .env files that still hold the old key: say which, and offer to put
    the new one there."""
    where = folders(name, extra)
    found, state = scan.scan(where, {name: (old, provider)}, limit=MAX_FILES) if where else ([], {})
    kinds = {f["path"]: f for f in found if f["name"] == name and f["kind"] != "keyring"}
    if state.get("stopped"):
        warn("stopped looking for the old key after {:,} files".format(MAX_FILES))
    if not kinds:
        return
    say("The old key is still in:")
    for path, f in kinds.items():
        say("  %s%s" % (printable(tilde(path)), "  (git tracks this file: the old key stays in its history)" if f["tracked"] else ""))
    ready = [p for p, f in kinds.items() if f["kind"] in ("env", "keys-env") and not f["tracked"]
             and not os.path.islink(p) and os.stat(p).st_uid == os.getuid()]
    if ready and person and yes("Put the new key in %s?" % ("it" if len(ready) == len(kinds) == 1 else
                                                              "the .env %s" % ("file" if len(ready) == 1 else "files"))):
        for path in ready:
            try:
                text = dotenv.read(path)
                if text is None or old not in text:
                    raise KeysError("%s changed meanwhile" % tilde(path))
                dotenv.write_private(path, text.replace(old, new))
                say("  Updated %s" % printable(tilde(path)))
                del kinds[path]
            except (KeysError, OSError) as e:
                warn("%s: not updated" % (e if isinstance(e, KeysError) else "%s: %s" % (tilde(path), e.strerror)))
    if kinds:
        say("Put the new key in %s yourself, or read it from the environment instead: keys run"
            % ("that file" if len(kinds) == 1 else "those files"))


def delete_old(e, old, person, may_check):
    """The last step is at the provider. Where it can be asked, see it's done."""
    name, hint = e["name"], mask(old)
    result = check.check(e["provider"], old) if may_check else {"status": check.UNSUPPORTED}
    if result["status"] == check.INVALID:
        deleted(name, hint)
        say("The old key (%s) no longer works, so there's nothing left to do." % hint)
        return
    say("%sLast: delete the old key (%s) at %s%s" % (
        "3. " if person else "", hint, at_provider(e["provider"]),
        ". It still works" if result["status"] == check.OK else ""))
    while person and result["status"] == check.OK:
        if input("   Press Enter once it's deleted, or type later: ").strip():
            break
        result = check.check(e["provider"], old)
        if result["status"] == check.INVALID:
            deleted(name, hint)
            say("   The old key no longer works. All done.")
            return
        say("   It still works; some providers take a few minutes." if result["status"] == check.OK
            else "   Couldn't tell: %s" % result["detail"])
    say("You'll be reminded if you forget. Once it's deleted: keys rotate --done %s" % name)


def cmd_rotate(store, args):
    if not args.name:
        if args.done or args.from_clipboard or args.expires or args.search or args.no_check:
            raise KeysError("which key? keys rotate NAME. Without a name, it lists the keys that need replacing")
        return report(store, args.json)
    if args.json:
        raise KeysError("--json is for the list: keys rotate --json")
    if args.done:
        if not deleted(args.name):  # it may have been renamed or removed since
            raise KeysError("no old key of %s is waiting to be deleted" % quoted(args.name))
        say("Noted: the old key of %s is deleted." % args.name)
        return 0
    name = validate_name(args.name)
    attrs = store.get(name)
    if not attrs:
        raise no_key(name)
    expires = validate_expiry(args.expires) if args.expires is not None else None
    for path in args.search or ():
        if not os.path.isdir(path):
            raise KeysError("no such folder: %s" % quoted(path))
    if not atrest.warn_before_saving():
        return 1
    e, old, person = entry(attrs), store.secret(name), sys.stdin.isatty()
    secret, from_clipboard = new_key(e, args.from_clipboard, person)
    refuse_wrong(store, e, secret, old)
    result = None if args.no_check else tested(e, secret, person)

    now = store.get(name)
    if now is None or store.secret(name) != old:
        raise KeysError("%s changed meanwhile. Nothing was changed here; try again" % name)
    found = (result or {}).get("expires", "")
    attrs = dict(now, created=dt.date.today().isoformat(), hint=mask(secret), expires=found if expires is None else expires)
    store.replace(name, attrs, secret)
    log.record("rotate", [name])
    say("Saved: %s is now %s%s" % (name, attrs["hint"], ", until %s" % attrs["expires"] if attrs["expires"] else ""))
    if now.get("expires") and not attrs["expires"]:
        say("  The old key's expiry (%s) was cleared; if this one expires: keys edit %s --expires 90d" % (now["expires"], name))
    try:
        _keep([p for p in pending() if (p["name"], p["old"]) != (name, mask(old))]
              + [{"name": name, "provider": display_provider(e["provider"]), "old": mask(old),
                  "day": dt.date.today().isoformat(), "reminded": 0}])
        if result:
            check.record(name, result)
        else:
            forget_check(name)
    except OSError as error:
        warn("couldn't write down that the old key is still to delete (%s): there'll be no reminder" % error.strerror)
    tidy_clipboard(secret, from_clipboard)
    update_files(name, e["provider"], old, secret, args.search or [], person)
    delete_old(e, old, person, not args.no_check and check.can_check(e["provider"]))
    return 0
