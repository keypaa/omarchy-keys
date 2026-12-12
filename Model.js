.pragma library

// Pure logic for the keys panel: parsing `keys list --json` and fuzzy search.
// Nothing here touches QML items, so tests/test_model.js runs it under node.

var MAX_KEYS = 500
var MAX_FIELD = 64

// `keys list --json` output -> a bounded, validated list. The CLI is ours,
// but the panel treats its output like any other input.
function parseEntries(text) {
  var data
  try { data = JSON.parse(String(text || "")) } catch (e) { return null }
  if (!Array.isArray(data)) return null
  var out = []
  for (var i = 0; i < data.length && out.length < MAX_KEYS; i++) {
    var raw = data[i]
    if (!raw || typeof raw !== "object") continue
    var name = field(raw.name)
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(name)) continue
    out.push({
      name: name,
      provider: field(raw.provider),
      projects: projects(raw),
      variable: /^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(field(raw["var"])) ? raw["var"] : "",
      hint: field(raw.hint),
      expires: field(raw.expires),
      expiry: ["", "ok", "soon", "expired"].indexOf(raw.expiry) >= 0 ? raw.expiry : ""
    })
  }
  return out
}

// keys >= 1.1 sends a `projects` list; 1.0 sent one `project` string.
function projects(raw) {
  var list = Array.isArray(raw.projects) ? raw.projects : field(raw.project).split(",")
  var out = []
  for (var i = 0; i < list.length && out.length < 16; i++) {
    var tag = field(list[i]).trim()
    if (/^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$/.test(tag) && out.indexOf(tag) < 0) out.push(tag)
  }
  return out
}

// What a row says under the name: "OpenRouter · inkling, detector".
function subtitle(entry) {
  var parts = []
  if (entry.provider) parts.push(entry.provider)
  if (entry.projects.length) parts.push(entry.projects.join(", "))
  return parts.join(" · ")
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

// The local path of a file in this plugin, from Qt.resolvedUrl's file:// URL.
function localPath(url) {
  return decodeURIComponent(String(url).replace(/^file:\/\//, ""))
}

if (typeof module !== "undefined") {
  module.exports = { parseEntries: parseEntries, fuzzyScore: fuzzyScore, filter: filter, subtitle: subtitle,
                     moveSelection: moveSelection, localPath: localPath }
}
