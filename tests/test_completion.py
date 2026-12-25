"""The bash completion script, driven in a real bash with bash-completion.

`keys` itself is replaced by a stub on PATH, so this needs no keyring.
Skipped where bash-completion isn't installed.
"""

import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import ROOT

BASH_COMPLETION = "/usr/share/bash-completion/bash_completion"
SCRIPT = ROOT / "completions" / "keys.bash"

STUB = """#!/bin/sh
case "$2" in
  names) printf 'hf-main\\nopenrouter\\nopenai\\n' ;;
  projects) printf 'detector\\ninkling\\n' ;;
  providers) printf 'OpenAI\\nOpenRouter\\n' ;;
esac
"""


@unittest.skipUnless(os.path.exists(BASH_COMPLETION) and shutil.which("bash"), "needs bash-completion")
class CompletionTest(unittest.TestCase):
    def setUp(self):
        self.bin = tempfile.TemporaryDirectory()
        stub = os.path.join(self.bin.name, "keys")
        with open(stub, "w") as f:
            f.write(STUB)
        os.chmod(stub, 0o755)

    def tearDown(self):
        self.bin.cleanup()

    def complete(self, line):
        """Completions for `line`, the cursor at its end."""
        script = """
            source %s
            source %s
            COMP_LINE=%s
            COMP_POINT=${#COMP_LINE}
            read -ra COMP_WORDS <<< "$COMP_LINE"
            [[ $COMP_LINE == *" " ]] && COMP_WORDS+=("")
            COMP_CWORD=$(( ${#COMP_WORDS[@]} - 1 ))
            _keys
            printf '%%s\\n' "${COMPREPLY[@]}"
        """ % (BASH_COMPLETION, SCRIPT, "'%s'" % line)
        env = dict(os.environ, PATH=self.bin.name + os.pathsep + os.environ["PATH"])
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=10)
        return sorted(w for w in out.stdout.splitlines() if w)

    def test_commands(self):
        self.assertIn("run", self.complete("keys "))
        self.assertEqual(self.complete("keys e"), ["edit", "encrypt", "env"])

    def test_key_names(self):
        self.assertEqual(self.complete("keys copy open"), ["openai", "openrouter"])
        self.assertEqual(self.complete("keys edit h"), ["hf-main"])
        self.assertEqual(self.complete("keys rotate h"), ["hf-main"])
        self.assertIn("--search", self.complete("keys rotate hf-main --s"))

    def test_projects(self):
        self.assertEqual(self.complete("keys run in"), ["inkling"])
        self.assertEqual(self.complete("keys edit openai --add-project d"), ["detector"])
        self.assertEqual(self.complete("keys list --project "), ["detector", "inkling"])

    def test_providers(self):
        self.assertEqual(self.complete("keys add x --provider OpenR"), ["OpenRouter"])

    def test_new_commands_and_init_keys(self):
        self.assertEqual(self.complete("keys v"), ["vars"])
        self.assertEqual(self.complete("keys init --key open"), ["openai", "openrouter"])
        self.assertEqual(self.complete("keys vars in"), ["inkling"])
        self.assertEqual(self.complete("keys skill in"), ["install"])

    def test_flags(self):
        self.assertEqual(self.complete("keys env --add"), ["--add-gitignore"])

    def test_after_double_dash_completes_commands(self):
        self.assertIn("python3", self.complete("keys run inkling -- pyth"))

    def test_run_offers_the_separator_after_the_project(self):
        self.assertEqual(self.complete("keys run inkling "), ["--"])


if __name__ == "__main__":
    unittest.main()
