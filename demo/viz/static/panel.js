// The detail panel: one card per kind of thing. Every string from the memory goes in
// through textContent; nothing is parsed as HTML. The cards are built from the graph the
// page already holds; a line's card then asks /api/node, as the lens, whether its code
// anchors have drifted since.
import { U, fmtDate, chainOf, restsOn, PROV_WORD, KIND_WORD, folderName } from "./model.js";
import { palette, lineColor, drawGlyph, inkOf } from "./render.js";

export function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
}
function btn(cls, onClick) {
  const b = el("button", cls);
  b.type = "button";
  if (onClick) b.addEventListener("click", onClick);
  return b;
}
// a line's glyph as a small canvas
export function glyphEl(app, line) {
  const c = el("canvas", "gl");
  c.width = 28; c.height = 28;
  c.setAttribute("role", "img");
  c.setAttribute("aria-label", (KIND_WORD[line.kind] || "an AI") + ", " + (PROV_WORD[line.prov] || line.prov) + (line.superseded ? ", superseded" : ""));
  const ctx = c.getContext("2d"), P = palette(app.state.theme, app.state.nightSide || 0);
  ctx.scale(2, 2);
  drawGlyph(ctx, 7, 7, line.anchored ? 3 : 4.2, line, U.css(lineColor(P, app.M, line, app.state.color)), U.css(P.panel), 0);
  return c;
}
function hoverable(app, node, thing) {
  node.addEventListener("mouseenter", () => app.setHover(thing, true));
  node.addEventListener("mouseleave", () => app.setHover(null, true));
  node.addEventListener("focus", () => app.setHover(thing, true));
  node.addEventListener("blur", () => app.setHover(null, true));
  return node;
}
function section(kids, title) { kids.push(el("h3", null, title)); }
function lineItem(app, l, opts) {
  opts = opts || {};
  const b = hoverable(app, btn("item" + (l.superseded ? " struck" : "") + (opts.current ? " current" : ""), () => app.select({ type: "line", obj: l })), { type: "line", obj: l });
  const main = el("span", "main");
  main.append(el("span", "cat", l.cat || ""), el("span", "body", l.body || ""));
  main.append(el("span", "sub", [opts.where ? l.N.title : null, l.actor, l.prov, l.date ? fmtDate(l.date).replace(/ /g, "\u00a0") : null].filter(Boolean).join(" · ")));
  b.append(glyphEl(app, l), main);
  return b;
}
function noteItem(app, n, right, sub) {
  const b = hoverable(app, btn("item nolead", () => app.select({ type: n.type, obj: n })), { type: n.type, obj: n });
  const main = el("span", "main", n.title || n.note);
  if (sub) main.append(el("span", "sub", sub));
  b.append(main, el("span", "right", right || ""));
  return b;
}
function splitBar(title, parts) {       // parts: [[label, count, class]]
  const total = parts.reduce((s, p) => s + p[1], 0);
  const box = el("div", "split");
  if (!total) return box;
  const bar = el("div", "bar"), lg = el("div", "legend");
  for (const [label, n, cls] of parts) {
    if (!n) continue;
    const s = el("span", cls);
    s.style.flexGrow = String(n);
    bar.append(s);
    const item = el("span");
    item.append(el("i", cls), document.createTextNode(U.num(n) + " " + label));
    lg.append(item);
  }
  box.append(el("div", "meta", title), bar, lg);
  return box;
}
function splits(lines) {
  const prov = { stated: 0, inferred: 0, hunch: 0 }, kind = { human: 0, ai: 0, mixed: 0 };
  for (const l of lines) { prov[l.prov] = (prov[l.prov] || 0) + 1; kind[l.kind] = (kind[l.kind] || 0) + 1; }
  return [
    splitBar("How sure", [["stated", prov.stated, "b-stated"], ["inferred", prov.inferred, "b-inferred"], [prov.hunch === 1 ? "hunch" : "hunches", prov.hunch, "b-hunch"]]),
    splitBar("Who wrote", [["by people", kind.human, "b-human"], ["by AIs", kind.ai, "b-ai"], ["by AIs for people", kind.mixed, "b-mixed"]]),
  ];
}
function fields(rows) {
  const t = el("table", "fields");
  for (const [k, v] of rows) {
    if (v === null || v === undefined || v === "") continue;
    const tr = el("tr"), td = el("td");
    if (v instanceof Node) td.append(v); else if (Array.isArray(v)) td.append(...v); else td.textContent = String(v);
    tr.append(el("th", null, k), td);
    t.append(tr);
  }
  return t;
}
function more(list, limit, make) {      // the first `limit` now, the rest on request
  const box = el("div", "list");
  let shown = 0;
  const add = () => {
    const next = list.slice(shown, shown + limit);
    shown += next.length;
    for (const x of next) box.insertBefore(make(x), box.lastChild && box.lastChild.classList.contains("more") ? box.lastChild : null);
    if (shown >= list.length && moreBtn.parentNode) moreBtn.remove();
    else moreBtn.textContent = "Show " + U.num(Math.min(limit, list.length - shown)) + " more of " + U.num(list.length - shown);
  };
  const moreBtn = btn("more", () => add());
  if (list.length > limit) box.append(moreBtn);
  add();
  return box;
}

