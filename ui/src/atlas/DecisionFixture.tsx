// Two entry points for the same synthetic handoff (#365, #371). Keep this route
// separate from the live Atlas store, reads and writes, even for signed-in users.
import { useEffect, useRef, type KeyboardEvent } from 'react';
import { Link, useSearchParams } from 'react-router';

import type { Author, GraphNote, NoteLoc, ObsLine } from '../api/generated';
import { Page } from '../components/Page';
import { useKeyboard } from '../keyboard/context';
import { AuthorChip, ProvenanceChip, parseLine } from '../provenance';
import { decisionText } from './decisionText';
import { DecisionFocus } from './DecisionFocus';
import type { ShownLine } from './NoteLines';
import { buildScene, buildWorld } from './model';

// The launch subset of #371's captured story (07bc3aa9e), plus a synthetic
// code anchor for this prototype. Keep it runnable before the design lands.
const vault = 'person/alice';
const launch = 'projects/launch.md';
const alice: Author = {
  id: '8f5c015b',
  kind: 'human',
  actor: 'person:alice',
  chain: ['person:alice'],
  owners: {},
  identity_trust: 'local',
  origin: 'record',
};
function at(line_id: string, n: number): NoteLoc {
  return { vault, note: launch, line_id, lines: [n, n], checksum: 'sha256:' + 'a'.repeat(64) };
}
const old = at('fb86963a4323', 12);
const changed = at('fdc49d371ac7', 14);
function observation(
  raw: string,
  fields: Pick<ObsLine, 'loc' | 'valid' | 'author' | 'superseded_by' | 'anchors' | 'pointers'>,
): ShownLine {
  const parsed = parseLine(raw);
  return {
    raw,
    line: {
      ...fields,
      category: parsed.category ?? 'note',
      provenance: parsed.provenance ?? null,
      sources: parsed.sources.map((source) => ({ ...source, resolved: true })),
    },
  };
}
const anchor = 'code://example.test/product/launch.ts#schedule@' + 'a'.repeat(40);
/** After the correction of the story: it does not follow the reader's clock. */
const STORY_DAY = '2026-12-16';
const lines = [
  observation('- [decision] The launch is Thursday. #stated src:[[Launch plan]]', {
    loc: old,
    author: alice,
    valid: { from: '2026-12-14', to: '2026-12-16' },
    pointers: [],
    anchors: [],
    superseded_by: [changed],
  }),
  observation(
    '- [reason] The launch may depend on the accessibility review. #inferred src:[[Launch plan]]',
    {
      loc: at('b8ea0907602f', 13),
      valid: { from: '2026-12-15' },
      author: {
        ...alice,
        id: 'bf2b7303',
        kind: 'ai',
        actor: 'agent:scout',
        chain: ['person:alice', 'agent:scout'],
        owners: { 'agent:scout': 'person:alice' },
      },
      pointers: [],
      anchors: [],
    },
  ),
  observation(
    `- [supersedes] The launch is Friday. [[Launch#^fb86963a4323]] ${anchor} #stated src:[[Release check]]`,
    {
      loc: changed,
      author: alice,
      valid: { from: '2026-12-16' },
      pointers: [{ type: 'supersedes', target: 'Launch', line_id: 'fb86963a4323', resolved: true }],
      anchors: [
        {
          anchor,
          line: 14,
          drift: 'none',
          basis: 'symbol',
        },
      ],
    },
  ),
];
const sources = new Map([
  [
    'Launch plan',
    {
      path: 'sources/launch-plan.md',
      text: 'Alice: the launch is Thursday. The accessibility review is still open. Support needs two people on the day.',
    },
  ],
  [
    'Release check',
    {
      path: 'sources/release-check.md',
      text: 'Alice: the launch moves to Friday. Nobody gave a reason in this meeting.',
    },
  ],
]);
// Keep keyboard order the same as visual order. The map puts the two dated
// decisions together, the list keeps all statements in observation order.
const mapOrder = [...lines].sort(
  (a, b) => Number(a.line.provenance === 'inferred') - Number(b.line.provenance === 'inferred'),
);
const decision: GraphNote = {
  vault,
  path: launch,
  title: 'Launch',
  lines: 3,
  valid_lines: 2,
  prov: { stated: 2, inferred: 1, hunch: 0, none: 0 },
  kinds: { human: 2, ai: 1 },
  categories: ['decision', 'reason', 'supersedes'],
  superseded: 1,
  drifted: 0,
  anchored: true,
  cites: true,
};
const work: GraphNote = {
  ...decision,
  path: 'projects/launch-announcement.md',
  title: 'Launch announcement',
  lines: 1,
  valid_lines: 1,
  prov: { stated: 1, inferred: 0, hunch: 0, none: 0 },
  kinds: { human: 1, ai: 0 },
  categories: ['plan'],
  superseded: 0,
  anchored: false,
  cites: false,
};
const dependencies = [
  work,
  { ...work, title: 'Support rota', path: 'projects/support-rota.md', categories: ['decision'] },
];
const scene = buildScene(buildWorld([{ id: vault, notes: 3 }], []), [
  {
    id: vault,
    folders: [{ path: 'projects', notes: [decision, ...dependencies] }],
    sources: Array.from(sources, ([title, { path }]) => ({ title, path })),
    edges: dependencies.map((note) => ({
      kind: 'relation',
      name: 'depends_on',
      from: { vault, note: note.path },
      to: { vault, note: launch },
    })),
  },
]);

