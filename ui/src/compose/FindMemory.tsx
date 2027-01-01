// The first step of a correction: which memory is wrong. A search over the lines of the
// vaults the person can write to, shown in plain words with who wrote each and where.

import { useEffect, useId, useState, type RefObject } from 'react';

import { ApiError } from '../api/client';
import type { Hit } from '../api/generated';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { ServerError } from '../components/RetryLater';
import { AuthorChip, ProvenanceChip } from '../provenance';
import type { CorrectCaptureDraft } from './capture-request';
import { formatSavedSources } from './saved-sources';
import { plainText, scopeOf } from './plain';
import type { LinePlace } from './request';

export const FIND_DEBOUNCE_MS = 200;
const FIND_LIMIT = 20;

interface Found {
  key: string;
  hits: Hit[];
  more: boolean;
  /** Where the next page starts, when there is one. */
  cursor?: string;
  /** No line held every word: these hold the most. */
  partial: boolean;
  error?: Error;
}

/** A hit that is an observation line, as its place and its raw text. */
function lineOf(hit: Hit): { place: LinePlace; raw: string } | undefined {
  const loc = hit.line?.loc;
  const raw = hit.text?.find((t) => t.trimStart().startsWith('- [')) ?? hit.text?.[0];
  return loc?.line_id && raw !== undefined
    ? { place: { vault: loc.vault, note: loc.note, line_id: loc.line_id }, raw }
    : undefined;
}

