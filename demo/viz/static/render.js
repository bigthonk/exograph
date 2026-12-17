// The map. One Pane draws one lens's model on one canvas under a camera it is handed, so
// two panes can share a camera. World geometry (coasts, fills, borders, footprints) is
// Path2D in world units, built once; labels are laid out per zoom bucket in world space
// and cached, so panning never changes which labels show. Every colour comes from the
// tokens of viz.css; every string is drawn as canvas text.
import { U, fmtDate, initials, chainOf, restsOn } from "./model.js";
import { inRings, loPath, insetPath } from "./terrain.js";

export const SERIF = '"Iowan Old Style", "Palatino Linotype", Palatino, "Book Antiqua", Georgia, "Noto Serif", "Liberation Serif", "DejaVu Serif", serif';
export const SANS = '"Avenir Next", "Segoe UI", system-ui, -apple-system, "Helvetica Neue", Inter, Cantarell, "Noto Sans", "Liberation Sans", sans-serif';
export const MONO = 'ui-monospace, "SF Mono", Menlo, Consolas, "DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", monospace';
const TAU = Math.PI * 2;

// ---- palette: the three token blocks of viz.css, read through the CSSOM ------------------
let PALS = null;
export function readPalettes() {
  const sets = { paper: {}, dusk: {}, night: {} };
  for (const sheet of document.styleSheets) {
    let rules;
    try { rules = sheet.cssRules; } catch (e) { continue; }
    for (const rule of rules) {
      const sel = rule.selectorText;
      if (!sel || !rule.style) continue;
      const into = sel === ":root" ? [sets.paper] : sel.includes("data-theme") ? [sets.dusk] : sel === ":root.night" ? [sets.night] : null;
      if (!into) continue;
      for (const name of rule.style) {
        if (!name.startsWith("--")) continue;
        const v = rule.style.getPropertyValue(name).trim();
        into[0][name.slice(2)] = /^#[0-9a-f]{6}$/i.test(v) ? U.rgb(v) : /^[0-9.]+$/.test(v) ? parseFloat(v) : v;
      }
    }
  }
  const dusk = Object.assign({}, sets.paper, sets.dusk);
  PALS = { paper: sets.paper, dusk, night: Object.assign({}, dusk, sets.night) };
  return PALS;
}
const palCache = new Map();
// OKLab, so that a colour half way between two is half way to the eye
const lin = c => { c /= 255; return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
const gam = c => U.clamp(255 * (c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(c, 1 / 2.4) - 0.055), 0, 255);
function toLab(c) {
  const r = lin(c[0]), g = lin(c[1]), b = lin(c[2]);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b), m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b), s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
function fromLab(c) {
  const l = Math.pow(c[0] + 0.3963377774 * c[1] + 0.2158037573 * c[2], 3), m = Math.pow(c[0] - 0.1055613458 * c[1] - 0.0638541728 * c[2], 3), s = Math.pow(c[0] - 0.0894841775 * c[1] - 1.291485548 * c[2], 3);
  return [gam(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s), gam(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s), gam(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s)];
}
const GROUND = /^(bg|shelf|land|foot|panel|panel-2|rule|sealed-fill|wash-.+)$/;
// The palette of a theme at a night level. Night falls through a twilight that is drawn, not
// a grey met half way: the grounds (sea, land, cards) cross in OKLab and lean to blue on the
// way; the inks keep their day colour while the ground is still light enough to carry it and
// cross to their night colour in the short middle of the fall, so text is never grey on grey
// for longer than a blink. The page's cards take the same tokens (viz.js syncTokens).
export function palette(theme, night) {
  if (!PALS) readPalettes();
  const q = Math.round(U.clamp(night, 0, 1) * 50) / 50, key = theme + q;
  let P = palCache.get(key);
  if (P) return P;
  const a = PALS[theme] || PALS.paper, b = PALS.night;
  P = { theme, night: q };
  const ti = U.ease(U.clamp((q - 0.42) / 0.16, 0, 1)), dusk = Math.sin(Math.PI * q);
  for (const k in a) {
    const x = a[k], y = b[k];
    if (Array.isArray(x) && Array.isArray(y)) {
      if (q <= 0 || (x[0] === y[0] && x[1] === y[1] && x[2] === y[2])) P[k] = x;
      else if (q >= 1) P[k] = y;
      else {
        const A = toLab(x), B = toLab(y), t = GROUND.test(k) ? q : ti, far = Math.abs(A[0] - B[0]) > 0.3 && GROUND.test(k) ? dusk : 0;
        P[k] = fromLab([U.lerp(A[0], B[0], t), U.lerp(A[1], B[1], t) + 0.012 * far, U.lerp(A[2], B[2], t) - 0.04 * far]);
      }
    } else P[k] = typeof x === "number" && typeof y === "number" ? U.lerp(x, y, q) : x;
  }
  P.tfill = new Map(); P.tfoot = new Map();
  if (palCache.size > 120) palCache.clear();
  palCache.set(key, P);
  return P;
}
const washOf = (P, t) => t.hue === null || t.hue === undefined ? P["wash-" + t.V.kind] || P["wash-org"] : P["wash-" + t.hue];
export const inkOf = (P, t) => t.hue === null || t.hue === undefined ? P[t.V.kind] || P.org : P["hue-" + t.hue];
export function fillOf(P, t) {
  let c = P.tfill.get(t.id);
  if (!c) { c = U.mix(washOf(P, t), P.land, P["a-wash"]); P.tfill.set(t.id, c); }
  return c;
}
// a source's cell on the Record, in the colour of the folder it feeds: that folder's ink on its own wash
export const cellInk = (P, t) => U.mix(inkOf(P, t), washOf(P, t), P.theme === "paper" && P.night < 0.5 ? 0.45 : 0.3);
function footOf(P, t) {
  let c = P.tfoot.get(t.id);
  if (!c) { c = U.mix(washOf(P, t), P.foot, P["a-foot"]); P.tfoot.set(t.id, c); }
  return c;
}
// the colour of a line's glyph in a colour mode
// (how sure is never told in the blue that means "an AI wrote this": stated is ink, inferred grey)
export function lineKey(M, l, mode) {
  if (l.superseded) return "superseded";
  if (mode === "author") return M.authorSlot.get(l.actor) || "ai";
  if (mode === "certainty") return l.prov === "stated" ? "text" : l.prov === "inferred" ? "muted" : "hunch";
  return l.kind === "human" ? "human" : l.kind === "mixed" ? "mixed" : "ai";
}
export function lineColor(P, M, l, mode) { return P[lineKey(M, l, mode)] || P.ai; }
// A note's lines by what the colour mode tells of them, as shares of the whole: what the ring
// round a disc is split by when its marks are too small to be told apart.
function shareOf(M, n, mode) {
  const c = n.share || (n.share = {});
  if (c[mode]) return c[mode];
  const m = new Map();
  for (const l of n.L) { const k = lineKey(M, l, mode); m.set(k, (m.get(k) || 0) + 1); }
  return c[mode] = [...m].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)).map(([k, v]) => [k, v / n.L.length]);
}

// A line's kind as a reader would say it (open_question -> open question), and a line's words
// without the brackets of a link ([[Heron sync]] -> Heron sync).
export const kindWord = c => String(c || "").replace(/[-_]+/g, " ").trim();
export const plainText = t => String(t || "").replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (m, a, b) => b || a);

// ---- text ----------------------------------------------------------------------------------
const wcache = new Map();
export function tw(ctx, font, text, sp) {
  const key = font + "\u0001" + text;
  let w = wcache.get(key);
  if (w === undefined) {
    ctx.font = font;
    if ("letterSpacing" in ctx) ctx.letterSpacing = "0px";
    w = ctx.measureText(text).width;
    if (wcache.size > 30000) wcache.clear();
    wcache.set(key, w);
  }
  return w + (sp ? sp * Math.max(0, [...text].length - 1) : 0);
}
// text with a halo; x is the left edge, y the baseline
export function put(ctx, text, x, y, font, col, halo, sp) {
  ctx.font = font; ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
  const native = "letterSpacing" in ctx;
  if (native) ctx.letterSpacing = (sp || 0) + "px";
  const each = (fn) => {
    if (!sp || native) { fn(text, x); return; }
    let cx = x;
    for (const ch of text) { fn(ch, cx); cx += tw(ctx, font, ch) + sp; }
  };
  if (halo) { ctx.strokeStyle = halo; ctx.lineWidth = 5; ctx.lineJoin = "round"; each((s, px) => ctx.strokeText(s, px, y)); }
  ctx.fillStyle = col;
  each((s, px) => ctx.fillText(s, px, y));
  if (native) ctx.letterSpacing = "0px";
}
function cut(ctx, font, text, max) {
  if (tw(ctx, font, text) <= max) return text;
  let s = text;
  while (s.length > 2 && tw(ctx, font, s + "…") > max) s = s.slice(0, -1);
  return s.replace(/\s+$/, "") + "…";
}

// ---- light: a soft disc of one colour, drawn additively for glows and comets -------------------
const sprites = new Map();
function glow(css) {
  let c = sprites.get(css);
  if (c) return c;
  c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d"), gr = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  const m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(css) || [0, 255, 255, 255];
  gr.addColorStop(0, `rgba(${m[1]},${m[2]},${m[3]},0.95)`); gr.addColorStop(0.35, `rgba(${m[1]},${m[2]},${m[3]},0.4)`); gr.addColorStop(1, `rgba(${m[1]},${m[2]},${m[3]},0)`);
  g.fillStyle = gr; g.fillRect(0, 0, 64, 64);
  if (sprites.size > 40) sprites.clear();
  sprites.set(css, c);
  return c;
}
export function glowAt(ctx, css, x, y, r, a) {
  if (a <= 0 || r <= 0) return;
  ctx.globalAlpha = Math.min(1, a);
  ctx.drawImage(glow(css), x - r, y - r, 2 * r, 2 * r);
  ctx.globalAlpha = 1;
}

// ---- collision grid for label boxes ---------------------------------------------------------
class Boxes {
  constructor() { this.m = new Map(); this.all = []; }
  hit(x0, y0, x1, y1) {
    for (let i = Math.floor(x0 / 96); i <= Math.floor(x1 / 96); i++) for (let j = Math.floor(y0 / 96); j <= Math.floor(y1 / 96); j++) {
      const b = this.m.get((i + 32768) * 65536 + j + 32768);
      if (!b) continue;
      for (const o of b) if (x0 < o[2] && x1 > o[0] && y0 < o[3] && y1 > o[1]) return true;
    }
    return false;
  }
  add(x0, y0, x1, y1) {
    const o = [x0, y0, x1, y1];
    this.all.push(o);
    for (let i = Math.floor(x0 / 96); i <= Math.floor(x1 / 96); i++) for (let j = Math.floor(y0 / 96); j <= Math.floor(y1 / 96); j++) {
      const k = (i + 32768) * 65536 + j + 32768, b = this.m.get(k);
      if (b) b.push(o); else this.m.set(k, [o]);
    }
  }
}

// ---- glyphs: shape says who wrote the line, fill how sure -------------------------------------
export function glyphPath(ctx, x, y, r, kind) {
  ctx.beginPath();
  if (kind === "human") ctx.arc(x, y, r, 0, TAU);
  else if (kind === "mixed") {
    for (let i = 0; i < 6; i++) { const a = i * Math.PI / 3 + Math.PI / 6; ctx[i ? "lineTo" : "moveTo"](x + Math.cos(a) * r * 1.12, y + Math.sin(a) * r * 1.12); }
    ctx.closePath();
  } else { const q = r * 1.25; ctx.moveTo(x, y - q); ctx.lineTo(x + q, y); ctx.lineTo(x, y + q); ctx.lineTo(x - q, y); ctx.closePath(); }
}
export function drawGlyph(ctx, x, y, r, l, col, bg, phase) {
  const lw = Math.max(1, r * 0.3);
  if (l.prov === "stated" && !l.superseded) { glyphPath(ctx, x, y, r, l.kind); ctx.fillStyle = col; ctx.fill(); }
  else {
    glyphPath(ctx, x, y, r - lw * 0.3, l.kind);
    ctx.fillStyle = bg; ctx.fill(); ctx.strokeStyle = col; ctx.lineWidth = lw;
    if (l.prov === "hunch") { ctx.setLineDash([lw * 1.5, lw * 1.3]); ctx.lineDashOffset = phase || 0; }
    ctx.stroke(); ctx.setLineDash([]); ctx.lineDashOffset = 0;
    if (l.prov === "inferred" || (l.superseded && l.prov === "stated")) { ctx.beginPath(); ctx.arc(x, y, Math.max(0.8, r * 0.32), 0, TAU); ctx.fillStyle = col; ctx.fill(); }
  }
  if (l.superseded) {
    ctx.beginPath(); ctx.moveTo(x - r * 1.35, y + r * 1.35); ctx.lineTo(x + r * 1.35, y - r * 1.35);
    ctx.strokeStyle = col; ctx.lineWidth = Math.max(1, lw * 0.85); ctx.stroke();
  }
  if (l.anchored) {       // bracket corners
    const q = r * 1.9, c = q * 0.45;
    ctx.beginPath();
    for (const [sx, sy] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
      ctx.moveTo(x + sx * q, y + sy * (q - c)); ctx.lineTo(x + sx * q, y + sy * q); ctx.lineTo(x + sx * (q - c), y + sy * q);
    }
    ctx.strokeStyle = col; ctx.lineWidth = Math.max(1, r * 0.22); ctx.stroke();
  }
}
function lockIcon(ctx, x, y, col) {     // 9 x 11, centred on x, top at y
  ctx.fillStyle = col; ctx.fillRect(x - 4.5, y + 4.5, 9, 7);
  ctx.strokeStyle = col; ctx.lineWidth = 1.4; ctx.beginPath(); ctx.arc(x, y + 4.5, 2.8, Math.PI, 0); ctx.stroke();
}
export function curve(ax, ay, bx, by, bend) {
  const mx = (ax + bx) / 2, my = (ay + by) / 2, dx = bx - ax, dy = by - ay;
  return [mx - dy * bend, my + dx * bend];
}
export function wrap(ctx, font, text, widths, maxRows) {   // widths: available px per row
  const words = String(text).split(/\s+/), rows = [];
  let cur = "", wi = 0;
  for (; wi < words.length; wi++) {
    const t = cur ? cur + " " + words[wi] : words[wi];
    if (tw(ctx, font, t) <= widths[Math.min(rows.length, widths.length - 1)]) { cur = t; continue; }
    if (rows.length + 1 < maxRows && cur) { rows.push(cur); cur = words[wi]; continue; }
    // the first row is the short one (a tag sits before it): a long first word starts the second
    if (rows.length + 1 < maxRows && !rows.length && widths.length > 1 && tw(ctx, font, words[wi]) <= widths[1]) { rows.push(""); cur = words[wi]; continue; }
    break;
  }
  if (wi < words.length) {
    const max = widths[Math.min(rows.length, widths.length - 1)];
    if (!cur) cur = words[wi];
    cur = cur.replace(/[,;:.]$/, "");
    while (cur.length > 2 && tw(ctx, font, cur + "…") > max) cur = cur.includes(" ") ? cur.replace(/\s*\S+$/, "") : cur.slice(0, -1);
    cur += "…";
  }
  rows.push(cur);
  return rows;
}

export class Pane {
  constructor(canvas, app, index) {
    this.canvas = canvas; this.app = app; this.index = index || 0; this.ctx = canvas.getContext("2d", { alpha: false });
    this.W = 0; this.H = 0; this.dpr = 1; this.M = null; this.T = null;
    this.layouts = new Map(); this.version = 0; this.kHome = 1;
    this.drawn = []; this.hits = []; this.fade = null; this.lastBucket = null; this.animating = false;
    this.plate = null; this.stats = { overlaps: 0, unlabeled: 0, labels: 0 };
  }
  setModel(M, T) {
    this.M = M; this.T = T; this.layouts.clear(); this.version++;
    { const rs = M.vaults.map(v => v.r).sort((a, b) => a - b); this.farR = rs.length ? rs[rs.length >> 1] : 1; }
    // footprints, one path per coloured region: a territory, or a district that carries its own hue
    this.foot = new Map();
    for (const t of M.terrs) {
      const groups = new Map();
      for (const n of t.written) {
        let g = groups.get(n.R);
        if (!g) groups.set(n.R, g = { R: n.R, p: new Path2D(), ring: new Path2D(), hasRing: false, first: n, empty: [] });
        if (!n.n) g.empty.push(n);
        (n.n ? g.p : g.ring).moveTo(n.x + n.r, n.y);
        (n.n ? g.p : g.ring).arc(n.x, n.y, n.r, 0, TAU);
        if (!n.n) g.hasRing = true;
      }
      this.foot.set(t.id, [...groups.values()]);
    }
    this.resize();
  }
  resize() {
    const c = this.canvas, dpr = this.dpr = Math.min(2, window.devicePixelRatio || 1);
    this.W = c.clientWidth; this.H = c.clientHeight;
    c.width = Math.max(1, Math.round(this.W * dpr)); c.height = Math.max(1, Math.round(this.H * dpr));
    if (this.M) this.rehome();
  }
  // (two panes share one home view: each takes it again once both have their size and model)
  rehome() { this.homeView = null; this.kHome = this.home().k; this.layouts.clear(); }
  invalidate() { this.layouts.clear(); this.version++; }

  // a 6 px diagonal hatch as a pattern, one per ink
  hatch(col) {
    if (this.hatchKey !== col + "|" + this.dpr) {
      const c = document.createElement("canvas"), n = Math.round(6 * this.dpr);
      c.width = n; c.height = n;
      const x = c.getContext("2d");
      x.strokeStyle = col; x.lineWidth = this.dpr; x.lineCap = "square";
      x.beginPath(); x.moveTo(-n, n); x.lineTo(n, -n); x.moveTo(0, n); x.lineTo(n, 0); x.moveTo(0, 2 * n); x.lineTo(2 * n, 0); x.stroke();
      this.hatchPat = this.ctx.createPattern(c, "repeat"); this.hatchKey = col + "|" + this.dpr;
    }
    return this.hatchPat;
  }

  // ---- the last full frame, kept for a hand that moves faster than a frame can be drawn -----------
  // The canvas itself holds the last full frame, so nothing is copied until a hand moves the
  // map on a slow machine: only then is that frame kept aside, to be redrawn moved.
  keep() {
    const c = this.canvas;
    if (!this.snap) this.snap = document.createElement("canvas");
    if (this.snap.width !== c.width || this.snap.height !== c.height) { this.snap.width = c.width; this.snap.height = c.height; }
    this.snap.getContext("2d", { alpha: false }).drawImage(c, 0, 0);
    this.snapCam = this.fullCam; this.fullCam = null;
  }
  canReuse() {
    const s = this.fullCam || this.snapCam, z = s ? this.app.cam.k / s.k : 0;
    return !!s && s.W === this.W && s.H === this.H && s.v === this.version && z > 0.4 && z < 2.5;
  }
  drawMoved() {
    if (this.fullCam) this.keep();
    const ctx = this.ctx, s = this.snapCam, cam = this.app.cam, dpr = this.dpr, z = cam.k / s.k;
    const x = (s.x - this.W / 2 / s.k - cam.x) * cam.k + this.W / 2, y = (s.y - this.H / 2 / s.k - cam.y) * cam.k + this.H / 2;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = U.css(this.P.bg); ctx.fillRect(0, 0, this.W, this.H);
    ctx.drawImage(this.snap, x, y, this.W * z, this.H * z);
    this.hits = [];
  }

