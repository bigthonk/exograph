// The results of a search, listed: the keyboard's and the screen reader's way through the
// same matches, sources, code and connections the map draws. A row opens in place, so
// the map beside it never changes size.

import { useEffect, useLayoutEffect, useMemo, useRef, type RefObject } from 'react';
import { Link } from 'react-router';

import type { NoteLoc } from '../../api/generated';
import { useLocalDay } from '../../briefing/rediscovery/day';
import { Button } from '../../components/Button';
import {
  AuthorChip,
  CitationGlyph,
  CodeGlyph,
  DriftChip,
  ProvenanceChip,
  SupersededMark,
  codeReaderHref,
  currentDay,
  describeAnchor,
  inspectHref,
  inspectLineHref,
  lineBody,
  replacedCount,
  replacedLater,
  replacementsOn,
  textParts,
} from '../../provenance';
import type { SearchState } from '../../search/grammar';
import { markParts } from '../../search/highlight';
import { useNamesAmongAll, type RepositoryNames } from '../code/names';
import type { Place } from './memory';
import {
  linkedReplacement,
  type FocusAnswer,
  type FocusNode,
  type MatchLine,
  type NodeKind,
} from './reader';
import { connectionsOf, restWord, roleOf } from './words';

const LINKS = 'text-md font-medium text-accent underline underline-offset-2';

export interface FocusListProps {
  answer: FocusAnswer;
  state: SearchState;
  asOf: string | null;
  /** The day of `asOf`; null for now. */
  day: string | null;
  selected: string | null;
  growing: boolean;
  /** Back from a note: the row it was opened from takes the focus. */
  returning: boolean;
  start: Place;
  onPlace: (place: Partial<Place>) => void;
  onSelect: (key: string | null) => void;
  onMore: (match: string) => void;
  onMoreMatches: () => void;
}

const SECTIONS: ReadonlyArray<{ kind: NodeKind; title: string }> = [
  { kind: 'match', title: 'Matching notes' },
  { kind: 'source', title: 'Sources' },
  { kind: 'code', title: 'Code' },
  { kind: 'context', title: 'Context notes' },
];

export function FocusList(props: FocusListProps) {
  const { answer, selected, start, onPlace, returning } = props;
  // Now, the day the lines are marked for moves on at midnight with the results open.
  useLocalDay();
  const markDay = props.day ?? currentDay(answer.written);
  const box = useRef<HTMLDivElement>(null);
  const row = useRef<HTMLButtonElement>(null);
  // Where the list was, before the row is looked for: it is then usually in view already.
  useLayoutEffect(() => {
    if (box.current) box.current.scrollTop = start.list;
  }, [start]);
  // Page moves the focus to the heading as the view opens; this runs after it.
  useEffect(() => {
    if (!returning) return;
    const timer = window.setTimeout(() => {
      const active = document.activeElement;
      if (active === null || active === document.body || active.tagName === 'H1')
        row.current?.focus();
    }, 0);
    return () => {
      window.clearTimeout(timer);
    };
  }, [returning]);
  // Chosen on the map: its row is brought into view, without taking the focus. Followed
  // from another row: the button pressed is gone with that row, so the new one takes it.
  // Let go of from inside it (Escape on its link): the row that closed takes it.
  const following = useRef(false);
  const last = useRef(selected);
  useEffect(() => {
    const closed = selected === null ? last.current : null;
    last.current = selected;
    row.current?.scrollIntoView({ block: 'nearest' });
    if (following.current) row.current?.focus();
    following.current = false;
    if (closed === null || document.activeElement !== document.body) return;
    for (const el of box.current?.querySelectorAll<HTMLElement>('[data-row]') ?? [])
      if (el.dataset['key'] === closed) el.focus({ preventScroll: true });
  }, [selected]);
  const names = useNamesAmongAll(
    useMemo(() => answer.nodes.flatMap((n) => n.repo ?? []), [answer.nodes]),
    answer.failed !== null,
  );
  const follow = (key: string) => {
    following.current = true;
    props.onSelect(key);
  };
  // "Show more" that has shown the last of them is gone too: the focus goes to the first
  // result it added, or to the row it stood in.
  const asked = useRef<{ matches: number | null } | null>(null);
  useEffect(() => {
    const from = asked.current;
    if (from === null || props.growing) return;
    asked.current = null;
    if (document.activeElement !== document.body) return;
    const rows = box.current?.querySelectorAll<HTMLElement>('[data-row="match"]');
    (from.matches === null ? row.current : rows?.[from.matches])?.focus();
  }, [answer, props.growing]);

  return (
    <div
      ref={box}
      data-testid="focus-list"
      data-atlas-keys=""
      className="overflow-y-auto border-line bg-surface max-md:border-t md:w-88 md:shrink-0 md:border-r"
      onScroll={(event) => {
        onPlace({ list: event.currentTarget.scrollTop });
      }}
    >
      {SECTIONS.map(({ kind, title }) => {
        const nodes = answer.nodes.filter((n) => n.kind === kind);
        if (nodes.length === 0) return null;
        return (
          <section key={kind} aria-labelledby={`focus-${kind}`} className="px-2 pt-3 pb-1">
            <h2 id={`focus-${kind}`} className="px-2 pb-1 text-sm font-semibold text-fg">
              {title} ({nodes.length.toLocaleString()})
            </h2>
            <ul className="flex flex-col gap-1">
              {nodes.map((node) => (
                <Row
                  key={node.key}
                  {...props}
                  onFollow={follow}
                  onMore={(match) => {
                    asked.current = { matches: null };
                    props.onMore(match);
                  }}
                  node={node}
                  names={names}
                  markDay={markDay}
                  button={node.key === selected ? row : undefined}
                />
              ))}
            </ul>
            {kind === 'match' && (nodes.length < answer.matched || answer.moreMatches) ? (
              <Button
                className="m-2"
                aria-disabled={props.growing}
                onClick={() => {
                  if (props.growing) return;
                  asked.current = { matches: nodes.length };
                  props.onMoreMatches();
                }}
              >
                Show more results
              </Button>
            ) : null}
          </section>
        );
      })}
    </div>
  );
}

