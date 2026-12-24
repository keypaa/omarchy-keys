"""Starting `keys`: quickly, and never with a repo's own Python code."""

import os
import subprocess
import sys
import tempfile
import unittest

from helpers import ROOT

SLOW = {"argparse", "ctypes.util", "http.client", "secrets", "shutil", "ssl", "subprocess", "tempfile", "urllib.request"}


def loaded(code):
    """Which slow modules running this loads, of those a bare Python doesn't."""
    out = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path[:0] = %r\nbefore = set(sys.modules)\n%s\n"
                          "print(*(set(sys.modules) - before))" % ([str(ROOT), str(ROOT / "tests")], code)],
                         stdout=subprocess.PIPE, text=True, check=True).stdout
    return SLOW & set(out.splitlines()[-1].split())


class StartTest(unittest.TestCase):
    def test_a_repo_cant_put_its_code_in(self):
        with tempfile.TemporaryDirectory() as repo:
            for name in ("argparse.py", "json.py", "keyslib.py", "sitecustomize.py", "re.py"):
                with open(os.path.join(repo, name), "w") as f:
                    f.write("open('ran', 'w')\n")
            fake = os.path.join(repo, "python3")
            with open(fake, "w") as f:
                f.write("#!/bin/sh\ntouch ran\n")
            os.chmod(fake, 0o755)
            env = dict(os.environ, PYTHONPATH=".", PYTHONSTARTUP="re.py", PATH=repo + ":" + os.environ["PATH"])
            r = subprocess.run([str(ROOT / "bin" / "keys"), "--version"], cwd=repo, env=env, stdout=subprocess.PIPE, text=True)
            self.assertEqual((r.returncode, r.stdout[:5]), (0, "keys "))
            self.assertFalse(os.path.exists(os.path.join(repo, "ran")))

    def test_only_what_is_used_is_loaded(self):
        self.assertEqual(loaded("from keyslib import cli"), set())
        self.assertEqual(loaded("from keyslib import cli; cli.main(['_complete', 'providers'])"), set())
        self.assertEqual(loaded("from keyslib import cli, cmd_projects, stores, vaultstore, mask"), set())
        # Listing keys has no use for the network.
        code = ("from keyslib import cli\nclass Store:\n def list(self): return [{'name': 'main', 'provider': 'Groq'}]\n"
                "cli.main(['list', '--json'], store=Store())")
        self.assertLessEqual(loaded(code), {"argparse", "shutil"})


if __name__ == "__main__":
    unittest.main()
