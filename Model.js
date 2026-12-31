.pragma library

// Pure logic for the keys panel: parsing `keys list --json` and fuzzy search.
// Nothing here touches QML items, so tests/test_model.js runs it under node.

var MAX_KEYS = 5000
var MAX_FIELD = 64
var NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/
var TAG = /^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$/
var PROVIDER = /^[A-Za-z0-9][A-Za-z0-9 ._-]{0,31}$/
var VARIABLE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/

// JSON from a command; null when it isn't.
function parsed(text) {
  try { return JSON.parse(String(text || "")) } catch (e) { return null }
}

// `keys list --json` output -> a bounded, validated list. The CLI is ours,
// but the panel treats its output like any other input.
function parseEntries(text) {
  var data = parsed(text)
  if (!Array.isArray(data)) return null
  var out = []
  for (var i = 0; i < data.length && out.length < MAX_KEYS; i++) {
    var raw = data[i]
    if (!raw || typeof raw !== "object") continue
    var name = field(raw.name)
    if (!NAME.test(name)) continue
    out.push({
      name: name,
      provider: field(raw.provider),
      projects: projects(raw),
      variable: VARIABLE.test(field(raw["var"])) ? raw["var"] : "",
      hint: displayHint(raw.hint),
      expires: /^\d{4}-\d{2}-\d{2}$/.test(field(raw.expires)) ? raw.expires : "",
      expiry: ["", "ok", "soon", "expired"].indexOf(raw.expiry) >= 0 ? raw.expiry : "",
      ask: raw.ask === true,
      check: parseCheck(raw.check),
      checkable: raw.checkable === true
    })
  }
  return out
}

// The last `keys check` result, as `keys list --json` reports it:
// {status: "ok"|"invalid"|"refused", detail: "works, 1,007 credits left"}.
// The detail loses its "works, " (the mark says that) and stays short.
function parseCheck(raw) {
  if (!raw || typeof raw !== "object") return null
  if (["ok", "invalid", "refused"].indexOf(raw.status) < 0) return null
  var detail = field(raw.detail).replace(/^works(, )?/, "").slice(0, 48)
  return { status: raw.status, detail: detail }
}

// The answer of `keys check NAME --json`: [{name, status, detail}].
function parseCheckResult(text) {
  var data = parsed(text)
  if (!Array.isArray(data) || !data[0] || typeof data[0] !== "object") return null
  var status = ["ok", "invalid", "refused", "error", "unsupported"].indexOf(data[0].status) >= 0 ? data[0].status : ""
  if (!status) return null
  return { status: status, detail: field(data[0].detail).slice(0, 120) }
}

// Whole days from `today` (a Date) to an ISO date; null without one.
function daysLeft(expires, today) {
  var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(expires || ""))
  if (!m) return null
  var end = Date.UTC(+m[1], +m[2] - 1, +m[3])
  var now = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate())
  return Math.round((end - now) / 86400000)
}

// "2027-06-30", or how long from today ("90d", "6w", "6m", "1y", a number of
// days) -> {date}; "" or "never" -> {date: ""}; anything else -> null.
// model.py's validate_expiry() has the same rules: tests/expiries.json.
var SPANS = ["", "30d", "90d", "6m", "1y"]  // what Up and Down go through
function expiry(text, today) {
  var t = String(text || "").trim().toLowerCase()
  if (t === "" || t === "never") return { date: "" }
  var year = today.getFullYear(), month = today.getMonth(), day = today.getDate()
  var m = /^([0-9]{1,4}) ?([dwmy]?)$/.exec(t)
  if (m) {
    var n = Number(m[1])
    if (m[2] === "m" || m[2] === "y") {
      month += n * (m[2] === "y" ? 12 : 1)
      day = Math.min(day, new Date(Date.UTC(year, month + 1, 0)).getUTCDate())
    } else day += n * (m[2] === "w" ? 7 : 1)
  } else {
    m = /^([0-9]{4})-([0-9]{2})-([0-9]{2})$/.exec(t)
    if (!m) return null
    year = Number(m[1]); month = Number(m[2]) - 1; day = Number(m[3])
  }
  var date = new Date(Date.UTC(year, month, day))
  if (isNaN(date.getTime()) || date.getUTCFullYear() > 9999) return null
  var iso = date.toISOString().slice(0, 10)
  return m.length === 4 && iso !== t ? null : { date: iso }
}

