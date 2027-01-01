"""Pure logic: validation, masking, expiry, env var names, project tags.

Nothing here touches the keyring, the clipboard or the filesystem, so all of
it is unit-tested directly.
"""

import datetime as dt
import re

from . import detect

VERSION = "3.14.0"

# The attributes stored on each keyring item. Order matters only for display.
# `var` is stored only when it was set explicitly; otherwise it is derived from
# the provider, so changing the provider changes the suggestion too.
ATTRS = ("name", "provider", "project", "var", "created", "expires", "hint", "ask")

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._/-]{0,63}$")
VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
SOON_DAYS = 14


class KeysError(Exception):
    """A user-facing error: printed as `keys: <message>`, exit status 1."""


class KeyringError(KeysError):
    """The keyring can't be used: what's wrong, and what to do about it."""

    def __init__(self, problem, fix=""):
        super().__init__("%s. %s" % (problem, fix) if fix else problem)
        self.problem, self.fix = problem, fix


class KeyringLocked(KeyringError):
    def __init__(self):
        # Short: the panel shows 160 characters of it.
        super().__init__("the keyring is locked", "Run `keys unlock` and type the keyring's password, "
                         "then try again")


# The variable each provider's own SDK and docs read. Keys are provider names
# with everything but letters and digits removed, lowercased.
PROVIDER_VARS = {
    "aigateway": "AI_GATEWAY_API_KEY",
    "airtable": "AIRTABLE_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "apify": "APIFY_TOKEN",
    "asana": "ASANA_ACCESS_TOKEN",
    "assemblyai": "ASSEMBLYAI_API_KEY",
    "baseten": "BASETEN_API_KEY",
    "brevo": "BREVO_API_KEY",
    "browserbase": "BROWSERBASE_API_KEY",
    "buildkite": "BUILDKITE_API_TOKEN",
    "cartesia": "CARTESIA_API_KEY",
    "cerebras": "CEREBRAS_API_KEY",
    "circleci": "CIRCLE_TOKEN",
    "clickup": "CLICKUP_API_KEY",
    "cloudflare": "CLOUDFLARE_API_TOKEN",
    "cohere": "CO_API_KEY",
    "deepgram": "DEEPGRAM_API_KEY",
    "deepinfra": "DEEPINFRA_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "digitalocean": "DIGITALOCEAN_TOKEN",
    "discord": "DISCORD_TOKEN",
    "doppler": "DOPPLER_TOKEN",
    "e2b": "E2B_API_KEY",
    "elevenlabs": "ELEVENLABS_API_KEY",
    "exa": "EXA_API_KEY",
    "fal": "FAL_KEY",
    "falai": "FAL_KEY",
    "featherless": "FEATHERLESS_API_KEY",
    "figma": "FIGMA_API_KEY",
    "firecrawl": "FIRECRAWL_API_KEY",
    "fireworks": "FIREWORKS_API_KEY",
    "fireworksai": "FIREWORKS_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "github": "GITHUB_TOKEN",
    "google": "GEMINI_API_KEY",
    "googleai": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "hcpterraform": "TF_TOKEN_app_terraform_io",
    "heroku": "HEROKU_API_KEY",
    "hetzner": "HCLOUD_TOKEN",
    "hetznercloud": "HCLOUD_TOKEN",
    "hf": "HF_TOKEN",
    "huggingface": "HF_TOKEN",
    "kilo": "KILO_API_KEY",
    "kilocode": "KILO_API_KEY",
    "lambda": "LAMBDA_API_KEY",
    "lambdalabs": "LAMBDA_API_KEY",
    "linear": "LINEAR_API_KEY",
    "linkup": "LINKUP_API_KEY",
    "linode": "LINODE_TOKEN",
    "minimax": "MINIMAX_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "mistralai": "MISTRAL_API_KEY",
    "moonshot": "MOONSHOT_API_KEY",
    "nebius": "NEBIUS_API_KEY",
    "nebiusai": "NEBIUS_API_KEY",
    "neon": "NEON_API_KEY",
    "netlify": "NETLIFY_AUTH_TOKEN",
    "notion": "NOTION_TOKEN",
    "novita": "NOVITA_API_KEY",
    "novitaai": "NOVITA_API_KEY",
    "npm": "NPM_TOKEN",
    "nvidia": "NVIDIA_API_KEY",
    "openai": "OPENAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "perplexity": "PERPLEXITY_API_KEY",
    "pinecone": "PINECONE_API_KEY",
    "poe": "POE_API_KEY",
    "postman": "POSTMAN_API_KEY",
    "render": "RENDER_API_KEY",
    "replicate": "REPLICATE_API_TOKEN",
    "requesty": "REQUESTY_API_KEY",
    "resend": "RESEND_API_KEY",
    "runway": "RUNWAYML_API_SECRET",
    "runwayml": "RUNWAYML_API_SECRET",
    "sendgrid": "SENDGRID_API_KEY",
    "sentry": "SENTRY_AUTH_TOKEN",
    "slack": "SLACK_BOT_TOKEN",
    "stability": "STABILITY_API_KEY",
    "stabilityai": "STABILITY_API_KEY",
    "stripe": "STRIPE_SECRET_KEY",
    "supabase": "SUPABASE_ACCESS_TOKEN",
    "tailscale": "TAILSCALE_API_KEY",
    "tavily": "TAVILY_API_KEY",
    "terraform": "TF_TOKEN_app_terraform_io",
    "todoist": "TODOIST_API_TOKEN",
    "together": "TOGETHER_API_KEY",
    "togetherai": "TOGETHER_API_KEY",
    "tokenrouter": "TOKENROUTER_API_KEY",
    "vast": "VAST_API_KEY",
    "vastai": "VAST_API_KEY",
    "venice": "VENICE_API_KEY",
    "veniceai": "VENICE_API_KEY",
    "vercel": "VERCEL_TOKEN",
    "vercelaigateway": "AI_GATEWAY_API_KEY",
    "voyage": "VOYAGE_API_KEY",
    "voyageai": "VOYAGE_API_KEY",
    "vultr": "VULTR_API_KEY",
    "wandb": "WANDB_API_KEY",
    "weightsandbiases": "WANDB_API_KEY",
    "xai": "XAI_API_KEY",
}


