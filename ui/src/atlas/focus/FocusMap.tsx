// The results of a search, drawn: a card for each match and for each thing one edge
// away, told apart by shape and by a word, and a line for each connection. Like the
// overview's canvas it is hidden from assistive technology: the list beside it holds the
// same cards and connections, and every keyboard path (design spec 8.1).

import { useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type Ref } from 'react';

import { CitationGlyph, CodeGlyph } from '../../provenance';
import { useTextScale } from '../textScale';
import type { Place } from './memory';
import { edgePath, placeFocus, type FocusLayout, type PlacedCard } from './place';
import type { FocusAnswer, FocusEdge, NodeKind } from './reader';
import { KIND_WORD, cardWords, connectionsOf, isSource, restWord } from './words';

export interface FocusMapHandle {
  zoomBy: (factor: number) => void;
  fit: () => void;
  pan: (dx: number, dy: number) => void;
}

const MIN_SCALE = 0.4;
const MAX_SCALE = 2;
/** Below this the cards' words are too small to read: the map scrolls instead. */
const LEAST_FIT = 0.75;

const SHAPE: Record<NodeKind, string> = {
  match: 'rounded-md border-2 border-accent bg-surface',
  source: 'rounded-none border border-l-8 border-edge-citation bg-surface',
  code: 'rounded-none border-2 border-double border-edge-anchor bg-surface',
  context: 'rounded-full border-2 border-dashed border-line-control bg-surface px-5',
};

const STROKE: Record<FocusEdge['kind'], { className: string; dash?: string }> = {
  relation: { className: 'text-edge-relation' },
  citation: { className: 'text-edge-citation', dash: '6 4' },
  anchor: { className: 'text-edge-anchor', dash: '2 4' },
};