// The next of SPANS, for Up and Down. Something else typed counts as the first.
function nextSpan(text, delta) {
  var i = Math.max(0, SPANS.indexOf(String(text || "").trim()))
  return SPANS[(i + delta + SPANS.length) % SPANS.length]
}

function expiryCommand(bin, name, date) {
  return [bin, "edit", name].concat(date === "" ? ["--no-expiry"] : ["--expires", date])
}

// What needs the user's attention on a key, most serious first:
// {kind: "invalid"|"refused"|"expired"|"today"|"soon"|"", days}.
var SOON_DAYS = 14
function attention(entry, today) {
  var days = daysLeft(entry.expires, today)
  if (entry.check && entry.check.status === "invalid") return { kind: "invalid", days: days }
  if (entry.check && entry.check.status === "refused") return { kind: "refused", days: days }
  if (days !== null && days < 0) return { kind: "expired", days: days }
  if (days === 0) return { kind: "today", days: 0 }
  if (days !== null && days <= SOON_DAYS) return { kind: "soon", days: days }
  return { kind: "", days: days }
}

// For the header: how many keys need attention, by kind.
function summary(entries, today) {
  var out = { invalid: 0, expired: 0, soon: 0 }
  for (var i = 0; i < entries.length; i++) {
    var k = attention(entries[i], today).kind
    if (k === "invalid" || k === "refused") out.invalid++
    else if (k === "expired") out.expired++
    else if (k === "today" || k === "soon") out.soon++
  }
  return out
}

// `keys remind status --json` -> whether reminders are on: true, false, or
// null when never set up. Anything malformed counts as not set up.
function parseRemindStatus(text) {
  var data = parsed(text)
  return data && typeof data.reminders === "boolean" ? data.reminders : null
}

// The bar icon is marked when a key no longer works (refused by its provider,
// or not its provider's) or has expired; a key that expires soon only shows
// in the panel. Turning reminders off turns the mark off too.
function barMark(counts, reminders) {
  return reminders !== false && (counts.invalid > 0 || counts.expired > 0)
}

// `keys _installed`: whether keys is set up (null when the answer can't be
// read: then the panel offers nothing), whether the keyring is stored
// unencrypted, can be locked, is keys' own vault, and the seconds until that
// one locks by itself (0 when it won't).
function parseInstalled(text) {
  var data = parsed(text)
  if (!data || typeof data !== "object") data = {}
  var n = data.locksIn
  return {
    installed: typeof data.installed === "boolean" ? data.installed : null,
    plaintext: data.plaintext === true,
    lockable: data.lockable === true,
    vault: data.vault === true,
    locksIn: typeof n === "number" && n > 0 && n <= 30 * 86400 ? Math.ceil(n) : 0
  }
}

// Is a new password hard enough to guess? keyslib/strength.py says why these
// rules, and has the last word; tests/passwords.json holds both to the same.
var LENGTH = 15
var PIECES = 10
var WORDS = ["password", "passphrase", "motdepasse", "passwort", "contraseña", "iloveyou", "letmein", "welcome",
  "bienvenue", "sunshine", "princess", "football", "baseball", "superman", "batman", "dragon", "monkey",
  "master", "shadow", "michael", "trustno1", "secret", "changeme", "administrator", "admin", "login",
  "user", "test", "omarchy", "linux", "apikeys", "keys", "p@ssw0rd", "passw0rd", "thisis", "christopher",
  "alexander", "jennifer", "jessica"]
var ROWS = ["abcdefghijklmnopqrstuvwxyz", "01234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm", "azertyuiop",
  "qsdfghjklm", "wxcvbn", "qwertzuiop", "yxcvbnm", "1qaz2wsx3edc4rfv5tgb6yhn7ujm", "!@#$%^&*()",
  "1q2w3e4r5t6y7u8i9o0p", "q1w2e3r4t5y6u7i8o9p0", "1a2b3c4d5e6f7g8h9i0j", "a1b2c3d4e5f6g7h8i9j0", "147258369",
  "789456123"]
