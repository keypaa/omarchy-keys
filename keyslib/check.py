"""keys check: ask each key's own provider whether the key still works.

This is the only place keys talks to the network, and only when asked (keys
check, keys rotate, the panel's test). The
rules that keep a key from going anywhere it shouldn't:

- Every endpoint is a constant in PROVIDERS below: a fixed https host and
  path per provider, and a fixed question for the few that take one. Every
  request only reads: none costs credit or changes anything. Nothing a user, a .keys file, an environment variable or
  a server says can change where a key is sent.
- A key goes only to the provider it belongs to: its stored provider must be
  in PROVIDERS, the key must have that provider's prefix (when it has one),
  and its prefix must not name another provider. A key labelled "OpenRouter"
  that starts with sk-ant- is refused, not sent.
- http.client talks to that one host: TLS with certificate and hostname
  checks, no proxy from the environment, and no redirects. A redirect is
  reported as an error and never followed, since following one would carry
  the key's header to wherever it points.
- Responses are bounded (64 KB, 10 s), and only numbers and a validated
  account name or date are read from them: no response text is ever printed, so an
  error page that echoes the key can't put it on screen.
"""

import datetime as dt
import json
import os
import re

from . import detect, files
from .model import provider_id

TIMEOUT = 10
MAX_BODY = 64 * 1024
USER_AGENT = "keys-check"

OK, INVALID, ERROR, UNSUPPORTED, REFUSED = "ok", "invalid", "error", "unsupported", "refused"


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or abs(value) > 1e12:  # NaN, absurd
        return None
    return value


def _fmt(value):
    """1234.5 -> '1,234.50'; 1234 -> '1,234'."""
    if isinstance(value, int) or float(value).is_integer():
        return "{:,}".format(int(value))
    return "{:,.2f}".format(value)


ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,38}$")


def _account(value):
    return value if isinstance(value, str) and ACCOUNT_RE.match(value) else None


# ---- what each provider's answer tells us (beyond "the key works") ----------

def _dict(data, *path):
    """data[a][b]..., {} where that isn't there."""
    for name in path:
        data = data.get(name) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


def _expires(value):
    """{"expires": day} for '2027-01-31T10:00:00Z' or milliseconds since 1970."""
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return {"expires": dt.datetime.fromtimestamp(value / 1000, dt.timezone.utc).date().isoformat()}
        if isinstance(value, str) and re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])", value):
            return {"expires": dt.date.fromisoformat(value[:10]).isoformat()}
    except (ValueError, OverflowError, OSError):
        pass
    return {}


def _openrouter(data, headers):
    d = _dict(data, "data")
    out = _expires(d.get("expires_at"))
    remaining, usage = _number(d.get("limit_remaining")), _number(d.get("usage"))
    if remaining is not None:
        out.update(detail="$%s left" % _fmt(remaining), credit=remaining)
    elif usage is not None:
        out["detail"] = "$%s used, no limit" % _fmt(usage)
    return out


def _firecrawl(data, headers):
    d = data.get("data") if isinstance(data, dict) else None
    remaining = _number(d.get("remainingCredits", d.get("remaining_credits"))) if isinstance(d, dict) else None
    if remaining is None:
        return {}
    return {"detail": "%s credits left" % _fmt(remaining), "credit": remaining}


def _deepseek(data, headers):
    if not isinstance(data, dict):
        return {}
    parts = []
    for info in data.get("balance_infos") or []:
        if not isinstance(info, dict) or info.get("currency") not in ("USD", "CNY"):
            continue
        try:
            total = float(info.get("total_balance"))
        except (TypeError, ValueError):
            continue
        parts.append(("$%s" if info["currency"] == "USD" else "¥%s") % _fmt(total))
    out = {"detail": " + ".join(parts[:2]) + " left"} if parts else {}
    if data.get("is_available") is False:
        out = {"detail": "no balance left", "credit": 0}
    return out


def _github(data, headers):
    out = {}
    login = _account(data.get("login")) if isinstance(data, dict) else None
    if login:
        out["detail"] = "as %s" % login
    # Fine-grained and classic tokens with an expiry say when, in a header.
    out.update(_expires(headers.get("github-authentication-token-expiration")))
    return out