  // ---- camera --------------------------------------------------------------------------------
  sx(x) { return (x - this.app.cam.x) * this.app.cam.k + this.W / 2; }
  sy(y) { return (y - this.app.cam.y) * this.app.cam.k + this.H / 2; }
  wx(px) { return (px - this.W / 2) / this.app.cam.k + this.app.cam.x; }
  wy(py) { return (py - this.H / 2) / this.app.cam.k + this.app.cam.y; }
  free(ins) {
    ins = ins || this.app.insets();
    return { l: ins.l, t: ins.t, r: this.W - ins.r, b: this.H - ins.b, w: Math.max(80, this.W - ins.l - ins.r), h: Math.max(80, this.H - ins.t - ins.b) };
  }
  fit(b, margin, ins, maxK) {
    const f = this.free(ins), w = Math.max(1, b.x1 - b.x0), h = Math.max(1, b.y1 - b.y0);
    const k = Math.min(f.w / (w * (1 + 2 * margin)), f.h / (h * (1 + 2 * margin)), maxK || 1e9);
    return { x: (b.x0 + b.x1) / 2 - ((f.l + f.r) / 2 - this.W / 2) / k, y: (b.y0 + b.y1) / 2 - ((f.t + f.b) / 2 - this.H / 2) / k, k };
  }
  glyphR() { return Math.min(0.92 * this.M.lineR * this.app.cam.k, 9); }
  // the ring round a marked line: clear of the glyph, and inside half the space to the next line
  ringR() { const gr = this.glyphR(); return Math.max(gr + 2.5, Math.min(gr * 1.9 + 3, 0.5 * this.M.minGap * this.app.cam.k - 0.75)); }
  // A plate of words for a mark, in a slot of its own. Places are tried round the mark from
  // near to far: on the sea sooner than on land, never across another plate, a ring's badge,
  // a harbour or a card, and off the names of places where it can be. A leader ties the
  // plate to its mark. A plate keeps its slot from frame to frame while the camera holds,
  // so nothing hops as other plates come and go.
  // rows: [text, font, ink, letter-spacing]; o: alpha, key, gap, r0 (the mark's radius), angle, fill, soft
  slot(rows, ax, ay, col, o) {
    o = o || {};
    const ctx = this.ctx, P = this.P, css = U.css, fr = this.free(), al = o.alpha === undefined ? 1 : o.alpha;
    if (al <= 0.02 || !rows.length) return null;
    const R = rows.map(r => ({ text: r[0], font: r[1] || "600 11.5px " + SANS, ink: r[2] || col, sp: r[3] || 0 }));
    let w = 0;
    for (const r of R) { r.w = tw(ctx, r.font, r.text, r.sp); w = Math.max(w, r.w); }
    w = Math.ceil(w + 16);
    const h = 8 + R.length * 16, r0 = o.r0 || 0, gap = (o.gap === undefined ? 12 : o.gap) + r0, cam = this.app.cam;
    const ck = cam.x.toFixed(1) + "," + cam.y.toFixed(1) + "," + cam.k.toFixed(4) + "," + this.W + "," + this.H + "," + w + "," + h + "," + Math.round(fr.l) + "," + Math.round(fr.r);
    const key = o.key || R[0].text;
    const berth = o.what === "stub" || o.what === "tag" ? 8 : 4;
    const ok = (x, y) => x >= fr.l + 4 && x + w <= fr.r - 4 && y >= fr.t + 4 && y + h <= fr.b - 4 && !this.dynHit(x - berth, y - berth + 1, x + w + berth, y + h + berth - 1);
    let at = null;
    const old = this.slots.get(key);
    if (old && old.ck === ck && ok(ax + old.dx, ay + old.dy)) at = [ax + old.dx, ay + old.dy];
    if (!at) {
      let best = 1e9;
      const few = this.M.vaults.length <= 80, a0 = o.angle === undefined ? -Math.PI / 2 : o.angle;
      for (const d of [gap, gap + 22, gap + 50, gap + 86, gap + 130, gap + 190, gap + 260]) {
        for (let i = 0; i < 12; i++) {
          const a = a0 + (i % 2 ? 1 : -1) * Math.ceil(i / 2) * Math.PI / 6, ux = Math.cos(a), uy = Math.sin(a);
          const s = d + w / 2 * Math.abs(ux) + h / 2 * Math.abs(uy), x = Math.round(ax + ux * s - w / 2), y = Math.round(ay + uy * s - h / 2);
          if (!ok(x, y)) continue;
          let cost = d / 22 + i * 0.07;
          // (words are set in open sea where there is any: a box over a name hides the name,
          // and a box over land hides the notes the picture is about)
          if (this.nameHit(x, y, x + w, y + h)) cost += 9;
          if (few) for (let p = 0; p <= 3; p++) for (let q = 0; q <= 2; q++) if (this.landAt(this.wx(x + w * p / 3), this.wy(y + h * q / 2))) cost += 1;
          if (cost < best) { best = cost; at = [x, y]; }
        }
        if (at && best < d / 22 + 1.3) break;
        if (at && best < 4 && d >= gap + 86) break;
      }
      if (!at) return null;
      if (this.slots.size > 300) this.slots.clear();
      this.slots.set(key, { ck, dx: at[0] - ax, dy: at[1] - ay });
    }
    const [x, y] = at;
    ctx.globalAlpha = al;
    const ex = U.clamp(ax, x, x + w), ey = U.clamp(ay, y, y + h), d = Math.hypot(ex - ax, ey - ay);
    if (d > r0 + 5 && !o.noLead) {
      ctx.beginPath(); ctx.moveTo(ax + (ex - ax) / d * r0, ay + (ey - ay) / d * r0); ctx.lineTo(ex, ey);
      ctx.strokeStyle = css(P.bg, 0.6); ctx.lineWidth = 3; ctx.stroke();
      ctx.strokeStyle = css(col, 0.85); ctx.lineWidth = 1; ctx.stroke();
    }
    ctx.beginPath(); ctx.roundRect(x, y, w, h, 6); ctx.fillStyle = css(o.fill || P.panel); ctx.fill();
    ctx.strokeStyle = css(col, o.soft ? 0.55 : 0.85); ctx.lineWidth = 1; ctx.stroke();
    R.forEach((r, i) => put(ctx, r.text, x + 8, y + 16 + i * 16, r.font, css(r.ink), null, r.sp));
    ctx.globalAlpha = 1;
    if (this.occupy) this.occupy(x, y, x + w, y + h, o.what || "flow");
    return { x, y, w, h };
  }
  // where a badge of radius r for a line stands: on the rim of the line's note, out along the
  // line's bearing from the note's middle, moved round the rim until it is clear
  rimSpot(l, r, out) {
    const n = l.N, k = this.app.cam.k, cx = this.sx(n.x), cy = this.sy(n.y), lx = this.sx(l.x), ly = this.sy(l.y);
    const a0 = Math.hypot(lx - cx, ly - cy) < 1.5 ? -Math.PI / 4 : Math.atan2(ly - cy, lx - cx), fr = this.free();
    // (clear of every name and of the titles of the notes that answer; a ring further out
    // where the first is taken; on a name only when there is nowhere else at all)
    for (const [more, strict] of out !== undefined ? [[out, true]] : [[0, true], [20, true], [0, false]]) {
      const R = Math.max(n.r * k, this.ringR()) + r + 4 + more;
      for (const da of [0, 0.42, -0.42, 0.84, -0.84, 1.26, -1.26, 1.7, -1.7, 2.2, -2.2, 2.7, -2.7, Math.PI]) {
        const x = cx + Math.cos(a0 + da) * R, y = cy + Math.sin(a0 + da) * R;
        if (x < fr.l + r || x > fr.r - r || y < fr.t + r || y > fr.b - r || this.dynHit(x - r - 1, y - r - 1, x + r + 1, y + r + 1)) continue;
        if (strict && ((this.nameHit && this.nameHit(x - r, y - r, x + r, y + r)) || (this.titleHit && this.titleHit(x - r, y - r, x + r, y + r)))) continue;
        return { x, y, lx, ly };
      }
    }
    return null;
  }
  // the island under a world point, if any
  landAt(x, y) {
    for (const v of this.M.vaults) {
      const V = this.T.vaults.get(v.id), b = V.bbox;
      if (x >= b.x0 && x <= b.x1 && y >= b.y0 && y <= b.y1 && inRings(V.coast, x, y)) return v;
    }
    return null;
  }
  // The control point of a curve from a to b (screen px) that keeps to the sea: of a few bows to
  // either side, the one with the least of its middle over land, the flatter of two alike.
  seaBend(ax, ay, bx, by, bends) {
    let best = null, bestCost = 1e9;
    if (this.M.vaults.length > 80) return curve(ax, ay, bx, by, 0.14);
    for (const bend of bends || [0.14, -0.14, 0.3, -0.3, 0.5, -0.5, 0.75, -0.75]) {
      const m = curve(ax, ay, bx, by, bend);
      let cost = Math.abs(bend) * 2.5;
      for (let i = 2; i <= 18; i++) {
        const t = i / 20, u = 1 - t, x = u * u * ax + 2 * u * t * m[0] + t * t * bx, y = u * u * ay + 2 * u * t * m[1] + t * t * by;
        if (this.landAt(this.wx(x), this.wy(y))) cost += 1;
        else for (const r of this.M.repos) if (Math.hypot(this.sx(r.x) - x, this.sy(r.y) - y) < r.r * this.app.cam.k && i < 16) { cost += 0.5; break; }
        if (x < 4 || y < 4 || x > this.W - 4 || y > this.H - 4) cost += 2;
      }
      if (cost < bestCost - 1e-9) { bestCost = cost; best = m; }
    }
    return best;
  }
  // the whole memory in the free rectangle: its extent with a 6% margin, then drawn in a
  // little more if a harbour or a name on the outer coast would leave the rectangle
  home() {
    // two panes share one camera: the view must hold the names of both
    const panes = (this.app.panes || [this]).filter(p => p === this || (p.M && Math.abs(p.W - this.W) <= 2 && p.H === this.H));
    const key = (this.app.panes || [this]).map(p => p.index + ":" + p.version + ":" + p.W + "x" + p.H + (p.M ? "" : "-")).join(",");
    if (this.homeView && this.homeView.key === key) return this.homeView.v;
    const e = this.M.extent.slice(), ins = this.app.insets(true), f = this.free(ins);
    for (const p of panes) { const x = p.M.extent; e[0] = Math.min(e[0], x[0]); e[1] = Math.min(e[1], x[1]); e[2] = Math.max(e[2], x[2]); e[3] = Math.max(e[3], x[3]); }
    let v = this.fit({ x0: e[0], y0: e[1], x1: e[2], y1: e[3] }, 0.06, ins);
    const save = panes.map(p => p.kHome);
    if (this.app.split) {
      // Half a window is narrow, and an archipelago is wide. So in a pane of two the land
      // itself is fitted to the pane, with a fixed margin for names, and every name is set
      // inside that margin (above, below or on the inward side of its island). Only if an
      // island can then find no place for its name is the whole drawn a little smaller.
      const mx = 30, my = f.h < 480 ? 30 : 54, w = Math.max(1, e[2] - e[0]), h = Math.max(1, e[3] - e[1]);
      let k = Math.min((f.w - 2 * mx - 8) / w, (f.h - 2 * my - 8) / h);
      for (let i = 0; i < 14; i++) {
        let lost = 0;
        for (const p of panes) {
          // (names keep inside the pane's free rectangle: the margin round the land at this scale)
          p.kHome = k; p.homeBox = [e[0], e[1], e[2], e[3], Math.max(mx, (f.w - w * k) / 2 - 4), Math.max(my, (f.h - h * k) / 2 - 4)]; p.layouts.clear();
          const L = p.layout(0);
          for (const u of p.M.vaults) { const a = L.byId.get("v|" + u.id), b = L.byId.get("g|" + u.id); if (!(u.sealed ? ((a && a.inside) || b) : (a && !a.forced))) lost++; }
        }
        if (!lost) break;
        k *= 0.95;
      }
      v = { k, x: (e[0] + e[2]) / 2 - ((f.l + f.r) / 2 - this.W / 2) / k, y: (e[1] + e[3]) / 2 - ((f.t + f.b) / 2 - this.H / 2) / k };
      panes.forEach((p, i) => { p.kHome = save[i]; p.layouts.clear(); });
      this.homeView = { key, v };
      return v;
    }
    for (let i = 0; i < 40; i++) {
      // the labels move when the scale does, so they are laid out again at each try
      let x0 = e[0] * v.k, x1 = e[2] * v.k, y0 = e[1] * v.k, y1 = e[3] * v.k;
      for (const p of panes) {
        p.kHome = v.k; p.layouts.clear();
        for (const l of p.layout(0).labels) {
          const lx = l.wx * v.k + l.ox, ly = l.wy * v.k + l.oy;
          if (lx < x0) x0 = lx; if (lx + l.w > x1) x1 = lx + l.w; if (ly < y0) y0 = ly; if (ly + l.h > y1) y1 = ly + l.h;
        }
      }
      v.x = (x0 + x1) / 2 / v.k - ((f.l + f.r) / 2 - this.W / 2) / v.k;
      v.y = (y0 + y1) / 2 / v.k - ((f.t + f.b) / 2 - this.H / 2) / v.k;
      if (x1 - x0 <= f.w - 16 && y1 - y0 <= f.h - 12) break;
      v.k *= 0.98;
    }
    panes.forEach((p, i) => { p.kHome = save[i]; p.layouts.clear(); });
    this.homeView = { key, v };
    return v;
  }
  kMax() { return 22 / this.M.lineR; }
  kMin() { return 0.6 * this.kHome; }
  viewNote(n) {
    const f = this.free(), R = Math.min(170, 0.17 * f.w, 0.36 * f.h);
    const k = U.clamp(R / n.r, Math.min(1.6 * this.kHome, this.kMax()), this.kMax());
    return { x: n.x - ((f.l + f.r) / 2 - this.W / 2) / k, y: n.y - ((f.t + f.b) / 2 - this.H / 2) / k, k };
  }
  viewTerr(t) { return this.fit(this.T.terr.get(t.id).bbox, 0.06, null, this.kMax()); }
  viewVault(v) { return this.fit(this.T.vaults.get(v.id).bbox, 0.15, null, this.kMax()); }
  viewDist(d) { const R = this.T.dist.get(d.id); return R && R.bbox ? this.fit(R.bbox, 0.14, null, this.kMax()) : this.viewVault(d.V); }
  // (a view that stops a hair short of a step, as a fit to a folder does, is drawn with that step's names)
  bucket() { return Math.floor(Math.log(this.app.cam.k / this.kHome) / Math.log(Math.SQRT2) + 0.05); }

  // where a harbour's badge sits on screen
  harbourXY(a) {
    const V = this.T.vaults.get(a.slot), h = V && V.harbour.get(a.id);
    if (!h) return null;
    return { x: this.sx(h.x) + h.ux * 16, y: this.sy(h.y) + h.uy * 16, ux: h.ux, uy: h.uy };
  }

