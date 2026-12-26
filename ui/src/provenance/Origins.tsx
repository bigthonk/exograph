// "Do these citations rest on one report?" (issue 879), under Evidence and only when asked:
// how many recorded origins the line's citations lead back to, and for each one the paths
// there, every step a link. It counts origins and never calls a path a confirmation, says
// when the answer is incomplete and where it stopped, and claims no independence, because
// no record holds that. Nothing is asked of the server before the button is pressed.

import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { Link as RouterLink } from 'react-router';

import { ApiError } from '../api/client';
import type { ObsLine } from '../api/generated';
import { useApi } from '../app/session-context';
import { Button } from '../components/Button';
import { ServerError } from '../components/RetryLater';
import { AuthorChip, DriftChip, SupersededMark } from './chips';
import { CitationGlyph, CodeGlyph } from './glyphs';
import { LineText } from './LineRow';
import {
  anchorFor,
  codeReaderHref,
  describeAnchor,
  inspectHref,
  noteName,
  parseLine,
  replacedCount,
  shortChecksum,
  shortOid,
} from './model';
import {
  AccessEnded,
  canTrace,
  isNote,
  MAX_CALLS,
  MAX_DEPTH,
  MAX_VISITS,
  originsMeaning,
  originsSentence,
  some,
  traceOrigins,
  type Gap,
  type GapReason,
  type Hop,
  type OriginCount,
  type Path,
  type Via,
} from './trace-origins';
import { LINK } from './parts';
import { locatorText, today } from './plain';

type State =
  | { status: 'idle' | 'tracing' | 'stopped' | 'closed' }
  | { status: 'failed'; error: Error }
  | { status: 'done'; count: OriginCount };

const VIA: Record<Via, string> = { src: 'cites', endorses: 'endorses', anchor: 'cites code' };

/** What stopped a path, said of the place it stopped at. */
const STOPPED: Record<GapReason, string> = {
  unresolved: 'names a source or line that leads to nothing here.',
  ambiguous:
    'cites by a name that several notes have. One of them was followed, and it may not be the one meant.',
  lookup: 'cites by a name that could not be looked up, so another note may be the one meant.',
  code: 'cites code that is not available here.',
  mismatch:
    'names more, or other, sources than its links lead to. Two names may mean one note, or a citation is missing.',
  pages: 'cites more than was followed.',
  cut: 'was shortened by the server, so citations may be missing.',
  changed: 'changed while the citations were followed. Trace again to read one version.',
  unread: 'could not be read. It may have been moved or removed.',
  failed: 'could not be followed: the server did not answer for it.',
  several: 'holds several lines, and the citation does not say which one it means.',
  empty: 'holds no line that could cite an origin.',
  long: `is too long to be read whole here.`,
  bare: 'cites nothing, so no origin is recorded for it.',
  own: 'cites nothing: it is marked as the owner’s own call.',
  cycle: 'was already on the path: the citations go round in a circle.',
  depth: `is more than ${String(MAX_DEPTH)} steps away, which is as far as a trace goes.`,
  calls: `was not followed: one trace makes at most ${String(MAX_CALLS)} requests for notes and links.`,
  visits: `has paths that were not followed: one trace stops after ${String(MAX_VISITS)} steps in all.`,
};

