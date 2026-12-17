// The Record: one mark per raw source this lens reads, oldest to newest, along the bottom
// edge. A source has no place on the map; evidence threads and the arcs of a call end
// here. A cell takes the colour of the folder that cites it most and is stronger the more
// lines cite it. With few sources each cell carries its title and date. Opened (key s, or
// a click on its heading) it is 240 px high with one row per folder of sources. A search
// turns the sources behind its answers gold; a call flashes the ones it was served.
// Repaints only when its inputs change.
import { U, fmtDate, folderName } from "./model.js";
import { palette, inkOf, cellInk, SANS } from "./render.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const HEAD = 164;     // the block of words at the left (a pane of two has a narrower one)
const MAX_ROWS = 10;

// the rows of the open Record: sources grouped by the folder under `sources`; a folder that
// holds most of them is opened one level further; the smallest are pooled as "other"
function groups(M) {
  const src = M.sources, many = new Set(src.map(s => s.vault)).size > 1;
  const rel = s => { const p = s.note.split("/"), i = p.indexOf("sources"); return p.slice(i + 1, -1); };
  let rows = new Map();
  const put = (key, label, s) => { let r = rows.get(key); if (!r) rows.set(key, r = { key, label, list: [], depth: 1 }); r.list.push(s); };
  for (const s of src) {
    const sub = rel(s)[0] || "";
    put(s.vault + "|" + sub, (many ? s.V.name + (sub ? " · " : "") : "") + (sub ? folderName(sub) : many ? "" : "Unfiled"), s);
  }
  // open the dominant folder while it hides the rest
  for (let guard = 0; guard < 3; guard++) {
    const big = [...rows.values()].sort((a, b) => b.list.length - a.list.length)[0];
    if (!big || big.list.length < 0.5 * src.length || big.list.length < 40) break;
    const kids = new Map();
    for (const s of big.list) { const sub = rel(s)[big.depth] || ""; if (!kids.has(sub)) kids.set(sub, []); kids.get(sub).push(s); }
    if (kids.size < 2) break;
    rows.delete(big.key);
    for (const [sub, list] of kids) rows.set(big.key + "/" + sub, { key: big.key + "/" + sub, label: big.label + (sub ? " / " + folderName(sub) : ""), list, depth: big.depth + 1 });
  }
  let out = [...rows.values()].sort((a, b) => b.list.length - a.list.length || (a.key < b.key ? -1 : 1));
  // (a folder keeps its own row while there is room for rows: only past ten are the smallest pooled)
  const small = out.length > MAX_ROWS ? out.slice(MAX_ROWS - 1) : [];
  if (small.length > 1) {
    out = out.filter(r => !small.includes(r));
    out.push({ key: "~other", label: "Other · " + U.plural(small.length, "folder"), list: [].concat(...small.map(r => r.list)) });
  }
  for (const r of out) r.list.sort((a, b) => (a.rail || 0) - (b.rail || 0));
  return out;
}

