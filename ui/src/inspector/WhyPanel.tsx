// The Why panel of the selected line (design spec 8.3): who wrote it and how it is known,
// in one sentence; the line's exact words; whether it is still current; and what can be
// done about it. Then its lineage, section by section, and last the ids behind it, closed
// until asked for. Everything here is a field of the line's record or an answer of `links`
// and `read`: it gives no reasons, because the record holds none.

import { useEffect, useRef, type ReactNode } from 'react';
import { Link as RouterLink } from 'react-router';

import type { NoteLoc, ObsLine } from '../api/generated';
import {
  CategoryTag,
  LINK,
  LineText,
  LineagePanel,
  ProvenanceChip,
  Technical,
  Fact,
  Facts,
  Mono,
  headline,
  inspectLineHref,
  meaning,
  parseLine,
  standing,
  today,
  type Standing,
} from '../provenance';
import type { CurrentStateQuery } from './useCurrentState';

const STANDING_STYLE: Record<Standing['state'], string> = {
  current: 'border-line bg-surface-2',
  undated: 'border-line bg-surface-2',
  later: 'border-line bg-surface-2',
  replaced: 'border-warning bg-warning-soft',
  ended: 'border-warning bg-warning-soft',
};

/** Whether the line is current on the day shown, with the way to what replaced it. */
function StandingNote({
  line,
  raw,
  asOf,
  now,
  startOf,
  currentState,
  onFollow,
}: {
  line: ObsLine;
  raw: string | undefined;
  asOf: string | undefined;
  now: string;
  startOf: ((loc: NoteLoc) => string | undefined) | undefined;
  currentState: CurrentStateQuery | undefined;
  /** The link was followed here, not in a new tab. */
  onFollow: () => void;
}) {
  const { state, text } = standing(line, asOf?.slice(0, 10) ?? now, { raw, startOf });
  const prefix = asOf ? `On ${asOf.slice(0, 10)}: ` : '';

  if (currentState?.status === 'ready') {
    const { evaluation } = currentState;
    if (evaluation.state === 'disputed') {
      return (
        <p
          data-standing="disputed"
          className="rounded-md border border-danger bg-danger-soft px-3 py-2 text-md text-fg"
        >
          {prefix}Disputed: an active contradiction challenges this line.
        </p>
      );
    }
    if (evaluation.state === 'withdrawn') {
      const when = evaluation.endedOn ? ` on ${evaluation.endedOn}` : '';
      return (
        <p
          data-standing="ended"
          className="rounded-md border border-danger bg-danger-soft px-3 py-2 text-md text-fg"
        >
          {prefix}Withdrawn{when}.
        </p>
      );
    }
    if (evaluation.state === 'unverifiable' && state === 'current') {
      return (
        <p
          data-standing="unverifiable"
          className="rounded-md border border-warning bg-warning-soft px-3 py-2 text-md text-fg"
        >
          {prefix}Current status could not be verified.
        </p>
      );
    }
  }

  // One verified readable replacement has one place to go; withheld or ambiguous
  // replacements never get a direct link here. (During initial loading, `NoteInspector`
  // already filters `line.superseded_by` to same-note readable lines only.)
  const by = line.superseded_by ?? [];
  const allowDirectLink =
    state === 'replaced' &&
    by.length === 1 &&
    (currentState === undefined ||
      currentState.status !== 'ready' ||
      (currentState.evaluation.withheldSuccessors === 0 && !currentState.evaluation.ambiguous));
  const replacement = allowDirectLink ? by[0] : undefined;
  return (
    <p
      data-standing={state}
      className={`rounded-md border px-3 py-2 text-md text-fg ${STANDING_STYLE[state]}`}
    >
      {prefix}
      {text}
      {replacement ? (
        <>
          {' '}
          <RouterLink
            to={inspectLineHref(replacement, asOf)}
            className={LINK}
            onClick={(event) => {
              if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) onFollow();
            }}
          >
            {text.startsWith('Replaced on')
              ? 'Open the line that replaced it'
              : 'Open the newer line'}
          </RouterLink>
        </>
      ) : null}
    </p>
  );
}

export function WhyPanel({
  line,
  raw,
  asOf,
  now = today(),
  startOf,
  viewer,
  currentState,
  actions,
}: {
  line: ObsLine;
  /** The line as the file holds it. */
  raw: string | undefined;
  /** The day the view shows, when not now. */
  asOf?: string | undefined;
  /** The day it is now, where the caller knows better than the reader's clock (`currentDay`). */
  now?: string | undefined;
  /** When a replacing line starts to hold, where the caller knows it (`replacedCount`). */
  startOf?: ((loc: NoteLoc) => string | undefined) | undefined;
  /** The signed-in identity, called "you". */
  viewer?: string | undefined;
  /** Verified current-state query from NoteInspector, keeping StandingNote aligned. */
  currentState?: CurrentStateQuery | undefined;
  /** What can be done about the line: Correct or Supersede, and Endorse. */
  actions?: ReactNode;
}) {
  // Following the link to a line of the same note removes the link: once the panel shows
  // that line, its heading takes the focus, so the new sentence is the one read out.
  const heading = useRef<HTMLHeadingElement>(null);
  const followed = useRef(false);
  const lineId = line.loc.line_id;
  useEffect(() => {
    if (followed.current) heading.current?.focus();
    followed.current = false;
  }, [lineId]);
  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-3">
        <h2 ref={heading} tabIndex={-1} className="text-lg break-words text-fg">
          {headline(line, viewer)}
        </h2>
        <blockquote className="border-l-2 border-line-control pl-3">
          {raw === undefined ? (
            <p className="text-md text-fg-muted italic">The text of this line was not read.</p>
          ) : (
            <p>
              <LineText text={parseLine(raw).body} />
            </p>
          )}
        </blockquote>
        <div className="flex flex-wrap items-center gap-2">
          <CategoryTag category={line.category} />
          <ProvenanceChip provenance={line.provenance} />
        </div>
        <p className="text-md text-fg-muted">{meaning(line, viewer)}</p>
        <StandingNote
          line={line}
          raw={raw}
          asOf={asOf}
          now={now}
          startOf={startOf}
          currentState={currentState}
          onFollow={() => {
            followed.current = true;
          }}
        />
        {actions}
      </header>
      <LineagePanel line={line} raw={raw} asOf={asOf} startOf={startOf} viewer={viewer} />
      <div className="border-t border-line pt-1">
        <Technical
          key={line.loc.line_id ?? `line-${String(line.loc.lines?.[0])}`}
          label="Technical details"
        >
          <Facts>
            <Fact term="Line id">
              <Mono>{line.loc.line_id ?? 'none'}</Mono>
            </Fact>
            <Fact term="Note">
              <span className="font-mono text-mono break-all">{line.loc.note}</span>
              {line.loc.lines ? `, line ${String(line.loc.lines[0])}` : ''}
            </Fact>
            <Fact term="Checksum">
              <span className="font-mono text-mono break-all">{line.loc.checksum}</span>
            </Fact>
            <Fact term="Write id">
              <Mono>{line.write_id ?? 'none'}</Mono>
            </Fact>
            {raw === undefined ? null : (
              <Fact term="As written">
                <span className="font-mono text-mono break-words">{raw}</span>
              </Fact>
            )}
          </Facts>
        </Technical>
      </div>
    </div>
  );
}