// during a search: the lines of this note that match, best first, before anything else
function matching(app, n, kids, current) {
  const res = app.state.search;
  if (!res || !n || !res.byNote.has(n)) return;
  const hits = res.hits.filter(h => h.l.N === n);
  section(kids, hits.length === 1 ? "Line that matches" : "Lines that match");
  kids[kids.length - 1].classList.add("gold");
  const box = el("div", "list");
  for (const h of hits.slice(0, 20)) {
    const row = lineItem(app, h.l, { current: h.l === current }), i = res.rank.get(h.l.id);
    if (i !== undefined && i < 9) { const b = el("span", "badge", String(i + 1)); row.querySelector(".main").prepend(b); }
    box.append(row);
  }
  if (hits.length > 20) box.append(el("div", "meta", "and " + U.num(hits.length - 20) + " more in the list of answers"));
  kids.push(box);
}

function lineCard(app, l, kids) {
  const M = app.M, n = l.N;
  kids.push(el("div", "eyebrow", "Line · in " + (n ? n.title : l.note)));
  kids.push(el("blockquote", l.superseded ? "struck" : null, l.body || ""));
  const tags = el("div", "tags");
  tags.append(el("span", "tag cat", l.cat || "line"), el("span", "tag", PROV_WORD[l.prov] || l.prov));
  if (l.replaces) tags.append(el("span", "tag", l.replaces === 1 ? "replaces an earlier line" : "replaces " + l.replaces + " earlier lines"));
  if (l.superseded) tags.append(el("span", "tag", "superseded"));
  if (l.anchored) tags.append(el("span", "tag" + (l.drift ? " changed" : " ok"), l.drift ? "code changed since written" : "anchored to code"));
  kids.push(tags);
  const who = el("span");
  who.append(glyphEl(app, l), el("span", "mono", l.actor || ""));
  const chain = (l.chain || []).slice(0, -1);
  const owners = Object.entries(l.owners || {}).map(([k, v]) => k === l.actor ? v : k + " → " + v).join("; ");
  const v = l.valid || {}, a0 = (l.anc || [])[0];
  const lives = btn("mono", () => app.select({ type: "note", obj: n }));
  lives.textContent = l.vault + " / " + l.note;
  kids.push(fields([
    ["Written by", who],
    ["Acting for", chain.length ? el("span", "mono", chain.join(" › ")) : null],
    ["Belongs to", owners ? el("span", "mono", owners) : null],
    ["Model", l.model ? el("span", "mono", l.model) : null],
    ["Written", l.date ? fmtDate(l.date) : null],
    ["In effect", v.from ? (v.to ? fmtDate(v.from) + " → " + fmtDate(v.to) : "since " + fmtDate(v.from)) : null],
    // (beside the chip that says the code changed: what it was written against, and where the code is now)
    ["Anchored to", a0 ? el("span", "mono", (a0.symbol || String(a0.to).split("|").pop())) : null],
    ["Written at", a0 && a0.commit ? el("span", "mono", String(a0.commit).slice(0, 8) + (a0.head && a0.head !== a0.commit ? "  →  head " + String(a0.head).slice(0, 8) : "")) : null],
    ["Line id", el("span", "mono", l.line_id)],
    ["Lives in", n ? lives : null],
  ]));
  matching(app, n, kids, l);
  const ch = chainOf(M, l);
  if (ch.length > 1) {
    section(kids, "Layers of this belief");
    const box = el("div", "layers");
    ch.slice().reverse().forEach((o, i) => {
      const b = hoverable(app, btn("layer " + (i === 0 ? "top" : "buried") + (o === l ? " current" : ""), () => app.select({ type: "line", obj: o })), { type: "line", obj: o });
      b.append(el("span", "body", o.body || ""));
      const vv = o.valid || {};
      b.append(el("span", "sub", [i === 0 ? "current" : "buried", o.actor, vv.from ? (vv.to ? fmtDate(vv.from) + " → " + fmtDate(vv.to) : "since " + fmtDate(vv.from)) : (o.date ? fmtDate(o.date) : null)].filter(Boolean).join(" · ")));
      box.append(b);
    });
    kids.push(box);
  }
  const { src, ev, anc } = restsOn(M, l);
  const rests = () => {
    if (!src.length) return;
    section(kids, "Rests on");
    const box = el("div", "list");
    for (const s of src) box.append(noteItem(app, s, s.date ? fmtDate(s.date) : "", s.vault + " / " + s.note));
    kids.push(box);
  };
  // (for a line an AI wrote, what it had read is the first thing to know)
  if (l.kind === "human") rests();
  section(kids, "The writer had read");
  const evs = ev.filter(t => t !== n);
  if (evs.length || ev.length) {
    const box = el("div", "list");
    for (const t of ev) {
      if (t.type === "line") box.append(lineItem(app, t, { where: true }));
      else if (t.type === "code") {
        const b = hoverable(app, btn("item nolead", () => app.select({ type: "code", obj: t })), { type: "code", obj: t });
        b.append(el("span", "main mono", t.repo.split("/").slice(-1)[0] + " / " + t.path), el("span", "right", "code"));
        box.append(b);
      } else box.append(noteItem(app, t, t.type === "source" ? "source" : U.plural(t.L.length, "line"), t === n ? "this note, as it stood" : t.vault + " / " + t.note));
    }
    kids.push(box);
  } else kids.push(el("p", "meta", "Nothing was recorded that this reader may see."));
  if (l.kind !== "human") rests();
  if (anc.length) {
    section(kids, "Code");
    const box = el("div");
    box.dataset.role = "code";
    for (const e of anc) box.append(anchorRow(app, e));
    kids.push(box);
  }
  const others = n ? n.L.filter(o => o !== l) : [];
  if (others.length) {
    section(kids, "Other lines in this note");
    kids.push(more(others, 12, o => lineItem(app, o)));
  }
}
function anchorRow(app, e) {
  const c = app.M.codeBy.get(e.to), parts = e.to.split("|");
  const box = el("div");
  box.append(fields([
    ["Symbol", e.symbol ? el("span", "mono", e.symbol) : null],
    ["File", el("span", "mono", (c ? c.repo : parts[1]) + " / " + (c ? c.path : parts[2]))],
    ["Written at", e.commit ? el("span", "mono", String(e.commit).slice(0, 8)) : null],
    ["Head now", e.head ? el("span", "mono", String(e.head).slice(0, 8)) : null],
  ]));
  const tags = el("div", "tags");
  tags.append(el("span", "tag " + (e.drift === "changed" ? "changed" : "ok"), e.drift === "changed" ? "changed since written" : e.drift ? String(e.drift) : "anchored"));
  box.append(tags);
  return box;
}

