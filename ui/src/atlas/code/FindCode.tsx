// Find code: a symbol by its name, or a file by part of its path, opened in its place in
// the repository (design spec 8.1). It asks for code alone, so what notes hold neither
// fills the answer nor hides it.

import { useEffect, useId, useMemo, useRef, useState, type SubmitEvent } from 'react';
import { useLocation } from 'react-router';

import { ApiError } from '../../api/client';
import { useApi } from '../../app/session-context';
import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { LoadingState } from '../../components/states';
import { findCode, type FindAnswer, type Found } from './find';
import { KindIcon } from './icons';
import { useRepositoryNames } from './names';
import { placeKey, type CodePlace } from './place';
import { useRoving } from './useRoving';

interface Ask {
  text: string;
  repo: string | null;
  n: number;
  /** Asked by the page and not by the person: what it finds is listed, and never opened. */
  offered?: boolean;
}

/** The longest text the field takes. */
const LONGEST = 200;

type Outcome = { ask: Ask } & ({ answer: FindAnswer } | { error: ApiError });

function describe(found: Found): string {
  const where = found.place.path ?? '';
  const line = found.line === null ? '' : `, line ${String(found.line)}`;
  if (found.kind === 'file') return where;
  return found.kind === 'match' ? `${where}${line}` : `${found.kind} in ${where}${line}`;
}

export function FindCode({
  place,
  offer = null,
  onAsk,
  onOpen,
}: {
  /** The code shown now: its repository is the one searched. */
  place: CodePlace | null;
  /** What the field starts with and looks for at once, as far as the field holds it. */
  offer?: string | null;
  /** The person looks for `text`. */
  onAsk?: (text: string) => void;
  onOpen: (place: CodePlace) => void;
}) {
  const api = useApi();
  const id = useId();
  const repo = place?.repo ?? null;
  // Cut to what the field holds, and not in the middle of a character of two units.
  const [text, setText] = useState(offer?.slice(0, LONGEST).replace(/[\uD800-\uDBFF]$/, '') ?? '');
  // The offer is `text` until the person types.
  const [ask, setAsk] = useState<Ask | null>(
    offer === null ? null : { text, repo, n: 0, offered: true },
  );
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const names = useRepositoryNames();
  const here = place === null ? null : placeKey(place);
  // The address holds every choice made on the Atlas: a note, a vault, a date, code.
  const address = useLocation().search;
  const latest = useRef({ address, onOpen });
  useEffect(() => {
    latest.current = { address, onOpen };
  });

  useEffect(() => {
    if (ask === null) return;
    const controller = new AbortController();
    const askedAt = latest.current.address;
    findCode(api, ask.text, ask.repo, controller.signal).then(
      (answer) => {
        if (controller.signal.aborted) return;
        setOutcome({ ask, answer });
        // One definition of that name is what was asked for: it opens, unless the
        // person has chosen something else meanwhile, or did not ask.
        const only = answer.definitions === 1 && !ask.offered ? answer.found[0] : undefined;
        if (only && latest.current.address === askedAt) latest.current.onOpen(only.place);
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setOutcome({
          ask,
          error:
            error instanceof ApiError
              ? error
              : new ApiError(0, 'internal', error instanceof Error ? error.message : String(error)),
        });
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, ask]);

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    const wanted = text.trim();
    if (!wanted) return;
    onAsk?.(wanted);
    setAsk((last) => ({ text: wanted, repo, n: (last?.n ?? 0) + 1 }));
  };
  const settled = outcome !== null && outcome.ask === ask ? outcome : null;
  const found = settled && 'answer' in settled ? settled.answer.found : [];
  return (
    <form role="search" aria-label="Find code" onSubmit={submit} className="px-3 pt-3">
      <label htmlFor={id} className="mb-1 block text-xs text-fg-subtle uppercase">
        Find code
      </label>
      <div className="flex gap-2">
        <input
          id={id}
          type="search"
          value={text}
          maxLength={LONGEST}
          autoComplete="off"
          spellCheck={false}
          placeholder="Symbol or path"
          aria-describedby={`${id}-where`}
          onKeyDown={(event) => {
            // Escape empties the field first, and goes up a level only from an empty one.
            if (event.key !== 'Escape' || text === '') return;
            event.preventDefault();
            setText('');
            setAsk(null);
          }}
          onChange={(event) => {
            setText(event.target.value);
            if (event.target.value === '') setAsk(null);
          }}
          className="min-h-9 min-w-0 flex-1 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg placeholder:text-fg-subtle"
        />
        <Button type="submit">Find</Button>
      </div>
      <p
        id={`${id}-where`}
        title={repo ?? undefined}
        className="mt-1 text-xs break-words text-fg-muted"
      >
        {repo === null ? 'In every repository' : `In ${names.of(repo)}`}
      </p>
      {ask !== null && settled === null ? (
        <div className="pt-2">
          <LoadingState label="Finding code" lines={2} />
        </div>
      ) : null}
      {settled && 'error' in settled ? (
        <div className="pt-2">
          <ServerError
            error={settled.error}
            onRetry={() => {
              setAsk({ ...settled.ask, n: settled.ask.n + 1 });
            }}
          />
        </div>
      ) : null}
      <p role="status" className="mt-1 text-sm break-words text-fg-muted empty:hidden">
        {settled && 'answer' in settled
          ? found.length === 0
            ? `No code found for “${settled.ask.text}”.`
            : `${String(found.length)}${settled.answer.more ? ' or more' : ''} ${found.length === 1 ? 'place' : 'places'} for “${settled.ask.text}”`
          : ''}
      </p>
      {settled && 'answer' in settled && settled.answer.more && settled.ask.repo === null ? (
        <p className="text-xs text-fg-muted">Open a repository to look in it alone.</p>
      ) : null}
      {found.length > 0 ? (
        // Mounted for each answer, so its tab stop is the first row.
        <Results
          found={found}
          here={here}
          everywhere={settled?.ask.repo === null}
          onOpen={onOpen}
        />
      ) : null}
    </form>
  );
}

function Results({
  found,
  here,
  everywhere,
  onOpen,
}: {
  found: readonly Found[];
  /** The key of the place shown now. */
  here: string | null;
  /** They are from any repository, so each row names its own. */
  everywhere: boolean;
  onOpen: (place: CodePlace) => void;
}) {
  const box = useRef<HTMLUListElement>(null);
  const roving = useRoving(box, found.length);
  const names = useRepositoryNames(useMemo(() => found.map((f) => f.place.repo), [found]));
  return (
    <ul ref={box} role="list" aria-label="Code found" {...roving.list} className="mt-1">
      {found.map((item, i) => (
        <li key={placeKey(item.place)}>
          <button
            type="button"
            {...roving.item(i)}
            aria-current={here === placeKey(item.place) ? 'true' : undefined}
            onClick={() => {
              onOpen(item.place);
            }}
            className={`flex w-full items-start gap-2 rounded-md px-2 py-1 text-left ${
              here === placeKey(item.place)
                ? 'bg-accent-soft text-accent-soft-fg'
                : 'text-fg hover:bg-surface-2'
            }`}
          >
            <span className="grid h-5 place-items-center">
              <KindIcon kind={item.place.symbol === null ? 'file' : 'symbol'} />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block font-mono text-mono break-all">{item.name}</span>{' '}
              <span className="block text-xs break-all text-fg-muted">{describe(item)}</span>
              {everywhere ? (
                <>
                  {' '}
                  <span title={item.place.repo} className="block text-xs break-all text-fg-muted">
                    {names.of(item.place.repo)}
                  </span>
                </>
              ) : null}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}
