"""v3.0: keys check (provider health checks) and keys remind (expiry reminders)."""

import datetime as dt
import json
import os
import shutil
import ssl
import tempfile
import unittest
from unittest import mock

from helpers import FakeStore, add, run

from keyslib import check, cmd_health, remind

OR_KEY = "sk-or-v1-" + "ab12" * 16
FC_KEY = "fc-0123456789abcdef0123"


class FakeResponse:
    def __init__(self, status, body=b"", headers=()):
        self.status, self.body, self.headers = status, body, list(headers)

    def read(self, n):
        return self.body[:n]

    def getheaders(self):
        return self.headers


class FakeConnection:
    """Records where a request went; answers with a canned response."""

    calls = []

    def __init__(self, host, response=None, error=None):
        self.host, self.response, self.error = host, response, error

    def request(self, method, path, headers, body=None):
        FakeConnection.calls.append((self.host, method, path, dict(headers)))
        self.body = FakeConnection.body = body
        if self.error:
            raise self.error

    def getresponse(self):
        return self.response

    def close(self):
        pass


def answer(status, body=b"", headers=(), error=None):
    return lambda host: FakeConnection(host, FakeResponse(status, body, headers), error)


class CheckTest(unittest.TestCase):
    def setUp(self):
        FakeConnection.calls = []

    def test_key_goes_only_to_its_provider_over_fixed_host(self):
        body = json.dumps({"data": {"limit_remaining": 12.5, "usage": 3}}).encode()
        r = check.check("OpenRouter", OR_KEY, connect=answer(200, body))
        self.assertEqual(r["status"], "ok")
        self.assertIn("$12.50 left", r["detail"])
        [(host, method, path, headers)] = FakeConnection.calls
        self.assertEqual((host, method, path), ("openrouter.ai", "GET", "/api/v1/key"))
        self.assertEqual(headers["Authorization"], "Bearer " + OR_KEY)

    def test_header_auth_providers(self):
        check.check("Anthropic", "sk-ant-api03-" + "x" * 40, connect=answer(200, b"{}"))
        check.check("Gemini", "AIza" + "x" * 35, connect=answer(200, b"{}"))
        (h1, _, _, a), (h2, _, _, g) = FakeConnection.calls
        self.assertEqual(h1, "api.anthropic.com")
        self.assertIn("x-api-key", a)
        self.assertNotIn("Authorization", a)
        self.assertEqual(h2, "generativelanguage.googleapis.com")
        self.assertIn("x-goog-api-key", g)

    def test_mislabelled_key_is_never_sent(self):
        for provider, key in [("OpenRouter", "sk-ant-api03-" + "x" * 40),  # wrong prefix
                              ("OpenAI", OR_KEY),                            # another provider's prefix
                              ("Mistral", "ghp_" + "x" * 36),
                              ("DeepSeek", "hf_" + "x" * 30)]:
            r = check.check(provider, key, connect=answer(200))
            self.assertEqual(r["status"], "refused", provider)
        self.assertEqual(FakeConnection.calls, [])

    def test_unknown_provider_is_never_sent(self):
        r = check.check("Modal", "x" * 30, connect=answer(200))
        self.assertEqual(r["status"], "unsupported")
        self.assertEqual(FakeConnection.calls, [])

    def test_endpoints_are_https_constants(self):
        for name, spec in check.PROVIDERS.items():
            self.assertRegex(spec["host"], r"^[a-z0-9.-]+\.[a-z]+$", name)
            self.assertTrue(spec["path"].startswith("/"), name)
        # http.client with a TLS context: verified certificates, no env proxies.
        conn = check._connection("openrouter.ai")
        self.assertEqual(conn._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(conn._context.check_hostname)
        self.assertEqual(conn.port, 443)

    def test_statuses(self):
        cases = {401: "invalid", 403: "invalid", 429: "error", 500: "error", 302: "error", 402: "ok"}
        for code, status in cases.items():
            r = check.check("Firecrawl", FC_KEY, connect=answer(code, b"{}", [("Location", "https://evil.example/")]))
            self.assertEqual(r["status"], status, code)
        # A redirect is reported, never followed: one request only per check.
        self.assertEqual(len(FakeConnection.calls), len(cases))

    def test_network_errors(self):
        for error in (OSError("down"), TimeoutError(), ssl.SSLError("bad cert")):
            r = check.check("Firecrawl", FC_KEY, connect=answer(200, error=error))
            self.assertEqual(r["status"], "error")
            self.assertNotIn(FC_KEY, r["detail"])

    def test_response_text_never_shown(self):
        # A server echoing the key in its error body, or a label holding it.
        echo = json.dumps({"error": "bad key " + FC_KEY}).encode()
        r = check.check("Firecrawl", FC_KEY, connect=answer(401, echo))
        self.assertNotIn(FC_KEY, json.dumps(r))
        body = json.dumps({"data": {"label": OR_KEY, "usage": 1}}).encode()
        r = check.check("OpenRouter", OR_KEY, connect=answer(200, body))
        self.assertNotIn(OR_KEY, json.dumps(r))
        body = json.dumps({"login": "<img src=x>"}).encode()
        r = check.check("GitHub", "ghp_" + "x" * 36, connect=answer(200, body))
        self.assertNotIn("<", r["detail"])

    def test_oversized_and_odd_bodies(self):
        r = check.check("Firecrawl", FC_KEY, connect=answer(200, b"x" * (check.MAX_BODY + 10)))
        self.assertEqual(r, {"status": "ok", "detail": "works"})
        for body in (b"[]", b"null", b'{"data": {"remainingCredits": "lots"}}', b"\xff\xfe"):
            self.assertEqual(check.check("Firecrawl", FC_KEY, connect=answer(200, body))["status"], "ok")

    def test_provider_details(self):
        r = check.check("Firecrawl", FC_KEY, connect=answer(200, b'{"data": {"remainingCredits": 1007}}'))
        self.assertEqual(r["detail"], "works, 1,007 credits left")
        r = check.check("GitHub", "github_pat_" + "x" * 40, connect=answer(
            200, b'{"login": "octo"}', [("GitHub-Authentication-Token-Expiration", "2027-01-31 10:00:00 UTC")]))
        self.assertEqual((r["detail"], r["expires"]), ("works, as octo", "2027-01-31"))
        r = check.check("xAI", "xai-" + "x" * 40, connect=answer(200, b'{"api_key_blocked": true}'))
        self.assertEqual(r["status"], "invalid")
        r = check.check("DeepSeek", "sk-" + "a" * 32, connect=answer(
            200, b'{"is_available": true, "balance_infos": [{"currency": "USD", "total_balance": "4.20"}]}'))
        self.assertEqual(r["detail"], "works, $4.20 left")

    def test_v33_providers_endpoints(self):
        keys = {"Cohere": "a" * 40, "Fireworks": "fw_" + "a" * 40, "Perplexity": "pplx-" + "a" * 48,
                "Tavily": "tvly-dev-" + "a" * 32, "ElevenLabs": "sk_" + "a" * 48}
        for provider, key in keys.items():
            self.assertEqual(check.check(provider, key, connect=answer(200, b"{}"))["status"], "ok", provider)
        where = [(h, p) for h, _, p, _ in FakeConnection.calls]
        self.assertEqual(where, [("api.cohere.com", "/v1/models?page_size=1"),
                                 ("api.fireworks.ai", "/inference/v1/models"),
                                 ("api.perplexity.ai", "/v1/models"),
                                 ("api.tavily.com", "/usage"),
                                 ("api.elevenlabs.io", "/v1/user/subscription")])
        eleven = FakeConnection.calls[-1][3]
        self.assertEqual(eleven["xi-api-key"], keys["ElevenLabs"])
        self.assertNotIn("Authorization", eleven)
        self.assertEqual(check.spec_for("Fireworks AI"), check.PROVIDERS["fireworks"])

    def test_v33_providers_refuse_other_keys(self):
        for provider, key in [("Perplexity", "a" * 40),           # no pplx- prefix
                              ("Tavily", "pplx-" + "a" * 40),
                              ("Cohere", "tvly-" + "a" * 32),     # another provider's prefix
                              ("Fireworks", OR_KEY),
                              ("ElevenLabs", "sk-ant-api03-" + "x" * 40)]:
            self.assertEqual(check.check(provider, key, connect=answer(200))["status"], "refused", provider)
        self.assertEqual(FakeConnection.calls, [])

    def test_v33_provider_details(self):
        tv = "tvly-" + "a" * 32
        body = json.dumps({"key": {"usage": 150, "limit": 1000}, "account": {"plan_usage": 1, "plan_limit": 2}})
        r = check.check("Tavily", tv, connect=answer(200, body.encode()))
        self.assertEqual((r["detail"], r["credit"]), ("works, 850 credits left", 850))
        body = json.dumps({"key": {"usage": 5, "limit": None}, "account": {"plan_usage": 200, "plan_limit": 1000}})
        self.assertEqual(check.check("Tavily", tv, connect=answer(200, body.encode()))["detail"],
                         "works, 800 credits left")
        for odd in (b'{"key": "x", "account": []}', b'{"key": {"usage": "1", "limit": 5}}', b"[]"):
            self.assertEqual(check.check("Tavily", tv, connect=answer(200, odd))["detail"], "works")
        el = "sk_" + "a" * 48
        r = check.check("ElevenLabs", el, connect=answer(200, b'{"character_count": 2500, "character_limit": 10000}'))
        self.assertEqual(r["detail"], "works, 7,500 credits left")

    def test_elevenlabs_restricted_key_is_not_invalid(self):
        el = "sk_" + "a" * 48
        denied = json.dumps({"detail": {"status": "missing_permissions", "message": el}}).encode()
        r = check.check("ElevenLabs", el, connect=answer(401, denied))
        self.assertEqual(r["status"], "ok")
        self.assertNotIn(el, json.dumps(r))
        bad = json.dumps({"detail": {"status": "invalid_api_key"}}).encode()
        for body in (bad, b"not json", b'{"detail": "missing_permissions"}', b"x" * (check.MAX_BODY + 10)):
            self.assertEqual(check.check("ElevenLabs", el, connect=answer(401, body))["status"], "invalid")
        r = check.check("ElevenLabs", el, connect=answer(400, bad))  # some invalid keys get a 400
        self.assertEqual(r, {"status": "invalid", "detail": "api.elevenlabs.io refused it (HTTP 400)"})
        self.assertEqual(check.check("ElevenLabs", el, connect=answer(400, denied))["status"], "error")
        self.assertEqual(check.check("ElevenLabs", el, connect=answer(400, b"{}"))["status"], "error")
        # Only ElevenLabs reads a refusal; elsewhere a 401 means the key is bad.
        self.assertEqual(check.check("Firecrawl", FC_KEY, connect=answer(401, denied))["status"], "invalid")


    KEYS = {"openai": "sk-proj-", "gemini": "AIza", "xai": "xai-", "voyage": "pa-", "nvidia": "nvapi-", "moonshot": "sk-", "tokenrouter": "sk-",
            "pinecone": "pcsk_", "digitalocean": "dop_v1_", "stripe": "sk_test_", "slack": "xoxb-", "sendgrid": "SG.",
            "resend": "re_", "notion": "ntn_", "cloudflare": "cfut_", "kilo": "kilo_pat_"}

    def ask(self, provider, status, body, key=None):
        self.key = key or self.KEYS.get(provider, "") + "a1B2" * 10
        r = check.check(provider, self.key, connect=answer(status, json.dumps(body).encode()))
        self.assertNotIn(self.key, json.dumps(r))
        return r["status"], r["detail"], r.get("expires")

    def test_v313_answers(self):
        """What each provider said to a bad key on 2026-12-25, and what its documentation says of a good one."""
        for provider, status, body, wanted, says in [
                ("gemini", 400, {"error": {"code": 400, "details": [{"reason": "API_KEY_INVALID"}]}}, "invalid", "refused"),
                ("gemini", 400, {"error": {"details": ["x", None]}}, "error", "400"),
                ("xai", 400, {"code": "invalid-argument", "error": "Incorrect API key provided. You can"}, "invalid", "refused"),
                ("xai", 400, {"error": ["Incorrect"]}, "error", "400"),
                ("openai", 403, {"error": {"message": "You have insufficient permissions. Missing scopes: api.model.read"}}, "ok", "no permission"),
                ("openai", 401, {"error": {"message": "Incorrect API key provided"}}, "invalid", "refused"),
                ("exa", 401, {"tag": "INVALID_API_KEY"}, "invalid", "refused"),
                ("exa", 400, {"tag": "INVALID_REQUEST_BODY"}, "ok", "works"),  # a key that works, asking nothing
                ("exa", 401, {"message": "Unauthorized"}, "error", "doesn't say"),
                ("sendgrid", 403, {}, "error", "doesn't say"),
                ("nvidia", 401, {}, "invalid", "refused"),
                ("wandb", 200, {"data": {"viewer": None}}, "invalid", "doesn't know"),
                ("wandb", 200, {"data": {"viewer": {"username": "octo"}}}, "ok", "as octo"),
                ("wandb", 200, {"errors": []}, "error", "didn't say"),
                ("slack", 200, {"ok": False, "error": "invalid_auth"}, "invalid", "refused"),
                ("slack", 200, {"ok": False, "error": "fatal_error"}, "error", "didn't say"),
                ("slack", 200, {"ok": True, "user": "bot"}, "ok", "as bot"),
                ("slack", 200, {"ok": True, "user": "<b>"}, "ok", "works"),
                ("moonshot", 200, {"data": {"available_balance": 49.58}}, "ok", "$49.58 left"),
                ("stripe", 403, {}, "ok", "no permission"), ("stripe", 401, {}, "invalid", "refused"),
                ("stripe", 200, {"available": [{"amount": 123456, "currency": "usd"}]}, "ok", "works"),
                ("digitalocean", 200, {"account": {"status": "locked"}}, "ok", "locked"),
                ("resend", 401, {"name": "restricted_api_key"}, "ok", "no permission"),
                ("resend", 400, {"message": "API key is invalid"}, "invalid", "refused"),
                ("cloudflare", 200, {"result": {"status": "expired"}}, "invalid", "expired"),
                ("cloudflare", 401, {}, "invalid", "refused"),
                ("vercel", 403, {"error": {"invalidToken": True}}, "invalid", "refused")]:
            with self.subTest(provider, body=body):
                got = self.ask(provider, status, body)
                self.assertEqual(got[0], wanted)
                self.assertIn(says, got[1])
                self.assertNotIn("1,234", got[1])  # what's on a Stripe account is nobody's business
        self.assertEqual(self.ask("cloudflare", 401, {}, key="a1B2" * 10)[0], "error")  # may be an account's

    def test_v313_expiry(self):
        self.assertEqual(self.ask("cloudflare", 200, {"result": {"status": "active", "expires_on": "2031-01-02T00:00:00Z"}})[2], "2031-01-02")
        self.assertEqual(self.ask("vercel", 200, {"token": {"expiresAt": 1925078400000}})[2], "2031-01-02")
        self.assertEqual(self.ask("huggingface", 200, {"name": "me", "auth": {"expiresAt": "2031-01-02T00:00:00.000Z"}}, "hf_" + "a1" * 17),
                         ("ok", "works, as me", "2031-01-02"))
        self.assertEqual(self.ask("openrouter", 200, {"data": {"expires_at": "2031-01-02T23:59:59Z", "limit_remaining": 1}}, OR_KEY)[1:],
                         ("works, $1 left", "2031-01-02"))
        for odd in (None, "", "soon", "2031-13-01", "2031-01-021", -1e11, 1e300, float("nan"), True, [], {}, 10**400):
            self.assertEqual(check._expires(odd).get("expires", ""), "" if odd != -1e11 else "1966-10-31", odd)

    def test_tokenrouter(self):
        ask = lambda **d: self.ask("TokenRouter", 200, {"code": True, "data": d}, "sk-" + "a1B2" * 12)
        self.assertEqual(ask(total_available=2125000, unlimited_quota=False, expires_at=1925078400), ("ok", "works, $4.25 left", "2031-01-02"))
        self.assertEqual(ask(total_available=-5, unlimited_quota=False, expires_at=0), ("ok", "works, $0 left", None))
        self.assertEqual(ask(total_available=0, unlimited_quota=True), ("ok", "works", None))
        self.assertEqual(ask(total_available=0, unlimited_quota=True, user_quota={"total_available": 500000})[1], "works, $1 left")
        self.assertEqual(self.ask("TokenRouter", 200, {"success": False}, "sk-" + "a1B2" * 12)[0], "error")
        self.assertEqual(self.ask("TokenRouter", 401, {"success": False}, "sk-" + "a1B2" * 12)[0], "invalid")

    def test_kilo(self):
        bad = {"error": "invalid_token", "success": False}  # what it said to made-up keys on 2026-12-31
        for prefix in ("kilo_pat_", "kilo_bot_"):
            key = prefix + "a1B2_-c" * 7
            self.assertEqual(self.ask("Kilo", 401, bad, key)[0], "invalid")
            self.assertEqual(self.ask("Kilo Code", 200, {"models": []}, key), ("ok", "works", None))
            self.assertEqual(FakeConnection.calls[-1][:3], ("ai-gateway.kilo.ai", "GET", "/api/v1/embedding-models"))
            self.assertEqual(self.ask("Kilo", 403, {"error": "org_mismatch"}, key)[0], "error")
        # An old key, bad or not, would be told "works": it isn't sent.
        FakeConnection.calls.clear()
        self.assertEqual(self.ask("Kilo", 200, {}, "eyJhbGciOiJIUzI1NiJ9.e30." + "a1B2" * 10)[0], "refused")
        self.assertEqual(FakeConnection.calls, [])

    def test_v314_answers(self):
        """From each provider's documentation, and what it said to a bad key on 2027-01-01."""
        air = "patAbCdEfGhIjKlMn." + "a1" * 32
        tf = "AbCdEfGhIjKlMn.atlasv1." + "a1B2" * 16
        for provider, key, status, body, wanted, says in [
                ("Novita", "sk_", 200, {"availableBalance": "1000000"}, "ok", "$100 left"),
                ("Novita", "sk_", 200, {"availableBalance": "-5"}, "ok", "$0 left"),
                ("Novita", "sk_", 200, {"availableBalance": "1e9"}, "ok", "works"),
                ("DeepInfra", "", 403, {"detail": {"error": "this API key does not have the 'account:read' scope"}}, "ok", "no permission"),
                ("Stability AI", "sk-", 200, {"credits": 12.5}, "ok", "12.50 credits left"),
                ("Runway", "key_", 200, {"creditBalance": 1200}, "ok", "1,200 credits left"),
                ("Poe", "", 200, {"current_point_balance": 295932027}, "ok", "295,932,027 points left"),
                ("Linkup", "", 200, {"balance": 123.456}, "ok", "123.46 credits left"),
                ("Vercel AI Gateway", "vck_", 200, {"balance": "95.50", "total_used": "4.50"}, "ok", "$95.50 left"),
                ("Vercel AI Gateway", "vck_", 200, {"balance": "<b>"}, "ok", "works"),
                ("Requesty", "rqsty-sk-", 403, {"error": {"message": "Invalid authorization token"}}, "invalid", "refused"),
                ("Vast", "", 404, {"msg": "Invalid user key"}, "invalid", "refused"),
                ("Vast", "", 404, {}, "error", "404"),
                ("Lambda", "secret_", 403, {}, "error", "doesn't say"),
                ("Apify", "apify_api_", 200, {"data": {"username": "octo"}}, "ok", "as octo"),
                ("npm", "npm_", 200, {"username": "octo"}, "ok", "as octo"),
                ("Linear", "lin_api_", 200, {"data": {"viewer": {"id": "x"}}}, "ok", "works"),
                ("Linear", "lin_api_", 200, {"errors": []}, "error", "didn't say"),
                ("ClickUp", "pk_", 200, {"user": {"username": "John Doe"}}, "ok", "works"),
                ("Terraform", tf, 200, {"data": {"attributes": {"username": "admin"}}}, "ok", "as admin"),
                ("Airtable", air, 200, {"id": "usr"}, "ok", "works"),
                ("Supabase", "sbp_", 403, {}, "ok", "no permission"),
                ("Linode", "", 401, {"errors": [{"reason": "Your OAuth token is not authorized to use this endpoint."}]}, "ok", "no permission"),
                ("Linode", "", 401, {"errors": [{"reason": "Invalid Token"}]}, "invalid", "refused"),
                ("Linode", "", 401, {"errors": [None, {"reason": 3}]}, "invalid", "refused"),
                # A key that works, from an address its owner didn't allow.
                ("Brevo", "xkeysib-", 401, {"message": "We have detected you are using an unrecognised IP address"}, "error", "IP address"),
                ("Brevo", "xkeysib-", 401, {"message": "Key not found", "code": "unauthorized"}, "invalid", "refused"),
                ("Vultr", "", 401, {"error": "Unauthorized IP address: 192.0.2.1"}, "error", "IP address"),
                ("Vultr", "", 401, {"error": "Invalid API token.", "status": 401}, "invalid", "refused")]:
            with self.subTest(provider, status=status, body=body):
                got = self.ask(provider, status, body, key if len(key) > 30 else key + "a1B2" * 10)
                self.assertEqual(got[0], wanted)
                self.assertIn(says, got[1])
                self.assertNotIn("<", got[1])

    def test_v314_expiry_and_venice(self):
        self.assertEqual(self.ask("Buildkite", 200, {"expires_at": "2031-01-02T06:07:42Z"}, "bkua_" + "a1" * 20), ("ok", "works", "2031-01-02"))
        self.assertEqual(self.ask("Buildkite", 200, {"expires_at": None}, "bkua_" + "a1" * 20), ("ok", "works", None))
        ask = lambda expires, **balances: self.ask("Venice", 200, {"data": {"keyExpiration": expires, "balances": balances}}, "VENICE_INFERENCE_KEY_" + "a1B2" * 9)
        self.assertEqual(ask("2031-01-02T00:00:00.000Z", USD=50.23, DIEM=100, BUNDLED_CREDITS=25), ("ok", "works, $75.23 left", "2031-01-02"))
        self.assertEqual(ask(None, USD=0, DIEM=90.5), ("ok", "works", None))  # its other credit isn't dollars
        self.assertEqual(ask(None, USD=0, DIEM=0), ("ok", "works, $0 left", None))
        self.assertEqual(ask("never", USD="<b>"), ("ok", "works", None))

    def test_v314_how_the_key_is_sent(self):
        for provider, key, header, value in (("fal", "a1b2:" + "c3d4" * 8, "Authorization", "Key %s"),
                                             ("Discord", "M" * 24 + ".a1b2c3." + "d4" * 14, "Authorization", "Bot %s"),
                                             ("Linear", "lin_api_" + "a1B2" * 10, "Authorization", "%s"),
                                             ("Figma", "figd_" + "a1B2" * 10, "X-Figma-Token", "%s")):
            self.ask(provider, 200, {}, key)
            host, _, path, headers = FakeConnection.calls[-1]
            self.assertEqual(headers[header], value % key)
            self.assertNotIn(key, host + path + str(FakeConnection.body))

    def test_v314_keys_sent_nowhere_else(self):
        for provider, key in (("Poe", "sk-proj-" + "a1B2" * 10), ("Vercel", "vck_" + "a1B2" * 10), ("CircleCI", "CCIPRJ_" + "a1B2" * 10),
                              ("Sentry", "sntrys_" + "a1B2" * 10), ("Runway", "sk-" + "a1B2" * 10), ("Hetzner", "sbp_" + "a1" * 20)):
            self.assertEqual(check.check(provider, key, connect=answer(200))["status"], "refused", provider)
        self.assertEqual(FakeConnection.calls, [])

    def test_v313_how_the_key_is_sent(self):
        self.ask("nvidia", 200, {})
        host, method, path, headers = FakeConnection.calls[-1]
        self.assertEqual((host, method, path, FakeConnection.body),
                         ("api.ngc.nvidia.com", "POST", "/v3/keys/get-caller-info", "credentials=" + self.key))
        self.assertNotIn(self.key, str(headers))
        self.ask("wandb", 200, {})
        self.assertNotIn(self.key, FakeConnection.body)
        self.assertTrue(FakeConnection.calls[-1][3]["Authorization"].startswith("Basic "))
        self.ask("deepgram", 200, {})
        self.assertEqual(FakeConnection.calls[-1][3]["Authorization"], "Token " + self.key)
        self.assertIsNone(FakeConnection.body)
        for spec in check.PROVIDERS.values():
            self.assertNotIn("mutation", spec.get("body", ""))  # they only ask

    def test_new_gemini_keys(self):
        key = "AQ.Ab8RN6" + "a1B2_-" * 7
        self.assertEqual(self.ask("Gemini", 200, {}, key)[0], "ok")
        self.assertEqual(FakeConnection.calls[-1][3]["x-goog-api-key"], key)


class CheckCommandTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        add(self.store, "openrouter", "OpenRouter", secret=OR_KEY)
        add(self.store, "modal", "Modal", secret="e" * 32)
        FakeConnection.calls = []

    def run_check(self, *argv, connect):
        with mock.patch.object(cmd_health.checks, "_connection", connect):
            return run(self.store, "check", *argv)

    def test_check_all_reads_only_checkable_secrets(self):
        r = self.run_check(connect=answer(200, b"{}"))
        self.assertEqual(r.code, 0, r.err)
        self.assertEqual(self.store.secret_reads, ["openrouter"])  # Modal's key never left the keyring
        self.assertIn("✓ openrouter", r.out)
        self.assertIn("– modal", r.out)
        self.assertNotIn(OR_KEY, r.out + r.err)

    def test_invalid_exits_1_and_is_recorded_for_the_panel(self):
        r = self.run_check("openrouter", connect=answer(401))
        self.assertEqual(r.code, 1)
        listed = json.loads(run(self.store, "list", "--json").out)
        by_name = {e["name"]: e for e in listed}
        self.assertEqual(by_name["openrouter"]["check"]["status"], "invalid")
        self.assertNotIn("check", by_name["modal"])

    def test_replacing_renaming_removing_update_the_record(self):
        self.run_check("openrouter", connect=answer(200, b"{}"))
        run(self.store, "edit", "openrouter", "--rename", "or-main")
        self.assertIn("or-main", check.load_results())
        add(self.store, "or-main", "OpenRouter", "--force", secret=OR_KEY)
        self.assertNotIn("or-main", check.load_results())  # a new secret, unchecked

    def test_providers_list_and_unknown_name(self):
        self.assertIn("https://openrouter.ai", run(self.store, "check", "--providers").out)
        self.assertEqual(run(self.store, "check", "nope").code, 1)


class RemindTest(unittest.TestCase):
    def setUp(self):
        for d in (os.environ["XDG_STATE_HOME"], os.environ["XDG_CONFIG_HOME"]):
            shutil.rmtree(d, ignore_errors=True)
        self.today = dt.date(2027, 3, 1)

    def entries(self, **dates):
        return [{"name": n, "provider": "GitHub", "expires": d} for n, d in dates.items()]

    def test_stages(self):
        s = lambda d: remind.stage(d, self.today)
        self.assertEqual([s("2027-03-20"), s("2027-03-08"), s("2027-03-02"), s("2027-03-01"), s("2027-02-01"), s("")],
                         ["", "week", "week", "today", "expired", ""])

    def test_once_per_stage_and_renewal_starts_over(self):
        sent = []
        send = lambda t, b: sent.append(t) or True
        e = self.entries(gh="2027-03-05")
        remind.run_now(e, self.today, send)
        remind.run_now(e, self.today, send)  # same day, same stage: nothing new
        self.assertEqual(len(sent), 1)
        remind.run_now(e, dt.date(2027, 3, 5), send)
        remind.run_now(e, dt.date(2027, 3, 6), send)
        remind.run_now(e, dt.date(2027, 3, 9), send)
        self.assertEqual(sent, ["API key gh expires in 4 days", "API key gh expires today", "API key gh has expired"])
        remind.run_now(self.entries(gh="2027-03-12"), dt.date(2027, 3, 9), send)  # renewed
        self.assertEqual(sent[-1], "API key gh expires in 3 days")

    def test_status_json_for_the_panel(self):
        store = FakeStore()
        with mock.patch.object(remind, "timer_active", return_value=True):
            r = run(store, "remind", "status", "--json")
            self.assertEqual(json.loads(r.out), {"reminders": None, "timer": False})
            remind.set_setting(True)
            self.assertEqual(json.loads(run(store, "remind", "--json").out), {"reminders": True, "timer": True})
            remind.set_setting(False)
            self.assertEqual(json.loads(run(store, "remind", "--json").out), {"reminders": False, "timer": False})

    def test_off_sends_nothing(self):
        remind.set_setting(False)
        sent = remind.run_now(self.entries(gh="2027-03-01"), self.today, lambda t, b: True)
        self.assertEqual(sent, [])

    def test_failed_notification_is_retried(self):
        e = self.entries(gh="2027-03-01")
        remind.run_now(e, self.today, lambda t, b: False)
        self.assertEqual(remind.run_now(e, self.today, lambda t, b: True), [("gh", "today")])

    def test_message_names_only(self):
        title, body = remind.message({"name": "gh", "provider": "GitHub", "expires": "2027-03-05"}, "week", 4)
        self.assertIn("keys rotate gh", body)
        self.assertIn("keys remind off", body)

    def test_on_off_writes_and_removes_units(self):
        calls = []
        fake = lambda argv, **kw: calls.append(argv) or mock.Mock(returncode=0)
        with mock.patch("shutil.which", return_value="/usr/bin/systemctl"), \
                mock.patch.object(remind.subprocess, "run", fake):
            store = FakeStore()
            r = run(store, "remind", "on")
            self.assertEqual(r.code, 0, r.err)
            timer = os.path.join(remind.unit_dir(), "keys-remind.timer")
            with open(os.path.join(remind.unit_dir(), "keys-remind.service")) as f:
                service = f.read()
            self.assertTrue(os.path.isfile(timer))
            self.assertIn("remind now", service)
            # A removed checkout (omarchy plugin remove) leaves a quiet timer.
            self.assertIn("ConditionPathExists=" + cmd_health.LAUNCHER, service)
            self.assertIn(["systemctl", "--user", "enable", "--now", "keys-remind.timer"], calls)
            self.assertTrue(remind.setting())
            run(store, "remind", "off")
            self.assertFalse(os.path.exists(timer))
            self.assertIs(remind.setting(), False)
            self.assertIn(["systemctl", "--user", "disable", "--now", "keys-remind.timer"], calls)


if __name__ == "__main__":
    unittest.main()
