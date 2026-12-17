// Exograph atlas: boot, state, the URL, the event stream and the furniture round the map.
//
//   ?lens=<chain>                 see the memory as this identity (caller last)
//   ?theme=paper|dusk             the palette; key t toggles it, and the choice is kept
//   ?focus=<vault | territory id | folder name>     focus a vault or a folder
//   ?note=<vault>|<path> | auto   open a note's plate (auto: the most important note)
//   ?line=<line_id> | auto        select a line of that note (auto: the first in reading order)
//   ?q=<query>                    search as typed, in the page (never asks the server)
//   ?hit=<n>                      fly to answer n of q
//   ?rail=open                    the Record opened to 240 px, one row per folder of sources
//   ?replay=<session>&at=<s>      a recorded session's calls, drawn at second s (without at: played)
//   ?beat=<n>&at=<s>              beat n of the tour, drawn at second s (without at: played once)
//   ?tour=1                       the tour: a button per beat (keys 1 to 4) that plays it live
//   ?lens2=<chain>                Compare: a second lens beside the first, on one camera (key m)
//   ?record=1&fps=15&beats=1,2    step a fixed clock through the beats and post each frame (record.py)
//   ?stress=<n>                   the loaded graph n times over, tiled, for timing
//   ?bench=1                      pan and zoom for 120 frames, then title "viz:bench p50=... p95=..."
//   ?perf=1                       the same as ?stress=107&bench=1 on the demo root (about 3,000 lines)
//   ?debug=1                      the lens chip also says whether an indexer is running
//   ?color=kind|author|certainty  what a glyph's colour means
//   ?cam=<x>,<y>,<k>              an exact camera
//   ?chrome=0                     the map, its labels and the Record only
//   ?check=1                      draw once, then title "viz:ok nodes=N territories=T outside=0 overlaps=0 unlabeled=0"
//   ?still=1                      draw once and hold no event stream (screenshots)
//   ?motion=0                     no animation
//
// A page opened with check, still, at, focus, note or q draws its state as a cut and opens its
// event stream only once somebody touches it, so a headless screenshot is exact and ends.
// Every animation reads one clock, app.clock, which ?at= holds still.
import { U, buildModel, fmtDate, PROV_WORD, folderName } from "./model.js";
import { buildTerrain, inRings } from "./terrain.js";
import { Pane, palette, readPalettes, fillOf, inkOf, drawGlyph, SANS, SERIF, MONO } from "./render.js";
import { Strip } from "./strip.js";
import { showPanel, el } from "./panel.js";
import { parse, run, serverOrder, renderResults, withFacet, slug } from "./search.js";
import { Flows, argSummary, resultWords, callerWords } from "./flow.js";

const Q = new URLSearchParams(location.search);
const $ = id => document.getElementById(id);
const THEME_KEY = "exograph.atlas.theme";

const AT = Q.has("at") ? parseFloat(Q.get("at")) || 0 : null;
const MODE = {
  tour: Q.get("tour") === "1", record: Q.get("record") === "1", debug: Q.get("debug") === "1",
  bench: Q.get("bench") === "1" || Q.get("perf") === "1",
  stress: Math.max(0, Math.min(2000, parseInt(Q.get("stress") || (Q.get("perf") === "1" ? "107" : "0"), 10) || 0)),
  fps: Math.max(1, Math.min(60, parseInt(Q.get("fps") || "15", 10) || 15)),
};
const app = {
  state: { theme: "paper", night: 0, nightS: 0, nightTarget: 0, color: "kind", focus: null, sel: null, hover: null, search: null, platePage: 0, plateFor: null },
  cam: { x: 0, y: 0, k: 1 },
  M: null, T: null, pane: null, strip: null, lensKey: "", roster: null, calls: new Map(),
  check: Q.get("check") === "1",
  still: MODE.record || MODE.bench || ["check", "still", "at"].some(k => Q.has(k)),
  frozen: MODE.record || MODE.bench || ["check", "still", "at", "q", "note", "focus"].some(k => Q.has(k)) || (Q.has("lens2") && !MODE.tour),
  reduced: Q.get("motion") === "0" || (window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches),
  chrome: Q.get("chrome") !== "0",
  // seconds; every animation is a function of this clock, and ?at= holds it still
  clock: { fixed: AT !== null || MODE.record, t: AT || 0, base: performance.now(), now() { return this.fixed ? this.t : (performance.now() - this.base) / 1000; } },
  index: 0, panes: [], barH: 96, mode: MODE,
};
app.flows = new Flows(app);
const views = [app];          // one per pane; a split beat adds a second lens on the same camera
let anim = null, dirty = false, camByHand = false, stream = null, rowOf = new Map();

// ---- geometry of the page -------------------------------------------------------------------
let legendH = 28;
let recordH = 58;
// (in a beat on the live page what each pane asked is docked under its chip; the recording has
// no dock, and says it on the map as before)
app.docked = () => !!app.beat && !MODE.record;
app.insets = function (homeOnly) {
  if (app.split || MODE.record) return { l: 14, t: app.barH + 54 + (app.beat && !MODE.record ? 92 : 0), r: 14, b: MODE.record ? 116 : 86 };
  if (!app.chrome) return { l: 16, t: 16, r: 16, b: 32 + recordH };
  const narrow = window.innerWidth < 1100, cw = cardWidths();
  return { l: narrow ? 16 : cw.rail + 32, t: 64, r: !homeOnly && !$("panel").hidden ? cw.panel + 32 : 16, b: 40 + recordH + legendH };
};
// the widths of the rail and the panel are the style sheet's (narrower in a window under 1240 px)
let cardW = null;
function cardWidths() {
  if (!cardW || cardW.at !== window.innerWidth) {
    const cs = getComputedStyle(document.documentElement);
    cardW = { at: window.innerWidth, rail: parseFloat(cs.getPropertyValue("--rail-w")) || 360, panel: parseFloat(cs.getPropertyValue("--panel-w")) || 400 };
  }
  return cardW;
}

// the cards that lie over a pane's canvas, as boxes in that canvas's px
const CARD_SEL = "#rail > *, #crumbs, #topright > *, #calllog, #beatbar, .panechip, .said, #panel, #legend, #minimap, #record, #record2";
app.cardRects = function (pane) {
  const c = pane.canvas.getBoundingClientRect(), out = [];
  for (const e of document.querySelectorAll(CARD_SEL)) {
    if (e.hidden) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.right <= c.left || r.left >= c.right || r.bottom <= c.top || r.top >= c.bottom) continue;
    out.push([r.left - c.left, r.top - c.top, r.right - c.left, r.bottom - c.top]);
  }
  return out;
};

// ---- drawing loop ---------------------------------------------------------------------------
function request() {
  if (dirty) return;
  dirty = true; frame.asked = performance.now();
  requestAnimationFrame(frame);
}
app.request = request;
function frame(now) {
  dirty = false;
  if (!app.M) return;
  let again = false;
  if (anim) {
    const t = U.clamp((now - anim.t0) / anim.dur, 0, 1), e = U.ease(t);
    const v = t >= 1 ? anim.end : anim.f(e);
    app.cam.x = v.x; app.cam.y = v.y; app.cam.k = v.k;
    if (t >= 1) { anim = null; afterMove(); } else again = true;
  }
  const t = app.clock.now();
  if (!app.clock.fixed) app.flows.prune(t);
  if (settleNight(now, t)) again = true;
  frame.last = now;
  paint(now);
  if (again || views.some(v => v.pane.animating)) request();
}
// Night is the lit state a search or a live call brings. A search eases it in over 600 ms
// and out over 1,200 ms once cleared; calls hold it until 10 s after the last one (flow.js),
// so a burst of calls is one night and nothing strobes.
function settleNight(now, t) {
  let moving = false;
  const want = views.some((v, i) => v.state.search || app.flows.nightOn(i, t)) ? 1 : 0;
  if (want !== app.state.nightTarget) {
    for (const v of views) v.state.nightTarget = want;
    if (app.M) renderLegend();
  }
  views.forEach((v, i) => {
    const st = v.state, target = st.search || app.nightHold ? 1 : 0;
    if (st.nightS !== target) {
      if (app.recNight !== undefined) st.nightS = app.recNight;     // (the recorder's own clock says how far night has fallen)
      else if (app.reduced || app.still || app.frozenCut || now === null) st.nightS = target;
      else {
        const dt = Math.min(64, now - (frame.last || now)), rate = target > st.nightS ? 1 / 600 : 1 / 1200;
        st.nightS = target > st.nightS ? Math.min(target, st.nightS + dt * rate) : Math.max(target, st.nightS - dt * rate);
        moving = true;
      }
    }
    st.night = Math.max(st.nightS, app.flows.night(i, t));
  });
  // two panes share one room and one set of cards: night falls on both together
  if (views.length > 1) { const n = Math.max(...views.map(v => v.state.night)); for (const v of views) v.state.night = n; }
  syncTokens();
  return moving;
}
// The cards are lit by the same light as the map: every colour token of the page is set from
// the palette the canvas draws with this frame, so a card and the sea never change out of
// step. (CSSOM only: the page has no inline style, and its CSP allows none.) Marks that are
// drawn once into the cards (the legend's, the panel's) are drawn again as the inks cross.
const tokens = { key: "", set: new Set(), side: 0 };
function syncTokens() {
  const st = app.state, P = palette(st.theme, st.night), key = st.theme + "|" + P.night;
  if (key === tokens.key) return;
  tokens.key = key;
  const s = document.documentElement.style;
  if (P.night === 0) { for (const k of tokens.set) s.removeProperty("--" + k); tokens.set.clear(); }
  else for (const k in P) {
    const v = P[k];
    if (Array.isArray(v)) { s.setProperty("--" + k, U.css(v)); tokens.set.add(k); }
  }
  const side = P.night >= 0.5 ? 1 : 0;
  if (side !== tokens.side) {
    tokens.side = side;
    for (const v of views) v.state.nightSide = side;
    if (app.M) { renderLegend(); const p = $("panel"); if (!p.hidden) { const sc = p.scrollTop; showPanel(app, app.state.sel || app.state.focus); p.scrollTop = sc; } }
  }
}
// Where the script of a full frame takes more than 14 ms (most of a frame at 60 Hz), one
// is not drawn again for every step of a wheel or a drag: the last frame's picture moves
// under the hand, and the map is drawn crisply 120 ms after the hand rests. One slow frame
// is not a slow page (the frame that lays out the names of a new zoom step takes 10 to
// 40 ms, once): it takes three in a row, or three frames running that came late though
// they were asked for in time (a notch of a mouse wheel every 80 ms is not a late frame),
// before a stretched picture stands in for the map. A map of a thousand notes drawn whole
// takes 8 to 10 ms and is drawn afresh at every step.
const HAND = { at: -1e9, timer: 0, slow: 0, took: [0, 0, 0], gap: 0 };
function byHand() {
  HAND.at = performance.now();
  clearTimeout(HAND.timer);
  HAND.timer = setTimeout(request, 130);
}
function paint(now) {
  now = now || performance.now();
  const moving = now - HAND.at < 120 && !anim && !app.still;
  if (moving && frame.last) { const gap = now - frame.lastPaint, idle = (frame.asked || 0) - frame.lastPaint > 17; HAND.gap = gap > 24 && gap < 200 && !idle ? HAND.gap + 1 : 0; }
  else if (!moving) HAND.gap = 0;
  frame.lastPaint = now;
  // (and a picture is carried under the hand for a fifth of a second at most: then a crisp one)
  const reuse = moving && (HAND.slow > 14 || HAND.gap >= 3) && now - (HAND.full || 0) < 200 && views.every(v => v.pane.canReuse());
  for (const v of views) {
    if (reuse) { v.pane.drawMoved(); continue; }
    v.strip.beginFrame();
    v.pane.draw(now);
    v.strip.endFrame();
    v.strip.draw();
  }
  if (!reuse) {
    HAND.took.shift(); HAND.took.push(Math.max(...views.map(v => v.pane.stats.ms || 0)));
    HAND.slow = Math.min(...HAND.took);
    HAND.full = now;
    // the names of the next zoom steps are laid out while the page rests, not in the frame that needs them
    if (!moving && !anim && !app.still && !app.clock.fixed) { clearTimeout(HAND.warm); HAND.warm = setTimeout(warmLayouts, 90); }
  }
  drawMini();
  const t = app.clock.now();
  updateTicker(t); updateSaid(t); updateMirror(t);
}

function warmLayouts() {
  if (anim || performance.now() - HAND.at < 300) return;
  for (const v of views) {
    const p = v.pane, b = p.bucket();
    for (const nb of [b + 1, b - 1, b + 2, b - 2]) {
      if (p.layouts.has(p.layoutKey(nb).key)) continue;
      p.layout(nb);
      HAND.warm = setTimeout(warmLayouts, 30);      // one a turn: the page stays live
      return;
    }
  }
}

// ---- camera ---------------------------------------------------------------------------------
// The map cannot be lost: the middle of the view stays over the map's own extent, however
// far a drag, the arrows or the overview would take it.
function clampCam(c) {
  c = c || app.cam;
  const p = app.pane, M = app.M;
  if (!M) return c;
  const f = p.free(), e = M.extent, ox = ((f.l + f.r) / 2 - p.W / 2) / c.k, oy = ((f.t + f.b) / 2 - p.H / 2) / c.k;
  c.x = U.clamp(c.x + ox, e[0], e[2]) - ox; c.y = U.clamp(c.y + oy, e[1], e[3]) - oy;
  keepLand(c, f, ox, oy);
  return c;
}
// Nor is the view ever open sea alone: far in, at a corner of the map or between two islands,
// a hand stops with the nearest coast or reef 120 px inside the view. (A view with its middle
// on land, or with any coast in it, is left as it is: at home this does nothing.)
const probe = document.createElement("canvas").getContext("2d");
function keepLand(c, f, ox, oy) {
  const T = app.T, M = app.M;
  if (!T || !T.vaults) return;
  const m = Math.min(120, 0.25 * Math.min(f.w, f.h)), hw = Math.max(1, f.w / 2 - m) / c.k, hh = Math.max(1, f.h / 2 - m) / c.k, cx = c.x + ox, cy = c.y + oy;
  let best = Infinity, bx = 0, by = 0;
  const take = (x, y) => { const d = Math.hypot(Math.max(Math.abs(x - cx) - hw, 0), Math.max(Math.abs(y - cy) - hh, 0)); if (d < best) { best = d; bx = x; by = y; } };
  const boxes = [];
  for (const v of M.vaults) {
    const V = T.vaults.get(v.id);
    if (V) boxes.push({ V, d: Math.hypot(Math.max(V.bbox.x0 - cx - hw, cx - hw - V.bbox.x1, 0), Math.max(V.bbox.y0 - cy - hh, cy - hh - V.bbox.y1, 0)) });
  }
  boxes.sort((a, b) => a.d - b.d);
  for (const { V, d } of boxes) {
    if (d >= best) break;
    const b = V.bbox;
    if (!V.coast.length) { take(U.clamp(cx, b.x0, b.x1), U.clamp(cy, b.y0, b.y1)); continue; }
    if (cx >= b.x0 && cx <= b.x1 && cy >= b.y0 && cy <= b.y1 && probe.isPointInPath(V.path, cx, cy)) return;
    for (const ring of V.coast) for (let i = 0; i < ring.length; i += 2) { take(ring[i], ring[i + 1]); if (best === 0) return; }
  }
  for (const r of M.repos) take(r.x, r.y);
  if (!isFinite(best) || best === 0) return;
  const dx = bx - cx, dy = by - cy;
  c.x += Math.sign(dx) * Math.max(Math.abs(dx) - hw, 0); c.y += Math.sign(dy) * Math.max(Math.abs(dy) - hh, 0);
}
// a short eased move by the keys: the map glides a step, it does not jump
function glide(dx, dy) {
  const from = { x: app.cam.x, y: app.cam.y, k: app.cam.k }, end = clampCam({ x: (anim && anim.glide ? anim.end.x : from.x) + dx, y: (anim && anim.glide ? anim.end.y : from.y) + dy, k: from.k });
  camByHand = true;
  if (app.still || app.reduced) { app.cam.x = end.x; app.cam.y = end.y; anim = null; request(); writeUrlSoon(); return; }
  anim = { t0: performance.now(), dur: 170, glide: true, end, f: t => ({ x: from.x + (end.x - from.x) * t, y: from.y + (end.y - from.y) * t, k: from.k }) };
  request(); writeUrlSoon();
}
function flyTo(target, ms) {
  showTip(null);
  camByHand = false;
  const a = app.cam, W = app.pane.W, rho = 1.35;
  if (app.still || app.reduced || ms === 0 || app.frozenCut) { a.x = target.x; a.y = target.y; a.k = target.k; anim = null; afterMove(); request(); return; }
  const w0 = W / a.k, w1 = W / target.k, dx = target.x - a.x, dy = target.y - a.y, d2 = dx * dx + dy * dy, d1 = Math.sqrt(d2);
  const from = { x: a.x, y: a.y, k: a.k };
  let S, f;
  if (d1 < 1e-6 * w0) {
    S = Math.log(w1 / w0) / rho;
    f = t => ({ x: from.x + t * dx, y: from.y + t * dy, k: W / (w0 * Math.exp(rho * t * S)) });
  } else {
    const b0 = (w1 * w1 - w0 * w0 + rho * rho * rho * rho * d2) / (2 * w0 * rho * rho * d1), b1 = (w1 * w1 - w0 * w0 - rho * rho * rho * rho * d2) / (2 * w1 * rho * rho * d1);
    const r0 = Math.log(Math.sqrt(b0 * b0 + 1) - b0), r1 = Math.log(Math.sqrt(b1 * b1 + 1) - b1);
    S = (r1 - r0) / rho;
    f = t => {
      const s = t * S, c0 = Math.cosh(r0), u = w0 / (rho * rho * d1) * (c0 * Math.tanh(rho * s + r0) - Math.sinh(r0));
      return { x: from.x + u * dx, y: from.y + u * dy, k: W / (w0 * c0 / Math.cosh(rho * s + r0)) };
    };
  }
  if (!isFinite(S) || Math.abs(S) < 1e-4) { a.x = target.x; a.y = target.y; a.k = target.k; anim = null; afterMove(); request(); return; }
  anim = { t0: performance.now(), dur: ms || U.clamp(Math.abs(S) * 520, 380, 1500), f, end: target };
  request();
}
function afterMove() { writeUrl(); }
function atHome() {
  const h = app.pane.home(), c = app.cam;
  return Math.abs(c.k / h.k - 1) < 0.02 && Math.hypot(c.x - h.x, c.y - h.y) * c.k < 12;
}
function zoomAbout(px, py, factor) {
  const p = app.pane, c = app.cam, wx = p.wx(px), wy = p.wy(py);
  const k = U.clamp(c.k * factor, p.kMin(), p.kMax());
  c.x = wx - (px - p.W / 2) / k; c.y = wy - (py - p.H / 2) / k; c.k = k;
  clampCam();
  anim = null; camByHand = true; byHand();
  request(); writeUrlSoon();
}
function viewFor() {
  const st = app.state, p = app.pane;
  if (app.beat && st.plateOff) return beatView(app.beat);       // a beat of the tour keeps its own camera
  if (st.sel && (st.sel.type === "note" || st.sel.type === "line")) return p.viewNote(st.sel.type === "line" ? st.sel.obj.N : st.sel.obj);
  if (st.focus) return st.focus.type === "terr" ? p.viewTerr(st.focus.obj) : st.focus.type === "dist" ? p.viewDist(st.focus.obj) : p.viewVault(st.focus.obj);
  return p.home();
}

