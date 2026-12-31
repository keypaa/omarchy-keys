// node tests/test_model.js
const fs = require("fs")
const path = require("path")
const assert = require("assert")

const src = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8").replace(/^\.pragma library\s*/, "")
const module_ = { exports: {} }
new Function("module", src)(module_)
const M = module_.exports

const entries = M.parseEntries(JSON.stringify([
  { name: "groq-ork", provider: "Groq", project: "", hint: "gsk_…1111", expires: "", expiry: "" },
  { name: "openrouter", provider: "OpenRouter", projects: ["inkling", "sightline"], var: "OPENROUTER_API_KEY", hint: "sk-…a3f2", expires: "", expiry: "" },
  { name: "hf-main", provider: "HuggingFace", project: "detector", hint: "hf_…9k2c", expires: "2026-12-01", expiry: "expired" },
  { name: "bad name; rm -rf", provider: "x" },
  "not an object",
  { name: "<img src=x>", provider: "x" },
]))

let passed = 0
function test(name, fn) { fn(); passed++; console.log("ok -", name) }

test("parse keeps only valid entries", () => {
  assert.deepStrictEqual(entries.map(e => e.name), ["groq-ork", "openrouter", "hf-main"])
  assert.strictEqual(M.parseEntries("not json"), null)
  assert.strictEqual(M.parseEntries("{}"), null)
  assert.strictEqual(M.parseEntries(JSON.stringify([{ name: "a", expiry: "<b>" }]))[0].expiry, "")
})

test("empty query keeps order", () => {
  assert.deepStrictEqual(M.filter(entries, "  ").map(e => e.name), ["groq-ork", "openrouter", "hf-main"])
})

test("prefix beats scattered match", () => {
  assert.strictEqual(M.filter(entries, "or")[0].name, "openrouter")
})

test("abbreviation across words", () => {
  assert.strictEqual(M.filter(entries, "hfm")[0].name, "hf-main")
})

test("matches provider and project", () => {
  assert.deepStrictEqual(M.filter(entries, "hugging").map(e => e.name), ["hf-main"])
  assert.deepStrictEqual(M.filter(entries, "inkling").map(e => e.name), ["openrouter"])
  assert.strictEqual(M.filter(entries, "open ink")[0].name, "openrouter")
})

test("no match", () => {
  assert.deepStrictEqual(M.filter(entries, "zzz"), [])
  assert.strictEqual(M.fuzzyScore("abc", "ab"), -1)
})

test("projects: list from 1.1+, comma string from 1.0, invalid tags dropped", () => {
  assert.deepStrictEqual(entries[1].projects, ["inkling", "sightline"])
  assert.deepStrictEqual(entries[2].projects, ["detector"])
  assert.deepStrictEqual(M.parseEntries(JSON.stringify([{ name: "a", project: "x, y,<b>,x" }]))[0].projects, ["x", "y"])
  assert.deepStrictEqual(M.parseEntries(JSON.stringify([{ name: "a", projects: "not a list" }]))[0].projects, [])
})

test("variable names: searchable, validated", () => {
  assert.strictEqual(M.filter(entries, "OPENROUTER_API")[0].name, "openrouter")
  assert.strictEqual(M.parseEntries(JSON.stringify([{ name: "a", var: "<img>" }]))[0].variable, "")
})

test("any one project matches", () => {
  assert.deepStrictEqual(M.filter(entries, "sightline").map(e => e.name), ["openrouter"])
})

test("subtitle", () => {
  assert.strictEqual(M.subtitle(entries[1]), "OpenRouter · inkling, sightline")
  assert.strictEqual(M.subtitle({ provider: "Groq", projects: [] }), "Groq")
})

test("moveSelection clamps", () => {
  assert.strictEqual(M.moveSelection(0, -1, 3), 0)
  assert.strictEqual(M.moveSelection(2, 1, 3), 2)
  assert.strictEqual(M.moveSelection(1, 1, 3), 2)
  assert.strictEqual(M.moveSelection(5, 1, 0), 0)
})

test("localPath", () => {
  assert.strictEqual(M.localPath("file:///home/u/Work/keys/bin/keys"), "/home/u/Work/keys/bin/keys")
  assert.strictEqual(M.localPath("file:///home/u/My%20Work/bin/keys"), "/home/u/My Work/bin/keys")
})