var FAMOUS = ["correcthorsebatterystaple", "tobeornottobethatisthequestion", "thequickbrownfoxjumpsoverthelazydog",
  "thequickbrownfox", "loremipsumdolorsitamet", "maytheforcebewithyou"]
var ALL_ROWS = ROWS.concat(ROWS.map(function(row) { return row.split("").reverse().join("") }))

function stretch(chars, i) {
  var n, longest = 1, text = chars.join(""), rest = chars.slice(i).join(""), at = text.length - rest.length
  WORDS.forEach(function(word) { if (rest.indexOf(word) === 0) longest = Math.max(longest, word.length) })
  for (n = 1; i + n < chars.length && chars[i + n] === chars[i]; n++) {}
  longest = Math.max(longest, n)
  for (n = 3; i + n <= chars.length; n++) {
    var part = chars.slice(i, i + n).join("")
    if (text.indexOf(part) === at && !ALL_ROWS.some(function(row) { return row.indexOf(part) >= 0 })) break
    longest = Math.max(longest, n)
  }
  return longest
}

// Characters, not UTF-16 halves: an emoji is one, as for `keys`. By hand, as
// Qt's Array.from splits them and Node's doesn't.
function characters(text) { return text.match(/[\ud800-\udbff][\udc00-\udfff]|[\s\S]/g) || [] }

function pieces(password) {
  var chars = characters(password.toLowerCase())
  var once = chars.filter(function(c, i) { return c !== chars[i - 1] })  // 112233 is 123
  return Math.min(countPieces(chars), countPieces(once))
}

function countPieces(chars) {
  var i = 0, count = 0
  while (i < chars.length) { i += stretch(chars, i); count++ }
  return count
}

// {why: "short", "easy" or "" when it will do; level: 0 to 1, for the bar}
function strength(password) {
  var text = String(password || "").normalize("NFC"), chars = characters(text), length = chars.length
  var count = pieces(chars.slice(0, 256).join(""))
  var easy = count < PIECES || FAMOUS.indexOf(text.toLowerCase().replace(/[^a-z]/g, "")) >= 0
  return { why: length < LENGTH ? "short" : easy ? "easy" : "",
    level: Math.min(length / LENGTH, easy ? Math.min(count / PIECES, 0.8) : 1) }
}

// Whether `keys` failed because the keyring is locked (its message, on stderr).
function isLocked(stderr) {
  return /^keys: the keyring is locked\b/m.test(String(stderr || ""))
}