# Display spellings offered by shell completion for --provider.
PROVIDER_NAMES = (
    "Airtable", "Anthropic", "Apify", "Asana", "AssemblyAI", "Baseten", "Brevo", "Browserbase", "Buildkite",
    "Cartesia", "Cerebras", "CircleCI", "ClickUp", "Cloudflare", "Cohere", "Deepgram", "DeepInfra",
    "DeepSeek", "DigitalOcean", "Discord", "Doppler", "E2B", "ElevenLabs", "Exa", "fal", "Featherless",
    "Figma", "Firecrawl", "Fireworks", "Gemini", "GitHub", "Groq", "Heroku", "Hetzner", "HuggingFace", "Kilo",
    "Lambda", "Linear", "Linkup", "Linode", "MiniMax", "Mistral", "Moonshot", "Nebius", "Neon", "Netlify",
    "Notion", "Novita", "npm", "NVIDIA", "OpenAI", "OpenRouter", "Perplexity", "Pinecone", "Poe", "Postman",
    "Render", "Replicate", "Requesty", "Resend", "Runway", "SendGrid", "Sentry", "Slack", "Stability",
    "Stripe", "Supabase", "Tailscale", "Tavily", "Terraform", "Todoist", "Together", "TokenRouter", "Vast",
    "Venice", "Vercel", "Vercel-AI-Gateway", "Voyage", "Vultr", "WandB", "xAI",
)


def provider_id(provider):
    """'Hugging Face', 'huggingface' -> 'huggingface': how providers are looked up."""
    return re.sub(r"[^a-z0-9]", "", (provider or "").lower())


_CANONICAL = {provider_id(n): n for n in PROVIDER_NAMES}


def display_provider(provider):
    """'FireCrawl' or 'openrouter' -> the provider's own spelling, when known."""
    return _CANONICAL.get(provider_id(provider), provider or "")


# OPENROUTER_API_KEY -> OpenRouter: the providers keys knows, by their variable.
_BY_VAR = {var: _CANONICAL[alias] for alias, var in PROVIDER_VARS.items() if alias in _CANONICAL}


def provider_for_known(var):
    """The provider whose own variable this is, or ''."""
    return _BY_VAR.get(var, "")