def _huggingface(data, headers):
    return dict(_named(_dict(data).get("name")), **_expires(_dict(data, "auth").get("expiresAt")))


def _named(name):
    return {"detail": "as %s" % name} if _account(name) else {}


def _replicate(data, headers):
    return _named(_dict(data).get("username"))


def _xai(data, headers):
    if isinstance(data, dict) and (data.get("api_key_blocked") is True or data.get("api_key_disabled") is True):
        return {"status": INVALID, "detail": "blocked or disabled"}
    return {}


def _left(limit, used):
    limit, used = _number(limit), _number(used)
    if limit is None or used is None or limit <= 0:
        return None
    return max(limit - used, 0)


def _tavily(data, headers):
    if not isinstance(data, dict):
        return {}
    key, account = data.get("key"), data.get("account")
    # The key's own cap when it has one, else the plan's.
    left = _left(key.get("limit"), key.get("usage")) if isinstance(key, dict) else None
    if left is None and isinstance(account, dict):
        left = _left(account.get("plan_limit"), account.get("plan_usage"))
    return {"detail": "%s credits left" % _fmt(left), "credit": left} if left is not None else {}


def _elevenlabs(data, headers):
    if not isinstance(data, dict):
        return {}
    left = _left(data.get("character_limit"), data.get("character_count"))
    return {"detail": "%s credits left" % _fmt(left), "credit": left} if left is not None else {}


NO_PERMISSION = {"status": OK, "detail": "works (it has no permission to say more)"}


def _refused(host, status):
    return {"status": INVALID, "detail": "%s refused it (HTTP %d)" % (host, status)}


def _elevenlabs_denied(status, data, secret):
    # ElevenLabs keys are restricted by default: a real key without the User
    # permission is turned away from the plan with missing_permissions, which
    # only a key ElevenLabs recognised can get. A bad key gets invalid_api_key,
    # with a 401 or, for some shapes of key, a 400.
    d = data.get("detail") if isinstance(data, dict) else None
    reason = d.get("status") if isinstance(d, dict) else None
    if reason == "missing_permissions" and status in (401, 403):
        return {"status": OK, "detail": "works (it has no permission to read the plan)"}
    if reason == "invalid_api_key":
        return _refused("api.elevenlabs.io", status)
    return None


def _openai_denied(status, data, secret):
    # A restricted key that may not list the models: only a real one gets this.
    message = _dict(data, "error").get("message")
    if isinstance(message, str) and "Missing scopes" in message:
        return NO_PERMISSION


def _gemini_denied(status, data, secret):
    # A bad key gets a 400, like a badly written request.
    details = _dict(data, "error").get("details")
    if isinstance(details, list) and any(_dict(d).get("reason") == "API_KEY_INVALID" for d in details):
        return _refused("generativelanguage.googleapis.com", status)


def _xai_denied(status, data, secret):
    message = _dict(data).get("error")
    if isinstance(message, str) and message.startswith("Incorrect API key"):
        return _refused("api.x.ai", status)


def _exa_denied(status, data, secret):
    tag = _dict(data).get("tag")
    if tag == "INVALID_REQUEST_BODY" and status == 400:
        return {"status": OK, "detail": "works"}
    if tag != "INVALID_API_KEY":
        return {"status": ERROR, "detail": "api.exa.ai answered HTTP %d, which doesn't say if the key works" % status}


def _wandb(data, headers):
    # Anyone may ask who they are; a bad key is told "nobody".
    if "data" not in _dict(data):
        return {"status": ERROR, "detail": "api.wandb.ai didn't say whether it works"}
    user = _dict(data, "data", "viewer")
    return _named(user.get("username")) if user else {"status": INVALID, "detail": "api.wandb.ai doesn't know it"}


