// Light flowing through the memory. Every animation is a pure function of the clock:
// a flow is (event, start time), and draw(t) computes where everything is at t. That is
// what lets a headless page, or a recording, render any moment exactly.
//
// One grammar for a person and an AI: the caller's harbour sounds, arcs leave it for what
// the server served, the served lines light, comets carry the answer back. Gold is this
// page's own search; --signal is a session's call, whichever identity makes it. White
// (--evidence) threads are what a writer had read. Red is a refusal. A flow only ever
// draws places this lens's graph holds or the event names: locations and counts, never
// line text the lens could not read anyway.
import { U } from "./model.js";
import { SANS, MONO, drawGlyph, lineColor, put, tw, inkOf, glowAt, wrap } from "./render.js";

const TAU = Math.PI * 2;
const clamp = x => x < 0 ? 0 : x > 1 ? 1 : x;
const ease = x => { x = clamp(x); return x < 0.5 ? 2 * x * x : 1 - Math.pow(-2 * x + 2, 2) / 2; };
const easeOut = x => 1 - Math.pow(1 - clamp(x), 3);
export const LIT = 9.0;            // seconds a served line stays lit
// A burst of calls is one night: it holds until 10 s after the last call of any sort (an
// agent at work often leaves six or eight seconds between two calls), then lifts.
const NIGHT_IN = 0.6, NIGHT_HOLD = 10.0, NIGHT_OUT = 1.2;
const NIGHT_KINDS = new Set(["comets", "read", "links", "threads", "write", "regrow"]);
const MAX_ARCS = 60, MIRROR = 2.5;