def mask(secret):
    """A recognisable but useless hint: the vendor prefix and the last 4 chars.

    `sk-proj-abc…` -> `sk-…a3f2`, `hf_xyz…` -> `hf_…9k2c`. Short secrets show
    nothing at all, since 4 characters of an 8-character secret is half of it.
    """
    secret = secret.strip()
    if len(secret) < 16:
        return "••••"
    # Only a vendor's prefix: in `abcd-efgh-ijkl-mnop`, that part is the key's.
    prefix = re.match(r"^[A-Za-z]{1,4}[-_]", secret)
    known = detect.provider_for(secret) or re.match(r"^(?:[srp]k[-_]|gh[ousr]_)", secret)
    return (prefix.group(0) if prefix and known else "") + "…" + secret[-4:]


def may_be(hint, secret):
    """Whether `hint` could be this secret's: older versions of keys showed
    the prefix of more keys, so only the end counts."""
    return (hint or "")[-4:] == mask(secret)[-4:]


def quoted(text):
    """What was typed, to say it back, unless it's a key in the wrong place:
    output ends up in terminals, logs and agents."""
    if detect.looks_like_secret(text or ""):
        return "(not shown: it looks like a key. If your shell's history has it now, make a new one)"
    return repr(text)


def no_key(name):
    return KeysError("no key named %s" % quoted(name))


def case_twin(name, taken):
    """The taken name that differs from `name` only in case, or None.

    Names are matched exactly by the keyring, so `openai` and `OpenAI` could
    be two keys that look like one; keys refuses to create the second."""
    folded = (name or "").casefold()
    for other in taken:
        if other and other != name and other.casefold() == folded:
            return other
    return None


def validate_name(name):
    if not NAME_RE.match(name or ""):
        raise KeysError("invalid name %s: use letters, digits, '.', '_' or '-' (max 64)" % quoted(name))
    return name


def validate_new_name(name):
    if detect.looks_like_secret(validate_name(name)):
        raise KeysError("that name looks like a key, and names are never hidden. Nothing was saved. If your shell's "
                        "history has it now, make a new one; then: keys add, and paste it when asked")
    return name


def validate_provider(value):
    if not value or not PROVIDER_RE.match(value):
        raise KeysError("invalid provider %s" % quoted(value))
    if detect.looks_like_secret(value):
        raise KeysError("that provider looks like a key, and providers are never hidden; nothing was saved")
    return value


# Variables a key must never go into: the loader, shells and interpreters read
# them as code, paths or options, and many print a value they can't use, which
# would put the whole key on screen (ld.so: "object 'sk-...' cannot be preloaded").
RESERVED_VARS = {
    "PATH", "HOME", "SHELL", "USER", "LOGNAME", "PWD", "OLDPWD", "IFS", "ENV", "CDPATH", "TMPDIR",
    "PROMPT_COMMAND", "PS1", "PS2", "PS3", "PS4", "ZDOTDIR", "TERM", "DISPLAY", "EDITOR", "VISUAL",
    "PAGER", "BROWSER", "MANPAGER", "LESSOPEN", "LESSCLOSE", "LANG", "LANGUAGE", "CLASSPATH",
    "GCONV_PATH", "LOCPATH", "HOSTALIASES", "RESOLV_HOST_CONF", "GLIBC_TUNABLES", "SUDO_ASKPASS",
    "SSH_ASKPASS", "SSH_AUTH_SOCK", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "RUBYOPT",
    "RUBYLIB", "PERL5OPT", "PERL5LIB", "PERLLIB", "CC", "CXX", "CPP", "LD", "AR", "AS", "MAKE",
    "HISTFILE", "SSLKEYLOGFILE", "KUBECONFIG",
}
RESERVED_PREFIXES = ("LD_", "DYLD_", "BASH_", "PYTHON", "NODE_", "NPM_CONFIG_", "GIT_", "LC_",
                     "XDG_", "JAVA_", "_JAVA_", "JDK_", "MALLOC_", "PIP_")
# Where a program connects, or what it opens: it would send the key there, or
# print it in an error.
RESERVED_SUFFIXES = ("_PATH", "_OPTIONS", "_OPTS", "FLAGS", "_COMMAND", "_PROXY", "_BASE_URL", "_API_URL", "_API_BASE",
                     "_HOST", "_ENDPOINT", "_BUNDLE", "_FILE", "_DIR", "_WRAPPER")


def reserved_var(value):
    """True for a variable a key must never be put in (see RESERVED_VARS)."""
    upper = value.upper()
    return (upper in RESERVED_VARS or upper.startswith(RESERVED_PREFIXES)
            or upper.endswith(RESERVED_SUFFIXES))