test("parseSniff: hint and shape only, validated", () => {
  const ok = M.parseSniff('{"ok": true, "provider": "OpenRouter", "hint": "sk-…a3f2", "name": "openrouter", "var": "OPENROUTER_API_KEY"}')
  assert.deepStrictEqual(ok, { ok: true, provider: "OpenRouter", name: "openrouter", variable: "OPENROUTER_API_KEY", hint: "sk-…a3f2" })
  assert.deepStrictEqual(M.parseSniff('{"ok": false, "reason": "not-a-key"}'), { ok: false, reason: "not-a-key" })
  assert.deepStrictEqual(M.parseSniff('{"ok": false, "reason": "<b>x</b>"}'), { ok: false, reason: "empty" })
  assert.strictEqual(M.parseSniff('{"ok": true, "hint": "a whole secret that is far too long"}'), null)
  assert.strictEqual(M.parseSniff("nope"), null)
  assert.strictEqual(M.parseSniff('{"ok": true, "provider": "<img src=x>", "hint": "sk-…a3f2"}').provider, "")
})

test("addCommand: projects for a known provider, a provider otherwise", () => {
  const known = { provider: "OpenRouter", hint: "sk-…a3f2" }
  assert.deepStrictEqual(M.addCommand("/k", known, ""), ["/k", "add", "--from-clipboard", "--expect-hint", "sk-…a3f2"])
  assert.deepStrictEqual(M.addCommand("/k", known, " inkling, detector "),
    ["/k", "add", "--from-clipboard", "--expect-hint", "sk-…a3f2", "--project", "inkling,detector"])
  assert.strictEqual(M.addCommand("/k", known, "in;rm -rf"), null)
  const unknown = { provider: "", hint: "sk-…a3f2" }
  assert.strictEqual(M.addCommand("/k", unknown, ""), null)
  assert.deepStrictEqual(M.addCommand("/k", unknown, "DeepSeek").slice(-2), ["--provider", "DeepSeek"])
})

test("savedName", () => {
  assert.strictEqual(M.savedName("Added openrouter-2: OpenRouter (recognised from the key), sk-…a3f2\n"), "openrouter-2")
  assert.strictEqual(M.savedName("something else"), "")
})

test("hints shown in notifications carry no markup", () => {
  const [e] = M.parseEntries('[{"name": "a", "hint": "sk-…<b>&", "expires": "<i>"}]')
  assert.strictEqual(e.hint, "sk-…•b••")
  assert.strictEqual(e.expires, "")
  assert.strictEqual(M.displayHint("sk-…a3f2"), "sk-…a3f2")
})

test("looksLikeKey: a pasted key, never a search", () => {
  assert.ok(M.looksLikeKey("sk-or-v1-0123456789abcdef"))
  assert.ok(M.looksLikeKey("hf_abcdefghijklmnopqrstu"))
  assert.ok(M.looksLikeKey("kilo_pat_abcdefghijklmnopqrstu"))
  assert.ok(M.looksLikeKey("x".repeat(65)))
  assert.ok(!M.looksLikeKey("openrouter"))
  assert.ok(!M.looksLikeKey("sk-"))
  assert.ok(!M.looksLikeKey("hf main token for work"))
})

test("check results: validated, shortened, shown under the name", () => {
  const [ok, bad, none] = M.parseEntries(JSON.stringify([
    { name: "fc", provider: "Firecrawl", check: { status: "ok", detail: "works, 1,007 credits left" } },
    { name: "or", check: { status: "pwned", detail: "x" } },
    { name: "ex", check: "ok" }]))
  assert.deepStrictEqual(ok.check, { status: "ok", detail: "1,007 credits left" })
  assert.strictEqual(M.subtitle(ok), "Firecrawl · ✓ 1,007 credits left")
  assert.strictEqual(M.subtitle(ok, false, ["Expires in 90 days", ""]), "Firecrawl · Expires in 90 days · ✓ 1,007 credits left")
  assert.strictEqual(M.subtitle({ provider: "Groq", projects: ["x"], check: null }, true), "x")
  assert.strictEqual(M.subtitle({ provider: "Exa", projects: [], check: { status: "ok", detail: "" } }), "Exa · ✓ works")
  assert.strictEqual(bad.check, null)
  assert.strictEqual(none.check, null)
  assert.deepStrictEqual(M.parseCheckResult('[{"name": "fc", "status": "invalid", "detail": "refused it"}]'),
    { status: "invalid", detail: "refused it" })
  assert.strictEqual(M.parseCheckResult("not json"), null)
  assert.strictEqual(M.parseCheckResult('[{"status": "maybe"}]'), null)
})

