// Search: the ask box matches as you type, in the page, over the lines this lens already
// holds. Words are terms; by: prov: cat: in: is: are facets, and facets alone are a search.
// Nothing here calls the server (Enter does, in viz.js) and every string from the memory
// reaches the page through textContent.
import { U, fmtDate } from "./model.js";
import { palette, inkOf } from "./render.js";
import { el, glyphEl } from "./panel.js";

const FACETS = ["by", "prov", "cat", "in", "is"];
const PROV_FACTOR = { stated: 1, inferred: 0.9, hunch: 0.8 };
export const slug = s => String(s || "").toLowerCase().replace(/[^a-z0-9/]+/g, "-").replace(/^-+|-+$/g, "");

export function parse(q) {
  const out = { raw: q, terms: [], by: [], prov: [], cat: [], in: [], is: [] };
  for (const tok of String(q || "").toLowerCase().split(/\s+/).filter(Boolean)) {
    const m = /^(by|prov|cat|in|is):(.+)$/.exec(tok);
    if (m) out[m[1]].push(m[2]); else out.terms.push(tok.replace(/^["“]+|["”]+$/g, "") || tok);
  }
  out.facets = FACETS.some(f => out[f].length);
  out.empty = !out.terms.length && !out.facets;
  out.text = out.terms.join(" ");            // what Enter sends to the server
  return out;
}
// the same query with one facet added, replaced or removed
export function withFacet(q, name, value) {
  const keep = String(q || "").split(/\s+/).filter(t => t && !t.toLowerCase().startsWith(name + ":"));
  if (value) keep.push(name + ":" + value);
  return keep.join(" ");
}

function index(M) {
  if (M.sx) return M.sx;
  let newest = "";
  for (const l of M.lines.values()) {
    const n = l.N;
    l.sBody = (l.body || "").toLowerCase();
    l.sCat = (l.cat || "").toLowerCase();
    l.sTitle = n ? (n.title || "").toLowerCase() : "";
    l.sHay = l.sBody + "\n" + l.sCat + "\n" + l.sTitle + "\n" + (n ? n.note.toLowerCase() : "");
    if ((l.date || "") > newest) newest = l.date;
  }
  const back = days => { const t = Date.parse(newest + "T00:00:00Z"); return isFinite(t) ? new Date(t - days * 864e5).toISOString().slice(0, 10) : ""; };
  for (const n of M.notes.values()) n.sName = ((n.title || "") + "\n" + n.note).toLowerCase();
  M.sx = { newest, d30: back(30), d180: back(180) };
  return M.sx;
}
const isWord = c => (c >= 48 && c <= 57) || (c >= 97 && c <= 122) || c > 127;
// 3 for a whole word, 2 for a word start, 1 for anywhere, 0 for nowhere
function wordHit(s, t) {
  let best = 0;
  for (let i = s.indexOf(t); i >= 0 && best < 3; i = s.indexOf(t, i + 1)) {
    const start = i === 0 || !isWord(s.charCodeAt(i - 1)), end = i + t.length >= s.length || !isWord(s.charCodeAt(i + t.length));
    best = Math.max(best, start && end ? 3 : start ? 2 : 1);
  }
  return best;
}