function noteCard(app, n, kids) {
  kids.push(el("div", "eyebrow", "Note · in " + (n.folder ? folderName(n.folder.split("/")[0]) : n.V.name)));
  kids.push(el("h2", null, n.title || n.note));
  kids.push(el("p", "path mono", n.vault + " / " + n.note));
  kids.push(el("p", "meta", [U.plural(n.L.length, "line"), U.plural(n.linked, "linked note"), n.date ? fmtDate(n.date) : null].filter(Boolean).join(" · ")));
  if (n.L.length) kids.push(...splits(n.L));
  matching(app, n, kids, null);
  section(kids, "Lines");
  if (n.L.length) kids.push(more(n.L, 60, l => lineItem(app, l)));
  else kids.push(el("p", "meta", "No lines yet."));
  const links = n.links.filter(x => x.other.type === "note");
  if (links.length) {
    section(kids, "Linked notes");
    const groups = new Map();
    for (const x of links.sort((a, b) => (b.out - a.out) || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))) {
      const k = (x.out ? "" : "← ") + x.name;
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(x.other);
    }
    for (const [k, list] of groups) {
      kids.push(el("div", "grp", k));
      kids.push(more(list, 8, o => noteItem(app, o, U.plural(o.L.length, "line"))));
    }
  }
  const srcs = new Map();
  for (const l of n.L) { const r = restsOn(app.M, l); for (const s of new Set(r.src.concat(r.ev.filter(t => t.type === "source")))) srcs.set(s, (srcs.get(s) || 0) + 1); }
  for (const x of n.links) if (x.other.type === "source" && !srcs.has(x.other)) srcs.set(x.other, 0);
  if (srcs.size) {
    section(kids, "Sources");
    const list = [...srcs].sort((a, b) => b[1] - a[1] || (a[0].id < b[0].id ? -1 : 1));
    kids.push(more(list, 12, ([s, c]) => noteItem(app, s, c ? U.plural(c, "line") : "", s.date ? fmtDate(s.date) : "")));
  }
}

