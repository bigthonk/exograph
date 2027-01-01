// What a note's reversals and predictions rest on: the cards of ../reflections over the note
// as it reads now, alongside each evidence item's stamp timing relative to the selected
// historical day. It takes the place of the days while it is open.

import { useEffect, useId, useMemo, useRef, useState, type RefObject } from 'react';
import { Link } from 'react-router';

import { useApi, useReadySession } from '../../app/session-context';
import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { LoadingState } from '../../components/states';
import {
  LINK,
  LineText,
  currentDay,
  inspectHref,
  inspectLineHref,
  parseLine,
} from '../../provenance';
import { rangeText as periodRangeText } from '../../provenance/plain';
import { rangeText } from '../model';
import { ReflectionCards, reflect } from '../reflections';
import {
  about,
  availabilitySummary,
  evidenceAvailability,
  isEmpty,
  itemRecordingText,
  readEvidence,
  type Evidence,
  type EvidenceAvailability,
  type EvidenceItem,
  type EvidenceNote,
} from './evidence';
import { count } from './words';

type Got = { round: number } & ({ evidence: Evidence } | { error: Error });

/** Items shown per availability group before asking for more, to keep keyboard navigation short. */
const INITIAL_ITEMS = 12;
const MORE_STEP = 48;

function spoken(item: EvidenceItem): string {
  return (item.words ?? `a line of ${item.title}`).replace(
    /\[\[([^\]|#]*)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]/g,
    (_, title: string, alias: string | undefined) => alias ?? title,
  );
}

function datesLine(item: EvidenceItem): string {
  if (item.isPrediction) {
    const period =
      item.raw === undefined
        ? 'unknown (line text not read)'
        : (() => {
            const effective = parseLine(item.raw).effective;
            if (effective) return periodRangeText(effective);
            return item.shortened ? 'unknown (line shortened by server)' : 'none';
          })();
    return `Period named: ${period} · Observed: ${item.line.date ?? 'unknown'}`;
  }
  const effective = rangeText(item.dates) ?? 'none';
  return `Effective: ${effective} · Observed: ${item.line.date ?? 'unknown'}`;
}

function itemDestination(item: EvidenceItem): { href: string; label: string } {
  if (!item.loc.cut && item.loc.line_id !== undefined) {
    return { href: inspectLineHref(item.loc), label: 'Open line in the Inspector' };
  }
  return {
    href: inspectHref({ vault: item.loc.vault, note: item.loc.note }),
    label: 'Open note in the Inspector',
  };
}

interface GroupSpec {
  id: 'after' | 'unknown' | 'by';
  title: string;
  badge: string;
  items: readonly EvidenceItem[];
  headingClass: string;
  itemClass: string;
  badgeClass: string;
}

function AvailabilityGroup({
  group,
  day,
  notePath,
}: {
  group: GroupSpec;
  day: string;
  notePath: string;
}) {
  const [shown, setShown] = useState(INITIAL_ITEMS);
  const list = useRef<HTMLUListElement>(null);
  const next = useRef<number | null>(null);
  useEffect(() => {
    if (next.current === null) return;
    const item = list.current?.children[next.current];
    next.current = null;
    if (item instanceof HTMLElement) item.focus();
  }, [shown]);
  const rest = group.items.length - shown;

  return (
    <div role="group" aria-label={group.title} className="flex flex-col gap-2">
      <h4 className={group.headingClass}>{group.title}</h4>
      <ul ref={list} className="flex flex-col gap-2">
        {group.items.slice(0, shown).map((item) => {
          const dest = itemDestination(item);
          return (
            <li key={item.key} tabIndex={-1} className={`${group.itemClass} scroll-mt-16`}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium text-fg-subtle uppercase">
                  {item.roles.join(' · ')}
                </span>
                <span className={group.badgeClass}>{group.badge}</span>
                {item.loc.note !== notePath ? (
                  <span className="text-xs text-fg-muted">
                    {item.title} ({item.loc.note})
                  </span>
                ) : null}
              </div>
              <p className="text-md text-fg">
                {item.words !== undefined ? (
                  <LineText text={item.words} />
                ) : (
                  <span className="text-fg-muted italic">The text of this line was not read.</span>
                )}
              </p>
              {item.shortened ? (
                <p className="text-sm text-warning">
                  The server shortened this line, so details may be missing.
                </p>
              ) : null}
              <p className="text-sm text-fg tabular-nums">{itemRecordingText(item, day)}</p>
              <p className="text-xs text-fg-muted tabular-nums">{datesLine(item)}</p>
              <p className="text-xs text-fg-muted">
                <Link className={`${LINK} scroll-mt-16`} to={dest.href}>
                  {dest.label}
                  <span className="sr-only">: {spoken(item)}</span>
                </Link>
              </p>
            </li>
          );
        })}
      </ul>
      {rest > 0 ? (
        <p className="flex flex-wrap items-center gap-2">
          <Button
            className="min-h-8 scroll-mt-16 text-sm"
            onClick={() => {
              next.current = shown;
              setShown(shown + Math.min(rest, MORE_STEP));
            }}
          >
            Show {count(Math.min(rest, MORE_STEP), 'more item')}
          </Button>
          {rest > MORE_STEP ? (
            <span className="text-sm text-fg-muted">
              {count(rest, 'item is', 'items are')} not shown
            </span>
          ) : null}
        </p>
      ) : null}
    </div>
  );
}

function AvailabilitySection({
  availability,
  notePath,
  onJumpToCards,
}: {
  availability: EvidenceAvailability;
  notePath: string;
  onJumpToCards: (() => void) | null;
}) {
  const heading = useId();
  const { day, validDay, after, unknown, by } = availability;
  const groups: GroupSpec[] = [
    {
      id: 'after',
      title: `Recorded after ${day} (by stamp)`,
      badge: `Recorded after ${day}`,
      items: after,
      headingClass: 'text-sm font-semibold text-warning',
      itemClass: 'flex flex-col gap-1 rounded-md border border-warning bg-surface p-3',
      badgeClass:
        'rounded-sm border border-warning bg-warning-soft px-2 text-xs font-medium text-warning',
    },
    {
      id: 'unknown',
      title: 'Recording time unknown',
      badge: 'Recording time unknown',
      items: unknown,
      headingClass: 'text-sm font-semibold text-fg-muted',
      itemClass: 'flex flex-col gap-1 rounded-md border border-line bg-surface p-3',
      badgeClass:
        'rounded-sm border border-line bg-surface-2 px-2 text-xs font-medium text-fg-muted',
    },
    {
      id: 'by',
      title: `Already recorded by ${day} (by stamp)`,
      badge: `Already recorded by ${day}`,
      items: by,
      headingClass: 'text-sm font-semibold text-success',
      itemClass: 'flex flex-col gap-1 rounded-md border border-line bg-surface p-3',
      badgeClass:
        'rounded-sm border border-success bg-success-soft px-2 text-xs font-medium text-success',
    },
  ];
  const visible = groups.filter((group) => group.items.length > 0);

  return (
    <section
      aria-labelledby={heading}
      className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-4"
    >
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h3 id={heading} className="text-md font-semibold text-fg">
          Evidence availability for {day}
        </h3>
        {onJumpToCards ? (
          <Button className="ml-auto min-h-8 scroll-mt-16 text-sm" onClick={onJumpToCards}>
            Jump to reflection cards
          </Button>
        ) : null}
      </div>
      <p className="text-md text-fg">{availabilitySummary(availability)}</p>
      {validDay && visible.length > 0 ? (
        <div className="flex flex-col gap-4">
          {visible.map((group) => (
            <AvailabilityGroup
              key={`${day}\n${group.id}`}
              group={group}
              day={day}
              notePath={notePath}
            />
          ))}
        </div>
      ) : null}
    </section>
  );
}

export function EvidenceView({
  note,
  day,
  life,
  onRefused,
  onBack,
}: {
  note: EvidenceNote;
  /** The day it was opened from. */
  day: string;
  /** Told of each call that the server refuses, also after the reader has left. */
  onRefused: () => void;
  /**
   * Ends with the days, not with this view: a refusal can be on its way when the reader goes
   * back to them, and a call that is called off would never tell of it.
   */
  life: RefObject<AbortController | null>;
  onBack: () => void;
}) {
  const api = useApi();
  const { caller } = useReadySession();
  const [round, setRound] = useState(0);
  const [got, setGot] = useState<Got | null>(null);
  const heading = useId();
  const top = useRef<HTMLHeadingElement>(null);
  const cardsBox = useRef<HTMLDivElement>(null);
  useEffect(() => {
    top.current?.focus();
  }, []);
  useEffect(() => {
    const { signal } = life.current ?? new AbortController();
    let here = true;
    readEvidence(api, note, signal, onRefused).then(
      (evidence) => {
        if (here) setGot({ round, evidence });
      },
      (error: unknown) => {
        if (!here || signal.aborted) return;
        setGot({ round, error: error instanceof Error ? error : new Error(String(error)) });
      },
    );
    return () => {
      here = false;
    };
  }, [api, note, round, life, onRefused]);

  const settled = got?.round === round ? got : null;
  const evidence = settled && 'evidence' in settled ? settled.evidence : undefined;
  const all = useMemo(() => {
    if (!evidence) return undefined;
    const written = evidence.reads.flatMap((read) => (read.lines ?? []).map((l) => l.written));
    return reflect({ reads: evidence.reads, today: currentDay(written) });
  }, [evidence]);
  // The cards on screen are those of the note. Availability is worked out from all of them:
  // an outcome of a line that replaces one of the note's is on a card of another note.
  const cards = useMemo(
    () => (evidence && all ? about(all, note.vault, evidence.path) : undefined),
    [evidence, all, note.vault],
  );
  const availability = useMemo(
    () => (evidence && all ? evidenceAvailability(evidence, all, note.vault, day) : undefined),
    [evidence, all, note.vault, day],
  );

  return (
    <section aria-labelledby={heading} className="flex flex-col gap-4">
      <div className="sticky top-0 z-10 flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line bg-surface-2 py-2">
        <h2 id={heading} ref={top} tabIndex={-1} className="text-lg font-semibold text-fg">
          Evidence: {note.title}
        </h2>
        <p
          data-testid="evidence-selected-day"
          className="rounded-sm border border-line bg-surface px-2 py-1 text-sm font-medium text-fg tabular-nums"
        >
          Selected day: {day}
        </p>
        <Button className="ml-auto min-h-8 text-sm" onClick={onBack}>
          Back to the timelapse
        </Button>
      </div>
      <p className="text-md text-fg-muted">
        These are the note’s lines as they read now, not as they stood on {day}. Recording status
        below compares each line’s stamp against {day}, never its effective or observation date. A
        stamp is what a line says about when it was written down; it does not prove when the vault
        first held it.
      </p>
      {settled && 'error' in settled ? (
        <ServerError
          error={settled.error}
          onRetry={() => {
            setRound((n) => n + 1);
            // The button goes with the answer: the heading takes the focus.
            top.current?.focus();
          }}
        />
      ) : !evidence || !cards || !availability ? (
        <LoadingState label="Reading the evidence" />
      ) : (
        <>
          <AvailabilitySection
            availability={availability}
            notePath={evidence.path}
            onJumpToCards={
              isEmpty(cards)
                ? null
                : () => {
                    cardsBox.current?.focus();
                  }
            }
          />
          {isEmpty(cards) ? (
            <p className="text-md text-fg">
              {[...availability.after, ...availability.unknown, ...availability.by].some(
                (item) =>
                  item.isPrediction ||
                  item.line.category === 'supersedes' ||
                  (item.line.superseded_by?.length ?? 0) > 0,
              )
                ? 'No reflection card could be built from what was read of this note (lines without a line id are not shown as cards).'
                : 'No replaced position and no prediction was found in what was read of this note.'}
              {cards.incomplete.length > 0
                ? ` Not read whole: ${cards.incomplete.join(', ')}.`
                : ''}
            </p>
          ) : (
            <div ref={cardsBox} tabIndex={-1} className="scroll-mt-16">
              <ReflectionCards reflections={cards} viewer={caller.actor} />
            </div>
          )}
          {evidence.unsure || evidence.skipped + evidence.failed > 0 ? (
            <p className="text-md text-fg-muted">
              {[
                evidence.skipped > 0
                  ? `${count(evidence.skipped, 'more linked note was', 'more linked notes were')} not read.`
                  : '',
                evidence.unsure
                  ? 'More notes may be linked with this one than are known here.'
                  : '',
                evidence.failed > 0
                  ? `${count(evidence.failed, 'linked note', 'linked notes')} could not be read.`
                  : '',
              ]
                .filter(Boolean)
                .join(' ')}{' '}
              A replacement, an objection or an outcome can be missing here.
            </p>
          ) : null}
        </>
      )}
      <p>
        <Link className={LINK} to={inspectHref({ vault: note.vault, note: note.path })}>
          Open the note in the Inspector
        </Link>
      </p>
    </section>
  );
}