export function trim(s, n) { s = String(s || ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; }

// "SEARCH “launch”": the tool in capitals and what it was asked
export function argSummary(tool, a) {
  const T = String(tool || "call").toUpperCase().replace(/_/g, " ");
  if (!a || a._truncated) return T;
  const q = s => "“" + trim(String(s), 42) + "”";
  const where = o => [o.vault, o.note].filter(Boolean).join(" / ");
  if (tool === "search") return T + " " + q(a.query || "") + (a.vault ? "  in " + [].concat(a.vault).join(", ") : "");
  if (tool === "read") return T + " " + (a.anchor ? trim(String(a.anchor).replace(/^code:\/\/[^/]+\/[^/]+\/[^/]+\//, ""), 48) : where(a));
  // (in words, not as the call was typed: what was asked of the tool)
  const base = s => String(s || "").split("/").pop();
  if (tool === "links") return T + " · what " + (a.line_id ? "one line of " : "") + (base(a.note) || a.vault || "it") + ([].concat(a.kind || []).includes("evidence") ? " rests on" : " is linked to");
  if (tool === "history") return T + " · commits that touched " + [base(a.path), a.symbol].filter(Boolean).join(" ");
  if (tool === "symbol") return T + " " + trim(a.name || a.query || "", 40);
  if (tool === "note_append") return "WRITE " + where(a);
  if (tool === "map") return T + " " + (a.node || "");
  return T;
}
// what the caller is, in words: "agent:x for person:y"
export const callerWords = chain => (chain || []).slice().reverse().join(" for ");

// what a call brought back, as counts: "11 lines from 6 notes"
export function resultWords(ev, M) {
  if (ev.type === "start_failed") return "refused before any tool ran";
  if (ev.anonymous && !ev.write) return "a call this lens may not see into";
  if (!ev.ok) return String(ev.error || "error").replace(/_/g, " ");
  const t = ev.touched || [];
  if (ev.tool === "note_append") return ev.write ? U.plural((ev.write.line_ids || []).length, "new line") : "a write this lens may not read";
  const lines = t.filter(x => x.id[0] === "l" && !x.new), notes = new Set(), code = t.filter(x => x.id[0] === "c").length, commits = t.filter(x => x.id[0] === "k").length;
  let sources = 0;
  for (const x of t) {
    if (x.id[0] === "n") { const n = M && M.notes.get(x.id); if (n && n.type === "source") sources++; else notes.add(x.id); }
    else if (x.id[0] === "l") notes.add("n|" + x.id.split("|").slice(1, 3).join("|"));
  }
  const parts = [];
  if (lines.length) parts.push(U.plural(lines.length, "line") + " from " + U.plural(notes.size, "note"));
  else if (notes.size) parts.push(U.plural(notes.size, "note"));
  if (sources) parts.push(U.plural(sources, "source"));
  if (code) parts.push(U.plural(code, "file"));
  if (commits) parts.push(U.plural(commits, "commit"));
  if (!parts.length) return ev.tool === "status" ? "ok" : ev.tool === "search" ? "0 hits" : "nothing this lens may see";
  return parts.join(" · ");
}

const bez = (c, t) => { const u = 1 - t; return [u * u * c[0] + 2 * u * t * c[2] + t * t * c[4], u * u * c[1] + 2 * u * t * c[3] + t * t * c[5]]; };
function strokeTo(ctx, c, k0, k1) {     // the stretch k0..k1 of a quadratic [ax, ay, mx, my, bx, by]
  if (k1 <= k0) return;
  ctx.beginPath();
  for (let s = 0; s <= 24; s++) { const q = bez(c, k0 + (k1 - k0) * s / 24); if (s) ctx.lineTo(q[0], q[1]); else ctx.moveTo(q[0], q[1]); }
  ctx.stroke();
}
function cross(ctx, x, y, r) {
  ctx.beginPath(); ctx.moveTo(x - r, y - r); ctx.lineTo(x + r, y + r); ctx.moveTo(x + r, y - r); ctx.lineTo(x - r, y + r); ctx.stroke();
}

export class Flows {
  constructor(app) {
    this.app = app; this.list = []; this.reveal = new Map(); this.count = 0;
  }
  get motion() { return !this.app.reduced; }
  clear() { this.list = []; this.reveal.clear(); }
  active(t) { return this.list.some(f => t < f.t0 + f.dur); }
  prune(t) { if (this.list.length) this.list = this.list.filter(f => t < f.t0 + f.dur + 0.5); }

  // A filtered event from the server (flow / session), started at t0, in pane `pane`.
  add(pane, ev, t0) {
    const chain = ev.chain || null, touched = ev.touched || [];
    const f = { pane, ev, t0, dur: 3, kind: "call", asker: chain ? chain[chain.length - 1] : null, mine: ev.source === "page" && !ev.scripted, n: this.count++ };
    if (ev.type === "start_failed") { f.kind = chain ? "refused" : "anon"; f.dur = chain ? 6.5 : 1.6; }
    else if (ev.type !== "call") return null;
    else if (ev.args === null && !touched.length && !ev.write) { f.kind = "anon"; f.dur = 1.6; }   // a call this lens may not see into
    else if (!ev.ok || (["search", "symbol", "map"].includes(ev.tool) && !touched.length)) { f.kind = "miss"; f.dur = 3.4; f.tag = ev.ok ? "0 hits" : (ev.error || "error"); }
    else if (ev.tool === "note_append") { f.kind = "write"; f.dur = 8; }
    else if (ev.tool === "links" && ev.args && ev.args.line_id) { f.kind = "threads"; f.dur = 7; }
    else if (ev.tool === "links") { f.kind = "links"; f.dur = 5; }
    else if (ev.tool === "read") { f.kind = "read"; f.dur = 3.6; }
    else if (ev.tool === "status") { f.kind = "status"; f.dur = 2.4; }
    else { f.kind = "comets"; f.dur = 3.8; }
    if (f.kind !== "miss" && f.kind !== "anon" && f.kind !== "refused" && touched.some(x => !x.new)) f.dur = Math.max(f.dur, LIT + 0.2);
    // A call that would not bring night by itself (a status, a search with no hits, a read of
    // nothing) still keeps a night that is on: the light does not lift between two calls of
    // one burst. And night never starts over from black to rise again: it goes on from where it is.
    f.n0 = this.night(pane, t0);
    if (!NIGHT_KINDS.has(f.kind) && f.n0 > 0.02) f.holds = true;
    if (NIGHT_KINDS.has(f.kind) || f.holds) f.dur = Math.max(f.dur, NIGHT_HOLD + NIGHT_OUT + 0.1);
    this.list.push(f);
    this.noteReveals(f);
    return f;
  }
  // the server's delta after a write: evidence threads into the new line
  addThreads(pane, lineId, targets, t0) {
    if (this.list.some(f => f.pane === pane && f.kind === "write" && f.ev.write && (f.ev.write.line_ids || []).some(i => lineId.endsWith("|" + i)) && t0 < f.t0 + f.dur)) return null;
    const f = { pane, t0, dur: NIGHT_HOLD + NIGHT_OUT + 0.1, kind: "threads", lineId, targets, ev: null, n: this.count++, n0: this.night(pane, t0) };
    this.list.push(f);
    return f;
  }
  // the tour: how an existing line was written, replayed from its evidence edges
  addRegrow(pane, lineId, t0, caption) {
    const f = { pane, t0, dur: NIGHT_HOLD + NIGHT_OUT + 0.1, kind: "regrow", lineId, caption, ev: null, n: this.count++, n0: this.night(pane, t0) };
    this.list.push(f);
    return f;
  }
  reveals(pane, cid, t) { const at = this.reveal.get(pane + "|" + cid); return at !== undefined && t >= at; }
  // a history or symbol call that reaches code a line is anchored to reveals the anchor
  noteReveals(f) {
    const ev = f.ev;
    if (!ev || !["history", "symbol"].includes(ev.tool) || f.kind === "miss") return;
    for (const x of ev.touched || []) if (x.id[0] === "c") {
      const k = f.pane + "|" + x.id, at = f.t0 + 1.1;
      if (!this.reveal.has(k) || this.reveal.get(k) > at) this.reveal.set(k, at);
    }
  }

  // how dark the map is for the calls alone (0..1): up in 0.6 s, held until 6 s after the
  // last call, down in 1.2 s
  night(pane, t) {
    let d = 0;
    for (const f of this.list) {
      if (f.pane !== pane || !(NIGHT_KINDS.has(f.kind) || f.holds)) continue;
      const dt = t - f.t0;
      if (dt < 0) continue;
      const n0 = f.n0 || 0, up = this.motion ? n0 + (1 - n0) * ease(dt / NIGHT_IN) : 1;
      d = Math.max(d, up * (1 - (this.motion ? ease((dt - NIGHT_HOLD) / NIGHT_OUT) : dt > NIGHT_HOLD ? 1 : 0)));
    }
    return d;
  }
  // is a call holding the night up right now? (the page's cards follow this)
  nightOn(pane, t) {
    for (const f of this.list) if (f.pane === pane && (NIGHT_KINDS.has(f.kind) || f.holds) && t >= f.t0 && t < f.t0 + NIGHT_HOLD) return true;
    return false;
  }
  // the query a session is asking right now, for the ask box to mirror
  mirror(pane, t) {
    let best = null;
    for (const f of this.list) {
      if (f.pane !== pane || !f.ev || !f.ev.args || f.mine || f.ev.type !== "call") continue;
      const q = f.ev.tool === "search" ? f.ev.args.query : f.ev.tool === "symbol" ? (f.ev.args.name || f.ev.args.query) : null;
      if (!q || t < f.t0 || t > f.t0 + MIRROR) continue;
      if (!best || f.t0 >= best.t0) best = f;
    }
    if (!best) return null;
    return { text: String(best.ev.tool === "search" ? best.ev.args.query : best.ev.args.name || best.ev.args.query), who: best.asker + " is asking", key: best.n };
  }

  // ---- the plan of one flow: what it reaches, in the order the server ranked it ------------------
  plan(pane, f) {
    const M = pane.M;
    if (f.plan && f.planFor === M) return f.plan;
    const groups = new Map(), commits = [], P = { arcs: [], lines: [], commits, badges: [] };
    const get = (key, kind, obj, x) => {
      let g = groups.get(key);
      if (!g) { g = { key, kind, obj, rank: 1e9, lines: [], x: x && x.x !== undefined ? x : null, label: x && x.label }; groups.set(key, g); }
      return g;
    };
    const touched = f.ev ? (f.ev.touched || []).filter(x => !x.new) : [];
    touched.forEach((x, i) => {
      const rank = x.rank !== undefined ? x.rank : i;
      const t = M.thing(x.id);
      let g = null;
      if (x.id[0] === "k") { commits.push(x); return; }
      if (t && t.type === "line") { if (!t.N) return; g = get(t.N.id, "note", t.N); g.lines.push({ l: t, rank }); }
      else if (t && t.type === "note") { g = get(t.id, "note", t); g.whole = true; }
      else if (t && t.type === "source") g = get(t.id, "source", t);
      else if (x.id[0] === "c") g = get(x.id, "code", t || null, x);
      if (g) g.rank = Math.min(g.rank, rank);
    });
    const order = [...groups.values()].sort((a, b) => a.rank - b.rank);
    order.forEach((g, i) => {
      g.i = i; g.start = 0.2 + 0.06 * Math.min(i, 16); g.land = g.start + 0.4;
      if (f.kind === "read" && g.kind === "note" && g.whole) g.obj.L.forEach((l, j) => g.lines.push({ l, rank: j, at: g.land + 0.02 * j, quiet: true }));
      for (const x of g.lines) { if (x.at === undefined) x.at = g.land; P.lines.push(x); }
    });
    P.arcs = order.slice(0, MAX_ARCS); P.rest = order.slice(MAX_ARCS);
    // the top five things served carry their rank
    if (f.kind === "comets") {
      const ranked = [];
      for (const g of order) { if (g.kind === "note" && g.whole && !g.lines.length) ranked.push({ rank: g.rank, g }); for (const x of g.lines) ranked.push({ rank: x.rank, g, l: x.l }); if (g.kind === "source") ranked.push({ rank: g.rank, g }); }
      ranked.sort((a, b) => a.rank - b.rank);
      P.badges = f.mine ? [] : ranked.slice(0, 5);      // the page's own search numbers its answers itself, in gold
      P.badges.forEach((b, i) => { if (b.g.kind === "source") b.g.badge = i + 1; });      // a source's rank is written on its cell of the Record
    }
    f.plan = P; f.planFor = M;
    return P;
  }

  // what the map must know before it draws its own layers this frame
  frame(pane, t) {
    const M = pane.M, out = { lit: new Map(), notes: new Map(), src: new Map(), growing: new Set(), any: false, version: 0 };
    for (const f of this.list) {
      if (f.pane !== pane.index) continue;
      const dt = t - f.t0;
      if (f.kind === "write" && f.ev.write) {
        const w = f.ev.write;
        for (const lid of w.line_ids || []) { const id = "l|" + w.vault + "|" + w.note + "|" + lid; if (dt < this.growAt(f, id, t) - f.t0 + 0.6) out.growing.add(id); }
      }
      if (f.kind === "regrow" && dt >= -0.5 && dt < 1.5) out.growing.add(f.lineId);
      if (dt < 0 || dt > f.dur || !f.ev || f.kind === "miss" || f.kind === "anon" || f.kind === "refused") continue;
      const P = this.plan(pane, f), col = f.mine ? "gold" : "signal";
      const tail = clamp(1 - (dt - (LIT - 1.5)) / 1.5);
      for (const x of P.lines) {
        const a = (this.motion ? clamp((dt - x.at) / 0.25) : 1) * tail;
        if (a <= 0) continue;
        const cur = out.lit.get(x.l.id);
        if (!cur || cur.a < a) out.lit.set(x.l.id, { a, col, rank: x.rank });
      }
      for (const g of P.arcs.concat(P.rest)) {
        const a = (this.motion ? clamp((dt - g.land) / 0.25) : 1) * tail;
        if (a <= 0) continue;
        const into = g.kind === "note" ? out.notes : g.kind === "source" ? out.src : null;
        if (!into) continue;
        const cur = into.get(g.key);
        if (!cur || cur.a < a) into.set(g.key, { a, col, whole: g.whole, rank: g.badge });
      }
    }
    out.any = out.lit.size > 0 || out.notes.size > 0 || out.src.size > 0;
    return out;
  }
  // when a written line starts to grow: 0.9 s into its flow, or when the server's delta brings it
  growAt(f, id, t) {
    if (!f.grow) f.grow = new Map();
    if (f.grow.has(id)) return f.grow.get(id);
    const pane = this.app.panes ? this.app.panes[f.pane] : this.app.pane, has = pane && pane.M && pane.M.lines.has(id);
    if (!has) return Math.max(f.t0 + 0.9, t + 0.05);
    const at = this.app.clock.fixed ? f.t0 + 0.9 : Math.max(f.t0 + 0.9, Math.min(t, f.t0 + f.dur - 2));
    f.grow.set(id, at);
    return at;
  }

  // ---- geometry ----------------------------------------------------------------------------------
  callerXY(pane, f) {
    const M = pane.M;
    const a = f.asker && M.avatarBy.get(f.asker), h = a && pane.harbourXY(a);
    if (h) return { x: h.x, y: h.y, r: 13, known: true };
    const fr = pane.free();
    return { x: fr.l + fr.w / 2, y: fr.t + 22, r: 4, known: false };
  }
  // where a thing a call touched is on screen: {x, y, r, kind}
  place(pane, g) {
    const k = pane.app.cam.k;
    if (g.kind === "note") return { x: pane.sx(g.obj.x), y: pane.sy(g.obj.y), r: Math.max(4, g.obj.r * k), kind: "note" };
    if (g.kind === "source") { const c = pane.app.strip && pane.app.strip.cellXY(g.key); return c ? { x: c.x, y: c.top, r: 0, kind: "source" } : null; }
    if (g.kind === "code") {
      const c = g.obj || g.x;
      return c ? { x: pane.sx(c.x), y: pane.sy(c.y), r: 7, kind: "code" } : null;
    }
    return null;
  }
  // an arc bowed away from the middle of the map
  arc(pane, a, b) {
    const fr = pane.free(), cx = fr.l + fr.w / 2, cy = fr.t + fr.h / 2;
    const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, bend = 0.2 * Math.min(1, d / 160);
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
    const p1 = [mx - dy * bend, my + dx * bend], p2 = [mx + dy * bend, my - dx * bend];
    const m = Math.hypot(p1[0] - cx, p1[1] - cy) >= Math.hypot(p2[0] - cx, p2[1] - cy) ? p1 : p2;
    // start on the caller's rim, end on the target's
    const d0 = Math.hypot(m[0] - a.x, m[1] - a.y) || 1, d1 = Math.hypot(m[0] - b.x, m[1] - b.y) || 1;
    const r1 = Math.min(b.r || 0, d1 * 0.6);
    return [a.x + (m[0] - a.x) / d0 * (a.r || 0), a.y + (m[1] - a.y) / d0 * (a.r || 0), m[0], m[1], b.x + (m[0] - b.x) / d1 * r1, b.y + (m[1] - b.y) / d1 * r1];
  }

  // a small plate of words for a mark at (x, y): the pane finds it a slot of its own (render.js slot)
  tag(D, text, x, y, col, o) {
    o = o || {};
    return this.rows(D, [[text, o.font, o.ink]], x, y, col, o);
  }
  rows(D, rows, x, y, col, o) {
    o = o || {};
    return D.pane.slot(rows, x, y, col, { alpha: o.alpha, key: (o.key || rows[0][0]) + "|" + D.pane.index, gap: o.gap === undefined ? 10 : o.gap, r0: o.r0 || 0, angle: o.angle, soft: true, what: "flow" });
  }

  // ---- drawing -----------------------------------------------------------------------------------
  // under: beneath the harbours and the map's names (arcs, rings, threads)
  draw(pane, t, P, occupy) {
    const mine = this.list.filter(f => f.pane === pane.index && t >= f.t0 && t <= f.t0 + f.dur);
    this.latest = new Map();
    for (const f of mine) if (f.ev && (f.ev.args || f.kind === "refused")) { const cur = this.latest.get(f.asker); if (!cur || cur.t0 <= f.t0) this.latest.set(f.asker, f); }
    const ctx = pane.ctx, D = { pane, ctx, P, occupy, t, night: pane.app.state.night };
    this.drawReveals(D);
    for (const f of mine) this.drawFlow(D, f, t - f.t0);
  }
  // over: the callers themselves, above the harbours
  drawOver(pane, t, P, occupy) {
    const ctx = pane.ctx, D = { pane, ctx, P, occupy, t, night: pane.app.state.night };
    for (const f of this.list) {
      if (f.pane !== pane.index || t < f.t0 || t > f.t0 + f.dur || !f.ev || f.kind === "anon") continue;
      this.caller(D, f, t - f.t0);
    }
  }
  col(D, f) { return f.kind === "refused" || f.kind === "miss" ? D.P.error : f.mine ? D.P.gold : D.P.signal; }

  // the caller: a pulse at its harbour, the tie to whom it acts for, and a bubble saying what it asked
  caller(D, f, dt) {
    const { pane, ctx, P } = D, M = pane.M, a = this.callerXY(pane, f), col = this.col(D, f), css = U.css;
    const chain = f.ev.chain || [];
    if (f.kind !== "refused") {
      // the tie from the person it acts for lights first
      const lit = clamp(1 - Math.max(0, dt - 1.0) / 0.6);
      for (let i = chain.length - 1; i > 0 && lit > 0; i--) {
        const A0 = M.avatarBy.get(chain[i]), A1 = M.avatarBy.get(chain[i - 1]), p0 = A0 && pane.harbourXY(A0), p1 = A1 && pane.harbourXY(A1);
        if (!p0 || !p1) continue;
        const k = this.motion ? clamp(dt / 0.3) : 1;
        ctx.globalAlpha = 0.85 * lit; ctx.strokeStyle = css(col); ctx.lineWidth = 1.6; ctx.setLineDash([2, 3]);
        ctx.beginPath(); ctx.moveTo(p1.x, p1.y); ctx.lineTo(p1.x + (p0.x - p1.x) * k, p1.y + (p0.y - p1.y) * k); ctx.stroke(); ctx.setLineDash([]);
        ctx.globalAlpha = 1;
      }
      const p = this.motion ? clamp(dt / 0.9) : 1;
      if (p < 1 && a.known) {
        ctx.globalAlpha = 1 - p; ctx.strokeStyle = css(col); ctx.lineWidth = 2.2;
        ctx.beginPath(); ctx.arc(a.x, a.y, 13 + 4 + 20 * easeOut(p), 0, TAU); ctx.stroke(); ctx.globalAlpha = 1;
      }
      if (a.known && dt < 4.2) { ctx.globalAlpha = clamp(1 - (dt - 3.6) / 0.6); ctx.strokeStyle = css(col); ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(a.x, a.y, 15.5, 0, TAU); ctx.stroke(); ctx.globalAlpha = 1; }
    }
    // the bubble: one per caller, its latest call (in a beat the pane's dock says it instead)
    if (!f.ev.args || this.latest.get(f.asker) !== f || f.kind === "refused" || (pane.app.docked && pane.app.docked())) return;
    const al = clamp(dt / 0.2) * clamp(1 - (dt - 3.6) / 0.6);
    if (al <= 0) return;
    const text = argSummary(f.ev.tool, f.ev.args), who = chain.length > 1 || !a.known ? callerWords(chain) : "";
    const font = "600 12px " + SANS, wf = "11px " + MONO, w = Math.max(tw(ctx, font, text, 0.3), who ? tw(ctx, wf, who) : 0) + 20, h = who ? 40 : 24, fr = pane.free();
    const tries = [[a.x - w / 2, a.y - 20 - h], [a.x - w / 2, a.y + 20], [a.x + 20, a.y - h / 2], [a.x - 20 - w, a.y - h / 2], [a.x - w / 2, a.y - 44 - h], [a.x - w / 2, a.y + 44],
                   [a.x + 20, a.y - 20 - h], [a.x - 20 - w, a.y - 20 - h], [a.x + 20, a.y + 20], [a.x - 20 - w, a.y + 20], [a.x - w / 2, a.y - 76 - h], [a.x - w / 2, a.y + 76],
                   [a.x + 48, a.y - h / 2], [a.x - 48 - w, a.y - h / 2], [a.x - w / 2, a.y - 112 - h], [a.x - w / 2, a.y + 112]];
    let at = null;
    for (const [x0, y0] of tries) {
      const x = U.clamp(x0, fr.l + 4, Math.max(fr.l + 4, fr.r - w - 4)), y = U.clamp(y0, fr.t + 4, fr.b - h - 4);
      if (Math.abs(x + w / 2 - a.x) < w / 2 + 12 && Math.abs(y + h / 2 - a.y) < h / 2 + 12) continue;     // not across the caller itself
      if (pane.dynHit(x - 3, y - 3, x + w + 3, y + h + 3)) continue;
      at = [x, y]; break;
    }
    if (!at) at = [U.clamp(tries[0][0], fr.l + 4, fr.r - w - 4), U.clamp(tries[0][1], fr.t + 4, fr.b - h - 4)];
    const [x, y] = at;
    ctx.globalAlpha = al;
    ctx.beginPath(); ctx.roundRect(x, y, w, h, 8); ctx.fillStyle = css(P.panel, 0.96); ctx.fill(); ctx.strokeStyle = css(col); ctx.lineWidth = 1.3; ctx.stroke();
    put(ctx, text, x + 10, y + 16.5, font, css(P.text), null, 0.3);
    if (who) put(ctx, who, x + 10, y + 32, wf, css(P.muted), null);
    ctx.globalAlpha = 1;
    D.occupy(x, y, x + w, y + h, "bubble");
  }

  drawFlow(D, f, dt) {
    if (f.kind === "refused") return this.drawRefused(D, f, dt);
    if (f.kind === "anon") return this.drawAnon(D, f, dt);
    if (f.kind === "threads" && !f.ev) return this.threads(D, f.lineId, f.targets, dt, 1);
    if (f.kind === "regrow") return this.drawRegrow(D, f, dt);
    if (f.kind === "miss") return this.drawMiss(D, f, dt);
    if (f.kind === "status") return this.drawStatus(D, f, dt);
    this.sounding(D, f, dt);
    if (f.kind === "write") return this.drawWrite(D, f, dt);
    this.arcs(D, f, dt);
    if (f.kind === "threads") this.asked(D, f, dt, true);
    if (f.kind === "links") this.asked(D, f, dt, false);
  }

  // 0 to 0.5 s: one ring spreads from the harbour across the sea
  sounding(D, f, dt) {
    if (dt > 0.7 || !this.motion) return;
    const { pane, ctx } = D, a = this.callerXY(pane, f), k = clamp(dt / 0.6);
    ctx.globalAlpha = 0.55 * (1 - k); ctx.strokeStyle = U.css(this.col(D, f)); ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(a.x, a.y, 16 + easeOut(k) * Math.min(520, 0.42 * pane.W), 0, TAU); ctx.stroke();
    ctx.globalAlpha = 1;
  }

  // arcs to everything served, ripples where they land, comets back, rank badges
  arcs(D, f, dt) {
    const { pane, ctx, P } = D, css = U.css, col = this.col(D, f), a = this.callerXY(pane, f), plan = this.plan(pane, f), M = pane.M;
    const k = pane.app.cam.k, gr = pane.glyphR(), tail = clamp(1 - (dt - (LIT - 1.5)) / 1.5), strong = css(col), add = D.night > 0.5;
    for (const g of plan.arcs) {
      const b = this.place(pane, g);
      if (!b) continue;
      const c = this.arc(pane, a, b), out = this.motion ? clamp((dt - g.start) / 0.4) : 1;
      if (out <= 0) continue;
      // the arc: drawn out, held faintly while its lines are lit, then gone
      const hold = clamp(1 - (dt - g.land - 0.5) / 0.9), rest = 0.22 * tail, al = Math.max(0.9 * hold, rest) * Math.max(0.5, 1 - g.i * 0.02);
      if (al > 0.01) {
        ctx.lineCap = "round";
        ctx.strokeStyle = css(P.bg, 0.5 * al); ctx.lineWidth = 4; strokeTo(ctx, c, 0, out);
        ctx.strokeStyle = css(col, al); ctx.lineWidth = hold > 0.05 ? (f.kind === "read" ? 2.6 : 2) : 1.2; strokeTo(ctx, c, 0, out);
        if (add && hold > 0.05) { ctx.globalCompositeOperation = "lighter"; ctx.strokeStyle = css(col, 0.35 * hold); ctx.lineWidth = 6; strokeTo(ctx, c, 0, out); ctx.globalCompositeOperation = "source-over"; }
        ctx.lineCap = "butt";
      }
      // landing: a ripple, and the footprint ring
      const since = dt - g.land;
      if (since >= 0) {
        if (since < 0.9 && this.motion && g.kind !== "source") {      // (a source's cell of the Record lights instead)
          const q = since / 0.9;
          ctx.globalAlpha = (1 - q) * 0.9; ctx.strokeStyle = strong; ctx.lineWidth = 2;
          ctx.beginPath(); ctx.arc(b.x, g.kind === "source" ? b.y - 2 : b.y, (g.kind === "note" ? b.r : 5) + 4 + 16 * easeOut(q), 0, TAU); ctx.stroke(); ctx.globalAlpha = 1;
        }
        if (g.kind === "note") {
          ctx.globalAlpha = 0.85 * tail * clamp(since / 0.25); ctx.strokeStyle = strong; ctx.lineWidth = g.whole || f.kind === "read" ? 2 : 1.2;
          ctx.beginPath(); ctx.arc(b.x, b.y, b.r + 2.5, 0, TAU); ctx.stroke(); ctx.globalAlpha = 1;
          if (add) { ctx.globalCompositeOperation = "lighter"; glowAt(ctx, strong, b.x, b.y, Math.min(60, b.r + 14 + 4 * Math.sqrt(g.lines.length)), 0.5 * tail * clamp(since / 0.25)); ctx.globalCompositeOperation = "source-over"; }
        } else if (g.kind === "code") {
          ctx.globalAlpha = tail; ctx.strokeStyle = strong; ctx.lineWidth = 1.6; ctx.strokeRect(b.x - 8, b.y - 8, 16, 16); ctx.globalAlpha = 1;
        }
        // comets carry the answer back (0.9 to 2.2 s)
        if (this.motion) {
          const kc = ease((dt - Math.max(0.9, g.land + 0.1) - 0.02 * g.i) / 0.9);
          if (kc > 0 && kc < 1) {
            ctx.globalCompositeOperation = add ? "lighter" : "source-over";
            for (let i = 0; i < 8; i++) { const kk = (1 - kc) + i * 0.02; if (kk >= 1) break; const q = bez(c, kk); glowAt(ctx, strong, q[0], q[1], 7 - i * 0.6, 0.9 * (1 - i / 8)); }
            ctx.globalCompositeOperation = "source-over";
          }
        }
      }
    }
    // rings round the served lines (the glyphs themselves are recoloured by the map)
    if (pane.M.lineR * k >= 3.2) for (const x of plan.lines) {
      if (x.quiet) continue;
      const al = (this.motion ? clamp((dt - x.at) / 0.25) : 1) * tail;
      if (al <= 0) continue;
      ctx.globalAlpha = 0.9 * al; ctx.strokeStyle = strong; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(pane.sx(x.l.x), pane.sy(x.l.y), pane.ringR(), 0, TAU); ctx.stroke(); ctx.globalAlpha = 1;
    }
    // commits of a history call stack outward from the file
    for (const x of plan.commits) {
      if (x.x === undefined) continue;
      const i = x.stack !== undefined ? x.stack : 0, al = clamp((dt - 0.9 - 0.08 * i) / 0.3) * clamp(1 - (dt - 6.5) / 0.8);
      if (al <= 0) continue;
      const px = pane.sx(x.x), py = pane.sy(x.y), r = 4;
      ctx.globalAlpha = al; ctx.fillStyle = css(P.panel); ctx.strokeStyle = strong; ctx.lineWidth = 1.4;
      ctx.beginPath(); ctx.moveTo(px, py - r); ctx.lineTo(px + r, py); ctx.lineTo(px, py + r); ctx.lineTo(px - r, py); ctx.closePath(); ctx.fill(); ctx.stroke();
      ctx.globalAlpha = 1;
    }
    if (plan.commits.length) {
      // one plate says how many, and how many of them came after the line was written: the
      // diamonds, the ticker and the caption then all give the same number
      const first = plan.commits.find(x => x.x !== undefined), al = clamp((dt - 1.1) / 0.3) * clamp(1 - (dt - 6.5) / 0.8);
      const code = plan.arcs.find(g => g.kind === "code"), cb = code && this.place(pane, code);
      if (first && al > 0) {
        const n = plan.commits.length, cid = code ? code.key : null;
        let since = -1;
        for (const e of (cid && M.inn.get(cid)) || []) if (e.k === "anc" && e.commit) { const i = plan.commits.findIndex(x => (x.id || "").endsWith(e.commit) || (x.label && e.commit.startsWith(String(x.label)))); if (i >= 0) since = Math.max(i, n - 1 - i); }
        const names = plan.commits.slice(0, 5).map(x => x.label).filter(Boolean).join("  ");
        const rows = [[U.plural(n, "commit") + " touched it" + (since > 0 && since < n ? " · " + since + " since the line was written" : ""), "600 11.5px " + SANS, P.text]];
        if (names) rows.push([names + (n > 5 ? "  …" : ""), "10.5px " + MONO, P.code]);
        this.rows(D, rows, cb ? cb.x : pane.sx(first.x), cb ? cb.y : pane.sy(first.y), P.code, { alpha: al, key: "commits|" + f.n, gap: 22 });
      }
    }
    // rank badges on the top five
    plan.badges.forEach((bd, i) => {
      const al = (this.motion ? clamp((dt - bd.g.land - 0.1) / 0.25) : 1) * tail;
      if (al <= 0 || bd.g.kind === "source") return;
      let x, y, spots;
      if (bd.l && bd.l.N) {
        // out on the rim of the line's note, on a leader from the line: numbers never sit on marks
        const sp = pane.rimSpot(bd.l, 8);
        if (!sp) return;
        const rr = pane.ringR(), d = Math.hypot(sp.x - sp.lx, sp.y - sp.ly) || 1;
        if (d > rr + 9) {
          ctx.globalAlpha = 0.8 * al; ctx.strokeStyle = strong; ctx.lineWidth = 1;
          ctx.beginPath(); ctx.moveTo(sp.lx + (sp.x - sp.lx) / d * rr, sp.ly + (sp.y - sp.ly) / d * rr); ctx.lineTo(sp.x - (sp.x - sp.lx) / d * 8, sp.y - (sp.y - sp.ly) / d * 8); ctx.stroke(); ctx.globalAlpha = 1;
        }
        x = sp.x; y = sp.y; spots = [[0, 0]];
      } else {
        const b = this.place(pane, bd.g); if (!b) return;
        x = b.x; y = b.y; const off = (b.r || 0) + 12;
        spots = [[0.71, -0.71], [-0.71, -0.71], [0.71, 0.71], [-0.71, 0.71], [1, 0], [-1, 0], [0, -1], [0, 1]].map(p => [p[0] * off, p[1] * off]);
      }
      for (const [ox, oy] of spots) {
        const bx = x + ox, by = y + oy;
        if (spots.length > 1 && pane.dynHit(bx - 9, by - 9, bx + 9, by + 9)) continue;
        ctx.globalAlpha = al;
        ctx.beginPath(); ctx.arc(bx, by, 8, 0, TAU); ctx.fillStyle = css(P.panel); ctx.fill(); ctx.strokeStyle = strong; ctx.lineWidth = 1.5; ctx.stroke();
        ctx.font = "600 10.5px " + SANS; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = strong; ctx.fillText(String(i + 1), bx, by + 0.5);
        ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"; ctx.globalAlpha = 1;
        D.occupy(bx - 9, by - 9, bx + 9, by + 9, "rank");
        break;
      }
    });
  }

  // links: light runs from what was asked about to each thing returned; with a line, the
  // evidence threads of that line
  asked(D, f, dt, isLine) {
    const { pane } = D, M = pane.M, a = f.ev.args || {};
    const id = isLine ? "l|" + a.vault + "|" + a.note + "|" + a.line_id : "n|" + a.vault + "|" + a.note;
    if (!M.thing(id)) return;
    const anchored = new Set(isLine ? (M.thing(id).anc || []).map(e => e.to) : []);
    const targets = (f.ev.touched || []).filter(x => x.id !== id && !x.new && !anchored.has(x.id) && !(isLine && M.thing(id).N && x.id === M.thing(id).N.id));
    this.threads(D, id, targets.map(x => x.id), dt - 0.7, isLine ? 1 : 0, f);
  }

  // threads between a line (or a note) and what it rests on. dir 1: into the line, in the
  // evidence colour (what its writer had read); dir 0: out of it, in the call's colour.
  threads(D, lineId, targets, dt, dir, f) {
    if (dt < 0) return;
    const { pane, ctx, P } = D, M = pane.M, css = U.css, end = M.thing(lineId);
    if (!end) return;
    const ex = pane.sx(end.x), ey = pane.sy(end.y), col = dir ? P.evidence : this.col(D, f), strip = pane.app.strip;
    const fade = clamp(1 - (dt - 5.2) / 1.2), seen = new Set();
    if (fade <= 0) return;
    // a line marked in place already shows these threads, routed clear of its words
    const sel = pane.app.state.sel, own = dir && f && f.kind === "threads" && sel && sel.type === "line" && sel.obj.id === lineId && !pane.plate;
    let i = 0;
    pane.behindText();
    for (const id of targets) {
      if (seen.has(id) || id === lineId) continue;
      seen.add(id);
      const t = M.thing(id);
      let b = null, src = false;
      if (t && t.type === "source") { const c = strip && strip.cellXY(id); if (c) { b = [c.x, c.top]; src = true; } }
      else if (t && t.x !== undefined) b = [pane.sx(t.x), pane.sy(t.y)];
      else if (f) { const x = (f.ev.touched || []).find(y => y.id === id); if (x && x.x !== undefined) b = [pane.sx(x.x), pane.sy(x.y)]; }
      if (!b) continue;
      const delay = i * 0.12; i++;
      const k = this.motion ? easeOut((dt - delay) / 0.6) : 1;
      if (k <= 0) continue;
      if (own) { if (src && strip) strip.flash(id, "evidence", fade * k); continue; }
      const from = dir ? b : [ex, ey], to = dir ? [ex, ey] : b;
      const mx = (from[0] + to[0]) / 2, my = (from[1] + to[1]) / 2, dx = to[0] - from[0], dy = to[1] - from[1];
      const c = src ? [from[0], from[1], dir ? from[0] : to[0], my, to[0], to[1]] : [from[0], from[1], mx - dy * 0.12, my + dx * 0.12, to[0], to[1]];
      ctx.lineCap = "round";
      ctx.strokeStyle = css(P.bg, 0.55 * fade); ctx.lineWidth = 3.4; strokeTo(ctx, c, 0, k);
      ctx.strokeStyle = css(col, 0.9 * fade); ctx.lineWidth = 1.4; strokeTo(ctx, c, 0, k);
      ctx.lineCap = "butt";
      if (this.motion) for (let n = 0; n < 2; n++) {
        const kc = ease((dt - delay - 0.3 - n * 0.4) / 1.0);
        if (kc > 0 && kc < 1) { const q = bez(c, kc); if (D.night > 0.5) ctx.globalCompositeOperation = "lighter"; glowAt(ctx, css(col), q[0], q[1], 5, 0.9 * fade); ctx.globalCompositeOperation = "source-over"; }
      }
      if (!src && k >= 1) { ctx.beginPath(); ctx.arc(b[0], b[1], t && t.type === "note" ? Math.max(5, t.r * pane.app.cam.k) + 2 : 6, 0, TAU); ctx.strokeStyle = css(col, 0.6 * fade); ctx.lineWidth = 1; ctx.stroke(); }
      if (src && strip) strip.flash(id, dir ? "evidence" : f && f.mine ? "gold" : "signal", fade * k);
    }
    ctx.restore();
    if (dir && dt > 0.6 && dt < 1.4 && this.motion) {
      const q = (dt - 0.6) / 0.8;
      ctx.globalAlpha = 1 - q; ctx.strokeStyle = css(P.evidence); ctx.lineWidth = 1.6; ctx.beginPath(); ctx.arc(ex, ey, 6 + 16 * q, 0, TAU); ctx.stroke(); ctx.globalAlpha = 1;
    }
  }

  // a line growing where it was written: scale 0 → 1.3 → 1 with a white flash
  grow(D, id, at, noteRing) {
    const { pane, ctx, P, t } = D, M = pane.M, l = M.lines.get(id), css = U.css;
    if (!l) return null;
    const x = pane.sx(l.x), y = pane.sy(l.y), g = t - at, gr = Math.max(pane.glyphR(), 3.2);
    if (noteRing && l.N && g >= 0 && g < 1.2) {
      const q = g / 1.2;
      ctx.globalAlpha = 1 - q; ctx.strokeStyle = css(inkOf(P, l.N.R || l.N.T)); ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(pane.sx(l.N.x), pane.sy(l.N.y), l.N.r * pane.app.cam.k + 3 + 10 * easeOut(q), 0, TAU); ctx.stroke(); ctx.globalAlpha = 1;
    }
    if (g < 0) return { x, y, l, g };
    const s = !this.motion ? 1 : g < 0.36 ? 1.3 * easeOut(g / 0.36) : 1.3 - 0.3 * ease((g - 0.36) / 0.24);
    if (g < 0.6) {
      const bg = l.N && l.N.T ? css(U.mix(P.foot, P.land, 0.5)) : css(P.land);
      drawGlyph(ctx, x, y, gr * Math.max(0.15, s), l, css(lineColor(P, M, l, pane.app.state.color)), bg, 0);
      if (this.motion) { ctx.globalCompositeOperation = D.night > 0.5 ? "lighter" : "source-over"; glowAt(ctx, css(P.evidence), x, y, 10 + 26 * (g / 0.6), 0.95 * (1 - g / 0.6)); ctx.globalCompositeOperation = "source-over"; }
    }
    const ring = clamp(1 - (g - 5.6) / 1);
    if (ring > 0) { ctx.globalAlpha = 0.95 * ring; ctx.strokeStyle = css(P.evidence); ctx.lineWidth = 1.6; ctx.beginPath(); ctx.arc(x, y, pane.ringR() + 1, 0, TAU); ctx.stroke(); ctx.globalAlpha = 1; }
    return { x, y, l, g };
  }
  evidenceOf(pane, id) {
    const M = pane.M, l = M.lines.get(id);
    if (!l) return [];
    const anchored = new Set((l.anc || []).map(e => e.to)), out = [];
    for (const e of M.out.get(id) || []) if (e.k === "ev" && !anchored.has(e.to) && !(l.N && e.to === l.N.id)) out.push(e.to);
    return out;
  }
  drawWrite(D, f, dt) {
    const { pane, ctx, P } = D, w = f.ev.write, M = pane.M, css = U.css;
    if (!w) return;
    const note = M.notes.get(w.note_id), a = this.callerXY(pane, f), col = this.col(D, f);
    if (note && note.x !== undefined) {
      const b = { x: pane.sx(note.x), y: pane.sy(note.y), r: Math.max(4, note.r * pane.app.cam.k) }, c = this.arc(pane, a, b), out = this.motion ? clamp((dt - 0.2) / 0.45) : 1;
      const hold = clamp(1 - (dt - 1.6) / 0.9);
      if (out > 0 && hold > 0) {
        ctx.lineCap = "round"; ctx.strokeStyle = css(P.bg, 0.5 * hold); ctx.lineWidth = 4.5; strokeTo(ctx, c, 0, out);
        ctx.strokeStyle = css(col, 0.9 * hold); ctx.lineWidth = 2.6; strokeTo(ctx, c, 0, out); ctx.lineCap = "butt";
      }
    }
    for (const lid of w.line_ids || []) {
      const id = "l|" + w.vault + "|" + w.note + "|" + lid, at = this.growAt(f, id, D.t), g = this.grow(D, id, at, true);
      if (!g) continue;
      const since = D.t - at, al = clamp(since / 0.3) * clamp((f.t0 + f.dur - D.t) / 0.8);
      if (since > 0.3) this.threads(D, id, this.evidenceOf(pane, id), since - 0.3, 1);
      if (al > 0) this.rows(D, [["a new line, written now", "600 11.5px " + SANS, P.text], [(g.l.prov || "stated") + " · by " + callerWords(g.l.chain && g.l.chain.length ? g.l.chain : [g.l.actor]), "500 11px " + SANS, P.muted]],
        g.x, g.y, P.evidence, { alpha: al, key: "new|" + id, r0: pane.ringR() + 2, gap: 12 });
    }
  }
  drawRegrow(D, f, dt) {
    const { pane, P } = D, g = this.grow(D, f.lineId, f.t0 + 0.9, true);
    if (!g) return;
    const since = dt - 0.9, al = clamp(since / 0.3) * clamp(1 - (dt - 8) / 0.8);
    if (since > 0.3) this.threads(D, f.lineId, this.evidenceOf(pane, f.lineId), since - 0.3, 1);
    if (al > 0 && !(pane.app.docked && pane.app.docked())) {      // (in a beat the pane's dock says it)
      // (the count is this reader's own: how many things the line rests on in this pane's graph)
      const read = (pane.M.out.get(f.lineId) || []).filter(e => e.k === "ev").length;
      this.rows(D, [[f.caption || "replayed: how this line was written", "600 11.5px " + SANS, P.text],
        [(g.l.prov || "stated") + " · by " + callerWords(g.l.chain && g.l.chain.length ? g.l.chain : [g.l.actor]), "500 11px " + SANS, P.muted],
        ["its writer had read " + U.plural(read, "thing") + " this reader may see", "600 11px " + SANS, P.evidence]],
        g.x, g.y, P.evidence, { alpha: al, key: "regrow|" + f.lineId, r0: pane.ringR() + 2, gap: 14 });
    }
  }

  // status: one pulse along the coast of every island the caller reads
  drawStatus(D, f, dt) {
    const { pane, ctx, P } = D, M = pane.M, k = pane.app.cam.k, dpr = pane.dpr, cam = pane.app.cam;
    const q = this.motion ? clamp(dt / 1.8) : 0.4, al = Math.sin(Math.PI * q);
    if (al <= 0) return;
    ctx.save();
    ctx.setTransform(k * dpr, 0, 0, k * dpr, (pane.W / 2 - cam.x * k) * dpr, (pane.H / 2 - cam.y * k) * dpr);
    ctx.strokeStyle = U.css(this.col(D, f), 0.9 * al); ctx.lineWidth = (2 + 3 * q) / k; ctx.lineJoin = "round";
    for (const v of M.readable) { const V = pane.T.vaults.get(v.id); if (V) ctx.stroke(V.path); }
    ctx.restore();
    const a = this.callerXY(pane, f);
    this.tag(D, "STATUS · " + U.plural(M.readable.length, "vault") + " readable", a.x, a.y, this.col(D, f), { alpha: clamp(dt / 0.2) * clamp(1 - (dt - 1.8) / 0.5), ink: P.text, r0: 16, angle: Math.PI / 2 });
  }

  // a call this lens may not see into: one grey ring from the middle of the largest island
  drawAnon(D, f, dt) {
    const { pane, ctx, P } = D, M = pane.M;
    let big = null;
    for (const v of M.readable) if (!big || v.r > big.r) big = v;
    const x = big ? pane.sx(big.x) : pane.W / 2, y = big ? pane.sy(big.y) : pane.H / 2, k = this.motion ? clamp(dt / 1.6) : 0.5;
    if (k >= 1) return;
    ctx.globalAlpha = 0.55 * (1 - k); ctx.strokeStyle = U.css(P.muted); ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(x, y, 20 + (big ? big.r * pane.app.cam.k * 1.1 : 180) * easeOut(k), 0, TAU); ctx.stroke(); ctx.globalAlpha = 1;
  }

  // nothing came back: the arc leaves and dies in the sea; a sealed vault stops it on its coast
  drawMiss(D, f, dt) {
    const { pane, ctx, P } = D, M = pane.M, css = U.css, a = this.callerXY(pane, f), v = f.ev.target_vault && M.vaultBy.get(f.ev.target_vault);
    const fade = clamp(1 - (dt - 2.6) / 0.7), al = clamp((dt - 0.3) / 0.2) * clamp(1 - (dt - 2.9) / 0.5), fr = pane.free();
    let b, text = f.ev.tool + ": " + f.tag, sealedHit = false;
    if (v) {
      const cx = pane.sx(v.x), cy = pane.sy(v.y), V = pane.T.vaults.get(v.id), rr = (V ? Math.min(V.bbox.x1 - V.bbox.x0, V.bbox.y1 - V.bbox.y0) / 2 : v.r * 0.8) * pane.app.cam.k;
      const d = Math.hypot(a.x - cx, a.y - cy) || 1;
      // (short of the coast by twice its pad: the cross stands in open water, on no badge and no shore)
      const off = rr + 2 * (v.sealed ? M.coastPad : v.pad) * pane.app.cam.k + 6;
      b = { x: cx + (a.x - cx) / d * off, y: cy + (a.y - cy) / d * off, r: 0 };
      if (v.sealed) { sealedHit = true; text = "sealed to " + (f.asker || "the caller"); }
    } else {
      // out over the open sea, towards the middle of the map and a little past the caller
      const cx = fr.l + fr.w / 2, cy = fr.t + fr.h / 2, d = Math.hypot(cx - a.x, cy - a.y) || 1, len = Math.min(170, d * 0.6);
      b = { x: a.x + (cx - a.x) / d * len + (cy - a.y) / d * 40, y: a.y + (cy - a.y) / d * len - (cx - a.x) / d * 40, r: 0 };
    }
    const c = this.arc(pane, a, b), out = this.motion ? easeOut(dt / 0.55) : 1;
    ctx.strokeStyle = css(P.error, 0.9 * fade); ctx.lineWidth = 2; ctx.setLineDash([5, 4]); ctx.lineCap = "round";
    // the unanswered arc thins out as it goes
    strokeTo(ctx, c, 0, out * (v ? 1 : 0.96));
    ctx.setLineDash([]); ctx.lineCap = "butt";
    const e = bez(c, out);
    if (out >= 1 || !this.motion) {
      ctx.lineWidth = 2.2;
      if (v) cross(ctx, b.x, b.y, 6);
      else { ctx.globalAlpha = fade * clamp(1 - (dt - 0.55) / 1.2); ctx.beginPath(); ctx.arc(e[0], e[1], 4 + 14 * clamp((dt - 0.55) / 1.2), 0, TAU); ctx.stroke(); ctx.globalAlpha = 1; }
    }
    if (al > 0) this.tag(D, text, b.x, b.y, P.error, { alpha: al, r0: 8, key: "miss|" + f.n, angle: sealedHit ? -Math.PI / 2 : Math.PI / 2 });
  }

  // a refused chain: the tie between the caller and whom it claimed to act for breaks
  drawRefused(D, f, dt) {
    const { pane, ctx, P } = D, M = pane.M, css = U.css, chain = f.ev.chain || [];
    const al = clamp(dt / 0.3) * clamp(1 - (dt - 5.4) / 0.9);
    if (al <= 0) return;
    let mid = null;
    for (let i = chain.length - 1; i > 0; i--) {
      const A0 = M.avatarBy.get(chain[i]), A1 = M.avatarBy.get(chain[i - 1]), p0 = A0 && pane.harbourXY(A0), p1 = A1 && pane.harbourXY(A1);
      if (!p0 || !p1) continue;
      const m = pane.seaBend(p0.x, p0.y, p1.x, p1.y, [0.2, -0.2, 0.4, -0.4, 0.65, -0.65, 0.95, -0.95, 1.3, -1.3]), c = [p0.x, p0.y, m[0], m[1], p1.x, p1.y];
      const reach = this.motion ? easeOut(dt / 0.5) : 1;
      ctx.globalAlpha = al; ctx.strokeStyle = css(P.error); ctx.lineWidth = 2.2; ctx.setLineDash([6, 4]);
      pane.behindText();
      strokeTo(ctx, c, 0, 0.44 * reach); strokeTo(ctx, c, 1 - 0.44 * reach, 1);
      ctx.restore();
      ctx.globalAlpha = al; ctx.strokeStyle = css(P.error);
      ctx.setLineDash([]);
      mid = bez(c, 0.5);
      if (reach > 0.9) { ctx.lineWidth = 2.4; cross(ctx, mid[0], mid[1], 6.5); }
      for (const p of [p0, p1]) { ctx.beginPath(); ctx.arc(p.x, p.y, 15.5, 0, TAU); ctx.lineWidth = 2; ctx.stroke(); }
      ctx.globalAlpha = 1;
    }
    const a = this.callerXY(pane, f), p = mid || [a.x, a.y];
    if (!mid && a.known) { ctx.globalAlpha = al; ctx.strokeStyle = css(P.error); ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(a.x, a.y, 15.5, 0, TAU); ctx.stroke(); cross(ctx, a.x + 18, a.y - 18, 5); ctx.globalAlpha = 1; }
    // what was refused, and under it the server's own words; both stand clear above the broken tie
    // what was refused, as the chain it claimed (person › agent, as the lens chip writes one), and
    // under it the server's own words in full
    const msg = f.ev.message ? String(f.ev.message).replace(/^exograph:\s*/, "").replace(/^cannot start [^:]+:[^:]+:\s*/, "") : "";
    if (pane.app.docked && pane.app.docked()) { this.tag(D, "refused", p[0], p[1], P.error, { alpha: al, key: "refused|" + f.n, r0: 9, gap: 8 }); return; }      // (the words are in the pane's dock)
    const mf = "500 11px " + SANS, room = Math.min(380, pane.free().w - 60);
    const rows = [["refused chain   " + chain.join(" › "), "600 11.5px " + SANS, P.error]].concat(msg ? wrap(ctx, mf, msg, [room, room, room], 3).map(t => [t, mf, P.text]) : []);
    this.rows(D, rows, p[0], p[1], P.error, { alpha: al, key: "refused|" + f.n, r0: 9, gap: 10 });
  }

  // an anchor a history or symbol call has reached: the tie shows, and says so if the code moved on
  drawReveals(D) {
    const { pane, ctx, P, t } = D, M = pane.M, css = U.css;
    for (const [key, at] of this.reveal) {
      const [idx, ...rest] = key.split("|");
      if (+idx !== pane.index || t < at) continue;
      const cid = rest.join("|"), c = M.codeBy.get(cid);
      if (!c) continue;
      for (const e of M.inn.get(cid) || []) {
        if (e.k !== "anc") continue;
        const l = M.lines.get(e.from);
        if (!l) continue;
        const sel = pane.app.state.sel;
        if (sel && sel.type === "line" && sel.obj === l) continue;          // marked in place: the selection draws this tie and says it
        const k = this.motion ? clamp((t - at) / 0.6) : 1, changed = e.drift === "changed";
        const ax = pane.sx(l.x), ay = pane.sy(l.y), bx = pane.sx(c.x), by = pane.sy(c.y), sb = pane.seaBend(ax, ay, bx, by), mx = sb[0], my = sb[1];
        pane.behindText();
        ctx.beginPath(); ctx.moveTo(ax, ay); ctx.quadraticCurveTo(mx, my, bx, by);
        ctx.strokeStyle = css(P.bg, 0.6 * k); ctx.lineWidth = 4; ctx.stroke();
        ctx.strokeStyle = css(changed ? P.changed : P.anchor, k); ctx.lineWidth = 1.8; ctx.setLineDash(changed ? [6, 4] : [1.5, 3.5]); ctx.stroke(); ctx.setLineDash([]);
        ctx.restore();
        ctx.beginPath(); ctx.arc(ax, ay, pane.ringR() + 1, 0, TAU); ctx.strokeStyle = css(changed ? P.changed : P.anchor, k); ctx.lineWidth = 1.6; ctx.stroke();
        if (changed && this.motion && t - at < 1.2) { const q = (t - at) / 1.2; ctx.globalAlpha = 1 - q; ctx.beginPath(); ctx.arc(bx, by, 6 + 22 * q, 0, TAU); ctx.stroke(); ctx.globalAlpha = 1; }
        if (changed) this.tag(D, (e.symbol ? e.symbol + " · " : "") + "the code has changed since this was written", 0.25 * ax + 0.5 * mx + 0.25 * bx, 0.25 * ay + 0.5 * my + 0.25 * by, P.changed, { alpha: k, key: "chg|" + l.id, gap: 8 });
      }
    }
  }
}
