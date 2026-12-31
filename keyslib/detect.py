"""Recognise a provider from the shape of its key, and suggest a name.

Only distinctive prefixes count. A bare `sk-` is used by OpenAI's legacy keys,
DeepSeek and others, so it identifies nothing; better to ask than to guess.
"""

import re

# Most specific first.
PREFIXES = (
    (r"sk-or-", "OpenRouter"),
    (r"sk-ant-", "Anthropic"),
    (r"sk-(?:proj|svcacct|admin)-", "OpenAI"),
    (r"hf_", "HuggingFace"),
    (r"gsk_", "Groq"),
    (r"xai-", "xAI"),
    (r"(?:AIza[0-9A-Za-z_-]{30}|AQ\.[0-9A-Za-z_-]{30})", "Gemini"),
    (r"r8_", "Replicate"),
    (r"pplx-", "Perplexity"),
    (r"tvly-", "Tavily"),
    (r"(?:ghp_|gho_|github_pat_)", "GitHub"),
    (r"fw_", "Fireworks"),
    (r"nvapi-", "NVIDIA"),
    (r"csk-", "Cerebras"),
    (r"pa-", "Voyage"),
    (r"fc-", "Firecrawl"),
    (r"pcsk_", "Pinecone"),
    (r"cf(?:ut|at)_", "Cloudflare"),
    (r"do[po]_v1_", "DigitalOcean"),
    (r"[sr]k_(?:live|test)_", "Stripe"),
    (r"xox[abeoprs]-", "Slack"),
    (r"SG\.", "SendGrid"),
    (r"ntn_", "Notion"),
    (r"kilo_(?:pat|bot)_", "Kilo"),
)
# Shapes that are someone's key, though not one keys names a provider for.
VENDOR = re.compile(r"(?:[rsp]k_(?:live|test)_|sk-|gh[oprsu]_|github_pat_|xox[abeoprs]-|glpat-|AKIA|SG\.)")
_WORDS = re.compile(r"(?:[a-z]{1,16}|[a-z]{3,16}\d{1,2}|v?\d{1,8})(?:[-_.](?:[a-z]{1,16}|[a-z]{3,16}\d{1,2}|v?\d{1,8}))+")
_COMPILED = tuple((re.compile(p), name) for p, name in PREFIXES)


def provider_for(secret):
    """The provider a key's prefix identifies, or None."""
    for pattern, provider in _COMPILED:
        if pattern.match(secret or ""):
            return provider
    return None


def looks_like_secret(value):
    """Probably a pasted key, not a key name: a known key prefix, a long
    random-looking value, or a mixed-case run of letters and digits."""
    if _WORDS.fullmatch(value) and not VENDOR.match(value):
        return False  # anthropic-client-acme-2024
    digits = sum(c.isdigit() for c in value)
    if len(value) >= 16 and (provider_for(value) or VENDOR.match(value)) and (digits or value != value.lower() or len(value) >= 24):
        return True  # but xai-2 and hf_main are names
    letters = sum(c.isalpha() for c in value)
    if len(value) >= 24 and digits >= 4 and letters >= 8:
        return True
    mixed = any(c.islower() for c in value) and any(c.isupper() for c in value)
    return len(value) >= 16 and digits >= 2 and mixed and not any(c in "-._" for c in value)


def looks_like_key(text):
    """Could this clipboard content be an API key? One token, sane length."""
    return bool(text) and 16 <= len(text) <= 512 and not any(c.isspace() for c in text) \
        and all(33 <= ord(c) < 127 for c in text)


def suggest_name(provider, taken):
    """'OpenRouter' -> 'openrouter', then 'openrouter-2' if that's taken."""
    base = re.sub(r"[^a-z0-9]+", "-", (provider or "").lower()).strip("-")[:56] or "key"
    if looks_like_secret(base):
        base = "key"  # it would be refused as a name
    if not base[0].isalnum():
        base = "key-" + base
    taken = {t.casefold() for t in taken if t}  # `OpenRouter` takes `openrouter` too
    if base not in taken:
        return base
    n = 2
    while "%s-%d" % (base, n) in taken:
        n += 1
    return "%s-%d" % (base, n)