function folderCard(app, t, kids) {
  const M = app.M;
  kids.push(el("div", "eyebrow", "Folder · in " + t.V.name));
  kids.push(el("h2", null, t.label));
  const dates = t.written.map(n => n.date).filter(Boolean).sort();
  kids.push(el("p", "meta", [U.plural(t.notes, "note"), U.plural(t.lines, "line"), dates.length ? (dates[0].slice(0, 7) === dates[dates.length - 1].slice(0, 7) ? fmtDate(dates[0].slice(0, 7)) : fmtDate(dates[0].slice(0, 7)) + " – " + fmtDate(dates[dates.length - 1].slice(0, 7))) : null].filter(Boolean).join(" · ")));
  if (t.about) kids.push(el("p", null, t.about));
  const lines = [];
  for (const n of t.written) for (const l of n.L) lines.push(l);
  if (lines.length) { kids.push(el("h3", null, "Who and how sure")); kids.push(...splits(lines)); }
  section(kids, "Chief notes");
  const box = el("div", "list");
  for (const id of (t.chief || []).slice(0, 8)) { const n = M.notes.get(id); if (n) box.append(noteItem(app, n, U.plural(n.L.length, "line"))); }
  kids.push(box);
  if ((t.cats || []).length) {
    section(kids, "Kinds of line");
    const max = Math.max(...t.cats.map(c => c[1])), ink = U.css(inkOf(palette(app.state.theme, app.state.nightSide || 0), t));
    for (const [c, nn] of t.cats.slice(0, 6)) {
      const row = el("div", "catbar"), bar = el("span", "b");
      bar.style.width = Math.max(2, Math.round(100 * nn / max)) + "%";
      bar.style.background = ink;
      const w = el("span", "track"); w.append(bar);
      row.append(el("span", "t", c === "supersedes" ? "replacement" : c), w, el("span", "n", U.num(nn)));
      kids.push(row);
    }
  }
  const named = t.dists.filter(d => d.name);
  if (named.length > 1 || (named.length === 1 && t.dists.length > 1)) {
    section(kids, "Sub-folders");
    const b2 = el("div", "list");
    for (const d of named) {
      const r = el("div", "item nolead");
      r.append(el("span", "main", folderName(d.name.split("~").pop())), el("span", "right", U.plural(d.notes, "note") + " · " + U.plural(d.lines, "line")));
      b2.append(r);
    }
    kids.push(b2);
  }
  if ((t.links || []).length) {
    section(kids, "Most linked folders");
    const b3 = el("div", "list");
    for (const [id, c] of t.links) {
      const o = M.terrBy.get(id);
      if (!o) continue;
      const b = hoverable(app, btn("item nolead", () => app.focus({ type: o.single ? "vault" : "terr", obj: o.single ? o.V : o })), { type: o.single ? "vault" : "terr", obj: o.single ? o.V : o });
      b.append(el("span", "main", o.single ? o.V.name : o.label), el("span", "right", U.plural(c, "link")));
      b3.append(b);
    }
    kids.push(b3);
  }
  if (t.written.length > 8) {
    section(kids, "All notes");
    kids.push(more(t.written.slice(8), 20, n => noteItem(app, n, U.plural(n.L.length, "line"))));
  }
}