export function FindMemory({
  query,
  onQuery,
  first,
  draft,
  onChoose,
  onCancel,
}: {
  query: string;
  onQuery: (query: string) => void;
  first: RefObject<HTMLElement | null>;
  draft?: CorrectCaptureDraft | undefined;
  onChoose: (line: LinePlace) => void;
  onCancel: () => void;
}) {
  const api = useApi();
  const session = useReadySession();
  const id = useId();
  const [tries, setTries] = useState(0);
  const [found, setFound] = useState<Found | null>(null);
  // The page a further one was asked of; other words have their own.
  const [further, setFurther] = useState<Found | null>(null);
  const words = query.trim();
  const key = JSON.stringify([words, tries]);
  const vaults = session.vaults.write;

  useEffect(() => {
    first.current?.focus();
  }, [first]);

  useEffect(() => {
    if (words === '') return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      api
        .call(
          'search',
          {
            query: words,
            scope: ['notes'],
            vault: vaults,
            limit: FIND_LIMIT,
            verbosity: 'detailed',
          },
          { signal: controller.signal },
        )
        .then(
          (answer) => {
            if (controller.signal.aborted) return;
            setFound({
              key,
              hits: answer.hits ?? [],
              more: answer.more,
              ...(answer.cursor === undefined ? {} : { cursor: answer.cursor }),
              partial: answer.match === 'partial',
            });
          },
          (cause: unknown) => {
            if (controller.signal.aborted) return;
            const error =
              cause instanceof Error ? cause : new ApiError(0, 'internal', String(cause));
            setFound({ key, hits: [], more: false, partial: false, error });
          },
        );
    }, FIND_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [api, key, vaults, words]);

  // Many replaced versions can fill a page before the current one, and more words may not
  // tell them apart: the next page is one press away.
  const showMore = (from: Found) => {
    setFurther(from);
    void api
      .call('search', {
        query: words,
        scope: ['notes'],
        vault: vaults,
        limit: FIND_LIMIT,
        verbosity: 'detailed',
        ...(from.cursor === undefined ? {} : { cursor: from.cursor }),
      })
      .then(
        (next): Found => ({
          key: from.key,
          hits: [...from.hits, ...(next.hits ?? [])],
          more: next.more,
          partial: from.partial,
          ...(next.cursor === undefined ? {} : { cursor: next.cursor }),
        }),
        (cause: unknown): Found => ({
          ...from,
          error: cause instanceof Error ? cause : new ApiError(0, 'internal', String(cause)),
        }),
      )
      .then((next) => {
        setFurther((now) => (now === from ? null : now));
        // Asked of words typed over since, or of a page already followed: dropped.
        setFound((now) => (now === from ? next : now));
      });
  };

  const answer = words !== '' && found?.key === key ? found : undefined;
  const lines = (answer?.hits ?? []).flatMap((hit) => {
    const line = lineOf(hit);
    return line && hit.line ? [{ ...line, hit, obs: hit.line }] : [];
  });
  const current = lines.filter(
    ({ hit, obs }) => !hit.superseded_by?.length && !obs.superseded_by?.length,
  );
  const replaced = lines.length - current.length;
  const status =
    words === ''
      ? 'Type a few words it holds, such as “launch date”.'
      : !answer
        ? 'Searching…'
        : answer.error
          ? ''
          : [
              current.length === 0 && answer.more
                ? `None of the first ${String(lines.length)} is a current memory.`
                : current.length === 0
                  ? 'No current memory you can change holds these words.'
                  : answer.partial
                    ? 'No memory holds every word. These hold the most:'
                    : `${String(current.length)} found.`,
              answer.more ? 'There are more: show them, or add a word.' : '',
              replaced > 0
                ? `${String(replaced)} already replaced ${replaced === 1 ? 'is' : 'are'} not listed.`
                : '',
            ]
              .filter(Boolean)
              .join(' ');

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-6 pt-4 pb-4">
        {draft ? (
          <>
            <p role="status" className="text-md text-fg">
              Draft restored. Choose the memory to correct to continue.
            </p>
            <section
              aria-label="Recovered draft"
              className="flex flex-col gap-2 rounded-lg border border-line bg-surface-2 p-3 text-md"
            >
              <p className="text-sm font-medium text-fg-muted">Your unsaved draft</p>
              {draft.words ? (
                <p className="break-words whitespace-pre-wrap text-fg">{draft.words}</p>
              ) : null}
              {draft.unsourced ? (
                <p className="text-sm text-fg-muted">Where said: {draft.unsourced}</p>
              ) : null}
              {formatSavedSources(draft.sources) ? (
                <p className="text-sm text-fg-muted">
                  Sources: {formatSavedSources(draft.sources)}
                </p>
              ) : null}
            </section>
          </>
        ) : null}
        <div>
          <label htmlFor={`${id}-query`} className="text-sm font-medium text-fg-muted">
            Which memory is wrong?
          </label>
          <input
            ref={first as RefObject<HTMLInputElement | null>}
            id={`${id}-query`}
            type="search"
            value={query}
            autoComplete="off"
            aria-describedby={`${id}-status`}
            className="mt-1 min-h-9 w-full min-w-0 rounded-md border border-line-control bg-surface-2 px-3 py-1 text-md text-fg placeholder:text-fg-subtle"
            onChange={(e) => {
              onQuery(e.target.value);
            }}
          />
          <p id={`${id}-status`} aria-live="polite" className="mt-1 text-sm text-fg-muted">
            {status}
          </p>
        </div>
        {answer?.error ? (
          <ServerError
            error={answer.error}
            onRetry={() => {
              setTries((n) => n + 1);
            }}
          />
        ) : null}
        {current.length > 0 ? (
          <ul aria-label="Memories" className="flex flex-col gap-2">
            {current.map(({ place, raw, obs }) => (
              <li key={`${place.vault} ${place.note} ${place.line_id}`}>
                <button
                  type="button"
                  className="flex w-full flex-col gap-2 rounded-md border border-line bg-surface p-3 text-left hover:bg-surface-2"
                  onClick={() => {
                    onChoose(place);
                  }}
                >
                  <span className="text-md break-words text-fg">{plainText(raw)}</span>
                  <span className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
                    <AuthorChip author={obs.author} />
                    <ProvenanceChip provenance={obs.provenance} />
                    <span>
                      {place.note} · {scopeOf(place.vault)}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        {answer?.more && answer.cursor !== undefined && !answer.error ? (
          <div>
            <Button
              aria-disabled={further === answer || undefined}
              onClick={() => {
                if (further !== answer) showMore(answer);
              }}
            >
              Show more
            </Button>
          </div>
        ) : null}
      </div>
      <div className="flex justify-end border-t border-line px-6 py-4">
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}
