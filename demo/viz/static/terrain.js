// Coasts and borders. The server places every disc; this module only derives outlines
// from them: one land field per vault (the smooth union of its district discs, inflated
// by the coast pad and warped by seeded noise), contoured with marching squares; inside
// it a warped power diagram of the district discs, merged by territory. A sealed vault is
// one disc drawn from its slot radius alone, an empty one a small plain disc. The seed is
// a hash of the organisation's name, so a root always draws the same coast.
import { U } from "./model.js";

function h2(ix, iy, seed) {
  let h = Math.imul(ix, 374761393) ^ Math.imul(iy, 668265263) ^ Math.imul(seed, 1274126177);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}
function noise(x, y, seed) {            // value noise in [0, 1)
  const ix = Math.floor(x), iy = Math.floor(y);
  let fx = x - ix, fy = y - iy;
  fx = fx * fx * fx * (fx * (fx * 6 - 15) + 10); fy = fy * fy * fy * (fy * (fy * 6 - 15) + 10);
  const a = h2(ix, iy, seed), b = h2(ix + 1, iy, seed), c = h2(ix, iy + 1, seed), d = h2(ix + 1, iy + 1, seed);
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
}
function fbm(x, y, seed, oct) {         // about [-1, 1]
  let s = 0, a = 1, n = 0;
  for (let o = 0; o < oct; o++) { s += a * (noise(x, y, seed + o * 17) * 2 - 1); n += a; a *= 0.5; x *= 2.03; y *= 2.03; }
  return s / n;
}

