import { createPortal } from 'react-dom';
import { Mentions } from './mentions';
import { useContext, useState, useRef, useEffect, useLayoutEffect } from 'react';
import { useNavigate } from 'react-router';
import type { MapChild } from '../../api/generated';
import { useToolQuery } from '../../api/hooks';
import { inspectHref } from '../../provenance';
import { hashString, seeded } from '../hash';
import { graphemes } from '../lod';
import { useTextScale } from '../textScale';
import type { Anchor } from './anchors';
import { baseName } from './place';
import './ink.css';

type Pt = { x: number; y: number };
const home = { x: 0, y: 0, k: 1 };
const tau = Math.PI * 2;
const short = (s: string, n = 18) => {
  const g = graphemes(s);
  return g.length > n ? g.slice(0, n - 1).join('') + '…' : s;
};
function at(p: Pt, a: number, d: number): Pt {
  return { x: p.x + Math.cos(a) * d, y: p.y + Math.sin(a) * d };
}
function line(p: Pt, q: Pt, bend: number) {
  const dx = q.x - p.x,
    dy = q.y - p.y;
  return `M${p.x},${p.y} Q${(p.x + q.x) / 2 - dy * bend},${(p.y + q.y) / 2 + dx * bend} ${q.x},${q.y}`;
}
const sort = (a: MapChild, b: MapChild) =>
  Number(b.kind === 'dir') - Number(a.kind === 'dir') ||
  b.files - a.files ||
  b.bytes - a.bytes ||
  a.node.localeCompare(b.node);
