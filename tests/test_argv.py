"""v2.9: `keys run` warns when a script would put a key in a command line."""

import unittest
from unittest import mock

from helpers import FakeStore, add, run

from keyslib import inject

B = [inject.Binding("FIRECRAWL_API_KEY", "firecrawl")]
EXPOSED = ("FIRECRAWL_API_KEY", "curl")


def exposed(*command):
    return inject.argv_exposures(B, list(command))


class ArgvTest(unittest.TestCase):
    def test_a_header_in_curls_arguments(self):
        # What an agent actually ran, quoting and all.
        script = (r'curl -s -w "\nHTTP %{http_code}\n" -X POST https://api.firecrawl.dev/v2/scrape '
                  r'-H "Authorization: Bearer $FIRECRAWL_API_KEY" -d "{\"url\":\"https://example.com\"}" 2>&1')
        self.assertEqual(exposed("sh", "-c", script), [EXPOSED])

    def test_forms_of_the_same_leak(self):
        self.assertEqual(exposed("bash", "-ec", 'X=1 curl -H "k: ${FIRECRAWL_API_KEY}" u'), [EXPOSED])
        self.assertEqual(exposed("sh", "-c", 'echo hi\ncurl -H "a: $FIRECRAWL_API_KEY" u'), [EXPOSED])
        self.assertEqual(exposed("sh", "-c", 'echo $(curl -H "a: $FIRECRAWL_API_KEY" u)'), [EXPOSED])
        self.assertEqual(exposed("sh", "-c", 'curl -w "\nx" -H "a: $FIRECRAWL_API_KEY" u'), [EXPOSED])
        self.assertEqual(exposed("sh", "-c", 'wget "https://x?key=$FIRECRAWL_API_KEY"'),
                         [("FIRECRAWL_API_KEY", "wget")])

    def test_piped_in_is_fine(self):
        self.assertEqual(exposed("sh", "-c", 'printf "Authorization: Bearer %s\\n" "$FIRECRAWL_API_KEY" '
                                 '| curl -s -H @- https://x'), [])
        self.assertEqual(exposed("sh", "-c", 'printf "a|b %s" "$FIRECRAWL_API_KEY" | curl -H @- u'), [])

    def test_nothing_to_see(self):
        self.assertEqual(exposed("python", "x.py"), [])
        self.assertEqual(exposed("sh", "-c", 'curl -H "a: $FIRECRAWL_API_KEY_OLD" u'), [])
        self.assertEqual(exposed("sh", "-c", 'curl "$FIRECRAWL_API_KEY'), [])  # the shell will complain
        self.assertEqual(exposed("sh", "script.sh"), [])

    def test_run_warns_and_still_runs(self):
        store = FakeStore()
        add(store, "firecrawl", "Firecrawl", secret="fc-0123456789abcdef0123")
        with mock.patch("os.execvpe") as execvpe:
            r = run(store, "run", "--key", "firecrawl", "--", "sh", "-c", 'curl -H "a: $FIRECRAWL_API_KEY" u')
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("curl's arguments", r.err)
        self.assertIn("curl -H @-", r.err)
        self.assertNotIn("fc-0123456789abcdef0123", r.err)
        execvpe.assert_called_once()
        with mock.patch("os.execvpe"):
            quiet = run(store, "run", "-q", "--key", "firecrawl", "--", "sh", "-c", 'curl -H "$FIRECRAWL_API_KEY" u')
        self.assertEqual(quiet.err, "")


if __name__ == "__main__":
    unittest.main()