// marching squares, directed so rings wind one way. F: {x0, y0, w, h, data} on the grid.
function segments(F, level) {
  const w = F.w, h = F.h, d = F.data, W2 = w + 2, out = [];
  const val = (i, j) => (i < 0 || j < 0 || i >= w || j >= h) ? -1e4 : d[j * w + i];
  const px = [0, 0, 0, 0], py = [0, 0, 0, 0], pk = [0, 0, 0, 0], typ = [0, 0, 0, 0];
  for (let j = -1; j < h; j++) for (let i = -1; i < w; i++) {
    const a = val(i, j) - level, b = val(i + 1, j) - level, c = val(i + 1, j + 1) - level, dd = val(i, j + 1) - level;
    const ia = a > 0, ib = b > 0, ic = c > 0, id = dd > 0;
    if (ia === ib && ib === ic && ic === id) continue;
    let n = 0;
    if (ia !== ib) { const t = a / (a - b); px[n] = i + t; py[n] = j; pk[n] = ((j + 1) * W2 + i + 1) * 2; typ[n++] = ia ? 1 : 0; }
    if (ib !== ic) { const t = b / (b - c); px[n] = i + 1; py[n] = j + t; pk[n] = ((j + 1) * W2 + i + 2) * 2 + 1; typ[n++] = ib ? 1 : 0; }
    if (ic !== id) { const t = c / (c - dd); px[n] = i + 1 - t; py[n] = j + 1; pk[n] = ((j + 2) * W2 + i + 1) * 2; typ[n++] = ic ? 1 : 0; }
    if (id !== ia) { const t = dd / (dd - a); px[n] = i; py[n] = j + 1 - t; pk[n] = ((j + 1) * W2 + i + 1) * 2 + 1; typ[n++] = id ? 1 : 0; }
    const centreIn = n === 4 ? (a + b + c + dd) > 0 : true;
    for (let e = 0; e < n; e++) {
      if (typ[e] !== 1) continue;
      const t = centreIn ? (e + 1) % n : (e + n - 1) % n;
      out.push([px[e], py[e], px[t], py[t], pk[e], pk[t]]);
    }
  }
  return out;
}
function stitch(segs, F, G) {
  const byStart = new Map();
  for (let i = 0; i < segs.length; i++) byStart.set(segs[i][4], i);
  const used = new Uint8Array(segs.length), rings = [];
  const X = i => G.X0 + (F.x0 + i) * G.S, Y = j => G.Y0 + (F.y0 + j) * G.S;
  for (let i0 = 0; i0 < segs.length; i0++) {
    if (used[i0]) continue;
    const pts = [X(segs[i0][0]), Y(segs[i0][1])];
    let i = i0, closed = false;
    while (i !== undefined && !used[i]) {
      used[i] = 1;
      const nx = byStart.get(segs[i][5]);
      if (nx === i0) { closed = true; break; }
      pts.push(X(segs[i][2]), Y(segs[i][3]));
      i = nx;
    }
    if (closed && pts.length >= 6) rings.push(pts);
  }
  return rings;
}
function ringArea(p) {
  let a = 0;
  for (let i = 0, n = p.length; i < n; i += 2) { const j = (i + 2) % n; a += p[i] * p[j + 1] - p[j] * p[i + 1]; }
  return a / 2;
}
function chaikin(p) {                   // one round of corner cutting on a closed ring
  const n = p.length, out = new Array(n * 2);
  for (let i = 0, o = 0; i < n; i += 2) {
    const j = (i + 2) % n;
    out[o++] = 0.75 * p[i] + 0.25 * p[j]; out[o++] = 0.75 * p[i + 1] + 0.25 * p[j + 1];
    out[o++] = 0.25 * p[i] + 0.75 * p[j]; out[o++] = 0.25 * p[i + 1] + 0.75 * p[j + 1];
  }
  return out;
}
function bboxOf(rs) {
  let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
  for (const p of rs) for (let i = 0; i < p.length; i += 2) {
    if (p[i] < a) a = p[i]; if (p[i] > c) c = p[i]; if (p[i + 1] < b) b = p[i + 1]; if (p[i + 1] > d) d = p[i + 1];
  }
  return { x0: a, y0: b, x1: c, y1: d };
}
export function ringPath(rings) {
  const p = new Path2D();
  for (const r of rings) { p.moveTo(r[0], r[1]); for (let i = 2; i < r.length; i += 2) p.lineTo(r[i], r[i + 1]); p.closePath(); }
  return p;
}
// An outline with every step-th corner. Corners closer on screen than a few pixels cost a
// stroke far more than they show, so the map is drawn with the outline that suits its zoom.
export function thin(r, step) {
  const n = r.length / 2, st = Math.max(1, Math.min(step, Math.floor(n / 10)));
  if (st <= 1) return r;
  const o = [];
  for (let i = 0; i < n; i += st) o.push(r[2 * i], r[2 * i + 1]);
  return o;
}
export function loPath(rings, step) { return ringPath(rings.map(r => thin(r, step))); }
// The outline moved d inside itself: a region's border is stroked along this, so that it
// lies wholly on the region's own ground without a clip (a clip per region is the dearest
// thing in a frame of many islands).
export function insetPath(rings, d, step) {
  const p = new Path2D();
  for (const r0 of rings) {
    const r = thin(r0, step || 1), n = r.length / 2;
    if (n < 3) continue;
    // which side is inside: try the left of the longest edge
    let bi = 0, bl = -1;
    for (let i = 0; i < n; i++) { const j = (i + 1) % n, l = Math.hypot(r[2 * j] - r[2 * i], r[2 * j + 1] - r[2 * i + 1]); if (l > bl) { bl = l; bi = i; } }
    const bj = (bi + 1) % n, ex = (r[2 * bj] - r[2 * bi]) / (bl || 1), ey = (r[2 * bj + 1] - r[2 * bi + 1]) / (bl || 1);
    const mx = (r[2 * bi] + r[2 * bj]) / 2, my = (r[2 * bi + 1] + r[2 * bj + 1]) / 2, e = Math.min(d, bl) * 0.5 + 1e-3;
    const s = inRings(rings, mx - ey * e, my + ex * e) ? 1 : -1;
    for (let i = 0; i < n; i++) {
      const a = (i + n - 1) % n, b = (i + 1) % n;
      let ux = r[2 * i] - r[2 * a], uy = r[2 * i + 1] - r[2 * a + 1], vx = r[2 * b] - r[2 * i], vy = r[2 * b + 1] - r[2 * i + 1];
      const lu = Math.hypot(ux, uy) || 1, lv = Math.hypot(vx, vy) || 1;
      ux /= lu; uy /= lu; vx /= lv; vy /= lv;
      let nx = -(uy + vy), ny = ux + vx;
      const ln = Math.hypot(nx, ny);
      if (ln < 1e-6) { nx = -uy; ny = ux; } else { nx /= ln; ny /= ln; }
      const c = Math.max(0.5, nx * -uy + ny * ux), k = s * d / c;       // (a mitre, held to twice the inset at a sharp corner)
      const x = r[2 * i] + nx * k, y = r[2 * i + 1] + ny * k;
      if (i) p.lineTo(x, y); else p.moveTo(x, y);
    }
    p.closePath();
  }
  return p;
}
export function inRings(rings, x, y) {
  let c = false;
  for (const p of rings) for (let i = 0, n = p.length; i < n; i += 2) {
    const j = (i + 2) % n, yi = p[i + 1], yj = p[j + 1];
    if ((yi > y) !== (yj > y) && x < (p[j] - p[i]) * (y - yi) / (yj - yi) + p[i]) c = !c;
  }
  return c;
}