// every line that holds all the terms and passes every facet, best first
export function run(M, q, asof) {
  const X = index(M), P = typeof q === "string" ? parse(q) : q;
  const res = { q: P, hits: [], lit: new Map(), byNote: new Map(), byTerr: new Map(), sources: new Set(), names: [],
                prov: { stated: 0, inferred: 0, hunch: 0 }, kind: { human: 0, ai: 0, mixed: 0 }, rank: new Map(), mode: "typed" };
  if (P.empty) return res;
  // in: a vault, a folder, a sub-folder or a path prefix
  let inT = null, inV = null;
  if (P.in.length) {
    inT = new Set(); inV = new Set();
    for (const want of P.in.map(slug)) {
      for (const v of M.vaults) if (slug(v.id) === want || slug(v.name) === want) inV.add(v.id);
      for (const t of M.terrs) if (slug(t.name) === want || slug(t.label) === want || slug(t.id) === want) inT.add(t.id);
    }
  }
  const inOk = l => {
    if (!inT) return true;
    if (inV.has(l.vault) || (l.N && inT.has(l.N.terr))) return true;
    const f = slug(l.N ? l.N.folder : "");
    return P.in.some(w => { const s = slug(w); return s && (f === s || f.startsWith(s + "/") || f.split("/").includes(s)); });
  };
  const isOk = l => P.is.every(w => w === "superseded" ? l.superseded : w === "current" ? !l.superseded : w === "anchored" ? l.anchored
    : w === "human" || w === "person" ? l.kind === "human" : w === "ai" ? l.kind !== "human" : w === "mixed" ? l.kind === "mixed" : w === "changed" ? l.drift : false);
  for (const l of M.lines.values()) {
    if (asof && (l.date || "") > asof) continue;
    if (P.cat.length && !P.cat.includes(l.sCat)) continue;
    if (P.prov.length && !P.prov.includes(l.prov)) continue;
    if (P.by.length && !P.by.some(w => (l.actor || "").toLowerCase().includes(w))) continue;
    if (P.is.length && !isOk(l)) continue;
    if (!inOk(l)) continue;
    let s = 0, ok = true;
    for (const t of P.terms) {
      if (l.sHay.indexOf(t) < 0) { ok = false; break; }
      s += wordHit(l.sBody, t) || 1;
      if (t === l.sCat) s += 2;
      if (l.sTitle.indexOf(t) >= 0) s += 1;
    }
    if (!ok) continue;
    if (!P.terms.length) s = 1;
    s *= PROV_FACTOR[l.prov] || 0.8;
    if (l.superseded) s *= 0.5;
    if (l.date && l.date >= X.d30) s += 0.25; else if (l.date && l.date >= X.d180) s += 0.1;
    res.hits.push({ l, score: s });
  }
  res.hits.sort((a, b) => b.score - a.score || ((a.l.date || "") > (b.l.date || "") ? -1 : (a.l.date || "") < (b.l.date || "") ? 1 : 0) || (a.l.id < b.l.id ? -1 : 1));
  finish(M, res);
  // notes and sources named by the words, with no matching line
  if (P.terms.length && !P.by.length && !P.prov.length && !P.cat.length && !P.is.length) {
    for (const n of M.notes.values()) {
      if (res.byNote.has(n) || !P.terms.every(t => n.sName.indexOf(t) >= 0)) continue;
      if (inT && !(inV.has(n.vault) || inT.has(n.terr))) continue;
      res.names.push(n);
    }
    res.names.sort((a, b) => (a.type === b.type ? 0 : a.type === "note" ? -1 : 1) || (b.imp || b.cites || 0) - (a.imp || a.cites || 0) || (a.id < b.id ? -1 : 1));
  }
  return res;
}
// counts and sets that follow from the order of res.hits
function finish(M, res) {
  res.lit = new Map(); res.byNote = new Map(); res.byTerr = new Map(); res.sources = new Set(); res.rank = new Map();
  res.prov = { stated: 0, inferred: 0, hunch: 0 }; res.kind = { human: 0, ai: 0, mixed: 0 };
  res.hits.forEach((h, i) => {
    const l = h.l;
    res.lit.set(l.id, "gold"); res.rank.set(l.id, i);
    res.byNote.set(l.N, (res.byNote.get(l.N) || 0) + 1);
    res.prov[l.prov] = (res.prov[l.prov] || 0) + 1; res.kind[l.kind] = (res.kind[l.kind] || 0) + 1;
    for (const e of M.out.get(l.id) || []) if ((e.k === "ev" || (e.k === "rel" && e.name === "src")) && e.to[0] === "n") { const s = M.notes.get(e.to); if (s && s.src) res.sources.add(s.id); }
  });
  for (const [n, c] of res.byNote) {
    if (!n || !n.T) continue;
    const t = res.byTerr.get(n.T) || { lines: 0, notes: 0 };
    t.lines += c; t.notes++;
    res.byTerr.set(n.T, t);
  }
}
// the server's order for the same question: its hits first (a note-level hit stands for its
// matching lines), then what the page matched and the server did not return
export function serverOrder(M, res, hits) {
  const mine = new Map(res.hits.map(h => [h.l.id, h])), taken = new Set(), out = [];
  const take = h => { if (h && !taken.has(h.l.id)) { taken.add(h.l.id); out.push(h); } };
  for (const h of hits || []) {
    const loc = h.loc || {};
    if (!loc.vault || !loc.note) continue;
    if (loc.line_id) take(mine.get("l|" + loc.vault + "|" + loc.note + "|" + loc.line_id));
    else { const n = M.notes.get("n|" + loc.vault + "|" + loc.note); if (n) for (const l of n.L) take(mine.get(l.id)); }
  }
  const served = out.length;
  for (const h of res.hits) take(h);
  const r = Object.assign({}, res, { hits: out, mode: "server", served });
  finish(M, r);
  return r;
}

