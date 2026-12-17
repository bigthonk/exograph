// The page's model of one lens's graph (/api/graph, version 2): indexes, counts and the
// small helpers every other module uses. Nothing here draws. Every string that came from
// the memory stays a string: it reaches the page through textContent or canvas text only.

export const U = {
  clamp: (x, a, b) => x < a ? a : x > b ? b : x,
  lerp: (a, b, t) => a + (b - a) * t,
  ease: t => t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t),
  easeOut: t => 1 - Math.pow(1 - U.clamp(t, 0, 1), 3),
  hash(s) {
    let h = 2166136261 >>> 0;
    for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  },
  num: n => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ","),
  plural: (n, one, many) => U.num(n) + " " + (n === 1 ? one : (many || one + "s")),
  trim: (s, n) => s.length > n ? s.slice(0, n - 1).replace(/\s+\S*$/, "") + "…" : s,
  rgb(hex) { const n = parseInt(hex.slice(1), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; },
  // a of colour c1 over c2, both [r, g, b]
  mix: (c1, c2, a) => [c1[0] * a + c2[0] * (1 - a), c1[1] * a + c2[1] * (1 - a), c1[2] * a + c2[2] * (1 - a)],
  css: (c, a) => a === undefined || a >= 1 ? `rgb(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])})`
    : `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${Math.max(0, a).toFixed(3)})`,
};

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export function fmtDate(d) {
  const m = /^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?/.exec(d || "");
  if (!m) return d || "";
  if (m[3]) return (+m[3]) + " " + MONTHS[+m[2] - 1] + " " + m[1];
  if (m[2]) return MONTHS[+m[2] - 1] + " " + m[1];
  return m[1];
}
export function fmtMonth(d) {
  const m = /^(\d{4})-(\d{2})/.exec(d || "");
  return m ? MONTHS[+m[2] - 1] + " " + m[1] : "";
}
export const PROV_WORD = { stated: "stated outright", inferred: "inferred", hunch: "a hunch" };
export const KIND_WORD = { human: "a person", ai: "an AI", mixed: "an AI for a person" };

// "team/platform" -> "team / platform": the vault's name as the page writes it
export const vaultName = v => v.split("/").join(" / ");
// folder name as a list writes it: "-_" to spaces, first letter up when it has no capital
export function folderName(s) {
  const t = String(s || "").replace(/[-_]+/g, " ").trim();
  return /[A-Z]/.test(t) ? t : t.replace(/^./, c => c.toUpperCase());
}
export function initials(id) {
  const name = id.split(":").pop().split(/[-_. ]+/).filter(Boolean);
  return ((name[0] || "?")[0] + (name.length > 1 ? name[name.length - 1][0] : "")).toUpperCase();
}
// two letters for every identity, and no two alike: "dana" and "dario" would be Da and Dr
function nameBadges(avatars) {
  const taken = new Map();
  for (const a of avatars.slice().sort((x, y) => (x.id < y.id ? -1 : 1))) {
    const parts = a.id.split(":").pop().split(/[-_. ]+/).filter(Boolean), w = parts[0] || "?", rest = parts.length > 1 ? parts[parts.length - 1] : "";
    const up = (x, y) => x.toUpperCase() + (rest ? y.toUpperCase() : y.toLowerCase());
    const tries = rest ? [up(w[0], rest[0])] : [];
    for (let i = 1; i < w.length; i++) tries.push(up(w[0], w[i]));
    if (rest) for (let i = 1; i < rest.length; i++) tries.push(up(w[0], rest[i]));
    if (w.length === 1 && !rest) tries.push(w.toUpperCase());
    const kindOf = a.kind || "";
    let pick = tries.find(t => !taken.has(t)) || tries[0] || "?";
    taken.set(pick, kindOf);
    a.badge = pick;
  }
}
// spec 1.2: a name with no capital is given them, small words apart
const SMALL = new Set("a an and as at by for in of on or the to vs with".split(" "));
const UPPER = new Set("ai api cli cto ceo cfo mcp llm ui ux url sql css html json pdf id qa pr ci cd sdk os faq".split(" "));
export function titleCase(s) {
  const t = String(s || "").replace(/[-_]+/g, " ").trim();
  if (/[A-Z]/.test(t)) return t;
  return t.split(/\s+/).map((w, i) => UPPER.has(w) ? w.toUpperCase() : i && SMALL.has(w) ? w : w.replace(/^./, c => c.toUpperCase())).join(" ");
}

export const noteId = (vault, path) => "n|" + vault + "|" + path;