export function FocusMap({
  answer,
  selected,
  onSelect,
  onMore,
  onScale,
  start,
  onPlace,
  ref,
}: {
  answer: FocusAnswer;
  selected: string | null;
  onSelect: (key: string | null) => void;
  onMore: (match: string) => void;
  /** The scale shown, for the toolbar. */
  onScale: (scale: number) => void;
  /** Where the map starts: where it was, for Back. */
  start: Place;
  onPlace: (place: Partial<Place>) => void;
  ref: Ref<FocusMapHandle>;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState<{ width: number; height: number } | null>(null);
  // Null while the map is fitted.
  const [zoom, setZoom] = useState<number | null>(start.zoom);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => {
      // jsdom lays nothing out: a usual width, so the cards still have places.
      setRoom((was) => {
        const next = { width: el.offsetWidth || 800, height: el.offsetHeight || 480 };
        return was?.width === next.width && was.height === next.height ? was : next;
      });
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => {
      observer.disconnect();
    };
  }, []);

  const textScale = useTextScale();
  const layout = useMemo<FocusLayout | null>(
    () => (room ? placeFocus(answer.nodes, answer.edges, room.width, textScale) : null),
    [answer, room, textScale],
  );
  const fitted =
    layout && room
      ? Math.max(LEAST_FIT, Math.min(1, room.width / layout.width, room.height / layout.height))
      : 1;
  const scale = zoom ?? fitted;
  useLayoutEffect(() => {
    onScale(scale);
  }, [onScale, scale]);

  // Back from a note: the map is where it was, once its cards are there to scroll to.
  const restored = useRef(false);
  useLayoutEffect(() => {
    if (!layout || restored.current) return;
    restored.current = true;
    if (box.current) {
      box.current.scrollLeft = start.left;
      box.current.scrollTop = start.top;
    }
  }, [layout, start]);

  // Another answer lays the cards out anew. The chosen one, else the first one in view,
  // stays where it was on the screen, as far as the map scrolls.
  const drawn = useRef<{ answer: FocusAnswer; layout: FocusLayout; scale: number } | null>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || !layout || !room) return;
    const was = drawn.current;
    drawn.current = { answer, layout, scale };
    if (!was || was.answer === answer) return;
    const { card, cards } = was.layout;
    const inView = cards.filter(
      ({ x, y, node }) =>
        layout.byKey.has(node.key) &&
        (x + card.width) * was.scale > el.scrollLeft &&
        x * was.scale < el.scrollLeft + room.width &&
        (y + card.height) * was.scale > el.scrollTop &&
        y * was.scale < el.scrollTop + room.height,
    );
    const from = inView.find((c) => c.node.key === selected) ?? inView[0];
    const to = from && layout.byKey.get(from.node.key);
    if (!from || !to) return;
    el.scrollLeft += to.x * scale - from.x * was.scale;
    el.scrollTop += to.y * scale - from.y * was.scale;
  }, [answer, layout, room, scale, selected]);

  useImperativeHandle(ref, () => {
    const to = (next: number | null) => {
      onPlace({ zoom: next });
      setZoom(next);
    };
    return {
      zoomBy: (factor) => {
        to(Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale * factor)));
      },
      fit: () => {
        to(null);
        if (box.current) {
          box.current.scrollLeft = 0;
          box.current.scrollTop = 0;
        }
      },
      pan: (dx, dy) => {
        if (!box.current) return;
        box.current.scrollLeft += dx;
        box.current.scrollTop += dy;
      },
    };
  }, [scale, onPlace]);

  const lit = useMemo(() => {
    if (selected === null) return null;
    return new Map(connectionsOf(answer, selected).map((c) => [c.other.key, c]));
  }, [answer, selected]);

  return (
    <div
      ref={box}
      aria-hidden="true"
      data-testid="focus-map"
      className="absolute inset-0 overflow-auto bg-sea"
      onScroll={(event) => {
        onPlace({ left: event.currentTarget.scrollLeft, top: event.currentTarget.scrollTop });
      }}
      onClick={(event) => {
        if (!(event.target as Element).closest('button')) onSelect(null);
      }}
    >
      {layout ? (
        <div
          className="relative"
          style={{ width: layout.width * scale, height: layout.height * scale }}
        >
          <div
            className="absolute top-0 left-0 origin-top-left"
            style={{
              width: layout.width,
              height: layout.height,
              transform: `scale(${String(scale)})`,
            }}
          >
            <svg
              width={layout.width}
              height={layout.height}
              className="pointer-events-none absolute inset-0"
              focusable="false"
            >
              <defs>
                {(['relation', 'citation', 'anchor'] as const).map((kind) => (
                  <marker
                    key={kind}
                    id={`focus-arrow-${kind}`}
                    viewBox="0 0 10 10"
                    refX="9"
                    refY="5"
                    markerWidth="11"
                    markerHeight="11"
                    markerUnits="userSpaceOnUse"
                    orient="auto"
                    className={STROKE[kind].className}
                  >
                    <path d="M0 0L10 5L0 10z" fill="currentColor" />
                  </marker>
                ))}
              </defs>
              {answer.edges.map((edge) => {
                const from = layout.byKey.get(edge.from);
                const to = layout.byKey.get(edge.to);
                if (!from || !to) return null;
                const mine = selected !== null && (edge.from === selected || edge.to === selected);
                const { className, dash } = STROKE[edge.kind];
                return (
                  <path
                    key={edge.key}
                    data-edge={edge.kind}
                    data-lit={mine || undefined}
                    d={edgePath(from, to, layout.card)}
                    fill="none"
                    stroke="currentColor"
                    strokeWidth={mine ? 3 : 1.5}
                    strokeDasharray={dash}
                    markerEnd={`url(#focus-arrow-${edge.kind})`}
                    className={`${className} ${lit !== null && !mine ? 'opacity-30' : ''}`}
                  />
                );
              })}
            </svg>
            {layout.apart ? (
              <p
                className="absolute text-sm whitespace-nowrap text-fg-muted"
                style={{ left: layout.apart.x, top: layout.apart.y }}
              >
                Not connected to the others
              </p>
            ) : null}
            {layout.cards.map((card) => {
              const { node } = card;
              const link = lit?.get(node.key);
              const word = link
                ? cardWords(link)
                : node.alsoMatches
                  ? `${KIND_WORD[node.kind]} · also matches`
                  : isSource(node)
                    ? 'Match · source'
                    : KIND_WORD[node.kind];
              return (
                <button
                  key={node.key}
                  type="button"
                  tabIndex={-1}
                  data-card={node.kind}
                  data-selected={node.key === selected || undefined}
                  title={node.title}
                  onClick={() => {
                    onSelect(node.key === selected ? null : node.key);
                  }}
                  style={cardBox(card, layout)}
                  className={`absolute flex flex-col justify-center overflow-hidden px-3 text-left shadow-sm ${SHAPE[node.kind]} ${
                    node.key === selected ? 'outline-3 outline-offset-2 outline-focus' : ''
                  } ${lit !== null && !link && node.key !== selected ? 'opacity-55' : ''}`}
                >
                  <span
                    className={`line-clamp-2 text-sm leading-tight break-words text-fg ${
                      node.kind === 'match' ? 'font-semibold' : ''
                    } ${node.kind === 'code' ? 'font-mono' : ''}`}
                  >
                    {node.title}
                  </span>
                  <span className="mt-1 flex items-center gap-1 text-xs text-fg-muted">
                    {node.kind === 'source' ? (
                      <CitationGlyph className="shrink-0 text-edge-citation" />
                    ) : null}
                    {node.kind === 'code' ? (
                      <CodeGlyph className="shrink-0 text-edge-anchor" />
                    ) : null}
                    <span className="truncate">{word}</span>
                  </span>
                </button>
              );
            })}
            {layout.cards.map(({ node, x, y }) => {
              const rest = answer.rest[node.key];
              if (!rest) return null;
              return (
                <button
                  key={`more:${node.key}`}
                  type="button"
                  tabIndex={-1}
                  onClick={() => {
                    onMore(node.key);
                  }}
                  style={{ left: x, top: y + layout.card.height + 2, width: layout.card.width }}
                  className="absolute min-h-6 truncate text-left text-xs text-accent underline underline-offset-2"
                >
                  {`+ ${restWord(rest)}`}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function cardBox({ x, y }: PlacedCard, layout: FocusLayout) {
  return { left: x, top: y, width: layout.card.width, height: layout.card.height };
}