// install.sh's first failed check ("  ✗ wl-clipboard: sudo pacman -S …"),
// as plain text, for the panel to show.
function setupProblem(output) {
  var lines = String(output || "").split("\n")
  for (var i = 0; i < lines.length; i++) {
    var m = /^\s*\u2717\s+(.+)$/.exec(lines[i].replace(/\x1b\[[0-9;]*m/g, ""))
    if (m) return m[1].trim().slice(0, 160)
  }
  return ""
}

// The list with keys that need attention first, most serious first; the
// rest keep their order.
var ATTENTION_RANK = { invalid: 0, refused: 0, expired: 1, today: 2, soon: 3, "": 4 }
function byAttention(entries, today) {
  return entries.map(function(e, i) { return { e: e, i: i, r: ATTENTION_RANK[attention(e, today).kind] } })
    .sort(function(a, b) { return a.r - b.r || a.i - b.i })
    .map(function(x) { return x.e })
}

// keys >= 1.1 sends a `projects` list; 1.0 sent one `project` string.
function projects(raw) {
  var list = Array.isArray(raw.projects) ? raw.projects : field(raw.project).split(",")
  var out = []
  for (var i = 0; i < list.length && out.length < 16; i++) {
    var tag = field(list[i]).trim()
    if (TAG.test(tag) && out.indexOf(tag) < 0) out.push(tag)
  }
  return out
}

// What a row says under the name: "OpenRouter · inkling, detector".
// `notes` (when it expires...) come before what can be long: the row may be cut.
function subtitle(entry, withoutProvider, notes) {
  var parts = []
  if (entry.provider && !withoutProvider) parts.push(entry.provider)
  parts = parts.concat((notes || []).filter(function(note) { return note !== "" }))
  if (entry.projects.length) parts.push(entry.projects.join(", "))
  // A key its provider accepted at the last `keys check`: ✓ and what it said.
  if (entry.check && entry.check.status === "ok") parts.push("✓ " + (entry.check.detail || "works"))
  return parts.join(" · ")
}

// The masked hint ("…a3f2") goes into notifications, whose body Omarchy
// renders as styled text: characters markup could use are shown as dots.
function displayHint(value) {
  return field(value).slice(0, 16).replace(/[\s<>&"']/g, "•")
}

// Text that reached the search line some other way than typing (a
// middle-click paste, an input method) and looks like a key, not a search.
var KEY_PREFIX = /^(sk-|sk_|hf_|gsk_|xai-|AIza|r8_|pplx-|tvly-|ghp_|gho_|ghs_|github_pat_|fw_|nvapi-|csk-|pa-|glpat-|xox[abp]-|kilo_(pat|bot)_)/
function looksLikeKey(text) {
  var t = String(text || "").trim()
  if (t.length > 64) return true
  return t.length >= 16 && !/\s/.test(t) && KEY_PREFIX.test(t)
}

// As detect.py's looks_like_secret(): a key in the place of a word.
function looksLikeSecret(text) {
  var t = String(text || "")
  if (looksLikeKey(t)) return true
  var digits = (t.match(/[0-9]/g) || []).length
  var letters = (t.match(/[A-Za-z]/g) || []).length
  if (t.length >= 24 && digits >= 4 && letters >= 8) return true
  return t.length >= 16 && digits >= 2 && /[a-z]/.test(t) && /[A-Z]/.test(t) && !/[-._]/.test(t)
}

// Where `name` is in the list now, or `otherwise` if it's gone.
function indexOfName(list, name, otherwise) {
  for (var i = 0; i < list.length; i++) if (list[i].name === name) return i
  return Math.max(0, Math.min(otherwise, list.length - 1))
}

function field(value) {
  return typeof value === "string" ? value.slice(0, MAX_FIELD) : ""
}

// Subsequence fuzzy score of `query` in `text`, or -1 when it doesn't match.
// Consecutive characters and characters at the start of a word score more, so
// "or" ranks "openrouter" over "groq-ork" and "hfm" finds "hf-main".
function fuzzyScore(query, text) {
  var q = String(query).toLowerCase()
  var t = String(text).toLowerCase()
  if (q === "") return 0
  var score = 0
  var ti = 0
  var run = 0
  for (var qi = 0; qi < q.length; qi++) {
    var ch = q[qi]
    if (ch === " ") { run = 0; continue }
    var found = t.indexOf(ch, ti)
    if (found < 0) return -1
    var wordStart = found === 0 || /[\s._\/-]/.test(t[found - 1])
    run = found === ti && qi > 0 ? run + 1 : 0
    score += 1 + run * 3 + (wordStart ? 4 : 0) - Math.min(found - ti, 6) * 0.2
    ti = found + 1
  }
  // A prefix match of the whole query is what people usually mean.
  if (t.indexOf(q) === 0) score += 8
  else if (t.indexOf(q) > 0) score += 4
  return score
}

// Best score across the fields people search by; the name counts most.
function entryScore(query, entry) {
  var best = -1
  var projectText = entry.projects.join(" ")
  var fields = [[entry.name, 1.5], [entry.provider, 1.0], [projectText, 1.0], [entry.variable, 0.8],
                [entry.name + " " + entry.provider + " " + projectText, 0.9]]
  for (var p = 0; p < entry.projects.length; p++) fields.push([entry.projects[p], 1.0])
  for (var i = 0; i < fields.length; i++) {
    var s = fuzzyScore(query, fields[i][0])
    if (s >= 0) best = Math.max(best, s * fields[i][1])
  }
  return best
}

// Entries matching `query`, best first; all of them in list order when empty.
function filter(entries, query) {
  var q = String(query || "").trim()
  if (q === "") return entries.slice()
  var scored = []
  for (var i = 0; i < entries.length; i++) {
    var s = entryScore(q, entries[i])
    if (s >= 0) scored.push({ entry: entries[i], score: s, index: i })
  }
  scored.sort(function(a, b) { return b.score - a.score || a.index - b.index })
  return scored.map(function(x) { return x.entry })
}

function moveSelection(index, delta, count) {
  if (count <= 0) return 0
  return Math.max(0, Math.min(count - 1, index + delta))
}

// ---- Saving the copied key.
//
// `keys _sniff` says what the clipboard holds as a would-be key: provider,
// suggested name, variable, masked hint. Never the key: the panel doesn't
// hold secrets, and `keys add -c` reads the clipboard itself.
function parseSniff(text) {
  var data = parsed(text)
  if (!data || typeof data !== "object") return null
  if (data.ok !== true) {
    return { ok: false, reason: data.reason === "not-a-key" ? "not-a-key" : "empty" }
  }
  var hint = field(data.hint)
  if (!/^[^\s]{1,12}$/.test(hint)) return null
  var provider = field(data.provider)
  return {
    ok: true,
    provider: PROVIDER.test(provider) ? provider : "",
    name: NAME.test(field(data.name)) ? data.name : "",
    variable: VARIABLE.test(field(data["var"])) ? data["var"] : "",
    hint: hint
  }
}

// What the user typed in the save form, cleaned: comma-separated tags for
// projects, or a provider name. Returns null when it can't be valid, so the
// panel says so before running anything.
function cleanProjects(text) {
  var tags = String(text || "").split(/[,\s]+/).filter(function(t) { return t !== "" })
  for (var i = 0; i < tags.length; i++)
    if (!TAG.test(tags[i])) return null
  return tags.join(",")
}

function cleanProvider(text) {
  var p = String(text || "").trim()
  return PROVIDER.test(p) && !looksLikeSecret(p) ? p : null
}

// The argv for saving. --expect-hint makes `keys` refuse if the clipboard
// changed since it was sniffed, so what's saved is what the panel showed.
function addCommand(bin, sniff, input, expires) {
  var argv = [bin, "add", "--from-clipboard", "--expect-hint", sniff.hint]
  if (!sniff.provider) {
    var provider = cleanProvider(input)
    if (provider === null) return null
    argv.push("--provider", provider)
  } else {
    var tags = cleanProjects(input)
    if (tags === null) return null
    if (tags !== "") argv.push("--project", tags)
  }
  if (expires) argv.push("--expires", expires)
  return argv
}

// "Added openrouter: OpenRouter …" -> "openrouter"
function savedName(stdout) {
  var m = /^(?:Added|Replaced) ([A-Za-z0-9][A-Za-z0-9._-]{0,63}):/m.exec(String(stdout || ""))
  return m ? m[1] : ""
}

// The local path of a file in this plugin, from Qt.resolvedUrl's file:// URL.
function localPath(url) {
  return decodeURIComponent(String(url).replace(/^file:\/\//, ""))
}

if (typeof module !== "undefined") {
  module.exports = { parseEntries: parseEntries, fuzzyScore: fuzzyScore, filter: filter, subtitle: subtitle,
                     moveSelection: moveSelection, localPath: localPath, parseSniff: parseSniff,
                     cleanProjects: cleanProjects, cleanProvider: cleanProvider, addCommand: addCommand,
                     savedName: savedName, displayHint: displayHint, looksLikeKey: looksLikeKey,
                     parseCheck: parseCheck, parseCheckResult: parseCheckResult, daysLeft: daysLeft,
                     attention: attention, summary: summary, byAttention: byAttention,
                     parseRemindStatus: parseRemindStatus, barMark: barMark,
                     parseInstalled: parseInstalled, strength: strength, isLocked: isLocked,
                     setupProblem: setupProblem, indexOfName: indexOfName,
                     looksLikeSecret: looksLikeSecret, expiry: expiry,
                     nextSpan: nextSpan, expiryCommand: expiryCommand }
}
