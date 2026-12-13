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
    (r"AIza[0-9A-Za-z_-]{30}", "Gemini"),
    (r"r8_", "Replicate"),
    (r"pplx-", "Perplexity"),
    (r"tvly-", "Tavily"),
    (r"(?:ghp_|gho_|github_pat_)", "GitHub"),
    (r"fw_", "Fireworks"),
    (r"nvapi-", "NVIDIA"),
    (r"csk-", "Cerebras"),
    (r"pa-", "Voyage"),
    (r"fc-", "Firecrawl"),
)
_COMPILED = tuple((re.compile(p), name) for p, name in PREFIXES)


def provider_for(secret):
    """The provider a key's prefix identifies, or None."""
    for pattern, provider in _COMPILED:
        if pattern.match(secret or ""):
            return provider
    return None


def looks_like_key(text):
    """Could this clipboard content be an API key? One token, sane length."""
    return bool(text) and 16 <= len(text) <= 512 and not any(c.isspace() for c in text) \
        and all(33 <= ord(c) < 127 for c in text)


def suggest_name(provider, taken):
    """'OpenRouter' -> 'openrouter', then 'openrouter-2' if that's taken."""
    base = re.sub(r"[^a-z0-9]+", "-", (provider or "").lower()).strip("-")[:56] or "key"
    if not base[0].isalnum():
        base = "key-" + base
    taken = {t.casefold() for t in taken if t}  # `OpenRouter` takes `openrouter` too
    if base not in taken:
        return base
    n = 2
    while "%s-%d" % (base, n) in taken:
        n += 1
    return "%s-%d" % (base, n)
