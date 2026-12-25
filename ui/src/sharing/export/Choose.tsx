// The private half of an export: what would count, what is left out, and what kind of file
// to make. Nothing on this form reaches a file but the vaults' notes as one of three sizes.

import type { ReactNode } from 'react';

import type { Rules } from '../../briefing/rediscovery/exclusions';
import type { Look } from './file';
import type { Ends } from './read';
import type { VaultRow } from './selection';

/** The period as the recap shows it. */
export interface SharePeriod extends Ends {
  /** Its name for the viewer, such as "2026-03-09 – 2026-03-15". Never in a file. */
  label: string;
}

export function PeriodFacts({ period, look }: { period: SharePeriod; look: Look }) {
  return (
    <p className="tabular-nums">
      <strong>Period</strong> · {period.label}.{' '}
      {look.kind === 'single'
        ? `Counts the notes in effect on ${period.after}.`
        : `Counts the notes in effect on ${period.before}, the day before it, and on ${period.after}.`}{' '}
      The dates stay here.
    </p>
  );
}

/** The transformation in words. README.md of `../privacy` is the rule behind it. */
export function Transformation() {
  return (
    <section aria-label="What becomes public">
      <h3 className="font-semibold">What becomes public</h3>
      <ul className="mt-1 list-disc ps-5">
        <li>
          Only one of three sizes for each end: 10–49, 50–199, or 200 notes and more. It is drawn as
          a closed loop of 6, 8 or 12 made-up dots.
        </li>
        <li>
          No title, text, path, author, source, link, date, exact number or place on the map. The
          dots are not your notes, and the picture’s own count is of dots.
        </li>
        <li>Not the recap: no highlight, milestone or number of it.</li>
      </ul>
    </section>
  );
}

function rulesInWords({ notes, folders, categories, words }: Rules): string {
  const parts = [
    [notes.size, 'note', 'notes'],
    [folders.length, 'folder', 'folders'],
    [categories.size, 'category', 'categories'],
    [words.length, 'word', 'words'],
  ] as const;
  return parts
    .filter(([count]) => count > 0)
    .map(([count, one, many]) => `${count} ${count === 1 ? one : many}`)
    .join(', ');
}

const notesOf = (count: number) => `${count} ${count === 1 ? 'note' : 'notes'}`;

/** What of a vault counts for this kind of file, in words. */
function rowInWords(row: VaultRow, kind: Look['kind']): string {
  const end = (count: number, dropped: boolean) =>
    dropped
      ? `${notesOf(count)}, left out: fewer than ten, or not all could be judged`
      : notesOf(count);
  return kind === 'single'
    ? end(row.after, row.droppedAfter)
    : `before: ${end(row.before, row.droppedBefore)}; after: ${end(row.after, row.droppedAfter)}`;
}

/** The vaults with what counts of each, and everything that is left out. */
export function Selection({
  rows,
  ticked,
  kind,
  rules,
  onTick,
}: {
  rows: readonly VaultRow[];
  ticked: ReadonlySet<string>;
  kind: Look['kind'];
  rules: Rules;
  /** Without it the selection is only shown. */
  onTick?: (vault: string, on: boolean) => void;
}) {
  const sum = (what: 'excluded' | 'unchecked') => rows.reduce((n, row) => n + row[what], 0);
  const unchecked = sum('unchecked');
  const given = rulesInWords(rules);
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="mb-1 font-semibold">Notes that count</legend>
      {rows.length === 0 && <p>No note of this recap’s projects could be listed.</p>}
      {rows.map((row) => (
        <label key={row.vault} className="flex items-baseline gap-2 wrap-anywhere">
          {onTick ? (
            <input
              type="checkbox"
              checked={ticked.has(row.vault)}
              onChange={(event) => {
                onTick(row.vault, event.target.checked);
              }}
            />
          ) : (
            <span aria-hidden="true">{ticked.has(row.vault) ? '✓' : '–'}</span>
          )}
          <span>
            {row.vault} ·{' '}
            <span className="text-fg-muted tabular-nums">
              {!onTick && !ticked.has(row.vault) ? 'not chosen' : rowInWords(row, kind)}
            </span>
          </span>
        </label>
      ))}
      <p className="text-fg-muted">
        <strong className="text-fg">Left out</strong> · Source files, vaults with fewer than ten
        notes, and notes with nothing in effect on the day.{' '}
        {given === ''
          ? 'You have no exclusions here.'
          : `Your exclusions (${given}) leave out ${notesOf(sum('excluded'))}, counting both ends of the period.`}
        {unchecked > 0 &&
          ` ${notesOf(unchecked)} more could not be looked through for them, and do not count.`}
      </p>
    </fieldset>
  );
}

function Radio<T extends string>({
  name,
  legend,
  options,
  value,
  onChange,
}: {
  name: string;
  legend: string;
  options: ReadonlyArray<readonly [T, ReactNode]>;
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <fieldset>
      <legend className="mb-1 font-semibold">{legend}</legend>
      <div className="flex flex-wrap gap-x-5 gap-y-2">
        {options.map(([option, label]) => (
          <label key={option} className="flex items-center gap-2">
            <input
              type="radio"
              name={name}
              value={option}
              checked={value === option}
              onChange={() => {
                onChange(option);
              }}
            />
            {label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function LookForm({
  id,
  look,
  onChange,
}: {
  id: string;
  look: Look;
  onChange: (change: Partial<Look>) => void;
}) {
  return (
    <>
      <Radio
        name={`${id}-kind`}
        legend="What to make"
        value={look.kind}
        onChange={(kind) => {
          onChange({ kind });
        }}
        options={[
          ['single', 'One picture'],
          ['pair', 'Before and after'],
          ['movie', 'Short silent movie'],
        ]}
      />
      {look.kind === 'movie' ? (
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={look.gentle}
            onChange={(event) => {
              onChange({ gentle: event.target.checked });
            }}
          />
          The movie only fades, with nothing moving
        </label>
      ) : (
        <Radio
          name={`${id}-format`}
          legend="File"
          value={look.format}
          onChange={(format) => {
            onChange({ format });
          }}
          options={[
            ['png', 'PNG, for print and messages'],
            ['svg', 'SVG, a drawing of any size'],
          ]}
        />
      )}
      <Radio
        name={`${id}-theme`}
        legend="Paper"
        value={look.theme}
        onChange={(theme) => {
          onChange({ theme });
        }}
        options={[
          ['light', 'Light'],
          ['dark', 'Dark'],
        ]}
      />
    </>
  );
}
