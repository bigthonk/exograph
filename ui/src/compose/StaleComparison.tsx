// What changed in the note while a person wrote, beside what they wrote (design spec
// 8.4): shown under the error of a stale write, so they compare before saving again.

import { useId } from 'react';

import { LineText, parseLine } from '../provenance';
import { plainText } from './plain';
import { replaces, saysTheSame } from './note-change';
import type { DraftChange } from './useComposer';

/** The most changed lines listed under each heading; the rest unfold. */
const MAX_SHOWN = 20;

function ChangedLine({ raw, plain }: { raw: string; plain: boolean }) {
  const line = parseLine(raw);
  if (line.category === undefined) return <LineText text={raw} />;
  return (
    <>
      <LineText text={plain ? plainText(raw) : line.body} />
      <span className="block text-sm text-fg-muted">
        {line.stamp ? `Written by ${line.stamp.name}, ${line.stamp.date}` : 'No author stamp'}
        {line.provenance ? ` · ${line.provenance}` : ''}
      </span>
    </>
  );
}

function Changes({
  label,
  lines,
  plain,
}: {
  label: string;
  lines: readonly string[];
  plain: boolean;
}) {
  const id = useId();
  if (lines.length === 0) return null;
  const item = (raw: string, i: number) => (
    <li key={i} className="border-s-2 border-line-control ps-2 break-words">
      <ChangedLine raw={raw} plain={plain} />
    </li>
  );
  return (
    <div>
      <h4 id={id} className="text-sm font-medium text-fg-muted">
        {label}
      </h4>
      <ul aria-labelledby={id} className="mt-1 flex flex-col gap-2">
        {lines.slice(0, MAX_SHOWN).map(item)}
      </ul>
      {lines.length > MAX_SHOWN ? (
        <details className="mt-1 text-sm text-fg-muted">
          <summary className="inline-flex min-h-8 cursor-pointer items-center">
            and {lines.length - MAX_SHOWN} more
          </summary>
          <ul className="flex flex-col gap-2 text-md text-fg">
            {lines.slice(MAX_SHOWN).map(item)}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

export function StaleComparison({
  change,
  category,
  text,
  lineId,
  plain = false,
}: {
  change: DraftChange;
  /** The draft: its category, and its text as it would be sent. */
  category: string;
  text: string;
  /** The line the draft replaces, when it replaces one. */
  lineId?: string | undefined;
  /** Without the pointer at a replaced line, for a person who never saw one. */
  plain?: boolean;
}) {
  const id = useId();
  const same = change.said.filter((raw) => saysTheSame(raw, category.trim(), text));
  const rivals = change.said.filter((raw) => lineId !== undefined && replaces(raw, lineId));
  const written = same.length > 0;
  // First what this draft would repeat or compete with; then the rest, in note order.
  const telling = new Set([...same, ...rivals]);
  const known = new Set(change.added);
  const added = [
    ...[...telling].filter((raw) => known.has(raw)),
    ...change.added.filter((raw) => !telling.has(raw)),
  ];
  // Not known to be new, as the earlier text was not read whole: but there it is.
  const there = [...telling].filter((raw) => !known.has(raw));
  const replaced = !written && rivals.length > 0;
  return (
    <section
      aria-labelledby={id}
      className="flex flex-col gap-3 rounded-lg border border-line bg-surface-2 p-3 text-md"
    >
      <h3 id={id} className="font-medium text-fg">
        What changed
      </h3>
      {written ? (
        <p className="text-fg">
          {change.when === 'lost'
            ? 'The note now holds a line with these words, so your earlier try may have gone through. Saving again writes them a second time.'
            : 'The note now holds a line with these words already. Saving again writes them a second time.'}
        </p>
      ) : null}
      {replaced ? (
        <p className="text-fg">
          The line you are replacing was already replaced. Saving{' '}
          {change.when === 'opened' ? '' : 'again '}adds a second replacement.
        </p>
      ) : null}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-3">
          <Changes label="Added to the note" lines={added} plain={plain} />
          <Changes label="In the note now" lines={there} plain={plain} />
          <Changes label="No longer in the note" lines={change.removed} plain={plain} />
          {added.length + there.length + change.removed.length === 0 ? (
            <p className="text-fg-muted">
              {change.complete
                ? 'No line was added or removed: only the order or the spacing changed.'
                : 'The note changed, but part of it could not be read, so not every change is known.'}
            </p>
          ) : change.complete ? null : (
            <p className="text-sm text-fg-muted">
              Part of the note could not be read, so there may be more.
            </p>
          )}
        </div>
        <div className="min-w-0">
          <h4 className="text-sm font-medium text-fg-muted">
            {change.when === 'lost' ? 'Your draft' : 'Your draft, not saved'}
          </h4>
          <p className="mt-1 border-s-2 border-accent ps-2 break-words">
            <LineText text={plain ? plainText(`- [${category}] ${text}`) : text.trim() || '…'} />
          </p>
        </div>
      </div>
    </section>
  );
}
