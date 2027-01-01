// The drill-down of one value: what was counted, what was in the denominator and not
// counted, and what the records leave open, each with links to its records.

import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';

import { Button } from '../../components/Button';
import { LINK, identityName, inspectHref } from '../../provenance';
import { placeKey } from './records';
import type { Cited, Item, PlaceRef, Value } from './types';
import { MISSES, ROLES, timeText } from './words';

/** The words of a line, or the title of a note. */
export type WordsOf = (place: PlaceRef) => string | undefined;

/** Items listed before "Show more", and by each press of it. */
export const LISTED = 10;
/** Records listed for one item before "Show more". */
export const CITED = 6;

export function ReplacedBadge() {
  return (
    <span className="ml-2 inline-flex min-h-6 items-center rounded-sm border border-warning bg-warning-soft px-2 text-xs text-fg">
      Replaced line
    </span>
  );
}

export function PlaceLink({
  place,
  wordsOf,
  replaced,
}: {
  place: PlaceRef;
  wordsOf?: WordsOf | undefined;
  replaced?: boolean | undefined;
}) {
  const { vault, note, line_id } = place;
  const words = wordsOf?.(place) || undefined;
  const where = `${note}${line_id === undefined ? '' : `, line ${line_id}`} in ${vault}`;
  return (
    <>
      <Link
        to={inspectHref({ vault, note, line: line_id })}
        className={`${LINK} break-words`}
        {...(words === undefined ? {} : { 'aria-label': `${words}, ${where}` })}
      >
        {words ?? where}
      </Link>
      {words === undefined ? null : <span className="text-fg-muted"> {where}</span>}
      {replaced ? <ReplacedBadge /> : null}
    </>
  );
}

function CitedRecord({
  record,
  wordsOf,
  replaced,
}: {
  record: Cited;
  wordsOf?: WordsOf | undefined;
  replaced?: ReadonlySet<string> | undefined;
}) {
  switch (record.kind) {
    case 'call':
      return (
        <>
          Call {record.seq}: {record.tool} in session <code>{record.session}</code>,{' '}
          <time dateTime={record.t}>{timeText(record.t)}</time>
        </>
      );
    case 'place':
      return (
        <>
          {ROLES[record.role]}:{' '}
          <PlaceLink place={record} wordsOf={wordsOf} replaced={replaced?.has(placeKey(record))} />
          {record.write_id === undefined ? null : (
            <>
              , write <code>{record.write_id}</code>
            </>
          )}
          {record.t === undefined ? null : (
            <>
              , <time dateTime={record.t}>{timeText(record.t)}</time>
            </>
          )}
        </>
      );
    case 'code':
      return (
        <>
          New origin: code {record.repo}
          {record.path === undefined ? '' : `/${record.path}`}
          {record.commit === undefined ? '' : ` at ${record.commit.slice(0, 12)}`}
        </>
      );
    case 'confirmation':
      return (
        <>
          Confirmed by {identityName(record.by)} for session <code>{record.session}</code>,{' '}
          <time dateTime={record.t}>{timeText(record.t)}</time>
        </>
      );
  }
}

/** A list shown in parts. A press of "Show more" moves the focus to what it brought. */
export function Parted<T>({
  items,
  size,
  what,
  className,
  keyOf,
  children,
}: {
  items: readonly T[];
  size: number;
  /** What the list holds, for the control's name. */
  what: string;
  className: string;
  keyOf: (item: T) => string;
  children: (item: T) => React.ReactNode;
}) {
  const [shown, setShown] = useState(size);
  const list = useRef<HTMLUListElement>(null);
  const goTo = useRef<number | null>(null);
  useEffect(() => {
    if (goTo.current === null) return;
    const row = list.current?.children[goTo.current];
    goTo.current = null;
    if (row instanceof HTMLElement) row.focus();
  }, [shown]);
  const rest = items.length - shown;
  return (
    <>
      <ul ref={list} className={className}>
        {items.slice(0, shown).map((item) => (
          <li key={keyOf(item)} tabIndex={-1} className="min-w-0">
            {children(item)}
          </li>
        ))}
      </ul>
      {rest > 0 ? (
        <Button
          variant="ghost"
          className="mt-2"
          aria-label={`Show more of ${what}, ${String(rest)} left`}
          onClick={() => {
            goTo.current = shown;
            setShown(shown + size);
          }}
        >
          Show more ({rest} left)
        </Button>
      ) : null}
    </>
  );
}

function Items({
  title,
  items,
  wordsOf,
  replaced,
}: {
  title: string;
  items: readonly Item[];
  wordsOf?: WordsOf | undefined;
  replaced?: ReadonlySet<string> | undefined;
}) {
  if (items.length === 0) return null;
  return (
    <div className="mt-4">
      <h4 className="text-md font-medium text-fg">
        {title} ({items.length})
      </h4>
      <Parted
        items={items}
        size={LISTED}
        what={title}
        className="mt-2 space-y-3"
        keyOf={(item) => item.key}
      >
        {(item) => (
          <>
            <p className="min-w-0 text-md text-fg">
              <PlaceLink
                place={item.place}
                wordsOf={wordsOf}
                replaced={replaced?.has(placeKey(item.place))}
              />
              {item.other ? (
                <>
                  {' '}
                  and{' '}
                  <PlaceLink
                    place={item.other}
                    wordsOf={wordsOf}
                    replaced={replaced?.has(placeKey(item.other))}
                  />
                </>
              ) : null}
            </p>
            {item.miss ? <p className="text-sm text-fg-muted">{MISSES[item.miss]}</p> : null}
            {item.cited.length > 0 ? (
              <Parted
                items={item.cited}
                size={CITED}
                what={`the records of ${wordsOf?.(item.place) || item.place.note}`}
                className="mt-1 list-disc space-y-1 pl-5 text-sm break-words text-fg-muted"
                keyOf={(record) => JSON.stringify(record)}
              >
                {(record) => <CitedRecord record={record} wordsOf={wordsOf} replaced={replaced} />}
              </Parted>
            ) : null}
          </>
        )}
      </Parted>
    </div>
  );
}

export function ValueRecords({
  value,
  wordsOf,
  replaced,
}: {
  value: Exclude<Value, { state: 'unavailable' }>;
  wordsOf?: WordsOf | undefined;
  replaced?: ReadonlySet<string> | undefined;
}) {
  if (value.state === 'estimate') {
    const { study } = value;
    return (
      <>
        {study?.validated ? (
          <p className="text-sm text-fg-muted">
            Estimated from “{study.name}”, {study.sessions} sessions compared, checked by{' '}
            {identityName(study.validated.by)} on {study.validated.on}: between{' '}
            {Math.round(study.perReuse.low * 100)}% and {Math.round(study.perReuse.high * 100)}% of
            reuses spared an explanation.
          </p>
        ) : null}
        <Items
          title={study ? 'Reuses it is estimated from' : 'Confirmed'}
          items={value.counted}
          wordsOf={wordsOf}
          replaced={replaced}
        />
      </>
    );
  }
  const { counted, missed, undecided } = value;
  if (counted.length + missed.length + undecided.length === 0) {
    return <p className="text-sm text-fg-muted">There is no record to show.</p>;
  }
  return (
    <>
      <Items title="Counted" items={counted} wordsOf={wordsOf} replaced={replaced} />
      <Items title="Not counted" items={missed} wordsOf={wordsOf} replaced={replaced} />
      <Items
        title="Not settled by the records"
        items={undecided}
        wordsOf={wordsOf}
        replaced={replaced}
      />
    </>
  );
}