// A title too long for its place ends on a whole word where one fits: never "He… Kickoff".
// (Two sources that begin alike are still told apart by the date under each.)
function midcut(ctx, text, max) {
  if (ctx.measureText(text).width <= max) return text;
  const words = text.split(/\s+/);
  let t = "";
  for (const w of words) { const next = t ? t + " " + w : w; if (ctx.measureText(next + "…").width > max) break; t = next; }
  if (t.length >= 4) return t + "…";
  t = text;
  while (t.length > 3 && ctx.measureText(t + "…").width > max) t = t.slice(0, -1);
  return t.replace(/\s+$/, "") + "…";
}
// a title on up to two rows: the first beside the cell's square, the second under it
function wrap2(ctx, text, first, rest) {
  text = String(text || "");
  if (ctx.measureText(text).width <= first) return [text];
  const words = text.split(/\s+/);
  let a = "";
  let i = 0;
  for (; i < words.length; i++) { const next = a ? a + " " + words[i] : words[i]; if (ctx.measureText(next).width > first) break; a = next; }
  if (!a || i >= words.length) return [midcut(ctx, text, first)];
  return [a, midcut(ctx, words.slice(i).join(" "), rest)];
}
export class Strip {
  constructor(canvas, app) {
    this.canvas = canvas; this.app = app; this.ctx = canvas.getContext("2d");
    this.M = null; this.cells = new Map(); this.list = []; this.ringed = new Set(); this.more = 0; this.hover = null;
    this.key = ""; this.W = 0; this.H = 0; this.open = false; this.lit = new Map(); this.litKey = ""; this.rows = [];
  }
  setModel(M) { this.M = M; this.ringed = new Set(); this.more = 0; this.rowsFor = null; this.resize(); }
  setOpen(on) { this.open = !!on; }
  resize() {
    const c = this.canvas, dpr = this.dpr = Math.min(2, window.devicePixelRatio || 1);
    this.W = c.clientWidth; this.H = c.clientHeight;
    c.width = Math.max(1, Math.round(this.W * dpr)); c.height = Math.max(1, Math.round(this.H * dpr));
    if (this.M) this.layout();
    this.key = "";
  }
  layout() {
    const M = this.M, src = M.sources, N = src.length;
    this.cells = new Map(); this.list = []; this.ticks = []; this.titled = false; this.rows = [];
    if (!N) return;
    if (this.open && this.H > 120) return this.layoutOpen();
    const head = this.head = this.app.split ? 136 : HEAD;
    const x0 = head + 14, W = Math.max(40, this.W - x0 - 12), top = 18, H = this.H - top - 6;
    const slot = W / N;
    // (half a narrow window: the titles are set a size smaller sooner than give way to bare cells)
    const narrow = this.narrow = !!this.app.split && slot < 76;
    if (N <= 40 && slot >= (this.app.split ? 60 : 76)) {
      // Few sources: a cell, its title and its date each. A title too long for its place
      // takes a second row sooner than lose the word that tells it from its neighbour; and
      // the row under it is written one way for the whole strip: the date and how many lines
      // cite the source, with the year once in the heading when it is the same for all.
      this.titled = true;
      const w = Math.min(slot, 200), ctx = this.ctx, years = new Set(src.map(s => (s.date || "").slice(0, 4)));
      this.year = years.size === 1 && [...years][0] ? [...years][0] : "";
      ctx.font = "600 " + (narrow ? 11 : 12) + "px " + SANS;
      const rows = src.map(s => wrap2(ctx, s.title || s.note, w - (narrow ? 17 : 24), w - (narrow ? 5 : 8)));
      const two = rows.some(r => r.length > 1);
      const day = s => s.date ? (s.date.length >= 10 ? s.date.slice(8, 10).replace(/^0/, "") + " " : "") + MONTHS[+s.date.slice(5, 7) - 1] : "undated";
      const count = s => (s.cites || 0) ? U.plural(s.cites, "line") : "uncited";
      ctx.font = "500 11px " + SANS;
      const room = two ? w - (narrow ? 5 : 8) : w - 22;
      const forms = [s => (s.date ? fmtDate(s.date) : "undated") + " · " + count(s), s => day(s) + (this.year || !s.date ? "" : " ’" + s.date.slice(2, 4)) + " · " + count(s), s => day(s)];
      let form = forms.find(f => src.every(s => ctx.measureText(f(s)).width <= room)) || forms[2];
      this.yearInHead = !!this.year && form !== forms[0];
      src.forEach((s, i) => {
        const c = { s, x: x0 + i * w, y: two ? 8 : top + 2, w: 10, h: 10, slot: w, titled: true, rows: rows[i], sub: form(s), under: two };
        this.cells.set(s.id, c); this.list.push(c);
      });
      return;
    }
    let s = U.clamp(Math.floor(Math.sqrt(W * H / N)) - 1, 1.5, 10);
    const fits = q => Math.floor(H / (q + 1)) * Math.floor(W / (q + 1)) >= N;
    while (s > 1.5 && !fits(s)) s = Math.max(1.5, s - (s > 2 ? 1 : 0.5));
    const pitch = s + 1, rows = Math.max(1, Math.floor(H / pitch));
    let last = null, lastEnd = -1e9, lastYear = null;
    const ctx = this.ctx;
    ctx.font = "500 10px " + SANS;
    src.forEach((n, i) => {
      const col = Math.floor(i / rows), row = i % rows;
      const c = { s: n, x: x0 + col * pitch, y: top + row * pitch, w: s, h: s };
      this.cells.set(n.id, c); this.list.push(c);
      const m = n.date ? n.date.slice(0, 7) : "";
      if (m !== last) {
        const year = m ? m.slice(0, 4) : null;
        const label = m ? MONTHS[+m.slice(5, 7) - 1] + (year !== lastYear ? " " + year : "") : "undated";
        const show = c.x >= lastEnd + 10;
        if (show || c.x >= lastEnd) this.ticks.push({ x: c.x, label: show ? label : null });
        if (show) { lastEnd = c.x + 4 + ctx.measureText(label).width; if (m) lastYear = year; }
        last = m;
      }
    });
  }
  // open: one row per folder of sources, each oldest to newest
  layoutOpen() {
    const M = this.M;
    if (this.rowsFor !== M) { this.groups = groups(M); this.rowsFor = M; }
    this.head = HEAD;
    // (under the heading: a row of swatches, the folders by their colours; then room for the first row's months)
    const G = this.groups, x0 = HEAD + 14, W = Math.max(40, this.W - x0 - 12), H0 = this.H - 34 - 8, roomy = this.groups.length <= 6, gap = roomy ? 15 : 6, top = (roomy ? 42 : 34) + 13, H = H0 - (top - 34);
    // a row of few sources carries their titles; the others share the largest cell that fits
    // (every row alike: titles only when every row has the room for them)
    const allTitled = G.every(r => r.list.length * 132 <= W), titled = () => allTitled;
    const need = s => G.reduce((sum, r) => sum + (titled(r) ? 30 : Math.max(12, Math.ceil(r.list.length / Math.max(1, Math.floor(W / (s + 1)))) * (s + 1) + 1)) + gap, -gap);
    let s = 12;
    while (s > 1.5 && need(s) > H) s -= s > 3 ? 1 : 0.5;
    const spare = Math.max(0, H - need(s)), pad = Math.min(10, spare / Math.max(1, G.length));
    let y = top;
    for (const r of G) {
      const row = { r, y, titled: titled(r) };
      if (row.titled) {
        const w = Math.min(W / r.list.length, 220);
        r.list.forEach((n, i) => { const c = { s: n, x: x0 + i * w, y: y + 2, w: 10, h: 10, slot: w, titled: true }; this.cells.set(n.id, c); this.list.push(c); });
        this.year = ""; this.yearInHead = false;
        row.h = 30;
      } else {
        const per = Math.max(1, Math.floor(W / (s + 1))), lines = Math.ceil(r.list.length / per);
        // columns top to bottom, left to right, as in the closed Record
        r.list.forEach((n, i) => { const c = { s: n, x: x0 + Math.floor(i / lines) * (s + 1), y: y + (i % lines) * (s + 1), w: s, h: s }; this.cells.set(n.id, c); this.list.push(c); });
        row.h = Math.max(12, lines * (s + 1) + 1);
        // each row keeps its own months: a tick where a column begins a new month, named where there is room
        row.ticks = [];
        let last = "", end = -1;
        for (let i = 0; i < r.list.length; i += lines) {
          const d = r.list[i].date || "", m = d.slice(0, 7);
          if (!m || m === last) continue;
          const x = x0 + Math.floor(i / lines) * (s + 1), label = MONTHS[+m.slice(5, 7) - 1] + (m.slice(0, 4) !== last.slice(0, 4) ? " " + m.slice(0, 4) : "");
          last = m;
          const show = (roomy || r === G[0]) && x >= end;
          row.ticks.push({ x, label: show ? label : null });
          if (show) end = x + label.length * 6 + 14;
        }
      }
      const dates = r.list.map(n => n.date).filter(Boolean);
      row.span = dates.length ? (dates[0].slice(0, 7) === dates[dates.length - 1].slice(0, 7) ? fmtDate(dates[0].slice(0, 7)) : fmtDate(dates[0].slice(0, 7)) + " – " + fmtDate(dates[dates.length - 1].slice(0, 7))) : "undated";
      this.rows.push(row);
      y += row.h + gap + pad;
    }
  }
  // where a source's cell is, in page coordinates; `top` is the strip's upper edge
  cellXY(id) {
    const c = this.cells.get(id);
    if (!c) return null;
    // in the coordinates of this lens's map canvas (the second pane of a split does not start at 0)
    const r = this.canvas.getBoundingClientRect(), pane = this.app.pane, o = pane ? pane.canvas.getBoundingClientRect() : { left: 0, top: 0 };
    return { x: r.left - o.left + c.x + c.w / 2, y: r.top - o.top + c.y + c.h / 2, top: r.top - o.top + 1 };
  }
  beginFrame() { this.called = false; this.frameLit = new Map(); }
  endFrame() {
    if (!this.called && this.ringKey && this.ringKey !== "|0") { this.called = true; this.setRinged([], 0); }
    let key = "";
    for (const [id, v] of this.frameLit) key += id + ":" + v.col + ":" + v.a.toFixed(2) + ":" + (v.rank || "") + ";";
    if (key !== this.litKey) { this.litKey = key; this.lit = this.frameLit; this.key = ""; }
  }
  setRinged(ids, more) {
    this.called = true;
    const key = ids.join("\u0001") + "|" + more;
    if (key === this.ringKey) return;
    this.ringKey = key; this.ringed = new Set(ids); this.more = more || 0; this.key = "";
  }
  // sources a call was served this frame: id -> {a, col}
  setLit(map) { if (map) for (const [id, v] of map) this.flash(id, v.col, v.a, v.rank); }
  flash(id, col, a, rank) {
    if (!this.frameLit || a <= 0.01) return;
    const cur = this.frameLit.get(id);
    if (!cur || cur.a < a) this.frameLit.set(id, { col, a: Math.min(1, a), rank: rank || (cur && cur.rank) });
  }
  pick(px, py) {
    const r = this.canvas.getBoundingClientRect(), x = px - r.left, y = py - r.top;
    if (x < 0 || y < 0 || x > r.width || y > r.height) return null;
    for (const c of this.list) {
      const w = c.titled ? c.slot - 6 : c.w + 1, h = c.titled ? (c.under ? 44 : 28) : c.h + 1;
      if (x >= c.x - 0.5 && x <= c.x + w && y >= c.y - 0.5 && y <= c.y + h) return c.s;
    }
    return null;
  }
  // is the point on the heading (the words that open and close the Record)?
  overHead(px, py) {
    const r = this.canvas.getBoundingClientRect(), x = px - r.left, y = py - r.top;
    return x >= 0 && y >= 0 && y <= r.height && (this.open ? y < 28 : x < (this.head || HEAD));
  }
  draw() {
    const M = this.M, st = this.app.state;
    if (!M) return;
    const sel = st.sel && st.sel.type === "source" ? st.sel.obj.id : "";
    const hov = st.hover && st.hover.type === "source" ? st.hover.obj.id : "";
    const res = st.search || null;
    const key = [st.theme, st.night.toFixed(2), this.ringKey, sel, hov, this.W, this.H, M.g.etag, this.litKey, res ? res.q.raw + res.mode + res.hits.length : "", this.open, this.headHover].join("|");
    if (key === this.key) return;
    this.key = key;
    const ctx = this.ctx, P = palette(st.theme, st.night), css = U.css, dpr = this.dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, this.W, this.H);
    ctx.textBaseline = "alphabetic"; ctx.textAlign = "left";
    const S = M.stats, behind = res ? res.sources.size : 0;
    const eyebrow = (text, x, y, col) => {
      ctx.font = "600 10.5px " + SANS; ctx.fillStyle = col;
      if ("letterSpacing" in ctx) ctx.letterSpacing = "1.5px";
      ctx.fillText(text, x, y);
      const w = ctx.measureText(text).width;
      if ("letterSpacing" in ctx) ctx.letterSpacing = "0px";
      return w;
    };
    const third = this.more ? "+" + U.num(this.more) + " more behind this line" : res && res.hits.length ? U.num(behind) + " behind these answers" : S.sources ? U.num(S.cited) + " cited · oldest → newest" : "none this lens reads";
    const head = this.head || HEAD, keyLine = this.app.split ? "colour: its folder" : "colour: the folder each feeds";
    // the colour of a source's cell: the folder it feeds most (the same ink as that folder's name
    // on the map, on the folder's own wash), stronger the more lines cite it; grey when nothing does
    const feedsOf = s => s.feeds && s.feeds.length ? s.feeds : s.tint && M.terrBy.get(s.tint) ? [M.terrBy.get(s.tint)] : [];
    if (this.open && this.H > 120) {
      // one heading line across, then a row per folder
      let x = 14 + eyebrow("THE RECORD", 14, 19, css(this.headHover ? P.text : P.muted)) + 12;
      ctx.font = "500 11.5px " + SANS; ctx.fillStyle = css(P.text);
      const a = U.plural(S.sources, "raw source");
      ctx.fillText(a, x, 19); x += ctx.measureText(a).width;
      ctx.fillStyle = css(res && res.hits.length ? P.gold : P.muted);
      ctx.fillText(" · " + third, x, 19); x += ctx.measureText(" · " + third).width;
      ctx.fillStyle = css(P.muted);
      const tail2 = " · by folder, each oldest → newest";
      if (x + ctx.measureText(tail2).width < this.W - 700) { ctx.fillText(tail2, x, 19); x += ctx.measureText(tail2).width; }
      ctx.textAlign = "right"; ctx.fillStyle = css(P.muted); ctx.fillText("close  s", this.W - 14, 19); ctx.textAlign = "left";
      ctx.fillStyle = css(P.rule); ctx.fillRect(14, 27, this.W - 28, 1);
      // the key: each folder of the map by the colour its sources wear here, most fed first
      {
        const fed = new Map();
        let none = 0;
        for (const c of this.list) { const f = feedsOf(c.s)[0]; if (f && (c.s.cites || c.s.refs)) fed.set(f, (fed.get(f) || 0) + 1); else none++; }
        const order = [...fed].sort((a, b) => b[1] - a[1] || (a[0].id < b[0].id ? -1 : 1));
        ctx.font = "500 11px " + SANS; ctx.fillStyle = css(P.muted);
        let kx = x + 22;
        const lead = kx + 520 < this.W ? "colour: the folder a source feeds" : "feeds";
        ctx.fillText(lead, kx, 19); kx += ctx.measureText(lead).width + 12;
        const nameOf = r => folderName(String(r.name || (r.V && r.V.name) || "").split("~").pop()) || (r.V && r.V.name) || "";
        let left = order.length;
        for (const [r] of order) {
          const name = r.label || nameOf(r), w = 14 + ctx.measureText(name).width + 12;
          if (kx + w > this.W - (none ? 250 : 130)) break;
          ctx.fillStyle = css(cellInk(P, r)); ctx.fillRect(kx, 10, 10, 10);
          ctx.fillStyle = css(P.text); ctx.fillText(name, kx + 14, 19);
          kx += w; left--;
        }
        ctx.fillStyle = css(P.muted);
        if (left > 0) { const t = "+" + left + " more"; ctx.fillText(t, kx, 19); kx += ctx.measureText(t).width + 12; }
        if (none) { ctx.fillStyle = css(P.faint, 0.45); ctx.fillRect(kx, 10, 10, 10); ctx.fillStyle = css(P.muted); ctx.fillText("cited by nothing", kx + 14, 19); }
      }
      for (const row of this.rows) {
        // a row's name at the left, its count of sources at the right of the same column: every row alike
        const cnt = U.num(row.r.list.length);
        ctx.font = "500 11px " + SANS; ctx.fillStyle = css(P.muted);
        const cw = ctx.measureText(cnt).width;
        ctx.textAlign = "right"; ctx.fillText(cnt, HEAD - 10, row.y + 10); ctx.textAlign = "left";
        ctx.font = "600 11.5px " + SANS; ctx.fillStyle = css(P.text);
        let name = row.r.label || "Sources";
        while (name.length > 3 && ctx.measureText(name).width > HEAD - 34 - cw) name = name.slice(0, -2).replace(/\s+$/, "") + "…";
        ctx.fillText(name, 14, row.y + 10);
        if (row.h >= 26) { ctx.font = "500 11px " + SANS; ctx.fillStyle = css(P.muted); ctx.fillText(row.span, 14, row.y + 24); }
        ctx.fillStyle = css(P.rule); ctx.fillRect(HEAD, row.y - 1, 1, row.h + 1);
        ctx.font = "500 10px " + SANS;
        for (const t of row.ticks || []) {
          ctx.fillStyle = css(P.faint); ctx.fillRect(t.x - 1, row.y - (t.label ? 12 : 4), 1, t.label ? 11 : 3);
          if (t.label) { ctx.fillStyle = css(P.muted); ctx.fillText(t.label, t.x + 3, row.y - 3.5); }
        }
      }
    } else {
      const ew = eyebrow("THE RECORD" + (this.titled && this.yearInHead ? " · " + this.year : ""), 14, 18, css(this.headHover ? P.text : P.muted));
      // (the strip opens into a row per folder: a small mark says so)
      if (!this.app.split) { ctx.font = "600 10px " + SANS; ctx.fillStyle = css(this.headHover ? P.text : P.muted); ctx.fillText("▴", 14 + ew + 6, 17.5); }
      ctx.font = "500 11.5px " + SANS; ctx.fillStyle = css(P.text);
      const first = U.plural(S.sources, "raw source");
      ctx.fillText(first, 14, 34);
      const plain = !this.more && !(res && res.hits.length) && S.sources;
      if (plain) { ctx.fillStyle = css(P.muted); const fw = ctx.measureText(first).width, c2 = " · " + U.num(S.cited) + " cited"; if (14 + fw + ctx.measureText(c2).width < head - 6) ctx.fillText(c2, 14 + fw, 34); }
      ctx.fillStyle = css(res && res.hits.length && !this.more ? P.gold : P.muted);
      ctx.font = "500 11px " + SANS;
      ctx.fillText(plain ? keyLine : third, 14, 49);
      ctx.fillStyle = css(P.rule); ctx.fillRect(head, 8, 1, this.H - 16);
      if (!this.titled) {       // month ticks, and a faint band under every other month so that time reads first
        ctx.fillStyle = css(P.text, 0.045);
        for (let i = 1; i < this.ticks.length; i += 2) { const a = this.ticks[i].x - 1, b = i + 1 < this.ticks.length ? this.ticks[i + 1].x - 1 : this.W - 10; ctx.fillRect(a, 16, b - a, this.H - 20); }
        ctx.font = "500 10px " + SANS;
        for (const t of this.ticks) {
          ctx.fillStyle = css(P.faint); ctx.fillRect(t.x - 1, t.label ? 4 : 13, 1, t.label ? 13 : 4);
          if (t.label) { ctx.fillStyle = css(P.muted); ctx.fillText(t.label, t.x + 3, 12.5); }
        }
      }
    }
    // cells: a search leaves only the sources behind its answers lit, in gold
    const dim = res ? U.lerp(1, 0.28, st.night) : 1;
    const colOf = (s, f) => {
      if (res && res.sources.has(s.id)) return css(P.gold);
      const t = f || feedsOf(s)[0], n = s.cites || s.refs || 0;
      return css(t && n ? cellInk(P, t) : P.faint, (n ? 0.6 + 0.4 * Math.min(1, Math.log2(1 + n) / 4) : 0.45) * dim);
    };
    for (const c of this.list) {
      const s = c.s, gold = res && res.sources.has(s.id);
      ctx.fillStyle = colOf(s);
      if (c.titled) {
        // (a source that feeds several folders wears each of their colours, a band apiece)
        const fs = gold || !(s.cites || s.refs) ? [] : feedsOf(s).slice(0, 3);
        if (fs.length > 1) fs.forEach((f, i) => { ctx.fillStyle = colOf(s, f); ctx.fillRect(c.x + Math.round(c.w * i / fs.length), c.y + 1, Math.round(c.w * (i + 1) / fs.length) - Math.round(c.w * i / fs.length), c.h); });
        else ctx.fillRect(c.x, c.y + 1, c.w, c.h);
        ctx.font = "600 " + (this.narrow ? 11 : 12) + "px " + SANS; ctx.fillStyle = css(gold ? P.gold : P.text, gold ? 1 : dim < 1 ? 0.55 : 1);
        const rows = c.rows || [midcut(ctx, s.title || s.note, c.slot - 24)];
        ctx.fillText(rows[0], c.x + (this.narrow ? 13 : 16), c.y + 10.5);
        if (rows[1]) ctx.fillText(rows[1], c.x, c.y + 24.5);
        ctx.font = "500 11px " + SANS; ctx.fillStyle = css(P.muted, dim < 1 && !gold ? 0.6 : 1);
        const n = s.cites || 0;
        let sub = c.sub;
        if (!sub) { sub = (s.date ? fmtDate(s.date) : "undated") + " · " + (n ? U.plural(n, "line") : "uncited"); if (ctx.measureText(sub).width > c.slot - 22) sub = s.date ? fmtDate(s.date) : "undated"; }
        if (c.under) ctx.fillText(sub, c.x, c.y + (rows[1] ? 38.5 : 24.5)); else ctx.fillText(sub, c.x + 16, c.y + 26);
      } else ctx.fillRect(c.x, c.y, c.w, c.h);
    }
    // rings: the sources behind the selected line, the selected and the hovered source
    const ring = (id, col, stub, fill) => {
      const c = this.cells.get(id);
      if (!c) return;
      const cx = c.x + c.w / 2, cy = c.y + (c.titled ? 1 : 0) + c.h / 2, r = Math.max(5, c.w * 0.5 + 3.5);
      if (fill) { ctx.fillStyle = fill; ctx.fillRect(c.x - 0.5, c.y + (c.titled ? 1 : 0) - 0.5, c.w + 1, c.h + 1); }
      ctx.strokeStyle = col; ctx.lineWidth = 1.4;
      if (stub) { ctx.beginPath(); ctx.moveTo(cx, 0); ctx.lineTo(cx, cy - r); ctx.stroke(); }
      ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke();
    };
    for (const [id, v] of this.lit) {
      ring(id, css(P[v.col] || P.signal, v.a), true, css(P[v.col] || P.signal, v.a));
      const c = this.cells.get(id);
      if (!v.rank || !c) continue;                      // one of the top five served: its rank, as on the map
      const cx = c.x + c.w / 2, cy = c.y + (c.titled ? 1 : 0) + c.h / 2;
      ctx.globalAlpha = v.a;
      ctx.beginPath(); ctx.arc(cx, cy, 8, 0, Math.PI * 2); ctx.fillStyle = css(P.panel); ctx.fill(); ctx.strokeStyle = css(P[v.col] || P.signal); ctx.lineWidth = 1.5; ctx.stroke();
      ctx.font = "600 10.5px " + SANS; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = css(P[v.col] || P.signal); ctx.fillText(String(v.rank), cx, cy + 0.5);
      ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.globalAlpha = 1;
    }
    for (const id of this.ringed) ring(id, css(P.evidence), true);
    if (sel && !this.ringed.has(sel)) ring(sel, css(P.evidence), false);
    if (hov) ring(hov, css(P.text), false);
  }
}