// ---- the results card --------------------------------------------------------------------------
const quote = P => P.terms.length ? "“" + P.terms.join(" ") + "”" : "";
function facetWords(P) {
  const out = [];
  for (const c of P.cat) out.push("of kind " + c);
  for (const p of P.prov) out.push(p === "hunch" ? "that are hunches" : "that are " + p);
  for (const b of P.by) out.push("written by " + b);
  for (const w of P.in) out.push("in " + w);
  for (const w of P.is) out.push(w === "human" || w === "person" ? "written by people" : w === "ai" ? "written by AIs" : w === "mixed" ? "written by AIs for people" : w === "anchored" ? "anchored to code" : "that are " + w);
  return out.join(", ");
}
export function headline(res) {
  const P = res.q, n = res.hits.length, notes = res.byNote.size, fw = facetWords(P);
  if (!n) return "Nothing " + (P.terms.length ? "speaks of " + quote(P) : "matches") + (fw ? " " + fw : "");
  const subject = U.plural(n, "line") + " in " + U.plural(notes, "note");
  if (P.terms.length) return subject + " " + (n === 1 ? "speaks" : "speak") + " of " + quote(P) + (fw ? ", " + fw : "");
  return subject + " " + fw;
}
export function subline(res, lens) {
  const n = res.hits.length;
  if (!n) return "in what " + lens + " may read. Sealed vaults are not searched.";
  const p = res.prov, k = res.kind, a = [], b = [];
  if (p.stated) a.push(U.num(p.stated) + " stated");
  if (p.inferred) a.push(U.num(p.inferred) + " inferred");
  if (p.hunch) a.push(U.plural(p.hunch, "hunch", "hunches"));
  if (k.human === n) b.push(n === 1 ? "by a person" : "all by people");
  else if (k.ai === n) b.push(n === 1 ? "by an AI" : "all by AIs");
  else {
    if (k.human) b.push(U.num(k.human) + " by people");
    if (k.ai) b.push(U.num(k.ai) + " by AIs");
    if (k.mixed) b.push(U.num(k.mixed) + " by AIs for people");
  }
  return a.concat(b).join(" · ");
}
// the line with the matched words marked
function marked(body, terms) {
  // (three rows are shown: a long line is taken up from just before its first match, so the match is in them)
  let s = body || "";
  const first = Math.min(...terms.map(t => { const i = s.toLowerCase().indexOf(t); return i < 0 ? 1e9 : i; }));
  if (first < 1e9 && first > 110) { const from = s.lastIndexOf(" ", first - 60); s = "… " + s.slice(from > 0 ? from + 1 : first - 60); }
  const low = s.toLowerCase(), spans = [];
  for (const t of terms) for (let i = low.indexOf(t); i >= 0; i = low.indexOf(t, i + t.length)) spans.push([i, i + t.length]);
  spans.sort((a, b) => a[0] - b[0]);
  const out = el("span", "body");
  let at = 0;
  for (const [a, b] of spans) {
    if (a < at) continue;
    if (a > at) out.append(document.createTextNode(s.slice(at, a)));
    out.append(el("mark", null, s.slice(a, b)));
    at = b;
  }
  if (at < s.length) out.append(document.createTextNode(s.slice(at)));
  return out;
}