function vaultCard(app, v, kids) {
  const M = app.M, lens = M.lens.key || M.lens.as;
  kids.push(el("div", "eyebrow", (v.sealed ? "Sealed vault" : "Vault") + " · " + v.kind));
  kids.push(el("h2", null, v.name));
  if (v.sealed) {
    kids.push(el("p", null, "Sealed to " + lens + ". The server tells this page nothing about it, counts included."));
    return;
  }
  const writes = (M.lens.write_vaults || []).includes(v.id);
  kids.push(el("p", "meta", lens + " reads" + (writes ? " and writes" : ", but does not write,") + " this vault"));
  kids.push(el("p", "meta", v.written.length ? [U.plural(v.written.length, "note"), U.plural(v.nLines, "line"), U.plural(v.sources.length, "raw source")].join(" · ") : "Nothing written yet."));
  const ids = v.avatars.map(a => a.id);
  if (ids.length) kids.push(fields([["Home of", el("span", "mono", ids.join(", "))]]));
  const single = v.terrs.length === 1 && v.terrs[0].single;
  if (!single && v.terrs.length) {
    section(kids, "Folders");
    const box = el("div", "list");
    for (const t of v.terrs) {
      const b = hoverable(app, btn("item nolead", () => app.focus({ type: "terr", obj: t })), { type: "terr", obj: t });
      const main = el("span", "main", t.label);
      main.append(el("span", "sub", t.about || ""));
      b.append(main, el("span", "right", U.plural(t.notes, "note") + " · " + U.plural(t.lines, "line")));
      box.append(b);
    }
    kids.push(box);
  } else if (single) {
    const t = v.terrs[0];
    section(kids, "Notes");
    kids.push(more(t.written, 30, n => noteItem(app, n, U.plural(n.L.length, "line"), n.folder ? folderName(n.folder) : "")));
    const lines = [];
    for (const n of t.written) for (const l of n.L) lines.push(l);
    if (lines.length) { kids.push(el("h3", null, "Who and how sure")); kids.push(...splits(lines)); }
    if ((t.links || []).length) {
      section(kids, "Most linked vaults");
      const b3 = el("div", "list");
      for (const [id, c] of t.links) {
        const o = M.terrBy.get(id);
        if (!o) continue;
        const b = hoverable(app, btn("item nolead", () => app.focus({ type: o.single ? "vault" : "terr", obj: o.single ? o.V : o })), { type: "vault", obj: o.V });
        b.append(el("span", "main", o.single ? o.V.name : o.label), el("span", "right", U.plural(c, "link")));
        b3.append(b);
      }
      kids.push(b3);
    }
  }
  if (v.sources.length) {
    section(kids, "Raw sources");
    kids.push(more(v.sources, 8, s => noteItem(app, s, s.cites ? U.plural(s.cites, "line") : "", s.date ? fmtDate(s.date) : "")));
  }
}