def validate_var(value):
    if not VAR_RE.match(value or ""):
        raise KeysError("invalid variable name %s: use letters, digits and '_', not starting with a digit" % quoted(value))
    if value != value.upper() and detect.looks_like_secret(value):
        raise KeysError("that variable name looks like a key, and it wouldn't be hidden; nothing was saved")
    if reserved_var(value):
        raise KeysError("%s is read by the system or an interpreter, so a key can't go in it; "
                        "use a name like MYSERVICE_API_KEY" % value)
    return value


def _months_on(day, months):
    """`day`, that many months later; the 31st becomes the month's last day."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    for last in (day.day, 30, 29, 28):
        try:
            return dt.date(year, month + 1, last)
        except ValueError:
            if last <= 28 or not 1 <= year <= 9999:
                raise


def validate_expiry(value, today=None):
    """'2027-06-30', or how long from today ('90d', '6w', '6m', '1y', a number of
    days) -> the date; 'never' -> ''. Model.js's expiry() has the same rules."""
    text = (value or "").strip().lower()
    if text in ("", "never"):
        return ""
    today = today or dt.date.today()
    try:
        span = re.fullmatch(r"([0-9]{1,4}) ?([dwmy]?)", text)
        if span:
            n, unit = int(span[1]), span[2]
            if unit in ("m", "y"):
                return _months_on(today, n * (12 if unit == "y" else 1)).isoformat()
            return (today + dt.timedelta(days=n * (7 if unit == "w" else 1))).isoformat()
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            return dt.date.fromisoformat(text).isoformat()
    except (ValueError, OverflowError):
        pass
    raise KeysError("invalid expiry %s: use a time like 90d, 6m or 1y, a date like 2027-06-30, or never" % quoted(value))


def parse_projects(value, strict=True):
    """'inkling, detector,inkling' -> ['detector', 'inkling'].

    Strict parsing (user input) rejects a malformed tag; lenient parsing
    (stored attributes, possibly from v1.0) skips it.
    """
    tags = []
    for raw in (value or "").split(","):
        tag = raw.strip()
        if not tag:
            continue
        if not TAG_RE.match(tag):
            if strict:
                raise KeysError("invalid project %s: use letters, digits, '.', '_' or '-' (max 32)" % quoted(tag))
            continue
        if strict and detect.looks_like_secret(tag):
            raise KeysError("that project looks like a key, and projects are never hidden; nothing was saved")
        if tag not in tags:
            tags.append(tag)
    return sorted(tags, key=str.lower)


def format_projects(tags):
    return ",".join(tags)


def default_var(provider):
    """The variable a provider's SDK reads; PROVIDER_API_KEY when unknown."""
    known = PROVIDER_VARS.get(provider_id(provider))
    if known:
        return known
    stem = re.sub(r"[^A-Z0-9]+", "_", (provider or "").upper()).strip("_")
    if not stem:
        return "API_KEY"
    if stem[0].isdigit():
        stem = "_" + stem
    return (stem + "_API_KEY")[:64]


def expiry_state(expires, today=None):
    """'' (no expiry), 'ok', 'soon' (within 14 days) or 'expired'."""
    if not expires:
        return ""
    today = today or dt.date.today()
    try:
        days = (dt.date.fromisoformat(expires) - today).days
    except ValueError:
        return ""
    if days < 0:
        return "expired"
    return "soon" if days <= SOON_DAYS else "ok"


def entry(attrs, today=None):
    """Stored attributes -> what commands and the panel work with."""
    e = {k: attrs.get(k, "") or "" for k in ATTRS}
    e["provider"] = display_provider(e["provider"])
    e["projects"] = parse_projects(e["project"], strict=False)
    e["project"] = format_projects(e["projects"])
    e["var_explicit"] = bool(e["var"])
    e["var"] = e["var"] or default_var(e["provider"])
    e["ask"] = bool(e["ask"])
    e["expiry"] = expiry_state(e["expires"], today)
    return e


def entries(store):
    """name -> entry(), for every key."""
    return {e["name"]: e for e in map(entry, store.list())}


def projects_of(entries):
    """Every project some key is tagged with."""
    return sorted({p for e in entries for p in e["projects"]}, key=str.lower)


def item_label(attrs):
    """The label GNOME Keyring (Seahorse) shows for the item."""
    return "API key: %s (%s)" % (attrs["name"], attrs.get("provider", ""))
