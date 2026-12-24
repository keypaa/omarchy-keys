"""keyslib.model: masking, validation, expiry, env var names, project tags."""

import datetime as dt
import json
import unittest

from helpers import ROOT, SECRET, model


class MaskTest(unittest.TestCase):
    def test_prefix_and_tail(self):
        self.assertEqual(model.mask(SECRET), "sk-…a3f2")
        self.assertEqual(model.mask("hf_abcdefghijklmnop9k2c"), "hf_…9k2c")

    def test_no_prefix(self):
        self.assertEqual(model.mask("AIzaSyD0123456789abcdWXYZ"), "…WXYZ")

    def test_short_secret_reveals_nothing(self):
        self.assertEqual(model.mask("abcd1234"), "••••")


class ValidationTest(unittest.TestCase):
    def test_names(self):
        model.validate_name("openrouter-main")
        for bad in ["", "-x", "a b", "a;rm", "x" * 65, "$(id)"]:
            with self.assertRaises(model.KeysError):
                model.validate_name(bad)

    def test_vars(self):
        model.validate_var("HF_TOKEN")
        model.validate_var("_private")
        for bad in ["", "1ABC", "A-B", "A B", "A$"]:
            with self.assertRaises(model.KeysError):
                model.validate_var(bad)

    def test_dates_and_expiry(self):
        self.assertEqual(model.validate_expiry("2027-01-31"), "2027-01-31")
        with self.assertRaises(model.KeysError):
            model.validate_expiry("31/01/2027")
        today = dt.date(2026, 12, 12)
        self.assertEqual(model.expiry_state("", today), "")
        self.assertEqual(model.expiry_state("2026-12-11", today), "expired")
        self.assertEqual(model.expiry_state("2026-12-20", today), "soon")
        self.assertEqual(model.expiry_state("2027-06-01", today), "ok")
        self.assertEqual(model.expiry_state("garbage", today), "")


class ProjectsTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(model.parse_projects("inkling, Detector,inkling,,"), ["Detector", "inkling"])
        self.assertEqual(model.parse_projects(""), [])
        with self.assertRaises(model.KeysError):
            model.parse_projects("ok,not ok")

    def test_lenient_parse_skips_v1_values(self):
        # v1.0 allowed spaces and slashes in its single project field.
        self.assertEqual(model.parse_projects("my project,ok", strict=False), ["ok"])


class DefaultVarTest(unittest.TestCase):
    def test_known_providers(self):
        self.assertEqual(model.default_var("OpenRouter"), "OPENROUTER_API_KEY")
        self.assertEqual(model.default_var("Hugging Face"), "HF_TOKEN")
        self.assertEqual(model.default_var("x.ai"), "XAI_API_KEY")
        self.assertEqual(model.default_var("Together AI"), "TOGETHER_API_KEY")

    def test_unknown_provider(self):
        self.assertEqual(model.default_var("Acme Cloud"), "ACME_CLOUD_API_KEY")
        self.assertEqual(model.default_var("42labs"), "_42LABS_API_KEY")
        self.assertEqual(model.default_var(""), "API_KEY")
        model.validate_var(model.default_var("weird/../name"))

    def test_table_values_are_valid(self):
        for var in model.PROVIDER_VARS.values():
            model.validate_var(var)


class EntryTest(unittest.TestCase):
    def test_v1_item_gets_derived_fields(self):
        e = model.entry({"name": "a", "provider": "OpenAI", "project": "inkling",
                         "created": "2026-12-12", "hint": "sk-…0000"})
        self.assertEqual(e["var"], "OPENAI_API_KEY")
        self.assertFalse(e["var_explicit"])
        self.assertEqual(e["projects"], ["inkling"])
        self.assertEqual(e["expires"], "")

    def test_explicit_var_wins(self):
        e = model.entry({"name": "a", "provider": "OpenAI", "var": "LLM_KEY"})
        self.assertEqual(e["var"], "LLM_KEY")
        self.assertTrue(e["var_explicit"])


class VersionTest(unittest.TestCase):
    def test_manifest_matches_cli(self):
        manifest = json.loads((ROOT / "manifest.json").read_text())
        self.assertEqual(manifest["version"], model.VERSION)




class RepoShapeTest(unittest.TestCase):
    def test_no_symlinks_in_the_plugin_folder(self):
        # The checkout is the Omarchy plugin folder, and Omarchy refuses one
        # that holds a symlink.
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        links = []
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
            links += [os.path.join(folder, n) for n in dirs + files if os.path.islink(os.path.join(folder, n))]
        self.assertEqual(links, [])

if __name__ == "__main__":
    unittest.main()