def _slack(data, headers):
    # Slack answers 200 to everything, and says in the body how it went.
    d = _dict(data)
    if d.get("ok") is True:
        return _named(d.get("user"))
    if d.get("error") in ("invalid_auth", "not_authed", "account_inactive", "token_revoked", "token_expired"):
        return {"status": INVALID, "detail": "slack.com refused it"}
    return {"status": ERROR, "detail": "slack.com didn't say whether it works"}


def _cloudflare(data, headers):
    d = _dict(data, "result")
    if d.get("status") in ("disabled", "expired"):
        return {"status": INVALID, "detail": d["status"]}
    return _expires(d.get("expires_on"))


def _cloudflare_denied(status, data, secret):
    # Tokens a user owns are asked about here; an account's need its number.
    if not secret.startswith("cfut_"):
        return {"status": ERROR, "detail": "no user token of Cloudflare's; one owned by an account can't be checked"}


def _vercel(data, headers):
    return _expires(_dict(data, "token").get("expiresAt"))


def _moonshot(data, headers):
    left = _number(_dict(data, "data").get("available_balance"))
    return {"detail": "$%s left" % _fmt(left), "credit": max(left, 0)} if left is not None else {}


def _tokenrouter(data, headers):
    # It runs new-api (github.com/QuantumNous/new-api), whose code says what this
    # holds. 500,000 units are a dollar: api.tokenrouter.com/api/status.
    d = _dict(data, "data")
    if not d:
        return {"status": ERROR, "detail": "api.tokenrouter.com didn't say whether it works"}
    until = _number(d.get("expires_at"))  # seconds; 0: never
    out = _expires(until * 1000) if until and until > 0 else {}
    left = _number((_dict(d, "user_quota") if d.get("unlimited_quota") is True else d).get("total_available"))
    if left is not None:
        out.update(detail="$%s left" % _fmt(max(left, 0) / 500000), credit=max(left, 0) / 500000)
    return out


def _digitalocean(data, headers):
    return {"detail": "but the account is locked"} if _dict(data, "account").get("status") == "locked" else {}


def _resend_denied(status, data, secret):
    d = _dict(data)
    if d.get("name") == "restricted_api_key" and status == 401:  # it may only send
        return NO_PERMISSION
    if status == 400 and d.get("message") == "API key is invalid":
        return _refused("api.resend.com", status)


def _amount(value):
    """A number, or one written as text: 4.5, "95.50"."""
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,12}(?:\.[0-9]{1,12})?", value):
        value = float(value)
    return _number(value)


def _balance(field, text, per=1):
    """Reads what's left from data[field]; `per` of them make one of `text`."""
    def read(data, headers):
        left = _amount(_dict(data).get(field))
        if left is None:
            return {}
        left = max(left, 0) / per if per != 1 else max(left, 0)
        return {"detail": text % _fmt(left), "credit": left}
    return read


def _venice(data, headers):
    d = _dict(data, "data")
    out, b = _expires(d.get("keyExpiration")), _dict(d, "balances")
    dollars = [n for n in (_number(b.get("USD")), _number(b.get("BUNDLED_CREDITS"))) if n is not None]
    if dollars and (sum(dollars) > 0 or not _number(b.get("DIEM"))):  # DIEM: its own daily credit
        out.update(detail="$%s left" % _fmt(max(sum(dollars), 0)), credit=max(sum(dollars), 0))
    return out


def _vast_denied(status, data, secret):
    if _dict(data).get("msg") == "Invalid user key":  # with a 401, or for some shapes of key a 404
        return _refused("console.vast.ai", status)
    return _scoped(status, data, secret)


def _brevo_denied(status, data, secret):
    # A key that works is turned away too, from an address its owner didn't allow.
    if _dict(data).get("message") != "Key not found":
        return {"status": ERROR, "detail": "api.brevo.com turned it away, maybe for your IP address"}


def _vultr_denied(status, data, secret):
    if _dict(data).get("error") != "Invalid API token.":
        return {"status": ERROR, "detail": "api.vultr.com turned it away, maybe for your IP address"}


def _linode_denied(status, data, secret):
    errors = _dict(data).get("errors")
    reasons = [_dict(e).get("reason") for e in errors] if isinstance(errors, list) else []
    if any(isinstance(r, str) and "not authorized" in r for r in reasons):
        return NO_PERMISSION