  // ---- static labels, per zoom bucket ----------------------------------------------------------
  // On a map of hundreds of islands, drawn in, names are laid out for the part of the map round
  // the frame (the frame's own tile of the map and one frame's width about it) and no more:
  // the work is then what is near, not what exists. Up to sixty islands the whole map is laid
  // out at once, the same for every frame of a zoom step.
  layoutKey(nb) {
    const M = this.M, kb = this.kHome * Math.pow(Math.SQRT2, nb);
    if (M.vaults.length <= 60 || nb < 2) return { key: nb, region: null };
    const tw_ = this.W / kb, th_ = this.H / kb, cam = this.app.cam, i = Math.floor(cam.x / tw_), j = Math.floor(cam.y / th_);
    return { key: nb + "|" + i + "|" + j, region: { x0: (i - 1) * tw_, y0: (j - 1) * th_, x1: (i + 2) * tw_, y1: (j + 2) * th_ } };
  }
  layout(nb) {
    const { key: lkey, region } = this.layoutKey(nb);
    let L = this.layouts.get(lkey);
    if (L) return L;
    const tLay = performance.now();
    const M = this.M, T = this.T, ctx = this.ctx, st = this.app.state;
    const near = b => !region || (b && b.x1 >= region.x0 && b.x0 <= region.x1 && b.y1 >= region.y0 && b.y0 <= region.y1);
    const nearV = id => !region || near(T.vaults.get(id).bbox);
    const kb = this.kHome * Math.pow(Math.SQRT2, nb), rho = M.lineR * kb, full = rho >= 3.2;
    const B = new Boxes(), labels = [];
    L = { kb, labels, terrBox: new Map(), distBox: new Map(), byId: new Map(), key: lkey };
    const X = x => x * kb, Y = y => y * kb;
    // a label is anchored at a world point, its box offset from it in px
    const tryAdd = (lab, pad, force) => {
      const x0 = X(lab.wx) + lab.ox, y0 = Y(lab.wy) + lab.oy;
      if (!force && B.hit(x0 - pad, y0 - pad, x0 + lab.w + pad, y0 + lab.h + pad)) return false;
      B.add(x0, y0, x0 + lab.w, y0 + lab.h);
      labels.push(lab); L.byId.set(lab.id, lab);
      return true;
    };
    // does a box (bucket px) cover a glyph of a note other than `self`?
    const overGlyph = (x0, y0, x1, y1, self) => {
      if (!full) return false;
      const c = M.cell, m = 4 / kb;
      for (let i = Math.floor((x0 / kb - M.maxFoot) / c); i <= Math.floor((x1 / kb + M.maxFoot) / c); i++)
        for (let j = Math.floor((y0 / kb - M.maxFoot) / c); j <= Math.floor((y1 / kb + M.maxFoot) / c); j++) {
          const b = M.grid.get(i + "," + j);
          if (!b) continue;
          for (const n of b) {
            if (n === self) continue;
            for (const l of n.L) if (l.x > x0 / kb - m && l.x < x1 / kb + m && l.y > y0 / kb - m && l.y < y1 / kb + m) return true;
          }
        }
      return false;
    };
    // harbour badges and reef marks are obstacles
    for (const a of M.avatars) {
      const V = T.vaults.get(a.slot), h = V && V.harbour.get(a.id);
      if (h) B.add(X(h.x) + h.ux * 16 - 17, Y(h.y) + h.uy * 16 - 17, X(h.x) + h.ux * 16 + 17, Y(h.y) + h.uy * 16 + 17);
    }
    // the best place for a w x h box (world units) inside a cell, from its row runs
    const fitRuns = (R, w, h, prefY, cover) => {
      const runs = R.runs;
      if (!runs.length) return null;
      const step = runs.length > 1 ? Math.abs(runs[1].y - runs[0].y) || 1 : 1, span = Math.max(1, Math.ceil(h / step));
      const H = Math.max(step, runs[runs.length - 1].y - runs[0].y);
      let best = null;
      for (let i = 0; i + span <= runs.length; i++) {
        if (runs[i + span - 1].y - runs[i].y > (span - 0.5) * step) continue;     // a gap in the rows
        let x0 = -Infinity, x1 = Infinity;
        for (let j = i; j < i + span; j++) { x0 = Math.max(x0, runs[j].x0); x1 = Math.min(x1, runs[j].x1); }
        const avail = x1 - x0, y = (runs[i].y + runs[i + span - 1].y) / 2;
        if (avail <= 0) continue;
        // (a name is written on open ground sooner than across the discs of its notes)
        const x = avail < w ? (x0 + x1) / 2 : U.clamp(R.cx, x0 + w / 2, Math.max(x0 + w / 2, x1 - w / 2));
        const score = (avail >= w ? 3 : 0) + Math.min(avail / w, 1.5) - 0.7 * Math.abs(y - prefY) / H - (cover && avail >= w ? 2.4 * Math.min(1.25, cover(x, y)) : 0);
        if (!best || score > best.score) best = { score, avail, y, x0, x1, x };
      }
      return best;
    };

    const split = !!this.app.split;
    // (in a pane of two, names keep inside the margin the home view left round the land)
    const HB = split && this.homeBox ? this.homeBox : null;
    const inBound = (x0, y0, w, h) => !HB || (x0 >= HB[0] * kb - HB[4] + 2 && x0 + w <= HB[2] * kb + HB[4] - 2 && y0 >= HB[1] * kb - HB[5] + 2 && y0 + h <= HB[3] * kb + HB[5] - 2);
    // is a box (bucket px) on the land of an island other than `self`, or within `pad` px of it?
    // (islands are found through a grid of their boxes: a crowded map has thousands)
    let vcell = 1;
    for (const v of M.vaults) { const b = T.vaults.get(v.id).bbox; vcell = Math.max(vcell, b.x1 - b.x0, b.y1 - b.y0); }
    const vgrid = new Map();
    for (const v of M.vaults) {
      const V = T.vaults.get(v.id), b = V.bbox;
      if (V.r0 === undefined) V.r0 = Math.min(b.x1 - b.x0, b.y1 - b.y0) / 2;
      for (let i = Math.floor(b.x0 / vcell); i <= Math.floor(b.x1 / vcell); i++) for (let j = Math.floor(b.y0 / vcell); j <= Math.floor(b.y1 / vcell); j++) {
        const key = i + "," + j; let g = vgrid.get(key); if (!g) vgrid.set(key, g = []); g.push(v);
      }
    }
    const rgrid = new Map();
    for (const r of M.repos) for (let i = Math.floor((r.x - r.r) / vcell); i <= Math.floor((r.x + r.r) / vcell); i++) for (let j = Math.floor((r.y - r.r) / vcell); j <= Math.floor((r.y + r.r) / vcell); j++) {
      const key = i + "," + j; let g = rgrid.get(key); if (!g) rgrid.set(key, g = []); g.push(r);
    }
    const landBox = (x0, y0, bw, bh, self, pad) => {
      const wx0 = (x0 - pad) / kb, wy0 = (y0 - pad) / kb, wx1 = (x0 + bw + pad) / kb, wy1 = (y0 + bh + pad) / kb;
      for (let i = Math.floor(wx0 / vcell); i <= Math.floor(wx1 / vcell); i++) for (let j = Math.floor(wy0 / vcell); j <= Math.floor(wy1 / vcell); j++) {
        const g = vgrid.get(i + "," + j) || [];
        for (const o of g) {
          if (o === self) continue;
          const V = T.vaults.get(o.id), b = V.bbox;
          if (!(wx0 < b.x1 && wx1 > b.x0 && wy0 < b.y1 && wy1 > b.y0)) continue;
          const nx = Math.max(6, Math.ceil((wx1 - wx0) * kb / 10)), ny = Math.max(2, Math.ceil((wy1 - wy0) * kb / 8));
          for (let a = 0; a <= nx; a++) {
            const px = wx0 + (wx1 - wx0) * a / nx;
            if (px < b.x0 || px > b.x1) continue;
            for (let c = 0; c <= ny; c++) { const py = wy0 + (wy1 - wy0) * c / ny; if (py >= b.y0 && py <= b.y1 && inRings(V.coast, px, py)) return true; }
          }
        }
        const rg = rgrid.get(i + "," + j);
        if (rg) for (const r of rg) if (wx0 < r.x + r.r && wx1 > r.x - r.r && wy0 < r.y + r.r && wy1 > r.y - r.r) return true;
      }
      return false;
    };

    // how much of a box lies on the discs of other notes (0..1), and does it cover a line?
    const onOthers = (x0, y0, w, h, self) => {
      let inside = 0, total = 0;
      const c = M.cell;
      const near = [];
      for (let i = Math.floor((x0 / kb - M.maxFoot) / c); i <= Math.floor(((x0 + w) / kb + M.maxFoot) / c); i++)
        for (let j = Math.floor((y0 / kb - M.maxFoot) / c); j <= Math.floor(((y0 + h) / kb + M.maxFoot) / c); j++) {
          const b = M.grid.get(i + "," + j);
          if (b) for (const n of b) if (n !== self) near.push(n);
        }
      if (rho >= 1) {
        const m = Math.max(3, 0.9 * rho) / kb;
        for (const n of near) for (const l of n.L) if (l.x > x0 / kb - m && l.x < (x0 + w) / kb + m && l.y > y0 / kb - m && l.y < (y0 + h) / kb + m) return 2;
      }
      for (let i = 0; i <= 6; i++) for (let j = 0; j <= 2; j++) {
        const px = (x0 + w * i / 6) / kb, py = (y0 + h * j / 2) / kb;
        total++;
        for (const n of near) if (Math.hypot(n.x - px, n.y - py) < n.r) { inside++; break; }
      }
      return inside / total;
    };

    // 4. the names of regions: territories, and the coloured districts of a one-territory vault
    // On a map of hundreds of islands a name is written only where its island is large enough
    // to carry it beside its own coast: the rest are named as the map is drawn in. No leaders
    // across the sea, no counts, no badges for a speck.
    const crowded = M.vaults.length > 60;
    // (a region's name that has no room on its own ground waits until the islands have their
    // names, and then takes a place in the sea that is left: an island's name comes first)
    const later = [];
    const nameRegion = (R, raw, counts, base, Vt, hasCell, phase) => {
      const bw = (R.bbox.x1 - R.bbox.x0) * kb;
      if (crowded && bw < 44) return null;
      const name = raw.replace(/[-_/]+/g, " ").toUpperCase();
      const size = U.clamp(0.085 * Math.sqrt(R.area) * kb, 11, 30);
      const make = (sz, rows, withCounts) => {
        const font = "600 " + sz.toFixed(1) + "px " + SANS, sp = 0.22 * sz;
        const cf = "500 " + (sz >= 15 ? 11.5 : 10.5) + "px " + SANS, cw = withCounts ? tw(ctx, cf, counts) : 0;
        const ws = rows.map(r => tw(ctx, font, r, sp));
        const w = Math.max(...ws, cw), h = rows.length * sz * 1.12 + (withCounts ? (sz >= 15 ? 16 : 14) : 0);
        return { font, sp, ws, w, h, sz, rows, withCounts, cf, cw };
      };
      const words = name.split(" ");
      let two = null;
      if (words.length > 1) {
        let bi = 1, bd = 1e9;
        for (let i = 1; i < words.length; i++) { const d = Math.abs(words.slice(0, i).join(" ").length - words.slice(i).join(" ").length); if (d < bd) { bd = d; bi = i; } }
        two = [words.slice(0, bi).join(" "), words.slice(bi).join(" ")];
      }
      // every name carries its counts where there is room for them; a name too large for its
      // cell is tried smaller, then on two rows, then without the counts
      // The layout kept a plate of clear ground for this name on top of the folder's notes:
      // the name is written there, as large as the plate holds, and on no mark.
      const plate = phase !== 2 && !crowded && base.R && base.R.plate;
      if (plate) {
        const pw = plate[2] * kb, ph = plate[3] * kb, opts = [];
        for (const wc of counts ? [true, false] : [false]) { opts.push([[name], wc]); if (two) opts.push([two, wc]); }
        let withCounts = 0;
        for (const [rows, wc] of opts) {
          const unit = make(10, rows, false), ch = wc ? 15 : 0;
          // (without its counts a name is no larger than it would have been with them, and a half)
          const top = wc ? (base.D ? 15 : U.clamp(1.15 * size, 14, 28)) : Math.max(12, 1.5 * withCounts);
          const sz = Math.min(top, (pw + 4) / (unit.w / 10), (ph - ch) / (rows.length * 1.12));
          if (wc && rows.length === 1) withCounts = sz;
          if (sz < (wc ? 9.5 : 10)) continue;
          const g = make(sz, rows, wc);
          if (wc && g.cw > Math.max(pw, g.w) + 12) continue;
          const lab = Object.assign({}, base, { wx: plate[0], wy: plate[1], ox: -g.w / 2, oy: -g.h / 2, w: g.w, h: g.h, g, counts: wc ? counts : null, cf: g.cf, cw: g.cw, onPlate: true });
          if (tryAdd(lab, 2)) return lab;
        }
      }
      const small = Math.max(11, size * 0.7), tries = [];
      for (const wc of counts ? [true, false] : [false]) {
        tries.push([size, [name], wc]);
        if (two) tries.push([size, two, wc]);
        if (small < size) { tries.push([small, [name], wc]); if (two) tries.push([small, two, wc]); }
      }
      if (phase !== 2 && bw >= 44) for (const [sz, rows, wc] of tries) {
        const g = make(sz, rows, wc);
        const f = fitRuns(R, g.w / kb / 0.9, g.h / kb, R.cy, (x, y) => onOthers(x * kb - g.w / 2, y * kb - g.h / 2, g.w, g.h, null));
        if (!f || f.avail < g.w / kb / 0.9) continue;
        const lab = Object.assign({}, base, { wx: f.x, wy: f.y, ox: -g.w / 2, oy: -g.h / 2, w: g.w, h: g.h, g, counts: wc ? counts : null, cf: g.cf, cw: g.cw });
        if (tryAdd(lab, 6)) return lab;
      }
      if (crowded) return null;
      if (phase !== 2) { later.push([R, raw, counts, base, Vt, hasCell]); return null; }
      // into the sea on a leader, from the coast point nearest the cell's middle
      const vcx = (Vt.bbox.x0 + Vt.bbox.x1) / 2, vcy = (Vt.bbox.y0 + Vt.bbox.y1) / 2, ang0 = Math.atan2(R.cy - vcy, R.cx - vcx);
      for (const wc of counts ? [true, false] : [false]) {
        const g = make(Math.max(11, Math.min(size, 12.5)), [name], wc);
        for (const da of [0, 0.35, -0.35, 0.7, -0.7, 1.05, -1.05]) {
          const ux = Math.cos(ang0 + da), uy = Math.sin(ang0 + da);
          let d = 0, leftCell = false, ok = true, dLeft = 0;
          const stepw = T.G.S * 0.5;
          for (; d < 6 * Vt.bbox.x1 - 6 * Vt.bbox.x0; d += stepw) {
            const px = R.cx + ux * d, py = R.cy + uy * d;
            if (!leftCell) { if (!inRings(R.rings, px, py)) { leftCell = true; dLeft = d; } }
            if (leftCell && !inRings(Vt.coast, px, py)) break;
            if (leftCell && d > Math.max(R.bbox.x1 - R.bbox.x0, R.bbox.y1 - R.bbox.y0) * 1.2 + 40 / kb) { ok = false; break; }
          }
          if (!ok) continue;
          if ((d - dLeft) * kb > 14) continue;            // (a leader never crosses another folder to reach the sea)
          const cxp = R.cx + ux * d, cyp = R.cy + uy * d;
          const lab = Object.assign({}, base, { sea: true, wx: cxp, wy: cyp,
                        ox: ux * 16 + (ux >= 0 ? 0 : -g.w) + (Math.abs(ux) < 0.35 ? -g.w / 2 * (ux >= 0 ? 1 : -1) : 0), oy: uy * 16 - g.h / 2 + uy * g.h * 0.6,
                        w: g.w, h: g.h, g, counts: wc ? counts : null, cf: g.cf, cw: g.cw, leader: { ux, uy, from: [R.cx, R.cy] } });
          const x0 = X(lab.wx) + lab.ox, y0 = Y(lab.wy) + lab.oy;
          if (landBox(x0, y0, g.w, g.h, null, 3) || !inBound(x0, y0, g.w, g.h)) continue;
          if (tryAdd(lab, 5)) return lab;
        }
      }
      if (!hasCell) return null;
      // an inland cell too small for its name carries it at its middle regardless
      const g = make(11, [name], false);
      const lab = Object.assign({}, base, { wx: R.cx, wy: R.cy, ox: -g.w / 2, oy: -g.h / 2, w: g.w, h: g.h, g, counts: null });
      tryAdd(lab, 0, true);
      return lab;
    };
    const terrs = M.terrs.filter(t => !t.single).sort((a, b) => T.terr.get(b.id).area - T.terr.get(a.id).area || (a.id < b.id ? -1 : 1));
    for (const t of terrs) {
      if (!near(T.terr.get(t.id).bbox)) continue;
      const placed = nameRegion(T.terr.get(t.id), t.name, U.plural(t.notes, "note") + " · " + U.plural(t.lines, "line"),
                                { id: "t|" + t.id, prio: 4, kind: "terr", T: t, V: t.V, R: t }, T.vaults.get(t.vault), true);
      if (placed && !placed.sea) L.terrBox.set(t.id, placed);
    }
    for (const t of M.terrs) {
      if (!t.hued || T.vaults.get(t.vault).r0 * kb < 60 || !nearV(t.vault)) continue;
      const ds = t.dists.filter(d => T.dist.get(d.id) && T.dist.get(d.id).bbox).sort((a, b) => T.dist.get(b.id).area - T.dist.get(a.id).area || (a.id < b.id ? -1 : 1));
      for (const d of ds) {
        // (a folder's name; the notes that sit in no folder are named by their own titles)
        if (!d.name) continue;
        const placed = nameRegion(T.dist.get(d.id), d.name.split("~").pop(), split ? "" : U.plural(d.notes, "note") + " · " + U.plural(d.lines, "line"),
                                  { id: d.id, prio: 4, kind: "terr", T: t, V: t.V, R: d, D: d }, T.vaults.get(t.vault), false);
        if (placed && !placed.sea) L.distBox.set(d.id, placed);
      }
    }

    // 5. vault names, sealed labels, harbour labels
    const mine = M.chain, showAll = M.avatars.length <= 12 && !split && this.W >= 1000;      // in half a window the others are named on hover
    const harbourLabels = (own) => {
      for (const a of M.avatars) {
        const V = T.vaults.get(a.slot), h = V && V.harbour.get(a.id);
        if (!h || mine.has(a.id) !== own || !(own || showAll) || !near(V.bbox)) continue;
        // (in a pane of two the island of an identity is named in the same words as the identity:
        // the name is written once, by the island, and the badge on its coast is that identity)
        if (split && a.id.replace(":", "/") === a.slot) continue;
        if (V.r0 * kb < 40 && !own) continue;
        const f = (own ? "600 " : "") + "11px " + MONO, w = tw(ctx, f, a.id);
        const base = { id: "h|" + a.id, prio: 5, kind: "harbour", A: a, V: M.vaultBy.get(a.slot), wx: h.x, wy: h.y, w, h: 14, f };
        const side = (ux, uy) => ({ ox: h.ux * 16 + (Math.abs(ux) > 0.5 ? (ux > 0 ? 16 : -16 - w) : -w / 2), oy: h.uy * 16 + (Math.abs(ux) > 0.5 ? -7 : (uy > 0 ? 14 : -28)) });
        const opts = [side(h.ux, h.uy), side(1, 0), side(-1, 0), side(0, 1), side(0, -1)];
        for (const o of opts) {
          const x0 = X(h.x) + o.ox, y0 = Y(h.y) + o.oy;
          if (landBox(x0, y0, w, 14, null, 2) || !inBound(x0, y0, w, 14)) continue;
          if (tryAdd(Object.assign({}, base, o), 4)) break;
        }
      }
    };
    // A vault's name stands by its own coast: above, below, beside, then at a corner. A place is
    // refused if it touches another island's land, another label, or comes within 24 px of
    // another vault's name on the same baseline. With no such place it goes out to open sea
    // on a leader to its coast.
    const VN = new Boxes(), vnames = { push: b => VN.add(b[0], b[1], b[2], b[3]) };
    // the land's own extent: every island and reef, no names
    const LAND = [Infinity, Infinity, -Infinity, -Infinity];
    for (const v of M.vaults) { const b = T.vaults.get(v.id).bbox; LAND[0] = Math.min(LAND[0], b.x0); LAND[1] = Math.min(LAND[1], b.y0); LAND[2] = Math.max(LAND[2], b.x1); LAND[3] = Math.max(LAND[3], b.y1); }
    for (const r of M.repos) { LAND[0] = Math.min(LAND[0], r.x - r.r); LAND[1] = Math.min(LAND[1], r.y - r.r); LAND[2] = Math.max(LAND[2], r.x + r.r); LAND[3] = Math.max(LAND[3], r.y + r.r); }
    const sameLine = (x0, y0, w, h) => VN.hit(x0 - 24, y0 - 2, x0 + w + 24, y0 + h + 2);
    const placeName = (v, V, base, w, h, pad) => {
      const cx = (V.bbox.x0 + V.bbox.x1) / 2, cy = (V.bbox.y0 + V.bbox.y1) / 2;
      const cands = [];
      for (const g of [6, 14]) {
        cands.push({ wx: cx, wy: V.bbox.y0, ox: -w / 2, oy: -h - g }, { wx: cx, wy: V.bbox.y1, ox: -w / 2, oy: g + 2 },
                   { wx: V.bbox.x1, wy: cy, ox: g + 4, oy: -h / 2, left: true }, { wx: V.bbox.x0, wy: cy, ox: -w - g - 4, oy: -h / 2, right: true },
                   { wx: V.bbox.x0, wy: V.bbox.y0, ox: 0, oy: -h - g, left: true }, { wx: V.bbox.x1, wy: V.bbox.y0, ox: -w, oy: -h - g, right: true },
                   { wx: V.bbox.x0, wy: V.bbox.y1, ox: 0, oy: g + 2, left: true }, { wx: V.bbox.x1, wy: V.bbox.y1, ox: -w, oy: g + 2, right: true });
      }
      const free = (x0, y0) => inBound(x0, y0, w, h) && !landBox(x0, y0, w, h, null, 5) && !sameLine(x0, y0, w, h) && !B.hit(x0 - pad, y0 - pad, x0 + w + pad, y0 + h + pad);
      // (half a window is narrow: there a name is set on the side that widens the map least, so
      // the islands can be drawn larger; a name beyond the outermost coast costs every island its size)
      if (split) {
        const over = c => { const x0 = X(c.wx) + c.ox, y0 = Y(c.wy) + c.oy; return Math.max(0, X(LAND[0]) - x0) + Math.max(0, x0 + w - X(LAND[2])) + 0.6 * (Math.max(0, Y(LAND[1]) - y0) + Math.max(0, y0 + h - Y(LAND[3]))); };
        cands.forEach((c, i) => { c.i = i; c.over = Math.round(over(c) / 10); });
        cands.sort((a, b) => (a.over + 0.4 * a.i) - (b.over + 0.4 * b.i) || a.i - b.i);      // (and a near place sooner than a far one on a long leader)
      }
      for (const c of cands) {
        const x0 = X(c.wx) + c.ox, y0 = Y(c.wy) + c.oy;
        if (!free(x0, y0)) continue;
        const lab = Object.assign({}, base, c, { w, h });
        tryAdd(lab, 0, true); vnames.push([x0, y0, x0 + w, y0 + h]);
        return lab;
      }
      if (crowded) return null;
      // open sea, on a leader: rings of places round the island, nearest first
      const rx = (V.bbox.x1 - V.bbox.x0) / 2 * kb, ry = (V.bbox.y1 - V.bbox.y0) / 2 * kb;
      const me = M.extent, mcx = (me[0] + me[2]) / 2, mcy = (me[1] + me[3]) / 2;
      const edge = Math.abs(cx - mcx) > 0.3 * (me[2] - me[0]) || Math.abs(cy - mcy) > 0.3 * (me[3] - me[1]);
      const aIn = edge ? Math.round(Math.atan2(mcy - cy, mcx - cx) / (Math.PI / 8)) * (Math.PI / 8) : -Math.PI / 2;
      for (const d of [22, 44, 72, 108, 150, 200, 260]) for (const clear of [true, false]) for (let i = 0; i < 16; i++) {   // (nearest first; at one distance, a leader that crosses no label)
        // (an island at the edge of the map looks inward for its name first: a name set out to
        // sea beyond the edge widens the map, and the frame or a card of the page then cuts it)
        const a = aIn + (i % 2 ? 1 : -1) * Math.ceil(i / 2) * Math.PI / 8, ux = Math.cos(a), uy = Math.sin(a);
        const bxc = X(cx) + ux * (rx + d + w / 2), byc = Y(cy) + uy * (ry + d + h / 2), x0 = bxc - w / 2, y0 = byc - h / 2;
        if (!free(x0, y0)) continue;
        // the coast point the leader runs to: from the box towards the island's middle
        let t = 0, px = bxc / kb, py = byc / kb;
        for (; t <= 1; t += 0.02) { px = (bxc + (X(cx) - bxc) * t) / kb; py = (byc + (Y(cy) - byc) * t) / kb; if (inRings(V.coast, px, py)) break; }
        // the leader crosses no other label, and no later label is set across it
        const ex = X(px), ey = Y(py), ln = Math.hypot(ex - bxc, ey - byc) || 1, run = [];
        for (let s = 0; s <= ln; s += 5) {
          const qx = bxc + (ex - bxc) * s / ln, qy = byc + (ey - byc) * s / ln;
          if (qx > x0 - 2 && qx < x0 + w + 2 && qy > y0 - 2 && qy < y0 + h + 2) continue;
          run.push([qx - 3, qy - 3, qx + 3, qy + 3]);
        }
        if (clear && run.some(b => B.hit(b[0], b[1], b[2], b[3]))) continue;
        const lab = Object.assign({}, base, { wx: px, wy: py, ox: x0 - X(px), oy: y0 - Y(py), w, h, lead: true, left: ux > 0.4, right: ux < -0.4 });
        tryAdd(lab, 0, true); vnames.push([x0, y0, x0 + w, y0 + h]);
        for (const b of run) B.add(b[0], b[1], b[2], b[3]);
        return lab;
      }
      return null;
    };
    harbourLabels(true);
    const byRoom = M.vaults.slice().sort((a, b) => (a.sealed - b.sealed) || b.r - a.r || (a.id < b.id ? -1 : 1));
    for (const v of byRoom) {
      const V = T.vaults.get(v.id), R0 = V.r0 * kb;
      if (!near(V.bbox)) continue;
      // Compare: who reads this vault, in one short pill under its name
      const tag = this.app.tagFor ? this.app.tagFor(this.index, v) : null;
      const tf = "500 11px " + SANS, tagText = tag ? tag.join(" · ") : "", tgw = tag ? tw(ctx, tf, tagText) + 14 : 0;
      const nf = (v.sealed ? "italic 400 14px " : "italic 400 15px ") + SERIF, cf = "500 11.5px " + SANS, nw = tw(ctx, nf, v.name);
      if (crowded && R0 < (tag ? 12 : 14)) continue;                 // (a speck on a crowded map is named when the map is drawn in)
      if (v.sealed) {
        // inside: the lock, and the name where the island is wide enough to hold it on one line
        const ef = "600 10px " + SANS, inside = nw + 10 <= 1.62 * R0 && R0 >= 28, eyebrow = inside && R0 >= 46 && !tag;
        const ew = eyebrow ? tw(ctx, ef, "SEALED", 1.5) : 0;
        if (R0 >= 9) {
          const w = inside ? Math.max(nw, ew, 12) : 12, h = inside ? (eyebrow ? 46 : 31) : 12;
          tryAdd({ id: "v|" + v.id, prio: 5, kind: "sealed", V: v, wx: v.x, wy: v.y, ox: -w / 2, oy: -h / 2, w, h, nf, ef, nw, ew, inside, eyebrow }, 4, true);
        }
        // outside: the name if it did not fit, and the pill
        const rows = (inside ? 0 : 1) + (tag ? 1 : 0);
        if (rows) {
          const sub = inside || tag ? "" : "sealed", sw = sub ? tw(ctx, cf, sub) : 0;
          const w = Math.max(inside ? 0 : nw, sw, tgw), h = (inside ? 0 : 18) + (sub ? 15 : 0) + (tag ? 21 : 0);
          const gl = { id: "g|" + v.id, prio: 5, kind: "vault", V: v, nf, cf, nw, sw, sub, tf, tagText, tgw, noName: inside, quiet: true };
          // (no room for "sealed" under the name: the name alone; the hatch and the lock say the rest)
          if (!placeName(v, V, gl, w, h, 4) && sub && !inside) placeName(v, V, Object.assign({}, gl, { sub: "", sw: 0 }), Math.max(nw, tgw), 18 + (tag ? 21 : 0), 3);
        }
        continue;
      }
      const sub = split || (crowded && R0 < 40) ? "" : v.written.length ? U.plural(v.written.length, "note") + " · " + U.plural(v.nLines, "line") : "nothing written yet";
      const sw = sub ? tw(ctx, cf, sub) : 0;
      const base = { id: "v|" + v.id, prio: 5, kind: "vault", V: v, nf, cf, nw, sw, sub, tf, tagText, tgw };
      const full2 = () => placeName(v, V, base, Math.max(nw, sw, tgw), 18 + (sub ? 16 : 0) + (tag ? 21 : 0), 5);
      // no room for the rows under the name: the name alone (and its pill), which every island is owed
      if (!full2() && !(sub && placeName(v, V, Object.assign({}, base, { sub: "", sw: 0 }), Math.max(nw, tgw), 18 + (tag ? 21 : 0), 3)) && !crowded) {
        const w = Math.max(nw, tgw), h = 18 + (tag ? 21 : 0);
        const lab = Object.assign({}, base, { sub: "", sw: 0, wx: (V.bbox.x0 + V.bbox.x1) / 2, wy: V.bbox.y0, ox: -w / 2, oy: -h - 6, w, h, forced: true });
        tryAdd(lab, 0, true);
      }
    }
    for (const a of later) {
      const placed = nameRegion(a[0], a[1], a[2], a[3], a[4], a[5], 2);
      if (placed && !placed.sea) { if (a[3].D) L.distBox.set(a[3].D.id, placed); else L.terrBox.set(a[3].T.id, placed); }
    }
    harbourLabels(false);

    // (nothing is written in the band just over a folder's name, where it would read as part of
    // the name; and a badge on a coast keeps clear water round it)
    for (const lab of [...L.terrBox.values(), ...L.distBox.values()]) { const x0 = X(lab.wx) + lab.ox, y0 = Y(lab.wy) + lab.oy; B.add(x0, y0 - 18, x0 + lab.w, y0); }

    // 7. the names of the sub-folders of a folder of the large map: plain small caps in the
    // folder's ink, each under its own cluster of discs (or over it), well inside its own
    // ground and a line clear of the folder's name
    for (const t of M.terrs) {
      if (t.dists.length < 2 || t.hued || !nearV(t.vault)) continue;
      for (const d of t.dists) {
        const R = T.dist.get(d.id);
        if (!d.name || !R || !R.bbox || (R.bbox.x1 - R.bbox.x0) * kb < 110 || !d.written.length) continue;
        const f = "500 10.5px " + SANS, sp = 1.7, text = d.name.split("~").pop().replace(/[-_/]+/g, " ").toUpperCase(), w = tw(ctx, f, text, sp), h = 13;
        let px0 = Infinity, px1 = -Infinity, py0 = Infinity, py1 = -Infinity;
        for (const n of d.written) { px0 = Math.min(px0, n.x - n.r); px1 = Math.max(px1, n.x + n.r); py0 = Math.min(py0, n.y - n.r); py1 = Math.max(py1, n.y + n.r); }
        const cx = (px0 + px1) / 2, rings = R.rings && R.rings.length ? R.rings : T.terr.get(t.id).rings;
        const own = (bx, by) => [[0, 0], [1, 0], [0, 1], [1, 1], [0.5, 0.5]].every(([fx, fy]) => inRings(rings, (bx - 10 + (w + 20) * fx) / kb, (by - 9 + (h + 18) * fy) / kb));
        const spots = [[cx, py1, 9], [cx, py0, -9 - h], [cx, py1, 20], [cx, py0, -20 - h], [px0 + (px1 - px0) * 0.3, py1, 12], [px0 + (px1 - px0) * 0.7, py1, 12], [px0 + (px1 - px0) * 0.3, py0, -12 - h], [px0 + (px1 - px0) * 0.7, py0, -12 - h],
                       [cx, py1, 34], [cx, py0, -34 - h], [px0 + (px1 - px0) * 0.15, py1, 4], [px0 + (px1 - px0) * 0.85, py1, 4], [px0 + (px1 - px0) * 0.15, py0, -4 - h], [px0 + (px1 - px0) * 0.85, py0, -4 - h]];
        for (const [wx, wy, oy] of spots) {
          const bx = X(wx) - w / 2, by = Y(wy) + oy;
          if (!own(bx, by) || B.hit(bx - 6, by - 13, bx + w + 6, by + h + 13) || onOthers(bx, by, w, h, null) > 0.08) continue;
          tryAdd({ id: d.id, prio: 7, kind: "dist", D: d, T: t, V: t.V, wx, wy, ox: -w / 2, oy, w, h, f, sp, text }, 0, true);
          break;
        }
        // (no clear ground of its own: the name is set across the middle of its own cluster, on a plate of the folder's ground)
        if (!L.byId.has(d.id)) for (const fy of [0.5, 0.36, 0.64, 0.22, 0.78]) {
          const wy = py0 + (py1 - py0) * fy, bx = X(cx) - w / 2, by = Y(wy) - h / 2;
          if (B.hit(bx - 8, by - 6, bx + w + 8, by + h + 6)) continue;
          tryAdd({ id: d.id, prio: 7, kind: "dist", D: d, T: t, V: t.V, wx: cx, wy, ox: -w / 2, oy: -h / 2, w, h, f, sp, text, plate: true }, 4, true);
          break;
        }
      }
    }

    // 6 and 8. note labels: chiefs first, then the rest, each by importance. A title stands
    // against its own disc, inside its own folder, off every line and off every other name;
    // a title with no such place is not written (the folder's name and the rail still say it).
    const cand = [];
    // one row, or two split at the space nearest the middle
    const rowsOf = (text, f, maxW) => {
      if (tw(ctx, f, text) <= maxW || !text.includes(" ")) return [text];
      let bi = -1, bd = 1e9;
      for (let i = 0; i < text.length; i++) if (text[i] === " ") { const d = Math.abs(i - text.length / 2); if (d < bd) { bd = d; bi = i; } }
      return [text.slice(0, bi), text.slice(bi + 1)];
    };
    for (const t of M.terrs) {
      const R = T.terr.get(t.id), bw = (R.bbox.x1 - R.bbox.x0) * kb;
      if (T.vaults.get(t.vault).r0 * kb < 40 || !near(R.bbox)) continue;
      const K = bw < 120 ? 2 : bw < 420 ? 4 : bw < 600 ? 7 : 1e9;
      // (a folder is never a field of nameless discs: so many of its chief notes carry their
      // titles on a tag across the discs, where there is no clear ground beside them)
      const quota = bw < 90 ? 1 : bw < 420 ? 3 : bw < 600 ? 5 : bw < 900 ? 12 : 18;
      for (const n of t.written) {
        const Rn = n.r * kb;
        if (n.tag || n.rank < Math.max(K, 4 * quota) || Rn >= 22) cand.push({ n, chief: n.rank < Math.min(K, 8) && t.chiefSet.has(n.id), Rn, quota, plain: n.rank < K || Rn >= 22 });
      }
    }
    // (a sub-folder's notes often begin with its name, which its own label already says: there the title is the rest)
    const shortOf = n => {
      const s = String(n.title || n.note), d = n.D;
      if (!d || !d.name || n.T.hued || !L.byId.has(d.id)) return s;
      const pre = d.name.split("~").pop().replace(/[-_/]+/g, " ").toLowerCase() + " ";
      return s.toLowerCase().startsWith(pre) && s.length - pre.length >= 3 ? s.slice(pre.length).replace(/^[\s:·-]+/, "").replace(/^./, c => c.toUpperCase()) : s;
    };
    const titled = new Map();          // titles written so far, by folder
    L.titled = titled;
    const pending = [];
    cand.sort((a, b) => (b.chief - a.chief) || (b.n.imp || 0) - (a.n.imp || 0) || (a.n.id < b.n.id ? -1 : 1));
    for (const c of cand) {
      // (in a pane of two every title is set in one size: a small map has no room for a hierarchy of them)
      const n = c.n, f = (c.chief && !split ? "500 13px " : "500 12px ") + SANS, text = U.trim(shortOf(n), 34), w = tw(ctx, f, text), h = 15;
      const R = n.n ? n.r : Math.max(n.r, 5.5 / kb), g = 3, Rd = n.T.hued && n.D ? T.dist.get(n.D.id) : null, Rt = n.T.hued && n.D ? (Rd && Rd.rings ? Rd : null) : T.terr.get(n.T.id), Vt = T.vaults.get(n.V.id);
      // a small vault: the layout kept a strip for this title, under the disc or over it
      if (n.tag) {
        // (13 px where the strip holds that; down to 11 px, on two rows, before a title is cut)
        const sw = n.tag[2] * kb, sh = n.tag[3] * kb;
        let f3 = "", rows = null;
        for (const sz of split ? [12, 11.5] : [13, 12, 11]) {
          f3 = "500 " + sz + "px " + SANS;
          rows = sh >= 2 * sz ? rowsOf(text, f3, sw + 4) : [text];
          if (rows.every(r => tw(ctx, f3, r) <= sw + 8)) break;
        }
        // (a strip too narrow on screen for more than a stub of the title is left: "He…" names nothing,
        // and the title then looks for clear ground on its own island like any other)
        const whole = rows.join(" ");
        rows = rows.map(r => tw(ctx, f3, r) > sw + 10 ? cut(ctx, f3, r, sw + 10) : r);
        const stub = rows.join(" ").replace(/…/g, "").length < Math.min(whole.length, 7);
        const ws = rows.map(r => tw(ctx, f3, r)), w3 = Math.max(...ws), h3 = rows.length * 15, under = n.tag[1] > n.y;
        const wy = under ? n.tag[1] - n.tag[3] / 2 : n.tag[1] + n.tag[3] / 2, oy = under ? Math.min(3, Math.max(0, (sh - h3) / 2)) : -h3 - Math.min(3, Math.max(0, (sh - h3) / 2));
        const x0 = X(n.tag[0]) - w3 / 2, y0 = Y(wy) + oy;
        if (!stub && !B.hit(x0 - 2, y0 - 1, x0 + w3 + 2, y0 + h3 + 1)) {
          tryAdd({ id: n.id, prio: 6, kind: "note", N: n, T: n.T, V: n.V, R: n.R, wx: n.tag[0], wy, ox: -w3 / 2, oy, w: w3, h: h3, f: f3, text, rows, ws, strip: true }, 0, true);
          titled.set(n.T.id, (titled.get(n.T.id) || 0) + 1);
          continue;
        }
      }
      const D = 0.74 * R;
      const order = [{ wx: n.x, wy: n.y + R, ox: -w / 2, oy: g }, { wx: n.x, wy: n.y - R, ox: -w / 2, oy: -h - g },
                     { wx: n.x + R, wy: n.y, ox: g + 1, oy: -h / 2 }, { wx: n.x - R, wy: n.y, ox: -g - 1 - w, oy: -h / 2 },
                     { wx: n.x + D, wy: n.y + D, ox: 7, oy: 4, lead: true }, { wx: n.x - D, wy: n.y + D, ox: -7 - w, oy: 4, lead: true },
                     { wx: n.x + D, wy: n.y - D, ox: 7, oy: -h - 4, lead: true }, { wx: n.x - D, wy: n.y - D, ox: -7 - w, oy: -h - 4, lead: true }];
      const base = { id: n.id, prio: c.chief ? 6 : 8, kind: "note", N: n, T: n.T, V: n.V, R: n.R, w, h, f, text };
      // (a small vault is one territory: there a title may stand anywhere on its own island)
      const rings = Rt ? Rt.rings : Vt.coast;
      let placed = false;
      const count = () => titled.set(n.T.id, (titled.get(n.T.id) || 0) + 1);
      if (!c.plain && (titled.get(n.T.id) || 0) >= c.quota) continue;
      for (const o of order) {
        const x0 = X(o.wx) + o.ox, y0 = Y(o.wy) + o.oy;
        if (B.hit(x0 - 5, y0 - 3, x0 + w + 5, y0 + h + 3)) continue;
        let inOwn = true;
        const m = n.T.hued ? 0 : n.n ? 5 : 1;
        for (const [fx, fy] of [[0.5, 0.5], [0.04, 0.2], [0.96, 0.2], [0.04, 0.8], [0.96, 0.8]]) if (!inRings(rings, (x0 - m + (w + 2 * m) * fx) / kb, (y0 - m + (h + 2 * m) * fy) / kb)) { inOwn = false; break; }
        if (!inOwn) continue;
        if (onOthers(x0, y0, w, h, n) > (n.T.hued ? 0.34 : 0.12)) continue;
        tryAdd(Object.assign({}, base, o), 0, true);
        placed = true; count();
        break;
      }
      // Packed among its neighbours with no clear ground beside it, a note carries its title
      // across its own disc, where the disc is wide enough to hold it: the lines under the
      // words step back, and the title is on nothing but its own note.
      if (!placed && c.Rn >= 26) {
        const room = 2 * Math.sqrt(Math.max(0, c.Rn * c.Rn - 64)) - 6, t2 = w <= room ? text : cut(ctx, f, text, room), w2 = w <= room ? w : tw(ctx, f, t2);
        const x0 = X(n.x) - w2 / 2, y0 = Y(n.y) - h / 2;
        if (t2.length >= Math.min(text.length, 9) && !B.hit(x0 - 4, y0 - 2, x0 + w2 + 4, y0 + h + 2))
          { placed = tryAdd(Object.assign({}, base, { wx: n.x, wy: n.y, ox: -w2 / 2, oy: -h / 2, w: w2, text: t2, over: true }), 0, true); count(); }
      }
      if (!placed) pending.push(c);
    }

    // 8b. Callouts. A pack of small discs has no clear ground between them for their titles:
    // so the titles of the discs at its rim are set round the pack, left and right of it, in
    // rows that follow its outline, each tied to its own disc by a hairline. A title stands
    // on its own folder's clear ground or in the open sea beside it, on no disc, no other
    // name and no other folder; its hairline crosses no name. The rows keep the order of the
    // discs, so no two hairlines cross.
    const spread = (ys, p) => {
      const bl = [];
      for (const y of ys) {
        bl.push({ n: 1, sum: y, s: y });
        while (bl.length > 1) {
          const b = bl[bl.length - 1], a = bl[bl.length - 2];
          if (a.s + a.n * p <= b.s) break;
          a.sum += b.sum - b.n * a.n * p; a.n += b.n; a.s = a.sum / a.n; bl.pop();
        }
      }
      const out = [];
      for (const b of bl) for (let j = 0; j < b.n; j++) out.push(b.s + j * p);
      return out;
    };
    if (!split) for (const t of M.terrs) {
      if (t.hued || t.single || T.vaults.get(t.vault).r0 * kb < 40 || !near(T.terr.get(t.id).bbox)) continue;
      const Vt = T.vaults.get(t.vault), ringsOfD = d => { const R = T.dist.get(d.id); return R && R.rings && R.rings.length ? R.rings : T.terr.get(t.id).rings; };
      const packs = t.dists.length ? t.dists.map(d => [d, d.written, ringsOfD(d)]) : [[t, t.written, T.terr.get(t.id).rings]];
      for (const [, all, rings] of packs) {
        if (all.length < 4) continue;
        const rest = all.filter(n => !L.byId.has(n.id)).sort((a, b) => a.rank - b.rank);
        if (!rest.length) continue;
        let y0 = Infinity, y1 = -Infinity, x0 = Infinity, x1 = -Infinity;
        const rs = [];
        for (const n of all) { y0 = Math.min(y0, Y(n.y - n.r)); y1 = Math.max(y1, Y(n.y + n.r)); x0 = Math.min(x0, X(n.x - n.r)); x1 = Math.max(x1, X(n.x + n.r)); rs.push(n.r * kb); }
        rs.sort((a, b) => a - b);
        const Rp = Math.max(x1 - x0, y1 - y0) / 2, med = rs[rs.length >> 1], pitch = 15, deep = 2.5 * med + 4;
        const edge = (y, side) => {
          let e = side < 0 ? Infinity : -Infinity;
          for (const n of all) {
            const r = n.r * kb + 1, dy = Math.max(0, Math.abs(Y(n.y) - y) - 6);
            if (dy >= r) continue;
            const hx = Math.sqrt(r * r - dy * dy);
            e = side < 0 ? Math.min(e, X(n.x) - hx) : Math.max(e, X(n.x) + hx);
          }
          return isFinite(e) ? e : side < 0 ? (x0 + x1) / 2 - 8 : (x0 + x1) / 2 + 8;
        };
        const budget = Math.max(3, Math.round(Rp / 6.5)), rowsN = Math.floor((y1 - y0 + 16) / pitch) + 1;
        const sides = { "-1": [], "1": [] };
        let taken = 0;
        for (const n of rest) {
          if (taken >= budget) break;
          const dl = X(n.x) - n.r * kb - edge(Y(n.y), -1), dr = edge(Y(n.y), 1) - X(n.x) - n.r * kb;
          const order = dl <= dr ? [[-1, dl], [1, dr]] : [[1, dr], [-1, dl]];
          for (const [sd, depth] of order) {
            if (depth > deep || sides[sd].length >= rowsN) continue;
            sides[sd].push(n); taken++;
            break;
          }
        }
        const f = "500 12px " + SANS, h = 14;
        for (const sd of [-1, 1]) {
          const list = sides[sd].sort((a, b) => a.y - b.y || a.x - b.x), ys = spread(list.map(n => Y(n.y)), pitch);
          list.forEach((n, i) => {
            const y = ys[i], e = edge(y, sd), full = U.trim(shortOf(n), 40);
            const ground = (bx, by, w) => {
              let own = 0, sea = 0;
              for (const [fx, fy] of [[0, 0], [1, 0], [0, 1], [1, 1], [0.5, 0], [0.5, 1], [0.25, 0.5], [0.75, 0.5]]) { const wx = (bx - 4 + (w + 8) * fx) / kb, wy = (by - 3 + (h + 6) * fy) / kb; if (inRings(rings, wx, wy)) own++; else if (!inRings(Vt.coast, wx, wy)) sea++; }
              return own === 8 ? 1 : sea === 8 && !landBox(bx, by, w, h, n.V, 3) ? 2 : 0;
            };
            for (const maxW of [1e9, 150, 104]) {
              const text = maxW > 1e8 ? full : cut(ctx, f, full, maxW), w = tw(ctx, f, text);
              if (maxW < 1e8 && (w >= tw(ctx, f, full) || text.replace(/…/g, "").length < Math.min(full.length, 11))) continue;
              for (const off of [9, 15, 23, 33, 45, 60, 78]) {
                const bx = sd < 0 ? e - off - w : e + off, by = y - h / 2;
                const hitB = B.hit(bx - 4, by - 0.5, bx + w + 4, by + h + 0.5), gr = hitB ? 0 : ground(bx, by, w);
                if (!gr || onOthers(bx, by, w, h, null) > 0.02) continue;
                // the hairline, from the inner end of the words to the middle of the disc
                const ax = sd < 0 ? bx + w + 3 : bx - 3, tx = X(n.x), ty = Y(n.y), len = Math.hypot(tx - ax, ty - y);
                if (len > deep + 2 * med + off + 30) continue;
                let clear = true;
                const pts = [];
                for (let q = 1; q * 7 < len; q++) { const u = q * 7 / len, px = ax + (tx - ax) * u, py = y + (ty - y) * u; pts.push([px, py]); if (B.hit(px - 1.5, py - 1.5, px + 1.5, py + 1.5)) { clear = false; break; } }
                if (!clear) continue;
                tryAdd({ id: n.id, prio: 8, kind: "note", N: n, T: n.T, V: n.V, R: n.R, wx: e / kb, wy: y / kb, ox: bx - e, oy: -h / 2, w, h, f, text, call: sd, sea: gr === 2 }, 0, true);
                for (const [px, py] of pts) B.add(px - 1.5, py - 1.5, px + 1.5, py + 1.5);
                titled.set(n.T.id, (titled.get(n.T.id) || 0) + 1);
                return;
              }
            }
          });
        }
      }
    }
    // A folder is still never a field of nameless discs: where neither clear ground nor a
    // callout was to be had, its first notes carry their titles on a tag across the discs.
    for (const tight of [0, 1]) for (const c of pending) {
      const n = c.n, text = U.trim(shortOf(n), 34);
      const Rd = n.T.hued && n.D ? T.dist.get(n.D.id) : null, Rt = n.T.hued && n.D ? (Rd && Rd.rings ? Rd : null) : T.terr.get(n.T.id), Vt = T.vaults.get(n.V.id);
      const rings = Rt ? Rt.rings : Vt.coast, count = () => titled.set(n.T.id, (titled.get(n.T.id) || 0) + 1);
      const placed = L.byId.has(n.id);
      // A chief note among small discs: its title on a tag of its folder's own colour, set on
      // its disc (or just off it), across the discs round it but on no other name.
      if (!placed && !split && (titled.get(n.T.id) || 0) < Math.min(c.quota, 3)) {
        const f4 = "600 11.5px " + SANS;
        // (two rows, then one short row; on the disc, then the nearest clear place round it)
        tags: for (const shape of [0, 1]) {
          let rows = shape ? [cut(ctx, f4, shortOf(n), 100)] : rowsOf(U.trim(shortOf(n), 30), f4, 92);
          rows = rows.map(r => tw(ctx, f4, r) > 118 ? cut(ctx, f4, r, 118) : r);
          const ws = rows.map(r => tw(ctx, f4, r)), w4 = Math.max(...ws) + 10, h4 = rows.length * 13.5 + 5, offs = [];
          for (let j = -5; j <= 5; j++) for (let i = -4; i <= 4; i++) offs.push([i * w4 * 0.25, j * (h4 + 3) * (rows.length > 1 ? 0.6 : 1)]);
          offs.sort((a, b) => Math.hypot(a[0], a[1] * 1.6) - Math.hypot(b[0], b[1] * 1.6));
          for (const [dx, dy] of offs) {
            if (Math.hypot(dx, dy) > Math.max(3.2 * c.Rn, 84)) continue;
            const x0 = X(n.x) + dx - w4 / 2, y0 = Y(n.y) + dy - h4 / 2;
            if (tight ? B.hit(x0 - 2, y0 - 2, x0 + w4 + 2, y0 + h4 + 2) : B.hit(x0 - 5, y0 - 9, x0 + w4 + 5, y0 + h4 + 9)) continue;
            if (![[0.5, 0.5], [0.03, 0.15], [0.97, 0.15], [0.03, 0.85], [0.97, 0.85]].every(([fx, fy]) => inRings(rings, (x0 + w4 * fx) / kb, (y0 + h4 * fy) / kb))) continue;
            tryAdd({ id: n.id, prio: 6, kind: "note", N: n, T: n.T, V: n.V, R: n.R, wx: n.x, wy: n.y, ox: dx - w4 / 2, oy: dy - h4 / 2, w: w4, h: h4, f: f4, text, rows, ws, back: true, over: true, off: Math.hypot(dx, dy) > c.Rn + 2 }, 0, true);
            count();
            break tags;
          }
        }
      }
    }

    // 9. reefs and their anchored files. A reef always has its name: it is placed like an island's.
    for (const r of M.repos) {
      if (region && !near({ x0: r.x - r.r, y0: r.y - r.r, x1: r.x + r.r, y1: r.y + r.r })) continue;
      if (crowded && r.r * kb < 22) continue;
      const nf = "600 12px " + SANS, cf = "500 11.5px " + SANS;
      const name = r.id.split("/").slice(-2).join("/"), sub = split ? "" : "code · " + U.plural(r.files, "file");
      const nw = tw(ctx, nf, name), sw = sub ? tw(ctx, cf, sub) : 0;
      const base = { id: "r|" + r.id, prio: 9, kind: "reef", R: r, nf, cf, nw, sw, name, sub };
      const box = { bbox: { x0: r.x - r.r, y0: r.y - r.r, x1: r.x + r.r, y1: r.y + r.r }, coast: null };
      const tryReef = (w, h, extra) => {
        for (const c of [{ wx: r.x, wy: r.y + r.r, ox: -w / 2, oy: 6 }, { wx: r.x, wy: r.y - r.r, ox: -w / 2, oy: -h - 6 }, { wx: r.x + r.r, wy: r.y, ox: 8, oy: -h / 2 }, { wx: r.x - r.r, wy: r.y, ox: -w - 8, oy: -h / 2 },
                         { wx: r.x + r.r, wy: r.y + r.r, ox: -w * 0.3, oy: 4 }, { wx: r.x - r.r, wy: r.y + r.r, ox: -w * 0.7, oy: 4 }, { wx: r.x + r.r, wy: r.y - r.r, ox: -w * 0.3, oy: -h - 4 }, { wx: r.x - r.r, wy: r.y - r.r, ox: -w * 0.7, oy: -h - 4 }]) {
          const x0 = X(c.wx) + c.ox, y0 = Y(c.wy) + c.oy;
          if (landBox(x0, y0, w, h, null, 3) || !inBound(x0, y0, w, h)) continue;
          if (tryAdd(Object.assign({}, base, c, { w, h }, extra), 3)) return true;
        }
        return false;
      };
      if (!(sub && tryReef(Math.max(nw, sw), 32, null)) && !tryReef(nw, 16, { sub: "" }) && M.repos.length <= 24)
        tryAdd(Object.assign({}, base, { wx: r.x, wy: r.y + r.r, ox: -nw / 2, oy: 5, w: nw, h: 16, sub: "" }), 0, true);
      if (r.r * 2 * kb >= 60) for (const c of r.files_) {
        if (c.ambient) continue;
        const f = "11px " + MONO, text = c.path.split("/").pop(), w2 = tw(ctx, f, text);
        for (const o of [{ ox: 9, oy: -7 }, { ox: -9 - w2, oy: -7 }, { ox: -w2 / 2, oy: 8 }, { ox: -w2 / 2, oy: -22 }])
          if (tryAdd({ id: c.id, prio: 9, kind: "file", C: c, wx: c.x, wy: c.y, w: w2, h: 14, f, text, ox: o.ox, oy: o.oy }, 3)) break;
      }
    }
    if (this.layouts.size > 48) this.layouts.clear();
    this.layouts.set(lkey, L);
    this.layoutMs = Math.max(this.layoutMs || 0, performance.now() - tLay);
    return L;
  }

