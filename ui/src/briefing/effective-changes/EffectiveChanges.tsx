import { useMemo } from 'react';
import { Link } from 'react-router';

import { LINK, textParts } from '../../provenance';
import type { RecapWindow } from '../../recap/window';
import { evidenceHref } from '../links';
import type { Loaded } from '../load';
import type { LineRef } from '../memory';
import { compare, type Change } from './compare';

interface Props {
  project: Loaded;
  checkpoint: string;
  today: string;
  incomplete: boolean;
  activity: RecapWindow | undefined;
  onOpen: (ref: LineRef) => void;
}

function excerpt(words: string) {
  const plain = textParts(words)
    .map((part) => {
      if (part.kind !== 'link') return part.text;
      const [title = '', alias] = part.target.split('|');
      return alias ?? title.replace(/#\^.*$/, '');
    })
    .join('');
  const chars = Array.from(plain);
  return chars.length > 120 ? chars.slice(0, 120).join('').trimEnd() + '…' : plain;
}

/** A short index into the evidence, ahead of even a long activity recap. */
export function EffectiveChanges({
  project,
  checkpoint,
  today,
  incomplete,
  activity,
  onOpen,
}: Props) {
  const { changes, inRecap, uncertain } = useMemo(
    () => compare(project, checkpoint, today, activity),
    [project, checkpoint, today, activity],
  );
  const citation = (change: Change) => (
    <li key={JSON.stringify([change.note, change.line])} className="mt-1">
      <span className="font-medium tabular-nums">
        {change.active ? 'In effect from' : 'Stopped applying on'} {change.day}
      </span>{' '}
      <Link
        className={LINK}
        to={evidenceHref({ vault: project.scope.vault, note: change.note, line: change.line })}
        onClick={() => {
          onOpen(change);
        }}
      >
        {excerpt(change.words)} · {change.title} #{change.line}
      </Link>
      {change.missingSource ? ' · Cited source unavailable' : null}
    </li>
  );
  return (
    <section
      aria-labelledby="briefing-effective"
      className="mb-4 rounded-lg border border-line bg-surface p-4 text-md text-fg wrap-anywhere"
    >
      <strong id="briefing-effective" className="font-medium">
        Effective changes
      </strong>
      <p className="text-sm text-fg-muted">
        Comparing {checkpoint} with {today} using today’s records. This cannot show what you knew
        then.
      </p>
      {project.listed.length === 0 ? (
        <p>No notes were listed for this project. Check Coverage below.</p>
      ) : incomplete ? (
        <p>Incomplete reading. Check Coverage below for gaps.</p>
      ) : null}
      {uncertain ? <p>Some decisions lack dates or records needed for comparison.</p> : null}
      {changes.length > 0 ? <ul>{changes.slice(0, 3).map(citation)}</ul> : null}
      {changes.length > 3 ? (
        <details>
          <summary className="mt-2 cursor-pointer">
            {String(changes.length - 3)} more effective{' '}
            {changes.length === 4 ? 'change' : 'changes'}
          </summary>
          <ul>{changes.slice(3).map(citation)}</ul>
        </details>
      ) : null}
      {[...inRecap]
        .sort(([a], [b]) => b.localeCompare(a))
        .map(([day, count]) => (
          <p key={day}>
            {String(count)} {count === 1 ? 'decision' : 'decisions'} in effect from {day} in the
            activity recap below.
          </p>
        ))}
      {!changes.length && !inRecap.size && !incomplete && !uncertain ? (
        <p>No change in which stated decisions apply.</p>
      ) : null}
    </section>
  );
}