/** A step's place, as a link to the line, the source or the pinned code. */
function Place({ hop, asOf, open = true }: { hop: Hop; asOf: string | undefined; open?: boolean }) {
  const { loc } = hop;
  if (isNote(loc)) {
    return (
      <>
        {open ? (
          <RouterLink
            to={inspectHref({ vault: loc.vault, note: loc.note, line: loc.line_id, as_of: asOf })}
            className={`${LINK} min-w-0 break-words`}
          >
            {noteName(loc)}
          </RouterLink>
        ) : (
          <span className="min-w-0 break-words text-fg">{noteName(loc)}</span>
        )}{' '}
        <span className="text-sm break-all text-fg-muted">
          {loc.vault}/{loc.note}
        </span>
      </>
    );
  }
  const code = 'path' in loc;
  const fragment = code ? describeAnchor(anchorFor(loc))?.fragment : undefined;
  const anchor = hop.drift?.anchor ?? (code ? anchorFor(loc) : `code://${loc.repo}@${loc.commit}`);
  return (
    <>
      <RouterLink
        to={codeReaderHref(anchor, asOf)}
        className={`${LINK} min-w-0 font-mono text-mono break-all`}
      >
        {code ? `${loc.path}${fragment ? `#${fragment}` : ''}` : loc.repo}
      </RouterLink>{' '}
      <span className="text-sm text-fg-muted">at {shortOid(loc.commit)}</span>
    </>
  );
}

/** One step: how it was reached, where it is, and for a line who wrote what. */
function Step({ hop, asOf }: { hop: Hop; asOf: string | undefined }) {
  const { line, raw, via } = hop;
  const replaced = line ? replacedCount(line, asOf ?? today(), { raw }) : 0;
  return (
    <li className="flex min-w-0 flex-col gap-1">
      <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        <span className="text-sm text-fg-muted">{via ? VIA[via] : 'from'}</span>
        <Place hop={hop} asOf={asOf} />
        {hop.at.length > 0 ? (
          <span className="text-sm text-fg-muted">{hop.at.map(locatorText).join(', ')}</span>
        ) : null}
        {line ? <AuthorChip author={line.author} /> : null}
        {replaced > 0 ? <SupersededMark count={replaced} /> : null}
        {hop.drift ? <DriftChip drift={hop.drift.drift} /> : null}
      </span>
      {raw === undefined ? null : (
        <span className="line-clamp-2">
          <LineText text={parseLine(raw).body} struck={replaced > 0} />
        </span>
      )}
    </li>
  );
}

/** The paths, each from what the line cites to where it ends; the line itself is left out. */
function Paths({ paths, asOf, label }: { paths: Path[]; asOf: string | undefined; label: string }) {
  return (
    <ol aria-label={label} className="mt-2 flex flex-col gap-3">
      {paths.map(([, ...hops], i) => (
        <li key={i} className="border-l border-line pl-3">
          <span className="text-sm text-fg-muted">
            {paths.length === 1 ? 'Path' : `Path ${String(i + 1)}`}, {some(hops.length, 'step')}
          </span>
          <ol className="mt-1 flex flex-col gap-2">
            {hops.map((hop, j) => (
              <Step key={j} hop={hop} asOf={asOf} />
            ))}
          </ol>
        </li>
      ))}
    </ol>
  );
}

function GapRow({ gap, asOf }: { gap: Gap; asOf: string | undefined }) {
  const last = gap.paths[0]?.at(-1);
  if (!last) return null;
  const onLine = last.via === undefined;
  return (
    <li className="flex min-w-0 flex-col gap-1 text-md">
      <span className="min-w-0 text-fg">
        {onLine ? 'This line' : <Place hop={last} asOf={asOf} open={gap.reason !== 'unread'} />}{' '}
        {STOPPED[gap.reason]}
      </span>
      {onLine ? null : (
        <details>
          <summary className="w-fit cursor-pointer rounded-sm py-1 text-sm text-fg-muted hover:text-fg">
            {some(gap.paths.length, 'path')} stopped here
          </summary>
          <Paths paths={gap.paths} asOf={asOf} label="Paths that stopped here" />
        </details>
      )}
    </li>
  );
}

function Counted({ count, asOf }: { count: OriginCount; asOf: string | undefined }) {
  const gapsId = useId();
  const meaning = originsMeaning(count);
  return (
    <>
      {meaning ? <p className="text-md text-fg-muted">{meaning}</p> : null}
      {count.origins.length > 0 ? (
        <ul aria-label="Visible origins" className="flex flex-col gap-2">
          {count.origins.map((origin) => {
            const { loc, versions, paths } = origin;
            const note = isNote(loc);
            return (
              <li key={origin.key} className="rounded-md border border-line px-3 py-1">
                <details>
                  <summary className="cursor-pointer rounded-sm py-1 text-md break-words text-fg hover:text-accent">
                    {note ? (
                      <CitationGlyph className="mr-1 inline-block align-middle text-edge-citation" />
                    ) : (
                      <CodeGlyph className="mr-1 inline-block align-middle text-edge-anchor" />
                    )}
                    <span className="font-medium break-all">
                      {note
                        ? noteName(loc)
                        : 'path' in loc
                          ? loc.path
                          : `commit ${shortOid(loc.commit)}`}
                    </span>{' '}
                    <span className="text-sm break-all text-fg-muted">
                      {note ? `${loc.vault}/${loc.note}` : loc.repo}
                    </span>{' '}
                    <span className="text-sm text-fg-muted tabular-nums">
                      · {some(paths.length, 'path')}
                    </span>
                  </summary>
                  <div className="pb-2">
                    <p className="text-sm break-words text-fg-muted">
                      {versions.length === 1 ? 'Version ' : 'Versions '}
                      {versions.map(note ? shortChecksum : shortOid).join(', ')}
                    </p>
                    <Paths paths={paths} asOf={asOf} label="Citation paths" />
                  </div>
                </details>
              </li>
            );
          })}
        </ul>
      ) : null}
      {count.complete ? null : (
        <div className="rounded-md border border-warning bg-warning-soft px-3 py-2">
          <p id={gapsId} className="text-md font-medium text-warning">
            What was not followed to an origin
          </p>
          <ul aria-labelledby={gapsId} className="mt-2 flex flex-col gap-2">
            {count.gaps.map((gap) => (
              <GapRow key={gap.key} gap={gap} asOf={asOf} />
            ))}
          </ul>
        </div>
      )}
      <p className="text-sm text-fg-muted">
        Only links you can read are followed, as they are now
        {asOf ? `, not as they were on ${asOf.slice(0, 10)}` : ''}. The writer may have seen another
        version of a cited note. What was only served to a session is never counted.
      </p>
    </>
  );
}

/**
 * The origins behind `line`, on demand. Key it by line: another line starts closed, and
 * a trace under way ends with the view.
 */
export function OriginsView({
  line,
  raw,
  asOf,
}: {
  line: ObsLine;
  /** The line as the file holds it. */
  raw: string | undefined;
  /** The day the view shows, kept on every link. The trace itself is of now. */
  asOf?: string | undefined;
}) {
  const api = useApi();
  const [state, setState] = useState<State>({ status: 'idle' });
  const running = useRef<AbortController | null>(null);
  const trace = useRef<HTMLButtonElement>(null);
  useEffect(
    () => () => {
      running.current?.abort();
    },
    [],
  );

  const start = useCallback(() => {
    running.current?.abort();
    const controller = new AbortController();
    running.current = controller;
    // Try again and Cancel go away with what they act on: the focus goes to what stays.
    trace.current?.focus();
    setState({ status: 'tracing' });
    const settle = (next: State) => {
      if (controller.signal.aborted) return;
      running.current = null;
      if (document.activeElement?.hasAttribute('data-cancel-trace')) trace.current?.focus();
      setState(next);
    };
    traceOrigins(api, line, raw, controller.signal).then(
      (count) => {
        settle({ status: 'done', count });
      },
      (error: unknown) => {
        settle(
          error instanceof AccessEnded
            ? { status: 'closed' }
            : {
                status: 'failed',
                error:
                  error instanceof ApiError
                    ? error
                    : new Error('The citations could not be followed.'),
              },
        );
      },
    );
  }, [api, line, raw]);

  if (!canTrace(line)) return null;
  const { status } = state;
  const tracing = status === 'tracing';
  return (
    <div role="group" aria-label="Recorded origins" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          ref={trace}
          aria-disabled={tracing || undefined}
          onClick={() => {
            if (!tracing) start();
          }}
        >
          {status === 'idle' || status === 'stopped' || tracing
            ? 'Trace to recorded origins'
            : 'Trace again'}
        </Button>
        {tracing ? (
          <Button
            variant="ghost"
            data-cancel-trace=""
            onClick={() => {
              running.current?.abort();
              running.current = null;
              trace.current?.focus();
              setState({ status: 'stopped' });
            }}
          >
            Cancel
          </Button>
        ) : null}
      </div>
      {/* Always in the page, so that each change of it is read out. */}
      <p
        role="status"
        className={`text-md ${state.status === 'done' ? 'font-medium text-fg' : 'text-fg-muted'}`}
      >
        {state.status === 'done'
          ? originsSentence(state.count)
          : status === 'tracing'
            ? 'Following the citations…'
            : status === 'stopped'
              ? 'Cancelled. Nothing of this trace is shown.'
              : status === 'closed'
                ? 'You can no longer read this vault, so nothing of this trace is shown.'
                : status === 'idle'
                  ? 'Several citations can rest on one report. This follows them back.'
                  : ''}
      </p>
      {state.status === 'failed' ? <ServerError error={state.error} onRetry={start} /> : null}
      {state.status === 'done' ? <Counted count={state.count} asOf={asOf} /> : null}
    </div>
  );
}