def _account_name(name, *path):
    """Reads the account's name from there."""
    return lambda data, headers: _named(_dict(data, *path).get(name))


def _linear(data, headers):
    if not _dict(data, "data", "viewer"):
        return {"status": ERROR, "detail": "api.linear.app didn't say whether it works"}
    return {}


def _scoped(status, data, secret):
    """For a provider that says 401 to a bad key, 403 to one that may not look."""
    return NO_PERMISSION if status == 403 else None


def _unclear(host):
    return lambda status, data, secret: {
        "status": ERROR, "detail": "%s answered HTTP 403, which doesn't say if the key works" % host} if status == 403 else None


# provider (normalised) -> how to check it. `prefix`: the key must match it.
# `auth`: how the key is carried: "bearer", "token", "key", "bot", "basic", "form" (in the
# body) or the name of a header. `body`: what's asked, for one that needs a
# POST. `denied`: reads a 400/401/403/404 answer, for a provider whose status code
# alone doesn't say whether the key is bad.
PROVIDERS = {
    "openrouter": {"host": "openrouter.ai", "path": "/api/v1/key", "prefix": r"sk-or-", "read": _openrouter},
    "openai": {"host": "api.openai.com", "path": "/v1/models", "prefix": r"sk-", "denied": _openai_denied},
    "anthropic": {"host": "api.anthropic.com", "path": "/v1/models", "prefix": r"sk-ant-",
                  "auth": "x-api-key", "headers": {"anthropic-version": "2023-06-01"}},
    "huggingface": {"host": "huggingface.co", "path": "/api/whoami-v2", "prefix": r"hf_", "read": _huggingface},
    "groq": {"host": "api.groq.com", "path": "/openai/v1/models", "prefix": r"gsk_"},
    "gemini": {"host": "generativelanguage.googleapis.com", "path": "/v1beta/models?pageSize=1",
               "prefix": r"(?:AIza|AQ\.)", "auth": "x-goog-api-key", "denied": _gemini_denied},
    "mistral": {"host": "api.mistral.ai", "path": "/v1/models"},
    "github": {"host": "api.github.com", "path": "/user", "prefix": r"(?:ghp_|gho_|ghu_|github_pat_)",
               "read": _github, "headers": {"Accept": "application/vnd.github+json"}},
    "deepseek": {"host": "api.deepseek.com", "path": "/user/balance", "prefix": r"sk-", "read": _deepseek},
    "xai": {"host": "api.x.ai", "path": "/v1/api-key", "prefix": r"xai-", "read": _xai, "denied": _xai_denied},
    "firecrawl": {"host": "api.firecrawl.dev", "path": "/v2/team/credit-usage", "prefix": r"fc-",
                  "read": _firecrawl},
    "replicate": {"host": "api.replicate.com", "path": "/v1/account", "prefix": r"r8_", "read": _replicate},
    "cerebras": {"host": "api.cerebras.ai", "path": "/v1/models", "prefix": r"csk-"},
    "together": {"host": "api.together.xyz", "path": "/v1/models"},
    "cohere": {"host": "api.cohere.com", "path": "/v1/models?page_size=1"},
    "fireworks": {"host": "api.fireworks.ai", "path": "/inference/v1/models", "prefix": r"fw_"},
    "perplexity": {"host": "api.perplexity.ai", "path": "/v1/models", "prefix": r"pplx-"},
    "tavily": {"host": "api.tavily.com", "path": "/usage", "prefix": r"tvly-", "read": _tavily},
    "elevenlabs": {"host": "api.elevenlabs.io", "path": "/v1/user/subscription", "auth": "xi-api-key",
                   "read": _elevenlabs, "denied": _elevenlabs_denied},
    # Exa has no call about the key itself, and its other lists turn away keys
    # that work. A search for nothing isn't run: only a bad key is told so first.
    "exa": {"host": "api.exa.ai", "path": "/search", "auth": "x-api-key", "denied": _exa_denied,
            "headers": {"Content-Type": "application/json"}, "body": "{}"},
    "voyage": {"host": "api.voyageai.com", "path": "/v1/files?limit=1", "prefix": r"pa-"},
    # Not in NVIDIA's documentation, but NVIDIA's own, and what TruffleHog (a
    # scanner for leaked keys) asks: the documented calls answer a bad key too.
    "nvidia": {"host": "api.ngc.nvidia.com", "path": "/v3/keys/get-caller-info", "prefix": r"nvapi-", "auth": "form",
               "body": "credentials="},
    "wandb": {"host": "api.wandb.ai", "path": "/graphql", "auth": "basic", "read": _wandb,
              "headers": {"Content-Type": "application/json"}, "body": '{"query": "{ viewer { username } }"}'},
    "moonshot": {"host": "api.moonshot.ai", "path": "/v1/users/me/balance", "prefix": r"sk-", "read": _moonshot},
    "tokenrouter": {"host": "api.tokenrouter.com", "path": "/api/usage/token/", "prefix": r"sk-", "read": _tokenrouter},
    # Kilo's models are listed for anyone, but not for a bad key. This is its
    # shortest list; its call for the balance turns these keys away. (Its old
    # keys, which last 30 days, have no prefix, and a bad one gets the list.)
    "kilo": {"host": "ai-gateway.kilo.ai", "path": "/api/v1/embedding-models", "prefix": r"kilo_(?:pat|bot)_",
             "denied": _unclear("ai-gateway.kilo.ai")},
    "deepgram": {"host": "api.deepgram.com", "path": "/v1/projects", "auth": "token", "denied": _scoped},
    "assemblyai": {"host": "api.assemblyai.com", "path": "/v2/transcript?limit=1", "auth": "Authorization"},
    "pinecone": {"host": "api.pinecone.io", "path": "/indexes", "prefix": r"pcsk_", "auth": "Api-Key",
                 "headers": {"X-Pinecone-Api-Version": "2026-10"}, "denied": _scoped},
    "cloudflare": {"host": "api.cloudflare.com", "path": "/client/v4/user/tokens/verify", "read": _cloudflare,
                   "denied": _cloudflare_denied},
    "vercel": {"host": "api.vercel.com", "path": "/v5/user/tokens/current", "read": _vercel},
    "digitalocean": {"host": "api.digitalocean.com", "path": "/v2/account", "prefix": r"do[po]_v1_",
                     "read": _digitalocean, "denied": _scoped},
    "stripe": {"host": "api.stripe.com", "path": "/v1/balance", "prefix": r"[sr]k_(?:live|test)_", "denied": _scoped},
    "slack": {"host": "slack.com", "path": "/api/auth.test", "prefix": r"xox[abeoprs]", "read": _slack},
    "sendgrid": {"host": "api.sendgrid.com", "path": "/v3/scopes", "prefix": r"SG\.",
                 "denied": _unclear("api.sendgrid.com")},
    "resend": {"host": "api.resend.com", "path": "/domains", "prefix": r"re_", "denied": _resend_denied},
    "notion": {"host": "api.notion.com", "path": "/v1/users/me", "prefix": r"(?:ntn_|secret_)",
               "headers": {"Notion-Version": "2022-06-28"}, "denied": _scoped},
    # Featherless, Requesty and fal answer anyone here, but not a bad key.
    "novita": {"host": "api.novita.ai", "path": "/openapi/v1/billing/balance/detail",
               "read": _balance("availableBalance", "$%s left", per=10000)},
    "nebius": {"host": "api.tokenfactory.nebius.com", "path": "/v1/models", "denied": _scoped},
    "deepinfra": {"host": "api.deepinfra.com", "path": "/v1/me", "denied": _scoped},
    "stability": {"host": "api.stability.ai", "path": "/v1/user/balance", "prefix": r"sk-",
                  "read": _balance("credits", "%s credits left")},
    "fal": {"host": "api.fal.ai", "path": "/v1/meta", "auth": "key", "denied": _scoped},
    "runway": {"host": "api.dev.runwayml.com", "path": "/v1/organization", "prefix": r"key_",
               "headers": {"X-Runway-Version": "2024-11-06"}, "read": _balance("creditBalance", "%s credits left")},
    "minimax": {"host": "api.minimax.io", "path": "/v1/models", "prefix": r"(?:sk-|eyJ)"},
    "lambda": {"host": "cloud.lambda.ai", "path": "/api/v1/instances", "denied": _unclear("cloud.lambda.ai")},
    "vast": {"host": "console.vast.ai", "path": "/api/v0/users/current/", "denied": _vast_denied},
    "cartesia": {"host": "api.cartesia.ai", "path": "/voices?limit=1", "prefix": r"sk_",
                 "headers": {"Cartesia-Version": "2026-08-14"}},
    "baseten": {"host": "api.baseten.co", "path": "/v1/users/me", "denied": _scoped},
    "poe": {"host": "api.poe.com", "path": "/usage/current_balance", "prefix": r"(?!sk-(?!poe-))",
            "read": _balance("current_point_balance", "%s points left")},
    "venice": {"host": "api.venice.ai", "path": "/api/v1/api_keys/rate_limits", "read": _venice,
               "denied": _unclear("api.venice.ai")},  # 403: not from this address
    "featherless": {"host": "api.featherless.ai", "path": "/v1/models"},
    "requesty": {"host": "router.requesty.ai", "path": "/v1/models", "prefix": r"(?:rqsty-)?sk-"},
    "apify": {"host": "api.apify.com", "path": "/v2/users/me", "prefix": r"apify_api_",
              "read": _account_name("username", "data"), "denied": _scoped},
    "browserbase": {"host": "api.browserbase.com", "path": "/v1/projects", "auth": "X-BB-API-Key"},
    "e2b": {"host": "api.e2b.app", "path": "/v2/sandboxes?limit=1", "prefix": r"e2b_", "auth": "X-API-Key",
            "denied": _unclear("api.e2b.app")},
    "linkup": {"host": "api.linkup.so", "path": "/v1/credits/balance", "read": _balance("balance", "%s credits left")},
    "vercelaigateway": {"host": "ai-gateway.vercel.sh", "path": "/v1/credits", "prefix": r"vck_",
                        "read": _balance("balance", "$%s left"), "denied": _unclear("ai-gateway.vercel.sh")},
    "npm": {"host": "registry.npmjs.org", "path": "/-/whoami", "read": _account_name("username"),
            "denied": _unclear("registry.npmjs.org")},
    "linear": {"host": "api.linear.app", "path": "/graphql", "prefix": r"lin_api_", "auth": "Authorization",
               "headers": {"Content-Type": "application/json"}, "body": '{"query": "{ viewer { id } }"}',
               "read": _linear},
    "figma": {"host": "api.figma.com", "path": "/v1/me", "auth": "X-Figma-Token", "denied": _unclear("api.figma.com")},
    "airtable": {"host": "api.airtable.com", "path": "/v0/meta/whoami", "prefix": r"pat[A-Za-z0-9]{14}\."},
    "discord": {"host": "discord.com", "path": "/api/v10/users/@me", "auth": "bot", "read": _account_name("username")},
    "supabase": {"host": "api.supabase.com", "path": "/v1/organizations", "prefix": r"sbp_", "denied": _scoped},
    "netlify": {"host": "api.netlify.com", "path": "/api/v1/user", "denied": _unclear("api.netlify.com")},
    "render": {"host": "api.render.com", "path": "/v1/owners?limit=1", "denied": _unclear("api.render.com")},
    "heroku": {"host": "api.heroku.com", "path": "/account", "denied": _scoped,
               "headers": {"Accept": "application/vnd.heroku+json; version=3"}},
    "hetzner": {"host": "api.hetzner.cloud", "path": "/v1/locations"},
    "linode": {"host": "api.linode.com", "path": "/v4/profile", "read": _account_name("username"),
               "denied": _linode_denied},
    "vultr": {"host": "api.vultr.com", "path": "/v2/account", "denied": _vultr_denied},
    "neon": {"host": "console.neon.tech", "path": "/api/v2/auth"},
    "sentry": {"host": "sentry.io", "path": "/api/0/organizations/", "prefix": r"(?:sntryu_|[0-9a-f]{64}$)",
               "denied": _scoped},
    "brevo": {"host": "api.brevo.com", "path": "/v3/account", "prefix": r"xkeysib-", "auth": "api-key",
              "denied": _brevo_denied},
    "asana": {"host": "app.asana.com", "path": "/api/1.0/users/me"},
    "clickup": {"host": "api.clickup.com", "path": "/api/v2/user", "prefix": r"pk_", "auth": "Authorization",
                "read": _account_name("username", "user")},
    "todoist": {"host": "api.todoist.com", "path": "/api/v1/user"},
    "doppler": {"host": "api.doppler.com", "path": "/v3/me", "prefix": r"dp\.(?:ct|pt|st|sa|scim|audit)\."},
    "buildkite": {"host": "api.buildkite.com", "path": "/v2/access-token",
                  "read": lambda data, headers: _expires(_dict(data).get("expires_at"))},
    # A project's tokens (CCIPRJ_) only open the older API.
    "circleci": {"host": "circleci.com", "path": "/api/v2/me", "prefix": r"(?:CCIPAT_|[0-9a-f]{40}$)",
                 "auth": "Circle-Token", "read": _account_name("login")},
    "terraform": {"host": "app.terraform.io", "path": "/api/v2/account/details", "prefix": r"[A-Za-z0-9]{14}\.atlasv1\.",
                  "read": _account_name("username", "data", "attributes")},
    "postman": {"host": "api.getpostman.com", "path": "/me", "prefix": r"PMAK-", "auth": "X-Api-Key"},
    "tailscale": {"host": "api.tailscale.com", "path": "/api/v2/tailnet/-/devices", "prefix": r"tskey-api-",
                  "denied": _scoped},
}
ALIASES = {"hf": "huggingface", "google": "gemini", "googleai": "gemini", "mistralai": "mistral", "togetherai":
           "together", "fireworksai": "fireworks", "voyageai": "voyage", "weightsandbiases": "wandb", "kimi":
           "moonshot", "kilocode": "kilo", "aigateway": "vercelaigateway", "falai": "fal", "stabilityai": "stability",
           "runwayml": "runway", "vastai": "vast", "novitaai": "novita", "lambdalabs": "lambda", "veniceai": "venice",
           "hcpterraform": "terraform", "hetznercloud": "hetzner", "nebiusai": "nebius"}


