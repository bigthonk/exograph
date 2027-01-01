import { useState, useLayoutEffect, useRef } from 'react';
import { useNavigate } from 'react-router';
import { inspectHref } from '../provenance';
import type { EngineInputs } from './engine';
import { edgeValidOn, passes } from './model';
import type { PlacedNote } from './layout';
import { useTextScale } from './textScale';
import './selection.css';

type Point = { x: number; y: number };
type Dismiss = { current: ((done: () => void) => void) | null };

function useTravel(dismissRef: Dismiss) {
  const [progress, setProgress] = useState(0);
  const [closing, setClosing] = useState(false);
  const finish = useRef<(() => void) | null>(null);
  useLayoutEffect(() => {
    let frame = 0;
    let value = 0;
    function travel(to: number, duration: number) {
      cancelAnimationFrame(frame);
      const from = value;
      const start = performance.now();
      function tick() {
        const t =
          document.documentElement.dataset['motion'] === 'reduce'
            ? 1
            : Math.min(1, (performance.now() - start) / duration);
        value = from + (to - from) * t * t * (3 - 2 * t);
        setProgress(value);
        if (t < 1) frame = requestAnimationFrame(tick);
        else if (to === 0) finish.current?.();
      }
      tick();
    }
    dismissRef.current = (done) => {
      if (finish.current) return;
      finish.current = done;
      setClosing(true);
      travel(0, 380);
    };
    travel(1, 560);
    return () => {
      cancelAnimationFrame(frame);
      dismissRef.current = null;
    };
  }, [dismissRef]);
  return { progress, closing };
}

interface Neighbour {
  id: string;
  title: string;
  type: 'note' | 'source' | 'code';
  edges: Set<string>;
  hollow: boolean;
  go: () => void;
}