const usable = (i: MapChild) => !i.cut && (i.kind === 'dir' || i.kind === 'file');
type Point = { id: string; name: string; detail: string; pos: Pt; action: () => void };
type BranchProps = {
  item: MapChild;
  pos: Pt;
  active: boolean;
  inspect: (point: Point | null) => void;
  repo: string;
  open: (path: string) => void;
  k: number;
  radius: number;
  large: boolean;
  dim: boolean;
  textScale: number;
};
function Branch({
  item,
  pos,
  active,
  inspect,
  repo,
  open,
  k,
  radius,
  large,
  dim,
  textScale,
}: BranchProps) {
  const { data } = useToolQuery(
    'map',
    item.kind === 'dir' && large && (item.files <= 128 || active || k > 1)
      ? { node: item.node, budget_tokens: 3500 }
      : null,
  );
  const children = (data?.children ?? []).filter(usable).sort(sort).slice(0, 64);
  const rng = seeded(hashString(item.node));
  const desc = (i: MapChild) =>
    i.kind === 'dir' ? i.files.toLocaleString() + ' files' : i.bytes.toLocaleString() + ' bytes';
  const target = (i: MapChild, p: Pt) => ({
    id: item.node,
    name: i.node.slice(repo.length + 1),
    detail: desc(i),
    pos: p,
    action: () => open(i.node.slice(repo.length + 1)),
  });
  const hub = target(item, pos);
  const r =
    (item.kind === 'dir' ? 4 + Math.min(6, Math.log2(item.files + 1) * 0.54) : 2.5) /
    Math.max(1, k ** 0.8);
  const leaves = children.map((child, i) => {
    const a = i * 2.39996 + rng() * 0.28;
    const d = radius * (0.34 + 0.66 * Math.sqrt((i + 1) / children.length)) * (0.85 + rng() * 0.19);
    return { child, p: at(pos, a, d), bend: (rng() - 0.5) * 0.82 };
  });
  return (
    <g className={'ink-cluster' + (dim ? ' dim' : '')} onPointerLeave={() => inspect(null)}>
      {leaves.map(({ child, p, bend }) => (
        <path
          pointerEvents="none"
          key={child.node}
          d={line(pos, p, bend)}
          className="stroke-map-ink"
          fill="none"
          strokeOpacity={active ? 0.8 : 0.48}
          strokeWidth={child.kind === 'dir' ? 0.88 : 0.56}
        />
      ))}
      {leaves.map(({ child, p }, idx) => {
        const dot = target(child, p);
        const isDir = child.kind === 'dir';
        return (
          <g
            key={child.node}
            className="ink-target"
            onPointerEnter={() => inspect(dot)}
            onClick={dot.action}
          >
            <circle
              cx={p.x}
              cy={p.y}
              r={(isDir ? 3 : 1.5) / Math.max(1, k ** 0.65)}
              className={(isDir ? 'fill-map' : 'fill-map-ink') + ' stroke-map-ink'}
              strokeWidth={isDir ? 1.2 : 0}
            />
            <circle cx={p.x} cy={p.y} r={Math.max(3, 6 / k)} fill="transparent" />
            {k > 1.65 && idx < Math.min(12, Math.floor(k * 2)) && (
              <text
                x={p.x}
                y={p.y - 6 * textScale}
                fontSize={(12 * textScale) / k}
                className="ink-label"
              >
                {short(baseName(child.node))}
              </text>
            )}
          </g>
        );
      })}
      <g
        className="ink-target"
        role="button"
        aria-label={'Explore ' + hub.name + ', ' + hub.detail}
        tabIndex={0}
        onPointerEnter={() => inspect(hub)}
        onFocus={() => inspect(hub)}
        onBlur={() => inspect(null)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            hub.action();
          }
        }}
        onClick={hub.action}
      >
        <circle cx={pos.x} cy={pos.y} r={r + 6} fill="transparent" />
        <circle
          cx={pos.x}
          cy={pos.y}
          r={r + 2}
          className="fill-map stroke-map-ink"
          strokeWidth={active ? 1.5 : 0.65}
        />
        <circle cx={pos.x} cy={pos.y} r={r} className="fill-map-ink" />
        {large && (
          <text
            x={pos.x}
            y={pos.y + r + (16 * textScale) / Math.sqrt(k)}
            fontSize={(14 * textScale) / Math.max(1, k ** 0.86)}
            fontWeight="600"
            className="ink-label"
          >
            {short(baseName(item.node), 15)}
          </text>
        )}
      </g>
    </g>
  );
}
export function Structure({
  items,
  repo,
  anchors,
  partial,
  open,
}: {
  items: readonly MapChild[];
  repo: string;
  anchors: readonly Anchor[];
  partial: boolean;
  open: (s: string) => void;
}) {
  const navigate = useNavigate();
  const textScale = useTextScale();
  const matches = useContext(Mentions);
  const [showIdeas, setShowIdeas] = useState(true);
  const [page, setPage] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 940, h: 510 });
  const [wide, setWide] = useState(false);
  const [full, setFull] = useState(false);
  const [focus, setFocus] = useState<Point | null>(null);
  const [view, setView] = useState(home);
  const drag = useRef<Pt | null>(null);
  const entries = items.filter(usable).sort(sort);
  const parent = entries[0]?.node.split('/').slice(0, -1).join('/') ?? repo;
  useLayoutEffect(() => {
    // Switching to or from the portal can remove the SVG before lostpointercapture.
    drag.current = null;
    const node = box.current;
    if (!node) return;
    // What the map fills: the window in full screen, else the panel that scrolls the map and
    // the files. Never a box the map gives its height, or the map would grow by what it is
    // measured against. The bars wrap where there is less room.
    const panel = full ? node.parentElement : node.closest('[data-code-panel]');
    const bars = [...(node.parentElement?.querySelectorAll<HTMLElement>('.ink-bar') ?? [])];
    const measure = () =>
      setSize({
        w: Math.max(300, node.clientWidth),
        h: Math.max(
          340,
          full || window.innerWidth > 1100
            ? (panel?.clientHeight ?? 560) - bars.reduce((sum, bar) => sum + bar.offsetHeight, 0)
            : 455,
        ),
      });
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ob = new ResizeObserver(measure);
    ob.observe(node);
    if (panel) ob.observe(panel);
    for (const bar of bars) ob.observe(bar);
    return () => ob.disconnect();
  }, [full]);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const b = el.getBoundingClientRect();
      const px = e.clientX - b.left - size.w / 2,
        py = e.clientY - b.top - size.h / 2;
      setFocus(null);
      setView((v) => {
        const k = Math.max(
          0.55,
          Math.min(5, v.k * Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.002))),
        );
        return { k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k };
      });
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, [size]);
  useEffect(() => {
    if (!full) return;
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setFull(false);
        setView(home);
      }
    };
    window.addEventListener('keydown', esc, true);
    return () => window.removeEventListener('keydown', esc, true);
  }, [full]);
  const h = size.h;
  const rawIdeas =
    matches?.repo === repo
      ? matches.notes.filter(
          (m) => !anchors.some((a) => a.from.note === m.note && a.from.vault === m.vault),
        )
      : [];
  rawIdeas.sort(
    (a, b) =>
      Number(baseName(b.note).toLowerCase().includes(baseName(repo).toLowerCase())) -
      Number(baseName(a.note).toLowerCase().includes(baseName(repo).toLowerCase())),
  );
  const primary = rawIdeas.filter((m) => !m.note.startsWith('sources/'));
  const archived = rawIdeas.filter((m) => m.note.startsWith('sources/'));
  const ideas = Array.from({ length: Math.max(primary.length, archived.length) }, (_, i) => [
    primary[i],
    archived[i],
  ])
    .flat()
    .filter((m) => m !== undefined);
  const space = showIdeas && ideas.length ? Math.min(300, Math.floor(size.w * 0.295)) : 0;
  const w = size.w - space;
  const rowStep = Math.round(38 * textScale);
  const per = Math.max(3, Math.floor((h - 58) / rowStep));
  const currentPage = page * per >= ideas.length ? 0 : page;
  const start = currentPage * per;
  const mentions = ideas.slice(start, start + per).map((m, i) => {
    const id = 'mention:' + m.vault + '/' + m.note;
    const source = m.note.startsWith('sources/');
    const title = baseName(m.note)
      .replace(/\.md$/, '')
      .replace(/^\d{4}-?\d\d-?\d\d[-_]/, '')
      .replace(/[-_]+/g, ' ');
    const pos = {
      x: -w / 2 + space / 2 - 25 + Math.cos(i * 0.78) * 12,
      y: (i - (Math.min(per, ideas.length - start) - 1) / 2) * rowStep,
    };
    const target = source
      ? inspectHref({ vault: m.vault, note: m.note, line: m.line_id })
      : '/atlas?' + new URLSearchParams({ vault: m.vault, note: m.note }).toString();
    return {
      pos,
      title,
      id,
      source,
      name: m.note,
      detail: 'Mentions ' + baseName(repo),
      action: () => void navigate(target),
    };
  });
  const origin = { x: 0, y: 0 };
  const n = Math.min(entries.length, w < 500 ? 7 : 12);
  const radius = Math.min(w * 0.092, h * 0.147);
  const hubs = entries.slice(0, 60).map((item, i) => {
    const major = i < n;
    const a = major ? ((i + 0.18) * tau) / n : (i - n) * 2.39996;
    const f = major
      ? 0.66 + 0.095 * Math.sin(i * 4.7 + 1)
      : 0.23 + 0.24 * Math.sqrt((i - n + 1) / Math.max(1, entries.length - n));
    return {
      item,
      large: major,
      pos: { x: Math.cos(a) * w * 0.47 * f, y: Math.sin(a) * h * 0.46 * f },
    };
  });
  const notes = new Map<string, { from: Anchor['from']; links: Set<string> }>();
  for (const { from, to } of anchors) {
    const path = repo + '/' + to.path;
    const node = hubs.find(({ item }) => path === item.node || path.startsWith(item.node + '/'));
    if (!node || from.cut) continue;
    const key = JSON.stringify([from.vault, from.note]);
    const v = notes.get(key) ?? { from, links: new Set<string>() };
    v.links.add(node.item.node);
    notes.set(key, v);
  }
  const memories = [...notes.entries()].slice(0, 24).map(([id, v], i) => {
    const angle = (tau * (i + 0.45)) / Math.min(notes.size, 24);
    const pos = { x: Math.cos(angle) * w * 0.22, y: Math.sin(angle) * h * 0.24 };
    return {
      ...v,
      id,
      pos,
      name: v.from.note,
      detail: v.from.vault,
      action: () =>
        void navigate(
          inspectHref({ vault: v.from.vault, note: v.from.note, line: v.from.line_id }),
        ),
    };
  });
  const related = new Set<string>();
  if (focus) {
    related.add(focus.id);
    for (const m of memories) {
      if (m.id === focus.id || m.links.has(focus.id)) {
        related.add(m.id);
        for (const link of m.links) related.add(link);
      }
    }
  }
  const zoom = (factor: number) =>
    setView((v) => {
      const k = Math.min(5, Math.max(0.55, v.k * factor));
      return { k, x: (v.x * k) / v.k, y: (v.y * k) / v.k };
    });
  const graph = (
    <section
      aria-label="Code map"
      data-expanded={wide || full}
      className={'ink' + (full ? ' ink-full' : '')}
    >
      <div className="ink-bar">
        <span className="ink-meta">
          {baseName(parent)} · {items.reduce((a, i) => a + i.files, 0).toLocaleString()} files
        </span>
        {ideas.length > 0 && (
          <button
            aria-pressed={showIdeas}
            onClick={() => {
              setShowIdeas(!showIdeas);
              setView(home);
            }}
          >
            {ideas.length}
            {matches?.partial ? '+' : ''} mentions
          </button>
        )}
        {space > 0 && ideas.length > per && (
          <button
            onClick={() => {
              setPage(start + per >= ideas.length ? 0 : currentPage + 1);
              setView(home);
            }}
          >
            Next →
          </button>
        )}
        <button onClick={() => zoom(0.8)} aria-label="Zoom out">
          −
        </button>
        <button onClick={() => setView(home)}>Fit</button>
        <button onClick={() => zoom(1.25)} aria-label="Zoom in">
          +
        </button>
        {!full && (
          <button
            className="max-[1100px]:hidden"
            onClick={() => {
              setWide(!wide);
              setView(home);
            }}
          >
            {wide ? 'Notes' : 'Expand map'}
          </button>
        )}
        <button
          onClick={() => {
            setFull(!full);
            setView(home);
          }}
        >
          {full ? 'Exit full screen' : 'Full screen'}
        </button>
      </div>
      <div ref={box} style={{ height: h }} className="ink-field">
        <svg
          width="100%"
          height="100%"
          viewBox={`0 0 ${size.w} ${h}`}
          aria-label="Repository, folders, files and linked notes"
          onPointerDown={(e) => {
            // Leave swipes to the repository panel, including moves before pointercancel.
            if (!full && e.pointerType === 'touch') return;
            if ((e.target as Element).closest('.ink-target')) return;
            drag.current = { x: e.clientX, y: e.clientY };
            e.currentTarget.setPointerCapture(e.pointerId);
          }}
          onPointerMove={(e) => {
            if (!drag.current) return;
            const dx = e.clientX - drag.current.x,
              dy = e.clientY - drag.current.y;
            drag.current = { x: e.clientX, y: e.clientY };
            setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }));
          }}
          onLostPointerCapture={() => (drag.current = null)}
        >
          <g transform={`translate(${size.w / 2 + view.x} ${h / 2 + view.y}) scale(${view.k})`}>
            {space > 0 &&
              mentions.map((m) => (
                <g key={m.id} opacity={focus && focus.id !== m.id ? 0.22 : 1}>
                  <path
                    d={line({ x: space / 2, y: 0 }, m.pos, (m.pos.y / h) * 0.24)}
                    className="stroke-map-ink"
                    strokeDasharray="1 3"
                    strokeLinecap="round"
                    strokeWidth={focus?.id === m.id ? 1.6 : 0.72}
                    opacity={focus?.id === m.id ? 1 : 0.55}
                    fill="none"
                    pointerEvents="none"
                  />
                  <g
                    className="ink-target"
                    role="link"
                    tabIndex={0}
                    aria-description={'Open mention ' + m.name}
                    onPointerEnter={() => setFocus(m)}
                    onPointerLeave={() => setFocus(null)}
                    onFocus={() => setFocus(m)}
                    onBlur={() => setFocus(null)}
                    onClick={m.action}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') m.action();
                    }}
                    transform={`translate(${m.pos.x} ${m.pos.y}) scale(${1 / Math.sqrt(view.k)})`}
                  >
                    <rect
                      x={-space + 45}
                      y="-14"
                      width={Math.max(40, space - 35)}
                      height="28"
                      fill="transparent"
                    />
                    <circle
                      r={focus?.id === m.id ? 5 : 3.6}
                      className="fill-map stroke-map-ink"
                      strokeWidth="1.1"
                    />
                    <text
                      y={-textScale}
                      x="-12"
                      textAnchor="end"
                      fontSize={12 * textScale}
                      className="fill-map-ink"
                      fontWeight={focus?.id === m.id ? 650 : 450}
                    >
                      {short(m.title, Math.max(5, Math.floor((space - 65) / (6.8 * textScale))))}
                    </text>
                    <text
                      y={11 * textScale}
                      x="-12"
                      textAnchor="end"
                      fontFamily="Georgia,serif"
                      fontStyle="italic"
                      fontSize={11 * textScale}
                      className="fill-map-ink-muted"
                    >
                      {m.source
                        ? m.name.includes('/chats/') || m.name.includes('/conversations/')
                          ? 'Conversation'
                          : 'Source'
                        : 'Note'}
                    </text>
                  </g>
                </g>
              ))}
            <g transform={`translate(${space / 2} 0)`}>
              {hubs.map(({ item, pos, large }, i) => (
                <path
                  key={item.node}
                  d={line(origin, pos, 0.14 * Math.sin(i * 2 + 1) + 0.15)}
                  fill="none"
                  className="stroke-map-ink"
                  strokeWidth={related.has(item.node) ? 1.65 : large ? 0.86 : 0.57}
                  opacity={focus && !related.has(item.node) ? 0.12 : large ? 0.75 : 0.42}
                />
              ))}
              {memories.map((m) => (
                <g key={m.id} opacity={focus && !related.has(m.id) ? 0.09 : 1}>
                  {hubs
                    .filter((b) => m.links.has(b.item.node))
                    .map((b) => (
                      <path
                        key={b.item.node}
                        fill="none"
                        strokeWidth={related.has(m.id) ? 1.4 : 0.8}
                        className={'stroke-map-ink' + (related.has(m.id) ? ' ink-trace' : '')}
                        strokeDasharray="3 3"
                        d={line(m.pos, b.pos, 0.28)}
                      />
                    ))}
                </g>
              ))}
              {hubs.map(({ item, pos, large }) => (
                <Branch
                  key={item.node}
                  {...{
                    item,
                    pos,
                    large,
                    repo,
                    open,
                    radius,
                    inspect: setFocus,
                    k: view.k,
                    textScale,
                  }}
                  active={focus?.id === item.node}
                  dim={!!focus && !related.has(item.node)}
                />
              ))}
              <circle r="12" className="fill-map stroke-map-ink" strokeWidth=".8" />
              <circle r="8" className="fill-map-ink" />
              <circle r="2.6" className="fill-map" />
              <text
                className="ink-label"
                y={-19 * textScale}
                fontSize={(17 * textScale) / Math.sqrt(view.k)}
                fontFamily="Georgia,serif"
                fontStyle="italic"
              >
                {short(baseName(parent))}
              </text>
              {memories.map((m) => (
                <g
                  key={m.id}
                  transform={`translate(${m.pos.x} ${m.pos.y})`}
                  className="ink-target"
                  opacity={focus && !related.has(m.id) ? 0.2 : 1}
                  tabIndex={0}
                  role="link"
                  aria-label={'Read ' + m.name}
                  onPointerEnter={() => setFocus(m)}
                  onPointerLeave={() => setFocus(null)}
                  onFocus={() => setFocus(m)}
                  onBlur={() => setFocus(null)}
                  onClick={m.action}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') m.action();
                  }}
                >
                  <circle r="10" fill="transparent" />
                  <rect
                    transform="rotate(45)"
                    x="-4"
                    y="-4"
                    width="8"
                    height="8"
                    className="fill-map stroke-map-ink"
                    strokeWidth="1.6"
                  />
                  {view.k > 1.45 && (
                    <text
                      y={-10 * textScale}
                      className="ink-label"
                      fontSize={(12 * textScale) / view.k}
                    >
                      {short(baseName(m.name), 23)}
                    </text>
                  )}
                </g>
              ))}
            </g>
          </g>
        </svg>
        {focus && (
          <div className="ink-tip">
            {focus.name} · {focus.detail}
          </div>
        )}
      </div>
      <div className="ink-bar ink-foot">
        <span>
          ● Folder &nbsp; ○ Subfolder &nbsp; · File &nbsp; ◇ Code citation{' '}
          {space > 0 ? '  ··· Mentions ' + baseName(repo) : ''}
          {partial ? ' (partial)' : ''}
        </span>
        <span className="ink-meta">
          {hubs.length < entries.length ? 'Largest entries · ' : ''}
          {full ? 'Drag to pan' : 'Mouse pan'} · Wheel zoom · Hover to trace
        </span>
        {!full && (
          <button onClick={() => document.getElementById('directory-list')?.scrollIntoView()}>
            File list ↓
          </button>
        )}
      </div>
    </section>
  );
  return full ? createPortal(graph, document.body) : graph;
}
