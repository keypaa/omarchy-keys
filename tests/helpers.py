"""Shared test helpers: an in-memory keyring and a way to run the CLI."""

import contextlib
import io
import os
import pathlib
import signal
import sys
import tempfile
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Check results, reminder state and settings go to a throwaway folder, never
# the real ~/.local/state/keys or ~/.config/keys.
_SANDBOX = tempfile.mkdtemp(prefix="keys-tests-")
os.environ["XDG_STATE_HOME"] = os.path.join(_SANDBOX, "state")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_SANDBOX, "config")
os.environ["XDG_DATA_HOME"] = os.path.join(_SANDBOX, "data")  # where the keyring files are
os.environ["XDG_RUNTIME_DIR"] = os.path.join(_SANDBOX, "run")
os.mkdir(os.environ["XDG_RUNTIME_DIR"], 0o700)
for _name in ("AI_AGENT", "CLAUDECODE", "CODEX_THREAD_ID", "CURSOR_AGENT", "GEMINI_CLI", "OPENCODE"):
    os.environ.pop(_name, None)  # the tests may be run by one
sys.path.insert(0, str(ROOT))

from keyslib import allow, cli, model, nudge  # noqa: E402

# Never a notification on the real desktop: what would be sent lands here.
NOTIFIED = []


def _notified(title, body, **options):
    NOTIFIED.append((title, body, options))
    return True


nudge.ask.__defaults__ = (_notified,)
allow.ask.__defaults__ = (_notified, *allow.ask.__defaults__[1:])
allow.WAIT = 0.3  # nobody will click

SECRET = "sk-or-v1-0123456789abcdefa3f2"


class FakeStore:
    """Behaves like KeyringStore: empty attributes are dropped, update keeps the secret."""

    def __init__(self):
        self.items = {}
        self.secret_reads = []

    @staticmethod
    def _clean(attrs):
        return {k: v for k, v in attrs.items() if k in model.ATTRS and v}

    def list(self):
        return [dict(a) for a, _ in self.items.values()]

    def get(self, name):
        item = self.items.get(name)
        return dict(item[0]) if item else None

    def secret(self, name):
        if name not in self.items:
            raise model.no_key(name)
        self.secret_reads.append(name)
        return self.items[name][1]

    def store(self, attrs, secret):
        self.items[attrs["name"]] = (self._clean(attrs), secret)

    def replace(self, name, attrs, secret):
        self.store(attrs, secret)  # the old item goes only once this worked

    def update(self, name, attrs):
        _, secret = self.items.pop(name)
        attrs = self._clean(attrs)
        self.items[attrs["name"]] = (attrs, secret)

    def remove(self, name):
        return self.items.pop(name, None) is not None


class MovableStore(FakeStore):
    """FakeStore with the second, encrypted keyring `keys encrypt` moves to."""

    def __init__(self):
        super().__init__()
        self.encrypted = None  # None: not made yet

    def has_encrypted(self):
        return self.encrypted is not None

    def create_encrypted(self):
        self.encrypted = {}
        return True

    def unlock(self):
        pass

    def open_with(self, password):
        return password == "right " + SECRET

    def create_with(self, password):
        self.create_encrypted()

    def outside_encrypted(self):
        return [mock.Mock(get_attributes=lambda a=attrs: a) for attrs, _ in self.items.values()
                if attrs["name"] not in (self.encrypted or {})]

    def copy_in(self, item):
        name = item.get_attributes()["name"]
        self.secret(name)

    def remove_original(self, item):
        name = item.get_attributes()["name"]
        self.encrypted[name] = self.items[name]


class Result:
    def __init__(self, code, out, err):
        self.code, self.out, self.err = code, out, err

    def __iter__(self):
        return iter((self.code, self.out, self.err))


def run(store, *argv, stdin=SECRET + "\n"):
    out, err = io.StringIO(), io.StringIO()
    fake_stdin = io.StringIO(stdin)
    fake_stdin.isatty = lambda: False
    # `keys run` resets these right before exec, which is a fake here: left so,
    # the next broken pipe would kill the tests.
    signals = {s: signal.getsignal(s) for s in (signal.SIGPIPE, signal.SIGXFSZ)}
    with mock.patch("sys.stdin", fake_stdin), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(argv), store=store)
        except SystemExit as e:  # argparse errors and --help
            code = e.code
        finally:
            for s, handler in signals.items():
                if signal.getsignal(s) != handler:
                    signal.signal(s, handler)
    return Result(code, out.getvalue(), err.getvalue())


def add(store, name, provider="OpenRouter", *extra, secret=SECRET):
    result = run(store, "add", name, "--provider", provider, *extra, stdin=secret + "\n")
    assert result.code == 0, result.err
    return result
