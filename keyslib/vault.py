"""A keyring of our own: one encrypted file, made by `keys encrypt --vault`.

The file is JSON, its binary fields in base64:

    keys-vault  the format's version, 1
    id          a hash of the data key: which key this file needs
    slots       the data key, sealed once per way to unlock: "password" and
                "recovery", each with its own Argon2id salt and settings
    check       a hash of the three above, to tell damage from a wrong password
    index       sealed: that hash again, how many times the vault was saved, a
                hash of the values, and each key's name, details and nonce
    secrets     each value sealed by itself, under a random id

A random data key seals the index and the secrets. Readable without it: that
this is a vault, the Argon2id settings, how many keys there are, and the
length of each value and of the index up to the next 64 bytes; and, from two
copies, which values changed. The index names each secret's nonce, so a value can't be exchanged
for another key's, or for an older one of its own. An older copy of the whole
file can still take its place, and nothing in a file can tell: so a note
elsewhere says how many saves the one last used here had had (`_check_age`).

Changing the password makes a new data key AND a new recovery code, and seals
everything again: whoever has an old copy and its password can read that copy,
but nothing saved since. (Keeping the old code would need its key in the
index, where that same old copy would give it away.)

Saving never leaves a moment without a complete file: the new one is written
beside it, flushed, read back and opened, then takes its place. The one before
stays as vault.bak, unless the vault had damage in it: then the backup, maybe
the last good copy, is left alone.
"""

import base64
import collections
import contextlib
import fcntl
import hashlib
import json
import os
import unicodedata

from . import files, sodium
from .model import ATTRS, KeysError, no_key

VERSION = 1
OPS, MEM = 3, 256 << 20        # about half a second, once per session
MAX_OPS, MAX_MEM = 8, 1 << 30  # a damaged file mustn't eat the computer
MAX_FILE = 16 << 20
KINDS = ("password", "recovery")
PAD = 64
# Crockford's base32: no I, L, O or U to misread. 26 characters are 130 bits.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE = 26


class VaultError(KeysError):
    pass


class WrongPassword(VaultError):
    def __init__(self, kind="password"):
        super().__init__("wrong password" if kind == "password" else "wrong recovery code")


class KeyChanged(VaultError):
    def __init__(self):
        super().__init__("the vault's password was changed: unlock it again")


class NewerFormat(VaultError):
    pass


class SavedAnyway(VaultError):
    """The vault holds the change; something after that went wrong."""


class Damaged(VaultError):
    def __init__(self, what):
        super().__init__("the vault is damaged (%s). To mend it, or go back to its last "
                         "version: keys repair" % what)


class Older(VaultError):
    def __init__(self):
        super().__init__("the vault is an older copy than the one last used here, so it isn't used. "
                         "To go back to the newer one, or to keep this one: keys repair")


# Names whose value is lost, whether the slots are as they were saved, and how
# many readable values the index doesn't name.
Damage = collections.namedtuple("Damage", "values slots unlisted")


def default_path():
    return os.path.join(files.data_home(), "keys", "vault")


# ---- which one was used last ------------------------------------------------
#
# {the vault's path: {"id", "saves"}}, in the clear and away from the vault. Whoever
# can write all the user's files can change it too; it tells a copy put back by a
# backup, a sync, or someone who only reached the vault.

def _note_file():
    return os.path.join(files.state_home(), "keys", "vault-seen.json")


def _ours(path):
    """The vault in use: not a backup, one set aside, or another computer's."""
    return path == os.path.realpath(default_path())


def _last_used(path):
    """-> (id, saves) of the one last used at `path`, or (None, 0)."""
    note = files.load(_note_file()).get(path) if _ours(path) else None
    if not isinstance(note, dict) or type(note.get("saves")) is not int:
        return None, 0
    return note.get("id"), note["saves"]


def last_used():
    """(id, saves) of the vault in use when it was last read or saved."""
    return _last_used(os.path.realpath(default_path()))


def _note(path, vault_id, saves):
    if _ours(path) and _last_used(path) != (vault_id, saves):
        with contextlib.suppress(OSError, ValueError):  # it's only a precaution
            files.save(_note_file(), dict(files.load(_note_file()), **{path: {"id": vault_id, "saves": saves}}))


