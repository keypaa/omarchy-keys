"""The panel's catalogs: every language has every string, with its placeholders,
and (on Omarchy) the plural forms Omarchy's rules ask for."""

import glob
import json
import os
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLURAL_JS = "/usr/share/omarchy/shell/Commons/Plural.js"
KEEP = ("%1", "%2", "Ctrl+V", "Ctrl+T", "Ctrl+E", "Ctrl+G", "Super+Ctrl+V", "keys add -c", "keys doctor")


def catalogs():
    for path in sorted(glob.glob(os.path.join(ROOT, "i18n", "*.json"))):
        with open(path, encoding="utf-8") as f:
            yield os.path.basename(path)[:-5], json.load(f)


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.en = dict(catalogs())["en"]

    def test_same_strings_and_placeholders(self):
        for code, d in catalogs():
            self.assertEqual(set(d), set(self.en), code)
            for key, ref in self.en.items():
                ref_text = next(iter(ref.values())) if isinstance(ref, dict) else ref
                self.assertEqual(isinstance(d[key], dict), isinstance(ref, dict), (code, key))
                for text in (d[key].values() if isinstance(d[key], dict) else [d[key]]):
                    self.assertIsInstance(text, str, (code, key))
                    for token in KEEP:
                        self.assertEqual(text.count(token), ref_text.count(token), (code, key, token))

    def test_every_string_is_used_by_the_panel(self):
        import re
        used = set()
        for name in ("Panel.qml", "PasswordWindow.qml"):
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                used |= set(re.findall(r'(?:strings\.tn?|\bfail)\("([A-Za-z0-9]+)"', f.read()))
        self.assertEqual(used, set(self.en))

    @unittest.skipUnless(os.path.exists(PLURAL_JS) and shutil.which("node"), "needs Omarchy's Plural.js and node")
    def test_plural_categories_match_omarchy(self):
        script = r'''
const fs = require("fs")
const src = fs.readFileSync(process.argv[1], "utf8").replace(/^\.pragma.*$/m, "")
const category = new Function(src + "; return category")()
const ns = [0, 1, 2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 19, 20, 21, 22, 25, 100, 101, 102, 111, 1000000, 2000000]
const out = {}
for (const code of process.argv.slice(2)) out[code] = [...new Set(ns.map(n => category(code, n)))]
console.log(JSON.stringify(out))'''
        codes = [code for code, _ in catalogs()]
        need = json.loads(subprocess.run(["node", "-e", script, PLURAL_JS] + codes,
                                         capture_output=True, text=True, check=True).stdout)
        for code, d in catalogs():
            for key, value in d.items():
                if isinstance(value, dict):
                    missing = set(need[code]) - set(value)
                    self.assertEqual(missing, set(), (code, key))


if __name__ == "__main__":
    unittest.main()