def canonical(provider):
    """'Google AI' -> 'gemini': one name for each provider."""
    key = provider_id(provider)
    return ALIASES.get(key, key)


def spec_for(provider):
    return PROVIDERS.get(canonical(provider))


def refusal(provider, secret):
    """Why this key must not go to this provider's endpoint, or None."""
    spec = spec_for(provider)
    if spec is None:
        return None
    prefix = spec.get("prefix")
    if prefix and not re.match(prefix, secret):
        return "it doesn't start like a key from %s, so it wasn't sent" % provider
    if not prefix and detect.VENDOR.match(secret):
        return "it looks like a key from somewhere else than %s, so it wasn't sent" % provider
    detected = detect.provider_for(secret)
    if detected and spec_for(detected) is not spec:
        return "it looks like a key from %s, not %s, so it wasn't sent (fix: keys edit NAME --provider %s)" % (
            detected, provider, detected)
    return None


def _connection(host):
    import http.client
    import ssl
    # Python would write the session's keys to the first, trust the others.
    for var in ("SSLKEYLOGFILE", "SSL_CERT_FILE", "SSL_CERT_DIR"):
        os.environ.pop(var, None)
    context = ssl.create_default_context()  # certificate and hostname checks
    return http.client.HTTPSConnection(host, timeout=TIMEOUT, context=context)