def _check_age(path, doc, index, last):
    """`last`: from _last_used, asked before the vault was read. The other way
    round, a save in between would make the one just read look old."""
    if _saves(index) < last[1]:
        raise Older()
    if (doc["id"], _saves(index)) != last:
        _note(path, doc["id"], _saves(index))


# ---- the format -------------------------------------------------------------

def _b64(data):
    return base64.b64encode(data).decode("ascii")


def _raw(value, size=None):
    if not isinstance(value, str):
        raise Damaged("a field isn't text")
    try:
        data = base64.b64decode(value.encode("ascii"), validate=True)
    except ValueError:
        raise Damaged("a field isn't base64") from None
    if size is not None and len(data) != size:
        raise Damaged("a field has the wrong length")
    return data


def _utf8(text, what):
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        raise VaultError("%s has characters that aren't text" % what) from None


def _id(key):
    return _b64(hashlib.blake2b(key, digest_size=16, person=b"keys-vault id").digest())


def _digest(doc):
    public = [doc["keys-vault"], doc["id"], doc["slots"]]
    return _b64(hashlib.sha256(json.dumps(public, sort_keys=True).encode("ascii")).digest())


def _about(vault_id, *what):
    """What a sealed part is, so it can't stand in for another."""
    return "\n".join(("keys-vault %d" % VERSION, vault_id) + what).encode("utf-8")


def _seal(key, plain, about):
    padded = plain + b"\x80"
    padded += bytes(-len(padded) % PAD)
    nonce, sealed = sodium.seal(key, padded, about)
    return {"nonce": _b64(nonce), "sealed": _b64(sealed)}


def _unseal(key, box, about):
    if not isinstance(box, dict):
        raise Damaged("a part is missing")
    padded = sodium.unseal(key, _raw(box.get("nonce"), sodium.NONCE), _raw(box.get("sealed")), about)
    return None if padded is None else padded.rstrip(b"\0")[:-1]


def _parse(data):
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Damaged("it isn't JSON") from None
    if not isinstance(doc, dict) or "keys-vault" not in doc:
        raise Damaged("it isn't a vault")
    version = doc["keys-vault"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise Damaged("it has no version")
    if version != VERSION:
        raise NewerFormat("the vault is in format %d, and this version of keys knows %d. Update keys"
                         % (version, VERSION))
    if not isinstance(doc.get("slots"), dict) or not isinstance(doc.get("secrets"), dict):
        raise Damaged("a part is missing")
    _raw(doc.get("id"), 16)
    return doc


def _slot_about(vault_id, kind, ops, mem):
    return _about(vault_id, "slot", kind, "argon2id13", str(ops), str(mem))


def _make_slot(kind, typed, key, ops, mem):
    salt = os.urandom(sodium.SALT)
    slot = {"ops": ops, "mem": mem, "salt": _b64(salt)}
    slot.update(_seal(sodium.stretch(typed, salt, ops, mem), key, _slot_about(_id(key), kind, ops, mem)))
    return slot


def _make_slots(typed, key, ops, mem):
    return {kind: _make_slot(kind, typed[kind], key, ops, mem) for kind in KINDS}


def _open_slot(doc, kind, typed):
    slot = doc["slots"].get(kind)
    if not isinstance(slot, dict):
        raise Damaged("its %s part is missing" % kind)
    ops, mem = slot.get("ops"), slot.get("mem")
    if type(ops) is not int or type(mem) is not int or not (1 <= ops <= MAX_OPS and 8192 <= mem <= MAX_MEM):
        raise Damaged("the password settings make no sense")
    stretched = sodium.stretch(typed, _raw(slot.get("salt"), sodium.SALT), ops, mem)
    _raw(slot.get("sealed"), PAD + sodium.TAG)  # never more, whatever the file says
    key = _unseal(stretched, slot, _slot_about(doc["id"], kind, ops, mem))
    if key is None or _id(key) != doc["id"]:
        if doc.get("check") != _digest(doc):
            raise Damaged("its password part was changed")
        raise WrongPassword(kind)
    return key


def _password(text):
    if not text:
        raise VaultError("a blank password means no encryption")
    # The same letters can be typed as different characters (é, or e and ´).
    return _utf8(unicodedata.normalize("NFC", text), "the password")


def new_code():
    """A recovery code, to show once."""
    import secrets
    code = "".join(secrets.choice(ALPHABET) for _ in range(CODE))
    return "-".join(code[i:i + 5] for i in range(0, CODE, 5))


def _code(text):
    """What was typed, as it was shown: case, spaces and look-alikes aside."""
    text = "".join(text.split()).replace("-", "").upper()
    text = text.replace("O", "0").replace("I", "1").replace("L", "1")
    if len(text) != CODE or any(c not in ALPHABET for c in text):
        raise VaultError("a recovery code is %d letters and digits" % CODE)
    return text.encode("ascii")


# ---- the file ---------------------------------------------------------------

def _read(path):
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_FILE + 1)
    except FileNotFoundError:
        if path.endswith(".bak"):
            raise VaultError("there is no vault.bak") from None
        if os.path.exists(path + ".bak") or os.path.exists(os.path.realpath(path) + ".bak"):
            raise VaultError("the vault is gone, but its last version is there. To go back to it: keys repair") from None
        raise VaultError("there is no vault yet") from None
    except OSError as e:
        raise VaultError("can't read the vault: %s" % e.strerror) from None
    if len(data) > MAX_FILE:
        raise Damaged("it's far too large")
    return data


