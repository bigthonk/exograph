// One older memory a day, when there is one worth it: what the line says, why it matters
// today, when it is from, and what it cites. With nothing to offer it draws nothing. It
// writes nothing to a vault, and what the person decides on it stays in this browser.

import { useCallback, useId, useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router';

import { Button } from '../../components/Button';
import {
  AuthorChip,
  CategoryTag,
  LINK,
  LineText,
  ProvenanceChip,
  codeReaderHref,
  inspectHref,
} from '../../provenance';
import { locatorText } from '../../provenance/plain';
import { evidenceHref } from '../links';
import type { Loaded } from '../load';
import { noteName, scopeKey } from '../scope';
import { addDays } from '../time';
import type { PickSource, PickedLine } from './check';
import { MapReveal } from './MapReveal';
import type { MapStep } from './map';
import type { Rules } from './exclusions';
import { RediscoverySettings } from './RediscoverySettings';
import {
  SNOOZE_DAYS,
  choiceOf,
  dismiss,
  setChoice,
  setExcluded,
  snooze,
  stands,
  type Change,
} from './state';
import { useRediscovery, type RediscoveryInput } from './useRediscovery';
import { anchorLabel, originalText, reasonText, reasonTitle } from './words';

/** The most reasons given: the strongest say enough. */
const REASONS = 3;

export interface RediscoveryCardProps extends RediscoveryInput {
  /** A way on was taken: to the line, to what it cites, or to the Atlas. */
  onOpen?: ((pick: PickedLine, to: 'line' | 'source' | 'atlas') => void) | undefined;
  /** A step of the guided map was shown, with the Atlas address of the same place. */
  onMapStep?: ((step: MapStep) => void) | undefined;
}

function SourceLink({
  vault,
  source,
  onOpen,
}: {
  vault: string;
  source: PickSource;
  onOpen: () => void;
}) {
  if (source.kind === 'code') {
    return (
      <Link
        to={codeReaderHref(source.anchor)}
        className={`${LINK} font-mono text-mono break-all`}
        onClick={onOpen}
      >
        {anchorLabel(source.anchor)}
      </Link>
    );
  }
  return (
    <>
      <Link
        to={inspectHref({ vault, note: source.note })}
        className={`${LINK} break-words`}
        onClick={onOpen}
      >
        {source.title}
      </Link>
      {source.at === undefined ? null : (
        <span className="text-fg-muted">, {locatorText(source.at)}</span>
      )}
    </>
  );
}

/** What the person can do with the line of the day, besides opening it. */
interface Choices {
  onSnooze: () => void;
  onDismiss: () => void;
  onLeaveOut: (what: 'notes' | 'folders', path: string) => void;
}

function Memory({
  pick,
  loaded,
  rules,
  viewer,
  day,
  onFocusLost,
  onOpen,
  onMapStep,
  onSnooze,
  onDismiss,
  onLeaveOut,
}: Choices & {
  pick: PickedLine;
  loaded: Loaded;
  rules: Rules;
  viewer: string;
  day: string;
  /** The card leaves and the focus is in it. Always the same function. */
  onFocusLost: () => void;
  onOpen: (to: 'line' | 'source' | 'atlas') => void;
  onMapStep: RediscoveryCardProps['onMapStep'];
}) {
  const card = useRef<HTMLElement>(null);
  const titleId = useId();
  const [mapped, setMapped] = useState(false);
  // The card can go at any moment: by a choice made on it, at midnight, or because the
  // line may not be read any more. The focus must not fall off the page with it.
  useLayoutEffect(() => {
    const element = card.current;
    return () => {
      if (element?.contains(document.activeElement)) onFocusLost();
    };
  }, [onFocusLost]);

  const [lead] = pick.reasons;
  const slash = pick.note.lastIndexOf('/');
  const folder = slash < 0 ? null : pick.note.slice(0, slash);
  const unavailable = pick.record.sources.filter((source) => !source.resolved).length;
  return (
    <section
      ref={card}
      aria-labelledby={titleId}
      className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-4 shadow-sm motion-safe:animate-fade-in"
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 id={titleId} className="text-lg text-fg">
          A memory for today
        </h2>
        {lead ? (
          <span className="inline-flex h-6 items-center rounded-sm border border-line bg-surface-2 px-2 text-xs text-fg">
            {reasonTitle(lead)}
          </span>
        ) : null}
      </div>
      <h3 className="min-w-0 text-lg text-fg">
        <LineText text={pick.words} />
      </h3>
      <div className="flex flex-wrap items-center gap-2">
        <CategoryTag category={pick.record.category} />
        <ProvenanceChip provenance={pick.record.provenance} />
        <AuthorChip author={pick.record.author} />
      </div>
      <p className="min-w-0 text-sm break-words text-fg-muted">
        {pick.title || noteName(pick.note)} · {pick.vault} · {pick.note}
      </p>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-md">
        <dt className="text-fg-muted">Why today</dt>
        <dd className="min-w-0 break-words text-fg">
          {pick.reasons.slice(0, REASONS).map((reason) => (
            <p key={reason.kind}>{reasonText(reason, pick.original)}</p>
          ))}
        </dd>
        <dt className="text-fg-muted">From</dt>
        <dd className="text-fg tabular-nums">{originalText(pick.original, day)}</dd>
        <dt className="text-fg-muted">Source</dt>
        <dd className="min-w-0 text-fg">
          <ul className="flex flex-col gap-1">
            {pick.sources.map((source) => (
              <li key={source.kind === 'note' ? source.note : source.anchor}>
                <SourceLink
                  vault={pick.vault}
                  source={source}
                  onOpen={() => {
                    onOpen('source');
                  }}
                />
              </li>
            ))}
          </ul>
          {unavailable > 0 ? (
            <p className="text-sm text-fg-muted">
              It cites {String(unavailable)} more that {unavailable === 1 ? 'is' : 'are'} not in a
              vault you can read.
            </p>
          ) : null}
        </dd>
      </dl>
      <div className="flex flex-wrap items-center gap-2">
        <Link
          to={evidenceHref(pick)}
          className="inline-flex h-9 items-center rounded-md border border-line-control bg-surface px-3 text-md font-medium text-fg hover:bg-surface-2"
          onClick={() => {
            onOpen('line');
          }}
        >
          Open
        </Link>
        <Button
          aria-expanded={mapped}
          onClick={() => {
            setMapped(!mapped);
          }}
        >
          Show on map
        </Button>
        <Button variant="ghost" onClick={onSnooze}>
          Snooze for a week
        </Button>
        <Button variant="ghost" onClick={onDismiss}>
          Dismiss
        </Button>
      </div>
      {mapped ? (
        <MapReveal
          loaded={loaded}
          pick={pick}
          rules={rules}
          onStep={onMapStep}
          onLeave={() => {
            onOpen('atlas');
          }}
        />
      ) : null}
      <details>
        <summary className="cursor-pointer text-md text-fg-muted">What may be offered</summary>
        <div className="mt-3 flex flex-col gap-3">
          <div className="flex flex-wrap gap-2">
            <Button
              onClick={() => {
                onLeaveOut('notes', pick.note);
              }}
            >
              Leave out this note
            </Button>
            {folder === null ? null : (
              <Button
                onClick={() => {
                  onLeaveOut('folders', folder);
                }}
              >
                Leave out the folder {folder}
              </Button>
            )}
          </div>
          <RediscoverySettings viewer={viewer} vault={pick.vault} />
        </div>
      </details>
    </section>
  );
}

export function RediscoveryCard({ onOpen, onMapStep, ...input }: RediscoveryCardProps) {
  const { viewer, readable, loaded } = input;
  const { state, update, day, pick, rules } = useRediscovery(input);
  const home = useRef<HTMLDivElement>(null);
  const focusHome = useCallback(() => {
    home.current?.focus({ preventScroll: true });
  }, []);
  const vault = loaded?.scope.vault;
  const here = JSON.stringify([viewer, loaded ? scopeKey(loaded.scope) : null, day]);
  // What was just done, with the way back. It belongs to one person, project and day.
  const [done, setDone] = useState<{ here: string; text: string; undo: (() => boolean) | null }>({
    here,
    text: '',
    undo: null,
  });
  const notice = done.here === here ? done : null;
  const say = (text: string, undo: (() => boolean) | null) => {
    setDone({ here, text, undo });
  };
  if (vault === undefined || !readable.includes(vault)) return null;
  /** Makes a change, with a way back for as long as it stands as it was made. */
  const decide = (text: string, change: Change, back: Change) => {
    const written = update(change);
    say(text, () => {
      const stood = stands(viewer, written);
      if (stood) update(back);
      return stood;
    });
  };

  return (
    <div ref={home} tabIndex={-1} data-rediscovery>
      <div
        className={
          notice?.text ? 'flex flex-wrap items-center gap-2 text-md text-fg-muted' : 'sr-only'
        }
      >
        <p role="status">{notice?.text ?? ''}</p>
        {notice?.undo ? (
          <Button
            variant="ghost"
            onClick={() => {
              const undone = notice.undo?.();
              focusHome();
              say(undone ? 'Taken back.' : 'It was changed since then, and stays as it is.', null);
            }}
          >
            Undo
          </Button>
        ) : null}
      </div>
      {state.off ? (
        <p className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
          The daily memory is off.
          <Button
            variant="ghost"
            onClick={() => {
              focusHome();
              update((s) => ({ ...s, off: false }));
            }}
          >
            Turn it on
          </Button>
        </p>
      ) : null}
      {pick && loaded ? (
        <Memory
          key={`${here}\n${pick.note}\n${pick.line}`}
          pick={pick}
          loaded={loaded}
          rules={rules}
          viewer={viewer}
          day={day}
          onFocusLost={focusHome}
          onMapStep={onMapStep}
          onOpen={(to) => {
            onOpen?.(pick, to);
          }}
          onSnooze={() => {
            const until = addDays(day, SNOOZE_DAYS);
            const before = choiceOf(state, vault, pick);
            decide(
              `Snoozed. It may come back from ${until}.`,
              (s) => snooze(s, vault, pick, until),
              (s) => setChoice(s, vault, pick, before),
            );
          }}
          onDismiss={() => {
            const before = choiceOf(state, vault, pick);
            decide(
              'Dismissed. This line is not offered again.',
              (s) => dismiss(s, vault, pick),
              (s) => setChoice(s, vault, pick, before),
            );
          }}
          onLeaveOut={(what, path) => {
            decide(
              `Lines of ${path} are left out from now on.`,
              (s) => setExcluded(s, vault, what, path, true),
              (s) => setExcluded(s, vault, what, path, false),
            );
          }}
        />
      ) : null}
    </div>
  );
}
