"""Where things are: this checkout, the user's folders, and the small JSON
files keys keeps in them (settings, check results, reminders sent). None of
those holds a secret."""

import json
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAUNCHER = os.path.join(REPO, "bin", "keys")


def home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or home(".config")


def state_home():
    return os.environ.get("XDG_STATE_HOME") or home(".local", "state")


def data_home():
    return os.environ.get("XDG_DATA_HOME") or home(".local", "share")


def installed():
    """Whether install.sh has linked this checkout's CLI (the panel asks)."""
    link = os.path.join(os.environ.get("XDG_BIN_HOME") or home(".local", "bin"), "keys")
    return os.path.realpath(link) == os.path.realpath(LAUNCHER)


def load(path):
    """What a file of ours holds; {} when it's missing or damaged."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def save(path, data):
    import tempfile
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".")  # 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


# ---- the settings -----------------------------------------------------------

def config_path():
    return os.path.join(config_home(), "keys", "config.json")


def setting(name):
    return load(config_path()).get(name)


def set_setting(name, value):
    save(config_path(), dict(load(config_path()), **{name: value}))
