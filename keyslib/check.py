"""keys check: ask each key's own provider whether the key still works.

This is the only place keys talks to the network, and only when asked. The
rules that keep a key from going anywhere it shouldn't:

- Every endpoint is a constant in PROVIDERS below: a fixed https host and
  path per provider. Nothing a user, a .keys file, an environment variable or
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
  account name are read from them: no response text is ever printed, so an
  error page that echoes the key can't put it on screen.
"""

import datetime as dt
import http.client
import json
import os
import re
import socket
import ssl
import tempfile

from . import detect
from .model import KeysError

TIMEOUT = 10
MAX_BODY = 64 * 1024
USER_AGENT = "keys-check"

OK, INVALID, ERROR, UNSUPPORTED, REFUSED = "ok", "invalid", "error", "unsupported", "refused"


def _norm(provider):
    return re.sub(r"[^a-z0-9]", "", (provider or "").lower())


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

def _openrouter(data, headers):
    d = data.get("data") if isinstance(data, dict) else None
    if not isinstance(d, dict):
        return {}
    remaining, usage = _number(d.get("limit_remaining")), _number(d.get("usage"))
    if remaining is not None:
        return {"detail": "$%s left" % _fmt(remaining), "credit": remaining}
    if usage is not None:
        return {"detail": "$%s used, no limit" % _fmt(usage)}
    return {}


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
    when = headers.get("github-authentication-token-expiration", "")
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", when)
    if m:
        out["expires"] = m.group(1)
    return out


def _huggingface(data, headers):
    name = _account(data.get("name")) if isinstance(data, dict) else None
    return {"detail": "as %s" % name} if name else {}


def _replicate(data, headers):
    name = _account(data.get("username")) if isinstance(data, dict) else None
    return {"detail": "as %s" % name} if name else {}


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


def _elevenlabs_denied(status, data):
    # ElevenLabs keys are restricted by default: a real key without the User
    # permission is turned away from the plan with missing_permissions, which
    # only a key ElevenLabs recognised can get. A bad key gets invalid_api_key,
    # with a 401 or, for some shapes of key, a 400.
    d = data.get("detail") if isinstance(data, dict) else None
    reason = d.get("status") if isinstance(d, dict) else None
    if reason == "missing_permissions" and status in (401, 403):
        return {"status": OK, "detail": "works (it has no permission to read the plan)"}
    if reason == "invalid_api_key":
        return {"status": INVALID, "detail": "api.elevenlabs.io refused it (HTTP %d)" % status}
    return None


# provider (normalised) -> how to check it. `prefix`: the key must match it.
# `auth`: "bearer" or the name of the header that carries the key. `denied`:
# reads a 400/401/403 answer, for a provider whose status code alone doesn't
# say whether the key is bad.
PROVIDERS = {
    "openrouter": {"host": "openrouter.ai", "path": "/api/v1/key", "prefix": r"sk-or-", "read": _openrouter},
    "openai": {"host": "api.openai.com", "path": "/v1/models", "prefix": r"sk-"},
    "anthropic": {"host": "api.anthropic.com", "path": "/v1/models", "prefix": r"sk-ant-",
                  "auth": "x-api-key", "headers": {"anthropic-version": "2023-06-01"}},
    "huggingface": {"host": "huggingface.co", "path": "/api/whoami-v2", "prefix": r"hf_", "read": _huggingface},
    "groq": {"host": "api.groq.com", "path": "/openai/v1/models", "prefix": r"gsk_"},
    "gemini": {"host": "generativelanguage.googleapis.com", "path": "/v1beta/models?pageSize=1",
               "prefix": r"AIza", "auth": "x-goog-api-key"},
    "mistral": {"host": "api.mistral.ai", "path": "/v1/models"},
    "github": {"host": "api.github.com", "path": "/user", "prefix": r"(?:ghp_|gho_|ghu_|github_pat_)",
               "read": _github, "headers": {"Accept": "application/vnd.github+json"}},
    "deepseek": {"host": "api.deepseek.com", "path": "/user/balance", "prefix": r"sk-", "read": _deepseek},
    "xai": {"host": "api.x.ai", "path": "/v1/api-key", "prefix": r"xai-", "read": _xai},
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
}
ALIASES = {"hf": "huggingface", "google": "gemini", "googleai": "gemini", "mistralai": "mistral",
           "togetherai": "together", "fireworksai": "fireworks"}


