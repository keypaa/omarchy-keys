"""v2.3: provider detection, zero-argument add, --from-clipboard, vars, projects, init."""

import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import SECRET, FakeStore, add, cli, run

from keyslib import detect, model, sysclip
from keyslib.model import KeysError

HF = "hf_abcdefghijklmnopqrstuv9k2c"


class DetectTest(unittest.TestCase):
    def test_prefixes(self):
        cases = {
            SECRET: "OpenRouter",
            "sk-ant-api03-abcdefghijklmnop": "Anthropic",
            "sk-proj-abcdefghijklmnop": "OpenAI",
            HF: "HuggingFace",
            "gsk_abcdefghijklmnopqrst": "Groq",
            "AIzaSyA0123456789abcdefghijklmnopqrstu": "Gemini",
            "github_pat_11ABCDEFG0123456789": "GitHub",
            "kilo_pat_abcdefghijklmnop": "Kilo",
            "kilo_bot_abcdefghijklmnop": "Kilo",
            "apify_api_" + "a1B2" * 9: "Apify",
            "vck_" + "a1B2" * 9: "Vercel-AI-Gateway",
            "key_" + "a1b2" * 32: "Runway",
            "patAbCdEfGhIjKlMn." + "a1" * 32: "Airtable",
            "AbCdEfGhIjKlMn.atlasv1." + "a1B2" * 16: "Terraform",
            "dp.pt." + "a1B2" * 10: "Doppler",
            "npm_" + "a1B2" * 9: "npm",
            "sntryu_" + "a1" * 32: "Sentry",
        }
        for secret, provider in cases.items():
            self.assertEqual(detect.provider_for(secret), provider, secret[:8])

    def test_ambiguous_prefixes_identify_nothing(self):
        self.assertIsNone(detect.provider_for("sk-0123456789abcdefghijklmn"))  # OpenAI legacy? DeepSeek?
        self.assertIsNone(detect.provider_for("0123456789abcdef0123"))

    def test_key_names_are_not_keys(self):
        for name in ("npm_publish_token_2026", "key_for_the_2nd_account", "patreon-2026-token", "rnd_team_key_2"):
            self.assertFalse(detect.looks_like_secret(name), name)

    def test_looks_like_key(self):
        self.assertTrue(detect.looks_like_key(SECRET))
        for text in ["", "short", "two words here and more", "x" * 600, "clé-avec-accent-très-longue"]:
            self.assertFalse(detect.looks_like_key(text), text[:10])

    def test_suggest_name(self):
        self.assertEqual(detect.suggest_name("OpenRouter", set()), "openrouter")
        self.assertEqual(detect.suggest_name("OpenRouter", {"openrouter", "openrouter-2"}), "openrouter-3")
        self.assertEqual(detect.suggest_name("x.ai", set()), "x-ai")
        self.assertEqual(detect.suggest_name("OpenRouter", {"OpenRouter"}), "openrouter-2")
        model.validate_name(detect.suggest_name("!!!", set()))


class AddTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()

    def test_no_arguments_needed_for_a_recognisable_key(self):
        r = run(self.store, "add")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("Added openrouter: OpenRouter (recognised from the key)", r.out)
        self.assertEqual(self.store.items["openrouter"][0]["provider"], "OpenRouter")
        r = run(self.store, "add")
        self.assertIn("Added openrouter-2", r.out)

    def test_explicit_provider_wins(self):
        run(self.store, "add", "--provider", "Proxy")
        self.assertEqual(self.store.items["proxy"][0]["provider"], "Proxy")

    def test_unrecognised_key_needs_a_provider_when_not_interactive(self):
        r = run(self.store, "add", stdin="sk-0123456789abcdefghijklmn\n")
        self.assertEqual(r.code, 1)
        self.assertIn("pass --provider", r.err)
        self.assertEqual(self.store.items, {})

    def test_existing_name_is_refused_before_reading_the_secret(self):
        add(self.store, "a", "P")
        r = run(self.store, "add", "a", stdin="")
        self.assertIn("already exists", r.err)

    def test_from_clipboard_clears_it_and_warns_about_history(self):
        with mock.patch.object(sysclip, "read", return_value=SECRET), \
                mock.patch.object(sysclip, "scrub", return_value=(1, "restored")) as scrub:
            r = run(self.store, "add", "--from-clipboard", "--project", "inkling", stdin="")
        self.assertEqual(r.code, 0, r.err)
        self.assertEqual(self.store.items["openrouter"][1], SECRET)
        scrub.assert_called_once_with(SECRET)
        self.assertIn("Removed it from Omarchy's clipboard history", r.out)
        self.assertIn("what you copied before the key", r.out)
        self.assertEqual(r.err, "")
        self.assertNotIn(SECRET, r.out + r.err)

    def test_from_clipboard_without_omarchy_falls_back_to_advice(self):
        with mock.patch.object(sysclip, "read", return_value=SECRET), \
                mock.patch.object(sysclip, "scrub", return_value=(None, "cleared")), \
                mock.patch.object(sysclip, "in_history", return_value=True):
            r = run(self.store, "add", "-c", stdin="")
        self.assertIn("Emptied the clipboard", r.out)
        self.assertIn("Super+Ctrl+V", r.err)

    def test_from_clipboard_rejects_non_keys(self):
        with mock.patch.object(sysclip, "read", return_value="hello world, not a key"):
            r = run(self.store, "add", "--from-clipboard")
        self.assertEqual(r.code, 1)
        self.assertIn("doesn't look like an API key", r.err)

    def test_expect_hint_guards_against_a_changed_clipboard(self):
        with mock.patch.object(sysclip, "read", return_value=SECRET), \
                mock.patch.object(sysclip, "scrub", return_value=(0, "untouched")):
            self.assertEqual(run(self.store, "add", "-c", "--expect-hint", "hf_…0000").code, 1)
            self.assertEqual(self.store.items, {})
            self.assertEqual(run(self.store, "add", "-c", "--expect-hint", "sk-…a3f2").code, 0)