// ---- selection and focus --------------------------------------------------------------------
// the same thing in another lens's model, or null when that lens may not read it
function carry(M, t) {
  if (!t || !t.obj) return null;
  const id = t.obj.id;
  const o = t.type === "line" ? M.lines.get(id) : t.type === "note" || t.type === "source" ? M.notes.get(id) : t.type === "terr" ? M.terrBy.get(id) : t.type === "dist" ? M.distBy.get(id)
    : t.type === "vault" ? M.vaultBy.get(id) : t.type === "identity" ? M.avatarBy.get(id) : t.type === "repo" ? M.repoBy.get(id) : M.codeBy.get(id);
  if (!o || (t.type === "note" && o.type !== "note") || (t.type === "source" && o.type !== "source")) return null;
  return { type: t.type, obj: o };
}
// Compare: a thing is selected by id in both panes; a pane that may not read it shows
// nothing there. A place (vault, folder, note) is flown to; a line is marked where it lies.
function compareSelect(thing, from) {
  const place = thing && (thing.type === "vault" || thing.type === "terr" || thing.type === "dist" || thing.type === "note");
  for (const v of views) { v.state.sel = thing && !place ? carry(v.M, thing) : null; v.state.focus = null; v.state.plateOff = true; }
  if (place) {
    const p = (from || app).pane, o = thing.obj;
    flyTo(thing.type === "vault" ? p.viewVault(o) : thing.type === "terr" ? p.viewTerr(o) : thing.type === "dist" ? p.viewDist(o) : p.viewNote(o));
  }
  writeUrl(); request();
}
app.select = function (thing, opts) {
  opts = opts || {};
  const st = app.state;
  if (app.compare) return compareSelect(thing, opts.from);
  if (!thing) return app.clear();
  st.plateOff = false;
  if (thing.type === "terr" || thing.type === "vault" || thing.type === "dist") return app.focus(thing, opts);
  const prevNote = st.sel && st.sel.type === "line" ? st.sel.obj.N : st.sel && st.sel.type === "note" ? st.sel.obj : null;
  st.sel = thing;
  if (thing.type === "note" || thing.type === "line") {
    const n = thing.type === "line" ? thing.obj.N : thing.obj;
    st.focus = n.T ? (n.T.hued && n.D && n.D.name ? { type: "dist", obj: n.D } : n.T.single ? { type: "vault", obj: n.V } : { type: "terr", obj: n.T }) : null;
    if (thing.type === "note") { if (prevNote !== n) st.platePage = 0; st.plateFor = null; }
    else if (st.plateFor !== thing.obj.id) st.plateFor = null;
    afterState();
    const v = app.pane.viewNote(n);
    const near = prevNote === n && Math.abs(app.cam.k / v.k - 1) < 0.35 && Math.hypot(app.cam.x - v.x, app.cam.y - v.y) * app.cam.k < 220;
    if (!opts.stay && !(thing.type === "line" && near)) flyTo(v);
  } else afterState();
  request();
};
app.focus = function (thing, opts) {
  const st = app.state;
  st.sel = null; st.focus = thing; st.plateFor = null;
  afterState();
  if (!(opts && opts.stay)) flyTo(viewFor());
  request();
};
app.clear = function () {
  const st = app.state;
  st.sel = null; st.focus = null;
  afterState();
  flyTo(app.pane.home());
};
app.up = function () {
  const st = app.state, s = st.sel;
  if (app.compare) {
    if (views.some(v => v.state.sel)) return compareSelect(null);
    if (!atHome()) flyTo(app.pane.home());
    return;
  }
  if (st.search && SR.back && s && (s.type === "line" || s.type === "note")) {     // from an answer back to the results, where the camera was
    const cam = SR.back;
    SR.back = null; st.sel = null; st.focus = SR.focus || null; SR.cur = -1;
    afterState(); flyTo(cam);
    return;
  }
  if (s && s.type === "line") return app.select({ type: "note", obj: s.obj.N });
  if (s && s.type === "note") { st.sel = null; afterState(); flyTo(viewFor()); return; }
  if (s) { st.sel = null; afterState(); request(); return; }
  if (st.focus && st.focus.type === "dist") return app.focus({ type: "vault", obj: st.focus.obj.V });
  if (st.focus && st.focus.type === "terr" && !app.M.oneVault) return app.focus({ type: "vault", obj: st.focus.obj.V });
  if (st.focus) return app.clear();
  if (!atHome()) flyTo(app.pane.home());
};
app.closePanel = function () {
  const st = app.state;
  if (st.sel && !(st.sel.type === "note" || st.sel.type === "line")) { st.sel = null; afterState(); request(); return; }
  app.up();
};
app.setHover = function (thing, fromList) {
  const st = app.state, a = st.hover, same = (a && thing && a.type === thing.type && a.obj === thing.obj) || (!a && !thing);
  if (views.length > 1) { for (const v of views) v.state.hover = carry(v.M, thing); request(); return; }
  if (same) return;
  if (a) { const r = rowOf.get(a.obj); if (r) r.classList.remove("hover"); }
  st.hover = thing;
  if (thing && !fromList) { const r = rowOf.get(thing.obj); if (r) r.classList.add("hover"); }
  request();
};
function afterState() {
  const st = app.state;
  showTip(null);
  if ((st.sel || st.focus) && !app.booting) document.body.classList.add("used");      // (the hint has done its work)
  showPanel(app, st.sel || st.focus);
  renderCrumbs(); foldContents(); markContents(); markAnswer(); writeUrl();
  if (app.M) renderLegend();
}

// ---- breadcrumb -----------------------------------------------------------------------------
function trail() {
  const st = app.state, M = app.M, out = [];
  const s = st.sel;
  let note = null, terr = null, vault = null, dist = null;
  if (s && s.type === "line") { out.unshift({ label: U.trim(String(s.obj.body || "").replace(/\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/g, "$1"), 32), full: s.obj.body || "", cat: String(s.obj.cat || "line").replace(/[-_]+/g, " "), thing: s }); note = s.obj.N; }
  else if (s && s.type === "note") note = s.obj;
  else if (s) out.unshift({ label: s.type === "source" ? U.trim(s.obj.title || "", 34) : s.type === "identity" ? s.obj.id : s.type === "repo" ? s.obj.id.split("/").slice(-2).join("/") : s.obj.path, thing: s });
  if (note) { out.unshift({ label: U.trim(note.title || note.note, 34), thing: { type: "note", obj: note } }); terr = note.T; if (terr && terr.hued && note.D && note.D.name) dist = note.D; }
  else if (st.focus && st.focus.type === "dist") { dist = st.focus.obj; terr = dist.T; }
  else if (st.focus && st.focus.type === "terr") terr = st.focus.obj;
  if (dist) out.unshift({ label: folderName(dist.name.split("~").pop()), thing: { type: "dist", obj: dist } });
  else if (st.focus) vault = st.focus.obj;
  if (terr) { if (!terr.single) out.unshift({ label: terr.label, thing: { type: "terr", obj: terr } }); vault = terr.V; }
  if (vault && !(M.oneVault && !vault.sealed && terr && !terr.single)) out.unshift({ label: vault.name, thing: { type: "vault", obj: vault } });
  return out;
}
// the breadcrumb ends where the latest call and the lens chip begin
function fitCrumbs() { document.documentElement.style.setProperty("--tr-w", $("topright").offsetWidth + "px"); }
function renderCrumbs() {
  const box = $("crumbs"), tr = trail(), kids = [];
  if (tr.length) {
    const back = el("button", "back", "‹");
    back.type = "button"; back.setAttribute("aria-label", "Back one level");
    back.addEventListener("click", () => app.up());
    kids.push(back);
  }
  const homeB = el("button", tr.length ? null : "here", "Whole memory");
  homeB.type = "button";
  homeB.addEventListener("click", () => app.clear());
  kids.push(homeB);
  tr.forEach((c, i) => {
    kids.push(el("span", "sep", "›"));
    const b = el("button", i === tr.length - 1 ? "here" : null);
    if (c.cat) b.append(el("span", "cat", c.cat));
    b.append(document.createTextNode(c.label));
    b.type = "button"; b.title = c.full || c.label;
    b.addEventListener("click", () => app.select(c.thing));
    kids.push(b);
  });
  box.replaceChildren(...kids);
  // (where you are comes before the latest call: a deep trail takes the ticker's room)
  document.body.classList.toggle("deep", tr.length >= 2);
  fitCrumbs();
}

// ---- left rail ------------------------------------------------------------------------------
function renderTitle() {
  const M = app.M, S = M.stats;
  $("title").replaceChildren(document.createTextNode("The memory of "), el("em", null, M.org || "this root"));
  const p = $("sentence"), b = t => el("b", null, t);
  p.replaceChildren(b(U.num(S.written)), document.createTextNode(" written " + (S.written === 1 ? "note" : "notes") + " resting on "), b(U.num(S.sources)),
    document.createTextNode(" raw " + (S.sources === 1 ? "source" : "sources") + ". "), b(U.num(S.lines)),
    document.createTextNode(" " + (S.lines === 1 ? "line" : "lines") + ", each signed, dated and tied to its evidence."));
  const chips = [];
  // the three commonest kinds of line, and how many other kinds there are: a chip lights its kind
  for (const [cat, n] of S.catList.slice(0, 3)) {
    if (n < 2) continue;
    const c = el("button", "chip");
    c.type = "button"; c.dataset.cat = cat;
    c.title = "Light the " + U.plural(n, "line") + " of the kind “" + cat.replace(/[-_]+/g, " ") + "”. Click again to clear";
    c.setAttribute("aria-pressed", "false");
    c.append(document.createTextNode(cat.replace(/[-_]+/g, " ") + " "), el("b", null, U.num(n)));
    c.addEventListener("click", ev => { wake(); setQuery(withFacet($("q").value, "cat", parse($("q").value).cat.includes(cat) ? "" : cat)); markChips(); if (ev.detail) c.blur(); });
    chips.push(c);
  }
  if (chips.length) {
    const rest = S.catList.length - chips.length;
    chips.unshift(el("span", "chiplabel", "commonest kinds"));
    if (rest > 0) { const more = el("span", "chiplabel", "+ " + U.plural(rest, "other kind")); more.title = S.catList.slice(chips.length - 1).map(([c, n]) => c.replace(/[-_]+/g, " ") + " " + U.num(n)).join(" · "); chips.push(more); }
  }
  $("chips").replaceChildren(...chips);
  markChips();
  // the key: what each shape on the map is, said for the shapes this map has
  const people = M.avatars.some(a => a.kind !== "agent"), agents = M.avatars.some(a => a.kind === "agent");
  $("key").textContent = "An island is a vault, a coloured region a folder, a disc a note, a mark a line. Neighbouring regions are the most linked."
    + (M.terrs.some(t => !t.hued && t.dists.filter(d => d.name).length > 0 && t.dists.length > 1) ? " A dashed line divides a folder’s sub-folders." : "")
    + (M.repos.length ? " A dotted ring is a code repository." : "")
    + (people && agents ? " A round badge is a person, a diamond an AI agent" : people ? " A round badge is a person" : agents ? " A diamond badge is an AI agent" : "")
    + (M.avatars.length ? (M.avatars.some(a => M.chain.has(a.id)) ? "; the double-ringed one is the reader." : ".") : "")
    + (M.sealed.length ? " A hatched island is sealed to this reader." : "");
  $("map").setAttribute("aria-label", "Map of the memory of " + (M.org || "this root") + ", seen as " + app.lensKey);
  const lc = $("lenschip");
  // (two forms: the short one where the trail is deep, so the chip is never cut mid-word)
  lc.replaceChildren(el("span", "long", "seen as "), el("span", "short", "as "), el("b", null, app.lensKey),
    el("span", "long", " · reads " + M.readable.length + " of " + U.plural(M.vaults.length, "vault")
      + (MODE.debug && app.role ? " · index: " + (app.role.indexer ? "an indexer is running" : "no indexer") : "")),
    el("span", "short", " · reads " + M.readable.length + " of " + M.vaults.length), el("span", "caret", "▾"));
  lc.title = "Seen as " + app.lensKey + ": this lens reads " + M.readable.length + " of " + U.plural(M.vaults.length, "vault") + ". Click to see the memory as someone else";
}
function markChips() {
  const on = new Set(parse($("q").value).cat);
  for (const c of $("chips").querySelectorAll("button.chip")) c.setAttribute("aria-pressed", String(on.has(c.dataset.cat)));
}
// A short word from the page itself, where something asked for cannot be had (a tour on a
// root that has none, a live feed that dropped): said once, and gone on a click or in time.
let noticeTimer = 0;
function notice(text, ms) {
  let n = $("notice");
  if (!n) { n = el("div", "card"); n.id = "notice"; n.setAttribute("role", "status"); n.addEventListener("click", () => { n.hidden = true; }); document.body.append(n); }
  clearTimeout(noticeTimer);
  if (!text) { n.hidden = true; return; }
  n.textContent = text; n.hidden = false;
  if (ms !== 0) noticeTimer = setTimeout(() => { n.hidden = true; }, ms || 9000);
}
// What the page can do beyond the map is offered in the open: Compare (two readers side by
// side) and, where the root has one, the Tour. Lists that run on below their card say so.
function topButtons() {
  const tr = $("topright"), mk = (id, word, key, title, go) => {
    const b = el("button", "topbtn", word);
    b.id = id; b.type = "button"; b.title = title;
    if (key) b.append(el("kbd", null, key));
    b.addEventListener("click", go);
    tr.insertBefore(b, $("lenschip"));
    return b;
  };
  if ((app.roster.lenses || []).length > 1) mk("comparebtn", "Compare", "m", "See the memory as two readers, side by side", () => toggleCompare());
  getJson("/api/beats").then(r => {
    if (!(r.beats || []).length || $("tourbtn")) return;
    mk("tourbtn", "Tour", "", "Four beats, each a real call made through the server", () => { const q = new URLSearchParams(); q.set("tour", "1"); if (Q.get("theme")) q.set("theme", Q.get("theme")); location.search = "?" + q.toString(); });
    fitCrumbs();
  }).catch(() => { /* this root has no tour */ });
}
function scrollHints() {
  for (const id of ["panel", "contentsbody", "results", "caption"]) {
    const box = $(id);
    if (!box) continue;
    const upd = () => {
      const t = id === "results" ? box.querySelector(".resbody") : box;
      if (!t) return;
      let h = null;
      for (const c of t.children) if (c.classList.contains("morehint")) h = c;
      if (!h) { h = el("div", "morehint off"); h.setAttribute("aria-hidden", "true"); h.append(el("span", null, "more ↓")); t.append(h); t.addEventListener("scroll", upd, { passive: true }); }
      else if (t.lastElementChild !== h) t.append(h);
      h.classList.toggle("off", t.scrollHeight - t.clientHeight - t.scrollTop < 28);
    };
    new MutationObserver(upd).observe(box, { childList: true, subtree: id === "results" });
    if (window.ResizeObserver) new ResizeObserver(upd).observe(box);
    upd();
  }
}
function renderContents() {
  const M = app.M, P = palette(app.state.theme, 0), body = $("contentsbody"), kids = [];
  rowOf = new Map();
  const sw = (t) => { const s = el("span", "sw"); s.style.background = U.css(fillOf(P, t)); s.style.borderColor = U.css(inkOf(P, t)); return s; };
  const row = (thing, cls, parts) => {
    const b = el("button", cls);
    b.type = "button";
    b.append(...parts);
    b.addEventListener("click", () => app.select(thing));
    b.addEventListener("mouseenter", () => app.setHover(thing, true));
    b.addEventListener("mouseleave", () => app.setHover(null, true));
    b.addEventListener("focus", () => app.setHover(thing, true));
    b.addEventListener("blur", () => app.setHover(null, true));
    rowOf.set(thing.obj, b);
    return b;
  };
  let folders = 0;
  const full = M.readable.filter(v => v.terrs.length), empty = M.readable.filter(v => !v.terrs.length);
  for (const v of full) {
    const single = v.terrs.length === 1 && v.terrs[0].single;
    if (single) {
      const t = v.terrs[0];
      kids.push(row({ type: "vault", obj: v }, "trow", [sw(t), el("span", "name", v.name), el("span", "counts", U.plural(t.notes, "note") + " · " + U.plural(t.lines, "line")), el("span", "about", t.about || "")]));
      continue;
    }
    kids.push(row({ type: "vault", obj: v }, "vaulthead", [el("span", "name", v.name), el("span", "kind", v.kind + " · " + U.plural(v.terrs.length, "folder"))]));
    for (const t of v.terrs.slice().sort((a, b) => b.notes - a.notes || b.lines - a.lines || (a.id < b.id ? -1 : 1))) {
      folders++;
      kids.push(row({ type: "terr", obj: t }, "trow", [sw(t), el("span", "name", t.label), el("span", "counts", U.plural(t.notes, "note") + " · " + U.plural(t.lines, "line")), el("span", "about", t.about || "")]));
    }
  }
  for (const v of empty) kids.push(row({ type: "vault", obj: v }, "sealedrow", [el("span", "name", v.name), el("span", "counts", "nothing written yet")]));
  if (M.sealed.length) {
    kids.push(el("div", "eyebrow sealedhead", "Sealed to " + app.lensKey));
    for (const v of M.sealed) kids.push(row({ type: "vault", obj: v }, "sealedrow", [el("span", "lock"), el("span", "name", v.name)]));
  }
  body.replaceChildren(...kids);
  app.contentsOrder = [...rowOf.keys()];
  $("contentsmeta").textContent = folders ? U.plural(folders, "folder") + (M.vaults.length > 1 ? " · " + U.plural(M.vaults.length, "vault") : "")
    : U.plural(M.readable.length, "vault") + (M.sealed.length ? " · " + M.sealed.length + " sealed" : "");
}
function foldContents() {
  // (the list of contents stays open beside a folder or a note where the window is tall enough
  // to hold it: it is the way across the map; a short window folds it, and so may the reader)
  const st = app.state, deep = !!(st.sel || st.focus);
  const fold = app.contentsOpen === false ? true : app.contentsOpen === true ? false : deep && window.innerHeight < 720;
  $("contents").hidden = !!st.search || !!app.beat || (app.tour && !$("caption").hidden);
  $("chips").hidden = !!app.beat;
  $("contents").classList.toggle("folded", fold);
  $("contentshead").setAttribute("aria-expanded", String(!fold));
}
function markContents() {
  const st = app.state;
  for (const [obj, r] of rowOf) r.classList.toggle("current", !!(st.focus && st.focus.obj === obj));
}