export function buildTerrain(M) {
  const t0 = performance.now();
  let T = null;
  // The warp is scaled down and the map rebuilt in the rare case that it carried a note
  // over a border: every written note's centre must lie inside its territory's ring, and
  // inside its own district's where the territory is divided.
  for (const scale of [1, 0.5, 0.2, 0]) {
    T = build(M, scale);
    if (!T.outside) break;
  }
  T.ms = performance.now() - t0;
  return T;
}

function build(M, warpScale) {
  const seed = U.hash(M.org || "atlas") & 0xffff;
  // (pad: the least width of a coast; an island's own, v.pad, grows with the island)
  const Uu = 0.62 * M.minGap / 1.67, pad = M.coastPad;
  let padMax = pad;
  for (const v of M.vaults) if (!v.sealed && v.terrs.length && v.pad > padMax) padMax = v.pad;
  const b = M.bounds, margin = 3 * padMax + 8 * Uu;
  const world = { x0: b[0] - margin, y0: b[1] - margin, x1: b[2] + margin, y1: b[3] + margin };
  // 640 by 420 cells hold a memory of up to a few hundred vaults; a much larger one (?stress) gets a
  // finer grid, up to three times, so that its islands keep their shape
  const fine = U.clamp(Math.sqrt(M.vaults.length / 240), 1, 3);
  const S = Math.max((world.x1 - world.x0) / (640 * fine), (world.y1 - world.y0) / (420 * fine));
  const GW = Math.ceil((world.x1 - world.x0) / S) + 1, GH = Math.ceil((world.y1 - world.y0) / S) + 1;
  const G = { X0: world.x0, Y0: world.y0, S, GW, GH };
  const WX = new Float32Array(GW * GH), WY = new Float32Array(GW * GH), CN = new Float32Array(GW * GH);
  const done = new Uint8Array(GW * GH);
  const a1 = 3.3 * Uu * warpScale, a2 = 1.9 * Uu * warpScale, a3 = 0.9 * Uu * warpScale;
  const l1 = 70 * Uu, l2 = 23 * Uu, l3 = 8.5 * Uu;
  function prep(F) {                    // warp and coast noise, only where a field needs them
    for (let j = F.y0; j < F.y0 + F.h; j++) for (let i = F.x0; i < F.x0 + F.w; i++) {
      const k = j * GW + i;
      if (done[k]) continue;
      done[k] = 1;
      const x = G.X0 + i * S, y = G.Y0 + j * S;
      WX[k] = x + a1 * (noise(x / l1, y / l1, seed + 11) * 2 - 1) + a2 * (noise(x / l2, y / l2, seed + 12) * 2 - 1) + a3 * (noise(x / l3, y / l3, seed + 13) * 2 - 1);
      WY[k] = y + a1 * (noise(x / l1 + 31.7, y / l1 - 12.3, seed + 23) * 2 - 1) + a2 * (noise(x / l2, y / l2, seed + 24) * 2 - 1) + a3 * (noise(x / l3, y / l3, seed + 25) * 2 - 1);
      CN[k] = 0.62 * fbm(x / (95 * Uu), y / (95 * Uu), seed + 5, 2) + 0.38 * fbm(x / (30 * Uu), y / (30 * Uu), seed + 7, 4);
    }
  }
  const rectOf = (ax0, ay0, ax1, ay1) => {
    const i0 = Math.max(0, Math.floor((ax0 - G.X0) / S)), j0 = Math.max(0, Math.floor((ay0 - G.Y0) / S));
    const i1 = Math.min(GW - 1, Math.ceil((ax1 - G.X0) / S)), j1 = Math.min(GH - 1, Math.ceil((ay1 - G.Y0) / S));
    return { x0: i0, y0: j0, w: Math.max(1, i1 - i0 + 1), h: Math.max(1, j1 - j0 + 1) };
  };
  const rings = (F, level, minArea) => stitch(segments(F, level), F, G)
    .filter(p => Math.abs(ringArea(p)) >= (minArea || 0)).map(p => chaikin(chaikin(p)));
  // per row of a field: the longest run that is at least `thr` inside; label placement reads these
  function runsOf(F, thr) {
    const out = [];
    let area = 0, sx = 0, sy = 0;
    for (let j = 0; j < F.h; j++) {
      let best = 0, bl = -1, cur = 0;
      for (let i = 0; i <= F.w; i++) {
        const f = i < F.w ? F.data[j * F.w + i] : -1;
        if (f > 0 && i < F.w) { area++; sx += i; sy += j; }
        if (f > thr) cur++;
        else { if (cur > best) { best = cur; bl = i - cur; } cur = 0; }
      }
      if (best > 0) out.push({ y: G.Y0 + (F.y0 + j) * S, x0: G.X0 + (F.x0 + bl) * S, x1: G.X0 + (F.x0 + bl + best - 1) * S });
    }
    return { runs: out, area: area * S * S, cx: area ? G.X0 + (F.x0 + sx / area) * S : 0, cy: area ? G.Y0 + (F.y0 + sy / area) * S : 0 };
  }
  // warped power cells of `regs` (each a list of discs) inside the field P
  function partition(regs, P) {
    const n = regs.length;
    if (n === 1) return [P];
    const cs = [], owner = [];
    regs.forEach((r, i) => { for (const q of r) { cs.push(q); owner.push(i); } });
    const nc = cs.length, cx = new Float64Array(nc), cy = new Float64Array(nc), cr2 = new Float64Array(nc);
    for (let q = 0; q < nc; q++) { cx[q] = cs[q].x; cy[q] = cs[q].y; cr2[q] = cs[q].r * cs[q].r; }
    const N = P.w * P.h;
    const fields = regs.map(() => ({ x0: P.x0, y0: P.y0, w: P.w, h: P.h, data: new Float32Array(N).fill(-S) }));
    const m = new Float64Array(n), am = new Int32Array(n);
    for (let j = 0; j < P.h; j++) for (let i = 0; i < P.w; i++) {
      const kk = j * P.w + i, pf = P.data[kk];
      if (pf < -3 * S) { for (let a = 0; a < n; a++) fields[a].data[kk] = pf; continue; }
      const k = (j + P.y0) * GW + i + P.x0, wx = WX[k], wy = WY[k];
      m.fill(1e15);
      for (let q = 0; q < nc; q++) {
        const dx = wx - cx[q], dy = wy - cy[q], pd = dx * dx + dy * dy - cr2[q], o = owner[q];
        if (pd < m[o]) { m[o] = pd; am[o] = q; }
      }
      let b1 = 0, b2 = -1;
      for (let a = 1; a < n; a++) if (m[a] < m[b1]) b1 = a;
      for (let a = 0; a < n; a++) if (a !== b1 && (b2 < 0 || m[a] < m[b2])) b2 = a;
      for (let a = 0; a < n; a++) {
        if (a === b1) continue;
        const g = (m[b1] - m[a]) / (2 * Math.hypot(cx[am[b1]] - cx[am[a]], cy[am[b1]] - cy[am[a]]) + 1e-9);
        fields[a].data[kk] = Math.min(pf, g);
      }
      const g1 = (m[b2] - m[b1]) / (2 * Math.hypot(cx[am[b2]] - cx[am[b1]], cy[am[b2]] - cy[am[b1]]) + 1e-9);
      fields[b1].data[kk] = Math.min(pf, g1);
    }
    return fields;
  }

  const out = { G, world, vaults: new Map(), terr: new Map(), dist: new Map(), shelf: null, outside: 0, warpScale };
  const bath = { x0: 0, y0: 0, w: GW, h: GH, data: new Float32Array(GW * GH).fill(-1e4) };
  const thr = 0.25 * M.minGap;
  for (const v of M.vaults) {
    const land = !v.sealed && v.terrs.length > 0;
    let cs, amp, base;
    const vp = land ? v.pad : pad;
    if (land) {
      cs = []; for (const t of v.terrs) { for (const d of t.dists) cs.push({ x: d.x, y: d.y, r: d.r + vp }); for (const c of t.caps || []) cs.push({ x: c[0], y: c[1], r: c[2] + vp }); }
      amp = 0.9 * vp; base = 0.22;
    } else {
      // sealed, or nothing written: a token of one size for its kind (the layout's)
      cs = [{ x: v.x, y: v.y, r: v.token - 0.3 * pad }];
      amp = 0.5 * pad; base = 0.4;
    }
    let ax0 = Infinity, ay0 = Infinity, ax1 = -Infinity, ay1 = -Infinity;
    for (const c of cs) { ax0 = Math.min(ax0, c.x - c.r); ax1 = Math.max(ax1, c.x + c.r); ay0 = Math.min(ay0, c.y - c.r); ay1 = Math.max(ay1, c.y + c.r); }
    const F = rectOf(ax0 - margin, ay0 - margin, ax1 + margin, ay1 + margin);
    F.data = new Float32Array(F.w * F.h);
    prep(F);
    const kS = 5.5 * Uu, floor = land ? -0.8 * vp : -1e9, toShelf = pad / vp;
    for (let j = 0; j < F.h; j++) for (let i = 0; i < F.w; i++) {
      const k = (j + F.y0) * GW + i + F.x0, wx = WX[k], wy = WY[k];
      let mx = -1e9;
      for (let q = 0; q < cs.length; q++) { const l = cs[q].r - Math.hypot(wx - cs[q].x, wy - cs[q].y); if (l > mx) mx = l; }
      let s = 0;
      for (let q = 0; q < cs.length; q++) { const l = cs[q].r - Math.hypot(wx - cs[q].x, wy - cs[q].y); s += Math.exp((l - mx) / kS); }
      const f = mx + kS * Math.log(s) + Math.max(floor, (CN[k] * 1.5 + base) * amp);
      F.data[j * F.w + i] = f;
      // (the shelf lies 1.2 coast widths out from each island, whatever that island's width)
      if (f * toShelf > bath.data[k]) bath.data[k] = f * toShelf;
    }
    // no lakes: sea that the open sea does not reach is land (a gap between folders is not water)
    if (land) {
      const N = F.w * F.h, seen = new Uint8Array(N), stack = [];
      const push = k => { if (!seen[k] && F.data[k] <= 0) { seen[k] = 1; stack.push(k); } };
      for (let i = 0; i < F.w; i++) { push(i); push((F.h - 1) * F.w + i); }
      for (let j = 0; j < F.h; j++) { push(j * F.w); push(j * F.w + F.w - 1); }
      while (stack.length) {
        const k = stack.pop(), i = k % F.w, j = (k - i) / F.w;
        if (i > 0) push(k - 1); if (i < F.w - 1) push(k + 1); if (j > 0) push(k - F.w); if (j < F.h - 1) push(k + F.w);
      }
      for (let k = 0; k < N; k++) if (!seen[k] && F.data[k] <= 0.3 * S) F.data[k] = 0.3 * S;
    }
    const coast = rings(F, 0, 2.5 * S * S);
    const V = { coast, path: ringPath(coast), bbox: coast.length ? bboxOf(coast) : { x0: v.x - v.r, y0: v.y - v.r, x1: v.x + v.r, y1: v.y + v.r },
                land, harbour: new Map() };
    out.vaults.set(v.id, V);
    // harbours: the first sea along each identity's angle from the island's centre
    const at = (x, y) => {
      const i = Math.round((x - G.X0) / S) - F.x0, j = Math.round((y - G.Y0) / S) - F.y0;
      return (i < 0 || j < 0 || i >= F.w || j >= F.h) ? -1 : F.data[j * F.w + i];
    };
    const cxv = land ? (V.bbox.x0 + V.bbox.x1) / 2 : v.x, cyv = land ? (V.bbox.y0 + V.bbox.y1) / 2 : v.y;
    for (const a of v.avatars) {
      const ux = Math.cos(a.ang), uy = Math.sin(a.ang);
      let t = Math.hypot(V.bbox.x1 - V.bbox.x0, V.bbox.y1 - V.bbox.y0) / 2 + 2 * S;
      while (t > 0 && at(cxv + ux * t, cyv + uy * t) <= 0) t -= S * 0.5;
      V.harbour.set(a.id, { x: cxv + ux * t, y: cyv + uy * t, ux, uy });
    }
    if (!land) continue;
    // (a folder's ground: its districts' discs, and the cap over its name's plate)
    const tf = partition(v.terrs.map(t => t.dists.map(d => ({ x: d.x, y: d.y, r: d.r })).concat((t.caps || []).map(c => ({ x: c[0], y: c[1], r: c[2] })))), F);
    v.terrs.forEach((t, idx) => {
      const Fd = tf[idx];
      const rs = rings(Fd, 0, 1.5 * S * S);
      const info = runsOf(Fd, thr);
      const R = { rings: rs, path: ringPath(rs), bbox: rs.length ? bboxOf(rs) : { x0: t.x - t.r, y0: t.y - t.r, x1: t.x + t.r, y1: t.y + t.r },
                  runs: info.runs, area: info.area, cx: info.cx, cy: info.cy, dpath: null };
      out.terr.set(t.id, R);
      if (t.dists.length > 1) {
        const df = partition(t.dists.map(d => [{ x: d.x, y: d.y, r: d.r }]), Fd);
        const all = [];
        t.dists.forEach((d, di) => {
          const drs = rings(df[di], 0, 1.5 * S * S);
          const dinfo = runsOf(df[di], thr);
          out.dist.set(d.id, { rings: drs, path: ringPath(drs), bbox: drs.length ? bboxOf(drs) : null, runs: dinfo.runs, area: dinfo.area, cx: dinfo.cx, cy: dinfo.cy });
          for (const r of drs) all.push(r);
          // (a note stands on its own sub-folder's ground too, or the warp is eased as above)
          for (const n of d.written) if (!inRings(drs, n.x, n.y)) out.outside++;
        });
        R.dpath = ringPath(all);
      }
      for (const n of t.written) if (!inRings(rs, n.x, n.y)) out.outside++;
    });
  }
  out.shelfRings = rings(bath, -1.2 * pad, 4 * S * S);
  out.shelf = ringPath(out.shelfRings);
  // (each ring of the shelf with its box, so that a frame draws only the ones in view)
  out.shelfParts = out.shelfRings.map(r => ({ rings: [r], bbox: bboxOf([r]), path: ringPath([r]) }));
  return out;
}