test("daysLeft", () => {
  const today = new Date(2027, 2, 1, 23, 30)
  assert.strictEqual(M.daysLeft("2027-03-01", today), 0)
  assert.strictEqual(M.daysLeft("2027-03-08", today), 7)
  assert.strictEqual(M.daysLeft("2027-02-28", today), -1)
  assert.strictEqual(M.daysLeft("2027-04-01", today), 31)  // across a DST change
  assert.strictEqual(M.daysLeft("", today), null)
})

test("attention and summary", () => {
  const today = new Date(2027, 2, 1)
  const e = (expires, check, checkable) => ({ name: "k", provider: "P", projects: [], expires: expires || "",
                                       check: check || null, checkable: !!checkable })
  assert.deepStrictEqual(M.attention(e("2027-02-28"), today), { kind: "expired", days: -1 })
  assert.deepStrictEqual(M.attention(e("2027-03-01"), today), { kind: "today", days: 0 })
  assert.strictEqual(M.attention(e("2027-03-15"), today).kind, "soon")
  assert.strictEqual(M.attention(e("2027-03-16"), today).kind, "")
  assert.strictEqual(M.attention(e("2027-03-05", { status: "invalid", detail: "" }), today).kind, "invalid")
  assert.strictEqual(M.attention(e("", { status: "refused", detail: "" }), today).kind, "refused")
  assert.deepStrictEqual(M.summary([e("2027-02-01"), e("2027-03-02"), e("", { status: "invalid" }), e()], today),
    { invalid: 1, expired: 1, soon: 1 })
  assert.strictEqual(M.parseEntries('[{"name": "a", "checkable": true}, {"name": "b", "checkable": "yes"}]')
    .map(x => x.checkable).join(), "true,false")
})

test("byAttention: refused, expired, expiring first; the rest in order", () => {
  const today = new Date(2027, 2, 1)
  const e = (name, expires, status) => ({ name, provider: "", projects: [], expires: expires || "",
                                         check: status ? { status, detail: "" } : null })
  const list = [e("a"), e("b", "2027-03-05"), e("c"), e("d", "", "invalid"), e("f", "2027-01-01")]
  assert.deepStrictEqual(M.byAttention(list, today).map(x => x.name), ["d", "f", "b", "a", "c"])
})

test("bar mark: refused or expired keys, unless reminders are off", () => {
  assert.strictEqual(M.parseRemindStatus('{"reminders": true, "timer": true}'), true)
  assert.strictEqual(M.parseRemindStatus('{"reminders": false}'), false)
  assert.strictEqual(M.parseRemindStatus('{"reminders": null}'), null)
  assert.strictEqual(M.parseRemindStatus('{"reminders": "off"}'), null)
  assert.strictEqual(M.parseRemindStatus("not json"), null)
  assert.strictEqual(M.parseRemindStatus("null"), null)
  const today = new Date(2027, 2, 1)
  const e = (expires, status) => ({ name: "k", provider: "", projects: [], expires: expires || "",
                                    check: status ? { status, detail: "" } : null })
  const counts = list => M.summary(list, today)
  assert.strictEqual(M.barMark(counts([e(), e("2027-03-05")]), true), false)   // soon: panel only
  assert.strictEqual(M.barMark(counts([e("", "invalid")]), true), true)
  assert.strictEqual(M.barMark(counts([e("", "refused")]), null), true)
  assert.strictEqual(M.barMark(counts([e("2027-01-01")]), true), true)
  assert.strictEqual(M.barMark(counts([e("2027-01-01")]), false), false)
})

