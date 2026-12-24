"""The vault file: what it hides, and that no failure loses a key. Fake keys,
in throwaway folders. A light Argon2id, except where it's what is tested."""

import base64
import contextlib
import json
import os
import random
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from helpers import ROOT

from keyslib import sodium, vault
from keyslib.model import KeysError

try:
    sodium.lib()
    SODIUM = True
except KeysError:
    SODIUM = False
    if os.environ.get("KEYS_INTEGRATION") == "1":
        raise

FAST = {"ops": 1, "mem": 8192}
CODE2 = "0123456789ABCDEFGHJKMNPQRS"
MAIN = {"name": "main", "provider": "OpenRouter", "project": "demo,x", "hint": "sk-…a3f2", "expires": "2099-01-01"}
SECRET, OTHER = "sk-or-v1-0123456789abcdefa3f2", "sk-or-v1-the-other-value-9999"


def by_hand(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write(path, doc):
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc if isinstance(doc, str) else json.dumps(doc))


@unittest.skipUnless(SODIUM, "needs libsodium")
class VaultTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="keys-vault-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "keys", "vault")
        self.code = vault.new_code()
        self.key = vault.create(self.path, "pässword", self.code, **FAST)
        self.vault = vault.Vault(self.path, self.key)

    def files(self):
        return sorted(os.listdir(os.path.dirname(self.path)))

    def fill(self):
        self.vault.put(MAIN, SECRET)
        self.vault.put({"name": "judge", "provider": "OpenAI"}, OTHER)

    # -- what it does

    def test_a_keys_life(self):
        self.assertEqual(self.vault.list(), [])
        self.fill()
        self.assertEqual(self.vault.list(), [MAIN, {"name": "judge", "provider": "OpenAI"}])
        self.assertEqual(self.vault.secret("main"), SECRET)
        self.vault.put(MAIN, "a new value")
        self.assertEqual((self.vault.secret("main"), len(self.vault.list())), ("a new value", 2))
        self.vault.update("main", {"name": "renamed", "provider": "", "nonsense": "x"})
        self.assertEqual(self.vault.secret("renamed"), "a new value")
        self.assertIn({"name": "renamed"}, self.vault.list())
        with self.assertRaisesRegex(KeysError, "already a key"):
            self.vault.update("renamed", {"name": "judge"})
        self.vault.remove("renamed")
        for gone in ("main", "renamed"):
            with self.assertRaisesRegex(KeysError, "no key named"):
                self.vault.secret(gone)
        self.assertEqual(self.vault.secret("judge"), OTHER)

    def test_passwords_and_the_recovery_code(self):
        self.fill()
        self.assertEqual(vault.unlock(self.path, "pässword"), self.key)
        self.assertEqual(vault.unlock(self.path, "pa\u0308ssword"), self.key)  # typed another way
        for wrong in ("password", "pässword ", "Pässword", "x" * 5000):
            with self.assertRaises(vault.WrongPassword):
                vault.unlock(self.path, wrong)
        self.assertRegex(self.code, r"^([0-9A-Z]{5}-){5}[0-9A-Z]$")
        typed = self.code.lower().replace("-", " ").replace("0", "o").replace("1", "l")
        self.assertEqual(vault.unlock_with_code(self.path, typed), self.key)
        with self.assertRaises(vault.WrongPassword):
            vault.unlock_with_code(self.path, ("0" if self.code[0] != "0" else "2") + self.code[1:])
        for bad in ("", "short", self.code + "0", "é" * 26):
            with self.assertRaisesRegex(KeysError, "26 letters"):
                vault.unlock_with_code(self.path, bad)

    def test_a_new_password_shuts_the_old_one_out(self):
        self.fill()
        with open(self.path, "rb") as f:
            leaked = json.loads(f.read())
        old, code = self.key, vault.new_code()
        self.vault.set_password("new", code, **FAST)
        self.vault.put({"name": "later"}, "after the change")
        self.assertNotEqual(self.vault.key, old)
        for path in (self.path, self.path + ".bak"):
            self.assertEqual(vault.unlock(path, "new"), self.vault.key)
            self.assertEqual(vault.unlock_with_code(path, code), self.vault.key)
            for way, typed in ((vault.unlock, "pässword"), (vault.unlock_with_code, self.code)):
                with self.assertRaises(vault.WrongPassword):
                    way(path, typed)
        # Someone else still holding the old key is told to unlock again.
        for use in (vault.Vault(self.path, old).list, lambda: vault.Vault(self.path, old).put(MAIN, "x")):
            with self.assertRaises(vault.KeyChanged):
                use()
        # And the old slots, pasted into the new file, open nothing.
        forged = dict(by_hand(self.path), slots=leaked["slots"])
        write(self.path, dict(forged, check=vault._digest(forged)))
        with self.assertRaises(vault.WrongPassword):
            vault.unlock(self.path, "pässword")
        self.assertEqual(self.vault.damage(), ([], False, 0))
        self.assertEqual(self.vault.secret("main"), SECRET)
        with self.assertRaisesRegex(KeysError, "blank"):
            self.vault.set_password("", code)

    def test_damaged_slots_dont_wait_for_the_next_login(self):
        self.fill()
        good = by_hand(self.path)
        with open(self.path + ".bak", "rb") as f:
            backup = f.read()
        slot = dict(good["slots"]["password"], salt=good["slots"]["recovery"]["salt"])
        for slots in ({}, {"password": 3, "recovery": []}, dict(good["slots"], password=slot)):
            write(self.path, dict(good, slots=slots))
            with self.assertRaises(vault.Damaged):  # and not "wrong password"
                vault.unlock(self.path, "pässword")
            with self.assertRaisesRegex(KeysError, "password part"):
                self.vault.put({"name": "more"}, "x")
            with open(self.path + ".bak", "rb") as f:
                self.assertEqual(f.read(), backup)
            self.assertEqual(self.vault.secret("main"), SECRET)  # what can be read, still is
        self.vault.set_password("mended", vault.new_code(), **FAST)
        self.assertEqual(vault.unlock(self.path, "mended"), self.vault.key)
        self.assertEqual(self.vault.secret("judge"), OTHER)

    def test_damaged_values(self):
        self.fill()
        self.vault.put({"name": "third"}, "3")
        with open(self.path + ".bak", "rb") as f:
            backup = f.read()
        doc = by_hand(self.path)
        ids = {i["attrs"]["name"]: i["id"] for i in vault._index(doc, self.key)["keys"]}
        doc["secrets"].pop(ids["main"])
        doc["secrets"][ids["judge"]]["sealed"] = doc["secrets"][ids["third"]]["sealed"]
        write(self.path, doc)
        self.assertEqual(self.vault.damage(), (["main", "judge"], True, 0))
        self.assertEqual((self.vault.secret("third"), len(self.vault.list())), ("3", 3))
        for change in (lambda: self.vault.put({"name": "new"}, "x"), lambda: self.vault.remove("third"),
                       lambda: self.vault.update("main", {"name": "hidden"}),
                       lambda: self.vault.set_password("x", CODE2, **FAST)):
            with self.assertRaisesRegex(vault.Damaged, "main"):
                change()
        self.vault.put(MAIN, SECRET)
        self.vault.remove("judge")
        with open(self.path + ".bak", "rb") as f:
            self.assertEqual(f.read(), backup)  # the last good copy was left alone
        self.assertEqual(self.vault.damage(), ([], True, 0))
        self.vault.put({"name": "new"}, "x")

    def test_a_damaged_id_isnt_a_forgotten_password(self):
        self.fill()
        good = by_hand(self.path)
        other = "A" if good["id"][0] != "A" else "B"
        write(self.path, dict(good, id=other + good["id"][1:]))
        for use in (lambda: vault.unlock(self.path, "pässword"), self.vault.list,
                    lambda: vault.unlock_with_code(self.path, self.code),
                    lambda: self.vault.set_password("x", CODE2, **FAST)):
            with self.assertRaisesRegex(vault.Damaged, "keys repair"):
                use()
        vault.restore(self.path, vault.unlock(self.path + ".bak", "pässword"))
        self.assertEqual(self.vault.secret("main"), SECRET)

    def test_everything_damaged_at_once_can_be_mended(self):
        self.fill()
        doc = by_hand(self.path)
        ids = {i["attrs"]["name"]: i["id"] for i in vault._index(doc, self.key)["keys"]}
        doc["secrets"].pop(ids["judge"])
        write(self.path, dict(doc, slots={}))
        os.unlink(self.path + ".bak")
        with self.assertRaisesRegex(vault.Damaged, "judge"):
            self.vault.set_password("new", CODE2, **FAST)
        self.vault.set_password("new", CODE2, drop=["judge", "main"], **FAST)  # main isn't lost: kept
        self.assertEqual([a["name"] for a in self.vault.list()], ["main"])
        self.assertEqual(vault.unlock(self.path, "new"), self.vault.key)

    def test_a_value_the_list_doesnt_name_is_kept(self):
        self.vault.put({"name": "recovered-1"}, "1")
        older = by_hand(self.path)
        self.vault.put(MAIN, SECRET)
        write(self.path, dict(by_hand(self.path), index=older["index"]))
        self.assertEqual(self.vault.damage(), ([], True, 1))
        with self.assertRaisesRegex(vault.Damaged, "doesn't name"):
            self.vault.put({"name": "more"}, "x")
        self.vault.set_password("new", CODE2, **FAST)
        self.assertEqual({a["name"]: self.vault.secret(a["name"]) for a in self.vault.list()},
                         {"recovered-1": "1", "recovered-2": SECRET})

    def test_the_code_in_use_isnt_a_new_one(self):
        self.fill()
        with self.assertRaisesRegex(KeysError, "new one"):
            self.vault.set_password("new", self.code.lower(), **FAST)
        self.assertEqual(vault.unlock(self.path, "pässword"), self.key)

    def test_restore_leaves_what_it_cant_judge(self):
        self.fill()
        good = by_hand(self.path)
        write(self.path, dict(good, **{"keys-vault": 2}))
        for force in (False, True):
            with self.assertRaises(vault.NewerFormat):
                vault.restore(self.path, self.key, force)
        write(self.path, good)
        with open(self.path + ".bak", "rb") as f:
            backup = f.read()
        self.vault.set_password("new", CODE2, **FAST)
        with open(self.path + ".bak", "wb") as f:
            f.write(backup)
        with self.assertRaises(vault.KeyChanged):
            vault.restore(self.path, self.key)
        self.assertEqual(self.vault.secret("judge"), OTHER)
        with mock.patch.object(vault, "_sync_folder", side_effect=OSError(5, "I/O error")), \
                self.assertRaisesRegex(vault.SavedAnyway, "damaged-1"):
            vault.restore(self.path, self.key, force=True)
        kept, = vault.damaged_copies(self.path)
        self.assertEqual(vault.Vault(kept, self.vault.key).secret("judge"), OTHER)
        self.assertEqual([a["name"] for a in vault.Vault(self.path, self.key).list()], ["main"])

    def test_a_key_needs_a_name(self):
        self.fill()
        for attrs in ({}, {"name": ""}, {"provider": "X"}, {"name": 3}, {"name": "a", "provider": 3}):
            for change in (lambda: self.vault.put(attrs, "x"), lambda: self.vault.update("main", attrs)):
                with self.assertRaisesRegex(KeysError, "needs a name"):
                    change()
        for change in (lambda: self.vault.put({"name": "a"}, "\udc80"), lambda: vault.unlock(self.path, "\udc80")):
            with self.assertRaisesRegex(KeysError, "aren't text"):
                change()
        self.vault.put({"name": "zeros"}, "ends in \0\0")
        self.vault.put({"name": "empty"}, "")
        self.assertEqual((self.vault.secret("zeros"), self.vault.secret("empty")), ("ends in \0\0", ""))
        self.assertEqual(len(self.vault.list()), 4)

    def test_a_folder_that_cant_be_written(self):
        self.fill()
        folder = os.path.dirname(self.path)
        os.unlink(self.path + ".lock")
        os.chmod(folder, 0o500)
        self.addCleanup(os.chmod, folder, 0o700)
        with self.assertRaisesRegex(KeysError, "can't write beside"):
            self.vault.put(MAIN, "x")
        self.assertEqual(self.vault.secret("main"), SECRET)

    def test_never_over_an_existing_vault(self):
        self.fill()
        with self.assertRaisesRegex(KeysError, "a vault already"):
            vault.create(self.path, "x", self.code, **FAST)
        self.assertEqual(self.vault.secret("main"), SECRET)

    def test_the_real_settings_are_heavy_enough(self):
        path = os.path.join(self.tmp, "real", "vault")
        key = vault.create(path, "pw", self.code)
        slots = by_hand(path)["slots"].values()
        self.assertTrue(all(s["mem"] >= 256 << 20 and s["ops"] >= 3 for s in slots))
        self.assertEqual(vault.unlock(path, "pw"), key)

    # -- what it hides

    def test_nothing_private_in_the_file(self):
        self.fill()
        for name in self.files():
            path = os.path.join(os.path.dirname(self.path), name)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600, name)
            with open(path, "rb") as f:
                data = f.read()
            for private in (SECRET, OTHER, "main", "judge", "OpenRouter", "demo", "a3f2", "2099", self.code):
                self.assertNotIn(private.encode(), data, name)
                self.assertNotIn(base64.b64encode(private.encode())[:-4] or b"?", data, name)
        self.assertEqual(os.stat(os.path.dirname(self.path)).st_mode & 0o777, 0o700)

    def test_reference_values(self):
        # XChaCha20-Poly1305: draft-irtf-cfrg-xchacha-03, A.3.1
        nonce, sealed = sodium.seal(
            bytes(range(0x80, 0xa0)), b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip "
            b"for the future, sunscreen would be it.", bytes.fromhex("50515253c0c1c2c3c4c5c6c7"),
            bytes(range(0x40, 0x58)))
        self.assertEqual(sealed[:16].hex(), "bd6d179d3e83d43b9576579493c0e939")
        self.assertEqual(sealed[-16:].hex(), "c0875924c1c7987947deafd8780acf49")

    # -- a file someone, or a disk, changed

    def test_damage_shows_without_opening_a_value(self):
        self.fill()
        self.vault.list()
        self.assertTrue(self.vault.sound)
        good = by_hand(self.path)
        item_id = sorted(good["secrets"])[0]

        def changed(how):
            doc = json.loads(json.dumps(good))
            how(doc)
            write(self.path, doc)
            with mock.patch.object(vault, "_secret", side_effect=AssertionError):
                self.vault.list()
            return not self.vault.sound

        def flip(doc):
            sealed = bytearray(base64.b64decode(doc["secrets"][item_id]["sealed"]))
            sealed[3] ^= 1
            doc["secrets"][item_id]["sealed"] = base64.b64encode(sealed).decode()
        self.assertTrue(changed(flip))
        name = self.vault.damage().values[0]
        self.assertTrue(changed(lambda doc: doc["secrets"].pop(item_id)))
        self.assertTrue(changed(lambda doc: doc["secrets"][item_id].update(sealed="?")))
        self.assertTrue(changed(lambda doc: doc["slots"]["recovery"].update(ops=2)))
        self.assertFalse(changed(lambda doc: None))
        # Replacing one lost value doesn't hide the other.
        write(self.path, dict(good, secrets={}))
        self.vault.put({"name": name}, SECRET)
        self.vault.list()
        self.assertFalse(self.vault.sound)
        self.vault.put({"name": ({"main", "judge"} - {name}).pop()}, OTHER)
        self.vault.list()
        self.assertTrue(self.vault.sound)

    def test_every_changed_byte_is_noticed_or_harmless(self):
        self.vault.put(MAIN, SECRET)
        with open(self.path, "rb") as f:
            good = f.read()
        copy = os.path.join(self.tmp, "copy")
        opened = vault.Vault(copy, self.key)
        noticed = 0
        for i in range(len(good)):
            with open(copy, "wb") as f:
                f.write(good[:i] + bytes([good[i] ^ (1 << random.randrange(7))]) + good[i + 1:])
            try:
                self.assertEqual((opened.list(), opened.secret("main")), ([MAIN], SECRET), i)
                self.assertEqual(vault.unlock(copy, "pässword"), self.key)
            except KeysError as e:
                noticed += 1
                self.assertNotIn(SECRET[:8], str(e))
        self.assertGreater(noticed, len(good) // 3)

    def test_cut_short(self):
        self.vault.put(MAIN, SECRET)
        with open(self.path, "rb") as f:
            good = f.read()
        for length in range(0, len(good) - 1, 7):
            with open(self.path, "wb") as f:
                f.write(good[:length])
            with self.assertRaises(KeysError):
                self.vault.list()

    def test_parts_cant_change_places(self):
        self.fill()
        good = by_hand(self.path)
        a, b = good["secrets"]

        def fails(change):
            doc = json.loads(json.dumps(good))
            change(doc)
            write(self.path, doc)
            with self.assertRaises(vault.Damaged):
                self.vault.list()
                self.vault.secret("main")
                self.vault.secret("judge")

        fails(lambda d: d["secrets"].update({a: good["secrets"][b], b: good["secrets"][a]}))
        fails(lambda d: d["secrets"].pop(a))
        write(self.path, good)
        self.vault.put(MAIN, "newer")
        newer = by_hand(self.path)
        write(self.path, dict(newer, index=good["index"]))  # an older list
        with self.assertRaisesRegex(vault.Damaged, "missing"):
            self.vault.secret("main")
        other = os.path.join(self.tmp, "other")
        vault.create(other, "pässword", self.code, **FAST)
        forged = dict(good, slots=by_hand(other)["slots"])  # another vault's password
        write(self.path, dict(forged, check=vault._digest(forged)))
        with self.assertRaises(vault.WrongPassword):
            vault.unlock(self.path, "pässword")

    def test_nonsense_is_refused(self):
        self.fill()
        good = by_hand(self.path)
        slot = good["slots"]["password"]
        for change in ({"mem": 1 << 40}, {"ops": 10 ** 9}, {"mem": True}, {"ops": "3"}, {"mem": -1}, {"salt": "AA=="}):
            write(self.path, dict(good, slots={"password": dict(slot, **change)}))
            start = time.monotonic()
            with self.assertRaises(vault.VaultError):
                vault.unlock(self.path, "pässword")
            self.assertLess(time.monotonic() - start, 1)
        for doc in ("", "[]", "{}", "[" * 100000, dict(good, slots=[]), dict(good, secrets=[]),
                    dict(good, id=3), dict(good, index=None), {"keys-vault": "1"}, {"keys-vault": True}):
            write(self.path, doc)
            with self.assertRaises(vault.VaultError):
                self.vault.list()
        write(self.path, dict(good, **{"keys-vault": 2}))
        for use in (self.vault.list, lambda: self.vault.put(MAIN, SECRET), lambda: vault.unlock(self.path, "x")):
            with self.assertRaisesRegex(KeysError, "Update keys"):
                use()
        self.assertEqual(by_hand(self.path)["keys-vault"], 2)  # and left alone

    # -- saving

    def test_the_backup_is_a_file_of_its_own(self):
        def apart():
            self.assertNotEqual(os.stat(self.path).st_ino, os.stat(self.path + ".bak").st_ino)
            self.assertEqual({os.stat(self.path + e).st_nlink for e in ("", ".bak")}, {1})
        self.fill()
        apart()
        self.vault.set_password("new", CODE2, **FAST)
        apart()
        write(self.path, "ruined")
        vault.restore(self.path, self.vault.key)
        apart()

    def test_a_password_change_stopped_anywhere(self):
        """One of the two passwords opens it, and the backup never the old
        one once the new one is in place."""
        for error in (OSError(5, "I/O error"), KeyboardInterrupt()):
            for step in ("fsync", "link", "replace", "unlink", "open", "listdir"):
                for nth in range(5):
                    path = os.path.join(self.tmp, "%s-%s-%d" % (type(error).__name__, step, nth), "vault")
                    opened = vault.Vault(path, vault.create(path, "old", self.code, **FAST))
                    opened.put(MAIN, SECRET)
                    opened.put({"name": "judge"}, OTHER)
                    real, calls, said = getattr(os, step), [], None

                    def fail(*args, **kwargs):
                        calls.append(1)
                        if len(calls) == nth + 1:
                            raise error
                        return real(*args, **kwargs)
                    with mock.patch.object(os, step, fail):
                        try:
                            opened.set_password("new", CODE2, **FAST)
                        except (KeysError, KeyboardInterrupt) as e:
                            said = e
                    try:
                        key, changed = vault.unlock(path, "new"), True
                    except vault.WrongPassword:
                        key, changed = vault.unlock(path, "old"), False
                    if isinstance(said, KeysError):  # and what it said is true
                        self.assertEqual(isinstance(said, vault.SavedAnyway), changed, path)
                    if not isinstance(said, KeyboardInterrupt):
                        self.assertEqual(opened.key, key, path)
                    self.assertEqual(vault.Vault(path, key).secret("main"), SECRET, path)
                    backup = vault.unlock(path + ".bak", "new") if changed else None  # there's always one
                    if changed:
                        self.assertEqual(backup, key, path)
                    else:
                        vault._parse(vault._read(path + ".bak"))

    def test_created_but_the_disk_failed_after(self):
        path = os.path.join(self.tmp, "other", "vault")
        with mock.patch.object(vault, "_sync_folder", side_effect=OSError(5, "I/O error")), \
                self.assertRaises(vault.SavedAnyway):
            vault.create(path, "pw", self.code, **FAST)
        self.assertEqual(vault.unlock(path, "pw"), vault.unlock_with_code(path, self.code))

    def test_the_version_before_is_kept(self):
        self.fill()
        before = vault.Vault(self.path + ".bak", self.key)
        self.assertEqual([a["name"] for a in before.list()], ["main"])
        write(self.path, "ruined")
        with self.assertRaisesRegex(KeysError, "keys repair"):
            self.vault.list()
        vault.restore(self.path, self.key)
        self.assertEqual(self.vault.secret("main"), SECRET)
        with open(self.path + ".damaged-1") as f:
            self.assertEqual(f.read(), "ruined")
        self.vault.put(MAIN, "newer")
        with self.assertRaisesRegex(KeysError, "isn't damaged"):
            vault.restore(self.path, self.key)
        self.assertEqual(self.vault.secret("main"), "newer")
        os.chmod(self.path, 0)  # can't be read at all: kept, and replaced
        self.assertTrue(vault.restore(self.path, self.key).endswith(".damaged-2"))
        self.assertEqual(self.vault.secret("main"), SECRET)
        os.unlink(self.path)
        self.assertIsNone(vault.restore(self.path, self.key))
        write(self.path + ".bak", "ruined too")
        with self.assertRaises(KeysError):
            vault.restore(self.path, self.key)
        os.unlink(self.path + ".bak")
        with self.assertRaisesRegex(KeysError, "no vault.bak"):
            vault.restore(self.path, self.key)
        self.assertEqual(self.vault.secret("main"), SECRET)

    def test_stopped_before_any_step(self):
        """Every call a save makes to the system, failing or never returning."""
        self.fill()
        steps = ["listdir", "fsync", "posix_fadvise", "link", "replace", "unlink", "open"]
        for error in (OSError(28, "No space left on device"), KeyboardInterrupt()):
            for step in steps:
                for nth in range(3):
                    real, calls = getattr(os, step), []

                    def fail(*args, **kwargs):
                        calls.append(1)
                        if len(calls) == nth + 1:
                            raise error
                        return real(*args, **kwargs)
                    value = "%s %d %s" % (step, nth, type(error).__name__)
                    with mock.patch.object(os, step, fail), contextlib.suppress(KeysError, OSError, KeyboardInterrupt):
                        self.vault.put(MAIN, value)
                    self.assertIn(self.vault.secret("main"), (SECRET, value), value)
                    self.assertEqual(self.vault.secret("judge"), OTHER, value)
                    self.vault.put(MAIN, SECRET)  # and the next save works
                    self.assertEqual(self.files(), ["vault", "vault.bak", "vault.lock"], value)

    def test_a_full_disk(self):
        self.fill()
        with open(self.path, "rb") as f:
            before = f.read()
        limit = resource.getrlimit(resource.RLIMIT_FSIZE)
        ignored = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (len(before) // 2, limit[1]))  # real writes, really failing
            with self.assertRaisesRegex(KeysError, "It is as it was"):
                self.vault.put({"name": "more"}, "x" * 100)
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limit)
            signal.signal(signal.SIGXFSZ, ignored)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.files(), ["vault", "vault.bak", "vault.lock"])

    def child(self, code):
        return subprocess.Popen([sys.executable, "-c", "import sys; sys.path.insert(0, %r)\n"
                                 "from keyslib.vault import Vault\nv = Vault(%r, bytes.fromhex(%r))\n%s"
                                 % (str(ROOT), self.path, self.key.hex(), code)], stdout=subprocess.PIPE, text=True)

    def test_killed_while_saving(self):
        self.vault.put({"name": "steady"}, SECRET)
        for _ in range(25):
            p = self.child("i = 0\nwhile True:\n i += 1\n v.put({'name': 'k'}, 'value %d' % i)\n print(i, flush=True)")
            p.stdout.readline()
            time.sleep(random.uniform(0, 0.02))
            p.kill()
            saved = [int(n) for n in p.stdout.read().split()] or [1]
            p.stdout.close()
            p.wait()
            # What it said was saved is there, or the one it was saving.
            self.assertIn(self.vault.secret("k"), ("value %d" % saved[-1], "value %d" % (saved[-1] + 1)))
            self.assertEqual(self.vault.secret("steady"), SECRET)
        self.vault.put({"name": "after"}, "x")
        self.assertEqual(self.files(), ["vault", "vault.bak", "vault.lock"])

    def test_several_at_once(self):
        writers = [self.child("for i in range(20): v.put({'name': 'w%d-%%d' %% i}, 'value %d %%d' %% i)" % (w, w))
                   for w in range(5)]
        while any(p.poll() is None for p in writers):
            for attrs in self.vault.list():  # a reader never sees half a save
                self.vault.secret(attrs["name"])
        for p in writers:
            p.stdout.close()
            self.assertEqual(p.returncode, 0)
        self.assertEqual({a["name"]: self.vault.secret(a["name"]) for a in self.vault.list()},
                         {"w%d-%d" % (w, i): "value %d %d" % (w, i) for w in range(5) for i in range(20)})

    def test_a_link_to_the_vault_stays_one(self):
        link = os.path.join(self.tmp, "link")
        os.symlink(self.path, link)
        vault.Vault(link, self.key).put(MAIN, SECRET)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(self.vault.secret("main"), SECRET)

    def test_a_vault_from_the_first_version_still_opens(self):
        path = os.path.join(self.tmp, "v1")
        shutil.copy(ROOT / "tests" / "vault-v1.json", path)
        key = vault.unlock(path, "a fake password")
        self.assertEqual(vault.unlock_with_code(path, "00000-11111-22222-33333-44444-5"), key)
        opened = vault.Vault(path, key)
        self.assertEqual(opened.list(), [MAIN])
        self.assertEqual(opened.secret("main"), SECRET)
        self.assertTrue(opened.sound)
        self.assertEqual(opened.saves(), 0)
        opened.put({"name": "more"}, OTHER)
        self.assertEqual((opened.saves(), opened.sound), (1, True))


if __name__ == "__main__":
    unittest.main()
