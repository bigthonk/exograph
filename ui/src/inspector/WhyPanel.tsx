// The Why panel of the selected line (design spec 8.3): who wrote it and how it is known,
// in one sentence; the line's exact words; whether it is still current; and what can be
// done about it. Then its lineage, section by section, and last the ids behind it, closed
// until asked for. Everything here is a field of the line's record or an answer of `links`
// and `read`: it gives no reasons, because the record holds none.

import { useEffect, useId, useMemo, useRef, type ReactNode } from 'react';
import { Link as RouterLink } from 'react-router';

import type { NoteLoc, ObsLine } from '../api/generated';
import { LoadingState } from '../components/states';
import {
  AuthorSection,
  CategoryTag,
  CitedBySection,
  EvidenceSection,
  LINK,
  LineText,
  LineagePanel,
  ProvenanceChip,
  ReplacementSection,
  ServedSection,
  Technical,
  TimeSection,
  Fact,
  Facts,
  Mono,
  headline,
  inspectLineHref,
  meaning,
  parseLine,
  standing,
  today,
  usePagedLinks,
  useReadCache,
  type Standing,
} from '../provenance';
import { lineLocKey } from './current-state';
import type { CurrentStateQuery, KnownLineMap } from './useCurrentState';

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

  // While verification is still loading, explicitly distinguish the local note's
  // recorded validity from verified standing so WhyPanel never presents an unverified
  // line as confirmed current.
  if (currentState?.status === 'loading' && state === 'current') {
    return (
      <div
        data-standing="loading"
        className="flex flex-col gap-1 rounded-md border border-line bg-surface-2 px-3 py-2 text-md text-fg-muted"
      >
        <p>Checking incoming updates before confirming current status…</p>
        <p className="text-sm">
          Recorded on this note: {prefix}
          {text}
        </p>
      </div>
    );
  }

  // Once verified, StandingNote reconciles with all five verified states.
  if (currentState?.status === 'ready') {
    const { evaluation } = currentState;
    if (evaluation.state === 'current') {
      const nextReplacement = evaluation.upcoming.find((u) => u.kind === 'replacement');
      if (nextReplacement) {
        return (
          <p
            data-standing="current"
            className="rounded-md border border-line bg-surface-2 px-3 py-2 text-md text-fg"
          >
            {prefix}A newer line replaces it from {nextReplacement.effectiveFrom}.
          </p>
        );
      }
      if (state !== 'current') {
        const since = line.valid?.from ? ` since ${line.valid.from.slice(0, 10)}` : '';
        return (
          <p
            data-standing="current"
            className="rounded-md border border-line bg-surface-2 px-3 py-2 text-md text-fg"
          >
            {prefix}Current{since}.
          </p>
        );
      }
    }
    if (evaluation.state === 'replaced') {
      const by = line.superseded_by ?? [];
      const singleVerifiedClean =
        !evaluation.ambiguous &&
        evaluation.withheldSuccessors === 0 &&
        evaluation.successors.length === 1 &&
        evaluation.successors[0]?.state === 'current'
          ? evaluation.successors[0]
          : undefined;
      // Preserve existing standing() copy when line.superseded_by already holds the single
      // verified current replacement; otherwise render verified replacement status so
      // link-only, branched, or withheld replacements never claim "Current since ...".
      if (!(state === 'replaced' && by.length === 1 && singleVerifiedClean)) {
        const when = evaluation.endedOn ? ` on ${evaluation.endedOn}` : '';
        return (
          <p
            data-standing="replaced"
            className="rounded-md border border-warning bg-warning-soft px-3 py-2 text-md text-fg"
          >
            {prefix}Replaced{when}.
            {evaluation.withheldSuccessors > 0 ? (
              ' A replacement cannot be viewed with your current access.'
            ) : evaluation.ambiguous ? (
              ' Multiple or unverified replacement branches exist.'
            ) : singleVerifiedClean ? (
              <>
                {' '}
                <RouterLink
                  to={inspectLineHref(singleVerifiedClean.loc, asOf)}
                  className={LINK}
                  onClick={(event) => {
                    if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
                      onFollow();
                    }
                  }}
                >
                  Open the line that replaced it
                </RouterLink>
              </>
            ) : null}
          </p>
        );
      }
    }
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
    if (evaluation.state === 'unverifiable' && !evaluation.notYetEffective && state !== 'later') {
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

function FilteredReplacementNote({
  currentState,
  asOf,
  hasRawSupersededBy,
}: {
  currentState: CurrentStateQuery;
  asOf: string | undefined;
  hasRawSupersededBy: boolean;
}) {
  const id = useId();
  const upcomingReplacements =
    currentState.status === 'ready'
      ? currentState.evaluation.upcoming.filter((u) => u.kind === 'replacement')
      : [];
  return (
    <section aria-labelledby={id} className="border-t border-line pt-4">
      <div className="mb-3 flex items-baseline gap-2">
        <h3 id={id} className="text-sm font-medium tracking-wide text-fg-muted uppercase">
          Replacement
        </h3>
      </div>
      {currentState.status === 'loading' ? (
        <LoadingState label="Checking replacements" lines={1} />
      ) : currentState.status === 'ready' ? (
        <div className="flex flex-col gap-2 text-md text-fg-muted">
          {currentState.evaluation.successors.length > 0 ? (
            <>
              <p>
                Replaced
                {currentState.evaluation.endedOn
                  ? ` on ${currentState.evaluation.endedOn}`
                  : ''}{' '}
                via incoming links.
              </p>
              <ul aria-label="Verified replacements" className="flex flex-col gap-2 text-fg">
                {currentState.evaluation.successors.map((successor, index) => (
                  <li
                    key={`${successor.loc.vault}/${successor.loc.note}#${successor.loc.line_id ?? String(index)}`}
                  >
                    <RouterLink to={inspectLineHref(successor.loc, asOf)} className={LINK}>
                      {successor.body || 'Open replacement line'}
                    </RouterLink>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
          {upcomingReplacements.length > 0 ? (
            <ul aria-label="Scheduled replacements" className="flex flex-col gap-1 text-fg">
              {upcomingReplacements.map((item, index) => (
                <li
                  key={`${item.effectiveFrom}-${item.target.loc.line_id ?? String(index)}`}
                  className="flex flex-wrap items-baseline gap-2"
                >
                  <span className="tabular-nums">
                    Scheduled replacement takes effect on {item.effectiveFrom}.
                  </span>
                  <RouterLink
                    to={inspectLineHref(item.target.loc, item.effectiveFrom)}
                    className={LINK}
                  >
                    Preview scheduled replacement
                  </RouterLink>
                </li>
              ))}
            </ul>
          ) : null}
          {currentState.evaluation.withheldSuccessors > 0 ? (
            <p>
              A replacement cannot be viewed with your current access, so its details are withheld.
            </p>
          ) : currentState.evaluation.successors.length === 0 &&
            upcomingReplacements.length === 0 ? (
            <p>
              {hasRawSupersededBy
                ? 'A replacement is recorded, but its details could not be verified.'
                : 'Incoming replacement checks could not be completed, so whether anything replaced this line is unverified.'}
            </p>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

function ScopedReplacementSection({
  line,
  raw,
  asOf,
  startOf,
}: {
  line: ObsLine;
  raw: string | undefined;
  asOf: string | undefined;
  startOf: ((loc: NoteLoc) => string | undefined) | undefined;
}) {
  const cache = useReadCache();
  return <ReplacementSection line={line} raw={raw} asOf={asOf} startOf={startOf} cache={cache} />;
}

/**
 * Renders the six lineage sections with `Cited by`, `Evidence`, and `Served` filtered
 * through caller read vaults + verified-readable allowlists + blocked/denied keys,
 * `Replacement` scoped to verified hops (re-keyed when any local or external verification
 * or denial changes), and all lineage caches reset via parent `key={sessionScopeKey}`
 * when caller or permissions change.
 */
function VerifiedLineage({
  line,
  raw,
  asOf,
  startOf,
  viewer,
  currentState,
  readableVaults,
  knownLines,
  deniedLineKeys,
  blockedKeys,
  hasRawSupersededBy,
}: {
  line: ObsLine;
  raw: string | undefined;
  asOf: string | undefined;
  startOf: ((loc: NoteLoc) => string | undefined) | undefined;
  viewer: string | undefined;
  currentState: CurrentStateQuery;
  readableVaults: readonly string[] | undefined;
  knownLines: KnownLineMap | undefined;
  deniedLineKeys: ReadonlySet<string> | undefined;
  blockedKeys: ReadonlySet<string> | undefined;
  hasRawSupersededBy: boolean;
}) {
  const lineKey = line.loc.line_id ?? `line-${String(line.loc.lines?.[0])}`;
  const subject = line.loc.line_id
    ? { note: line.loc.note, vault: line.loc.vault, line_id: line.loc.line_id }
    : null;
  const evidence = usePagedLinks(
    subject
      ? { ...subject, kind: ['evidence'], direction: 'out', limit: 50, verbosity: 'concise' }
      : null,
  );
  const cited = usePagedLinks(
    subject && line.sources.length > 0
      ? { ...subject, kind: ['relation'], direction: 'out', limit: 50, verbosity: 'concise' }
      : null,
  );
  const citedBy = usePagedLinks(
    subject
      ? { ...subject, kind: ['relation'], direction: 'in', limit: 20, verbosity: 'detailed' }
      : null,
  );

  const safeEvidence = useMemo(() => {
    const readableSet = readableVaults ? new Set(readableVaults) : undefined;
    const denied = currentState.status === 'ready' && currentState.evaluation.accessDenied;
    if (denied) return { ...evidence, edges: [] };
    if (!readableSet && !deniedLineKeys?.size) return evidence;
    const edges = evidence.edges.filter((edge) => {
      if (!('note' in edge.to)) return true;
      if (readableSet && !readableSet.has(edge.to.vault)) return false;
      if (edge.to.line_id && deniedLineKeys?.has(lineLocKey(edge.to))) return false;
      return true;
    });
    return edges.length === evidence.edges.length ? evidence : { ...evidence, edges };
  }, [evidence, currentState, readableVaults, deniedLineKeys]);

  const safeCited = useMemo(() => {
    const readableSet = readableVaults ? new Set(readableVaults) : undefined;
    const denied = currentState.status === 'ready' && currentState.evaluation.accessDenied;
    if (denied) return { ...cited, edges: [] };
    if (!readableSet && !deniedLineKeys?.size) return cited;
    const edges = cited.edges.filter((edge) => {
      if (!('note' in edge.to)) return true;
      if (readableSet && !readableSet.has(edge.to.vault)) return false;
      if (edge.to.line_id && deniedLineKeys?.has(lineLocKey(edge.to))) return false;
      return true;
    });
    return edges.length === cited.edges.length ? cited : { ...cited, edges };
  }, [cited, currentState, readableVaults, deniedLineKeys]);

  const safeCitedBy = useMemo(() => {
    const readableSet = readableVaults ? new Set(readableVaults) : undefined;
    const ready = currentState.status === 'ready' ? currentState.evaluation : undefined;
    if (ready?.accessDenied) {
      return { ...citedBy, edges: [] };
    }
    // Collect any origin keys that have an unverified supersedes/contradicts edge while
    // loading so a second relation (e.g. mentions) from that same withheld origin cannot
    // leak its text or location before verification completes.
    const pendingUnverifiedOrigins = new Set<string>();
    if (!ready) {
      for (const edge of citedBy.edges) {
        if (
          'note' in edge.from &&
          edge.from.line_id &&
          (edge.name === 'supersedes' || edge.name === 'contradicts')
        ) {
          const k = lineLocKey(edge.from);
          if (!knownLines?.has(k)) pendingUnverifiedOrigins.add(k);
        }
      }
    }
    const edges = citedBy.edges.filter((edge) => {
      if (!('note' in edge.from)) return true;
      const from = edge.from;
      if (readableSet && !readableSet.has(from.vault)) return false;
      const key = from.line_id ? lineLocKey(from) : undefined;
      if (key && (blockedKeys?.has(key) || deniedLineKeys?.has(key))) return false;
      if (key && pendingUnverifiedOrigins.has(key)) return false;
      if (edge.name === 'supersedes' || edge.name === 'contradicts') {
        if (!key) return false;
        if (ready) return ready.verifiedReadableKeys.has(key);
        return knownLines?.has(key) ?? false;
      }
      return true;
    });
    return edges.length === citedBy.edges.length ? citedBy : { ...citedBy, edges };
  }, [citedBy, currentState, readableVaults, knownLines, blockedKeys, deniedLineKeys]);

  // Re-key ReplacementSection whenever ANY verified key (local or external) or denial
  // changes so its ReadCache invalidates and never retains a pre-verification chain.
  const replacementCacheKey = useMemo(() => {
    const deniedPart = deniedLineKeys ? [...deniedLineKeys].sort().join('\n') : '';
    if (currentState.status !== 'ready') return `loading|${deniedPart}`;
    const verifiedPart = [...currentState.evaluation.verifiedReadableKeys].sort().join('\n');
    return `ready|${currentState.evaluation.accessDenied ? 'denied' : 'ok'}|${verifiedPart}|${deniedPart}`;
  }, [currentState, deniedLineKeys]);

  const upcomingReplacementsCount =
    currentState.status === 'ready'
      ? currentState.evaluation.upcoming.filter((u) => u.kind === 'replacement').length
      : 0;
  const replaces = line.pointers.some((p) => p.type === 'supersedes');
  const replaced = (line.superseded_by?.length ?? 0) > 0;
  const useFilteredReplacement =
    !replaces &&
    !replaced &&
    ((currentState.status === 'loading' && hasRawSupersededBy) ||
      (currentState.status === 'ready' &&
        (hasRawSupersededBy ||
          currentState.evaluation.state === 'replaced' ||
          currentState.evaluation.withheldSuccessors > 0 ||
          currentState.evaluation.replacementChecksIncomplete ||
          upcomingReplacementsCount > 0)));

  return (
    <div className="flex flex-col gap-6">
      <AuthorSection key={`author-${lineKey}`} author={line.author} viewer={viewer} />
      <EvidenceSection key={`evidence-${lineKey}`} line={line} cited={safeCited} asOf={asOf} />
      <TimeSection line={line} raw={raw} startOf={startOf} />
      {useFilteredReplacement ? (
        <FilteredReplacementNote
          currentState={currentState}
          asOf={asOf}
          hasRawSupersededBy={hasRawSupersededBy}
        />
      ) : (
        <ScopedReplacementSection
          key={`replacement-${lineKey}-${replacementCacheKey}`}
          line={line}
          raw={raw}
          asOf={asOf}
          startOf={startOf}
        />
      )}
      <CitedBySection citedBy={safeCitedBy} asOf={asOf} />
      <ServedSection line={line} evidence={safeEvidence} cited={safeCited} asOf={asOf} />
    </div>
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
  readableVaults,
  knownLines,
  sessionScopeKey,
  deniedLineKeys,
  blockedKeys,
  hasRawSupersededBy = false,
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
  /** Verified current-state query from NoteInspector, keeping StandingNote and lineage aligned. */
  currentState?: CurrentStateQuery | undefined;
  /** Caller-readable vaults for defense-in-depth Cited by / Served filtering. */
  readableVaults?: readonly string[] | undefined;
  /** Already-read lines in the open note, for safe pre-verification Cited by filtering. */
  knownLines?: KnownLineMap | undefined;
  /** Caller + readable-vault revision key so lineage caches reset on permission changes. */
  sessionScopeKey?: string | undefined;
  /** Session-scoped denied line keys for defense-in-depth filtering and cache invalidation. */
  deniedLineKeys?: ReadonlySet<string> | undefined;
  /** Keys hidden or failed during verification, excluded from all Cited by relations. */
  blockedKeys?: ReadonlySet<string> | undefined;
  /** True when the unfiltered line had `superseded_by` entries that are being checked/filtered. */
  hasRawSupersededBy?: boolean | undefined;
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
      {currentState ? (
        <VerifiedLineage
          key={sessionScopeKey ?? 'default'}
          line={line}
          raw={raw}
          asOf={asOf}
          startOf={startOf}
          viewer={viewer}
          currentState={currentState}
          readableVaults={readableVaults}
          knownLines={knownLines}
          deniedLineKeys={deniedLineKeys}
          blockedKeys={blockedKeys}
          hasRawSupersededBy={hasRawSupersededBy}
        />
      ) : (
        <LineagePanel line={line} raw={raw} asOf={asOf} startOf={startOf} viewer={viewer} />
      )}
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