// ---- legend ---------------------------------------------------------------------------------
function sample(draw) {
  const c = el("canvas");
  c.width = 28; c.height = 28;
  const ctx = c.getContext("2d");
  ctx.scale(2, 2);
  draw(ctx);
  return c;
}
// the legend wraps to a second row on a narrow window; the map's free rectangle follows it
function measureLegend() {
  const h = $("legend").offsetHeight || 28;
  if (h === legendH) return;
  legendH = h;
  document.documentElement.style.setProperty("--legend-h", h + "px");
  if (app.pane && app.pane.M) app.pane.resize();
}
function renderLegend() {
  const M = app.M, st = app.state, P = palette(st.theme, st.nightSide || 0), css = U.css, kids = [];
  const now = parse($("q").value);
  // The counts are of what is in view: the answers of a search, the open note, the folder or
  // vault in focus, else the whole memory. The first word says which.
  const sc = st.sel && st.sel.type === "line" ? st.sel.obj.N : st.sel && st.sel.type === "note" ? st.sel.obj : null;
  const fo = st.focus && (st.focus.type === "terr" || st.focus.type === "vault") ? st.focus.obj : null;
  let S = M.stats, scope = "all " + U.plural(M.lines.size, "line");
  const count = (lines, word) => {
    const s = { kind: { human: 0, ai: 0, mixed: 0 }, prov: { stated: 0, inferred: 0, hunch: 0 }, superseded: 0, anchored: 0, authors: new Map() };
    let n = 0;
    for (const l of lines) { n++; s.kind[l.kind] = (s.kind[l.kind] || 0) + 1; s.prov[l.prov] = (s.prov[l.prov] || 0) + 1; if (l.superseded) s.superseded++; if (l.anchored) s.anchored++; s.authors.set(l.actor, (s.authors.get(l.actor) || 0) + 1); }
    s.authorList = [...s.authors].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
    S = s; scope = word(n);
  };
  if (st.search && !st.search.q.empty) count(st.search.hits.map(h => h.l), n => U.plural(n, "answer"));
  else if (sc && sc.L) count(sc.L, n => "this note’s " + U.plural(n, "line"));
  else if (fo) count(function* () { for (const n of fo.written) yield* n.L; }(), n => U.plural(n, "line") + " in " + U.trim(fo.label || fo.name || "", 22));
  kids.push(el("span", "w scope", scope));
  const item = (canvas, word, n, title, facet) => {
    const on = facet && now[facet[0]].includes(facet[1]);
    const s = el(facet ? "button" : "span", "lg" + (on ? " on" : ""));
    if (canvas) s.append(canvas);
    s.append(el("span", null, word));
    if (n !== null) s.append(el("b", null, U.num(n)));
    s.title = (title ? title + ". " : "") + (facet ? (on ? "Click to clear " : "Click to search ") + facet.join(":") : "");
    if (facet) { s.type = "button"; s.setAttribute("aria-pressed", String(!!on)); s.addEventListener("click", () => { wake(); setQuery(withFacet($("q").value, facet[0], on ? "" : facet[1])); renderLegend(); }); }
    return s;
  };
  const bar = () => el("span", "bar");
  const g = (line, col) => sample(ctx => drawGlyph(ctx, 7, 7, line.anchored ? 3 : 4.2, line, css(col), css(P.panel), 0));
  const mode = st.color, neutral = P.muted;
  if (mode === "author") {
    for (const [id, n] of S.authorList.slice(0, 8)) {
      const kind = id.startsWith("person:") ? "human" : "ai";
      kids.push(item(g({ kind, prov: "stated" }, P[M.authorSlot.get(id)]), id, n, null, ["by", id.toLowerCase()]));
    }
    if (S.authorList.length > 8) kids.push(el("span", "lg", "+" + (S.authorList.length - 8) + " more"));
  } else {
    const kc = k => mode === "kind" ? P[k] : neutral;
    kids.push(item(g({ kind: "human", prov: "stated" }, kc("human")), "a person", S.kind.human || 0, "circle: written by a person", ["is", "human"]));
    kids.push(item(g({ kind: "ai", prov: "stated" }, kc("ai")), "an AI", S.kind.ai || 0, "diamond: written by an AI", ["is", "ai"]));
    kids.push(item(g({ kind: "mixed", prov: "stated" }, kc("mixed")), "an AI for a person", S.kind.mixed || 0, "hexagon: written by an AI acting for a person", ["is", "mixed"]));
  }
  kids.push(bar());
  const pc = p => mode === "certainty" ? (p === "stated" ? P.text : p === "inferred" ? P.ai : P.hunch) : neutral;
  kids.push(item(g({ kind: "human", prov: "stated" }, pc("stated")), "stated", S.prov.stated || 0, "solid: stated outright", ["prov", "stated"]));
  kids.push(item(g({ kind: "human", prov: "inferred" }, pc("inferred")), "inferred", S.prov.inferred || 0, "ring with a core: inferred", ["prov", "inferred"]));
  kids.push(item(g({ kind: "human", prov: "hunch" }, pc("hunch")), "hunch", S.prov.hunch || 0, "dashed ring: a hunch", ["prov", "hunch"]));
  kids.push(bar());
  kids.push(item(g({ kind: "human", prov: "stated", superseded: true }, P.superseded), "superseded", S.superseded, "struck: replaced by a later line", ["is", "superseded"]));
  kids.push(item(g({ kind: "human", prov: "stated", anchored: true }, P.anchor), "code anchor", S.anchored, "bracket corners: anchored to code", ["is", "anchored"]));
  // a chosen line draws its ties: the legend says which stroke is which
  if (st.sel && st.sel.type === "line") {
    const ev = css(P.evidence), an = css(P.anchor);
    kids.push(item(sample(ctx => { ctx.beginPath(); ctx.moveTo(1, 10); ctx.quadraticCurveTo(7, 0, 13, 7); ctx.strokeStyle = ev; ctx.lineWidth = 1.4; ctx.stroke(); }), "rests on · had read", null, "a thread from the chosen line to a source it cites on the Record (rests on) or to something its writer had read (had read)"));
    if ((st.sel.obj.anc || []).length) kids.push(item(sample(ctx => { ctx.beginPath(); ctx.moveTo(1, 7); ctx.lineTo(13, 7); ctx.strokeStyle = an; ctx.lineWidth = 1.6; ctx.setLineDash([1.5, 3]); ctx.stroke(); }), "anchored to code", null, "a dotted tie from the chosen line to the code it is anchored to; dashed where that code has changed since"));
  }
  kids.push(bar());
  const modes = el("span", "modes");
  modes.append(el("span", "w", "colour by"));
  // (what the colour of a mark tells: a person or an AI, which identity, or how sure)
  for (const [m, word, says] of [["kind", "Writer type", "a person, an AI, or an AI acting for a person"], ["author", "Author", "one colour for each identity that wrote"], ["certainty", "Certainty", "stated, inferred or a hunch"]]) {
    const b = el("button", "mode", word);
    b.type = "button"; b.title = "Colour the marks by " + word.toLowerCase() + ": " + says + " (c)";
    b.setAttribute("aria-pressed", String(mode === m));
    b.addEventListener("click", () => setColor(m));
    modes.append(b);
  }
  kids.push(modes);
  // what a search adds to the map, said while it is on
  if (st.search && !st.search.q.empty) {
    const gold = css(P.gold), dark = css(U.mix(P.bg, [0, 0, 0], 0.7));
    const lit = sample(ctx => { ctx.beginPath(); ctx.arc(7, 7, 4.6, 0, Math.PI * 2); ctx.fillStyle = gold; ctx.fill(); ctx.beginPath(); ctx.arc(7, 7, 2, 0, Math.PI * 2); ctx.fillStyle = "#fff"; ctx.fill(); });
    const num = sample(ctx => { ctx.beginPath(); ctx.arc(7, 7, 6.5, 0, Math.PI * 2); ctx.fillStyle = gold; ctx.fill(); ctx.font = "700 8.5px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = dark; ctx.fillText("1", 7, 7.5); });
    const words = item(null, "gold words by a name: lines matching there", null, "the gold words under a place's name, or beside it, say how many of its lines answer");
    words.classList.add("goldw");
    const extra = [el("span", "w scope", "search"), item(lit, "an answer, lit in gold", null, "night: every line that answers is lit in gold; the rest of the map is dimmed"),
      item(num, "the best nine, in order", null, "a numbered disc is an answer's rank: the numbers match the list of answers"), words, bar()];
    kids.unshift(...extra);
  }
  // nothing that counts nothing: a mark with no line in view is left out
  const keep = kids.filter(k => !(k.classList && k.classList.contains("lg") && k.querySelector("b") && k.querySelector("b").textContent === "0" && !k.classList.contains("on")));
  const tidy = keep.filter((k, i) => !(k.className === "bar" && (i === 0 || keep[i - 1].className === "bar" || /scope/.test(keep[i - 1].className || ""))));
  const lg = $("legend");
  lg.replaceChildren(...tidy);
  // In a narrow window the row gives up its last marks, one at a time, before it would cut the
  // switch for what colour means; a mark given up is still in every card that counts it.
  // (the row wraps to a second line before it gives anything up; what it then gives up is counted: "+2 more")
  let dropped = 0, moreEl = null;
  for (let guard = 0; guard < 14 && (lg.scrollHeight > lg.clientHeight + 1 || lg.scrollWidth > lg.clientWidth + 1); guard++) {
    const spare = [...lg.children].filter(k => k.classList.contains("lg") && !k.classList.contains("on") && k !== moreEl);
    if (!spare.length) break;
    const last = spare[spare.length - 1];
    if (!moreEl) { moreEl = el("span", "lg more"); last.replaceWith(moreEl); } else last.remove();
    dropped++; moreEl.textContent = "+" + dropped + " more";
    moreEl.title = "Marks left out of this row for want of room; every card that counts them still does";
  }
  measureLegend();
}
function setColor(m) {
  for (const v of views) v.state.color = m;
  renderLegend(); showPanel(app, app.state.sel || app.state.focus); writeUrl(); request();
}
function setTheme(t, keep) {
  app.state.theme = t === "dusk" ? "dusk" : "paper";
  for (const v of views) v.state.theme = app.state.theme;
  document.documentElement.dataset.theme = app.state.theme;
  if (keep) { try { localStorage.setItem(THEME_KEY, app.state.theme); } catch (e) { /* private mode */ } }
  if (app.M) { renderContents(); foldContents(); markContents(); renderLegend(); showPanel(app, app.state.sel || app.state.focus); for (const v of views) v.strip.key = ""; writeUrl(); request(); }
}
// ---- search: the ask box ---------------------------------------------------------------------
// Typing matches at once, in the page (search.js). Enter asks the server through
// /api/query as the lens: a real call, drawn as a flow in gold from the lens's own
// harbour; the list then takes the server's order. ?q= never asks the server.
const SR = { cur: -1, back: null, focus: null, server: null, timer: 0, follow: 0, stepped: false };
let askTimer = 0;
function ask(q, now) {
  $("qclear").hidden = !String(q || "").trim();
  clearTimeout(askTimer);
  if (now) applySearch(q); else askTimer = setTimeout(() => applySearch(q), 60);
}
function setQuery(q) { $("q").value = q; ask(q, true); }
function hitInView(res) {
  const p = app.pane, f = p.free();
  return res.hits.slice(0, 60).some(h => { const x = p.sx(h.l.x), y = p.sy(h.l.y); return x > f.l && x < f.r && y > f.t && y < f.b; });
}
function applySearch(q) {
  const st = app.state, P = parse(q), box = $("results");
  SR.cur = -1; SR.stepped = false;
  for (const v of views.slice(1)) v.state.search = P.empty ? null : run(v.M, P);
  if (P.empty) {
    if (!st.search) return;
    st.search = null; SR.back = null; SR.server = null;
    compareWords();
    box.hidden = true; box.replaceChildren();
    foldContents(); writeUrl(); request();
    return;
  }
  const t0 = performance.now();
  let res = run(app.M, P);
  if (SR.server && SR.server.text === P.text) res = serverOrder(app.M, res, SR.server.hits); else SR.server = null;
  st.search = res;
  renderResults(app, res, box, {
    answer: i => goAnswer(i),
    hover: t => app.setHover(t, true),
    within: t => { setQuery(withFacet($("q").value, "in", slug(t.single ? t.V.id : t.name))); if (!app.state.sel) app.focus({ type: t.single ? "vault" : "terr", obj: t.single ? t.V : t }); },
    name: n => app.select({ type: n.type, obj: n }),
  });
  box.hidden = false;
  res.ms = performance.now() - t0;
  compareWords();
  foldContents(); markAnswer(); writeUrl(); request();
  // nothing lit in view: show the whole memory
  if (!app.compare && !st.sel && res.hits.length && !hitInView(res)) { st.focus = null; afterState(); flyTo(app.pane.home()); }
}
function markAnswer() {
  const res = app.state.search;
  if (!res || !res.rows) return;
  const sel = app.state.sel && app.state.sel.type === "line" ? app.state.sel.obj : null;
  for (const [i, row] of res.rows) row.classList.toggle("current", i === SR.cur || (sel !== null && res.hits[i].l === sel));
}
// fly to answer i: the plate opens on its note with the line selected; the other hits stay gold
function goAnswer(i) {
  const res = app.state.search;
  if (!res || i < 0 || i >= res.hits.length) return;
  SR.cur = i;
  if (!SR.back) { SR.back = { x: app.cam.x, y: app.cam.y, k: app.cam.k }; SR.focus = app.state.focus; }
  const row = res.ensure(i);
  app.select({ type: "line", obj: res.hits[i].l });
  if (row && row.scrollIntoView && !app.frozenCut) row.scrollIntoView({ block: "nearest" });
}
// arrows move through the answers; the map follows once the hand rests
function stepAnswer(d) {
  const res = app.state.search;
  if (!res || !res.hits.length) return;
  SR.cur = U.clamp(SR.cur + d, 0, res.hits.length - 1); SR.stepped = true;
  const row = res.ensure(SR.cur);
  markAnswer();
  if (row && row.scrollIntoView) row.scrollIntoView({ block: "nearest" });
  clearTimeout(SR.follow);
  SR.follow = setTimeout(() => goAnswer(SR.cur), 120);
}
async function askServer() {
  const st = app.state, res = st.search;
  if (!res || !res.q.text) return;                  // facets alone say nothing the server could rank
  const text = res.q.text;
  wake();
  res.mode = "asking";
  const lab = $("results").querySelector(".resmode");
  if (lab) lab.textContent = "asking the server…";
  try {
    // Compare asks as each pane's lens; each call is drawn in its own pane
    const rs = await Promise.all(views.map(v => postJson("/api/query", { lens: v.lensKey, tool: "search", args: { query: text, limit: 50 } }).catch(() => null)));
    rs.forEach((r, i) => { if (r && r.flow) onFlow(r.flow, undefined, { pane: i }); });
    SR.server = rs[0] ? { text, hits: (rs[0].result && rs[0].result.hits) || [] } : null;
  } catch (e) { SR.server = null; }
  if (st.search && st.search.q.text === text) { const keep = app.state.sel; applySearch($("q").value); if (keep) markAnswer(); }
}

// ---- live calls: flows, the ticker, the call log, the ask-box mirror ------------------------
const seen = new Set(), LOG = [];
let tickerKey = "", mirrorKey = null, logOpen = false, logSeq = 0, tickerOld = 0;
function clockTime(iso) {
  const d = iso ? new Date(iso) : new Date();
  return isNaN(d) ? "" : [d.getHours(), d.getMinutes(), d.getSeconds()].map(n => String(n).padStart(2, "0")).join(":");
}
function onFlow(ev, t0, o) {
  o = o || {};
  const key = ev.session + ":" + ev.seq + (o.pane ? "@" + o.pane : "");
  if (!o.again) { if (seen.has(key)) return null; seen.add(key); }
  const t = t0 !== undefined ? t0 : app.clock.now(), pane = o.pane || 0;
  if (o.scripted) ev = Object.assign({}, ev, { scripted: true });
  const f = app.flows.add(pane, ev, t);
  if (!f) return null;
  const who = ev.chain && ev.chain[ev.chain.length - 1];
  if (who) app.calls.set(who, (app.calls.get(who) || 0) + 1);
  LOG.push({ at: t, pane, time: clockTime(ev.t), who: ev.chain ? callerWords(ev.chain) : "a session this lens may not see into",
             what: ev.type === "start_failed" ? "START" : ev.args ? argSummary(ev.tool, ev.args) : String(ev.tool || "call").toUpperCase().replace(/_/g, " "),
             result: resultWords(ev, (views[pane] || app).M), bad: ev.type === "start_failed" || ev.ok === false, mine: f.mine, n: ++logSeq,
             chain: ev.chain || null, refused: ev.type === "start_failed", first: firstServed(ev, (views[pane] || app).M),
             msg: ev.type === "start_failed" && ev.message ? String(ev.message).replace(/^exograph:\s*/, "").replace(/^cannot start [^:]+:[^:]+:\s*/, "") : "" });
  // (the log keeps its last 200 rows and the page forgets older event keys: n only ever grows,
  // so the ticker goes on changing after the 200th call)
  if (LOG.length > 200) LOG.splice(0, LOG.length - 200);
  if (seen.size > 4000) { let drop = seen.size - 2000; for (const k of seen) { if (drop-- <= 0) break; seen.delete(k); } }
  request();
  return f;
}
// The first line a call was served, in the words this pane's own lens already holds (the
// graph it was given): nothing is read from the call itself.
function firstServed(ev, M) {
  for (const x of ev.touched || []) {
    if (x.id[0] !== "l" || x.new) continue;
    const l = M && M.lines.get(x.id);
    if (l && l.body) return U.trim(String(l.body).replace(/\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/g, "$1"), 84);
  }
  return "";
}
// In a beat, what each pane asked and was served is written once, docked under the pane's
// chip: the question, the answer's first line, and a refusal in the server's words. Nothing
// of it floats over the map.
let saidKey = "";
function updateSaid(t) {
  const on = !!app.beat;
  let key = on ? "" : "off";
  const per = [];
  if (on) views.forEach((v, i) => {
    let ask = null, bad = null;
    for (const r of LOG) { if (r.pane !== i || r.at > t + 0.001) continue; if (r.refused) bad = r; else if (!ask || r.at >= ask.at) ask = r; }
    // (a line whose writing is being replayed says so here, not on a plate over the map)
    let grown = null;
    for (const f of app.flows.list) if (f.kind === "regrow" && f.pane === i && t >= f.t0 + 0.9 && t < f.t0 + f.dur - 1 && v.M.lines.has(f.lineId)) grown = f;
    per.push([ask, bad, grown]); key += (ask ? ask.n : "-") + "," + (bad ? bad.n : "-") + "," + (grown ? grown.n : "-") + ";";
  });
  if (key === saidKey) return;
  saidKey = key;
  for (let i = 0; i < 2; i++) {
    const box = $("said" + i), pr = per[i];
    if (!pr || (!pr[0] && !pr[1] && !pr[2])) { box.hidden = true; continue; }
    const [ask, bad, grown] = pr, kids = [];
    // every row has its word at the left and what it says beside it, in one column
    const row = (cls, tag, ...parts) => { const r = el("div", "row" + (cls ? " " + cls : "")), w = el("span", "what"); w.append(...parts.filter(Boolean)); r.append(el("span", "tag", tag), w); r.title = w.textContent; kids.push(r); };
    if (ask) {
      const lens = views[i].M.lens.chain || [views[i].lensKey], other = ask.chain && ask.chain.join(">") !== lens.join(">");
      row("", "asked", el("b", null, ask.what), other ? el("span", "mono", "  as " + ask.chain.join(" › ")) : "");
      row(ask.bad ? "bad" : "", "served", el("b", null, ask.result), ask.first ? el("span", "q", "  1  “" + ask.first + "”") : "");
    }
    if (bad) row("bad", "refused", el("b", "mono", (bad.chain || []).join(" › ")), bad.msg ? el("span", null, "  " + bad.msg) : "");
    if (grown) {
      const M = views[i].M, l = M.lines.get(grown.lineId), read = (M.out.get(grown.lineId) || []).filter(e => e.k === "ev").length;
      row("wrap", "replayed", el("b", null, String(grown.caption || "replayed: how this line was written").replace(/^replayed:\s*/, "")),
        el("span", null, " · " + (PROV_WORD[l.prov] || l.prov || "stated") + ", by " + callerWords(l.chain && l.chain.length ? l.chain : [l.actor]) + " · its writer had read " + U.plural(read, "thing") + " this reader may see"));
    }
    box.replaceChildren(...kids);
    box.classList.toggle("nochip", $("chip" + i).hidden);
    box.hidden = false;
  }
}
// the latest call as one capsule: what was asked, what came back (counts only), when
function updateTicker(t) {
  let row = null;
  for (const r of LOG) if (r.at <= t + 0.001 && (!row || r.at >= row.at)) row = r;
  const key = row ? String(row.n) : "";
  if (key === tickerKey) return;
  tickerKey = key;
  const b = $("ticker");
  if (!row) { b.hidden = true; return; }
  // (a call long past is still the last call, but it steps back: the ticker is not news for ever)
  b.classList.remove("old"); clearTimeout(tickerOld);
  if (!app.clock.fixed) tickerOld = setTimeout(() => b.classList.add("old"), 20000);
  const dot = el("i", "dot" + (row.bad ? " bad" : row.mine ? " mine" : ""));
  b.replaceChildren(dot, el("b", null, row.what), el("span", row.bad ? "bad" : null, " · " + row.result));
  b.title = row.what + " · " + row.result + (row.time ? " · " + row.time : "") + ". Click, or press l, for the log of calls";
  b.hidden = false;
  $("topright").classList.toggle("left", views.length > 1 && row.pane === 0);
  fitCrumbs();
  if (logOpen) renderLog();
}
function renderLog() {
  const t = app.clock.now(), rows = LOG.filter(r => r.at <= t + 0.001).slice(-50).reverse(), kids = [];
  const head = el("div", "loghead");
  head.append(el("span", "eyebrow", "Calls seen by this page"), el("span", "meta", rows.length ? "newest first · places and counts, never line text" : ""));
  kids.push(head);
  if (!rows.length) kids.push(el("p", "meta", "No calls yet. Ask from the box, or run a session on this root through demo/viz/tap.py."));
  const tb = el("table", "log");
  for (const r of rows) {
    const tr = el("tr", r.bad ? "bad" : null);
    tr.append(el("td", "t", r.time), el("td", "who mono", r.who), el("td", "what", r.what), el("td", "res", r.result));
    tb.append(tr);
  }
  if (rows.length) kids.push(tb);
  $("calllog").replaceChildren(...kids);
}
function toggleLog(on) {
  logOpen = on === undefined ? !logOpen : !!on;
  $("calllog").hidden = !logOpen;
  $("ticker").setAttribute("aria-expanded", String(logOpen));
  if (logOpen) { renderLog(); $("ticker").hidden = false; if (!LOG.length) $("ticker").replaceChildren(el("b", null, "CALLS"), el("span", null, " · none yet")); }
  else tickerKey = "~";
}
// while the box is empty and idle it mirrors what a session is asking
function updateMirror(t) {
  const q = $("q"), m = !q.value && document.activeElement !== q ? app.flows.mirror(0, t) : null, key = m ? m.key : null;
  if (key === mirrorKey) return;
  mirrorKey = key;
  const box = $("mirror");
  $("ask").classList.toggle("mirroring", !!m);
  if (!m) { box.hidden = true; return; }
  box.replaceChildren(el("span", "mq", m.text), el("span", "mw", m.who));
  box.hidden = false;
}

// ---- the Record, opened and closed -----------------------------------------------------------
function setRail(open) {
  app.rail = !!open;
  document.body.classList.toggle("rail-open", app.rail);
  recordH = app.rail ? 240 : 58;
  app.strip.setOpen(app.rail);
  if (!app.M) return;
  const home = atHome();
  app.strip.resize(); app.pane.resize();
  if (home || !camByHand) { const v = viewFor(); if (app.booting || app.frozenCut) { app.cam.x = v.x; app.cam.y = v.y; app.cam.k = v.k; } else flyTo(v); }
  writeUrl(); request();
}

// ---- a recorded session, played back -----------------------------------------------------------
async function loadReplay(session) {
  const d = await getJson("/api/replay?session=" + encodeURIComponent(session) + "&lens=" + encodeURIComponent(app.lensKey));
  let t = (app.clock.fixed ? 0 : app.clock.now()) + 0.3;
  for (const ev of d.events || []) {
    if (ev.type !== "call" && ev.type !== "start_failed") continue;
    onFlow(ev, t, { again: true });
    t += ev.tool === "note_append" ? 2.5 : 1.8;
  }
}

// ---- a beat of the tour ------------------------------------------------------------------------
// tour.json gives the lenses, the camera and when each call starts; the calls are real
// read-only tool calls made through the server as the beat's identities. With ?at= every
// call is made first and each flow is given its scripted start, so the moment is exact.
function fitThings(ids, pad) {
  const M = app.M, T = app.T;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  const box = (x, y, r) => { x0 = Math.min(x0, x - r); x1 = Math.max(x1, x + r); y0 = Math.min(y0, y - r); y1 = Math.max(y1, y + r); };
  for (const id of ids) {
    const v = M.vaultBy.get(id), a = M.avatarBy.get(id), c = M.codeBy.get(id);
    if (v) { const b = T.vaults.get(v.id).bbox; x0 = Math.min(x0, b.x0); x1 = Math.max(x1, b.x1); y0 = Math.min(y0, b.y0); y1 = Math.max(y1, b.y1); }
    else if (a) { const V = T.vaults.get(a.slot), h = V && V.harbour.get(a.id); if (h) { box(h.x, h.y, 40); box(h.x - 110, h.y, 1); box(h.x + 110, h.y, 1); }; }
    else if (c) box(c.x, c.y, 30);
  }
  return x0 < x1 ? app.pane.fit({ x0, y0, x1, y1 }, Math.max(0.02, ((pad || 1.15) - 1) / 2), null, app.pane.kMax()) : app.pane.home();
}
function beatView(b) { return b.camera && b.camera.fit ? fitThings(b.camera.fit, b.camera.pad) : app.pane.home(); }
function beatCamera(b, cut) {
  const v = beatView(b);
  camByHand = false;
  if (cut) { anim = null; app.cam.x = v.x; app.cam.y = v.y; app.cam.k = v.k; } else flyTo(v);
}
const lineKey = s => "l|" + s.vault + "|" + s.note + "|" + s.line;
// what a beat does, as jobs in time order: {at, run}
function beatJobs(b, start) {
  const jobs = [];
  for (const c of b.calls || []) {
    const pane = c.pane || 0;
    if (pane >= views.length) continue;
    jobs.push({ at: c.at, run: async () => {
      const r = await postJson("/api/query", { lens: views[pane].lensKey, chain: (c.for || []).concat([c.as]).join(">"), tool: c.tool, args: c.args });
      if (r.flow) onFlow(r.flow, start(c.at), { pane, scripted: true, again: true });
    } });
  }
  for (const s of b.select || []) jobs.push({ at: s.at, run: () => {
    for (const i of s.panes || [0]) {
      const v = views[i], l = v && v.M.lines.get(lineKey(s));
      if (!l) continue;
      v.state.sel = { type: "line", obj: l }; v.state.focus = null; v.state.platePage = 0; v.state.plateFor = null;
      if (i === 0) { afterState(); beatCamera(b, app.clock.fixed); }     // the panel took room: fit the beat's things again
    }
  } });
  return jobs.sort((x, y) => x.at - y.at);
}
// the page never writes: a trigger replays how an existing line was written, from its evidence
function regrow(tr, t) {
  const r = tr.live || {};
  if (!r.line) return;
  views.forEach((v, i) => { if (v.M.lines.has(lineKey(r))) app.flows.addRegrow(i, lineKey(r), t, r.caption); });
}
let beatTok = 0;
async function runBeat(b) {
  const tok = ++beatTok, fixed = app.clock.fixed, t0 = fixed ? 0 : app.clock.now() + 0.2, T = fixed ? app.clock.t : Infinity;
  app.flows.clear(); LOG.length = 0; seen.clear(); tickerKey = "~";
  for (const v of views) v.state.plateOff = true;        // the beat keeps its camera; a selected line is marked in place
  beatCamera(b, true);
  const later = (at, fn) => fixed ? (at <= T ? fn() : null) : new Promise(res => setTimeout(async () => {
    if (tok === beatTok) { try { await fn(); } catch (e) { /* the beat goes on */ } request(); }
    res();
  }, (at + 0.2) * 1000));
  const jobs = beatJobs(b, at => fixed ? t0 + at : app.clock.now()).map(j => later(j.at, j.run));
  for (const tr of b.triggers || []) jobs.push(later(tr.at, () => regrow(tr, fixed ? t0 + tr.at : app.clock.now())));
  await Promise.all(jobs);
}

// ---- the bar across the top of two panes: a beat's words, or Compare's --------------------------
function barBox() { return $(app.split ? "beatbar" : "caption"); }
// The tour's control: where you are (2 / 4, a dot per beat), the way back and on with their
// keys, and the way out. It is in the bar of every beat, however the beat was opened.
function leaveTour() { const q = new URLSearchParams(); if (Q.get("theme")) q.set("theme", Q.get("theme")); location.search = q.toString() ? "?" + q.toString() : ""; }
function tourNav(cur) {
  const nav = el("div", "tournav"), beats = app.beats || [], at = beats.indexOf(cur);
  const step = (label, key, j, cls, before) => {
    const bt = el("button", "step " + cls), k = el("kbd", null, key);
    bt.type = "button"; bt.disabled = !beats[j];
    bt.title = beats[j] ? beats[j].title || "" : "";
    if (before) bt.append(k, document.createTextNode(label)); else bt.append(document.createTextNode(label), k);
    bt.addEventListener("click", () => playBeat(j));
    return bt;
  };
  const dots = el("div", "dots");
  beats.forEach((b, i) => {
    const bt = el("button", "dot", String(i + 1));
    bt.type = "button"; bt.title = b.title || ""; bt.setAttribute("aria-pressed", String(b === cur));
    bt.setAttribute("aria-label", "Beat " + (i + 1) + ": " + (b.title || ""));
    bt.addEventListener("click", () => playBeat(i));
    dots.append(bt);
  });
  const x = el("button", "leave");
  x.type = "button"; x.title = "Leave the tour and return to the map";
  x.append(document.createTextNode("Exit"), el("kbd", null, "Esc"));
  x.addEventListener("click", leaveTour);
  nav.append(step("Back", "←", at - 1, "prev", true), dots, el("span", "count", (at + 1) + " / " + beats.length), step("Next", "→", at + 1, "next", false), x);
  return nav;
}
// What a beat draws that the map at rest does not: the legend's own grammar, a few marks
// at a time. tour.json names them; each is a shape made of CSS, in the colour it is drawn in.
const BEAT_MARKS = {
  served: ["ring c-signal", "a line the call was served"],
  ranked: ["num c-signal", "the order it was served in"],
  refused: ["dash c-error", "a chain the server refused"],
  sealed: ["hatch", "a vault this reader cannot open"],
  superseded: ["strike", "a line that was replaced"],
  thread: ["rule c-evidence", "what a line rests on"],
  source: ["sq", "a raw source, on the Record"],
  written: ["ring grow c-signal", "a line as it was written"],
  anchor: ["dots c-anchor", "a line tied to code"],
  changed: ["dash c-changed", "the code has changed since"],
  commit: ["diamond c-code", "a commit that touched the file"],
  night: ["moon", "night: only what was served is lit"],
};
function beatLegend(b) {
  const box = el("div", "beatmarks");
  box.setAttribute("aria-label", "What this beat draws");
  for (const name of ["night"].concat(b.marks || [])) {
    const m = BEAT_MARKS[name];
    if (!m) continue;
    const it = el("span", "bm"), sw = el("i", "sw " + m[0]);
    if (m[0].startsWith("num")) sw.textContent = "1";
    it.append(sw, document.createTextNode(m[1]));
    box.append(it);
  }
  return box;
}
function showBeat(b) {
  $("beatbar").hidden = true; $("caption").hidden = true;
  $("beatbar").classList.remove("compare");
  const kids = [el("div", "eyebrow", "Tour"), el("h2", null, b.title || ""), el("p", null, b.caption || "")];
  const foot = el("div", "beatfoot");
  foot.append(beatLegend(b));
  if ((app.beats || []).length) foot.append(tourNav(b));
  kids.push(foot);
  barBox().replaceChildren(...kids);
  barBox().hidden = false;
  app.nightHold = true;          // one night for the whole tour: the light does not come and go between beats
  measureBar();
}
function showTourIntro() {
  const kids = [el("div", "eyebrow", "Tour"), el("h2", null, "Four beats, each a real call"),
    el("p", null, "Each beat makes read-only calls through the server as the people and assistants of this memory, and draws what each was served. Press 1 to 4, or pick one.")];
  const list = el("div", "tourlist");
  (app.beats || []).forEach((b, i) => {
    const bt = el("button", null, b.title || "Beat " + (i + 1));
    bt.type = "button";
    bt.addEventListener("click", () => playBeat(i));
    list.append(bt);
  });
  kids.push(list);
  $("caption").replaceChildren(...kids);
  $("caption").hidden = false;
}
// how tall the bar came out; the chips and the map's free rectangle follow it
function sizeAll() {
  for (const v of views) if (v.pane && v.pane.M) { v.pane.resize(); v.strip.resize(); }
  if (views.length > 1) for (const v of views) if (v.pane.M) v.pane.rehome();
}
function measureBar() {
  const b = $("beatbar");
  const h = MODE.record ? recordBar().h : app.split && !b.hidden ? b.offsetTop + b.offsetHeight : 96;
  if (h === app.barH) return;
  // (the bar grew or shrank under a map that was at its home view: the map takes its new home)
  const home = app.pane && app.pane.M && app.barH !== undefined ? atHome() : false;
  app.barH = h;
  document.documentElement.style.setProperty("--bar-b", h + "px");
  sizeAll();
  if (home || (app.split && !camByHand)) { const v = viewFor(); app.cam.x = v.x; app.cam.y = v.y; app.cam.k = v.k; request(); }
}
async function playBeat(i) {
  const b = (app.beats || [])[i];
  if (!b) return;
  ++beatTok;
  app.beat = b; app.compare = false;
  document.body.classList.add("beat"); document.body.classList.remove("compare");
  $("q").value = "";
  await setViews(b.split && b.lenses[1] ? b.lenses.slice(0, 2) : [b.lenses[0]]);
  showBeat(b); foldContents();
  sizeAll();
  writeUrl();
  wake();
  await runBeat(b);
}

// ---- Compare: two lenses side by side ------------------------------------------------------------
const callerOf = v => (v.M.lens && v.M.lens.as) || String(v.lensKey).split(">").pop();
// who reads a vault, in words under its name: only in Compare
app.tagFor = function (index, vault) {
  if (!app.compare || views.length < 2) return null;
  const me = views[index], other = views[1 - index], o = other.M.vaultBy.get(vault.id);
  const sealedThere = !o || o.sealed;
  // (the pane's chip says whose view this is: "here" is that reader)
  const short = v => callerOf(v).split(":").pop();
  // (on a map of many islands only the islands that differ are tagged: "sealed to both" is what
  // the lock already says, and its pill would cost a neighbour its name)
  // (the hatch and the lock already say "sealed here": the pill says who does read it)
  if (vault.sealed) return sealedThere ? (app.M.vaults.length > 12 ? null : ["sealed to both"]) : [short(other) + " reads it"];
  return sealedThere ? ["only " + short(me) + " reads this"] : null;
};
function compareWords() {
  const box = $("comparewords");
  if (!app.compare || !box || views.length < 2) return;
  const kids = [], res = app.state.search;
  if (res) {
    kids.push(el("span", null, "“" + (res.q.raw || "") + "”: "));
    views.forEach((v, i) => {
      const r = v.state.search, n = r ? r.hits.length : 0;
      if (i) kids.push(document.createTextNode(" · "));
      kids.push(el("b", null, callerOf(v)), document.createTextNode(" is answered by " + U.plural(n, "line") + (n ? " in " + U.plural(r.byNote.size, "note") : "")));
    });
    // the key to what a search adds to both maps (one lens has it in its legend)
    const key = el("span", "cmpkey");
    const part = (...k) => { const s = el("span", "kp"); s.append(...k); return s; };
    key.append(part(el("i", "kd"), document.createTextNode("an answer, lit in gold")), part(el("i", "kn", "1"), document.createTextNode("the best nine, in order")),
               part(el("span", "kw", "“7 lines match”"), document.createTextNode(" by a name: its lines that answer")));
    kids.push(key);
  } else {
    views.forEach((v, i) => {
      if (i) kids.push(document.createTextNode(" · "));
      kids.push(el("b", null, callerOf(v)), document.createTextNode(" reads " + U.plural(v.M.readable.length, "vault") + " and " + U.plural(v.M.lines.size, "line")));
    });
    const a = views[0].M, b = views[1].M;
    const differ = a.vaults.filter(v => { const o = b.vaultBy.get(v.id); return !o || o.sealed !== v.sealed; }).length;
    kids.push(document.createTextNode(" · " + (differ ? U.plural(differ, "vault") + " differ" + (differ === 1 ? "s" : "") : "the same vaults")));
  }
  box.replaceChildren(...kids);
  measureBar();
}
function showCompare() {
  const bar = $("beatbar"), main = el("div", "barmain"), side = el("div", "barside");
  const words = el("p"); words.id = "comparewords";
  main.append(el("div", "eyebrow", "Exograph · Atlas · Compare"), el("h2", null, "The memory of " + (app.M.org || "this root") + ", as two readers"), words);
  const one = el("button", "leave", "One lens");
  one.type = "button"; one.title = "Leave Compare (m)";
  one.addEventListener("click", () => gotoLens(app.lensKey));
  side.append($("ask"), one);                 // the ask box moves into the bar: it asks both panes
  bar.replaceChildren(main, side);
  bar.classList.add("compare");
  bar.hidden = false;
  compareWords(); measureBar();
}
function toggleCompare() {
  if (app.compare) return gotoLens(app.lensKey);
  const keys = (app.roster.lenses || []).map(lensKeyOf), i = keys.indexOf(app.lensKey);
  const other = keys.find((k, j) => j > i && k !== app.lensKey) || keys.find(k => k !== app.lensKey);
  if (other) gotoLens(app.lensKey, other);
}

// ---- record mode: the tour, frame by frame on a fixed clock ---------------------------------------
// Each frame is one canvas: the panes and their Records, with the beat's title and caption,
// each pane's lens chip, the latest call and a small legend drawn on (in the page those are
// DOM). Flows are functions of the clock, so a frame does not depend on how fast it is drawn.
const LEGEND = [["glyph", { kind: "human", prov: "stated" }, "human", "a person"], ["glyph", { kind: "ai", prov: "stated" }, "ai", "an AI"],
  ["bar"], ["glyph", { kind: "human", prov: "stated" }, "muted", "stated"], ["glyph", { kind: "human", prov: "inferred" }, "muted", "inferred"],
  ["glyph", { kind: "human", prov: "hunch" }, "muted", "a hunch"], ["bar"],
  ["glyph", { kind: "human", prov: "stated", superseded: true }, "superseded", "superseded"], ["glyph", { kind: "human", prov: "stated", anchored: true }, "anchor", "anchored to code"],
  ["bar"], ["line", null, "signal", "a call"], ["line", null, "evidence", "what the writer had read"], ["line", null, "error", "refused"]];
let composite = null, measurer = null;
function wrapWords(ctx, font, text, max) {
  ctx.font = font;
  const rows = [];
  let cur = "";
  for (const w of String(text || "").split(/\s+/)) {
    const t = cur ? cur + " " + w : w;
    if (cur && ctx.measureText(t).width > max) { rows.push(cur); cur = w; } else cur = t;
  }
  if (cur) rows.push(cur);
  return rows;
}
function recordBar() {
  measurer = measurer || document.createElement("canvas").getContext("2d");
  const b = app.beat || {}, rows = wrapWords(measurer, "400 13.5px " + SANS, b.caption || "", window.innerWidth - 28 - 44);
  return { rows, h: 14 + 12 + 30 + rows.length * 20 + 12 };
}
function frameCanvas() {
  const W = window.innerWidth, H = window.innerHeight, css = U.css;
  composite = composite || document.createElement("canvas");
  if (composite.width !== W || composite.height !== H) { composite.width = W; composite.height = H; }
  const ctx = composite.getContext("2d", { alpha: false }), P = palette(app.state.theme, app.state.night);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = css(P.bg); ctx.fillRect(0, 0, W, H);
  ctx.textBaseline = "alphabetic"; ctx.textAlign = "left";
  const card = (x, y, w, h, r) => {
    ctx.beginPath(); ctx.roundRect(x + 0.5, y + 0.5, w - 1, h - 1, r);
    ctx.fillStyle = css(P.panel, 0.94); ctx.fill(); ctx.strokeStyle = css(P.rule); ctx.lineWidth = 1; ctx.stroke();
  };
  const text = (t, x, y, font, col) => { ctx.font = font; ctx.fillStyle = css(col); ctx.fillText(t, x, y); return ctx.measureText(t).width; };
  const chipY = app.barH + 16;
  // the latest call, in the pane it was made in: its chip is measured first, and the lens chip
  // of that pane gives up its count sooner than run under it
  const t = app.clock.now();
  let row = null, callX = 0;
  for (const r of LOG) if (r.at <= t + 0.001 && (!row || r.at >= row.at)) row = r;
  const callF = "600 12.5px " + SANS, callS = "400 12.5px " + SANS;
  let callTail = "";
  if (row) {
    // (what the call returned is told as far as the pane has room beside its lens: the last counts go first)
    const pv = views[views.length > 1 ? row.pane : 0] || views[0], left = pv.pane.canvas.getBoundingClientRect().left + 14;
    ctx.font = "600 12px " + MONO;
    const need = left + ctx.measureText((pv.M.lens.chain || [pv.lensKey]).join(" › ")).width + 60, right = views.length > 1 && row.pane === 0 ? W / 2 - 14 : W - 14;
    ctx.font = callF; const w1 = ctx.measureText(row.what).width;
    const parts = String(row.result || "").split(" · ");
    for (;;) {
      callTail = parts.length ? " · " + parts.join(" · ") : "";
      ctx.font = callS;
      callX = right - (w1 + ctx.measureText(callTail).width + 42);
      if (callX >= need || !parts.length) break;
      parts.pop();
    }
  }
  views.forEach((v, i) => {
    const r = v.pane.canvas.getBoundingClientRect(), s = v.strip.canvas.getBoundingClientRect();
    ctx.drawImage(v.pane.canvas, r.left, r.top, r.width, r.height);
    if (i) { ctx.fillStyle = css(P.rule); ctx.fillRect(Math.round(r.left), 0, 1, H); }
    card(s.left, s.top, s.width, s.height, 10);
    ctx.drawImage(v.strip.canvas, s.left, s.top, s.width, s.height);
    // the pane's lens chip
    const ch = (v.M.lens.chain || [v.lensKey]).join(" › "), tail = " · reads " + v.M.readable.length + " of " + U.plural(v.M.vaults.length, "vault");
    const mf = "600 12px " + MONO, sf = "400 12px " + SANS;
    ctx.font = sf; const w0 = ctx.measureText("as ").width, w2 = ctx.measureText(tail).width;
    ctx.font = mf; const w1 = ctx.measureText(ch).width;
    const x = r.left + 14, mine = row && (views.length > 1 ? row.pane === i : true);
    const whole = !mine || x + w0 + w1 + w2 + 24 + 8 <= callX;
    card(x, chipY, w0 + w1 + (whole ? w2 : 0) + 24, 30, 15);
    text("as ", x + 12, chipY + 19.5, sf, P.muted); text(ch, x + 12 + w0, chipY + 19.5, mf, P.text);
    if (whole) text(tail, x + 12 + w0 + w1, chipY + 19.5, sf, P.muted);
  });
  // the beat's title and caption
  const b = app.beat || {}, bar = recordBar();
  card(14, 14, W - 28, bar.h - 14, 12);
  text(b.title || "", 36, 14 + 12 + 24, "400 21px " + SERIF, P.text);
  ctx.textAlign = "right"; ctx.font = "600 10.5px " + SANS; ctx.fillStyle = css(P.muted);
  if ("letterSpacing" in ctx) ctx.letterSpacing = "1.5px";
  ctx.fillText("EXOGRAPH · ATLAS · TOUR", W - 36, 14 + 12 + 16);
  if ("letterSpacing" in ctx) ctx.letterSpacing = "0px";
  ctx.textAlign = "left";
  bar.rows.forEach((row, i) => text(row, 36, 14 + 12 + 30 + 15 + i * 20, "400 13.5px " + SANS, P.muted));
  if (row) {
    const bf = callF, sf = callS, tail = callTail;
    ctx.font = bf; const w1 = ctx.measureText(row.what).width;
    ctx.font = sf; const w2 = ctx.measureText(tail).width;
    const w = w1 + w2 + 42, right = views.length > 1 && row.pane === 0 ? W / 2 - 14 : W - 14, x = right - w;
    card(x, chipY, w, 30, 15);
    ctx.beginPath(); ctx.arc(x + 16, chipY + 15, 4, 0, Math.PI * 2); ctx.fillStyle = css(row.bad ? P.error : row.mine ? P.gold : P.signal); ctx.fill();
    text(row.what, x + 28, chipY + 19.5, bf, P.text); text(tail, x + 28 + w1, chipY + 19.5, sf, row.bad ? P.error : P.muted);
  }
  // a small legend, centred above the Records
  const lf = "400 11.5px " + SANS;
  ctx.font = lf;
  let lw = 16;
  for (const it of LEGEND) lw += it[0] === "bar" ? 17 : (it[0] === "line" ? 26 : 20) + ctx.measureText(it[3]).width + 14;
  const ly = H - 86 - 24, lx0 = Math.round((W - lw) / 2);
  card(lx0, ly, lw, 24, 12);
  let lx = lx0 + 14;
  for (const it of LEGEND) {
    if (it[0] === "bar") { ctx.fillStyle = css(P.rule); ctx.fillRect(lx, ly + 6, 1, 12); lx += 17; continue; }
    if (it[0] === "glyph") { drawGlyph(ctx, lx + 6, ly + 12, it[1].anchored ? 3 : 4.2, it[1], css(P[it[2]]), css(P.panel), 0); lx += 20; }
    else { ctx.beginPath(); ctx.moveTo(lx, ly + 12); ctx.lineTo(lx + 18, ly + 12); ctx.strokeStyle = css(P[it[2]]); ctx.lineWidth = 2; if (it[2] === "error") ctx.setLineDash([4, 3]); ctx.stroke(); ctx.setLineDash([]); lx += 26; }
    lx += text(it[3], lx, ly + 16, lf, P.muted) + 14;
  }
  return composite;
}
// In record mode beat 3 makes a real write (act.py through the tap). Its flows and the
// server's deltas arrive over the event stream in real time; the fixed clock waits for
// them, takes each pane's graph again and lets them play from the current frame.
function waitForWrite() {
  return new Promise(res => {
    const srcs = [], threads = views.map(() => []);
    let flowsGot = 0, deltas = 0, order = 0, over = false;
    const done = async () => {
      if (over) return;
      over = true;
      clearTimeout(timer); srcs.forEach(s => s.close());
      for (let i = 0; i < views.length; i++) {
        try { setViewGraph(views[i], await fetchGraph(views[i].lensKey)); } catch (e) { /* keep the map */ }
        for (const p of threads[i]) app.flows.addThreads(i, p.id, p.targets, app.clock.t + 1.0);
      }
      res();
    };
    const timer = setTimeout(done, 9000);
    views.forEach((v, i) => {
      const es = new EventSource("/api/events?lens=" + encodeURIComponent(v.lensKey));
      srcs.push(es);
      es.addEventListener("flow", m => {
        const ev = JSON.parse(m.data);
        if (ev.source === "page") return;
        onFlow(ev, app.clock.t + 0.9 * (order++ % 6) / views.length, { pane: i, again: true });
        if (ev.tool === "note_append") flowsGot++;
      });
      es.addEventListener("delta", m => {
        const d = JSON.parse(m.data);
        for (const id of d.write_lines || []) {
          const anchored = new Set((d.add_edges || []).filter(e => e.k === "anc" && e.from === id).map(e => e.to));
          const targets = (d.add_edges || []).filter(e => e.k === "ev" && e.from === id && !anchored.has(e.to)).map(e => e.to);
          if (targets.length) threads[i].push({ id, targets });
        }
        if ((d.write_lines || []).length) deltas++;
        if (flowsGot >= views.length && deltas >= views.length) done();
      });
    });
  });
}
async function fetchRetry(url, opts) {       // one lost request would stop a recording
  for (let i = 0; ; i++) {
    try { const r = await fetch(url, opts); if (r.ok || i >= 2) return r; } catch (e) { if (i >= 2) throw e; }
    await new Promise(r => setTimeout(r, 200));
  }
}
async function record() {
  const dt = 1 / MODE.fps, beats = app.beats || [];
  const order = (Q.get("beats") || beats.map((_, i) => i + 1).join(",")).split(",").map(x => parseInt(x, 10) - 1).filter(i => beats[i]);
  const post = async () => {
    // Bytes, not a Blob: headless Chrome keeps posted Blobs until a GC, and after about
    // 450 frames of 1 MB its blob store is full and fetch fails.
    const b64 = frameCanvas().toDataURL("image/png").slice(22), bin = atob(b64), bytes = new Uint8Array(bin.length);
    for (let k = 0; k < bin.length; k++) bytes[k] = bin.charCodeAt(k);
    await fetchRetry("/api/frame", { method: "POST", headers: { "Content-Type": "image/png" }, body: bytes });
  };
  // The film opens on the map by day, as one reader sees it at rest, and night falls once:
  // it is then held to the end, so nothing strobes between beats.
  if (order.length && !Q.has("nointro")) {
    const first = beats[order[0]];
    app.beat = { title: "The memory of " + (app.M ? app.M.org : ""), caption: "An island is a vault, a coloured region a folder, a disc a note, a mark a line. Hatched islands are sealed to this reader. Four beats follow; each makes real calls and draws what the server served." };
    await setViews([first.lenses[0].split(">")[0]]);
    app.beat.title = "The memory of " + app.M.org;
    measureBar(); sizeAll();
    for (const v of views) v.state.plateOff = true;
    app.flows.clear(); LOG.length = 0; seen.clear();
    const h = app.pane.home(); app.cam.x = h.x; app.cam.y = h.y; app.cam.k = h.k;
    const hold = 2.2, fall = 1.2;
    app.recNight = 0; app.nightHold = true;            // (night is on its way: the recorder says how far it has come)
    for (let f = 0; f * dt < hold + fall; f++) {
      app.clock.t = 0;
      app.recNight = U.ease(U.clamp((f * dt - hold) / fall, 0, 1));
      settleNight(null, 0);
      paint(performance.now()); paint(performance.now());
      await post();
    }
  }
  app.recNight = 1; app.nightHold = true;
  for (const i of order) {
    const b = beats[i];
    ++beatTok;
    app.beat = b; app.clock.t = 0;
    await setViews(b.split && b.lenses[1] ? b.lenses.slice(0, 2) : [b.lenses[0]]);
    measureBar();
    sizeAll();
    for (const v of views) v.state.plateOff = true;
    app.flows.clear(); LOG.length = 0; seen.clear();
    beatCamera(b, true);
    const pending = beatJobs(b, at => at), trig = (b.triggers || []).map(tr => Object.assign({ done: false }, tr));
    for (let f = 0; f * dt < (b.duration || 10); f++) {
      app.clock.t = f * dt;
      while (pending.length && pending[0].at <= app.clock.t) { try { await pending.shift().run(); } catch (e) { /* the beat goes on */ } }
      for (const tr of trig) if (!tr.done && tr.at <= app.clock.t) {
        tr.done = true;
        await postJson("/api/trigger", { name: tr.name });
        await waitForWrite();
      }
      settleNight(null, app.clock.t);
      paint(performance.now()); paint(performance.now());
      await post();
    }
  }
  await fetch("/api/done", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  document.title = "viz:recorded";
}

// ---- timing: ?stress=n tiles the graph n times; ?bench=1 pans and zooms it ----------------------
function stress(g, n) {
  if (n < 2) return g;
  const b = g.bounds, bw = b[2] - b[0], bh = b[3] - b[1], gap = 6 * (g.min_gap || 30);
  const cols = Math.max(1, Math.round(Math.sqrt(n * (bh + gap) / (bw + gap) * 1.5))), rows = Math.ceil(n / cols);
  const TW = cols * (bw + gap) - gap, TH = rows * (bh + gap) - gap;
  const out = Object.assign({}, g, { slots: [], territories: [], districts: [], notes: [], lines: [], edges: [], avatars: [], repos: [], code: [] });
  const nsrc = g.notes.filter(x => x.src).length;
  for (let c = 0; c < n; c++) {
    const dx = (c % cols) * (bw + gap) - (TW - bw) / 2, dy = Math.floor(c / cols) * (bh + gap) - (TH - bh) / 2, sfx = c ? "~" + c : "";
    const id = s => { if (!c || typeof s !== "string") return s; const p = s.split("|"); if (p.length > 1) p[1] += sfx; return p.join("|"); };
    // (every place a thing carries moves with its copy: its own, a sealed island's token, a
    // folder's caps and a title's strip)
    const xy = o => {
      if (typeof o.x === "number") { o.x += dx; o.y += dy; }
      if (typeof o.tx === "number") { o.tx += dx; o.ty += dy; }
      if (Array.isArray(o.caps)) o.caps = o.caps.map(q => [q[0] + dx, q[1] + dy, q[2]]);
      if (Array.isArray(o.tag)) o.tag = [o.tag[0] + dx, o.tag[1] + dy, o.tag[2], o.tag[3]];
      return o;
    };
    for (const s of g.slots) out.slots.push(xy(Object.assign({}, s, { v: s.v + sfx })));
    for (const t of g.territories || []) out.territories.push(xy(Object.assign({}, t, { id: id(t.id), vault: t.vault + sfx, chief: (t.chief || []).map(id), districts: (t.districts || []).map(id), links: [] })));
    for (const d of g.districts || []) out.districts.push(xy(Object.assign({}, d, { id: id(d.id), terr: id(d.terr) })));
    for (const x of g.notes) out.notes.push(xy(Object.assign({}, x, { id: id(x.id), vault: x.vault + sfx, terr: id(x.terr), dist: id(x.dist), tint: id(x.tint), rail: x.src ? (x.rail || 0) * n + c : x.rail })));
    for (const l of g.lines) out.lines.push(xy(Object.assign({}, l, { id: id(l.id), vault: l.vault + sfx })));
    for (const e of g.edges) out.edges.push(Object.assign({}, e, { from: id(e.from), to: id(e.to) }));
    for (const a of g.avatars || []) out.avatars.push(xy(Object.assign({}, a, { id: a.id + sfx, slot: a.slot + sfx, owner: a.owner ? a.owner + sfx : a.owner })));
    for (const r of g.repos || []) out.repos.push(xy(Object.assign({}, r, { id: r.id + sfx })));
    for (const f of g.code || []) out.code.push(xy(Object.assign({}, f, { id: id(f.id), repo: f.repo + sfx })));
  }
  out.bounds = [-TW / 2 + (b[0] + b[2]) / 2, -TH / 2 + (b[1] + b[3]) / 2, TW / 2 + (b[0] + b[2]) / 2, TH / 2 + (b[1] + b[3]) / 2];
  const e = g.extent || b;
  out.extent = [out.bounds[0] + (e[0] - b[0]), out.bounds[1] + (e[1] - b[1]), out.bounds[2] - (b[2] - e[2]), out.bounds[3] - (b[3] - e[3])];
  out.etag = (g.etag || "") + "x" + n;
  return out;
}
// 120 frames: 60 zooming in on the largest folder, 60 panning back across the map. Each
// frame is drawn in full and one pixel is read back, so the time includes rasterising.
async function bench() {
  const p = app.pane, M = app.M, h = p.home(), ms = [], script = [];
  const t = M.terrs.slice().sort((a, b) => b.notes - a.notes || (a.id < b.id ? -1 : 1))[0], tx = t ? t.x : 0, ty = t ? t.y : 0;
  const zmax = Math.min(8, p.kMax() / h.k), k1 = h.k * zmax;
  // (the first frames of the path are drawn before the clock starts: what is timed is the map
  // moving, not the first building of its outlines)
  for (let i = 0; i < 4; i++) { app.cam.k = h.k * Math.pow(zmax, (i % 2) / 59); app.cam.x = h.x; app.cam.y = h.y; paint(performance.now()); p.ctx.getImageData(0, 0, 1, 1); }
  await new Promise(r => setTimeout(r, 0));
  if (MODE.debug) p.marks = {};          // (?debug=1 times each step of the frame, which costs a little itself)
  for (let i = 0; i < 120; i++) {
    if (i < 60) {
      const z = Math.pow(zmax, i / 59), u = 1 - 1 / z;
      app.cam.k = h.k * z; app.cam.x = h.x + (tx - h.x) * u; app.cam.y = h.y + (ty - h.y) * u;
    } else {
      const u = (i - 60) / 59, z = Math.pow(zmax, 1 - u);
      app.cam.k = h.k * z; app.cam.x = tx + (h.x - tx + (M.extent[2] - M.extent[0]) * 0.25 * Math.sin(u * Math.PI)) * u; app.cam.y = ty + (h.y - ty) * u;
    }
    const t0 = performance.now();
    paint(t0);
    const t1 = performance.now();
    p.ctx.getImageData(0, 0, 1, 1);
    ms.push(performance.now() - t0); script.push(t1 - t0);
    if (i % 8 === 7) await new Promise(r => setTimeout(r, 0));
  }
  const q = (a, f) => a.slice().sort((x, y) => x - y)[Math.min(a.length - 1, Math.floor(a.length * f))];
  const f1 = x => x.toFixed(1);
  document.title = `viz:bench p50=${f1(q(ms, 0.5))}ms p95=${f1(q(ms, 0.95))}ms max=${f1(q(ms, 1))}ms script50=${f1(q(script, 0.5))}ms script95=${f1(q(script, 0.95))}ms frames=${ms.length} notes=${M.written.length} lines=${M.lines.size} territories=${M.terrs.length} terrain=${Math.round(app.T.ms)}ms labels=${f1(p.layoutMs || 0)}ms zoom=${f1(k1 / h.k)}x` +
    (p.marks ? " steps=" + Object.entries(p.marks).map(([n, v]) => n + ":" + (v / ms.length).toFixed(2)).join(",") : "");
}

// ---- minimap --------------------------------------------------------------------------------
function drawMini() {
  const box = $("minimap"), M = app.M;
  const show = app.chrome && !atHome() && !anim;
  if (box.hidden === show) { box.hidden = !show; document.body.classList.toggle("mini-on", show); }
  if (!show) return;
  const c = $("mini"), dpr = Math.min(2, window.devicePixelRatio || 1), W = 168, H = 108;
  if (c.width !== W * dpr) { c.width = W * dpr; c.height = H * dpr; }
  const ctx = c.getContext("2d"), P = palette(app.state.theme, app.state.night), e = M.extent;
  const k = Math.min((W - 12) / (e[2] - e[0]), (H - 12) / (e[3] - e[1])), ox = W / 2 - (e[0] + e[2]) / 2 * k, oy = H / 2 - (e[1] + e[3]) / 2 * k;
  app.mini = { k, ox, oy };
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = U.css(P.bg); ctx.fillRect(0, 0, W, H);
  ctx.setTransform(k * dpr, 0, 0, k * dpr, ox * dpr, oy * dpr);
  for (const v of M.vaults) {
    const V = app.T.vaults.get(v.id);
    ctx.fillStyle = U.css(v.sealed ? P["sealed-fill"] : P.land); ctx.fill(V.path);
    for (const t of v.terrs) { ctx.fillStyle = U.css(fillOf(P, t)); ctx.fill(app.T.terr.get(t.id).path); }
    ctx.strokeStyle = U.css(v.sealed ? P.sealed : P.coast); ctx.lineWidth = 0.8 / k; ctx.stroke(V.path);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const p = app.pane, f = p.free();
  const x0 = p.wx(f.l) * k + ox, y0 = p.wy(f.t) * k + oy, x1 = p.wx(f.r) * k + ox, y1 = p.wy(f.b) * k + oy;
  ctx.fillStyle = U.css(P.accent, 0.12); ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
  ctx.strokeStyle = U.css(P.accent); ctx.lineWidth = 1.5; ctx.strokeRect(x0, y0, Math.max(3, x1 - x0), Math.max(3, y1 - y0));
}
function miniMove(ev) {
  const r = $("mini").getBoundingClientRect(), m = app.mini;
  if (!m) return;
  const wx = (ev.clientX - r.left - m.ox) / m.k, wy = (ev.clientY - r.top - m.oy) / m.k, p = app.pane, f = p.free();
  app.cam.x = wx - ((f.l + f.r) / 2 - p.W / 2) / app.cam.k; app.cam.y = wy - ((f.t + f.b) / 2 - p.H / 2) / app.cam.k;
  clampCam();
  anim = null; camByHand = true; request(); writeUrlSoon();
}

// ---- tooltip --------------------------------------------------------------------------------
function tipFor(thing, v) {
  const o = thing.obj;
  if (thing.type === "line") return [(o.cat || "line").toUpperCase(), U.trim(o.body || "", 140), [o.actor, PROV_WORD[o.prov] || o.prov, o.date ? fmtDate(o.date) : null].filter(Boolean).join(" · ")];
  if (thing.type === "note") return [o.title || o.note, U.plural(o.L.length, "line") + (o.date ? " · " + fmtDate(o.date) : "")];
  if (thing.type === "terr") return [o.label, o.about || (U.plural(o.notes, "note") + " · " + U.plural(o.lines, "line"))];
  if (thing.type === "dist") return [folderName(o.name.split("~").pop()), U.plural(o.notes, "note") + " · " + U.plural(o.lines, "line") + " · a folder of " + o.V.name];
  if (thing.type === "vault") return [o.name, o.sealed ? "sealed to " + (v || app).lensKey : o.written.length ? U.plural(o.written.length, "note") + " · " + U.plural(o.nLines, "line") : "nothing written yet"];
  if (thing.type === "source") return [o.title || o.note, [o.date ? fmtDate(o.date) : "undated", "cited by " + U.plural(o.cites || 0, "line")].join(" · ")];
  if (thing.type === "identity") return [o.id, (o.kind === "agent" ? "an AI agent" : "a person") + (o.owner ? ", belongs to " + o.owner : "")];
  if (thing.type === "repo") return [o.id, "code · " + U.plural(o.files, "file")];
  return [o.path, o.repo];
}
function showTip(thing, x, y, v) {
  const tip = $("tip");
  if (!thing) { tip.hidden = true; return; }
  const [head, a, b] = tipFor(thing, v);
  tip.replaceChildren(el("b", null, head), el("span", null, a || ""));
  if (b) tip.append(el("span", null, b));
  tip.hidden = false;
  const w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = Math.max(4, Math.min(window.innerWidth - w - 4, x + 14)) + "px";
  tip.style.top = Math.max(4, y + 16 + h > window.innerHeight ? y - h - 10 : y + 16) + "px";
}

// the open note's next or previous page of lines (the plate clamps the page to those it has)
function pagePlate(dir) {
  const st = app.state;
  st.platePage = Math.max(0, (st.platePage || 0) + dir); st.plateFor = st.plateFor || "paged";
  request();
}

// ---- pointer --------------------------------------------------------------------------------
let lastClick = null, clickLull = 0;
function bindPointer() {
  // either pane moves the one camera; a point is read in the pane it is in
  const bindMap = (c, i) => {
    let drag = null;
    const at = ev => { const r = c.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
    const pick = ev => { const v = views[i], [x, y] = at(ev); return v ? v.pane.pick(x, y) : null; };
    c.addEventListener("wheel", ev => {
      ev.preventDefault();
      wake();
      const [x, y] = at(ev);
      zoomAbout(x, y, Math.exp(-ev.deltaY * (ev.ctrlKey ? 0.01 : 0.0016)));
    }, { passive: false });
    c.addEventListener("pointerdown", ev => {
      wake(); showTip(null);
      drag = { x: ev.clientX, y: ev.clientY, cx: app.cam.x, cy: app.cam.y, moved: false };
      c.setPointerCapture(ev.pointerId);
    });
    c.addEventListener("pointermove", ev => {
      if (drag) {
        const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
        if (!drag.moved && Math.hypot(dx, dy) < 4) return;
        drag.moved = true; c.classList.add("dragging");
        app.cam.x = drag.cx - dx / app.cam.k; app.cam.y = drag.cy - dy / app.cam.k;
        clampCam();
        anim = null; camByHand = true; byHand(); showTip(null); request();
        return;
      }
      const t0 = pick(ev), t = t0 && t0.type === "page" ? null : t0;      // (a pager's arrow is a control, not a thing)
      app.setHover(t);
      c.classList.toggle("pointing", !!t0);
      showTip(t, ev.clientX, ev.clientY, views[i]);
    });
    const end = ev => {
      if (!drag) return;
      const d = drag;
      drag = null; c.classList.remove("dragging");
      if (d.moved) { writeUrlSoon(); return; }
      const t = pick(ev);
      if (t && t.type === "page") return pagePlate(t.dir);
      // A double-click zooms about its point and does nothing else: what its first click
      // did (a focus, a selection, a flight) is undone, and the map draws in from where it was.
      const now = performance.now(), [x, y] = at(ev);
      if (lastClick && now - lastClick.t < 400 && Math.hypot(ev.clientX - lastClick.x, ev.clientY - lastClick.y) < 6) {
        const b = lastClick.before;
        lastClick = null; clearTimeout(clickLull); document.body.classList.remove("mapclick");
        views.forEach((v, j) => { if (b.states[j]) Object.assign(v.state, b.states[j]); });
        app.cam.x = b.cam.x; app.cam.y = b.cam.y; app.cam.k = b.cam.k; anim = null;
        if (app.compare) { writeUrl(); request(); } else afterState();
        const p = app.pane, k = U.clamp(b.cam.k * 1.8, p.kMin(), p.kMax()), wx = p.wx(x), wy = p.wy(y);
        const to = clampCam({ x: wx - (x - p.W / 2) / k, y: wy - (y - p.H / 2) / k, k });
        flyTo(to, 260); camByHand = true;
        return;
      }
      lastClick = { t: now, x: ev.clientX, y: ev.clientY, before: { cam: { x: anim ? anim.end.x : app.cam.x, y: anim ? anim.end.y : app.cam.y, k: anim ? anim.end.k : app.cam.k },
                    states: views.map(v => ({ sel: v.state.sel, focus: v.state.focus, plateOff: v.state.plateOff, platePage: v.state.platePage, plateFor: v.state.plateFor })) } };
      // The first click of a double-click may open the detail panel under the pointer (on the
      // right of the map): until a second click could no longer come, the panel lets it through.
      document.body.classList.add("mapclick"); clearTimeout(clickLull);
      clickLull = setTimeout(() => document.body.classList.remove("mapclick"), 420);
      if (t) app.select(t, { from: views[i] }); else app.up();
    };
    c.addEventListener("pointerup", end);
    c.addEventListener("pointercancel", () => { drag = null; c.classList.remove("dragging"); });
    c.addEventListener("pointerleave", () => { app.setHover(null); showTip(null); });
  };
  bindMap($("map"), 0); bindMap($("map2"), 1);

  const bindRecord = (rc, i) => {
    rc.addEventListener("pointermove", ev => {
      const v = views[i];
      if (!v) return;
      const s = v.strip.pick(ev.clientX, ev.clientY), head = !s && !app.split && v.strip.overHead(ev.clientX, ev.clientY);
      if (v.strip.headHover !== head) { v.strip.headHover = head; request(); }
      rc.title = head ? (app.rail ? "Close the record (s)" : "Open the record: one row per folder of sources (s)") : "";
      app.setHover(s ? { type: "source", obj: s } : null);
      rc.classList.toggle("pointing", !!s || head);
      showTip(s ? { type: "source", obj: s } : null, ev.clientX, ev.clientY - 70, v);
    });
    rc.addEventListener("pointerleave", () => { const v = views[i]; if (v) v.strip.headHover = false; app.setHover(null); showTip(null); request(); });
    rc.addEventListener("click", ev => {
      const v = views[i];
      if (!v) return;
      wake();
      const s = v.strip.pick(ev.clientX, ev.clientY);
      if (s) app.select({ type: "source", obj: s }, { from: v }); else if (!app.split && v.strip.overHead(ev.clientX, ev.clientY)) setRail(!app.rail);
    });
  };
  bindRecord($("record"), 0); bindRecord($("record2"), 1);

  const mini = $("mini");
  let md = false;
  mini.addEventListener("pointerdown", ev => { md = true; mini.setPointerCapture(ev.pointerId); miniMove(ev); });
  mini.addEventListener("pointermove", ev => { if (md) miniMove(ev); });
  mini.addEventListener("pointerup", () => { md = false; });
  $("zin").addEventListener("click", () => { const f = app.pane.free(); zoomAbout((f.l + f.r) / 2, (f.t + f.b) / 2, 1.5); });
  $("zout").addEventListener("click", () => { const f = app.pane.free(); zoomAbout((f.l + f.r) / 2, (f.t + f.b) / 2, 1 / 1.5); });
  $("zhome").addEventListener("click", () => app.clear());
}

// ---- keyboard -------------------------------------------------------------------------------
const KEYS = [
  ["/  or  Ctrl-K", "focus the ask box"], ["Enter", "in the ask box: ask the server; after ↑ ↓: fly to that answer"],
  ["↑  ↓", "step through the answers; the map follows"], ["1 – 9", "fly to that answer; with ?tour=1 and no search, play that beat"],
  ["Esc", "one step back: line, note, folder, vault, whole memory. In a search: answer, results, clear"], ["0  or  Home", "the whole memory"],
  ["+  −", "zoom"], ["arrows", "pan"], ["[  ]", "previous or next: folders, notes by importance, lines in reading order"],
  ["Enter", "go in: a folder to its chief note, a note to its first line"], ["PgUp  PgDn", "page a note's lines"],
  ["c", "what colour means: kind, author, certainty"], ["s", "open or close the record"], ["l", "the log of calls this page has seen"],
  ["m", "Compare: a second lens beside this one, on one camera"], ["t", "paper or dusk"], ["?", "this list"],
  ["←  →", "in the tour: the beat before, the next one. Esc leaves the tour"],
];
function sibling(dir) {
  const st = app.state, s = st.sel;
  if (s && s.type === "line") {
    const L = s.obj.N.L, i = L.indexOf(s.obj), o = L[(i + dir + L.length) % L.length];
    return app.select({ type: "line", obj: o });
  }
  if (s && s.type === "note") {
    const list = s.obj.T ? s.obj.T.written : [], i = list.indexOf(s.obj);
    if (list.length) app.select({ type: "note", obj: list[(i + dir + list.length) % list.length] });
    return;
  }
  const order = (app.contentsOrder || []).filter(o => o.type === "terr" || o.type === "vault");
  if (!order.length) return;
  const cur = st.focus ? order.indexOf(st.focus.obj) : -1, o = order[(cur + dir + order.length) % order.length];
  app.focus({ type: o.type, obj: o });
}
function goIn() {
  const st = app.state, s = st.sel;
  if (s && s.type === "note" && s.obj.L.length) return app.select({ type: "line", obj: s.obj.L[0] });
  if (!s && st.focus) {
    if (st.focus.type === "dist") { const n = st.focus.obj.written.slice().sort((a, b) => (b.imp || 0) - (a.imp || 0) || (a.id < b.id ? -1 : 1))[0]; return n ? app.select({ type: "note", obj: n }) : undefined; }
    const t = st.focus.type === "terr" ? st.focus.obj : st.focus.obj.terrs[0];
    if (st.focus.type === "vault" && st.focus.obj.terrs.length > 1) return app.focus({ type: "terr", obj: st.focus.obj.terrs[0] });
    if (t && t.written.length) return app.select({ type: "note", obj: t.written[0] });
  }
}
function bindKeys() {
  window.addEventListener("keydown", ev => {
    wake();
    if (!$("tip").hidden && ev.key !== "Shift") { $("tip").hidden = true; app.setHover(null); }
    const inField = /^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName || "");
    if ((ev.key === "k" && (ev.metaKey || ev.ctrlKey)) || (ev.key === "/" && !inField)) { ev.preventDefault(); $("q").focus(); $("q").select(); return; }
    const res = app.state.search, inAsk = document.activeElement === $("q");
    if (app.beat && !inField && !ev.metaKey && !ev.ctrlKey && !ev.altKey && (ev.key === "ArrowRight" || ev.key === "ArrowLeft")) {
      const j = (app.beats || []).indexOf(app.beat) + (ev.key === "ArrowRight" ? 1 : -1);
      ev.preventDefault();
      if ((app.beats || [])[j]) playBeat(j);
      return;
    }
    if (ev.key === "Escape") {
      if (!$("keys").hidden) { $("keys").hidden = true; return; }
      if (!$("lensmenu").hidden) { toggleLens(false); return; }
      if (logOpen) { toggleLog(false); return; }
      if (app.beat && !app.state.sel) { leaveTour(); return; }
      if (res) {                                   // answer, then results, then clear
        if (app.state.sel) { app.up(); return; }
        setQuery(""); renderLegend();
        if (inAsk) $("q").blur();
        return;
      }
      if (inField) { document.activeElement.blur(); return; }
      app.up(); return;
    }
    if (res && (inAsk || !inField) && (ev.key === "ArrowDown" || ev.key === "ArrowUp") && !ev.metaKey && !ev.ctrlKey && !ev.altKey) {
      ev.preventDefault(); stepAnswer(ev.key === "ArrowDown" ? 1 : -1); return;
    }
    if (res && !inField && /^[1-9]$/.test(ev.key) && !ev.metaKey && !ev.ctrlKey && !ev.altKey) { ev.preventDefault(); goAnswer(+ev.key - 1); return; }
    if ((app.tour || app.beat) && !inField && /^[1-9]$/.test(ev.key) && +ev.key <= (app.beats || []).length && !ev.metaKey && !ev.ctrlKey && !ev.altKey) { ev.preventDefault(); playBeat(+ev.key - 1); return; }
    if (inField || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    const p = app.pane, f = p.free(), cx = (f.l + f.r) / 2, cy = (f.t + f.b) / 2, step = 80 / app.cam.k;
    const pan = (dx, dy) => glide(dx, dy);
    switch (ev.key) {
      case "0": case "Home": app.clear(); break;
      case "+": case "=": zoomAbout(cx, cy, 1.4); break;
      case "-": case "_": zoomAbout(cx, cy, 1 / 1.4); break;
      case "ArrowLeft": pan(-step, 0); break;
      case "ArrowRight": pan(step, 0); break;
      case "ArrowUp": pan(0, -step); break;
      case "ArrowDown": pan(0, step); break;
      case "[": sibling(-1); break;
      case "]": sibling(1); break;
      case "Enter":
        if (res && SR.cur >= 0 && !app.state.sel) { clearTimeout(SR.follow); goAnswer(SR.cur); }
        else if (!/^(BUTTON|A)$/.test((document.activeElement || {}).tagName || "")) goIn(); else return;
        break;
      case "PageDown": pagePlate(1); break;
      case "PageUp": pagePlate(-1); break;
      case "c": setColor({ kind: "author", author: "certainty", certainty: "kind" }[app.state.color]); break;
      case "s": if (!app.split) setRail(!app.rail); break;
      case "l": toggleLog(); break;
      case "m": toggleCompare(); break;
      case "t": setTheme(app.state.theme === "paper" ? "dusk" : "paper", true); break;
      case "?": showKeys(); break;
      default: return;
    }
    ev.preventDefault();
  });
}
function showKeys() {
  const box = $("keys");
  if (!box.hidden) { box.hidden = true; return; }
  const dl = el("dl");
  for (const [k, what] of KEYS) dl.append(el("dt", null, k), el("dd", null, what));
  box.replaceChildren(el("h2", null, "Keys"), dl);
  box.hidden = false;
}

// ---- lens menu ------------------------------------------------------------------------------
// a roster lens is { as, for: [...] }; its key is the chain, caller last
function lensKeyOf(l) { return typeof l === "string" ? l : (l.for || []).concat([l.as]).join(">"); }
let lensFor = 0;            // which pane the lens menu is choosing for (Compare)
function toggleLens(open, pane) {
  const m = $("lensmenu");
  if (pane !== undefined && pane !== lensFor && !m.hidden) m.hidden = true;
  lensFor = pane || 0;
  m.hidden = open === undefined ? !m.hidden : !open;
  m.classList.toggle("pane0", !!app.compare && lensFor === 0);
  m.classList.toggle("pane1", !!app.compare && lensFor === 1);
  $("lenschip").setAttribute("aria-expanded", String(!m.hidden));
  if (m.hidden) return;
  const kids = [], cur = (views[lensFor] || app).lensKey;
  for (const l of app.roster.lenses || []) {
    const key = lensKeyOf(l), acting = typeof l === "object" && l.for && l.for.length;
    const b = el("button", key === cur ? "current" : null, typeof l === "string" ? l : l.as);
    if (acting) b.append(el("span", "for", " for " + l.for.join(", ")));
    else if (typeof l === "object" && String(l.as).startsWith("agent:")) b.append(el("span", "for", " on its own"));
    b.type = "button";
    b.addEventListener("click", () => pickLens(key));
    kids.push(b);
  }
  if ((app.roster.lenses || []).length > 1) {
    const c = el("button", "comparerow", app.compare ? "Back to one lens" : "Compare two lenses side by side");
    c.type = "button"; c.append(el("kbd", null, "m"));
    c.addEventListener("click", () => toggleCompare());
    kids.push(c);
  }
  $("lenslist").replaceChildren(...kids);
}
// A lens is asked of the server before the page goes to it: a name nobody has, a chain the
// roster refuses or a slip of the keys is answered in the menu, in the server's words, and
// the map stays where it was.
const LENS_KEY = "exograph-viz-lens";
function lensSays(text) {
  let m = $("lensmsg");
  if (!m) { m = el("p", null, ""); m.id = "lensmsg"; m.setAttribute("role", "alert"); $("lensfree").after(m); }
  m.textContent = text || ""; m.hidden = !text;
}
async function pickLens(key) {
  key = String(key || "").trim();
  if (!/^[a-z]+:[^>\s]+(>[a-z]+:[^>\s]+)*$/.test(key)) return lensSays("“" + key + "” is not a lens. Write kind:name, as in person:amara, or a chain with the caller last, as in person:elif>agent:elif-assistant.");
  lensSays("asking the server…");
  try { await getJson("/api/graph?lens=" + encodeURIComponent(key)); }
  catch (e) { return lensSays("The server refuses " + key + ": " + (e.why || e.message) + "."); }
  lensSays("");
  if (app.compare && views[1]) return lensFor === 1 ? gotoLens(app.lensKey, key) : gotoLens(key, views[1].lensKey);
  gotoLens(key);
}
// The page could not load its lens (a link with a lens the server refuses, say): the reason,
// a way back to the last lens that worked, and the lens menu; no map, so no map keys.
function lensFailed(e, lenses) {
  document.title = "viz:error " + (e && e.message ? e.message : e);
  document.body.classList.add("failed");
  let good = null;
  try { good = sessionStorage.getItem(LENS_KEY); } catch (x) { good = null; }
  const dflt = app.roster.default_lens || ((app.roster.lenses || []).length ? lensKeyOf(app.roster.lenses[0]) : "");
  if (!good || lenses.includes(good)) good = dflt;
  const card = el("section", "card errcard");
  card.setAttribute("role", "alert");
  card.append(el("div", "eyebrow", "This lens cannot be shown"),
              el("h2", null, lenses.join(" and ")),
              el("p", null, e && e.why ? "The server says: " + e.why + "." : "The server did not answer for it (" + (e && e.message ? e.message : e) + ")."),
              el("p", "muted", "A lens is who is looking: an identity of this memory, as kind:name, or a chain the roster allows, caller last. Nothing of the memory is shown to a lens the server refuses."));
  if (good && !lenses.includes(good)) {
    const b = el("button", "primary", "Back to " + good);
    b.type = "button"; b.addEventListener("click", () => gotoLens(good));
    card.append(b);
  }
  const b2 = el("button", null, "Choose another lens");
  b2.type = "button"; b2.addEventListener("click", ev => { ev.stopPropagation(); toggleLens(true); });
  card.append(b2);
  document.body.append(card);
  app.lensKey = "";
  $("lenschip").replaceChildren(el("span", "muted", "no lens · choose one"), el("span", "caret", " ▾"));
  $("lenschip").addEventListener("click", () => toggleLens());
  $("lensfree").addEventListener("submit", ev => { ev.preventDefault(); const v = $("lensfreeinput").value.trim().replace(/\s*>\s*/g, ">"); if (v) pickLens(v); });
  window.addEventListener("keydown", ev => { if (ev.key === "Escape" && !$("lensmenu").hidden) toggleLens(false); });
}
function gotoLens(key, key2) {
  const p = new URLSearchParams();
  p.set("lens", key);
  if (key2) p.set("lens2", key2);
  if (Q.get("theme")) p.set("theme", Q.get("theme"));
  location.search = "?" + p.toString().replace(/%3A/g, ":").replace(/%3E/g, ">").replace(/%2F/g, "/");
}

// ---- the URL --------------------------------------------------------------------------------
let urlTimer = 0;
function writeUrl() {
  if (!app.M || app.check || app.booting) return;
  const st = app.state, p = new URLSearchParams();
  if (app.tour) { p.set("tour", "1"); if (app.beat) p.set("beat", String((app.beats || []).indexOf(app.beat) + 1)); }
  else if (app.beat) { for (const k of ["beat", "at"]) if (Q.has(k)) p.set(k, Q.get(k)); }
  else if (Q.get("lens") || app.compare) p.set("lens", app.lensKey);
  if (app.compare && views[1]) p.set("lens2", views[1].lensKey);
  if (Q.get("theme")) p.set("theme", st.theme);
  if (st.color !== "kind") p.set("color", st.color);
  const s = st.sel || (app.compare && views[1] ? views[1].state.sel : null);
  if (app.beat) { /* a beat's selections are its own */ }
  else if (s && (s.type === "note" || s.type === "line")) {
    const n = s.type === "line" ? s.obj.N : s.obj;
    p.set("note", n.vault + "|" + n.note);
    if (s.type === "line") p.set("line", s.obj.line_id);
  } else if (s && s.type === "source") p.set("note", s.obj.vault + "|" + s.obj.note);
  else if (st.focus) p.set("focus", st.focus.obj.id);
  if ($("q").value) p.set("q", $("q").value);
  if (app.rail) p.set("rail", "open");
  if (camByHand) p.set("cam", [app.cam.x.toFixed(1), app.cam.y.toFixed(1), app.cam.k.toPrecision(4)].join(","));
  for (const k of ["chrome", "motion", "still", "stress", "debug"]) if (Q.has(k)) p.set(k, Q.get(k));
  const str = p.toString().replace(/%7C/g, "|").replace(/%2F/g, "/").replace(/%3A/g, ":").replace(/%2C/g, ",").replace(/%3E/g, ">");
  history.replaceState(null, "", location.pathname + (str ? "?" + str : ""));
}
function writeUrlSoon() { clearTimeout(urlTimer); urlTimer = setTimeout(writeUrl, 300); }
function applyUrl() {
  const M = app.M, st = app.state;
  if (["kind", "author", "certainty"].includes(Q.get("color"))) { st.color = Q.get("color"); renderLegend(); }
  const f = Q.get("focus"), nq = Q.get("note"), lq = Q.get("line"), sq = Q.get("select");
  let note = null, line = null;
  if (sq && M.lines.get(sq)) line = M.lines.get(sq);
  if (nq === "auto") note = M.written.slice().sort((a, b) => (b.imp || 0) - (a.imp || 0) || (a.id < b.id ? -1 : 1))[0] || null;
  else if (nq) note = M.notes.get("n|" + nq) || null;
  if (note && note.type !== "note") { app.select({ type: "source", obj: note }, { stay: true }); note = null; }
  if (note && lq) line = lq === "auto" ? note.L[0] : note.L.find(l => l.line_id === lq) || null;
  if (line) app.select({ type: "line", obj: line });
  else if (note) app.select({ type: "note", obj: note });
  else if (f) {
    const v = M.vaultBy.get(f), t = M.terrBy.get(f) || M.terrs.find(t => !t.single && (t.name === f || t.label.toLowerCase() === f.toLowerCase()));
    const d = M.distBy.get(f);
    if (v) app.focus({ type: "vault", obj: v }); else if (d && d.T && d.T.hued && d.name) app.focus({ type: "dist", obj: d }); else if (t) app.focus({ type: t.single ? "vault" : "terr", obj: t.single ? t.V : t });
  }
  if (Q.get("rail") === "open") setRail(true);
  if (Q.get("q")) {
    $("q").value = Q.get("q"); ask(Q.get("q"), true); renderLegend();
    const hit = parseInt(Q.get("hit") || "", 10);
    if (hit >= 1) goAnswer(hit - 1);
  }
  const z = parseFloat(Q.get("zoom") || "");
  if (z > 0) { app.cam.k = U.clamp(app.cam.k * z, app.pane.kMin(), app.pane.kMax()); }
  const cam = (Q.get("cam") || "").split(",").map(parseFloat);
  if (cam.length === 3 && cam.every(isFinite)) { app.cam.x = cam[0]; app.cam.y = cam[1]; app.cam.k = U.clamp(cam[2], app.pane.kMin() * 0.5, app.pane.kMax()); camByHand = true; anim = null; }
}

// ---- data -----------------------------------------------------------------------------------
async function getJson(url) {
  const r = await fetch(url);
  if (!r.ok) {
    // the server says why in its own words: {error: {code, message}}
    let why = "";
    try { const j = await r.json(); why = (j && j.error && (j.error.message || j.error.code)) || ""; } catch (e) { /* not JSON */ }
    const err = new Error(url.split("?")[0] + " " + r.status + (why ? ": " + why : ""));
    err.status = r.status; err.why = why;
    throw err;
  }
  return r.json();
}
async function postJson(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(url + " " + r.status);
  return r.json();
}
const fetchGraph = lensKey => getJson("/api/graph?lens=" + encodeURIComponent(lensKey));
function setGraph(g, first) {
  const st = app.state, keep = { sel: st.sel, focus: st.focus };
  if (MODE.stress) g = stress(g, MODE.stress);
  const M = app.M = buildModel(g), T = app.T = buildTerrain(M);
  app.pane.setModel(M, T); app.strip.setModel(M);
  // carry the selection over to the new model by id
  st.sel = carry(M, keep.sel); st.focus = carry(M, keep.focus); st.hover = null;
  if (st.search) { const cur = SR.cur, back = SR.back; applySearch($("q").value); SR.cur = cur; SR.back = back; markAnswer(); }
  renderTitle(); renderContents(); renderLegend();
  if (first) { const h = app.pane.home(); app.cam.x = h.x; app.cam.y = h.y; app.cam.k = h.k; }
  if (!first) afterState();
  request();
}
// the second pane's graph: another lens's whole view, on the same camera and the same clock
function setViewGraph(v, g) {
  if (v === app) return setGraph(g, false);
  const keep = { sel: v.state.sel, focus: v.state.focus };
  v.M = buildModel(g); v.T = buildTerrain(v.M);
  v.pane.setModel(v.M, v.T); v.strip.setModel(v.M);
  v.state.sel = carry(v.M, keep.sel); v.state.focus = carry(v.M, keep.focus); v.state.hover = null;
  if (v.state.search) v.state.search = run(v.M, parse($("q").value));
  compareWords();
  request();
}
const freshState = () => ({ theme: app.state.theme, night: 0, nightS: 0, nightTarget: 0, nightSide: tokens.side, color: app.state.color, focus: null, sel: null, hover: null, search: null, platePage: 0, plateFor: null });
// one lens, or two side by side: the tour and Compare both come through here
async function setViews(lenses) {
  closeStreams();
  const gs = await Promise.all(lenses.map(fetchGraph));
  const st = app.state;
  st.sel = st.focus = st.hover = st.search = null; st.plateOff = false; st.platePage = 0; st.plateFor = null;
  SR.cur = -1; SR.back = null; SR.server = null;
  $("results").hidden = true;
  app.split = lenses.length > 1;
  document.body.classList.toggle("split", app.split);
  if (!app.split && views.length > 1) { views.length = 1; app.panes.length = 1; }
  if (app.split && views.length < 2) {
    const v = Object.create(app);
    v.index = 1; v.state = freshState();
    v.pane = new Pane($("map2"), v, 1); v.strip = new Strip($("record2"), v);
    views.push(v); app.panes.push(v.pane);
  }
  for (const id of ["map2", "record2", "chip0", "chip1"]) $(id).hidden = !app.split;
  app.lensKey = (gs[0].lens && gs[0].lens.key) || lenses[0];
  setGraph(gs[0], true);
  if (app.split) {
    const v = views[1];
    v.lensKey = (gs[1].lens && gs[1].lens.key) || lenses[1];
    v.state = freshState();
    setViewGraph(v, gs[1]);
    views.forEach((w, i) => paneChip(i, w));
  }
  app.pane.invalidate();
  sizeAll();
  const h = app.pane.home(); app.cam.x = h.x; app.cam.y = h.y; app.cam.k = h.k; anim = null; camByHand = false;
  afterState();
}
let refetch = 0, streams = [];
function closeStreams() { for (const s of streams) s.close(); streams = []; }
function wake() {              // the event streams, once somebody is here
  if (streams.length || app.check || app.booting || MODE.record || MODE.bench) return;
  if (app.still) { app.still = false; document.body.classList.remove("still"); }
  app.frozenCut = false;
  views.forEach((v, i) => {
    const es = new EventSource("/api/events?lens=" + encodeURIComponent(v.lensKey));
    streams.push(es);
    // (EventSource reconnects by itself; the page says so while the map is not live)
    es.onerror = () => { if (!app.feedLost) { app.feedLost = true; notice("The live feed from the server dropped. The map stays as it was; the page is reconnecting.", 0); } };
    es.onopen = () => { if (app.feedLost) { app.feedLost = false; notice(""); } };
    es.addEventListener("graph", m => { try { setViewGraph(v, JSON.parse(m.data)); } catch (e) { /* keep the map */ } });
    // a write: the server's delta names the new lines and what their writer had read; the page
    // takes the whole graph again (nothing existing moves) and then draws those threads
    es.addEventListener("delta", m => {
      try {
        const d = JSON.parse(m.data);
        for (const id of d.write_lines || []) {
          const anchored = new Set((d.add_edges || []).filter(e => e.k === "anc" && e.from === id).map(e => e.to));
          const targets = (d.add_edges || []).filter(e => e.k === "ev" && e.from === id && !anchored.has(e.to)).map(e => e.to);
          if (targets.length) pendingThreads.push({ pane: i, id, targets });
        }
      } catch (e) { /* the refetch still runs */ }
      clearTimeout(refetch);
      refetch = setTimeout(async () => {
        for (const w of views) { try { setViewGraph(w, await fetchGraph(w.lensKey)); } catch (e) { /* keep the map */ } }
        for (const p of pendingThreads.splice(0)) app.flows.addThreads(p.pane, p.id, p.targets, app.clock.now() + 0.1);
        request();
      }, 150);
    });
    // calls this page made itself (a beat's, Compare's two) arrive with their requests
    const flow = m => { try { const ev = JSON.parse(m.data); if (!((app.beat || app.split) && ev.source === "page")) onFlow(ev, undefined, { pane: i }); } catch (e) { /* not ours */ } };
    es.addEventListener("flow", flow);
    es.addEventListener("session", m => { try { const ev = JSON.parse(m.data); if (ev.type === "start_failed") onFlow(ev, undefined, { pane: i }); } catch (e) { /* not ours */ } });
    if (i === 0) es.addEventListener("status", m => { try { app.role = JSON.parse(m.data); renderTitle(); } catch (e) { /* no matter */ } });
  });
}
const pendingThreads = [];

function paneChip(i, v) {
  const c = $("chip" + i), ch = v.M.lens.chain || [v.lensKey];
  c.replaceChildren(document.createTextNode("as "), el("b", null, ch.join(" › ")), document.createTextNode(" · reads " + v.M.readable.length + " of " + U.plural(v.M.vaults.length, "vault")));
  c.title = app.compare ? "Change this pane's lens" : "";
  c.hidden = false;
  // the latest call sits at the right of its pane, in what room the chip leaves
  document.documentElement.style.setProperty("--chip-w", Math.max($("chip0").offsetWidth, $("chip1").offsetWidth) + "px");
}

async function boot() {
  app.booting = true;
  let theme = Q.get("theme");
  if (!theme) { try { theme = localStorage.getItem(THEME_KEY); } catch (e) { theme = null; } }
  setTheme(theme || "paper", false);
  readPalettes();
  document.body.classList.toggle("nochrome", !app.chrome);
  document.body.classList.toggle("still", app.still || app.frozen);
  document.body.classList.toggle("record", MODE.record);
  app.frozenCut = app.frozen;
  app.roster = await getJson("/api/roster");
  app.lensKey = Q.get("lens") || app.roster.default_lens || ((app.roster.lenses || []).length ? lensKeyOf(app.roster.lenses[0]) : "");
  // a beat brings its own lenses, and a split beat a second pane; Compare brings ?lens2
  let beat = null, lenses = [app.lensKey];
  const bn = parseInt(Q.get("beat") || "", 10);
  app.tour = MODE.tour || MODE.record;
  if (bn >= 1 || app.tour) {
    try { app.beats = (await getJson("/api/beats")).beats || []; } catch (e) { app.beats = []; }
    if (!app.beats.length && !MODE.record) { app.tour = false; app.noTour = true; }
    beat = bn >= 1 ? app.beats[bn - 1] || null : null;
    if (beat) { app.beat = beat; lenses = beat.split && beat.lenses[1] ? beat.lenses.slice(0, 2) : [beat.lenses[0]]; document.body.classList.add("beat"); }
  }
  if (!beat && !MODE.record && Q.get("lens2")) { app.compare = true; lenses = [app.lensKey, Q.get("lens2")]; document.body.classList.add("compare"); }
  app.pane = new Pane($("map"), app, 0);
  app.panes = [app.pane];
  app.strip = new Strip($("record"), app);
  // (the map's keys and pointer are bound once there is a map: a lens that fails to load
  // leaves a page that says so, not one that throws on every key)
  try { await setViews(lenses); }
  catch (e) { if (MODE.record || app.check) throw e; lensFailed(e, lenses); return; }
  bindPointer(); bindKeys();
  if (!beat) { try { sessionStorage.setItem(LENS_KEY, app.lensKey); } catch (e) { /* private mode */ } }
  if (!MODE.record && !beat && !app.compare && !app.tour) topButtons();
  scrollHints();
  if (app.compare) {
    for (const v of views) v.state.plateOff = true;
    showCompare(); views.forEach((w, i) => paneChip(i, w));
    const h = app.pane.home(); app.cam.x = h.x; app.cam.y = h.y; app.cam.k = h.k;
  }
  renderCrumbs();
  $("q").addEventListener("input", () => { ask($("q").value); clearTimeout(SR.legend); SR.legend = setTimeout(renderLegend, 200); });
  $("q").addEventListener("focus", () => updateMirror(app.clock.now()));
  $("q").addEventListener("blur", () => updateMirror(app.clock.now()));
  $("qclear").addEventListener("click", () => { setQuery(""); $("q").focus(); });
  $("ask").addEventListener("submit", ev => {
    ev.preventDefault();
    clearTimeout(askTimer); clearTimeout(SR.follow);
    const res = app.state.search;
    if (!res || res.q.raw !== $("q").value) applySearch($("q").value);
    if (SR.stepped && SR.cur >= 0) goAnswer(SR.cur); else askServer();
  });
  $("ticker").addEventListener("click", () => toggleLog());
  $("contentshead").addEventListener("click", () => { app.contentsOpen = $("contents").classList.contains("folded"); foldContents(); });
  $("lenschip").addEventListener("click", () => toggleLens());
  for (const i of [0, 1]) $("chip" + i).addEventListener("click", () => { if (app.compare) toggleLens(undefined, i); });
  $("lensfree").addEventListener("submit", ev => { ev.preventDefault(); const v = $("lensfreeinput").value.trim().replace(/\s*>\s*/g, ">"); if (v) pickLens(v); });
  $("lensfreeinput").addEventListener("input", () => lensSays(""));
  window.addEventListener("resize", () => {
    const home = atHome();
    measureLegend(); measureBar();
    sizeAll();
    if (home || !camByHand) { const v = viewFor(); app.cam.x = v.x; app.cam.y = v.y; app.cam.k = v.k; }
    request();
  });
  if (MODE.record) { await record(); return; }
  if (app.noTour) notice("This memory has no tour. The tour is four scripted beats written for the demo root; everything else on this page works the same.", 12000);
  $("themebtn").addEventListener("click", ev => { setTheme(app.state.theme === "paper" ? "dusk" : "paper", true); if (ev.detail) ev.currentTarget.blur(); });
  $("keysbtn").addEventListener("click", ev => { ev.stopPropagation(); showKeys(); if (ev.detail) ev.currentTarget.blur(); });
  // A menu or the key list closes on a press anywhere else, and that press does nothing more.
  window.addEventListener("pointerdown", ev => {
    const t = ev.target, inside = id => $(id).contains(t);
    let shut = false;
    if (!$("keys").hidden && !inside("keys") && !inside("keysbtn")) { $("keys").hidden = true; shut = true; }
    if (!$("lensmenu").hidden && !inside("lensmenu") && !inside("lenschip") && !inside("chip0") && !inside("chip1")) { toggleLens(false); shut = true; }
    if (shut) { ev.stopPropagation(); ev.preventDefault(); }
  }, true);
  applyUrl();
  if (beat) { showBeat(beat); foldContents(); sizeAll(); await runBeat(beat); }
  else if (app.tour) { showTourIntro(); foldContents(); }
  else if (Q.get("replay")) { try { await loadReplay(Q.get("replay")); } catch (e) { /* no such session: the map alone */ } }
  app.booting = false;
  if (anim) { const e = anim.end; app.cam.x = e.x; app.cam.y = e.y; app.cam.k = e.k; anim = null; }
  // the panel changed the free rectangle: settle the camera on the state once more
  if (!camByHand && !beat && (app.state.sel || app.state.focus)) { const v = viewFor(); app.cam.x = v.x; app.cam.y = v.y; app.cam.k = v.k; }
  if (app.state.search && SR.back) { const h = app.pane.home(); SR.back = { x: h.x, y: h.y, k: h.k }; }
  settleNight(null, app.clock.now());
  paint(performance.now());
  paint(performance.now());      // the Record's cells are placed by the first pass; threads end on them in the second
  if (MODE.bench) { await bench(); return; }
  if (app.check) {
    const s = app.pane.stats, M = app.M;
    const tags = views.reduce((n, v) => n + v.pane.layout(v.pane.bucket()).labels.filter(l => (l.tagText || (l.rows && l.rows.length))).length, 0);
    // every island has its name in every pane (unnamed), and no vault's name rests on another island (astray)
    let astray = 0, unnamed = 0, thin = 0;
    // (thin: folders of eight notes or more with fewer than three of them titled at home)
    for (const v of views) { const Lh = v.pane.layout(v.pane.bucket()); for (const t of v.M.terrs) if (t.written.length >= 8 && ((Lh.titled && Lh.titled.get(t.id)) || 0) < 3) { thin++; if (Q.get("debug")) console.log("thin", t.written.length, (Lh.titled && Lh.titled.get(t.id)) || 0, t.written.map(n => Math.round(n.r * v.pane.kHome)).join(",")); } }
    for (const v of views) {
      const L = v.pane.layout(v.pane.bucket()), kb = L.kb, named = new Set();
      for (const l of L.labels) {
        if ((l.kind !== "vault" && l.kind !== "sealed") || l.hidden) continue;
        if (l.kind === "sealed" ? l.inside : !l.noName) named.add(l.V.id);
        if (l.kind !== "vault") continue;
        const x0 = l.wx * kb + l.ox, y0 = l.wy * kb + l.oy;
        let on = false;
        for (const o of v.M.vaults) {
          if (o === l.V || on) continue;
          const C = v.pane.T.vaults.get(o.id);
          for (let i = 0; i <= 6 && !on; i++) for (let j = 0; j <= 2 && !on; j++) on = inRings(C.coast, (x0 + l.w * i / 6) / kb, (y0 + l.h * j / 2) / kb);
        }
        if (on) astray++;
      }
      for (const o of v.M.vaults) if (!named.has(o.id)) unnamed++;
    }
    document.title = `viz:ok nodes=${M.notes.size + M.lines.size} territories=${M.terrs.length} outside=${app.T.outside} overlaps=${Math.max(...views.map(v => v.pane.stats.overlaps))} unlabeled=${s.unlabeled} labels=${s.labels} unnamed=${unnamed} astray=${astray} thin=${thin} terrain=${Math.round(app.T.ms)}ms frame=${Math.round(s.ms)}ms`
      + (app.state.search ? ` hits=${app.state.search.hits.length} folders=${app.state.search.byTerr.size} search=${app.state.search.ms.toFixed(1)}ms badges=${(app.pane.drawn || []).filter(d => d[4] === "badge").length}` : "")
      + (LOG.length ? ` calls=${LOG.length} refused=${LOG.filter(r => r.what === "START").length} lit=${views.reduce((n, v) => n + (v.pane.litCount || 0), 0)}` : "")
      + ` panes=${views.length}` + (app.compare ? ` tags=${tags} differ=${views[0].M.vaults.filter(v => { const o = views[1].M.vaultBy.get(v.id); return !o || o.sealed !== v.sealed; }).length}` : "")
      + (app.tour ? ` beats=${(app.beats || []).length}` : "") + (beat ? ` nav=${document.querySelectorAll(".tournav button").length} key=${document.querySelectorAll(".beatmarks .bm").length}` : "") + ` cut=${views.reduce((n, v) => n + (v.pane.stats.cut || 0), 0)}`
      + views.map(v => v.pane.stats.pairs && v.pane.stats.pairs.length ? " meet=" + v.pane.stats.pairs.slice(0, 4).join(",") : "").join("") + (MODE.debug ? ` khome=${views.map(v => v.pane.kHome.toFixed(4)).join("/")} cam=${app.cam.k.toFixed(4)}` : "");
    return;
  }
  if (app.frozen) document.title = "viz:frame";
  else wake();
  if (!app.clock.fixed && (beat || Q.get("replay"))) request();
  for (const t of ["pointerdown", "keydown", "wheel"]) window.addEventListener(t, wake, { once: true, passive: true });
}

boot().catch(e => {
  document.title = "viz:error " + (e && e.message ? e.message : e);
  const p = el("p", null, "The atlas could not start: " + (e && e.message ? e.message : e));
  p.className = "card";
  document.body.append(p);
  throw e;
});