export default function DecisionFixture({ entry }: { entry: 'map' | 'list' }) {
  const [params, setParams] = useSearchParams();
  const line = params.get('line') ?? (params.get('decision') === old.line_id ? old.line_id : null);
  const selection =
    params.get('vault') === vault && params.get('note') === launch
      ? lines.find((item) => item.line.loc.line_id === line)
      : undefined;
  const source = params.get('source');
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const { overlayOpen } = useKeyboard();
  const map = entry === 'map';
  const choose = (item?: ShownLine, path?: string | null) => {
    const next = new URLSearchParams(params);
    for (const key of ['note', 'line', 'source', 'decision']) next.delete(key);
    if (item?.line.loc.line_id) {
      next.set('vault', vault);
      next.set('note', launch);
      if (item.line.category !== 'reason') next.set('decision', old.line_id ?? '');
      next.set('line', item.line.loc.line_id);
      if (path) next.set('source', path);
    }
    if (next.toString() !== params.toString()) setParams(next);
    else panel.current?.focus();
  };
  const close = () => {
    choose();
    trigger.current?.focus();
  };
  useEffect(() => {
    if (selection) panel.current?.focus();
  }, [selection]);

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Escape' || event.defaultPrevented || overlayOpen || !selection) return;
    event.preventDefault();
    const open = panel.current?.querySelector<HTMLButtonElement>('button[aria-expanded="true"]');
    if (open) {
      choose(selection);
      open.focus();
    } else close();
  };

  return (
    <Page
      title="Atlas"
      description="Launch date · Synthetic example"
      wide
      actions={(['map', 'list'] as const).map((mode) => (
        <Link
          key={mode}
          onKeyDown={onKeyDown}
          aria-current={mode === entry ? 'page' : undefined}
          className="rounded-md border border-line-control bg-surface px-3 py-2 text-sm text-fg aria-[current=page]:border-accent aria-[current=page]:bg-accent-soft"
          to={{ pathname: `/atlas/fixture/${mode}`, search: params.toString() }}
        >
          {mode === 'map' ? 'Map' : 'List'}
        </Link>
      ))}
    >
      <div
        onKeyDown={onKeyDown}
        className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]"
      >
        <section
          aria-label={map ? 'Decision map' : 'Decision list'}
          className={
            map
              ? '@container rounded-lg border border-line bg-sea p-4'
              : 'rounded-lg border border-line bg-surface'
          }
        >
          <h2 className="p-3 text-lg text-fg">Launch date</h2>
          <div
            className={
              map
                ? 'grid items-center gap-2 p-2 @lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]'
                : 'divide-y divide-line'
            }
          >
            {(map ? mapOrder : lines).map((item) => (
              <div key={item.line.loc.line_id} className={map ? 'contents' : ''}>
                {map && item.line.category === 'supersedes' ? (
                  <div className="col-start-1 flex items-center justify-center gap-2 font-medium text-edge-supersedes">
                    <span aria-hidden="true">↓</span> Replaced by
                  </div>
                ) : null}
                {map && item.line.provenance === 'inferred' ? (
                  <p className="col-span-full mt-3 border-t border-dashed border-line-control pt-3 text-sm text-fg-muted">
                    Also in this note · Unconfirmed
                  </p>
                ) : null}
                <button
                  type="button"
                  aria-pressed={selection === item}
                  ref={selection === item ? trigger : undefined}
                  onClick={() => choose(item)}
                  className={`col-start-1 flex w-full flex-col gap-2 bg-surface p-4 text-left text-fg hover:bg-surface-2 aria-pressed:bg-accent-soft ${map ? 'rounded-lg border border-line-control shadow-sm aria-pressed:border-accent' : 'border-l-2 border-transparent aria-pressed:border-accent'}`}
                >
                  <span className="flex flex-wrap items-baseline gap-x-3 text-sm text-fg-muted">
                    {item.line.valid?.from}
                    {!map && item.line.provenance === 'inferred' ? ' · Unconfirmed' : null}
                  </span>
                  <span className="text-lg font-medium wrap-anywhere">{decisionText(item)}</span>
                  <span className="flex flex-wrap gap-1">
                    <AuthorChip author={item.line.author} />
                    <ProvenanceChip provenance={item.line.provenance} />
                  </span>
                </button>
                {map &&
                  item.line.sources.map((source) => (
                    <div
                      key={source.target}
                      className="flex items-center gap-2 text-sm text-edge-citation"
                    >
                      <span className="flex flex-1 items-center gap-1">
                        Cites
                        <span
                          aria-hidden="true"
                          className="flex-1 border-t border-dashed border-edge-citation"
                        />
                      </span>
                      <span className="rounded-md border border-line bg-surface p-2 text-fg">
                        {source.target}
                      </span>
                    </div>
                  ))}
              </div>
            ))}
          </div>
        </section>
        <div
          ref={panel}
          tabIndex={-1}
          className="min-w-0 rounded-lg border border-line bg-surface p-4"
        >
          {selection ? (
            <DecisionFocus
              key={selection.line.loc.line_id}
              selection={selection}
              lines={lines}
              relations={scene.edges}
              asOf={null}
              lineDay={STORY_DAY}
              sample={{ sources, source, onSource: (path) => choose(selection, path) }}
              onOverview={close}
            />
          ) : (
            <p className="text-md text-fg-muted">
              Select a statement to see who wrote it, what changed and which work depends on it.
            </p>
          )}
        </div>
      </div>
    </Page>
  );
}