  // ---- the note plate: callouts in two columns ---------------------------------------------------
  layoutPlate(n, P) {
    const ctx = this.ctx, st = this.app.state, k = this.app.cam.k, f = this.free(), M = this.M;
    const x0 = this.sx(n.x), y0 = this.sy(n.y), R = n.r * k;
    const top = Math.max(f.t + 8, y0 - Math.max(R + 120, 0.5 * f.h - 8)), bot = Math.min(f.b - 26, y0 + Math.max(R + 120, 0.5 * f.h - 26));
    // A page is a few callouts a side, each of up to three rows (four in a narrow column): a
    // note of a hundred lines is read a page at a time, not as a hundred leaders at once.
    const room0 = Math.max(60, Math.min((x0 - R - 34) - f.l - 14, f.r - 14 - (x0 + R + 34)));
    // (a note of a few lines is set larger: there is the room, and its words are the picture)
    const big = n.L.length <= 10 && room0 >= 200, fs = big ? 14.5 : 13, lh = big ? 19 : 16;
    const rowsMax = room0 < 150 ? 4 : 3, pitch = rowsMax * lh + 14;
    const per = U.clamp(Math.floor((bot - top) / pitch), 2, 8), cap = 2 * per;
    const all = n.L, sel = st.sel && st.sel.type === "line" ? st.sel.obj : null;
    const pages = Math.max(1, Math.ceil(all.length / cap));
    if (sel && sel.N === n && st.plateFor !== sel.id) { st.platePage = Math.floor(all.indexOf(sel) / cap); st.plateFor = sel.id; }
    st.platePage = U.clamp(st.platePage || 0, 0, pages - 1);
    const from = st.platePage * cap, page = all.slice(from, from + cap), onPage = new Set(page);
    // Each mark's leader leaves the disc along its own bearing from the middle, so no two
    // cross inside it; a side that would hold more than its share gives the marks nearest
    // the top and bottom to the other side.
    const rg = R + 0.25 * M.minGap * k + 6;
    const pts = page.map((l, i) => {
      const x = this.sx(l.x), y = this.sy(l.y), d = Math.hypot(x - x0, y - y0);
      const a = d < 1.5 ? -Math.PI / 2 + 0.3 + i * 0.01 : Math.atan2(y - y0, x - x0);
      return { l, x, y, a, side: Math.cos(a) >= 0 ? 1 : 0 };
    });
    for (const s of [0, 1]) {
      const mine = pts.filter(p => p.side === s);
      if (mine.length <= per) continue;
      mine.sort((p, q) => Math.abs(Math.cos(p.a)) - Math.abs(Math.cos(q.a)) || (p.l.id < q.l.id ? -1 : 1));
      for (const p of mine.slice(0, mine.length - per)) { p.side = 1 - s; p.over = true; }
    }
    for (const p of pts) {
      // (a mark sent over leaves by the pole on its new side)
      const up = Math.sin(p.a) < 0, a = !p.over ? p.a : p.side ? (up ? -Math.PI / 2 + 0.14 : Math.PI / 2 - 0.14) : (up ? -Math.PI / 2 - 0.14 : Math.PI / 2 + 0.14);
      p.ea = a; p.ex = x0 + rg * Math.cos(a); p.ey = y0 + rg * Math.sin(a);
    }
    const items = [], cols = [];
    const cf = "600 " + (big ? 11 : 10.5) + "px " + SANS, bf = fs + "px " + SANS, bfs = "600 " + fs + "px " + SANS;
    for (let side = 0; side < 2; side++) {
      const list = pts.filter(p => p.side === side).sort((a, b) => a.ey - b.ey || a.ex - b.ex);
      if (!list.length) continue;
      const room = Math.max(60, side ? f.r - 14 - (x0 + R + 34) : (x0 - R - 34) - f.l - 14);
      const lx = side ? x0 + R + 34 : x0 - R - 34;
      // wrap first, so each callout knows its height; then push them apart
      for (const p of list) {
        const l = p.l, cat = kindWord(l.cat).toUpperCase(), cw = cat ? tw(ctx, cf, cat, 0.8) + 7 : 0;
        const font = sel === l ? bfs : bf;
        p.rows = wrap(ctx, font, plainText(l.body), [room - cw, room], rowsMax);
        p.cat = cat; p.cw = cw; p.font = font;
        p.h = Math.max(20, p.rows.length * lh + 2);
        p.w = Math.max(cw + tw(ctx, font, p.rows[0]), ...p.rows.slice(1).map(r => tw(ctx, font, r)));
      }
      const sum = list.reduce((a, p) => a + p.h, 0);
      const colW = Math.max(...list.map(p => p.w));
      const gap = U.clamp((bot - top - sum) / Math.max(1, list.length - 1), 0, 14);
      const ys = list.map(p => p.ey - 9);
      for (let i = 0; i < ys.length; i++) ys[i] = Math.max(i ? ys[i - 1] + list[i - 1].h + gap : top, ys[i]);
      for (let i = ys.length - 1; i >= 0; i--) ys[i] = Math.min(i < ys.length - 1 ? ys[i + 1] - list[i].h - gap : bot - list[i].h, ys[i]);
      for (let i = 0; i < ys.length; i++) ys[i] = Math.max(i ? ys[i - 1] + list[i - 1].h + gap : top, ys[i]);
      const tx0 = side ? lx : lx - colW;
      list.forEach((p, i) => {
        const y = ys[i], w0 = p.cw + tw(ctx, p.font, p.rows[0]);
        items.push({ l: p.l, side, gx: p.x, gy: p.y, x: tx0, y, w: p.w, h: p.h, rows: p.rows, cat: p.cat, cw: p.cw, font: p.font, lh, cf,
                     lx: side ? lx : tx0 + w0, ex: p.ex, ey: p.ey, ea: p.ea, kx: side ? x0 + R + 20 : x0 - R - 20 });
      });
      cols.push({ x: tx0 - 10, y: ys[0] - 8, w: colW + 20, h: ys[ys.length - 1] + list[list.length - 1].h - ys[0] + 16 });
    }
    return { n, x0, y0, R, rg, items, cols, onPage, pages, page: st.platePage, from, count: page.length, total: all.length, top, bot };
  }