export function buildModel(g) {
  const M = {
    g, lens: g.lens, org: titleCase(g.organisation || ""), lineR: g.line_r, minGap: g.min_gap, coastPad: g.coast_pad,
    bounds: g.bounds, extent: g.extent || g.bounds,
    notes: new Map(), lines: new Map(), written: [], sources: [],
    vaults: [], vaultBy: new Map(), terrs: [], terrBy: new Map(), dists: [], distBy: new Map(),
    avatars: g.avatars || [], avatarBy: new Map(), repos: g.repos || [], repoBy: new Map(),
    code: g.code || [], codeBy: new Map(), out: new Map(), inn: new Map(),
  };
  for (const s of g.slots) {
    // pad: the width of this island's coast; token: the radius it is drawn at while sealed or empty
    const v = { id: s.v, kind: s.kind, x: s.x, y: s.y, r: s.r, sealed: !!s.sealed, nLines: s.lines || 0, nNotes: s.notes || 0,
                pad: s.pad || g.coast_pad, token: s.token || 0.68 * s.r, sx: s.x, sy: s.y, tx: s.tx === undefined ? s.x : s.tx, ty: s.ty === undefined ? s.y : s.ty,
                type: "vault", name: vaultName(s.v), terrs: [], written: [], sources: [], avatars: [] };
    M.vaults.push(v); M.vaultBy.set(v.id, v);
  }
  for (const t of g.territories || []) {
    const T = Object.assign({ type: "terr", dists: [], written: [] }, t);
    T.V = M.vaultBy.get(t.vault);
    T.single = t.kind === "vault";
    T.label = T.single ? T.V.name : folderName(t.name);
    M.terrs.push(T); M.terrBy.set(T.id, T);
    if (T.V) T.V.terrs.push(T);
  }
  // (a sealed island, and one with nothing written, is a token at the inner side of its slot)
  for (const v of M.vaults) if (v.sealed || !v.terrs.length) { v.x = v.tx; v.y = v.ty; }
  for (const d of g.districts || []) {
    const D = Object.assign({ type: "dist", written: [] }, d);
    D.T = M.terrBy.get(d.terr);
    D.V = D.T ? D.T.V : null;
    M.dists.push(D); M.distBy.set(D.id, D);
    if (D.T) D.T.dists.push(D);
  }
  for (const n of g.notes) {
    const N = Object.assign({ type: n.src ? "source" : "note", L: [] }, n);
    N.V = M.vaultBy.get(n.vault);
    M.notes.set(N.id, N);
    if (N.src) { M.sources.push(N); if (N.V) N.V.sources.push(N); continue; }
    N.T = M.terrBy.get(n.terr); N.D = M.distBy.get(n.dist);
    N.r = n.r || (M.lineR * 2);
    M.written.push(N);
    if (N.V) N.V.written.push(N);
    if (N.T) N.T.written.push(N);
    if (N.D) N.D.written.push(N);
  }
  M.sources.sort((a, b) => (a.rail || 0) - (b.rail || 0));
  for (const l of g.lines) {
    const Ln = Object.assign({ type: "line" }, l);
    Ln.N = M.notes.get(noteId(l.vault, l.note));
    M.lines.set(Ln.id, Ln);
    if (Ln.N) Ln.N.L.push(Ln);
  }
  for (const n of M.written) n.L.sort((a, b) => (a.no || 0) - (b.no || 0) || (a.id < b.id ? -1 : 1));
  // A small vault is one territory; its folders (districts) then carry the colour, so that a
  // coloured region is a folder on every island. Hues are a function of the district ids and
  // their places alone: the same in every lens that reads the vault.
  for (const t of M.terrs) {
    if (!t.single || t.dists.length < 2) continue;
    // (a copy of a vault made for the stress view, "org~17", is coloured as the vault it copies)
    const base = id => { const p = String(id).split("|"); if (p.length > 1) p[1] = p[1].replace(/~\d+$/, ""); return p.join("|"); };
    const ds = t.dists.slice().sort((a, b) => b.r - a.r || (base(a.id) < base(b.id) ? -1 : 1)), done = [];
    for (const d of ds) {
      const used = new Set(done.map(o => o.hue));
      const near = new Set(done.filter(o => Math.hypot(o.x - d.x, o.y - d.y) < o.r + d.r + 2 * M.minGap).map(o => o.hue));
      const h0 = U.hash(base(d.id)) % 11;
      let pick = -1;
      // (two steps round the wheel from every neighbour's, so that no two alike share a border)
      const apart = (a, b) => { const x = Math.abs(a - b) % 11; return Math.min(x, 11 - x); };
      for (let i = 0; i < 11 && pick < 0; i++) { const c = (h0 + i) % 11; if (!used.has(c) && [...near].every(o => apart(c, o) >= 2)) pick = c; }
      for (let i = 0; i < 11 && pick < 0; i++) if (!used.has((h0 + i) % 11)) pick = (h0 + i) % 11;
      for (let i = 0; i < 11 && pick < 0; i++) if (!near.has((h0 + i) % 11)) pick = (h0 + i) % 11;
      d.hue = pick < 0 ? h0 : pick;
      done.push(d);
    }
    t.hued = true;
  }
  // the region a note is coloured by: its folder, whichever of the two holds the hue
  for (const n of M.written) {
    n.R = n.D && n.D.hue !== undefined ? n.D : n.T;
    // A disc is drawn round the lines it holds. The server reserves room for lines to come
    // (n.r, kept as n.rl); the drawn disc is the occupied part of that and one ring of room.
    n.rl = n.r;
    let far = 0;
    for (const l of n.L) far = Math.max(far, Math.hypot(l.x - n.x, l.y - n.y));
    if (n.L.length) n.r = Math.min(n.rl, Math.max(far + 0.85 * M.minGap, 1.15 * M.minGap));
  }
  for (const t of M.terrs) {
    t.written.sort((a, b) => (b.imp || 0) - (a.imp || 0) || (a.id < b.id ? -1 : 1));
    t.written.forEach((n, i) => { n.rank = i; });
    t.chiefSet = new Set(t.chief || []);
  }
  for (const a of M.avatars) { M.avatarBy.set(a.id, a); const v = M.vaultBy.get(a.slot); if (v) v.avatars.push(a); a.type = "identity"; }
  nameBadges(M.avatars);
  for (const r of M.repos) { r.type = "repo"; r.files_ = []; M.repoBy.set(r.id, r); }
  for (const c of M.code) { c.type = "code"; M.codeBy.set(c.id, c); const r = M.repoBy.get(c.repo); if (r) r.files_.push(c); c.R = r; }
  const push = (m, k, e) => { const a = m.get(k); if (a) a.push(e); else m.set(k, [e]); };
  for (const e of g.edges) { push(M.out, e.from, e); push(M.inn, e.to, e); }
  M.thing = id => !id ? null : id[0] === "l" ? M.lines.get(id) : id[0] === "n" ? M.notes.get(id) : id[0] === "c" ? M.codeBy.get(id) : null;

  // per line: sources, evidence, anchors, the supersession chain it belongs to
  for (const l of M.lines.values()) {
    const out = M.out.get(l.id) || [];
    l.anc = out.filter(e => e.k === "anc");
    l.anchored = l.anchored || l.anc.length > 0;
    l.drift = l.anc.some(e => e.drift === "changed");
  }
  // A line written with [supersedes] carries on the kind of the line it replaced: that kind
  // is what the page shows, and "replaces n earlier" is said beside it.
  const kindOf = (l, depth) => {
    if (l.cat !== "supersedes" || depth > 40) return l.cat;
    for (const e of M.out.get(l.id) || []) if (e.k === "sup") { const o = M.lines.get(e.to); if (o) return kindOf(o, depth + 1); }
    return "line";
  };
  const below = (l, depth) => {
    let n = 0;
    if (depth > 40) return 0;
    for (const e of M.out.get(l.id) || []) if (e.k === "sup") { const o = M.lines.get(e.to); if (o) n = Math.max(n, 1 + below(o, depth + 1)); }
    return n;
  };
  for (const l of M.lines.values()) {
    l.rawCat = l.cat;
    l.replaces = below(l, 0);
    if (l.cat === "supersedes") l.cat = kindOf(l, 0);
  }
  // per source: the lines citing it
  for (const s of M.sources) {
    const seen = new Set();
    s.citing = [];
    for (const e of M.inn.get(s.id) || []) {
      if (e.from[0] !== "l" || seen.has(e.from) || !(e.k === "ev" || (e.k === "rel" && e.name === "src"))) continue;
      seen.add(e.from);
      const l = M.lines.get(e.from);
      if (l) s.citing.push(l);
    }
    // the folders it feeds (the coloured regions of the map its citing lines lie in), most lines first
    const by = new Map();
    for (const l of s.citing) if (l.N && l.N.R) by.set(l.N.R, (by.get(l.N.R) || 0) + 1);
    s.feeds = [...by].sort((a, b) => b[1] - a[1] || (a[0].id < b[0].id ? -1 : 1)).map(x => x[0]);
  }
  // note-to-note links, typed: [{name, other, out}]
  for (const n of M.written) {
    const links = new Map();
    const add = (name, other, out) => {
      if (!other || other === n) return;
      const k = name + "|" + other.id + "|" + (out ? 1 : 0);
      if (!links.has(k)) links.set(k, { name, other, out });
    };
    const ends = id => { const t = M.thing(id); return !t ? null : t.type === "line" ? t.N : t.type === "code" ? null : t; };
    const scan = (id) => {
      for (const e of M.out.get(id) || []) if (e.k === "rel" || e.k === "sup") add(e.k === "sup" ? "supersedes" : e.name, ends(e.to), true);
      for (const e of M.inn.get(id) || []) if (e.k === "rel" || e.k === "sup") add(e.k === "sup" ? "supersedes" : e.name, ends(e.from), false);
    };
    scan(n.id);
    for (const l of n.L) scan(l.id);
    n.links = [...links.values()];
    n.linked = new Set(n.links.filter(x => x.other.type === "note").map(x => x.other.id)).size;
  }

  // counts for the legend and the title sentence
  const S = M.stats = { kind: { human: 0, ai: 0, mixed: 0 }, prov: { stated: 0, inferred: 0, hunch: 0 }, superseded: 0,
                        anchored: 0, authors: new Map(), cats: new Map(), lines: M.lines.size, written: M.written.length,
                        sources: M.sources.length, cited: M.sources.filter(s => (s.cites || 0) > 0 || (s.refs || 0) > 0).length };
  for (const l of M.lines.values()) {
    S.kind[l.kind] = (S.kind[l.kind] || 0) + 1;
    S.prov[l.prov] = (S.prov[l.prov] || 0) + 1;
    if (l.superseded) S.superseded++;
    if (l.anchored) S.anchored++;
    S.authors.set(l.actor, (S.authors.get(l.actor) || 0) + 1);
    S.cats.set(l.cat, (S.cats.get(l.cat) || 0) + 1);
  }
  S.authorList = [...S.authors].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
  S.catList = [...S.cats].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
  // author colour slots: people and agents each take theirs in count order
  M.authorSlot = new Map();
  let h = 0, a = 0;
  for (const [id] of S.authorList) M.authorSlot.set(id, id.startsWith("person:") ? "author-h" + (h++ % 5) : "author-a" + (a++ % 5));

  M.readable = M.vaults.filter(v => !v.sealed);
  M.sealed = M.vaults.filter(v => v.sealed);
  M.oneVault = M.readable.filter(v => v.written.length).length <= 1 && M.sealed.length === 0;
  M.chain = new Set((g.lens.chain || []).concat([g.lens.as], g.lens.for || []));

  // hash grid over written notes, for picking and culling
  const cell = M.cell = 4 * M.minGap;
  M.grid = new Map();
  for (const n of M.written) {
    const k = Math.floor(n.x / cell) + "," + Math.floor(n.y / cell);
    const b = M.grid.get(k); if (b) b.push(n); else M.grid.set(k, [n]);
  }
  M.maxFoot = M.written.reduce((m, n) => Math.max(m, n.r), 0);
  return M;
}

