// One line of the briefing. Its heading is the line's own words. Under it, in this
// order: why it is here, its two times side by side (when it was written down, when it
// applies), what it replaces or disputes, what it cites, and the ways on: its evidence
// in the Inspector, its place on the Atlas, and the Review queue for what waits there.
// Pin and Mark seen change only what this browser remembers.

import { Link } from 'react-router';

import { Button } from '../components/Button';
import {
  AuthorChip,
  CategoryTag,
  DriftChip,
  LINK,
  LineText,
  ProvenanceChip,
  inspectHref,
} from '../provenance';
import { locatorText } from '../provenance/plain';
import type { Item, Other } from './digest';
import type { Group } from './memory';
import { atlasHref, evidenceHref } from './links';
import { noteName } from './scope';
import { CHANGE_WORDS, appliesText } from './time';

const ACTION =
  'inline-flex min-h-9 items-center rounded-md px-3 py-1 text-md font-medium text-fg-muted hover:bg-surface-2 hover:text-fg';
const PRIMARY =
  'inline-flex min-h-9 items-center rounded-md border border-line-control bg-surface px-3 py-1 text-md font-medium text-fg hover:bg-surface-2';
const BADGE =
  'inline-flex min-h-6 items-center rounded-sm border px-2 text-xs tracking-wide uppercase';

/** The words of each group's badge, for an item that carries no kind of its own. */
const GROUP_WORDS: Record<Group, string> = {
  change: 'Change',
  inference: 'Not reviewed',
  question: 'Open',
  stale: 'Stale evidence',
};

function badgeOf(item: Item, plain: boolean): { words: string; tone: string } {
  if (plain) return { words: 'Pinned', tone: 'border-line bg-surface-2 text-fg' };
  if (item.change) {
    return {
      words: CHANGE_WORDS[item.change.kind],
      tone:
        item.change.kind === 'late'
          ? 'border-warning bg-warning-soft text-fg'
          : 'border-line bg-surface-2 text-fg',
    };
  }
  const words =
    item.group === 'question' && item.category === 'contradiction'
      ? 'Disputed'
      : GROUP_WORDS[item.group];
  return { words, tone: 'border-line bg-surface-2 text-fg' };
}

function OtherLine({ label, vault, other }: { label: string; vault: string; other: Other }) {
  // A line that applies today or will, because its replacement starts later, is not
  // struck out.
  const replaces = label === 'Replaces';
  const replaced = replaces && !other.still;
  return (
    <p className="min-w-0 text-sm text-fg-muted">
      {replaces && other.still ? 'Will replace' : label}{' '}
      <Link to={inspectHref({ vault, note: other.note, line: other.line })} className={LINK}>
        <LineText text={other.words} struck={replaced} />
      </Link>{' '}
      <span className="tabular-nums">
        ({other.still ? 'applies' : 'applied'} {other.applies})
      </span>
    </p>
  );
}

/** The line's two times, never merged: one row for write time, one for validity. */
function Times({ item }: { item: Item }) {
  const { record } = item;
  if (!record) {
    return (
      <p className="text-sm text-fg-muted">
        Its note was not read, so neither its write date nor its effective dates are shown.
      </p>
    );
  }
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm tabular-nums">
      <dt className="text-fg-muted">Written down</dt>
      <dd className="text-fg">{record.written ?? 'not recorded: the line has no stamp'}</dd>
      <dt className="text-fg-muted">Applies</dt>
      <dd className="text-fg">{appliesText(record)}</dd>
      {record.date ? (
        <>
          <dt className="text-fg-muted">Said or observed</dt>
          <dd className="text-fg">{record.date}</dd>
        </>
      ) : null}
    </dl>
  );
}

function Evidence({ item }: { item: Item }) {
  const { record } = item;
  if (!record) return null;
  const parts: string[] = record.sources.map(
    (s) =>
      `${s.target}${s.at ? `, ${locatorText(s.at)}` : ''}${s.resolved ? '' : ' (not available)'}`,
  );
  const anchors = record.anchors.length;
  return (
    <p className="min-w-0 text-sm break-words text-fg-muted">
      {parts.length > 0
        ? `Cites ${parts.join('; ')}.`
        : record.unsourced !== undefined
          ? `Cites no source. It gives instead: ${record.unsourced}.`
          : anchors === 0
            ? 'Cites nothing.'
            : null}
      {anchors > 0 ? ` ${String(anchors)} code ${anchors === 1 ? 'anchor' : 'anchors'}.` : null}
    </p>
  );
}