function sourceCard(app, s, kids) {
  kids.push(el("div", "eyebrow", "Raw source · in " + s.V.name));
  kids.push(el("h2", null, s.title || s.note));
  kids.push(el("p", "path mono", s.vault + " / " + s.note));
  const byNote = new Map();
  for (const l of s.citing) { if (!byNote.has(l.N)) byNote.set(l.N, []); byNote.get(l.N).push(l); }
  kids.push(el("p", "meta", [s.date ? fmtDate(s.date) : "undated", "cited by " + U.plural(s.citing.length, "line") + " in " + U.plural(byNote.size, "note")].join(" · ")));
  for (const [n, ls] of byNote) {
    section(kids, n.title || n.note);
    const box = el("div", "list");
    for (const l of ls) box.append(lineItem(app, l));
    kids.push(box);
  }
  const noteLinks = (app.M.inn.get(s.id) || []).filter(e => e.from[0] === "n").map(e => app.M.notes.get(e.from)).filter(Boolean);
  if (noteLinks.length) {
    section(kids, "Notes that link to it");
    kids.push(more([...new Set(noteLinks)], 12, n => noteItem(app, n, n.type === "note" ? U.plural(n.L.length, "line") : "source")));
  }
}

function identityCard(app, a, kids) {
  const M = app.M, v = M.vaultBy.get(a.slot);
  kids.push(el("div", "eyebrow", a.kind === "agent" ? "Identity · an AI agent" : "Identity · a person"));
  kids.push(el("h2", "mono", a.id));
  const home = v ? btn(null, () => app.focus({ type: "vault", obj: v })) : null;
  if (home) home.textContent = v.name + (v.sealed ? " (sealed to this lens)" : "");
  const calls = app.calls ? (app.calls.get(a.id) || 0) : 0;
  kids.push(fields([
    ["Kind", a.kind],
    ["Belongs to", a.owner ? el("span", "mono", a.owner) : null],
    ["Home vault", home],
    ["This lens", M.chain.has(a.id) ? "is in the chain you are seeing as" : null],
    ["Lines written", U.num(M.stats.authors.get(a.id) || 0) + " that this lens reads"],
    ["Calls seen", U.num(calls) + " this session"],
  ]));
}

function codeCard(app, thing, kids) {
  const M = app.M;
  if (thing.type === "repo") {
    const r = thing.obj;
    kids.push(el("div", "eyebrow", "Code · a repository"));
    kids.push(el("h2", null, r.id.split("/").slice(-2).join("/")));
    kids.push(el("p", "path mono", r.id));
    kids.push(el("p", "meta", U.plural(r.files, "file")));
    const anchored = r.files_.filter(c => !c.ambient);
    section(kids, "Files that lines are anchored to");
    if (!anchored.length) kids.push(el("p", "meta", "None this lens may see."));
    const box = el("div", "list");
    for (const c of anchored) {
      const b = hoverable(app, btn("item nolead", () => app.select({ type: "code", obj: c })), { type: "code", obj: c });
      b.append(el("span", "main mono", c.path), el("span", "right", ""));
      box.append(b);
    }
    kids.push(box);
    return;
  }
  const c = thing.obj;
  kids.push(el("div", "eyebrow", "Code · a file"));
  kids.push(el("h2", "mono", c.path));
  kids.push(el("p", "path mono", c.repo));
  const anc = (M.inn.get(c.id) || []).filter(e => e.k === "anc");
  section(kids, "Lines anchored here");
  if (!anc.length) kids.push(el("p", "meta", "None this lens may see."));
  for (const e of anc) {
    const l = M.lines.get(e.from);
    if (!l) continue;
    const box = el("div", "list");
    box.append(lineItem(app, l, { where: true }));
    kids.push(box, anchorRow(app, e));
  }
  const read = (M.inn.get(c.id) || []).filter(e => e.k === "ev").map(e => M.lines.get(e.from)).filter(Boolean);
  if (read.length) {
    section(kids, "Read by the writers of");
    const box = el("div", "list");
    for (const l of read) box.append(lineItem(app, l, { where: true }));
    kids.push(box);
  }
}