class HistoryTest(unittest.TestCase):
    def test_in_history(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump([{"type": "image", "path": "/x.png"}, {"type": "text", "text": SECRET + "\n"}], f)
        try:
            self.assertTrue(sysclip.in_history(SECRET, f.name))
            self.assertFalse(sysclip.in_history(HF, f.name))
            self.assertFalse(sysclip.in_history(SECRET, "/nonexistent.json"))
        finally:
            os.unlink(f.name)


def store_with_keys():
    store = FakeStore()
    add(store, "openrouter", "OpenRouter", "--project", "inkling,detector")
    add(store, "hf-main", "HuggingFace", "--project", "inkling", secret=HF)
    add(store, "openai", "OpenAI")
    return store


class InRepo(unittest.TestCase):
    """Each test runs in a fresh git repo named `inkling`."""

    def setUp(self):
        self.store = store_with_keys()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(os.path.realpath(self.tmp.name), "inkling")
        os.makedirs(os.path.join(self.root, "src"))
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.cwd = os.getcwd()
        os.chdir(os.path.join(self.root, "src"))

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def keys_file(self):
        with open(os.path.join(self.root, ".keys")) as f:
            return f.read()


class VarsTest(InRepo):
    def test_without_keys_file_lists_every_key(self):
        r = run(self.store, "vars")
        self.assertIn("From all keys", r.out)
        self.assertIn("OPENAI_API_KEY", r.out)
        self.assertIn("[detector, inkling]", r.out)
        self.assertIn("keys init --key", r.out)
        self.assertEqual(self.store.secret_reads, [])

    def test_json_from_keys_file_with_missing(self):
        with open(os.path.join(self.root, ".keys"), "w") as f:
            f.write("LLM=openrouter\nGONE=deleted-key\n")
        data = json.loads(run(self.store, "vars", "--json").out)
        self.assertEqual(data["source"], "../.keys")
        self.assertEqual([(v["var"], v["key"]) for v in data["vars"]], [("LLM", "openrouter")])
        self.assertEqual(data["missing"], [{"var": "GONE", "key": "deleted-key"}])
        self.assertNotIn(SECRET, json.dumps(data))

    def test_project(self):
        r = run(self.store, "vars", "inkling")
        self.assertIn("From project inkling", r.out)
        self.assertIn("HF_TOKEN", r.out)
        self.assertNotIn("OPENAI_API_KEY", r.out)


class ProjectsTest(InRepo):
    def test_projects(self):
        data = json.loads(run(self.store, "projects", "--json").out)
        self.assertEqual(data, [
            {"project": "detector", "keys": ["openrouter"], "vars": ["OPENROUTER_API_KEY"]},
            {"project": "inkling", "keys": ["hf-main", "openrouter"], "vars": ["HF_TOKEN", "OPENROUTER_API_KEY"]},
        ])
        self.assertIn("inkling", run(self.store, "projects").out)


class InitTest(InRepo):
    def test_guesses_the_project_from_the_repo_name_and_writes_at_the_root(self):
        r = run(self.store, "init")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("Using project 'inkling', named like this folder", r.out)
        self.assertIn("HF_TOKEN=hf-main\nOPENROUTER_API_KEY=openrouter\n", self.keys_file())

    def test_no_guess_explains_both_ways(self):
        os.rename(self.root, self.root + "-other")
        os.chdir(self.root + "-other")
        r = run(self.store, "init")
        self.assertEqual(r.code, 1)
        self.assertIn("projects: detector, inkling", r.err)
        self.assertIn("keys init --key NAME", r.err)

    def test_explicit_keys_and_custom_variables(self):
        r = run(self.store, "init", "--key", "openai", "--key", "openrouter=JUDGE_API_KEY")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("OPENAI_API_KEY=openai\nJUDGE_API_KEY=openrouter\n", self.keys_file())

    def test_adds_to_an_existing_file(self):
        run(self.store, "init", "--key", "openai")
        r = run(self.store, "init", "--key", "hf-main")
        self.assertIn("Added to ../.keys: HF_TOKEN=hf-main", r.out)
        self.assertTrue(self.keys_file().endswith("OPENAI_API_KEY=openai\nHF_TOKEN=hf-main\n"))

    def test_never_silently_rebinds(self):
        run(self.store, "init", "--key", "openrouter=LLM")
        r = run(self.store, "init", "--key", "openai=LLM")
        self.assertEqual(r.code, 1)
        self.assertIn("already binds LLM to openrouter", r.err)

    def test_unknown_key(self):
        self.assertIn("no key named", run(self.store, "init", "--key", "nope").err)


class SniffTest(unittest.TestCase):
    def test_sniff_reports_shape_not_secret(self):
        with mock.patch.object(sysclip, "read", return_value=SECRET), \
                mock.patch("keyslib.store.KeyringStore", side_effect=KeysError("no keyring")):
            r = run(None, "_sniff")
        data = json.loads(r.out)
        self.assertEqual(data, {"ok": True, "provider": "OpenRouter", "hint": "sk-…a3f2",
                                "name": "openrouter", "var": "OPENROUTER_API_KEY"})
        self.assertNotIn(SECRET, r.out)

    def test_sniff_empty(self):
        with mock.patch.object(sysclip, "read", return_value=""):
            self.assertEqual(json.loads(run(None, "_sniff").out)["reason"], "empty")

    def test_sniff_not_a_key(self):
        with mock.patch.object(sysclip, "read", return_value="just some text"):
            self.assertEqual(json.loads(run(None, "_sniff").out)["reason"], "not-a-key")


if __name__ == "__main__":
    unittest.main()