@contextlib.contextmanager
def _locked(path):
    """One writer at a time. Beside the vault, as saving replaces the file."""
    fd = None
    try:
        try:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError as e:
            raise VaultError("can't write beside the vault: %s" % e.strerror) from None
        yield
    finally:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)


def _sync_folder(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _drop(*paths):
    for path in paths:
        with contextlib.suppress(OSError):
            os.unlink(path)


def _place(path, data):
    """`data` in a new file beside `path`, flushed and read back. -> its path"""
    import tempfile
    folder, name = os.path.split(path)
    fd, temporary = tempfile.mkstemp(prefix="." + name + ".", dir=folder)  # 0600
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            # Ask for the disk's copy back, not the one still in memory.
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        if _read(temporary) != data:
            raise VaultError("the disk didn't keep what was written; nothing was changed")
    except BaseException:
        _drop(temporary)
        raise
    return temporary


def _write(path, doc, key, bad=(), fresh=False, new=None):
    """Save `doc`, checked to open with `key`, but for the values already
    `bad`. `new`: what was typed for each slot, when they're new. Call it
    holding the lock."""
    data = (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8")
    if len(data) > MAX_FILE:
        raise VaultError("the vault would be too large; nothing was changed")
    folder, name = os.path.split(path)
    made, saved = [], False
    try:
        for left in os.listdir(folder):  # by a save that was killed
            if left.startswith("." + name + "."):
                os.unlink(os.path.join(folder, left))
        made.append(_place(path, data))
        written = _parse(data)
        _verify(written, key, bad)
        for kind, typed in (new or {}).items():
            if _open_slot(written, kind, typed) != key:
                raise VaultError("the new %s didn't open the vault; nothing was changed" % kind)
        if fresh:
            if os.path.lexists(path + ".bak"):
                raise FileExistsError
            made.append(_place(path, data))
            os.link(made[0], path)  # unlike a rename, never over a vault
            saved = True
            os.replace(made[1], path + ".bak")
        else:
            # A file of its own, never a second name for the vault: damage to
            # one mustn't reach the other.
            made.append(_place(path, data if new else _read(path)))
            # The backup first. For a new password it's a copy of the new vault:
            # once that is in place, the old password opens neither.
            if new or not bad:
                os.replace(made[1], path + ".bak")
            os.replace(made[0], path)
            saved = True
        _sync_folder(folder)
    except FileExistsError:
        raise VaultError("there is a vault already") from None
    except OSError as e:
        if saved:
            raise SavedAnyway("the vault was saved, but then the disk failed: %s" % e.strerror) from None
        raise VaultError("couldn't save the vault: %s. It is as it was" % e.strerror) from None
    finally:
        _drop(*made)


def _index(doc, key, strict=False):
    """The opened index: "keys", their details; "slots", "saves", "values". `strict`
    also refuses slots changed from outside."""
    if doc["id"] != _id(key):
        if doc.get("check") != _digest(doc):
            raise Damaged("its first part was changed")
        raise KeyChanged()
    plain = _unseal(key, doc.get("index"), _about(doc["id"], "index"))
    if plain is None:
        raise Damaged("its list of keys doesn't open")
    index = json.loads(plain.decode("utf-8"))
    if strict and not index["slots"] == _digest(doc) == doc.get("check"):
        raise Damaged("its password part was changed")
    return index


def _saves(index):
    """0: from a version of keys that didn't count them."""
    saves = index.get("saves")
    return saves if type(saves) is int else 0


def _values(doc, items):
    """A hash of the sealed values the list names, or "" if one can't be there."""
    h = hashlib.sha256()
    try:
        for item in sorted(items, key=lambda i: i["id"]):
            box = doc["secrets"].get(item["id"])
            if not isinstance(box, dict) or box.get("nonce") != item["nonce"]:
                return ""
            sealed = _raw(box.get("sealed"))
            h.update(("%s %s %d\n" % (item["id"], item["nonce"], len(sealed))).encode("ascii") + sealed)
    except Damaged:
        return ""
    return _b64(h.digest())


def _sound(doc, index):
    """Whether it's as it was saved, without opening any value."""
    values = _values(doc, index["keys"])
    return index["slots"] == _digest(doc) == doc.get("check") and values != "" and index.get("values", values) == values


def _secret(doc, key, item):
    name, box = item["attrs"]["name"], doc["secrets"].get(item["id"])
    if not isinstance(box, dict):
        raise Damaged("%s's value is missing" % name)
    if box.get("nonce") != item["nonce"]:
        raise Damaged("%s's value was exchanged" % name)
    plain = _unseal(key, box, _about(doc["id"], "secret", item["id"]))
    if plain is None:
        raise Damaged("%s's value doesn't open" % name)
    return plain.decode("utf-8")


def _bad(doc, key, items):
    """Names of the keys whose value is lost."""
    bad = []
    for item in items:
        try:
            _secret(doc, key, item)
        except Damaged:
            bad.append(item["attrs"]["name"])
    return bad


def _unlisted(doc, key, items):
    """Values the index doesn't name, though they open. Others are noise."""
    known, found = {i["id"] for i in items}, []
    for item_id, box in doc["secrets"].items():
        if item_id not in known:
            with contextlib.suppress(Damaged):
                plain = _unseal(key, box, _about(doc["id"], "secret", item_id))
                if plain is not None:
                    found.append(plain.decode("utf-8"))
    return found


def _refuse_unlisted(doc, key, items):
    if _unlisted(doc, key, items):
        raise Damaged("it holds values its list doesn't name")


def _verify(doc, key, allowed=()):
    items = _index(doc, key, strict=True)["keys"]
    names = [i["attrs"].get("name") for i in items]
    if not all(names) or len(set(names)) != len(names):
        raise VaultError("two keys can't share a name, or have none; nothing was changed")
    bad = [name for name in _bad(doc, key, items) if name not in allowed]
    if bad:
        raise Damaged("lost: " + ", ".join(bad))
    _refuse_unlisted(doc, key, items)


def _seal_index(doc, key, items, saves):
    doc["check"] = _digest(doc)
    # A value still damaged stays noticed: no hash says that's how it should be.
    values = "" if _bad(doc, key, items) else _values(doc, items)
    plain = json.dumps({"slots": doc["check"], "saves": saves, "values": values, "keys": items}).encode("ascii")
    doc["index"] = _seal(key, plain, _about(doc["id"], "index"))


def _build(typed, values, ops, mem, saves):
    """A vault of (attrs, secret) under a new data key. -> doc, key"""
    key = os.urandom(sodium.KEY)
    doc, items = {"keys-vault": VERSION, "id": _id(key), "slots": _make_slots(typed, key, ops, mem), "secrets": {}}, []
    for attrs, secret in values:
        _add(doc, key, items, attrs, secret)
    _seal_index(doc, key, items, saves)
    return doc, key


def _add(doc, key, items, attrs, secret):
    item_id = os.urandom(8).hex()
    box = _seal(key, _utf8(secret, "the key"), _about(doc["id"], "secret", item_id))
    doc["secrets"][item_id] = box
    items.append({"id": item_id, "nonce": box["nonce"], "attrs": attrs})


# ---- using it ---------------------------------------------------------------

def exists(path):
    """Also when only its backup is left: its keys must not pass for never saved."""
    return any(os.path.lexists(p) for p in (path, path + ".bak", os.path.realpath(path) + ".bak"))


def create(path, password, code, values=(), ops=OPS, mem=MEM):
    """Make a vault, holding `values`: (attrs, secret). -> its data key.
    `code` is a new_code() the user has already seen: shown after, an error
    here could lose it."""
    path = os.path.realpath(path)
    typed = {"password": _password(password), "recovery": _code(code)}
    saves = _last_used(path)[1] + 1  # an earlier vault put back is older too
    doc, key = _build(typed, [(Vault._clean(attrs), secret) for attrs, secret in values], ops, mem, saves)
    with _locked(path):
        _write(path, doc, key, fresh=True, new=typed)
        _note(path, doc["id"], saves)
    return key


def unlock(path, password):
    """The data key, or WrongPassword."""
    doc = _parse(_read(path))
    try:
        return _open_slot(doc, "password", _password(password))
    except WrongPassword:
        if _last_used(os.path.realpath(path))[0] in (None, doc["id"]):
            raise
        # Trying an older password would work, and that's the danger: whoever
        # put an old vault back may know it, and could read what's saved next.
        raise VaultError("wrong password, and this vault isn't the one last used here: an older copy may have been "
                         "put in its place. Don't try an older password. Run keys repair with your current one") from None


def unlock_with_code(path, code):
    return _open_slot(_parse(_read(path)), "recovery", _code(code))


class Vault:
    """An unlocked vault. Every call reads the file again, and every change is
    one save: other processes' changes are never lost or half seen."""

    def __init__(self, path, key, any_age=False):
        """`any_age`: even one older than the vault last used here."""
        self.path, self.key, self.any_age = os.path.realpath(path), key, any_age
        self.sound = True  # as of the last look: False when it's damaged

    def _open(self, strict=False):
        last = _last_used(self.path)
        doc = _parse(_read(self.path))
        index = _index(doc, self.key, strict)
        if not self.any_age:
            _check_age(self.path, doc, index, last)
        self.sound = _sound(doc, index)
        return doc, index

    def saves(self):
        return _saves(self._open()[1])

    def missing(self):
        """How many saves the vault last used here had, that this one doesn't."""
        return max(0, _last_used(self.path)[1] - Vault(self.path, self.key, any_age=True).saves())

    def accept(self):
        """Use this one from now on, however old."""
        with _locked(self.path):
            doc = _parse(_read(self.path))
            _note(self.path, doc["id"], _saves(_index(doc, self.key)))

    @contextlib.contextmanager
    def _change(self, name):
        """Change the key called `name`. While other values are damaged only
        those can be: replaced, removed, or restored from vault.bak."""
        with _locked(self.path):
            doc, index = self._open(strict=True)
            items = index["keys"]
            bad = _bad(doc, self.key, items)
            if bad and name not in bad:
                raise Damaged("lost: " + ", ".join(bad))
            _refuse_unlisted(doc, self.key, items)
            yield doc, items
            known = {i["id"] for i in items}
            doc["secrets"] = {k: v for k, v in doc["secrets"].items() if k in known}
            _seal_index(doc, self.key, items, _saves(index) + 1)
            _write(self.path, doc, self.key, bad)
            _note(self.path, doc["id"], _saves(index) + 1)

    @staticmethod
    def _find(items, name):
        for item in items:
            if item["attrs"]["name"] == name:
                return item
        raise VaultError(str(no_key(name)))

    @staticmethod
    def _clean(attrs):
        clean = {k: v for k, v in attrs.items() if k in ATTRS and v}
        if "name" not in clean or not all(isinstance(v, str) for v in clean.values()):
            raise VaultError("a key needs a name, and its details must be text")
        return clean

    def list(self):
        """Names and details. No secret is decrypted."""
        return [dict(item["attrs"]) for item in self._open()[1]["keys"]]

    def secret(self, name):
        doc, index = self._open()
        return _secret(doc, self.key, self._find(index["keys"], name))

    def everything(self):
        """(details, value) of every key, as they are at one moment."""
        doc, index = self._open(strict=True)
        items = index["keys"]
        _refuse_unlisted(doc, self.key, items)
        return [(dict(item["attrs"]), _secret(doc, self.key, item)) for item in items]

    def damage(self):
        """What's wrong with it, as a Damage."""
        doc, index = self._open()
        items = index["keys"]
        try:
            _index(doc, self.key, strict=True)
            fine = True
        except Damaged:
            fine = False
        return Damage(_bad(doc, self.key, items), fine, len(_unlisted(doc, self.key, items)))

    def put(self, attrs, secret, new=False):
        """Save a key, in place of the one with its name if there is one;
        with `new`, refuse then."""
        attrs = self._clean(attrs)
        with self._change(attrs["name"]) as (doc, items):
            if new and any(i["attrs"]["name"] == attrs["name"] for i in items):
                raise VaultError("there is already a key named %r; nothing was changed" % attrs["name"])
            items[:] = [i for i in items if i["attrs"]["name"] != attrs["name"]]
            _add(doc, self.key, items, attrs, secret)

    def update(self, name, attrs):
        """New details, and maybe a new name, for the same secret."""
        attrs = self._clean(attrs)
        with self._change(name) as (doc, items):
            item = self._find(items, name)
            if any(i is not item and i["attrs"]["name"] == attrs["name"] for i in items):
                raise VaultError("there is already a key named %r" % attrs["name"])
            _secret(doc, self.key, item)  # a lost one can't be renamed out of sight
            item["attrs"] = attrs

    def remove(self, name):
        with self._change(name) as (doc, items):
            items.remove(self._find(items, name))

    def backup(self, folder, name):
        """A copy in `folder`, called `name`.vault, or -2, -3... rather than over
        another vault. -> (its path, id, saves, the names of copies there with
        another key)"""
        with _locked(self.path):
            self._open(strict=True)
            data = _read(self.path)
        doc = _parse(data)
        _verify(doc, self.key)
        saves, n = _saves(_index(doc, self.key)), 1
        while True:
            target = os.path.join(folder, "%s%s.vault" % (name, "" if n == 1 else "-%d" % n))
            if not os.path.lexists(target) or self._replaceable(target, saves):
                break
            n += 1
        try:
            temporary = _place(target, data)
            try:
                os.replace(temporary, target)
            except OSError:
                _drop(temporary)
                raise
            with contextlib.suppress(OSError):  # some USB filesystems can't
                _sync_folder(folder)
            others = [f for f in sorted(os.listdir(folder)) if f.startswith("keys-backup-") and f.endswith(".vault")
                      and self._another(os.path.join(folder, f))]
        except OSError as e:
            raise VaultError("couldn't write the copy: %s" % e.strerror) from None
        return target, doc["id"], saves, others

    def _replaceable(self, path, saves):
        """An earlier copy of this very vault, with nothing newer in it."""
        try:
            return not os.path.islink(path) and _saves(_index(_parse(_read(path)), self.key)) <= saves
        except VaultError:
            return False

    def _another(self, path):
        try:
            return _parse(_read(path))["id"] != _id(self.key)
        except VaultError:
            return False

    def set_password(self, password, code, drop=(), found=None, ops=OPS, mem=MEM):
        """A new password and recovery code, a new data key, and everything
        sealed again. `code`: as in create(), and never the one in use.

        Also mends what can be: damaged slots; values the list doesn't name,
        kept as recovered-1, -2...; and lost values, taken from `found` (by
        name) or let go, but only if they're named in `drop`. The old password
        still opens damaged_copies()."""
        typed = {"password": _password(password), "recovery": _code(code)}
        with _locked(self.path):
            doc, index = self._open()
            items, saves, reused = index["keys"], _saves(index) + 1, False
            with contextlib.suppress(VaultError):
                _open_slot(doc, "recovery", typed["recovery"])
                reused = True
            if reused:
                raise VaultError("the recovery code must be a new one; nothing was changed")
            bad, found, values = set(_bad(doc, self.key, items)), found or {}, []
            for item in items:
                name = item["attrs"]["name"]
                if name in bad and name in found:
                    values.append((item["attrs"], found[name]))
                elif name not in bad or name not in drop:
                    values.append((item["attrs"], _secret(doc, self.key, item)))
            names, n = {i["attrs"]["name"] for i in items}, 0
            for secret in _unlisted(doc, self.key, items):
                n += 1
                while "recovered-%d" % n in names:
                    n += 1
                values.append(({"name": "recovered-%d" % n}, secret))
            doc, key = _build(typed, values, ops, mem, saves)
            try:
                _write(self.path, doc, key, new=typed)
            except SavedAnyway:
                self.key = key
                raise
            self.key = key
            _note(self.path, doc["id"], saves)


def damaged_copies(path):
    """What restore() kept. Each still opens with the password of its time."""
    path = os.path.realpath(path)
    folder, name = os.path.split(path)
    return sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.startswith(name + ".damaged-"))


def _aside(path, real):
    n = 1
    while any(os.path.lexists("%s.old-%d%s" % (p, n, end)) for p in (real, path) for end in ("", ".bak")):
        n += 1
    kept, link, backups = "%s.old-%d" % (real, n), None, []
    try:
        # A backup or a link left behind would pass for a lost vault.
        for p in {real, path}:
            with contextlib.suppress(FileNotFoundError):
                os.rename(p + ".bak", "%s.old-%d.bak" % (p, n))
                backups.append(p)
        if os.path.islink(path):
            link = os.readlink(path)
            os.unlink(path)
        os.rename(real, kept)
    except OSError as e:
        with contextlib.suppress(OSError):  # everything as it was
            if link is not None and not os.path.lexists(path):
                os.symlink(link, path)
            for p in backups:
                os.rename("%s.old-%d.bak" % (p, n), p + ".bak")
        raise VaultError("couldn't set the vault aside: %s" % e.strerror) from None
    with contextlib.suppress(OSError):
        _sync_folder(os.path.dirname(real))
    return kept


def give_up(path):
    """The same without its key, for a vault nobody can open any more. -> where"""
    real = os.path.realpath(path)
    with _locked(real):
        if not os.path.lexists(real):  # only its last version was left
            backup = next((p + ".bak" for p in (real, path) if os.path.lexists(p + ".bak")), None)
            if backup is None:
                raise VaultError("the vault's file isn't there: %s. Is its disk connected?" % real)
            try:
                os.rename(backup, real)
            except OSError as e:
                raise VaultError("couldn't set the vault aside: %s" % e.strerror) from None
        return _aside(path, real)


def is_one(path):
    """Whether this file is a vault, by its shape."""
    try:
        doc = json.loads(_read(path))
    except (VaultError, ValueError, RecursionError):
        return False
    return isinstance(doc, dict) and "slots" in doc and "secrets" in doc


def set_aside(path, key, copied, still_there):
    """Stop using the vault: its keys, `copied` (what everything() gave), are
    somewhere else now. It's kept, as vault.old-1, -2... -> where

    Refused if anything in it changed since, or `still_there()` says the
    copies did. A program waiting to save in it then finds no vault, and says so."""
    real = os.path.realpath(path)
    with _locked(real):
        if Vault(real, key).everything() != copied:
            raise VaultError("the vault changed meanwhile")
        if not still_there():
            raise VaultError("the copies changed meanwhile")
        return _aside(path, real)


def restore(path, key, force=False):
    """Put vault.bak in place of a vault that is damaged or older, which is kept as
    vault.damaged-1, -2... -> where, or None if there was none.

    Refused if the vault is fine, or from a newer keys. One that needs another
    key than the backup can't be checked: KeyChanged, unless `force`."""
    path = os.path.realpath(path)
    with _locked(path):
        good = _read(path + ".bak")
        backup = _parse(good)
        _verify(backup, key)
        saves = _saves(_index(backup, key))
        try:
            now = _parse(_read(path))
            _verify(now, key)
            now_saves = _saves(_index(now, key))
            if now_saves < min(saves, _last_used(path)[1]):
                raise Older()
        except NewerFormat:
            raise
        except KeyChanged:
            if not force:
                raise
        except VaultError:
            pass
        else:
            raise VaultError("the vault isn't damaged; nothing was changed")
        temporary, kept, done = None, None, False
        try:
            temporary = _place(path, good)
            for n in range(1, 1000):
                try:
                    os.link(path, "%s.damaged-%d" % (path, n))  # even one that can't be read
                    kept = "%s.damaged-%d" % (path, n)
                    break
                except FileExistsError:
                    continue
                except FileNotFoundError:
                    break
            else:
                raise VaultError("too many damaged vaults kept beside it")
            os.replace(temporary, path)
            done = True
            _note(path, backup["id"], saves)
            _sync_folder(os.path.dirname(path))
        except OSError as e:
            if done:
                raise SavedAnyway("the vault was restored (the damaged one is %s), but then the disk failed: %s"
                                  % (kept, e.strerror)) from None
            raise VaultError("couldn't restore the vault: %s" % e.strerror) from None
        finally:
            if temporary:
                _drop(temporary)
        return kept
