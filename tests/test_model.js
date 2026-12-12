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
  { name: "openrouter", provider: "OpenRouter", project: "inkling", hint: "sk-…a3f2", expires: "", expiry: "" },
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

console.log(`${passed} passed`)