export function SelectionGraph({
  input,
  center,
  close,
  choose,
  project,
  origins,
  dismissRef,
}: {
  input: EngineInputs;
  center: PlacedNote;
  close: () => void;
  choose: (id: string, points: Map<string, Point>) => void;
  origins: Map<string, Point> | null;
  project: (note: PlacedNote) => Point | undefined;
  dismissRef: Dismiss;
}) {
  const { scene, asOf, filters, focusedVault } = input;
  const { progress, closing } = useTravel(dismissRef);
  const textScale = useTextScale();
  const navigate = useNavigate();
  const [focus, setFocus] = useState<string | null>(null);
  const [section, setSection] = useState<'links' | 'sources' | null>(null);
  const [page, setPage] = useState(0);
  const area = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 640, height: 440, offset: 0 });
  useLayoutEffect(() => {
    const node = area.current;
    if (!node) return;
    const measure = () =>
      setSize({ width: node.clientWidth, height: node.clientHeight, offset: node.offsetTop });
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ob = new ResizeObserver(measure);
    ob.observe(node);
    return () => ob.disconnect();
  }, []);
  const neighbours = new Map<string, Neighbour>();
  function add(node: Omit<Neighbour, 'edges'>, edge: string) {
    const existing = neighbours.get(node.id);
    if (existing) existing.edges.add(edge);
    else neighbours.set(node.id, { ...node, edges: new Set([edge]) });
  }
  const visible = (note: PlacedNote) => passes(filters, note, focusedVault);
  for (const e of [...(scene.edgesByNote.get(center.key) ?? []), ...input.extraEdges]) {
    if (!edgeValidOn(e, asOf) || !visible(e.from) || (e.toNote && !visible(e.toNote))) continue;
    const out = e.from.key === center.key;
    if (!out && e.toNote?.key !== center.key) continue;
    const n = out ? e.toNote : e.from;
    const verb = (e.name ?? e.kind).replaceAll('_', ' ');
    if (n && n.key !== center.key) {
      add(
        {
          id: n.key,
          type: 'note',
          title: n.note.title,
          hollow: (asOf === null ? n.note.lines : n.note.valid_lines) === 0,
          go: () =>
            choose(
              n.key,
              new Map([
                [center.key, { x: cx, y: cy }],
                ...points.map((p) => [p.id, { x: p.x, y: p.y }] as const),
              ]),
            ),
        },
        out
          ? center.note.title + ' → ' + verb + ' → ' + n.note.title
          : n.note.title + ' → ' + verb + ' → ' + center.note.title,
      );
    } else if (out && e.toShelf) {
      const { vault, path, title } = e.toShelf;
      if (!filters.hiddenVaults.has(vault))
        add(
          {
            id: JSON.stringify(['source', vault, path]),
            title,
            type: 'source',
            hollow: false,
            go: () =>
              void navigate(inspectHref({ vault, note: path, ...(asOf ? { as_of: asOf } : {}) })),
          },
          e.kind === 'evidence' ? 'Evidence viewed' : 'Cited source',
        );
    } else if (out && e.toReef) {
      const { repo } = e.toReef;
      add(
        {
          id: JSON.stringify(['code', repo]),
          title: input.repoName?.(repo) ?? repo,
          type: 'code',
          hollow: false,
          go: () => input.onOpenRepo?.(repo),
        },
        'Code anchor · ' + repo,
      );
    }
  }
  const all = [...neighbours.values()];
  const links = all
    .filter((n) => n.type !== 'source')
    .sort((a, b) => b.edges.size - a.edges.size || a.title.localeCompare(b.title));
  const sources = all.filter((n) => n.type === 'source');
  const showSources = section === 'sources' || (section === null && !links.length);
  const nodes = showSources ? sources : links;
  const { width: w, height: h } = size;
  const rows = Math.max(2, Math.min(8, Math.floor((h - 16) / Math.round(54 * textScale))));
  const per = rows * 2;
  const start = page * per >= nodes.length ? 0 : page * per;
  const slice = nodes.slice(start, start + per);
  // The map uses canvas coordinates. The local field starts below its toolbar.
  function position(note: PlacedNote | undefined) {
    const p = note && project(note);
    return p && { x: p.x, y: p.y - size.offset };
  }
  const prior = closing ? null : origins;
  const pivot = prior?.get(center.key) ?? position(center) ?? { x: w / 2, y: h / 2 };
  function move(from: Point, x: number, y: number) {
    return { x: from.x + (x - from.x) * progress, y: from.y + (y - from.y) * progress };
  }
  const { x: cx, y: cy } = move(pivot, w / 2, h / 2);
  const fade = prior ? 1 : progress;
  const labels = Math.max(0, progress * 2 - 1);
  const points = slice.map((n, i) => {
    const side = i % 2 === 0 ? -1 : 1;
    const count = Math.ceil((slice.length - (i % 2)) / 2);
    const u = count > 1 ? (Math.floor(i / 2) / (count - 1) - 0.5) * 2 : side * 0.27;
    const y = h / 2 + u * Math.min(h * 0.41, Math.max(65, count * 34));
    const x = w / 2 + side * w * (0.238 - 0.092 * u * u);
    const from = prior ? prior.get(n.id) : position(scene.notes.get(n.id));
    return {
      ...n,
      ...move(from ?? pivot, x, y),
      width: Math.max(54, (side === 1 ? w - x : x) - 3),
      side,
    };
  });
  const byId = new Map(points.map((p) => [p.id, p]));
  const chords = new Map<
    string,
    { a: (typeof points)[number]; b: (typeof points)[number]; text: string }
  >();
  for (const a of points) {
    if (a.type !== 'note') continue;
    for (const e of scene.edgesByNote.get(a.id) ?? []) {
      if (!e.toNote || e.from.key !== a.id || !edgeValidOn(e, asOf)) continue;
      const b = byId.get(e.toNote.key);
      if (!b || a.id === b.id) continue;
      chords.set(JSON.stringify([a.id, b.id].sort()), {
        a,
        b,
        text: a.title + ' → ' + (e.name ?? e.kind).replaceAll('_', ' ') + ' → ' + b.title,
      });
    }
  }
  const active = focus ? byId.get(focus) : undefined;
  const near = new Set([focus]);
  for (const { a, b } of chords.values())
    if (a.id === focus || b.id === focus) {
      near.add(a.id);
      near.add(b.id);
    }
  function change(s: 'links' | 'sources') {
    setPage(0);
    setSection(s);
    setFocus(null);
  }
  const description = active
    ? [...active.edges].join(' · ')
    : showSources
      ? 'Select a source to read it'
      : 'Select a neighbor to follow its connections';
  return (
    <section
      className="local-graph"
      data-closing={closing}
      style={
        {
          backgroundColor: `color-mix(in srgb, var(--map) ${79 * fade}%, transparent)`,
          '--labels': labels,
          '--fade': fade,
          '--dot': 0.35 + 0.65 * progress,
        } as React.CSSProperties
      }
      aria-label="Selected note connections"
    >
      <header>
        <button onClick={close}>← Atlas</button>
        <button aria-pressed={!showSources} onClick={() => change('links')}>
          Links {links.length}
        </button>
        {sources.length > 0 && (
          <button aria-pressed={showSources} onClick={() => change('sources')}>
            Sources {sources.length}
          </button>
        )}
        {nodes.length > per && (
          <button
            onClick={() => {
              setFocus(null);
              setPage(start + per >= nodes.length ? 0 : page + 1);
            }}
          >
            {start + 1}–{start + slice.length} ↻
          </button>
        )}
      </header>
      <div
        className="local-field"
        style={{
          pointerEvents: progress < 1 ? 'none' : 'auto',
          opacity: prior ? 1 : Math.min(1, progress * 5),
        }}
        ref={area}
      >
        <svg aria-hidden="true" width="100%" height="100%">
          {[...chords].map(([key, { a, b, text }]) => {
            const hot = focus === a.id || focus === b.id;
            const mx = a.side === b.side ? cx + (a.x - cx) * 0.38 : cx;
            const my =
              a.side === b.side
                ? (a.y + b.y) / 2
                : cy + (a.y + b.y >= 2 * cy ? 1 : -1) * h * 0.56 * progress;
            return (
              <path
                key={key}
                d={`M${a.x} ${a.y} Q${mx} ${my} ${b.x} ${b.y}`}
                fill="none"
                className="stroke-map-ink"
                strokeWidth={hot ? 1.05 : 0.72}
                opacity={hot ? 0.88 : focus ? 0.055 : 0.26}
              >
                <title>{text}</title>
              </path>
            );
          })}
          {points.map((n) => (
            <path
              key={n.id}
              className="local-ray stroke-map-ink"
              fill="none"
              pathLength="1"
              d={`M${cx} ${cy} C${cx + (n.x - cx) * 0.38} ${cy} ${cx + (n.x - cx) * 0.47} ${n.y} ${n.x} ${n.y}`}
              strokeWidth={focus === n.id ? 1.75 : 0.95}
              opacity={focus && focus !== n.id ? 0.13 : 0.86}
            />
          ))}
        </svg>
        <button
          className="local-center"
          style={{ left: cx, top: cy }}
          title={'Read ' + center.note.title}
          onClick={() => input.onOpenNote(center.key)}
        >
          <i />
          <span>{center.note.title}</span>
        </button>
        {points.map((p) => (
          <button
            key={p.id}
            style={{
              top: p.y,
              left: p.x,
              width: p.width,
              opacity: !focus || near.has(p.id) ? 1 : 0.32,
            }}
            className={'local-point ' + (p.side === 1 ? 'east' : 'west')}
            onFocus={() => setFocus(p.id)}
            onBlur={() => setFocus(null)}
            onPointerEnter={() => setFocus(p.id)}
            onPointerLeave={() => setFocus(null)}
            onClick={p.go}
            title={[...p.edges].join('\n')}
          >
            <i className={p.hollow ? 'empty' : p.type} />
            <span>{p.title}</span>
          </button>
        ))}
        {!nodes.length && <p className="local-empty">No direct links in this view</p>}
      </div>
      <footer title={description}>{active ? description : nodes.length ? description : ''}</footer>
    </section>
  );
}