// the supersession chain a line belongs to, oldest first
export function chainOf(M, line) {
  const seen = new Set([line.id]), all = [line], q = [line];
  while (q.length) {
    const l = q.pop();
    const next = [];
    for (const e of M.out.get(l.id) || []) if (e.k === "sup") next.push(e.to);
    for (const e of M.inn.get(l.id) || []) if (e.k === "sup") next.push(e.from);
    for (const id of (l.sup_by || [])) next.push(id);
    for (const id of next) {
      if (seen.has(id)) continue;
      seen.add(id);
      const o = M.lines.get(id);
      if (o) { all.push(o); q.push(o); }
    }
  }
  if (all.length < 2) return [];
  // order: a line comes after everything it supersedes
  const rank = new Map();
  const depth = l => {
    if (rank.has(l.id)) return rank.get(l.id);
    rank.set(l.id, 0);
    let d = 0;
    for (const e of M.out.get(l.id) || []) if (e.k === "sup") { const o = M.lines.get(e.to); if (o) d = Math.max(d, depth(o) + 1); }
    rank.set(l.id, d);
    return d;
  };
  all.forEach(depth);
  return all.sort((a, b) => rank.get(a.id) - rank.get(b.id) || ((a.date || "") < (b.date || "") ? -1 : 1));
}

// what a line rests on: {sources, evidence (notes, lines, code the writer had read), code anchors}
export function restsOn(M, line) {
  const out = M.out.get(line.id) || [];
  const src = [], ev = [], seenS = new Set(), seenE = new Set();
  for (const e of out) {
    if (e.k === "rel" && e.name === "src") { const t = M.thing(e.to); if (t && !seenS.has(t.id)) { seenS.add(t.id); src.push(t); } }
  }
  for (const e of out) {
    if (e.k !== "ev") continue;
    const t = M.thing(e.to);
    if (t && !seenE.has(t.id)) { seenE.add(t.id); ev.push(t); }
  }
  return { src, ev, anc: line.anc || [] };
}