def check(provider, secret, connect=None):
    """{'status': ok|invalid|error|unsupported|refused, 'detail': str, ...}"""
    spec = spec_for(provider)
    if spec is None:
        return {"status": UNSUPPORTED, "detail": "no key check for %s" % (provider or "this provider")}
    why = refusal(provider, secret)
    if not why and not (secret.isascii() and secret.isprintable()):
        why = "it holds a character no key has, so it wasn't sent"
    if why:
        return {"status": REFUSED, "detail": why}

    auth, body = spec.get("auth", "bearer"), spec.get("body")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    headers.update(spec.get("headers", {}))
    if auth in ("bearer", "token", "key", "bot"):
        headers["Authorization"] = auth.capitalize() + " " + secret
    elif auth == "basic":
        import base64
        headers["Authorization"] = "Basic " + base64.b64encode(b"api:" + secret.encode()).decode()
    elif auth == "form":
        from urllib.parse import quote
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        body += quote(secret, safe="")
    else:
        headers[auth] = secret

    import http.client  # only here: listing keys needs none of it
    import ssl
    conn = (connect or _connection)(spec["host"])
    try:
        if body is None:
            conn.request("GET", spec["path"], headers=headers)
        else:
            conn.request("POST", spec["path"], body=body, headers=headers)
        response = conn.getresponse()
        body = response.read(MAX_BODY + 1)  # the answer's, from here on
        status = response.status
        resp_headers = {k.lower(): v for k, v in response.getheaders()}
    except ssl.SSLError:
        return {"status": ERROR, "detail": "the TLS certificate of %s didn't check out" % spec["host"]}
    except TimeoutError:
        return {"status": ERROR, "detail": "%s didn't answer in %ds" % (spec["host"], TIMEOUT)}
    except (OSError, http.client.HTTPException):
        return {"status": ERROR, "detail": "couldn't reach %s" % spec["host"]}
    finally:
        conn.close()

    denied = spec.get("denied")
    if denied and status in (400, 401, 403, 404) and len(body) <= MAX_BODY:
        try:
            answer = denied(status, json.loads(body.decode("utf-8")), secret)
        except (UnicodeDecodeError, ValueError, RecursionError):
            answer = None
        if answer:
            return dict(answer)
    if status in (401, 403):
        return {"status": INVALID, "detail": "%s refused it (HTTP %d)" % (spec["host"], status)}
    if status == 402:
        return {"status": OK, "detail": "works, but the account has no credit left", "credit": 0}
    if status == 429:
        return {"status": ERROR, "detail": "rate limited; try again later"}
    if 300 <= status < 400:
        return {"status": ERROR, "detail": "%s answered with a redirect, not followed" % spec["host"]}
    if status != 200:
        return {"status": ERROR, "detail": "%s answered HTTP %d" % (spec["host"], status)}

    result = {"status": OK, "detail": "works"}
    reader = spec.get("read")
    if reader:
        try:
            data = json.loads(body.decode("utf-8")) if len(body) <= MAX_BODY else None
        except (UnicodeDecodeError, ValueError, RecursionError):
            data = None
        extra = reader(data, resp_headers)
        if extra.get("detail") and extra.get("status", OK) == OK:
            extra["detail"] = "works, " + extra["detail"]
        result.update(extra)
    return result


# ---- the last results, for `keys list` and the panel ------------------------
#
# ~/.local/state/keys/checks.json: name -> {status, detail, checked}. Names,
# statuses and numbers only, never a secret.

def state_path():
    return os.path.join(files.state_home(), "keys", "checks.json")


def load_results(path=None):
    return files.load(path or state_path())


def record(name, result, path=None, today=None):
    results = load_results(path)
    results[name] = {"status": result["status"], "detail": result.get("detail", "")[:120],
                     "checked": (today or dt.date.today()).isoformat()}
    files.save(path or state_path(), results)


def forget(name, path=None, rename=None):
    results = load_results(path)
    if name in results:
        moved = results.pop(name)
        if rename:
            results[rename] = moved
        files.save(path or state_path(), results)


def can_check(provider):
    return spec_for(provider) is not None


def describe():
    """For `keys check --list`: which providers can be checked, and where."""
    return sorted((name, spec["host"]) for name, spec in PROVIDERS.items())