// Builds the card. `on` holds what the card can do: on.answer(i) flies to answer i,
// on.hover(thing), on.within(territory) narrows the search to a folder, on.name(note).
export function renderResults(app, res, box, on) {
  const M = app.M, st = app.state, P = palette(st.theme, 1), kids = [];
  const head = el("div", "reshead");
  head.append(el("span", "eyebrow", "Answers"), el("span", "resmode", res.mode === "server" ? "ranked by the server" : res.mode === "asking" ? "asking the server…" : "matching as you type"));
  kids.push(head);
  kids.push(el("h2", "resline", headline(res)));
  kids.push(el("p", "ressub", subline(res, app.lensKey)));
  const body = el("div", "resbody");
  const rows = new Map();
  if (res.hits.length) {
    // where the answers live: one bar per folder, in its own ink
    const terrs = [...res.byTerr].sort((a, b) => b[1].lines - a[1].lines || (a[0].id < b[0].id ? -1 : 1)), max = terrs.length ? terrs[0][1].lines : 1;
    body.append(el("h3", null, "Where the answers live"));
    const where = el("div", "where" + (terrs.length > 8 ? " two" : ""));
    for (const [t, c] of terrs.slice(0, 12)) {
      const b = el("button", "wbar");
      b.type = "button";
      const bar = el("span", "b"), fill = el("i");
      fill.style.width = Math.max(3, Math.round(100 * c.lines / max)) + "%";
      fill.style.background = U.css(inkOf(P, t));
      bar.append(fill);
      b.append(el("span", "t", t.label), bar, el("span", "n", U.num(c.lines)));
      b.title = U.plural(c.lines, "line") + " in " + U.plural(c.notes, "note");
      b.addEventListener("click", () => on.within(t));
      b.addEventListener("mouseenter", () => on.hover({ type: t.single ? "vault" : "terr", obj: t.single ? t.V : t }));
      b.addEventListener("mouseleave", () => on.hover(null));
      where.append(b);
    }
    if (terrs.length > 12) where.append(el("div", "meta", "and " + U.plural(terrs.length - 12, "more folder")));
    body.append(where);
    body.append(el("h3", null, "Answers"));
    const list = el("div", "answers");
    body.append(list);
    let shown = 0, alsoAt = res.mode === "server" && res.served < res.hits.length ? res.served : -1;
    const more = () => {
      const upto = Math.min(res.hits.length, shown + 40);
      for (; shown < upto; shown++) {
        const i = shown, l = res.hits[i].l, n = l.N;
        if (i === alsoAt) list.append(el("div", "grp", alsoAt ? "also contains the words" : "the server returned none of these; they contain the words"));
        const b = el("button", "ans" + (l.superseded ? " struck" : ""));
        b.type = "button";
        const top = el("span", "top");
        if (i < 9) top.append(el("span", "badge", String(i + 1)));
        top.append(el("span", "cat", l.cat || "line"));
        if (l.superseded) top.append(el("span", "was", "superseded"));
        const meta = el("span", "sub");
        meta.append(glyphEl(app, l));
        if (n && n.T && !n.T.single) { const f = el("span", "folder", n.T.label); f.style.color = U.css(inkOf(P, n.T)); meta.append(f, document.createTextNode(" · ")); }
        else if (n && n.V && !M.oneVault) meta.append(el("span", "folder", n.V.name), document.createTextNode(" · "));
        const src = new Set();
        for (const e of M.out.get(l.id) || []) if ((e.k === "ev" || (e.k === "rel" && e.name === "src")) && e.to[0] === "n") { const s = M.notes.get(e.to); if (s && s.src) src.add(s.id); }
        meta.append(document.createTextNode([n ? n.title || n.note : l.note, l.actor, l.date ? fmtDate(l.date).replace(/ /g, "\u00a0") : null].filter(Boolean).join(" · ")));
        if (src.size) top.append(el("span", "rests", "rests on " + U.plural(src.size, "source")));
        b.append(top, marked(l.body, res.q.terms), meta);
        b.addEventListener("click", () => on.answer(i));
        b.addEventListener("mouseenter", () => on.hover({ type: "line", obj: l }));
        b.addEventListener("mouseleave", () => on.hover(null));
        rows.set(i, b);
        list.append(b);
      }
    };
    more();
    body.addEventListener("scroll", () => { if (shown < res.hits.length && body.scrollTop + body.clientHeight > body.scrollHeight - 240) more(); });
    res.ensure = i => { while (shown <= i && shown < res.hits.length) more(); return rows.get(i); };
  } else res.ensure = () => null;
  if (res.names.length) {
    body.append(el("h3", null, "By name"));
    const list = el("div", "list");
    for (const n of res.names.slice(0, 30)) {
      const b = el("button", "item nolead");
      b.type = "button";
      const main = el("span", "main", n.title || n.note);
      main.append(el("span", "sub", n.vault + " / " + n.note));
      b.append(main, el("span", "right", n.type === "source" ? "raw source" : U.plural(n.L.length, "line")));
      b.addEventListener("click", () => on.name(n));
      b.addEventListener("mouseenter", () => on.hover({ type: n.type, obj: n }));
      b.addEventListener("mouseleave", () => on.hover(null));
      list.append(b);
    }
    if (res.names.length > 30) list.append(el("div", "meta", "and " + U.num(res.names.length - 30) + " more"));
    body.append(list);
  }
  if (!res.hits.length && !res.names.length) body.append(el("p", "meta", "Try fewer words, or a facet: cat:decision, prov:inferred, by:agent, in:a-folder, is:superseded."));
  kids.push(body);
  box.replaceChildren(...kids);
  res.rows = rows;
}
