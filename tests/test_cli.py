"""The `keys` commands, against an in-memory keyring (no D-Bus, no clipboard)."""

import json
import unittest
from unittest import mock

from helpers import SECRET, FakeStore, add, model, run


class AddListTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()

    def test_add_and_list_never_print_the_secret(self):
        r = add(self.store, "openrouter", "OpenRouter", "--project", "inkling,detector", "--expires", "2027-12-31")
        self.assertIn("sk-…a3f2", r.out)
        self.assertIn("OPENROUTER_API_KEY", r.out)
        self.assertNotIn(SECRET, r.out + r.err)

        r = run(self.store, "list")
        self.assertIn("openrouter", r.out)
        self.assertIn("detector, inkling", r.out)
        self.assertNotIn(SECRET, r.out)

        data = json.loads(run(self.store, "list", "--json").out)
        self.assertEqual(data[0]["name"], "openrouter")
        self.assertEqual(data[0]["projects"], ["detector", "inkling"])
        self.assertEqual(data[0]["var"], "OPENROUTER_API_KEY")
        self.assertNotIn("var_explicit", data[0])
        self.assertEqual(self.store.secret_reads, [])  # listing never decrypts

    def test_explicit_var_is_stored_and_derived_is_not(self):
        add(self.store, "a", "OpenAI")
        add(self.store, "b", "OpenAI", "--var", "LLM_KEY")
        self.assertNotIn("var", self.store.items["a"][0])
        self.assertEqual(self.store.items["b"][0]["var"], "LLM_KEY")

    def test_add_refuses_duplicate_without_force(self):
        add(self.store, "hf", "HF")
        r = run(self.store, "add", "hf", "--provider", "HF")
        self.assertEqual(r.code, 1)
        self.assertIn("already exists", r.err)
        r = run(self.store, "add", "hf", "--provider", "HF", "--force")
        self.assertEqual(r.code, 0)
        self.assertIn("Replaced", r.out)

    def test_names_that_differ_only_in_case_are_one_name(self):
        add(self.store, "openai", "OpenAI")
        for extra in ((), ("--force",)):
            r = run(self.store, "add", "OpenAI", "--provider", "OpenAI", *extra)
            self.assertEqual(r.code, 1)
            self.assertIn("'openai' already exists", r.err)
        self.assertEqual(len(self.store.items), 1)
        add(self.store, "other", "OpenAI")
        r = run(self.store, "edit", "other", "--rename", "OPENAI")
        self.assertEqual(r.code, 1)
        self.assertIn("'openai' already exists", r.err)
        # A key may change its own case.
        self.assertEqual(run(self.store, "edit", "openai", "--rename", "OpenAI").code, 0)

    def test_add_rejects_bad_input_before_reading_the_secret(self):
        self.assertEqual(run(self.store, "add", "x", "--provider", "P", stdin="\n").code, 1)
        self.assertEqual(run(self.store, "add", "x", "--provider", "P", stdin="sk-abc def\n").code, 1)
        self.assertEqual(run(self.store, "add", "x", "--provider", "P", "--var", "1BAD").code, 1)
        self.assertEqual(run(self.store, "add", "x", "--provider", "P", "--project", "a b").code, 1)
        self.assertEqual(self.store.items, {})

    def test_list_filters_by_project_tag(self):
        add(self.store, "a", "P", "--project", "one,shared")
        add(self.store, "b", "P", "--project", "two,shared")
        names = lambda p: [e["name"] for e in json.loads(run(self.store, "list", "--json", "--project", p).out)]
        self.assertEqual(names("two"), ["b"])
        self.assertEqual(names("shared"), ["a", "b"])
        self.assertIn("No keys in project", run(self.store, "list", "--project", "none").out)

    def test_version(self):
        r = run(self.store, "--version")
        self.assertEqual(r.code, 0)
        self.assertIn(model.VERSION, r.out)


class EditTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        add(self.store, "or", "OpenRouter", "--project", "inkling")

    def attrs(self, name="or"):
        return self.store.items[name][0]

    def test_projects(self):
        run(self.store, "edit", "or", "--add-project", "detector", "--add-project", "x")
        self.assertEqual(self.attrs()["project"], "detector,inkling,x")
        run(self.store, "edit", "or", "--remove-project", "x")
        self.assertEqual(self.attrs()["project"], "detector,inkling")
        run(self.store, "edit", "or", "--project", "")
        self.assertNotIn("project", self.attrs())

    def test_var_explicit_then_auto(self):
        run(self.store, "edit", "or", "--var", "LLM_KEY")
        self.assertEqual(self.attrs()["var"], "LLM_KEY")
        r = run(self.store, "edit", "or", "--var", "auto")
        self.assertIn("OPENROUTER_API_KEY", r.out)
        self.assertNotIn("var", self.attrs())

    def test_provider_change_moves_a_derived_var(self):
        run(self.store, "edit", "or", "--provider", "OpenAI")
        data = json.loads(run(self.store, "list", "--json").out)
        self.assertEqual(data[0]["var"], "OPENAI_API_KEY")

    def test_expiry(self):
        run(self.store, "edit", "or", "--expires", "2027-01-01")
        self.assertEqual(self.attrs()["expires"], "2027-01-01")
        run(self.store, "edit", "or", "--no-expiry")
        self.assertNotIn("expires", self.attrs())

    def test_rename_keeps_the_secret_without_reading_it(self):
        r = run(self.store, "edit", "or", "--rename", "openrouter")
        self.assertEqual(r.code, 0)
        self.assertNotIn("or", self.store.items)
        self.assertEqual(self.store.items["openrouter"][1], SECRET)
        self.assertEqual(self.store.secret_reads, [])

    def test_rename_collision_and_errors(self):
        add(self.store, "other", "P")
        self.assertEqual(run(self.store, "edit", "or", "--rename", "other").code, 1)
        self.assertEqual(run(self.store, "edit", "missing", "--var", "X").code, 1)
        self.assertEqual(run(self.store, "edit", "or").code, 1)  # nothing to change
        self.assertNotEqual(run(self.store, "edit", "or", "--expires", "2027-01-01", "--no-expiry").code, 0)


class RemoveCopyTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        add(self.store, "a", "P")

    def test_rm_needs_yes_when_not_interactive(self):
        self.assertEqual(run(self.store, "rm", "a").code, 1)
        self.assertEqual(run(self.store, "rm", "a", "--yes").code, 0)
        self.assertEqual(self.store.items, {})

    def test_copy_hands_secret_over_a_pipe(self):
        holder = mock.MagicMock()
        with mock.patch("subprocess.Popen", return_value=holder) as popen, \
                mock.patch("keyslib.clipboard.shutil.which", return_value="/usr/bin/wl-copy"), \
                mock.patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-1"}):
            r = run(self.store, "copy", "a", "--timeout", "30")
        self.assertEqual(r.code, 0)
        argv = popen.call_args[0][0]
        self.assertNotIn(SECRET, " ".join(argv))  # never on argv
        self.assertEqual(argv[-2:], ["_hold", "30"])
        self.assertTrue(argv[2].endswith("bin/keys"))
        holder.stdin.write.assert_called_once_with(SECRET.encode())
        self.assertNotIn(SECRET, r.out)

    def test_copy_unknown_key(self):
        self.assertEqual(run(self.store, "copy", "nope").code, 1)


if __name__ == "__main__":
    unittest.main()