function Row({
  node,
  names,
  markDay,
  button,
  answer,
  state,
  asOf,
  selected,
  growing,
  onSelect,
  onFollow,
  onMore,
}: FocusListProps & {
  node: FocusNode;
  names: RepositoryNames;
  /** The day the lines are marked for: `day`, or today for now. */
  markDay: string;
  button: RefObject<HTMLButtonElement | null> | undefined;
  onFollow: (key: string) => void;
}) {
  const open = node.key === selected;
  const connections = connectionsOf(answer, node.key);
  const rest = answer.rest[node.key];
  const cites = connections.filter((c) => c.edge.kind === 'citation').length;
  const code = connections.filter((c) => c.edge.kind === 'anchor').length;
  return (
    <li>
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        data-row={node.kind}
        data-key={node.key}
        onClick={() => {
          onSelect(open ? null : node.key);
        }}
        className={`w-full rounded-md px-2 py-2 text-left ${
          open ? 'bg-accent-soft text-accent-soft-fg' : 'text-fg hover:bg-surface-2'
        }`}
      >
        <span className="flex items-start gap-2">
          <Mark kind={node.kind} />
          <span className="min-w-0 flex-1">
            <span
              className={`block text-md break-words ${node.kind === 'match' ? 'font-semibold' : ''}`}
            >
              {node.title}
            </span>{' '}
            <span
              title={node.repo ?? undefined}
              className={`block text-sm break-words ${open ? '' : 'text-fg-muted'}`}
            >
              {node.repo === null ? '' : `${names.of(node.repo)} · `}
              {node.place}
              {node.alsoMatches ? ' · also matches' : ''}
            </span>{' '}
            <span className={`block text-sm ${open ? '' : 'text-fg-muted'}`}>
              {connections.length === 0
                ? rest
                  ? `None shown, ${restWord(rest)}`
                  : 'No connections'
                : node.kind === 'match'
                  ? summary(cites, code, connections.length - cites - code)
                  : roleOf(node, connections)}
            </span>
          </span>
        </span>
      </button>
      {open ? (
        <div className="flex flex-col gap-3 px-2 py-2 pl-8">
          {node.lines.length > 0 ? (
            <ul aria-label="Matching lines" className="flex flex-col gap-3">
              {node.lines.map((line, i) => (
                <li key={line.id ?? i}>
                  <Excerpt line={line} state={state} day={markDay} />
                </li>
              ))}
            </ul>
          ) : null}
          {connections.length > 0 ? (
            <ul aria-label={`Connections of ${node.title}`} className="flex flex-col gap-1">
              {connections.map(({ edge, other, outward, text }) => (
                <li key={edge.key}>
                  <button
                    type="button"
                    onClick={() => {
                      onFollow(other.key);
                    }}
                    className="flex min-h-7 w-full items-start gap-2 rounded-md px-2 py-1 text-left text-md text-fg hover:bg-surface-2"
                  >
                    <span aria-hidden="true" className="text-fg-subtle">
                      {outward ? '→' : '←'}
                    </span>
                    <span className="min-w-0 break-words">
                      {outward ? (
                        <>
                          <span className="text-fg-muted">{text}</span>{' '}
                        </>
                      ) : null}
                      <span className="font-medium">{other.title}</span>
                      {outward ? null : (
                        <>
                          {' '}
                          <span className="text-fg-muted">{text}</span>
                        </>
                      )}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
          {rest ? (
            <Button
              className="self-start"
              aria-disabled={growing}
              onClick={() => {
                if (!growing) onMore(node.key);
              }}
            >
              Show {restWord(rest)}
            </Button>
          ) : null}
          {node.drift && node.drift !== 'none' ? <DriftChip drift={node.drift} /> : null}
          {node.anchor !== null ? (
            <Link className={LINKS} to={codeReaderHref(node.anchor, asOf ?? undefined)}>
              Open this code
            </Link>
          ) : node.vault !== null && node.path !== null ? (
            <Link
              className={LINKS}
              to={inspectHref({
                vault: node.vault,
                note: node.path,
                line: node.lines[0]?.id,
                at: node.lines[0]?.at,
                as_of: asOf ?? undefined,
              })}
            >
              {node.kind === 'source' ? 'Open this source' : 'Open in Inspector'}
            </Link>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

function summary(cites: number, code: number, others: number): string {
  const parts = [
    cites > 0 ? `${String(cites)} ${cites === 1 ? 'citation' : 'citations'}` : null,
    code > 0 ? `${String(code)} code ${code === 1 ? 'link' : 'links'}` : null,
    others > 0 ? `${String(others)} ${others === 1 ? 'relation' : 'relations'}` : null,
  ];
  return parts.filter((p) => p !== null).join(', ');
}

/** The shape the map gives this kind of card, small. */
function Mark({ kind }: { kind: NodeKind }) {
  if (kind === 'source') return <CitationGlyph className="mt-1 shrink-0 text-edge-citation" />;
  if (kind === 'code') return <CodeGlyph className="mt-1 shrink-0 text-edge-anchor" />;
  return (
    <span
      aria-hidden="true"
      className={`mt-1 size-3 shrink-0 border-2 ${
        kind === 'match'
          ? 'rounded-sm border-accent bg-accent'
          : 'rounded-full border-dashed border-line-control'
      }`}
    />
  );
}

function Excerpt({ line, state, day }: { line: MatchLine; state: SearchState; day: string }) {
  // The words, without the tokens the chips below repeat.
  const text = line.line ? lineBody(line.raw) || line.raw : line.raw;
  const record = { valid: line.line?.valid, superseded_by: line.replacements };
  const known = {
    // Empty when the server sent no text, which is not a line without an end of its own.
    raw: line.raw || undefined,
    startOf: (loc: NoteLoc) => line.starts[line.replacements.indexOf(loc)],
  };
  const count = replacedCount(record, day, known);
  // The map of a past day names no replacement that came after it.
  const later = state.as_of ? undefined : replacedLater(record, day, known);
  const replacements = replacementsOn(record, day, known).flatMap((by) =>
    by.started ? by.loc : [],
  );
  const replacement = linkedReplacement({ ...line, replacements });
  return (
    <>
      <p className="font-mono text-mono break-words text-fg">
        {textParts(text).map((run, i) => {
          if (run.kind === 'anchor') {
            const at = describeAnchor(run.text);
            const name = at?.fragment ?? at?.place.split('/').pop() ?? run.text;
            return (
              <span key={i} title={run.text} className="break-all text-edge-anchor">
                {name}
              </span>
            );
          }
          return (
            <span key={i}>
              {markParts(run.text, state.q, state.mode, 'notes').map((part, j) =>
                part.hit ? (
                  <mark key={j} className="rounded-sm bg-mark-bg text-mark-fg">
                    {part.text}
                  </mark>
                ) : (
                  <span key={j}>{part.text}</span>
                ),
              )}
            </span>
          );
        })}
      </p>
      {line.line || count > 0 || later ? (
        <span className="mt-1 flex flex-wrap items-center gap-2">
          {count > 0 ? line.cut ? <SupersededMark /> : <SupersededMark count={count} /> : null}
          {line.line ? (
            <>
              <ProvenanceChip provenance={line.line.provenance} />
              <AuthorChip author={line.line.author} />
              {line.line.date ? (
                <span className="text-sm text-fg-muted">{line.line.date}</span>
              ) : null}
            </>
          ) : null}
          {later ? (
            <span className="text-sm text-fg-muted">{`Will be replaced from ${later}`}</span>
          ) : null}
          {replacement ? (
            <Link
              aria-label={`Open replacement for “${text}”`}
              className={LINKS}
              to={inspectLineHref(replacement, state.as_of || undefined)}
            >
              Open replacement
            </Link>
          ) : null}
        </span>
      ) : null}
    </>
  );
}