test("setup: installed flag and install.sh's first problem, plain text", () => {
  const flags = (text) => M.parseInstalled(text)
  const nothing = { installed: null, plaintext: false, lockable: false, vault: false, locksIn: 0 }
  assert.strictEqual(flags('{"installed": false}').installed, false)
  assert.strictEqual(flags('{"installed": true}').installed, true)
  assert.strictEqual(flags('{"plaintext": true}').plaintext, true)
  assert.strictEqual(flags('{"lockable": true, "vault": true}').vault, true)
  for (const bad of ['{"installed": "no", "plaintext": "yes", "lockable": 1, "vault": 1}', "{}", "null", "7", "oops", ""])
    assert.deepStrictEqual(flags(bad), nothing)
  assert.strictEqual(M.isLocked("keys: the keyring is locked. Run `keys unlock`"), true)
  assert.strictEqual(M.isLocked("keys: no key named 'the keyring is locked'"), false)
  assert.strictEqual(M.isLocked(null), false)
  const out = "Checking dependencies\n  \u2713 python3\n  \u2717 wl-clipboard: sudo pacman -S wl-clipboard\n  \u2717 other\n"
  assert.strictEqual(M.setupProblem(out), "wl-clipboard: sudo pacman -S wl-clipboard")
  assert.strictEqual(M.setupProblem("  \x1b[31m\u2717\x1b[0m no Secret Service running"), "no Secret Service running")
  assert.strictEqual(M.setupProblem("all fine"), "")
  assert.strictEqual(M.setupProblem("  \u2717 " + "x".repeat(500)).length, 160)
})

test("a new password's strength, as keyslib/strength.py sees it", () => {
  const cases = JSON.parse(fs.readFileSync(path.join(__dirname, "passwords.json"), "utf8"))
  for (const [typed, why] of cases) {
    const got = M.strength(typed)
    assert.strictEqual(got.why, why, typed)
    assert.strictEqual(got.level === 1, why === "", typed)
    assert.ok(got.level >= 0 && got.level <= 1, typed)
  }
  assert.strictEqual(M.strength("x".repeat(1024)).why, "easy")
})

test("when the vault locks by itself", () => {
  assert.strictEqual(M.parseInstalled('{"locksIn": 12.2}').locksIn, 13)
  for (const bad of ['{"locksIn": null}', '{"locksIn": "9"}', '{"locksIn": -1}', '{"locksIn": 1e99}', "{}", "null", "oops"])
    assert.strictEqual(M.parseInstalled(bad).locksIn, 0)
})


test("the selection follows its key", () => {
  const list = [{ name: "a" }, { name: "new" }, { name: "b" }]
  assert.strictEqual(M.indexOfName(list, "b", 1), 2)
  assert.strictEqual(M.indexOfName(list, "gone", 9), 2)
  assert.strictEqual(M.indexOfName([], "a", 3), 0)
})

test("a key pasted as a provider goes nowhere", () => {
  const sniff = { hint: "\u2026abcd", provider: "" }
  assert.strictEqual(M.addCommand("keys", sniff, "0a1b2c3d4e5f60718293a4b5c6d7e8f9"), null)
  assert.strictEqual(M.addCommand("keys", sniff, "aB3dE5fG7hJ9kL1m"), null)
  assert.ok(M.addCommand("keys", sniff, "Together AI"))
})

test("how long a key is valid", () => {
  const cases = JSON.parse(fs.readFileSync(path.join(__dirname, "expiries.json"), "utf8"))
  const today = new Date(2026, 11, 24)
  for (const [text, date] of Object.entries(cases.ok)) assert.deepStrictEqual(M.expiry(text, today), { date }, text)
  for (const text of cases.bad) assert.strictEqual(M.expiry(text, today), null, text)
  assert.strictEqual(M.expiry("1m", new Date(2027, 0, 31)).date, "2027-02-28")
  assert.strictEqual(M.expiry("1y", new Date(2028, 1, 29)).date, "2029-02-28")
  let span = ""
  const seen = [0, 1, 2, 3, 4].map(() => (span = M.nextSpan(span, 1)))
  assert.deepStrictEqual(seen, ["30d", "90d", "6m", "1y", ""])
  assert.strictEqual(M.nextSpan("", -1), "1y")
  assert.deepStrictEqual(M.expiryCommand("keys", "a", ""), ["keys", "edit", "a", "--no-expiry"])
  const sniff = { hint: "sk-\u2026a3f2", provider: "OpenRouter" }
  assert.deepStrictEqual(M.addCommand("keys", sniff, "", "2027-03-24").slice(-2), ["--expires", "2027-03-24"])
  assert.ok(!M.addCommand("keys", sniff, "", "").includes("--expires"))
})

console.log(`${passed} passed`)