  // ---- draw --------------------------------------------------------------------------------------
  draw(now) {
    const t0 = performance.now();
    const ctx = this.ctx, M = this.M, T = this.T, app = this.app, st = app.state, cam = app.cam, k = cam.k, dpr = this.dpr, W = this.W, H = this.H;
    if (!M) return;
    const P = this.P = palette(st.theme, st.night), css = U.css;
    const vx0 = this.wx(0), vy0 = this.wy(0), vx1 = this.wx(W), vy1 = this.wy(H);
    const vis = b => b && b.x1 >= vx0 && b.x0 <= vx1 && b.y1 >= vy0 && b.y0 <= vy1;
    const world = () => ctx.setTransform(k * dpr, 0, 0, k * dpr, (W / 2 - cam.x * k) * dpr, (H / 2 - cam.y * k) * dpr);
    const screen = () => ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const px = 1 / k, rho = M.lineR * k, night = st.night;
    const mark = this.marks ? name => { ctx.getImageData(0, 0, 1, 1); const t = performance.now(); this.marks[name] = (this.marks[name] || 0) + t - this.markT; this.markT = t; } : () => {};
    this.markT = t0;
    const sel = st.sel, selLine = sel && sel.type === "line" ? sel.obj : null;
    // (a beat of the tour keeps its own camera: there a selected line is marked where it lies)
    const plateNote = st.plateOff ? null : sel && sel.type === "note" ? sel.obj : selLine ? selLine.N : null;
    const focusT = st.focus && st.focus.type === "terr" ? st.focus.obj : null;
    const focusD = st.focus && st.focus.type === "dist" && T.dist.get(st.focus.obj.id) ? st.focus.obj : null;
    const focusV = st.focus && st.focus.type === "vault" ? st.focus.obj : focusD ? focusD.V : null;
    this.animating = false;
    // what is lit this frame: this page's search in gold, a session's call in the signal colour
    const clockT = app.clock ? app.clock.now() : 0, FL = app.flows || null, F = FL ? FL.frame(this, clockT) : null;
    const res = st.search || null, anyLit = !!(res || (F && F.any));
    const GOLD = { a: 1, col: "gold" };
    const litOf = l => (F && F.lit.get(l.id)) || (res && res.lit.has(l.id) ? GOLD : null);
    const litTerr = new Set();
    if (F && F.any) {
      for (const id of F.lit.keys()) { const l = M.lines.get(id); if (l && l.N && l.N.T) litTerr.add(l.N.T); }
      for (const id of F.notes.keys()) { const n = M.notes.get(id); if (n && n.T) litTerr.add(n.T); }
    }
    if (res) for (const t of res.byTerr.keys()) litTerr.add(t);
    const litDist = new Set();
    if (F && F.any) {
      for (const id of F.lit.keys()) { const l = M.lines.get(id); if (l && l.N && l.N.D) litDist.add(l.N.D); }
      for (const id of F.notes.keys()) { const n = M.notes.get(id); if (n && n.D) litDist.add(n.D); }
    }
    if (res) for (const n of res.byNote.keys()) if (n && n.D) litDist.add(n.D);
    this.litTerr = anyLit ? litTerr : null; this.res = res;
    if (FL && !app.clock.fixed && FL.active(clockT)) this.animating = true;
    this.litCount = F ? F.lit.size + F.notes.size + F.src.size : 0;

    // sea and its one shelf
    screen(); ctx.fillStyle = css(P.bg); ctx.fillRect(0, 0, W, H);
    mark("sea");
    // (far out on a map of hundreds of islands, outlines are drawn with a third of their corners)
    // Outlines are drawn with corners about 3 px apart at the least (9 px on a map of hundreds
    // of islands): closer ones cost far more than they show. Each region keeps its outline at
    // the few steps it has been asked for. And no wide strokes on land: a rasteriser draws a
    // hairline many times faster, so a border is a hairline along the outline moved just
    // inside itself, and the soft edge of a coast is a pair of them either side of it.
    const dense = M.vaults.length > 60;
    const step = U.clamp(Math.floor((dense ? 9 : 3) / (T.G.S * k)), 1, 8);
    // (kept per region for each quarter-octave of the zoom it has been drawn at; while the
    // camera moves, a frame makes at most a few milliseconds' worth of new ones and draws the
    // rest with the last it had, a fraction of a pixel out for a frame or two)
    const zq = Math.round(Math.log2(k) * 4), zk = Math.pow(2, zq / 4), okey = zq + "|" + step;
    const off = (R, rings, d) => {
      const m = R.offs || (R.offs = new Map()), key = okey + "|" + d;
      let p = m.get(key);
      if (p) return p;
      if (spent > 2.5 && !app.still) { this.animating = true; return (R.offLast && R.offLast.get(d)) || null; }
      const t0 = performance.now();
      if (m.size > 40) m.clear();
      m.set(key, p = insetPath(rings, d / zk, step));
      (R.offLast || (R.offLast = new Map())).set(d, p);
      spent += performance.now() - t0;
      return p;
    };
    let spent = 0;
    const lo = (R, rings) => {
      if (step <= 1) return R.path;
      const m = R.lods || (R.lods = new Map());
      let p = m.get(step);
      if (p) return p;
      if (spent > 2.5 && !app.still) { this.animating = true; return R.path; }
      const t0 = performance.now();
      m.set(step, p = loPath(rings, step));
      spent += performance.now() - t0;
      return p;
    };
    world(); ctx.fillStyle = css(P.shelf);
    if (T.shelfParts.length <= 24 && step <= 1) ctx.fill(T.shelf);
    else {
      const sp = new Path2D();
      for (const s of T.shelfParts) if (vis(s.bbox)) sp.addPath(lo(s, s.rings));
      ctx.fill(sp, "nonzero");
    }
    mark("shelf");

    // land. Everything of one ink goes into one path, so a map of hundreds of islands is a
    // dozen fills and strokes, not thousands.
    ctx.lineJoin = "bevel";            // (an outline of a hundred short runs: a bevel is a round join at a third of the cost)
    const shown = M.vaults.filter(v => vis(T.vaults.get(v.id).bbox));
    // (a sealed island under 18 px in radius is a flat tone with a plain coast: a hatch
    // and a dashed line that small are noise, and they are the dearest things on a crowded map)
    const sealedP = new Path2D(), landP = new Path2D(), tinyP = new Path2D();
    let nSealed = 0, nLand = 0, nTiny = 0;
    const softP = new Path2D();
    let nSoft = 0;
    for (const v of shown) {
      const V = T.vaults.get(v.id), p = lo(V, V.coast);
      if (v.r * k >= 36) { const a = off(V, V.coast, 1.2), b = off(V, V.coast, -1.2); if (a) softP.addPath(a); if (b) softP.addPath(b); nSoft++; }
      if (!v.sealed) { landP.addPath(p); nLand++; }
      else if (v.r * k < (dense ? 26 : 18)) { tinyP.addPath(p); nTiny++; }
      else { sealedP.addPath(p); nSealed++; }
    }
    if (nTiny) {
      ctx.fillStyle = css(U.mix(P.sealed, P["sealed-fill"], 0.2)); ctx.fill(tinyP);
      ctx.strokeStyle = css(P.sealed, 0.8); ctx.lineWidth = 1 * px; ctx.stroke(tinyP);
    }
    // (the soft edge of a coast is drawn where an island is large enough to show it)
    ctx.strokeStyle = css(P.coast, 0.2); ctx.lineWidth = 1 * px;
    if (nSoft) ctx.stroke(softP);
    mark("soft");
    if (nSealed) {
      // a sealed island: its fill, a 45 degree hatch every 6 px (a pattern, held at screen scale), a dashed coast
      // (the hatch is drawn as hairlines through one clip: a pattern fill costs a software
      // rasteriser several times as much on every frame)
      ctx.fillStyle = css(P["sealed-fill"]); ctx.fill(sealedP);
      ctx.save(); ctx.clip(sealedP); screen();
      ctx.beginPath();
      for (const v of shown) {
        if (!v.sealed || v.r * k < (dense ? 26 : 18)) continue;
        const b = T.vaults.get(v.id).bbox, x0 = Math.max(-2, this.sx(b.x0)), y0 = Math.max(-2, this.sy(b.y0)), x1 = Math.min(W + 2, this.sx(b.x1)), y1 = Math.min(H + 2, this.sy(b.y1));
        if (x1 <= x0 || y1 <= y0) continue;
        const o = this.sx(v.x) + this.sy(v.y);                      // (the lines keep their place on the island as the map moves)
        for (let c = o + 6 * Math.ceil((x0 + y0 - o) / 6); c < x1 + y1; c += 6) { ctx.moveTo(Math.max(x0, c - y1), Math.min(y1, c - x0)); ctx.lineTo(Math.min(x1, c - y0), Math.max(y0, c - x1)); }
      }
      ctx.strokeStyle = css(P.sealed, 0.35); ctx.lineWidth = 1; ctx.stroke();
      ctx.restore(); world();
      mark("hatch");
      // the middle is cleared a little for the name, where the island is large enough to hold that
      screen();
      for (const v of shown) {
        if (!v.sealed || v.token * k < 46) continue;
        const cxs = this.sx(v.x), cys = this.sy(v.y), rr = Math.min(58, v.token * k * 0.9);
        const gr = ctx.createRadialGradient(cxs, cys, 0, cxs, cys, rr);
        gr.addColorStop(0, css(P["sealed-fill"], 0.96)); gr.addColorStop(0.6, css(P["sealed-fill"], 0.85)); gr.addColorStop(1, css(P["sealed-fill"], 0));
        ctx.fillStyle = gr; ctx.fillRect(cxs - rr, cys - rr, rr * 2, rr * 2);
      }
      world();
      ctx.strokeStyle = css(P.sealed); ctx.lineWidth = 1 * px; ctx.setLineDash([4 * px, 3 * px]); ctx.stroke(sealedP); ctx.setLineDash([]);
      mark("sealed");
    }
    if (nLand) {
      ctx.fillStyle = css(P.land); ctx.fill(landP);
      const fills = new Map(), dashes = new Map();
      const into = (m, key, path) => { let p = m.get(key); if (!p) m.set(key, p = new Path2D()); p.addPath(path); };
      const borders = [];
      for (const v of shown) {
        if (v.sealed) continue;
        for (const t of v.terrs) {
          const R = T.terr.get(t.id);
          if (!vis(R.bbox)) continue;
          into(fills, css(fillOf(P, t)), lo(R, R.rings));
          // (the folders of a small vault are its coloured regions, as the top folders are on a large one)
          if (t.hued) for (const d of t.dists) { const Rd = T.dist.get(d.id); if (Rd && Rd.bbox) { into(fills, css(fillOf(P, d)), lo(Rd, Rd.rings)); if (v.r * k >= 30) borders.push([d, Rd]); } }
          if (v.r * k < 30) continue;       // (an island this small shows its folders by their fills alone)
          if (R.dpath && !t.hued) into(dashes, css(inkOf(P, t), 0.4), R.dpath);
          if (!t.single) borders.push([t, R]);
        }
      }
      for (const [col, p] of fills) { ctx.fillStyle = col; ctx.fill(p); }
      mark("fills");
      ctx.lineWidth = 1 * px; ctx.setLineDash([3 * px, 4 * px]);
      for (const [col, p] of dashes) { ctx.strokeStyle = col; ctx.stroke(p); }
      ctx.setLineDash([]);
      mark("dashes");
      // The border, on the inside of each territory in its own ink. Regions of one ink never
      // share a border (a vault's folders each have their own), so all of one ink are clipped
      // and stroked together: a dozen clips a frame however many islands are in view.
      // It is a hairline along the outline moved just inside itself (kept per region for a
      // quarter-octave of the zoom), so it needs no clip; the folder in focus has two.
      const groups = new Map();
      for (const [t, R] of borders) {
        const col = css(inkOf(P, t), Math.min(1, P["a-border"] * 1.15));
        for (const d of t === focusT ? [0.6, 1.5, 2.4] : [0.6]) { const p = off(R, R.rings, d); if (p) into(groups, col, p); }
      }
      ctx.lineWidth = 1 * px;
      for (const [col, p] of groups) { ctx.strokeStyle = col; ctx.stroke(p); }
      mark("borders");
      ctx.strokeStyle = css(P.coast); ctx.lineWidth = 1 * px; ctx.stroke(landP);
      mark("coast");
    }

    // reefs
    screen();
    for (const r of M.repos) {
      const x = this.sx(r.x), y = this.sy(r.y), rr = r.r * k;
      if (x + rr < 0 || y + rr < 0 || x - rr > W || y - rr > H) continue;
      ctx.beginPath(); ctx.arc(x, y, rr, 0, TAU);
      ctx.fillStyle = css(P.shelf); ctx.fill();
      ctx.strokeStyle = css(P.code); ctx.lineWidth = 1.2; ctx.setLineDash([1.5, 3.5]); ctx.stroke(); ctx.setLineDash([]);
      if (rr * 2 >= 60) {
        ctx.fillStyle = css(P.code, 0.4); ctx.beginPath();
        for (const c of r.files_) if (c.ambient) { const cx = this.sx(c.x), cy = this.sy(c.y); ctx.moveTo(cx + 1.5, cy); ctx.arc(cx, cy, 1.5, 0, TAU); }
        ctx.fill();
      }
      if (rr >= 9) for (const c of r.files_) {        // (a reef a few pixels across is its ring alone)
        if (c.ambient) continue;
        const cx = this.sx(c.x), cy = this.sy(c.y), q = 5;
        ctx.fillStyle = css(P.anchor); ctx.fillRect(cx - 2.5, cy - 2.5, 5, 5);
        ctx.strokeStyle = css(P.anchor); ctx.lineWidth = 1.2; ctx.beginPath();
        for (const [ax, ay] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) { ctx.moveTo(cx + ax * q, cy + ay * (q - 2.5)); ctx.lineTo(cx + ax * q, cy + ay * q); ctx.lineTo(cx + ax * (q - 2.5), cy + ay * q); }
        ctx.stroke();
      }
    }

    // which static labels show this frame (needed before glyphs: names dim what is under them)
    const nb = this.bucket(), L = this.layout(nb);
    if (this.lastBucket !== null && this.lastBucket !== L.key && !app.reduced && !app.still && !app.frozenCut) {
      const old = this.layouts.get(this.lastBucket);
      if (old) this.fade = { old, t0: now };
    }
    this.lastBucket = L.key;
    this.frameKey = cam.x.toFixed(2) + "," + cam.y.toFixed(2) + "," + k.toFixed(5) + "," + L.key + "," + W + "," + H + "," + (st.search ? 1 : 0);
    this.usedBehind = false;
    const plate = this.plate = plateNote && plateNote.type === "note" && !plateNote.V.sealed ? this.layoutPlate(plateNote, P) : null;

    mark("reefs");
    // footprints
    world();
    const visT = M.terrs.filter(t => vis(T.terr.get(t.id).bbox));
    const kmin = Math.min(k, 1e9);
    {
      const fills = new Map(), inks = new Map(), hollow = [];
      const into = (m, key, path) => { let p = m.get(key); if (!p) m.set(key, p = new Path2D()); p.addPath(path); };
      for (const t of visT) for (const F of this.foot.get(t.id)) {
        const ink = inkOf(P, F.R), tR = F.R;
        if (rho >= 1) {
          into(fills, css(footOf(P, tR)), F.p);
          if (F.first.r * kmin >= 3) into(inks, css(ink, 0.34), F.p);
        } else {
          const wash = washOf(P, tR), a0 = P["a-foot"];
          for (const n of t.written) {
            if (!n.n || n.R !== tR) continue;
            const a = Math.min(a0 * (1 + 0.4 * Math.log2(1 + n.n)), a0 * 2.4, 0.9);
            let p = fills.get(css(U.mix(wash, P.foot, Math.round(a * 20) / 20)));
            if (!p) fills.set(css(U.mix(wash, P.foot, Math.round(a * 20) / 20)), p = new Path2D());
            const r = Math.max(n.r, 1.5 * px);
            p.moveTo(n.x + r, n.y); p.arc(n.x, n.y, r, 0, TAU);
          }
          into(inks, css(ink, 0.22), F.p);
        }
        // (a note with no lines yet: a clear hollow disc, never smaller than can be seen)
        if (F.hasRing) { const hp = new Path2D(), r0 = 4.5 * px; for (const n of F.empty) { const r = Math.max(n.r, r0); hp.moveTo(n.x + r, n.y); hp.arc(n.x, n.y, r, 0, TAU); } hollow.push([css(U.mix(P.panel, washOf(P, tR), 0.7)), css(ink, 0.8), hp]); }
      }
      for (const [col, p] of fills) { ctx.fillStyle = col; ctx.fill(p); }
      ctx.lineWidth = (rho >= 1 ? 0.75 : 0.6) * px;
      for (const [col, p] of inks) { ctx.strokeStyle = col; ctx.stroke(p); }
      ctx.lineWidth = 1.1 * px;
      for (const [fill, col, p] of hollow) { ctx.fillStyle = fill; ctx.fill(p); ctx.strokeStyle = col; ctx.stroke(p); }
    }

    mark("foot");
    // a note that holds answers glows, so answers read at any zoom
    if (res && res.byNote.size) {
      screen();
      ctx.globalCompositeOperation = "lighter";
      const gold = css(P.gold);
      for (const [n, c] of res.byNote) {
        if (!n || n.x === undefined) continue;
        const x = this.sx(n.x), y = this.sy(n.y), Rn = n.r * k, r0 = Math.min(40, 8 + 6 * Math.sqrt(c)), r = Math.max(r0, Rn * 1.3 + 6);
        if (x < -r || y < -r || x > W + r || y > H + r) continue;
        glowAt(ctx, gold, x, y, r, night * (plate && n === plate.n ? 0.12 : r > r0 ? 0.3 : 0.55));
      }
      ctx.globalCompositeOperation = "source-over";
      world();
    }

    // lines: dots, or full glyphs
    const mode = st.color, aUnlit = anyLit ? U.lerp(1, P["a-unlit"], Math.max(night, res ? 0.5 : 0)) : 1;
    const visNotes = [];
    {
      const c = M.cell, m = M.maxFoot;
      for (let i = Math.floor((vx0 - m) / c); i <= Math.floor((vx1 + m) / c); i++) for (let j = Math.floor((vy0 - m) / c); j <= Math.floor((vy1 + m) / c); j++) {
        const b = M.grid.get(i + "," + j);
        if (b) for (const n of b) visNotes.push(n);
      }
    }
    this.visNotes = visNotes;
    const under = (l) => {             // is this line under its territory's name?
      const own = L.byId.get(l.N.id);
      if (own && own.over && !own.hidden) { const bx = this.sx(own.wx) + own.ox - 4, by = this.sy(own.wy) + own.oy - 3, x = this.sx(l.x), y = this.sy(l.y); if (x > bx && x < bx + own.w + 8 && y > by && y < by + own.h + 6) return true; }
      const lab = L.terrBox.get(l.N.terr) || L.distBox.get(l.N.dist);
      if (!lab || lab.hidden) return false;
      const bx = this.sx(lab.wx) + lab.ox - 3, by = this.sy(lab.wy) + lab.oy - 2, x = this.sx(l.x), y = this.sy(l.y);
      return x > bx && x < bx + lab.w + 6 && y > by && y < by + lab.h + 4;
    };
    const full = rho >= 3.2;
    // Seen from far off a line is a point a pixel or two across: its shape and colour say
    // nothing there. So each disc wears a ring split by share: who wrote its lines, or how
    // sure they are, whichever the colour is telling.
    // (where every line of the memory is of one sort, a ring of that one colour on every disc
    // would say nothing and weigh a lot: the disc then has a hairline of its folder's own ink)
    if (!M.sorts) M.sorts = {};
    if (M.sorts[mode] === undefined) { const s = new Set(); for (const l of M.lines.values()) { s.add(lineKey(M, l, mode)); if (s.size > 1) break; } M.sorts[mode] = s.size; }
    if (rho < 2.3 && !plate && M.sorts[mode] < 2) {
      const by = new Map();
      for (const n of visNotes) {
        if (!n.L || !n.L.length || n.r * k < 5) continue;
        const key = css(inkOf(P, n.R), 0.5 * aUnlit);
        let p = by.get(key);
        if (!p) by.set(key, p = new Path2D());
        p.moveTo(n.x + n.r - 0.5 * px, n.y); p.arc(n.x, n.y, n.r - 0.5 * px, 0, TAU);
      }
      ctx.lineWidth = 1 * px;
      for (const [col, p] of by) { ctx.strokeStyle = col; ctx.stroke(p); }
    } else if (rho < 2.3 && !plate) {
      const arcs = new Map();
      for (const n of visNotes) {
        if (!n.L || !n.L.length || n.r * k < 7) continue;
        const rr = n.r - 0.9 * px;
        // (a ring that runs under its folder's name steps back, as the marks under a name do)
        const lab = L.terrBox.get(n.terr) || L.distBox.get(n.dist);
        let faint = false;
        if (lab && !lab.hidden) {
          const bx = this.sx(lab.wx) + lab.ox - 2, by = this.sy(lab.wy) + lab.oy - 2, x = this.sx(n.x), y = this.sy(n.y), R = n.r * k;
          const dx = Math.max(bx - x, 0, x - bx - lab.w - 4), dy = Math.max(by - y, 0, y - by - lab.h - 4);
          faint = dx * dx + dy * dy < R * R && !(x - R * 0.7 > bx && x + R * 0.7 < bx + lab.w + 4 && y - R * 0.7 > by && y + R * 0.7 < by + lab.h + 4 && false);
        }
        let a0 = -Math.PI / 2;
        for (const [key0, f] of shareOf(M, n, mode)) {
          const a1 = a0 + f * TAU, key = key0 + (faint ? "|f" : "");
          let p = arcs.get(key);
          if (!p) arcs.set(key, p = new Path2D());
          p.moveTo(n.x + rr * Math.cos(a0), n.y + rr * Math.sin(a0)); p.arc(n.x, n.y, rr, a0, a1);
          a0 = a1;
        }
      }
      ctx.lineWidth = 1.5 * px; ctx.lineCap = "butt";
      for (const [key, p] of arcs) { const [tok, f] = key.split("|"); ctx.strokeStyle = css(P[tok] || P.ai, (f ? 0.28 : 0.85) * aUnlit); ctx.stroke(p); }
    }
    if (rho >= 1 && !full) {
      const groups = new Map(), r = Math.max(Math.min(2, 0.9 * rho), 0.55 * rho) * px;      // (a mark is never under some 4 px across where the lines have that much room)
      for (const n of visNotes) for (const l of n.L) {
        if (F && F.growing.has(l.id)) continue;
        const lt = litOf(l), base = lineColor(P, M, l, mode);
        const col = lt ? U.mix(P[lt.col], base, lt.a) : base;
        const a = (lt ? U.lerp(aUnlit, 1, lt.a) : aUnlit) * (under(l) && !lt ? 0.35 : 1);
        const key = css(col, Math.min(1, a));
        let g = groups.get(key);
        if (!g) groups.set(key, g = []);
        g.push(l);
      }
      for (const [col, ls] of groups) {
        ctx.fillStyle = col; ctx.beginPath();
        for (const l of ls) {
          if (l.kind === "human") { ctx.moveTo(l.x + r, l.y); ctx.arc(l.x, l.y, r, 0, TAU); }
          else { const q = r * 1.2; ctx.moveTo(l.x, l.y - q); ctx.lineTo(l.x + q, l.y); ctx.lineTo(l.x, l.y + q); ctx.lineTo(l.x - q, l.y); ctx.closePath(); }
        }
        ctx.fill();
      }
    }
    screen();
    const gr = this.glyphR();
    if (full) {
      const phase = app.reduced || app.still ? 0 : -((now / 6000) % 1) * gr * 2.8 * 4;
      for (const n of visNotes) {
        const bg = css(footOf(P, n.R));
        for (const l of n.L) {
          const x = this.sx(l.x), y = this.sy(l.y);
          if (x < -20 || y < -20 || x > W + 20 || y > H + 20) continue;
          if (F && F.growing.has(l.id)) continue;
          const lt = litOf(l), base = lineColor(P, M, l, mode);
          if (plate && n !== plate.n && !lt) continue;        // an open note has the frame to itself
          let a = lt ? U.lerp(aUnlit, 1, lt.a) : plate && n === plate.n ? 1 : aUnlit;
          if (under(l) && !lt) a *= 0.35;
          if (plate && n === plate.n && !plate.onPage.has(l)) a *= 0.45;
          ctx.globalAlpha = a;
          drawGlyph(ctx, x, y, gr, l, css(lt ? U.mix(P[lt.col], base, lt.a) : base), bg, phase);
          if (l.prov === "hunch" && rho >= 6 && !app.reduced && !app.still) this.animating = true;
        }
      }
      ctx.globalAlpha = 1;
    }

    mark("glyphs");
    // anchor ties at rest
    const tie = (l, e, revealed) => {
      const c = M.codeBy.get(e.to);
      if (!c) return;
      const ax = this.sx(l.x), ay = this.sy(l.y), bx = this.sx(c.x), by = this.sy(c.y);
      if (!revealed) {
        // at rest an anchored line only points the way: a short dotted stub towards its file, whose
        // mark on the reef is the other end. The whole tie is drawn for a line under the hand,
        // a selected line and a call that reveals it.
        const d = Math.hypot(bx - ax, by - ay) || 1, ux = (bx - ax) / d, uy = (by - ay) / d, r0 = gr * 1.6 + 2, r1 = Math.min(d, r0 + 22);
        ctx.beginPath(); ctx.moveTo(ax + ux * r0, ay + uy * r0); ctx.lineTo(ax + ux * r1, ay + uy * r1);
        ctx.strokeStyle = css(P.anchor, P["a-anchor"]); ctx.lineWidth = 1.2; ctx.setLineDash([1.5, 3.5]); ctx.stroke(); ctx.setLineDash([]);
        return null;
      }
      const changed = revealed && e.drift === "changed";
      const fr = this.free();
      if (bx < fr.l + 10 || bx > fr.r - 10 || by < fr.t + 10 || by > fr.b - 10) {
        const d = Math.hypot(bx - ax, by - ay) || 1, ux = (bx - ax) / d, uy = (by - ay) / d;
        let t = d;
        if (ux > 1e-6) t = Math.min(t, (fr.r - 70 - ax) / ux); else if (ux < -1e-6) t = Math.min(t, (fr.l + 70 - ax) / ux);
        if (uy > 1e-6) t = Math.min(t, (fr.b - 24 - ay) / uy); else if (uy < -1e-6) t = Math.min(t, (fr.t + 24 - ay) / uy);
        t = Math.max(t, 30);
        const ex = ax + ux * t, ey = ay + uy * t, col = changed ? P.changed : P.anchor;
        ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(ex, ey);
        ctx.strokeStyle = css(col); ctx.lineWidth = 1.6; ctx.setLineDash(changed ? [6, 4] : [1.5, 3.5]); ctx.stroke(); ctx.setLineDash([]);
        const rowsC = [["ANCHORED TO", "600 9.5px " + SANS, col, 0.9], [(e.symbol ? e.symbol + " · " : "") + c.path.split("/").pop() + "  →", "600 11px " + MONO, P.text], ["code · " + c.repo.split("/").slice(-2).join("/"), "500 10.5px " + SANS, P.muted]];
        if (changed) rowsC.push(["the code has changed since this was written", "600 10.5px " + SANS, P.changed]);
        const box = this.slot(rowsC, ex, ey, col, { key: "anc|" + l.id + "|" + c.id, gap: 2, what: "stub", soft: true, angle: Math.atan2(uy, ux) });
        if (box) this.hits.push({ x0: box.x, y0: box.y, x1: box.x + box.w, y1: box.y + box.h, thing: { type: "code", obj: c } });
        return { x: ax + ux * t * 0.55, y: ay + uy * t * 0.55, changed, e, chip: !!box, q: [ax, ay, (ax + ex) / 2, (ay + ey) / 2, ex, ey] };
      }
      const m = this.seaBend(ax, ay, bx, by);
      ctx.beginPath(); ctx.moveTo(ax, ay); ctx.quadraticCurveTo(m[0], m[1], bx, by);
      ctx.strokeStyle = css(changed ? P.changed : P.anchor, revealed ? 1 : P["a-anchor"]); ctx.lineWidth = revealed ? 1.6 : 1.2;
      ctx.setLineDash(changed ? [6, 4] : [1.5, 3.5]); ctx.stroke(); ctx.setLineDash([]);
      return { x: 0.25 * ax + 0.5 * m[0] + 0.25 * bx, y: 0.25 * ay + 0.5 * m[1] + 0.25 * by, changed, e, q: [ax, ay, m[0], m[1], bx, by] };
    };
    const hovLine = st.hover && st.hover.type === "line" ? st.hover.obj : null;
    if (full) for (const n of visNotes) for (const l of n.L) if (l.anc && l.anc.length && l !== selLine) for (const e of l.anc) tie(l, e, l === hovLine);

    // focus veils: what is not in focus steps back
    const veil = (hole, a) => {
      world();
      const p = new Path2D(); p.rect(vx0, vy0, vx1 - vx0, vy1 - vy0);
      if (hole) p.addPath(hole);
      ctx.fillStyle = css(P.bg, a); ctx.fill(p, "evenodd");
      screen();
    };
    if (plate) { const hole = new Path2D(); hole.arc(plate.n.x, plate.n.y, plate.n.r + 0.25 * M.minGap, 0, TAU); veil(hole, 0.86); }
    else if (focusT) veil(T.terr.get(focusT.id).path, 0.62);
    else if (focusD) veil(T.dist.get(focusD.id).path, 0.58);
    else if (focusV) veil(T.vaults.get(focusV.id).path, 0.55);
    if (focusD && !plate) {
      world(); const R = T.dist.get(focusD.id);
      ctx.save(); ctx.clip(R.path); ctx.strokeStyle = css(inkOf(P, focusD)); ctx.lineWidth = 4 * px; ctx.stroke(R.path); ctx.restore(); screen();
    }
    if (focusT && !plate) {
      world(); const R = T.terr.get(focusT.id);
      ctx.save(); ctx.clip(R.path); ctx.strokeStyle = css(inkOf(P, focusT)); ctx.lineWidth = 4 * px; ctx.stroke(R.path); ctx.restore(); screen();
    }
    const dimOf = (lab) => {
      // (an open note has the frame to itself: no neighbour's title, no folder's name behind it)
      if (plate) return lab.kind === "note" || lab.kind === "terr" || lab.kind === "dist" || lab.kind === "file" ? 0 : lab.V === plate.n.V ? 0 : 0.42;
      if (focusT) return (lab.T === focusT) ? 1 : (lab.kind === "terr" || lab.kind === "note" || lab.kind === "dist") ? 0.4 : 0.6;
      if (focusD) return lab.R === focusD || lab.D === focusD || (lab.N && lab.N.D === focusD) || (lab.kind === "vault" && lab.V === focusV) ? 1 : 0.45;
      if (focusV) return lab.V === focusV ? 1 : 0.45;
      return 1;
    };

    // dynamic layer: boxes that static labels must keep clear of
    // (answer badges are kept apart: they stand clear of the names of places, and never hide one)
    const dyn = new Boxes(), dynSoft = new Boxes(), names = new Boxes(), nameList = [];
    // (tags, bubbles and callouts also keep off the harbour badges, which are drawn over them)
    const badges = [];
    for (const a of M.avatars) { const h = this.harbourXY(a); if (h && h.x > -30 && h.y > -30 && h.x < W + 30 && h.y < H + 30) badges.push([h.x - 14, h.y - 14, h.x + 14, h.y + 14]); }
    // the page's cards lie over the map: nothing is written under one, or cut by its edge
    const cards = this.cards = app.cardRects ? app.cardRects(this) : [];
    for (const c of cards) badges.push(c);
    this.dynHit = (x0, y0, x1, y1) => dyn.hit(x0, y0, x1, y1) || dynSoft.hit(x0, y0, x1, y1) || badges.some(h => x0 < h[2] && x1 > h[0] && y0 < h[3] && y1 > h[1]);
    this.nameHit = (x0, y0, x1, y1) => names.hit(x0, y0, x1, y1);
    // (the title of a note that holds one of the best answers is kept: no badge is set on it)
    const topNotes = new Set(), titles = new Boxes();
    if (st.search && st.search.hits) for (const h of st.search.hits.slice(0, 9)) if (h.l.N) topNotes.add(h.l.N);
    if (topNotes.size) for (const lab of L.labels) if (lab.kind === "note" && topNotes.has(lab.N)) { const bx = this.sx(lab.wx) + lab.ox, by = this.sy(lab.wy) + lab.oy; titles.add(bx - 3, by - 2, bx + lab.w + 3, by + lab.h + 2); }
    this.titleHit = (x0, y0, x1, y1) => titles.hit(x0, y0, x1, y1);
    for (const lab of L.labels) if (lab.kind === "terr" || lab.kind === "vault" || lab.kind === "sealed") {
      const bx = this.sx(lab.wx) + lab.ox, by = this.sy(lab.wy) + lab.oy;
      if (bx < W && by < H && bx + lab.w > 0 && by + lab.h > 0) { names.add(bx - 26, by - 4, bx + lab.w + 30, by + lab.h + 4); nameList.push([lab, bx, by, bx + lab.w, by + lab.h]); }
    }
    // (a reef and its name are places too: no chip or caption is set on them)
    for (const lab of L.labels) if (lab.kind === "reef" || lab.kind === "file") { const bx = this.sx(lab.wx) + lab.ox, by = this.sy(lab.wy) + lab.oy; if (bx < W && by < H && bx + lab.w > 0 && by + lab.h > 0) names.add(bx - 4, by - 3, bx + lab.w + 4, by + lab.h + 3); }
    for (const r of M.repos) { const x = this.sx(r.x), y = this.sy(r.y), rr = r.r * k + 4; if (x > -rr && y > -rr && x < W + rr && y < H + rr && rr < 90) names.add(x - rr, y - rr, x + rr, y + rr); }
    const drawn = this.drawn = [];
    this.hits = [];
    this.namedDyn = new Set();
    const occupy = this.occupy = (x0, y0, x1, y1, what) => { (what === "badge" ? dynSoft : dyn).add(x0, y0, x1, y1); drawn.push([x0, y0, x1, y1, what || "dyn"]); };
    if (!this.slots) this.slots = new Map();

    // selection: ties of the selected thing
    this.overflow = 0;
    if (plate) this.drawPlate(plate, P, occupy, tie, now);
    else if (sel) this.drawSelection(sel, P, occupy, tie);
    if (FL) FL.draw(this, clockT, P, occupy);
    if (F && app.strip) app.strip.setLit(F.src);
    if (res) this.drawBadges(res, P, occupy, now);

    mark("ties+veil");
    // The column of cards at the left is not part of the map's view: what the map draws there
    // (the edge of an island that a folder's view left behind, half a reef) fades into the sea
    // before it reaches the cards, so nothing shows in pieces between or under them.
    if (app.chrome && !app.split && cards.length && (st.focus || st.sel)) {
      const fr = this.free();
      if (fr.l > 120) {
        const g = ctx.createLinearGradient(fr.l - 64, 0, fr.l - 8, 0), sea = P.bg;
        g.addColorStop(0, css(sea, 0.94)); g.addColorStop(1, css(sea, 0));
        ctx.fillStyle = css(sea, 0.94); ctx.fillRect(0, 0, fr.l - 64, H);
        ctx.fillStyle = g; ctx.fillRect(fr.l - 64, 0, 56, H);
      }
    }
    // harbours
    const harbourBoxes = [];
    for (const a of M.avatars) {
      const h = this.harbourXY(a);
      if (!h || h.x < -30 || h.y < -30 || h.x > W + 30 || h.y > H + 30) continue;
      // (a badge that a card would cut, or that would show in the gap between two cards, is not drawn)
      if (cards.some(c => h.x + 15 > c[0] - 8 && h.x - 15 < c[2] + 8 && h.y + 15 > c[1] - 8 && h.y - 15 < c[3] + 8)) continue;
      const v = M.vaultBy.get(a.slot), mine = M.chain.has(a.id), col = P[a.kind] || P.person;
      if (M.vaults.length > 60 && v && v.r * k < 40 && !mine) continue;      // (no badge for an island under some 40 px across on a crowded map)
      let al = focusV && v !== focusV ? 0.45 : plate ? 0.5 : 1;
      ctx.globalAlpha = al;
      const hv = st.hover && st.hover.obj === a || (sel && sel.obj === a);
      const shape = (r) => {
        ctx.beginPath();
        if (a.kind === "agent") { ctx.moveTo(h.x, h.y - r * 1.2); ctx.lineTo(h.x + r * 1.2, h.y); ctx.lineTo(h.x, h.y + r * 1.2); ctx.lineTo(h.x - r * 1.2, h.y); ctx.closePath(); }
        else ctx.arc(h.x, h.y, r, 0, TAU);
      };
      if (mine) { shape(14); ctx.strokeStyle = css(col); ctx.lineWidth = 1.2; ctx.stroke(); }
      shape(11); ctx.fillStyle = css(P.panel); ctx.fill(); ctx.strokeStyle = css(hv ? P.text : col); ctx.lineWidth = 1.6; ctx.stroke();
      ctx.font = "600 9.5px " + SANS; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = css(P.text);
      ctx.fillText(a.badge || initials(a.id), h.x, h.y + 0.5);
      ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
      if ((hv) && a.owner) {
        const o = M.avatarBy.get(a.owner), oh = o && this.harbourXY(o);
        if (oh) { ctx.beginPath(); ctx.moveTo(h.x, h.y); ctx.lineTo(oh.x, oh.y); ctx.strokeStyle = css(P.muted); ctx.setLineDash([1.5, 3.5]); ctx.lineWidth = 1.2; ctx.stroke(); ctx.setLineDash([]); }
      }
      ctx.globalAlpha = 1;
      harbourBoxes.push([h.x - 15, h.y - 15, h.x + 15, h.y + 15]);
      this.hits.push({ x0: h.x - 13, y0: h.y - 13, x1: h.x + 13, y1: h.y + 13, thing: { type: "identity", obj: a } });
    }
    if (FL) FL.drawOver(this, clockT, P, occupy);

    mark("harbours");
    // static labels
    const fadeT = this.fade ? U.clamp((now - this.fade.t0) / 150, 0, 1) : 1;
    if (this.fade && fadeT >= 1) this.fade = null;
    if (this.fade) this.animating = true;
    const kept = new Boxes();
    let unl = 0;
    const seenT = new Set();
    const show = (lab, alpha) => {
      const bx = this.sx(lab.wx) + lab.ox, by = this.sy(lab.wy) + lab.oy;
      lab.hidden = true;
      lab.why = "frame";
      if (bx < 1 || by < 1 || bx + lab.w > W - 1 || by + lab.h > H - 1) return;       // cut by the frame: not written
      lab.why = "card";
      for (const c of cards) if (bx < c[2] + 3 && bx + lab.w > c[0] - 3 && by < c[3] + 3 && by + lab.h > c[1] - 3) return;
      lab.why = "met";
      if (lab.kind === "terr" && !lab.sea) {
        const bw = (T.terr.get(lab.T.id).bbox.x1 - T.terr.get(lab.T.id).bbox.x0) * k;
        const f = U.clamp((1.5 * W - bw) / (0.6 * W), 0, 1);
        if (f <= 0) return;
        alpha *= f;
      }
      let d = dimOf(lab);
      if (d <= 0 || (lab.kind === "note" && this.namedDyn.has(lab.N.id))) return;
      // while something is lit, the names of places with nothing lit step back
      let hitsHere = null;
      if (anyLit) {
        // (a name that stays is held where it can be read; the titles of unlit notes go out with the light)
        const fadeTo = U.lerp(1, 0.62, night), goneTo = 1 - night;
        if (lab.kind === "terr" && lab.D) {
          if (!litDist.has(lab.D)) d *= fadeTo;
          else if (res) { let lines = 0, notes = 0; for (const [n, c] of res.byNote) if (n && n.D === lab.D) { lines += c; notes++; } if (lines) hitsHere = { lines, notes }; }
        }
        else if (lab.kind === "terr") { if (!litTerr.has(lab.T)) d *= fadeTo; else if (res) hitsHere = res.byTerr.get(lab.T) || null; }
        else if (lab.kind === "vault") {
          const ts = lab.V.terrs.filter(t => litTerr.has(t));
          if (!ts.length) d *= fadeTo;
          else if (res && lab.V.terrs.length === 1 && lab.V.terrs[0].single) hitsHere = res.byTerr.get(lab.V.terrs[0]) || null;
        } else if (lab.kind === "note") { if (!((res && res.byNote.has(lab.N)) || (F && F.notes.has(lab.N.id)) || (lab.N.L.some(l => F && F.lit.has(l.id))))) d *= goneTo; }
        else if (lab.kind === "dist") d *= goneTo;
        else if (lab.kind === "sealed") d *= U.lerp(1, 0.8, night);
        if (d < 0.04) return;
      }
      const place = lab.kind === "terr" || lab.kind === "vault" || lab.kind === "sealed";
      if (dyn.hit(bx - 4, by - 4, bx + lab.w + 4, by + lab.h + 4) || kept.hit(bx - 1, by - 1, bx + lab.w + 1, by + lab.h + 1)) return;
      if (!place && dynSoft.hit(bx - 4, by - 4, bx + lab.w + 4, by + lab.h + 4)) return;
      // a place with answers says how many: its counts line, and a gold pill by its name. Both
      // are placed before the name's own box is taken, and only where nothing else is written.
      // (nor where another place's name would stand: a pill never costs a place its name)
      const clear = (x0, y0, x1, y1) => x0 >= 2 && y0 >= 2 && x1 <= W - 2 && y1 <= H - 2 && !nameList.some(n => n[0] !== lab && x0 < n[3] + 3 && x1 > n[1] - 3 && y0 < n[4] + 3 && y1 > n[2] - 3) && !dyn.hit(x0 - 2, y0 - 2, x1 + 2, y1 + 2) && !dynSoft.hit(x0 - 2, y0 - 2, x1 + 2, y1 + 2) && !kept.hit(x0 - 2, y0 - 2, x1 + 2, y1 + 2) && !harbourBoxes.some(h => x0 < h[2] && x1 > h[0] && y0 < h[3] && y1 > h[1]);
      const extra = [];
      let pill = null;
      lab.match = null;
      if (hitsHere) {
        const ax = lab.kind === "vault" ? (lab.left ? 0 : lab.right ? 1 : 0.5) : 0.5, rowY = lab.kind === "terr" ? by + lab.g.rows.length * lab.g.sz * 1.12 : by + 20;
        if (lab.kind === "terr" ? lab.counts : lab.sub) {
          const tail = hitsHere.lines === 1 ? " matches" : " match";
          for (const text of [U.plural(hitsHere.lines, "line") + tail]) {
            const w = tw(ctx, lab.cf, text), x = bx + (lab.w - w) * ax;
            if (w > lab.w + 1 && !((x >= bx || clear(x, rowY, bx - 1, rowY + 15)) && (x + w <= bx + lab.w || clear(bx + lab.w + 1, rowY, x + w, rowY + 15)))) continue;
            lab.match = { text, w };
            if (x < bx) extra.push([x, rowY, bx, rowY + 15]);
            if (x + w > bx + lab.w) extra.push([bx + lab.w, rowY, x + w, rowY + 15]);
            break;
          }
        }
        // (a count is said in words, in gold, with no ring round it: a ringed numeral is an answer's rank and nothing else)
        const pf = "600 11px " + SANS, text = U.num(hitsHere.lines) + (hitsHere.lines === 1 ? " line matches" : " lines match"), pw = tw(ctx, pf, text) + 8, ph = 15;
        const row0 = lab.kind === "terr" ? lab.g.ws[0] : lab.nw, top = lab.kind === "terr" ? lab.g.sz * 0.5 - 8 : 2, nx = bx + (lab.w - row0) * ax;
        // (after the name wherever that is free; before it only when nothing else is)
        // (said once: where the counts line under the name says "7 lines match", there is no pill as well)
        for (const [x, y] of lab.match ? [] : [[bx + (lab.w - pw) / 2, by + lab.h + 1], [nx + row0 + 7, by + top], [bx + (lab.w - pw) / 2, by - ph - 1], [nx + row0 - pw, by + lab.h + 2], [nx - pw - 7, by + top]]) {
          if (!clear(x, y, x + pw, y + ph) || extra.some(e => x < e[2] && x + pw > e[0] && y < e[3] && y + ph > e[1])) continue;
          pill = { x, y, pw, ph, pf, text };
          break;
        }
      }
      kept.add(bx, by, bx + lab.w, by + lab.h);
      drawn.push([bx, by, bx + lab.w, by + lab.h, lab.kind]);
      for (const e of extra) kept.add(e[0], e[1], e[2], e[3]);
      lab.hidden = false;
      if (lab.kind === "terr" && !lab.D) seenT.add(lab.T.id);
      if (lab.kind === "vault") for (const t of lab.V.terrs) if (t.single) seenT.add(t.id);
      this.drawLabel(lab, bx, by, alpha * d, P);
      if (pill) {
        const { x, y, pw, ph } = pill;
        // inside the name's own box it needs no room of its own
        // beside its own name it is part of that label; anywhere else it takes room of its own
        kept.add(x, y, x + pw, y + ph);
        if (!(x < bx + lab.w && x + pw > bx && y < by + lab.h && y + ph > by)) drawn.push([x, y, x + pw, y + ph, "pill"]);
        ctx.globalAlpha = Math.min(1, alpha * d);
        // (an outline, where an answer's rank is a solid disc: a count is not a rank)
        ctx.font = pill.pf; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.lineJoin = "round";
        ctx.strokeStyle = css(this.landAt(this.wx(x + pw / 2), this.wy(y + ph / 2)) ? P.panel : P.bg, 0.85); ctx.lineWidth = 3.5; ctx.strokeText(pill.text, x + pw / 2, y + ph / 2 + 0.5);
        ctx.fillStyle = css(P.gold); ctx.fillText(pill.text, x + pw / 2, y + ph / 2 + 0.5);
        ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.globalAlpha = 1;
      }
    };
    for (const lab of L.labels) show(lab, this.fade && !this.fade.old.byId.has(lab.id) ? fadeT : 1);
    {
      const rects = [];
      for (const lab of L.labels) if (!lab.hidden) { const bx = this.sx(lab.wx) + lab.ox, by = this.sy(lab.wy) + lab.oy; rects.push([bx - 4, by - 1, bx + lab.w + 4, by + lab.h + 1]); }
      const was = this.lastShown, same = was && was.ck === this.frameKey && was.rects.length === rects.length;
      if (!same) { this.lastShown = { ck: this.frameKey, rects, path: null }; if (this.usedBehind) this.animating = true; }
    }
    if (this.fade) for (const lab of this.fade.old.labels) if (!L.byId.has(lab.id)) {
      const bx = this.sx(lab.wx) + lab.ox, by = this.sy(lab.wy) + lab.oy;
      if (!(bx > W || by > H || bx + lab.w < 0 || by + lab.h < 0)) this.drawLabel(lab, bx, by, (1 - fadeT) * dimOf(lab), P);
    }
    ctx.globalAlpha = 1;
    for (const t of M.terrs) {
      const b = T.terr.get(t.id).bbox, cx = this.sx((b.x0 + b.x1) / 2), cy = this.sy((b.y0 + b.y1) / 2);
      if (cx > 0 && cy > 0 && cx < W && cy < H && !seenT.has(t.id)) unl++;
    }

    if (app.chrome && !app.split && this.index === 0) {
      const ins = app.insets(), band = (x0, x1, a0, a1) => { const g = ctx.createLinearGradient(x0, 0, x1, 0); g.addColorStop(0, css(P.bg, a0)); g.addColorStop(1, css(P.bg, a1)); ctx.fillStyle = g; ctx.fillRect(Math.min(x0, x1), 0, Math.abs(x1 - x0), H); };
      if (ins.l > 100) { ctx.fillStyle = css(P.bg, 0.94); ctx.fillRect(0, 0, ins.l - 22, H); band(ins.l - 22, ins.l + 2, 0.94, 0); }
      if (ins.r > 100) { ctx.fillStyle = css(P.bg, 0.94); ctx.fillRect(W - ins.r + 22, 0, ins.r - 22, H); band(W - ins.r + 22, W - ins.r - 2, 0.94, 0); }
    }
    mark("labels");
    this.fullCam = { x: cam.x, y: cam.y, k: cam.k, W, H, v: this.version };
    // hover ring
    const hv = st.hover;
    if (hv) {
      ctx.strokeStyle = css(P.text); ctx.lineWidth = 1;
      if (hv.type === "note") { ctx.beginPath(); ctx.arc(this.sx(hv.obj.x), this.sy(hv.obj.y), Math.max(4, hv.obj.r * k + 1.5), 0, TAU); ctx.stroke(); }
      else if (hv.type === "line") { ctx.beginPath(); ctx.arc(this.sx(hv.obj.x), this.sy(hv.obj.y), this.ringR(), 0, TAU); ctx.stroke(); }
      else if (hv.type === "terr") { world(); ctx.lineWidth = 1 * px; ctx.stroke(T.terr.get(hv.obj.id).path); screen(); }
      else if (hv.type === "dist" && T.dist.get(hv.obj.id)) { world(); ctx.lineWidth = 1 * px; ctx.stroke(T.dist.get(hv.obj.id).path); screen(); }
      else if (hv.type === "vault") { world(); ctx.lineWidth = 1 * px; ctx.stroke(T.vaults.get(hv.obj.id).path); screen(); }
      else if (hv.type === "repo") { ctx.beginPath(); ctx.arc(this.sx(hv.obj.x), this.sy(hv.obj.y), hv.obj.r * k + 2, 0, TAU); ctx.stroke(); }
      else if (hv.type === "code") { ctx.strokeRect(this.sx(hv.obj.x) - 7.5, this.sy(hv.obj.y) - 7.5, 15, 15); }
    }

    // what the check reports: label boxes that meet, territories with no name
    let ov = 0;
    const pairs = [];
    if (app.check) for (let i = 0; i < drawn.length; i++) for (let j = i + 1; j < drawn.length; j++) {
      const a = drawn[i], b = drawn[j];
      if (a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1]) { ov++; pairs.push(a[4] + "/" + b[4]); }
    }
    // names that leave the canvas (cut off at its edge)
    let cut = 0;
    if (app.check) for (const d of drawn) if ((d[0] < -0.5 || d[2] > W + 0.5 || d[1] < -0.5 || d[3] > H + 0.5) && d[2] > 0 && d[0] < W && d[3] > 0 && d[1] < H) { cut++; pairs.push("cut:" + d[4] + "@" + Math.round(d[0]) + ".." + Math.round(d[2])); }
    this.stats = { overlaps: ov, unlabeled: unl, labels: drawn.length, cut, ms: performance.now() - t0, pairs };
  }

  // the nine best answers: a numbered gold disc on a four-point spike, at the line
  drawBadges(res, P, occupy, now) {
    const ctx = this.ctx, css = U.css, app = this.app, k = app.cam.k, full = this.M.lineR * k >= 3.2, gr = this.glyphR();
    const calm = app.reduced || app.still || app.frozenCut, breathe = calm ? 1 : 1 + 0.08 * Math.sin(now / 1000 * Math.PI);
    if (!calm && res.hits.length) this.animating = true;
    const f = this.free(), sel = app.state.sel && app.state.sel.type === "line" ? app.state.sel.obj : null;
    const dirs = [[0.71, -0.71], [-0.71, -0.71], [0.71, 0.71], [-0.71, 0.71], [1, 0], [-1, 0], [0, -1], [0, 1]];
    this.badgeAt = [];
    res.hits.slice(0, 9).forEach((h, i) => {
      const l = h.l, x = this.sx(l.x), y = this.sy(l.y);
      if (x < f.l - 20 || x > f.r + 20 || y < f.t - 20 || y > f.b + 20) return;
      // A number stands off its mark: out on the rim of the line's note, on a leader, so that
      // it covers neither the answer nor its neighbours; where the note fills the frame, a
      // little way off the line itself. The answer under it burns white at its core.
      const off = full ? gr * 1.9 + 12 : 15, tries = dirs.concat(dirs.map(d => [d[0] * 1.8, d[1] * 1.8]), dirs.map(d => [d[0] * 2.8, d[1] * 2.8]), dirs.map(d => [d[0] * 4, d[1] * 4])).map(d => [x + d[0] * off, y + d[1] * off]);
      // (the rim of its note, clear of every name and of the note's own title; a second ring where the first is full)
      const rims = l.N && l.N.r * k <= 64 ? [this.rimSpot(l, 10, 0), this.rimSpot(l, 10, 22), this.rimSpot(l, 10, 44)].filter(Boolean) : [];
      tries.unshift(...rims.map(r => [r.x, r.y]));
      const hot = Math.max(1.6, Math.min(gr * 0.5, 2.6));
      ctx.beginPath(); ctx.arc(x, y, hot + 1.6, 0, TAU); ctx.fillStyle = css(P.gold); ctx.fill();
      ctx.beginPath(); ctx.arc(x, y, hot, 0, TAU); ctx.fillStyle = css(U.mix([255, 255, 255], P.gold, 0.85)); ctx.fill();
      for (const [bx, by] of tries) {
        if (bx < f.l + 10 || bx > f.r - 10 || by < f.t + 10 || by > f.b - 10) continue;
        if (this.dynHit(bx - 10, by - 10, bx + 10, by + 10) || this.nameHit(bx - 10, by - 10, bx + 10, by + 10) || this.titleHit(bx - 10, by - 10, bx + 10, by + 10)) continue;
        const d = Math.hypot(bx - x, by - y) || 1, r0 = full ? this.ringR() : hot + 2.5;
        ctx.beginPath(); ctx.moveTo(x + (bx - x) / d * r0, y + (by - y) / d * r0); ctx.lineTo(bx, by); ctx.strokeStyle = css(P.gold); ctx.lineWidth = 1.1; ctx.stroke();
        ctx.beginPath(); ctx.arc(bx, by, 9 * breathe, 0, TAU); ctx.fillStyle = css(P.gold, 0.35); ctx.fill();
        ctx.beginPath(); ctx.arc(bx, by, 9, 0, TAU); ctx.fillStyle = css(P.gold); ctx.fill();
        if (l === sel) { ctx.strokeStyle = css(P.text); ctx.lineWidth = 1.5; ctx.stroke(); }
        ctx.font = "700 11px " + SANS; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = css(U.mix(P.bg, [0, 0, 0], 0.7));
        ctx.fillText(String(i + 1), bx, by + 0.5);
        ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
        occupy(bx - 10, by - 10, bx + 10, by + 10, "badge");
        this.hits.push({ x0: bx - 10, y0: by - 10, x1: bx + 10, y1: by + 10, thing: { type: "line", obj: l } });
        break;
      }
    });
  }

  drawLabel(lab, bx, by, alpha, P) {
    const ctx = this.ctx, css = U.css, st = this.app.state;
    ctx.globalAlpha = alpha;
    const haloOf = (t) => css(t ? fillOf(P, t) : P.bg, 0.85);
    if (lab.kind === "terr") {
      const g = lab.g, ink = css(inkOf(P, lab.R || lab.T)), halo = haloOf(lab.sea ? null : lab.R || lab.T);
      if (lab.leader) {
        const lx = this.sx(lab.wx), ly = this.sy(lab.wy);
        ctx.beginPath(); ctx.moveTo(this.sx(lab.leader.from[0]), this.sy(lab.leader.from[1])); ctx.lineTo(lx + lab.leader.ux * 12, ly + lab.leader.uy * 12);
        ctx.strokeStyle = ink; ctx.lineWidth = 0.75; ctx.stroke();
        ctx.beginPath(); ctx.arc(this.sx(lab.leader.from[0]), this.sy(lab.leader.from[1]), 1.8, 0, Math.PI * 2); ctx.fillStyle = ink; ctx.fill();
      }
      g.rows.forEach((r, i) => put(ctx, r, bx + (lab.w - g.ws[i]) / 2, by + g.sz * (0.86 + i * 1.12), g.font, ink, halo, g.sp));
      if (lab.counts) {
        const m = lab.match, text = m ? m.text : lab.counts, w = m ? m.w : lab.cw;
        put(ctx, text, bx + (lab.w - w) / 2, by + g.rows.length * g.sz * 1.12 + 11.5, lab.cf, m ? css(P.gold) : ink, halo);
      }
    } else if (lab.kind === "vault") {
      const halo = haloOf(null), ax = lab.left ? 0 : lab.right ? 1 : 0.5;
      let y = by;
      if (lab.lead) {
        // a name out at sea is tied to its own coast: 0.75 px, from the coast to the box's near edge
        const cx = this.sx(lab.wx), cy = this.sy(lab.wy), ex = U.clamp(cx, bx, bx + lab.w), ey = U.clamp(cy, by, by + lab.h);
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(ex, ey); ctx.strokeStyle = css(P.muted); ctx.lineWidth = 0.75; ctx.stroke();
        ctx.beginPath(); ctx.arc(cx, cy, 1.8, 0, TAU); ctx.fillStyle = css(P.muted); ctx.fill();
      }
      if (!lab.noName) { put(ctx, lab.V.name, bx + (lab.w - lab.nw) * ax, by + 14.5, lab.nf, css(lab.quiet ? P.muted : P.text), halo); y += 18; }
      if (lab.sub) {
        const m = lab.match, text = m ? m.text : lab.sub, w = m ? m.w : lab.sw;
        put(ctx, text, bx + (lab.w - w) * ax, y + 12, lab.cf, css(m ? P.gold : P.muted), halo);
        y += 16;
      }
      if (lab.tagText) {
        // who reads this vault, in the two lenses: a quiet pill on its own ground, not the colour of a live call
        const x = bx + (lab.w - lab.tgw) * ax;
        ctx.beginPath(); ctx.roundRect(x, y + 2, lab.tgw, 18, 9); ctx.fillStyle = css(P.panel); ctx.fill();
        ctx.strokeStyle = css(P.muted, 0.45); ctx.lineWidth = 0.75; ctx.stroke();
        ctx.font = lab.tf; ctx.fillStyle = css(P.muted); ctx.fillText(lab.tagText, x + 7, y + 15);
      }
    } else if (lab.kind === "sealed") {
      const a = P["a-sealed-label"];
      ctx.globalAlpha = alpha * a;
      lockIcon(ctx, bx + lab.w / 2, by + (lab.inside ? 0 : 0.5), css(P.muted));
      if (lab.inside) put(ctx, lab.V.name, bx + (lab.w - lab.nw) / 2, by + 27, lab.nf, css(P.muted), css(P["sealed-fill"], 0.85));
      if (lab.eyebrow) put(ctx, "SEALED", bx + (lab.w - lab.ew) / 2, by + 43, lab.ef, css(P.muted), null, 1.5);
    } else if (lab.kind === "harbour") {
      put(ctx, lab.A.id, bx, by + 11, lab.f, css(this.M.chain.has(lab.A.id) ? P.text : P.muted), haloOf(null));
    } else if (lab.kind === "note") {
      const sel = st.sel && st.sel.obj === lab.N;
      if (lab.lead) {
        const cx = this.sx(lab.wx), cy = this.sy(lab.wy), ex = U.clamp(cx, bx, bx + lab.w), ey = by + (cy < by ? 2 : lab.h - 2);
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(ex, ey); ctx.strokeStyle = css(P.text, 0.7); ctx.lineWidth = 0.75; ctx.stroke();
      }
      if (lab.call) {
        // a callout: the title beside its pack, a hairline to the middle of its own disc
        const ax = lab.call < 0 ? bx + lab.w + 3 : bx - 3, ay = by + lab.h / 2, cx = this.sx(lab.N.x), cy = this.sy(lab.N.y);
        const ink = inkOf(P, lab.R || lab.T);
        ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(cx, cy); ctx.strokeStyle = css(ink, sel || lab.hot ? 1 : 0.62); ctx.lineWidth = sel || lab.hot ? 1.25 : 0.8; ctx.stroke();
        ctx.beginPath(); ctx.arc(cx, cy, 1.9, 0, TAU); ctx.fillStyle = css(ink); ctx.fill();
        put(ctx, lab.text, bx, by + 11.5, lab.f, css(P.text), haloOf(lab.sea ? null : lab.T));
      } else if (lab.back) {
        // a tag: the folder's own ground, a hair darker at the rim, so the words read over the discs
        const tint = fillOf(P, lab.R || lab.T);
        ctx.beginPath(); ctx.roundRect(bx, by, lab.w, lab.h, 4); ctx.fillStyle = css(tint, 0.9); ctx.fill();
        ctx.strokeStyle = css(inkOf(P, lab.R || lab.T), sel ? 0.9 : 0.32); ctx.lineWidth = sel ? 1.25 : 0.75; ctx.stroke();
        if (lab.off) {              // a tag that stands off its disc is tied to it
          const cx = this.sx(lab.N.x), cy = this.sy(lab.N.y), ex = U.clamp(cx, bx, bx + lab.w), ey = U.clamp(cy, by, by + lab.h);
          ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(ex, ey); ctx.strokeStyle = css(P.text, 0.6); ctx.lineWidth = 0.75; ctx.stroke();
          ctx.beginPath(); ctx.arc(cx, cy, 1.6, 0, TAU); ctx.fillStyle = css(P.text, 0.8); ctx.fill();
        }
        lab.rows.forEach((r, i) => put(ctx, r, bx + (lab.w - lab.ws[i]) / 2, by + 12 + i * 13.5, lab.f, css(P.text), null));
      } else if (lab.rows) {
        lab.rows.forEach((r, i) => put(ctx, r, bx + (lab.w - lab.ws[i]) / 2, by + 12 + i * 15, lab.f, css(P.text), haloOf(lab.R || lab.T)));
      } else put(ctx, lab.text, bx, by + 12, lab.f, css(P.text), haloOf(lab.R || lab.T));
      this.hits.push({ x0: bx - 2, y0: by - 2, x1: bx + lab.w + 2, y1: by + lab.h + 2, thing: { type: "note", obj: lab.N } });
      if (sel && !lab.back) { ctx.fillStyle = css(P.text); ctx.fillRect(bx, by + lab.h - 0.5, lab.w, 1); }
    } else if (lab.kind === "dist") {
      if (lab.plate) { ctx.beginPath(); ctx.roundRect(bx - 7, by - 3, lab.w + 14, lab.h + 6, 9); ctx.fillStyle = css(fillOf(P, lab.T), 0.86); ctx.fill(); }
      put(ctx, lab.text, bx, by + 10.5, lab.f, css(inkOf(P, lab.T), 0.9), lab.plate ? null : haloOf(lab.T), lab.sp);
    } else if (lab.kind === "reef") {
      put(ctx, lab.name, bx + (lab.w - lab.nw) / 2, by + 13, lab.nf, css(P.code), haloOf(null));
      if (lab.sub) put(ctx, lab.sub, bx + (lab.w - lab.sw) / 2, by + 28, lab.cf, css(P.muted), haloOf(null));
    } else if (lab.kind === "file") {
      put(ctx, lab.text, bx, by + 11, lab.f, css(P.code), haloOf(null));
    }
    // a name written on the sea is a handle for its thing
    const thing = lab.kind === "vault" || lab.kind === "sealed" ? { type: "vault", obj: lab.V } : lab.kind === "reef" ? { type: "repo", obj: lab.R }
      : lab.kind === "file" ? { type: "code", obj: lab.C } : lab.kind === "harbour" ? { type: "identity", obj: lab.A }
      : lab.kind === "terr" && lab.sea ? { type: "terr", obj: lab.T } : null;
    if (thing && alpha >= 0.5) this.hits.push({ x0: bx - 2, y0: by - 2, x1: bx + lab.w + 2, y1: by + lab.h + 2, thing });
    ctx.globalAlpha = 1;
  }

  // the plate of a selected note (and its selected line): title, callouts, links, threads
  drawPlate(pl, P, occupy, tie, now) {
    const ctx = this.ctx, css = U.css, M = this.M, st = this.app.state, k = this.app.cam.k, n = pl.n;
    const sel = st.sel.type === "line" ? st.sel.obj : null, hov = st.hover && st.hover.type === "line" ? st.hover.obj : null;
    const f = this.free(), gr = this.glyphR();
    const halo = css(P.bg, 0.85);
    // ring round the disc
    ctx.beginPath(); ctx.arc(pl.x0, pl.y0, pl.R + 0.25 * M.minGap * k, 0, TAU); ctx.strokeStyle = css(inkOf(P, n.T), 0.9); ctx.lineWidth = 1.25; ctx.stroke();

    // title and meta
    const tf = "italic 400 19px " + SERIF, title = cut(ctx, tf, n.title || n.note, Math.min(520, f.w - 40)), twd = tw(ctx, tf, title);
    const meta = U.plural(n.L.length, "line") + (n.linked ? " · " + U.plural(n.linked, "linked note") : "");
    const mf = "500 11.5px " + SANS, mw = tw(ctx, mf, meta), bw = Math.max(twd, mw) + 28;
    const ty = Math.max(f.t + 28, pl.y0 - pl.R - 0.25 * M.minGap * k - 34), my = ty + 19;
    put(ctx, title, Math.round(pl.x0 - twd / 2), Math.round(ty), tf, css(P.text), halo);
    put(ctx, meta, Math.round(pl.x0 - mw / 2), Math.round(my), mf, css(P.muted), halo);
    occupy(pl.x0 - bw / 2, ty - 24, pl.x0 + bw / 2, ty + 28, "title");

    // the callouts' places are taken first, so nothing else is written across them; each
    // column stands on a wash of the page's own ground, so no island shows through its words
    for (const it of pl.items) occupy(it.x - 2, it.y, it.x + it.w + 2, it.y + it.h, "callout");
    // under the disc: the pager, where the note has more lines than a page holds
    let bandY = pl.y0 + pl.rg + 14;
    if (pl.pages > 1) {
      const pf = "600 11.5px " + SANS, text = U.num(pl.from + 1) + "–" + U.num(pl.from + pl.count) + " of " + U.num(pl.total), wT = tw(ctx, pf, text), wP = wT + 76, px0 = Math.round(pl.x0 - wP / 2), py0 = Math.round(Math.min(bandY, f.b - 60));
      ctx.beginPath(); ctx.roundRect(px0, py0, wP, 24, 12); ctx.fillStyle = css(P.panel); ctx.fill(); ctx.strokeStyle = css(P.muted, 0.45); ctx.lineWidth = 1; ctx.stroke();
      put(ctx, text, px0 + 38, py0 + 16, pf, css(P.text), null);
      const arrow = (x, dir, on) => {
        ctx.beginPath(); ctx.moveTo(x - dir * 3, py0 + 7); ctx.lineTo(x + dir * 3, py0 + 12); ctx.lineTo(x - dir * 3, py0 + 17);
        ctx.strokeStyle = css(P.text, on ? 0.9 : 0.25); ctx.lineWidth = 1.6; ctx.lineJoin = "round"; ctx.stroke();
        if (on) this.hits.push({ x0: x - 15, y0: py0 - 3, x1: x + 15, y1: py0 + 27, thing: { type: "page", dir } });
      };
      arrow(px0 + 16, -1, pl.page > 0); arrow(px0 + wP - 16, 1, pl.page < pl.pages - 1);
      occupy(px0, py0, px0 + wP, py0 + 24, "title");
      bandY = py0 + 34;
    }
    // typed links to other notes: a band of chips under the disc, each naming the relation and
    // the note it leads to; the chip takes you there
    if (!sel && bandY < f.b - 28) {
      const links = n.links.filter(x => x.other.type === "note"), lf = "500 10.5px " + SANS, nf2 = "600 11.5px " + SANS;
      const wBand = U.clamp(2 * pl.R + 44, 200, 460), rowsAll = Math.max(1, Math.min(4, Math.floor((f.b - 8 - bandY) / 27)));
      const chips = links.map(ln => {
        const rel = (ln.out ? "" : "← ") + kindWord(ln.name || "link"), name = cut(ctx, nf2, ln.other.title || ln.other.note, 150);
        const wr = tw(ctx, lf, rel), wn = tw(ctx, nf2, name);
        return { ln, rel, name, wr, wn, w: wr + wn + 26 };
      });
      // (three rows of chips at most; what is left is counted on a row of its own)
      const lay = rowsFit => {
        let x = 0, row = 0;
        const out = [];
        for (const c of chips) {
          if (x && x + c.w > wBand) { row++; x = 0; }
          if (row >= rowsFit) break;
          out.push({ c, x, row }); x += c.w + 6;
        }
        return out;
      };
      let placed = lay(Math.min(3, rowsAll));
      if (placed.length < chips.length && rowsAll > 1) placed = lay(Math.min(3, rowsAll - 1));
      const rowsW = [];
      for (const q of placed) rowsW[q.row] = q.x + q.c.w;
      for (const q of placed) {
        const c = q.c, cx0 = Math.round(pl.x0 - rowsW[q.row] / 2 + q.x), cy0 = Math.round(bandY + q.row * 27);
        ctx.beginPath(); ctx.roundRect(cx0, cy0, c.w, 22, 6); ctx.fillStyle = css(P.panel); ctx.fill(); ctx.strokeStyle = css(P.muted, 0.5); ctx.lineWidth = 1; ctx.stroke();
        put(ctx, c.rel, cx0 + 8, cy0 + 15, lf, css(P.muted), null);
        put(ctx, c.name, cx0 + 8 + c.wr + 6, cy0 + 15, nf2, css(P.text), null);
        ctx.beginPath(); ctx.moveTo(cx0 + c.w - 9, cy0 + 8); ctx.lineTo(cx0 + c.w - 6, cy0 + 11); ctx.lineTo(cx0 + c.w - 9, cy0 + 14); ctx.strokeStyle = css(P.muted); ctx.lineWidth = 1.2; ctx.stroke();
        occupy(cx0, cy0, cx0 + c.w, cy0 + 22, "link");
        this.hits.push({ x0: cx0, y0: cy0, x1: cx0 + c.w, y1: cy0 + 22, thing: { type: "note", obj: c.ln.other } });
      }
      const shownN = placed.length, left = chips.length - shownN;
      if (left > 0 && shownN) { const lastRow = placed[placed.length - 1].row, t = "and " + U.plural(left, "more link") + ", listed in the panel", wt = tw(ctx, lf, t); put(ctx, t, Math.round(pl.x0 - wt / 2), Math.round(bandY + (lastRow + 1) * 27 + 13), lf, css(P.muted), css(P.bg, 0.85)); }
    }

    // supersession arcs of the selected line's chain
    if (sel) {
      const ch = chainOf(M, sel);
      for (let i = 0; i + 1 < ch.length; i++) {
        const a = ch[i], b = ch[i + 1], ax = this.sx(a.x), ay = this.sy(a.y), bx = this.sx(b.x), by = this.sy(b.y), m = curve(ax, ay, bx, by, 0.35);
        ctx.beginPath(); ctx.moveTo(ax, ay); ctx.quadraticCurveTo(m[0], m[1], bx, by);
        ctx.strokeStyle = css(P.superseded); ctx.lineWidth = 1.5; ctx.setLineDash([4, 3]); ctx.stroke(); ctx.setLineDash([]);
        // an arrow head at the newer end
        const ang = Math.atan2(by - m[1], bx - m[0]), hx = bx - Math.cos(ang) * (gr + 5), hy = by - Math.sin(ang) * (gr + 5);
        ctx.beginPath(); ctx.moveTo(hx, hy); ctx.lineTo(hx - Math.cos(ang - 0.45) * 6, hy - Math.sin(ang - 0.45) * 6); ctx.moveTo(hx, hy); ctx.lineTo(hx - Math.cos(ang + 0.45) * 6, hy - Math.sin(ang + 0.45) * 6); ctx.stroke();
      }
    }

    // callouts
    const cf = "600 10.5px " + SANS;
    for (const it of pl.items) {
      const l = it.l, isSel = l === sel, isHov = l === hov;
      const col = lineColor(P, M, l, st.color);
      ctx.strokeStyle = css(col, isSel || isHov ? 1 : 0.5); ctx.lineWidth = isSel || isHov ? 1.5 : 1;
      // out of the disc along the mark's own bearing, then an elbow to the callout's first row
      const yy = it.y + 9, ax = it.side ? it.lx - 6 : it.lx + 6, kx = it.side ? Math.min(Math.max(it.kx, it.ex + 4), ax - 4) : Math.max(Math.min(it.kx, it.ex - 4), ax + 4);
      const d0 = Math.hypot(it.ex - it.gx, it.ey - it.gy) || 1, g0 = Math.min(gr * 1.5 + 3, d0 * 0.5);
      ctx.beginPath(); ctx.moveTo(it.gx + (it.ex - it.gx) / d0 * g0, it.gy + (it.ey - it.gy) / d0 * g0);
      ctx.lineTo(it.ex, it.ey); ctx.lineTo(kx, yy); ctx.lineTo(ax, yy);
      ctx.lineJoin = "round"; ctx.stroke();
      // (the chosen line's words on a plate of their own: cream on paper, a warm dark at dusk, ruled in gold)
      if (isSel) { ctx.fillStyle = css(U.mix(P.gold, P.panel, 0.08)); ctx.beginPath(); ctx.roundRect(it.x - 8, it.y - 4, it.w + 16, it.h + 6, 6); ctx.fill(); ctx.strokeStyle = css(P.gold); ctx.lineWidth = 1; ctx.stroke(); }
      const lh = it.lh || 16, tcol = css(l.superseded ? P.muted : P.text), base = it.y + (lh > 16 ? 15 : 13);
      const w0 = it.cw + tw(ctx, it.font, it.rows[0]);
      const x0 = it.x, hl = isSel ? null : halo;        // (the chosen line stands on its own solid plate: no halo round its words)
      put(ctx, it.cat, x0, base - 0.5, it.cf || cf, css(P.muted), hl, 0.8);
      put(ctx, it.rows[0], x0 + it.cw, base, it.font, tcol, hl);
      for (let r = 1; r < it.rows.length; r++) put(ctx, it.rows[r], x0, base + r * lh, it.font, tcol, hl);
      if (l.superseded) {
        ctx.strokeStyle = css(P.superseded); ctx.lineWidth = 1; ctx.beginPath();
        ctx.moveTo(x0 + it.cw, base - 4); ctx.lineTo(x0 + w0, base - 4);
        for (let r = 1; r < it.rows.length; r++) { const rw = tw(ctx, it.font, it.rows[r]); ctx.moveTo(x0, base + r * lh - 4); ctx.lineTo(x0 + rw, base + r * lh - 4); }
        ctx.stroke();
      }
      this.hits.push({ x0: it.x - 6, y0: it.y - 2, x1: it.x + it.w + 6, y1: it.y + it.h + 2, thing: { type: "line", obj: l } });
    }

    // the selected line: ring, anchor tie, evidence threads, sources on the Record
    if (sel && sel.N === n) {
      const x = this.sx(sel.x), y = this.sy(sel.y);
      ctx.beginPath(); ctx.arc(x, y, this.ringR() + 1, 0, TAU); ctx.strokeStyle = css(P.gold); ctx.lineWidth = 2; ctx.stroke();
      for (const e of sel.anc || []) {
        this.behindText();
        const m = tie(sel, e, true);
        ctx.restore();
        if (m && m.changed && !m.chip) {
          // on the tie where it has left the disc, in a slot of its own
          const q = m.q, rr = pl.R + 0.25 * M.minGap * k + 26;
          let px = m.x, py = m.y;
          for (let i = 2; i <= 36; i++) {
            const t = i / 40, u = 1 - t;
            px = u * u * q[0] + 2 * u * t * q[2] + t * t * q[4]; py = u * u * q[1] + 2 * u * t * q[3] + t * t * q[5];
            if (Math.hypot(px - pl.x0, py - pl.y0) > rr && px > f.l + 30 && px < f.r - 30 && py > f.t + 30 && py < f.b - 30) break;
          }
          this.slot([[(e.symbol ? e.symbol + " · " : "") + "the code has changed since this was written", "600 11.5px " + SANS, P.changed]], px, py, P.changed, { key: "chg|" + sel.id, gap: 8, what: "tag", soft: true });
        }
      }
      this.drawThreads(sel, P, occupy, pl);
    }
  }

  // everything drawn until the next ctx.restore() passes behind the text written so far
  // Lines drawn after this pass behind every piece of text: what the frame has written so
  // far, and the names and titles the map itself shows (those are written last, over
  // everything, so their places are taken from the frame before, while the view is still).
  behindText() {
    const ctx = this.ctx, clip = new Path2D();
    ctx.save();
    this.usedBehind = true;
    clip.rect(0, 0, this.W, this.H);
    for (const d of this.drawn) clip.rect(d[0] - 3, d[1] - 1, d[2] - d[0] + 6, d[3] - d[1] + 2);
    ctx.clip(clip, "evenodd");
    const ls = this.lastShown;
    if (ls && ls.ck === this.frameKey && ls.rects.length) {
      if (!ls.path) {
        // (boxes that overlap are made one, or the even-odd rule would let the line back in where they cross)
        const rs = ls.rects.map(r => r.slice());
        for (let again = true; again;) {
          again = false;
          outer: for (let i = 0; i < rs.length; i++) for (let j = i + 1; j < rs.length; j++) {
            const a = rs[i], b = rs[j];
            if (a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1]) { rs[i] = [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]; rs.splice(j, 1); again = true; break outer; }
          }
        }
        ls.path = new Path2D(); ls.path.rect(0, 0, this.W, this.H);
        for (const r of rs) ls.path.rect(r[0], r[1], r[2] - r[0], r[3] - r[1]);
      }
      ctx.clip(ls.path, "evenodd");
    }
  }
  // a quadratic from (x, y) to one of `ends` that hides least of itself behind written text
  route(x, y, r0, ends) {
    const boxes = this.drawn;
    let best = null;
    ends.forEach((e, ei) => {
      for (const bend of [0, 0.14, -0.14, 0.3, -0.3, 0.5, -0.5]) {
        const m = curve(x, y, e[0], e[1], bend), d0 = Math.hypot(m[0] - x, m[1] - y) || 1;
        const ax = x + (m[0] - x) / d0 * r0, ay = y + (m[1] - y) / d0 * r0;
        let cost = ei * 0.9 + Math.abs(bend) * 6;
        for (let i = 1; i <= 24; i++) {
          const t = i / 24, u = 1 - t, px = u * u * ax + 2 * u * t * m[0] + t * t * e[0], py = u * u * ay + 2 * u * t * m[1] + t * t * e[1];
          for (const b of boxes) if (px > b[0] - 4 && px < b[2] + 4 && py > b[1] - 2 && py < b[3] + 2) { cost += i >= 22 ? 5 : 1; break; }
        }
        if (!best || cost < best.cost) best = { cost, ax, ay, mx: m[0], my: m[1], bx: e[0], by: e[1] };
      }
    });
    return best;
  }

  // evidence threads of a line: to notes, lines and code on the map, and down to the Record.
  // Threads pass behind every piece of text the plate has written and are bent to hide as little
  // of themselves as they can; a target that is not in the free rectangle gets a stub to its
  // edge, an arrow head and the target's name.
  drawThreads(line, P, occupy, pl) {
    const ctx = this.ctx, css = U.css, M = this.M, k = this.app.cam.k, gr = this.glyphR(), f = this.free();
    const { src, ev } = restsOn(M, line), x = this.sx(line.x), y = this.sy(line.y);
    const strip = this.app.strip, ends = [], seen = new Set();
    const anchored = new Set((line.anc || []).map(e => e.to));
    const cited = new Set(src.map(t => t.id));
    for (const t of ev.concat(src)) {
      if (seen.has(t.id) || t === line.N || anchored.has(t.id)) continue;
      seen.add(t.id);
      ends.push({ t, src: t.type === "source", fam: cited.has(t.id) ? "RESTS ON" : "HAD READ" });
    }
    const recEnds = [];
    let shown = 0, more = 0;
    const lit = [], named = [];
    const stroke = () => {
      ctx.strokeStyle = css(P.bg, 0.75); ctx.lineWidth = 3; ctx.stroke();
      ctx.strokeStyle = css(P.evidence, 0.9); ctx.lineWidth = 1; ctx.stroke();
    };
    this.behindText();
    const others = pl ? pl.items.filter(it => it.l !== line) : [];
    const r0 = gr * 1.9 + 4, inset = 12;
    for (const e of ends) {
      if (e.src) {
        lit.push(e.t.id);
        if (shown >= 24) { more++; continue; }
        const c = strip && strip.cellXY(e.t.id);
        if (!c) continue;
        shown++;
        // leave the glyph in the direction that stays clearest of the note's other glyphs
        const dy = c.top - y;
        let best = null;
        for (const a of [0, -0.5, 0.5, -1, 1, -1.5, 1.5]) {
          const ux = Math.sin(a), uy = Math.cos(a), ax = x + ux * r0, ay = y + uy * r0;
          const c1x = x + ux * dy * 0.5, c1y = y + uy * dy * 0.5, c2x = c.x, c2y = y + dy * 0.5;
          let clear = 1e9;
          for (let i = 1; i <= 12; i++) {
            const t = i / 30, u = 1 - t;
            const px = u * u * u * ax + 3 * u * u * t * c1x + 3 * u * t * t * c2x + t * t * t * c.x;
            const py = u * u * u * ay + 3 * u * u * t * c1y + 3 * u * t * t * c2y + t * t * t * c.top;
            for (const it of others) clear = Math.min(clear, Math.hypot(it.gx - px, it.gy - py));
          }
          const cand = { ax, ay, c1x, c1y, c2x, c2y, clear };
          if (!best || (clear > best.clear + 1 && best.clear < gr * 2.4)) best = cand;
          if (best.clear >= gr * 2.4) break;
        }
        ctx.beginPath(); ctx.moveTo(best.ax, best.ay);
        if (c.x > f.r - 12 || c.x < f.l + 12) {
          // (a source whose cell lies under a card's side: the thread comes down in open ground,
          // then runs along the channel over the Record to its cell, never behind the card)
          const xc = U.clamp(c.x, f.l + 30, f.r - 30), yc = c.top - 6, sgn = c.x > xc ? 1 : -1, rr = Math.min(5, Math.abs(c.x - xc) / 2);
          ctx.bezierCurveTo(best.c1x, best.c1y, xc, y + dy * 0.45, xc, yc - 40);
          recEnds.push({ x: xc, y: f.b - 6, fam: e.fam });
          ctx.lineTo(xc, yc - rr); ctx.quadraticCurveTo(xc, yc, xc + sgn * rr, yc); ctx.lineTo(c.x - sgn * rr, yc); ctx.quadraticCurveTo(c.x, yc, c.x, c.top);
        } else {
          ctx.bezierCurveTo(best.c1x, best.c1y, best.c2x, best.c2y, c.x, c.top);
          // (where the thread leaves the map for the Record, just over the legend)
          let lx = c.x;
          for (let i = 30; i >= 0; i--) { const t = i / 30, u = 1 - t, py = u * u * u * best.ay + 3 * u * u * t * best.c1y + 3 * u * t * t * best.c2y + t * t * t * c.top; if (py <= f.b - 10) { lx = u * u * u * best.ax + 3 * u * u * t * best.c1x + 3 * u * t * t * best.c2x + t * t * t * c.x; break; } }
          recEnds.push({ x: lx, y: f.b - 6, fam: e.fam });
        }
        stroke();
        continue;
      }
      const tx = this.sx(e.t.x), ty = this.sy(e.t.y), d = Math.hypot(tx - x, ty - y) || 1, ang0 = Math.atan2(ty - y, tx - x);
      if (tx < f.l + inset || tx > f.r - inset || ty < f.t + inset || ty > f.b - inset) {
        // where rays near the bearing leave the free rectangle
        const exits = [];
        for (const da of [0, 0.14, -0.14, 0.3, -0.3, 0.5, -0.5]) {
          const ux = Math.cos(ang0 + da), uy = Math.sin(ang0 + da);
          let t = 1e9;
          if (ux > 1e-6) t = Math.min(t, (f.r - inset - x) / ux); else if (ux < -1e-6) t = Math.min(t, (f.l + inset - x) / ux);
          if (uy > 1e-6) t = Math.min(t, (f.b - inset - y) / uy); else if (uy < -1e-6) t = Math.min(t, (f.t + inset - y) / uy);
          if (t > r0 + 8 && t < 1e9) exits.push([x + ux * t, y + uy * t]);
        }
        let r = exits.length && this.route(x, y, r0, exits);
        if (!r) continue;
        // the thread ends at a chip that names what it leads to and what kind of tie it is;
        // the chip is placed first, and the thread is drawn to the chip itself
        const t = e.t, N = t.type === "line" ? t.N : t, lf = "600 11px " + SANS;
        const where = t.type === "code" ? "code" : N && N.T && !N.T.single ? N.T.label : N && N.V ? N.V.name : "";
        const name = cut(ctx, lf, t.type === "code" ? t.path.split("/").pop() : (N && (N.title || N.note)) || t.id, 190);
        const ang = Math.atan2(r.by - r.my, r.bx - r.mx);
        const box = this.slot([[e.fam, "600 9.5px " + SANS, P.evidence, 0.9], [name + "  →", lf, P.text]].concat(where ? [[where, "500 10.5px " + SANS, P.muted]] : []), r.bx, r.by, P.evidence,
          { key: "stub|" + t.id, gap: 2, soft: true, what: "stub", angle: Math.atan2(-Math.sin(ang), -Math.cos(ang)), noLead: true });
        if (box) {
          this.hits.push({ x0: box.x, y0: box.y, x1: box.x + box.w, y1: box.y + box.h, thing: { type: t.type, obj: t } });
          const ex = U.clamp(x, box.x, box.x + box.w), ey = U.clamp(y, box.y, box.y + box.h);
          r = this.route(x, y, r0, [[ex, ey]]) || r;
        }
        ctx.beginPath(); ctx.moveTo(r.ax, r.ay); ctx.quadraticCurveTo(r.mx, r.my, r.bx, r.by);
        stroke();
        ctx.beginPath(); ctx.arc(r.bx, r.by, 2.2, 0, TAU); ctx.fillStyle = css(P.evidence); ctx.fill();
        continue;
      }
      // (a ring round what the thread ends on, while that is small; a disc that fills the frame gets the end dot alone)
      const rN = e.t.type === "note" ? Math.max(5, e.t.r * k) : 0;
      const rT = e.t.type === "note" ? (rN > 44 ? 6 : rN) : e.t.type === "line" ? this.ringR() : 8;
      const back = ang0 + Math.PI, rr = Math.min(rT, d * 0.5);
      const r = this.route(x, y, r0, [0, 0.5, -0.5, 1, -1, 1.5, -1.5].map(da => [tx + Math.cos(back + da) * rr, ty + Math.sin(back + da) * rr]));
      ctx.beginPath(); ctx.moveTo(r.ax, r.ay); ctx.quadraticCurveTo(r.mx, r.my, r.bx, r.by);
      stroke();
      ctx.beginPath(); ctx.arc(r.bx, r.by, 2.6, 0, TAU); ctx.fillStyle = css(P.evidence); ctx.fill();
      ctx.beginPath(); ctx.arc(tx, ty, rT, 0, TAU); ctx.strokeStyle = css(P.evidence, 0.55); ctx.lineWidth = 1; ctx.stroke();
      named.push({ t: e.t, tx, ty, rT, fam: e.fam });
    }
    ctx.restore();
    // what each thread ends on is named there, at full strength, whatever else is dimmed
    for (const nm of named) {
      const t = nm.t, N = t.type === "line" ? t.N : t;
      if (t.type === "code") continue;                // (a file's name is written at its mark)
      const name = U.trim((N && (N.title || N.note)) || "", 34);
      if (!name) continue;
      if (N) this.namedDyn.add(N.id);
      this.slot([[nm.fam, "600 9.5px " + SANS, P.evidence, 0.9], [name, "500 12px " + SANS, P.text]], nm.tx, nm.ty, P.evidence, { key: "thr|" + t.id, r0: nm.rT, gap: 3, soft: true, what: "stub", angle: Math.PI / 2 });
    }
    // the threads to the Record say what they are, once for each kind, where they arrive
    {
      const said = new Set();
      recEnds.sort((a, b) => a.x - b.x);
      for (const re of recEnds) {
        if (said.has(re.fam)) continue;
        said.add(re.fam);
        const lf2 = "600 9.5px " + SANS, text = re.fam + " ↓ THE RECORD", w = tw(ctx, lf2, text, 0.9), lx = re.x + 8 + w > f.r - 4 ? re.x - 8 - w : re.x + 8;
        put(ctx, text, lx, re.y, lf2, css(P.evidence), css(P.bg, 0.9), 0.9);
      }
    }
    this.overflow = more;
    if (strip) strip.setRinged(lit, more);
  }

  // ties of a selected source, identity or code file
  drawSelection(sel, P, occupy, tie) {
    const ctx = this.ctx, css = U.css, M = this.M, k = this.app.cam.k, strip = this.app.strip;
    if (sel.type === "line") {
      // marked in place: a gold ring, what it says beside it, its anchor tie and its evidence
      const l = sel.obj, x = this.sx(l.x), y = this.sy(l.y), r = this.ringR() + 1, f = this.free();
      const FL = this.app.flows;
      for (const e of l.anc || []) {
        const m = tie(l, e, true);
        if (m && m.changed) this.slot([[(e.symbol ? e.symbol + " · " : "") + "the code has changed since this was written", "600 11.5px " + SANS, P.changed]], m.x, m.y, P.changed, { key: "chg|" + l.id, gap: 10, what: "tag", soft: true });
      }
      ctx.beginPath(); ctx.arc(x, y, r, 0, TAU); ctx.strokeStyle = css(P.gold); ctx.lineWidth = 2; ctx.stroke();
      // what the line says, in a slot beside it: its kind, then its words on up to three rows
      const cf = "600 10px " + SANS, bf = "500 12.5px " + SANS, cat = String(l.cat || "line").toUpperCase() + (l.replaces ? "  ·  REPLACES " + (l.replaces === 1 ? "AN EARLIER LINE" : l.replaces + " EARLIER LINES") : "");
      const room = Math.min(250, f.w - 40), rows = wrap(ctx, bf, l.body || "", [room, room], 3);
      this.slot([[cat, cf, P.muted, 0.8]].concat(rows.map(t => [t, bf, P.text])), x, y, P.gold, { key: "sel|" + l.id, r0: r, gap: 12, what: "callout", fill: U.mix(P.gold, P.panel, 0.07) });
      this.drawThreads(l, P, occupy, null);
    } else if (sel.type === "source") {
      const c = strip && strip.cellXY(sel.obj.id);
      if (strip) strip.setRinged([sel.obj.id], 0);
      if (!c) return;
      for (const l of sel.obj.citing.slice(0, 60)) {
        const x = this.sx(l.x), y = this.sy(l.y), m = [c.x + (x - c.x) * 0.15, y + (c.top - y) * 0.55];
        ctx.beginPath(); ctx.moveTo(x, y); ctx.quadraticCurveTo(m[0], m[1], c.x, c.top);
        ctx.strokeStyle = css(P.bg, 0.6); ctx.lineWidth = 3; ctx.stroke();
        ctx.strokeStyle = css(P.evidence, 0.85); ctx.lineWidth = 1.1; ctx.stroke();
        ctx.beginPath(); ctx.arc(x, y, Math.max(3, this.glyphR() * 1.6), 0, TAU); ctx.stroke();
      }
    } else if (sel.type === "code" || sel.type === "repo") {
      const files = sel.type === "code" ? [sel.obj] : sel.obj.files_.filter(c => !c.ambient);
      for (const c of files) for (const e of M.inn.get(c.id) || []) {
        if (e.k !== "anc") continue;
        const l = M.lines.get(e.from);
        if (!l) continue;
        const ax = this.sx(l.x), ay = this.sy(l.y), bx = this.sx(c.x), by = this.sy(c.y), m = curve(ax, ay, bx, by, 0.14), ch = e.drift === "changed";
        ctx.beginPath(); ctx.moveTo(ax, ay); ctx.quadraticCurveTo(m[0], m[1], bx, by);
        ctx.strokeStyle = css(ch ? P.changed : P.anchor); ctx.lineWidth = 1.6; ctx.setLineDash(ch ? [6, 4] : [1.5, 3.5]); ctx.stroke(); ctx.setLineDash([]);
        ctx.beginPath(); ctx.arc(ax, ay, 7, 0, TAU); ctx.stroke();
      }
    } else if (sel.type === "identity") {
      const a = sel.obj, h = this.harbourXY(a);
      if (h) { ctx.beginPath(); ctx.arc(h.x, h.y, 17, 0, TAU); ctx.strokeStyle = css(P.accent); ctx.lineWidth = 2; ctx.stroke(); }
    }
  }

  // ---- picking: what is under a point, nearest first ------------------------------------------------
  pick(px, py) {
    const M = this.M, T = this.T, k = this.app.cam.k;
    if (!M) return null;
    for (let i = this.hits.length - 1; i >= 0; i--) { const h = this.hits[i]; if (px >= h.x0 && px <= h.x1 && py >= h.y0 && py <= h.y1) return h.thing; }
    const x = this.wx(px), y = this.wy(py), rho = M.lineR * k;
    // code files, reefs
    for (const r of M.repos) {
      if (Math.hypot(x - r.x, y - r.y) > r.r + 8 / k) continue;
      for (const c of r.files_) if (!c.ambient && Math.hypot(x - c.x, y - c.y) * k < 9) return { type: "code", obj: c };
      return { type: "repo", obj: r };
    }
    const c = M.cell;
    let note = null, nd = 1e9, line = null, ld = 1e9;
    for (let i = Math.floor((x - M.maxFoot) / c); i <= Math.floor((x + M.maxFoot) / c); i++) for (let j = Math.floor((y - M.maxFoot) / c); j <= Math.floor((y + M.maxFoot) / c); j++) {
      const b = M.grid.get(i + "," + j);
      if (!b) continue;
      for (const n of b) {
        const d = Math.hypot(x - n.x, y - n.y);
        if (d <= Math.max(n.r, 5 / k) && d < nd) { nd = d; note = n; }
        if (rho >= 3.2 && d <= n.r + 12 / k) for (const l of n.L) { const dl = Math.hypot(x - l.x, y - l.y) * k; if (dl < Math.max(7, this.glyphR() * 1.6) && dl < ld) { ld = dl; line = l; } }
      }
    }
    if (line) return { type: "line", obj: line };
    if (note) return { type: "note", obj: note };
    for (const v of M.vaults) {
      const V = T.vaults.get(v.id), b = V.bbox;
      if (x < b.x0 || x > b.x1 || y < b.y0 || y > b.y1 || !inRings(V.coast, x, y)) continue;
      for (const t of v.terrs) { if (t.single) break; const R = T.terr.get(t.id); if (x >= R.bbox.x0 && x <= R.bbox.x1 && y >= R.bbox.y0 && y <= R.bbox.y1 && inRings(R.rings, x, y)) return { type: "terr", obj: t }; }
      // a small vault's coloured, named regions are its folders: each can be entered like a folder of a large one
      for (const t of v.terrs) if (t.hued) for (const d of t.dists) {
        const R = d.name ? T.dist.get(d.id) : null;
        if (R && R.bbox && x >= R.bbox.x0 && x <= R.bbox.x1 && y >= R.bbox.y0 && y <= R.bbox.y1 && inRings(R.rings, x, y)) return { type: "dist", obj: d };
      }
      return { type: "vault", obj: v };
    }
    return null;
  }
}