// a folder of a small vault: what it holds, read from the notes themselves
function districtCard(app, d, kids) {
  kids.push(el("div", "eyebrow", "Folder · in " + d.V.name));
  kids.push(el("h2", null, folderName(d.name.split("~").pop())));
  const dates = d.written.map(n => n.date).filter(Boolean).sort();
  kids.push(el("p", "meta", [U.plural(d.notes, "note"), U.plural(d.lines, "line"), dates.length ? (dates[0].slice(0, 7) === dates[dates.length - 1].slice(0, 7) ? fmtDate(dates[0].slice(0, 7)) : fmtDate(dates[0].slice(0, 7)) + " – " + fmtDate(dates[dates.length - 1].slice(0, 7))) : null].filter(Boolean).join(" · ")));
  const lines = [];
  for (const n of d.written) for (const l of n.L) lines.push(l);
  if (lines.length) { kids.push(el("h3", null, "Who and how sure")); kids.push(...splits(lines)); }
  section(kids, "Notes");
  const notes = d.written.slice().sort((a, b) => (b.imp || 0) - (a.imp || 0) || (a.id < b.id ? -1 : 1));
  kids.push(more(notes, 20, n => noteItem(app, n, U.plural(n.L.length, "line"))));
}

let seq = 0;
export function showPanel(app, thing) {
  const panel = document.getElementById("panel");
  const my = ++seq;
  if (!thing) { panel.hidden = true; panel.replaceChildren(); document.body.classList.remove("panel-open"); return; }
  const close = btn("close", () => app.closePanel());
  close.textContent = "×";
  close.setAttribute("aria-label", "Close");
  const kids = [close];
  if (thing.type === "line") lineCard(app, thing.obj, kids);
  else if (thing.type === "note") noteCard(app, thing.obj, kids);
  else if (thing.type === "terr") folderCard(app, thing.obj, kids);
  else if (thing.type === "dist") districtCard(app, thing.obj, kids);
  else if (thing.type === "vault") vaultCard(app, thing.obj, kids);
  else if (thing.type === "source") sourceCard(app, thing.obj, kids);
  else if (thing.type === "identity") identityCard(app, thing.obj, kids);
  else codeCard(app, thing, kids);
  panel.replaceChildren(...kids);
  panel.hidden = false;
  panel.scrollTop = 0;
  document.body.classList.add("panel-open");
  if (thing.type === "line" && thing.obj.anchored && !app.still) refreshDrift(app, thing.obj, panel, () => my === seq);
}

// the line's anchors as the server sees them now
async function refreshDrift(app, l, panel, current) {
  try {
    const q = new URLSearchParams({ lens: app.lensKey, vault: l.vault, note: l.note, line_id: l.line_id });
    const r = await fetch("/api/node?" + q.toString());
    if (!r.ok || !current()) return;
    const d = await r.json();
    const box = panel.querySelector('[data-role="code"]');
    if (!box || !current()) return;
    const rows = [];
    for (const e of d.edges || []) {
      if (e.kind !== "anchor") continue;
      const t = e.to || {}, dr = e.drift || {}, id = "c|" + t.repo + "|" + t.path, was = (l.anc || []).find(a => a.to === id) || {};
      rows.push(anchorRow(app, { to: id, symbol: t.symbol, commit: t.commit, head: dr.head || was.head || null, drift: dr.drift || was.drift || null }));
    }
    if (rows.length) box.replaceChildren(...rows);
  } catch (e) { /* the card keeps what the graph said */ }
}