# For providers whose keys have no prefix: what others' are known by.
FOREIGN = detect.VENDOR


def spec_for(provider):
    key = _norm(provider)
    return PROVIDERS.get(ALIASES.get(key, key))


def refusal(provider, secret):
    """Why this key must not go to this provider's endpoint, or None."""
    spec = spec_for(provider)
    if spec is None:
        return None
    prefix = spec.get("prefix")
    if prefix and not re.match(prefix, secret):
        return "it doesn't start like a key from %s, so it wasn't sent" % provider
    if not prefix and FOREIGN.match(secret):
        return "it looks like a key from somewhere else than %s, so it wasn't sent" % provider
    detected = detect.provider_for(secret)
    if detected and spec_for(detected) is not spec:
        return "it looks like a key from %s, not %s, so it wasn't sent (fix: keys edit NAME --provider %s)" % (
            detected, provider, detected)
    return None


def _connection(host):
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

    auth = spec.get("auth", "bearer")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    headers.update(spec.get("headers", {}))
    if auth == "bearer":
        headers["Authorization"] = "Bearer " + secret
    else:
        headers[auth] = secret

    conn = (connect or _connection)(spec["host"])
    try:
        conn.request("GET", spec["path"], headers=headers)
        response = conn.getresponse()
        body = response.read(MAX_BODY + 1)
        status = response.status
        resp_headers = {k.lower(): v for k, v in response.getheaders()}
    except ssl.SSLError:
        return {"status": ERROR, "detail": "the TLS certificate of %s didn't check out" % spec["host"]}
    except (socket.timeout, TimeoutError):
        return {"status": ERROR, "detail": "%s didn't answer in %ds" % (spec["host"], TIMEOUT)}
    except (OSError, http.client.HTTPException):
        return {"status": ERROR, "detail": "couldn't reach %s" % spec["host"]}
    finally:
        conn.close()

    denied = spec.get("denied")
    if denied and status in (400, 401, 403) and len(body) <= MAX_BODY:
        try:
            answer = denied(status, json.loads(body.decode("utf-8")))
        except (UnicodeDecodeError, ValueError):
            answer = None
        if answer:
            return answer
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
    if reader and len(body) <= MAX_BODY:
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            data = None
        extra = reader(data, resp_headers) if data is not None else {}
        if extra.get("detail") and extra.get("status", OK) == OK:
            extra["detail"] = "works, " + extra["detail"]
        result.update(extra)
    return result


# ---- the last results, for `keys list` and the panel ------------------------
#
# ~/.local/state/keys/checks.json: name -> {status, detail, checked}. Names,
# statuses and numbers only, never a secret.

def state_path():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "keys", "checks.json")


def load_results(path=None):
    path = path or state_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def save_results(results, path=None):
    path = path or state_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".checks-")  # 0600
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def record(name, result, path=None, today=None):
    results = load_results(path)
    results[name] = {"status": result["status"], "detail": result.get("detail", "")[:120],
                     "checked": (today or dt.date.today()).isoformat()}
    save_results(results, path)


def forget(name, path=None, rename=None):
    results = load_results(path)
    if name in results:
        moved = results.pop(name)
        if rename:
            results[rename] = moved
        save_results(results, path)


def can_check(provider):
    return spec_for(provider) is not None


def describe():
    """For `keys check --list`: which providers can be checked, and where."""
    return sorted((name, spec["host"]) for name, spec in PROVIDERS.items())


__all__ = ["check", "refusal", "record", "load_results", "forget", "can_check", "describe", "KeysError"]
