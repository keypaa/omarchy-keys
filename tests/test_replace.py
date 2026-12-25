"""v3.1: replacing a key keeps what it's for; checks record a provider's expiry."""

import json
import unittest
from unittest import mock

from helpers import FakeStore, add, run

from keyslib import cmd_health
from test_health import answer

OR_OLD = "sk-or-v1-" + "a1" * 32
OR_NEW = "sk-or-v1-" + "b2" * 32


class ReplaceTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        add(self.store, "openrouter", "OpenRouter", "--project", "inkling,detector",
            "--var", "JUDGE_API_KEY", "--expires", "2027-01-31", secret=OR_OLD)

    def test_force_keeps_provider_projects_and_variable(self):
        r = run(self.store, "add", "openrouter", "--force", stdin=OR_NEW + "\n")
        self.assertEqual(r.code, 0, r.err)
        attrs = self.store.get("openrouter")
        self.assertEqual(self.store.secret("openrouter"), OR_NEW)
        self.assertEqual((attrs["provider"], attrs["project"], attrs["var"]),
                         ("OpenRouter", "detector,inkling", "JUDGE_API_KEY"))
        self.assertNotIn("expires", attrs)  # the old secret's date
        self.assertIn("expiry (2027-01-31) was cleared", r.out)

    def test_flags_still_win(self):
        run(self.store, "add", "openrouter", "--force", "--project", "", "--var", "OPENROUTER_API_KEY",
            "--expires", "2027-06-30", stdin=OR_NEW + "\n")
        attrs = self.store.get("openrouter")
        self.assertNotIn("project", attrs)
        self.assertEqual((attrs["var"], attrs["expires"]), ("OPENROUTER_API_KEY", "2027-06-30"))

    def test_a_key_from_another_provider_is_kept_under_the_old_one_with_a_warning(self):
        r = run(self.store, "add", "openrouter", "--force", stdin="gsk_" + "x" * 40 + "\n")
        self.assertEqual(self.store.get("openrouter")["provider"], "OpenRouter")
        self.assertIn("looks like Groq", r.err)
        self.assertNotIn("gsk_x", r.out + r.err)

    def test_a_new_key_is_unchanged(self):
        r = run(self.store, "add", stdin="hf_" + "y" * 30 + "\n")
        self.assertEqual(r.code, 0, r.err)
        self.assertEqual(self.store.get("huggingface")["provider"], "HuggingFace")


class CheckRecordsExpiryTest(unittest.TestCase):
    def test_github_expiry_is_recorded(self):
        store = FakeStore()
        add(store, "gh", "GitHub", secret="github_pat_" + "z" * 40)
        connect = answer(200, b'{"login": "octo"}', [("GitHub-Authentication-Token-Expiration", "2027-02-01 00:00:00 UTC")])
        with mock.patch.object(cmd_health.checks, "_connection", connect):
            r = run(store, "check", "gh")
        self.assertEqual(store.get("gh")["expires"], "2027-02-01")
        self.assertIn("recorded", r.out)
        listed = json.loads(run(store, "list", "--json").out)[0]
        self.assertTrue(listed["checkable"])
        self.assertEqual(listed["expires"], "2027-02-01")

    def test_unknown_provider_is_not_checkable(self):
        store = FakeStore()
        add(store, "modal", "Modal", secret="e" * 32)
        self.assertFalse(json.loads(run(store, "list", "--json").out)[0]["checkable"])


if __name__ == "__main__":
    unittest.main()