/** A line's words for a control's name: a link as its title, not as `[[Title#^id]]`. */
function spoken(words: string): string {
  return words.replace(
    /\[\[([^\]|#]*)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]/g,
    (_, title: string, alias: string | undefined) => alias ?? title,
  );
}

export function ItemCard({
  item,
  headingId,
  seen,
  pinned,
  plain = false,
  canSee = true,
  onPin,
  onSeen,
  onOpen,
}: {
  item: Item;
  headingId: string;
  seen: boolean;
  pinned: boolean;
  /** A pinned line that no group lists: it carries no group's badge. */
  plain?: boolean;
  /** False for a pin's card, which has no seen mark. */
  canSee?: boolean;
  onPin: () => void;
  onSeen: () => void;
  /** A way on was taken: the briefing remembers the item, to lead back to it. */
  onOpen: () => void;
}) {
  const badge = badgeOf(item, plain);
  const name = item.title || noteName(item.note);
  const said = spoken(item.words);
  // The queue an item came from; a line that is stale for a missing source came from none.
  const queue =
    plain || item.reason === undefined
      ? null
      : item.group === 'inference'
        ? 'inference'
        : item.group === 'stale'
          ? 'drift'
          : null;
  return (
    <article
      aria-labelledby={headingId}
      data-briefing-item={item.key}
      className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className={`${BADGE} ${badge.tone}`}>{badge.words}</span>
        {item.category ? <CategoryTag category={item.category} /> : null}
        <ProvenanceChip provenance={item.provenance} />
        {item.record ? <AuthorChip author={item.record.author} /> : null}
        {item.drift ? <DriftChip drift={item.drift} /> : null}
        {seen ? <span className="text-sm text-fg-muted">Seen</span> : null}
      </div>
      <h3 id={headingId} className="min-w-0 text-lg text-fg">
        <LineText text={item.words} />
      </h3>
      <p className="min-w-0 truncate text-sm text-fg-muted">
        {name} · {item.vault} · {item.note}
      </p>
      {item.change ? <p className="text-md text-fg">{item.change.text}</p> : null}
      {queue === 'inference' ? (
        <p className="text-md text-fg">In the review queue: {item.reason}.</p>
      ) : null}
      {queue === 'drift' ? (
        <p className="min-w-0 text-md break-words text-fg">
          Code it cites has drifted: {item.reason}.
        </p>
      ) : null}
      {item.missingSources.length > 0 ? (
        <p className="text-md text-fg">
          {item.missingSources.length === 1 ? 'A source it cites is' : 'Sources it cites are'} not
          in a vault you can read: {item.missingSources.join('; ')}.
        </p>
      ) : null}
      <Times item={item} />
      {item.standing ? <p className="text-sm text-fg-muted">{item.standing.text}</p> : null}
      {item.replaces.map((other) => (
        <OtherLine
          key={`${other.note}\n${other.line}`}
          label="Replaces"
          vault={item.vault}
          other={other}
        />
      ))}
      {/* Whatever put the line here: the way to the line that replaces it. */}
      {item.replacedBy.length > 0
        ? item.replacedBy.map((by) => (
            <p
              key={`${by.vault}\n${by.note}\n${by.line}`}
              className="min-w-0 text-sm text-fg-muted"
            >
              <Link
                to={inspectHref({ vault: by.vault, note: by.note, line: by.line })}
                className={LINK}
              >
                A line of {by.note}
                {by.vault === item.vault ? '' : ` in ${by.vault}`}
              </Link>{' '}
              replaces it.
            </p>
          ))
        : null}
      {item.replacesUnread ? (
        <p className="text-sm text-fg-muted">
          {item.replacesUnread === 'gone'
            ? 'It points at a line that is no longer in its note, so what it replaces cannot be shown.'
            : 'The line it replaces is outside what was read, so it is not shown here.'}
        </p>
      ) : null}
      {item.disputes.map((other) => (
        <OtherLine
          key={`${other.note}\n${other.line}`}
          label="Disputes"
          vault={item.vault}
          other={other}
        />
      ))}
      <Evidence item={item} />
      <div className="flex flex-wrap items-center gap-2">
        <Link
          to={evidenceHref(item)}
          data-briefing-open
          className={PRIMARY}
          aria-label={`Open evidence: ${said}`}
          onClick={onOpen}
        >
          Open evidence
        </Link>
        <Link
          to={atlasHref(item)}
          className={ACTION}
          aria-label={`Show on Atlas: ${said}`}
          onClick={onOpen}
        >
          Show on Atlas
        </Link>
        {queue ? (
          <Link
            to={`/review?kind=${queue}`}
            className={ACTION}
            aria-label={`Open in Review: ${said}`}
            onClick={onOpen}
          >
            Open in Review
          </Link>
        ) : null}
        <Button variant="ghost" aria-label={`${pinned ? 'Unpin' : 'Pin'}: ${said}`} onClick={onPin}>
          {pinned ? 'Unpin' : 'Pin'}
        </Button>
        {canSee ? (
          <Button
            variant="ghost"
            aria-label={`${seen ? 'Mark as not seen' : 'Mark seen'}: ${said}`}
            onClick={onSeen}
          >
            {seen ? 'Mark as not seen' : 'Mark seen'}
          </Button>
        ) : null}
      </div>
    </article>
  );
}
