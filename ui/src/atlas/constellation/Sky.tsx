import { useLayoutEffect, useRef, useState } from 'react';
import { useTheme } from '../../theme/theme-context';
import { traversal, type Network, type Star } from './network';

const origin = { x: 0, y: 0, k: 1 };
export function Sky({
  graph,
  focus,
  pick,
}: {
  graph: Network;
  focus: Star | undefined;
  pick: (s: Star | null) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const { reducedMotion } = useTheme();
  const [replay, restart] = useState(0);
  const [paused, setPaused] = useState(false);
  const moving = !paused && !reducedMotion;
  const [view, move] = useState(origin);
  const [hover, setHover] = useState('');
  const pointer = useRef({ x: 0, y: 0 });
  const time = useRef(0);
  const births = useRef(new Map<string, number>());
  const positions = useRef(new Map<Star, { x: number; y: number }>());
  const drag = useRef<{ x: number; y: number; dx: number; dy: number; moved: boolean } | null>(
    null,
  );
  const active = graph.stars.get(hover) ?? focus;
  function replayGraph() {
    const order = traversal(graph, focus);
    const duration = Math.min(22, Math.max(3, order.length / 55));
    births.current = new Map(
      order.map((s, i) => [s.key, time.current + (duration * i) / order.length]),
    );
    setPaused(false);
    setHover('');
    move(origin);
    restart((n) => n + 1);
  }
  function zoom(by: number) {
    move((v) => {
      const k = Math.max(0.5, Math.min(9, v.k * by));
      return { k, x: (v.x * k) / v.k, y: (v.y * k) / v.k };
    });
  }
  function hit(x: number, y: number) {
    const box = canvas.current?.getBoundingClientRect();
    if (!box) return null;
    let found: Star | null = null,
      best = 16;
    for (const [star, p] of positions.current) {
      if (!reducedMotion && (births.current.get(star.key) ?? 0) > time.current) continue;
      const d = Math.hypot(p.x - x + box.left, p.y - y + box.top);
      if (d < best) {
        best = d;
        found = star;
      }
    }
    return found;
  }
  useLayoutEffect(() => {
    const el = canvas.current;
    const c = el?.getContext('2d');
    if (!el || !c) return;
    const born = new Map<string, number>();
    for (const p of graph.points)
      born.set(
        p.key,
        reducedMotion
          ? -10
          : (births.current.get(p.key) ?? (moving ? time.current + p.phase * 0.12 : -10)),
      );
    births.current = born;
    const coords = new Map(graph.points.map((s) => [s, { x: 0, y: 0 }]));
    positions.current = coords;
    let w = 0,
      h = 0,
      frame = 0,
      last = 0;
    const dot = (x: number, y: number, r: number, alpha: number) => {
      c.globalAlpha = alpha;
      c.beginPath();
      c.arc(x, y, r, 0, Math.PI * 2);
      c.fill();
    };
    const palette = getComputedStyle(el);
    const edge = palette.getPropertyValue('--sky-edge').trim();
    const node = palette.getPropertyValue('--sky-node').trim();
    const draw = () => {
      c.strokeStyle = edge;
      c.fillStyle = node;
      const size = Math.min(w * 0.97, h * 1.12);
      const unit = Math.min(
        2.8,
        Math.max(0.86, size / 675) * Math.sqrt(view.k) * (graph.points.length < 150 ? 1.5 : 0.84),
      );
      const t = time.current;
      c.clearRect(0, 0, w, h);
      for (const [s, p] of coords) {
        const a = 0.07 * Math.sin(t * 0.22) + 0.18 * s.z + 0.06 * pointer.current.x;
        const x = s.x * size,
          y = s.y * size * 0.8;
        const progress = !reducedMotion
          ? Math.min(1, Math.max(0, (t - (born.get(s.key) ?? 0)) * 1.45))
          : 1;
        const k = view.k * (1 - 0.46 * (1 - progress) ** 3);
        p.x =
          w / 2 +
          view.x +
          k *
            (x * Math.cos(a) -
              y * Math.sin(a) +
              size *
                (s.z * (0.047 * Math.sin(t * 0.25) + pointer.current.x * 0.04) +
                  0.015 * Math.sin(t * 0.15 + s.phase)));
        p.y =
          h / 2 +
          view.y +
          k *
            (y * Math.cos(a) +
              x * Math.sin(a) +
              size *
                (s.z * (0.055 * Math.cos(t * 0.26) + pointer.current.y * 0.04) +
                  0.016 * Math.cos(t * 0.46 + s.phase)));
      }
      for (const { a, b } of graph.edges) {
        const u = coords.get(a),
          v = coords.get(b);
        if (!u || !v || t < (born.get(a.key) ?? 0) || t < (born.get(b.key) ?? 0)) continue;
        const dx = v.x - u.x,
          dy = v.y - u.y;
        const x = (u.x + v.x) / 2 - dy * 0.11,
          y = (u.y + v.y) / 2 + dx * 0.11;
        const hot = active === a || active === b;
        c.globalAlpha = hot
          ? 0.88
          : active
            ? 0.052
            : Math.hypot(dx, dy) > size * 0.34
              ? 0.115
              : 0.255;
        c.lineWidth = (hot ? 1.18 : 0.64) * unit;
        c.beginPath();
        c.moveTo(u.x, u.y);
        c.quadraticCurveTo(x, y, v.x, v.y);
        c.stroke();
        const f =
          (t * 0.62 + a.phase * 13.79 + b.phase * 7.67) %
          (hot ? 2 : graph.edges.length < 150 ? 6 : 21);
        if (!moving || f >= 1 || (active && !hot)) continue;
        for (let i = 0; i < 9; i++) {
          const q = f - i * 0.018;
          if (q < 0) break;
          const px = (1 - q) ** 2 * u.x + 2 * q * (1 - q) * x + q * q * v.x;
          const py = (1 - q) ** 2 * u.y + 2 * q * (1 - q) * y + q * q * v.y;
          dot(px, py, (i === 0 ? 2.3 : 1) * unit, 1 - i / 9);
          if (i === 0) dot(px, py, 7 * unit, 0.11);
        }
      }
      for (const [s, p] of coords) {
        const age = t - (born.get(s.key) ?? 0);
        if (age < 0) continue;
        const fade = !reducedMotion ? Math.min(1, Math.max(0.12, age * 3)) : 1;
        const r = s.radius * unit;
        const near = active === s || active?.links.has(s);
        const alpha = near
          ? 1
          : active
            ? 0.23
            : 0.71 + 0.19 * s.z + 0.09 * Math.cos(t * 1.8 + s.phase);
        dot(p.x, p.y, r, alpha * fade);
        if (r > 1.6) dot(p.x, p.y, r * 2.5, 0.09 * alpha * fade);
        if (s === active || (moving && age >= 0 && age < 1.3)) {
          c.beginPath();
          c.lineWidth = 1.25;
          c.globalAlpha = s === active ? 0.94 : 0.76 * (1 - age / 1.3);
          c.arc(p.x, p.y, r + (s === active ? 8 : age * 22), 0, Math.PI * 2);
          c.stroke();
        }
      }
    };
    const resize = () => {
      const ratio = Math.min(2, window.devicePixelRatio || 1);
      w = el.clientWidth;
      h = el.clientHeight;
      el.width = w * ratio;
      el.height = h * ratio;
      c.setTransform(ratio, 0, 0, ratio, 0, 0);
      draw();
    };
    function tick(now: number) {
      if (now - last >= 1000 / 40) {
        if (last) time.current += Math.min(0.08, (now - last) / 1000);
        last = now;
        draw();
      }
      frame = requestAnimationFrame(tick);
    }
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      zoom(Math.exp(-e.deltaY * 0.0015));
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    const observer = new ResizeObserver(resize);
    observer.observe(el);
    resize();
    if (moving) frame = requestAnimationFrame(tick);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      el.removeEventListener('wheel', onWheel);
    };
  }, [graph, view, active, moving, replay, reducedMotion]);
  return (
    <div className="sky-map">
      <canvas
        ref={canvas}
        aria-label="Memory graph. Use search or the connected notes list to explore by keyboard."
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { x: e.clientX, y: e.clientY, dx: view.x, dy: view.y, moved: false };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (d) {
            const x = e.clientX - d.x,
              y = e.clientY - d.y;
            if (Math.hypot(x, y) > 4) d.moved = true;
            if (d.moved) move({ x: d.dx + x, y: d.dy + y, k: view.k });
            return;
          }
          const box = e.currentTarget.getBoundingClientRect();
          if (moving)
            pointer.current = {
              x: (e.clientX - box.left) / box.width - 0.5,
              y: (e.clientY - box.top) / box.height - 0.5,
            };
          setHover(hit(e.clientX, e.clientY)?.key ?? '');
        }}
        onPointerUp={(e) => {
          if (drag.current && !drag.current.moved) pick(hit(e.clientX, e.clientY));
          drag.current = null;
          setHover('');
        }}
        onPointerCancel={() => {
          drag.current = null;
        }}
        onPointerLeave={() => setHover('')}
      />
      <div className="sky-tools">
        {!reducedMotion && (
          <>
            <button
              type="button"
              title="Grow the graph by following links from the selected note"
              onClick={replayGraph}
            >
              Replay
            </button>
            <button type="button" onClick={() => setPaused(!paused)}>
              {paused ? 'Play' : 'Pause'}
            </button>
          </>
        )}
        <button type="button" aria-label="Zoom out" onClick={() => zoom(0.8)}>
          −
        </button>
        <button type="button" onClick={() => move(origin)}>
          Fit
        </button>
        <button type="button" aria-label="Zoom in" onClick={() => zoom(1.25)}>
          +
        </button>
      </div>
      {active && <div className="sky-tip">{active.title}</div>}
    </div>
  );
}
