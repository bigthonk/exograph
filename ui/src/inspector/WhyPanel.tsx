// The Why panel of the selected line (design spec 8.3): who wrote it and how it is known,
// in one sentence; the line's exact words; whether it is still current; and what can be
// done about it. Then its lineage, section by section, and last the ids behind it, closed
// until asked for. Everything here is a field of the line's record or an answer of `links`
// and `read`: it gives no reasons, because the record holds none.

import { Fragment, useEffect, useId, useMemo, useRef, type ReactNode } from 'react';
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
  OriginsView,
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
      const targets = evaluation.conflicts.length === 1 ? 'an active line' : 'active lines';
      const detail =
        evaluation.conflictDirection === 'outgoing'
          ? `this line challenges ${targets}.`
          : evaluation.conflictDirection === 'both'
            ? 'this line challenges another active line and is also challenged by an active contradiction.'
            : 'an active contradiction challenges this line.';
      return (
        <p
          data-standing="disputed"
          className="rounded-md border border-danger bg-danger-soft px-3 py-2 text-md text-fg"
        >
          {prefix}Disputed: {detail}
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
  const verifiedSuccessors =
    currentState.status === 'ready'
      ? currentState.evaluation.successors.filter((s) =>
          currentState.evaluation.verifiedReadableKeys.has(lineLocKey(s.loc)),
        )
      : [];
  const unverifiedSuccessorsCount =
    currentState.status === 'ready'
      ? currentState.evaluation.successors.length - verifiedSuccessors.length
      : 0;
  const hasUnverifiedReplacement =
    currentState.status === 'ready' &&
    (unverifiedSuccessorsCount > 0 || currentState.evaluation.hasUnverifiedReplacement);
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
          {verifiedSuccessors.length > 0 ? (
            <>
              <p>
                Replaced
                {currentState.evaluation.endedOn
                  ? ` on ${currentState.evaluation.endedOn}`
                  : ''}{' '}
                via incoming links.
              </p>
              <ul aria-label="Verified replacements" className="flex flex-col gap-2 text-fg">
                {verifiedSuccessors.map((successor, index) => (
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
          {hasUnverifiedReplacement ? (
            <p>
              {unverifiedSuccessorsCount > 1
                ? 'Some replacements are recorded, but their details could not be verified.'
                : 'A replacement is recorded, but its details could not be verified.'}
            </p>
          ) : null}
          {currentState.evaluation.withheldSuccessors > 0 ? (
            <p>
              A replacement cannot be viewed with your current access, so its details are withheld.
            </p>
          ) : !hasUnverifiedReplacement &&
            verifiedSuccessors.length === 0 &&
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
    const cleared = (key: string) =>
      ready ? ready.verifiedReadableKeys.has(key) : (knownLines?.has(key) ?? false);
    // A line that replaces or contradicts this one is shown only once verified readable.
    // Until then none of its relations is: a mention from the same line would give its
    // text and place away, whichever page of links each edge happened to arrive on.
    const unverifiedOrigins = new Set<string>();
    for (const edge of citedBy.edges) {
      if (
        'note' in edge.from &&
        edge.from.line_id &&
        (edge.name === 'supersedes' || edge.name === 'contradicts')
      ) {
        const k = lineLocKey(edge.from);
        if (!cleared(k)) unverifiedOrigins.add(k);
      }
    }
    const verdict = (edge: (typeof citedBy.edges)[number]): 'show' | 'hold' | 'hide' => {
      if (!('note' in edge.from)) return 'show';
      const from = edge.from;
      if (readableSet && !readableSet.has(from.vault)) return 'hide';
      const key = from.line_id ? lineLocKey(from) : undefined;
      if (key && (blockedKeys?.has(key) || deniedLineKeys?.has(key))) return 'hide';
      if (key && unverifiedOrigins.has(key)) return 'hide';
      if (edge.name === 'supersedes' || edge.name === 'contradicts') {
        return key !== undefined && cleared(key) ? 'show' : 'hide';
      }
      if (ready) return 'show';
      // While the check runs, a later page of links, a failed read (403/404) or the walk's
      // budget may still show the origin to be a replacement that must be withheld. Only
      // lines of the open note, already read, are safe to show; the rest wait for it.
      const sameNote = from.vault === line.loc.vault && from.note === line.loc.note;
      const safe = key ? (knownLines?.has(key) ?? false) : sameNote;
      return safe ? 'show' : 'hold';
    };
    const verdicts = citedBy.edges.map(verdict);
    const edges = citedBy.edges.filter((_edge, i) => verdicts[i] === 'show');
    // Held, not counted out: the section says it is loading, not that nothing points here.
    if (verdicts.includes('hold')) return { ...citedBy, edges, loading: true };
    return edges.length === citedBy.edges.length ? citedBy : { ...citedBy, edges };
  }, [
    citedBy,
    currentState,
    readableVaults,
    knownLines,
    blockedKeys,
    deniedLineKeys,
    line.loc.vault,
    line.loc.note,
  ]);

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
  // The line with every verified replacement on it: those its record names and those
  // only an incoming link names. With the second kind left off, the line's own chain
  // and its dates would say that nothing replaced it ("with no end").
  const ready = currentState.status === 'ready' ? currentState.evaluation : undefined;
  const chainLine = useMemo(() => {
    const seen = new Set((line.superseded_by ?? []).map((loc) => lineLocKey(loc)));
    const verified = ready?.verifiedSuccessors.get(lineLocKey(line.loc)) ?? [];
    const linked = verified.filter((loc) => !seen.has(lineLocKey(loc)));
    return linked.length === 0
      ? line
      : { ...line, superseded_by: [...(line.superseded_by ?? []), ...linked] };
  }, [line, ready]);
  const useFilteredReplacement =
    // Until the incoming links are checked, nothing says whether anything replaced it.
    (currentState.status === 'loading' && !replaces && !replaced) ||
    (!replaces &&
      !replaced &&
      ready !== undefined &&
      (hasRawSupersededBy ||
        ready.state === 'replaced' ||
        ready.withheldSuccessors > 0 ||
        ready.replacementChecksIncomplete ||
        upcomingReplacementsCount > 0));
  // A line with a chain of its own keeps it (what it replaced stays listed), with the
  // linked replacements added to it, and a word on what the chain cannot show.
  const ownChain = replaces || replaced;
  const chainNotes: string[] = [];
  if (ownChain && ready) {
    if (ready.withheldSuccessors > 0) {
      chainNotes.push(
        'A replacement cannot be viewed with your current access, so its details are withheld.',
      );
    }
    if (ready.hasUnverifiedReplacement) {
      chainNotes.push('A replacement is recorded, but its details could not be verified.');
    }
    if (chainNotes.length === 0 && !chainLine.superseded_by?.length) {
      if (hasRawSupersededBy) {
        chainNotes.push('A replacement is recorded, but its details could not be verified.');
      } else if (ready.replacementChecksIncomplete) {
        chainNotes.push(
          'Incoming replacement checks could not be completed, so whether anything replaced this line is unverified.',
        );
      }
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <AuthorSection key={`author-${lineKey}`} author={line.author} viewer={viewer} />
      <EvidenceSection key={`evidence-${lineKey}`} line={line} cited={safeCited} asOf={asOf}>
        {/* As in LineagePanel. It asks through this panel's client, so what it reads is
            held to the same access as the rest of the panel. */}
        <OriginsView
          key={`${line.loc.vault}/${line.loc.note}#${lineKey}`}
          line={line}
          raw={raw}
          asOf={asOf}
        />
      </EvidenceSection>
      <TimeSection line={ownChain ? chainLine : line} raw={raw} startOf={startOf} />
      {useFilteredReplacement ? (
        <FilteredReplacementNote
          currentState={currentState}
          asOf={asOf}
          hasRawSupersededBy={hasRawSupersededBy}
        />
      ) : (
        <div className="flex flex-col gap-2">
          <ScopedReplacementSection
            key={`replacement-${lineKey}-${replacementCacheKey}`}
            line={ownChain ? chainLine : line}
            raw={raw}
            asOf={asOf}
            startOf={startOf}
          />
          {chainNotes.map((note) => (
            <p key={note} data-replacement-note className="text-md text-fg-muted">
              {note}
            </p>
          ))}
        </div>
      )}
      <CitedBySection citedBy={safeCitedBy} asOf={asOf} />
      <ServedSection line={line} evidence={safeEvidence} cited={safeCited} asOf={asOf} />
    </div>
  );
}

export function WhyPanel({
  line,
  raw,
  withheld = false,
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
  /**
   * The note of the line was refused as a whole: nothing read of the line is shown, and
   * nothing is asked about it. `actions` keep their place, so what they hold open (a
   * comparison that says it is unavailable) and the focus in it stay where they are.
   */
  withheld?: boolean | undefined;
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
  if (withheld) {
    // The same header and the same keyed place for `actions` as below, and nothing else.
    return (
      <div className="flex flex-col gap-6">
        <header className="flex flex-col gap-3">
          <p className="text-md text-fg-muted">
            Your current access does not include this note, so the details of this line are
            withheld.
          </p>
          <Fragment key="actions">{actions}</Fragment>
        </header>
      </div>
    );
  }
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
        <Fragment key="actions">{actions}</Fragment>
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
