// The lineage of one observation line (design spec 8.3, wireframe 13.4): Author,
// Evidence, Time, Replacement, Cited by, and what was served to the writer's session.
// Each says its facts in plain words first and keeps ids, versions and trust labels in a
// disclosure. Each section is exported on its own for a view that shows part of it (the
// atlas drawer); `LineagePanel` is all six, loading what it needs.

import { useId, type ReactNode } from 'react';
import { Link as RouterLink } from 'react-router';

import type { ApiError } from '../api/client';
import type {
  Author,
  CodeLoc,
  CommitLoc,
  Link,
  LinkEnd,
  NoteLoc,
  ObsLine,
  SourceRef,
} from '../api/generated';
import { Button } from '../components/Button';
import { ServerError } from '../components/RetryLater';
import { ErrorState, LoadingState } from '../components/states';
import { AuthorChip, DriftChip, ProvenanceChip } from './chips';
import {
  usePagedLinks,
  useReadCache,
  useReplacementChain,
  type ChainStep,
  type PagedLinks,
  type ReadCache,
} from './data';
import { CitationGlyph, CodeGlyph } from './glyphs';
import { LineText } from './LineRow';
import {
  anchorFor,
  authorKindLabel,
  codeReaderHref,
  describeAnchor,
  identityName,
  inspectHref,
  parseLine,
  shortOid,
} from './model';
import {
  currentText,
  driftText,
  handedThrough,
  isNamed,
  locatorText,
  nameOf,
  principalOf,
  rangeText,
  writerKind,
} from './plain';

// ---- frame ----

function Section({
  title,
  count,
  children,
}: {
  title: string;
  /** Shown beside the heading, outside its name (spec 11 names the headings). */
  count?: ReactNode;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="border-t border-line pt-4 first:border-t-0 first:pt-0">
      <div className="mb-3 flex items-baseline gap-2">
        <h3 id={id} className="text-sm font-medium tracking-wide text-fg-muted uppercase">
          {title}
        </h3>
        {count !== undefined ? (
          <span className="text-sm text-fg-muted tabular-nums">{count}</span>
        ) : null}
      </div>
      {children}
    </section>
  );
}

/** Ids, versions and trust labels: closed until asked for, after the facts they back. */
export function Technical({ label, children }: { label: string; children: ReactNode }) {
  return (
    <details className="mt-3 text-md">
      <summary className="w-fit cursor-pointer rounded-sm py-1 text-sm text-fg-muted hover:text-fg">
        {label}
      </summary>
      <div className="mt-2">{children}</div>
    </details>
  );
}

/** A two-column list of facts: term on the left, value on the right. */
export function Facts({ children }: { children: ReactNode }) {
  return (
    <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-2 text-md">
      {children}
    </dl>
  );
}

export function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-fg-muted">{term}</dt>
      <dd className="min-w-0 break-words text-fg">{children}</dd>
    </>
  );
}

export function Mono({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <span className="font-mono text-mono" title={title}>
      {children}
    </span>
  );
}

function Quiet({ children }: { children: ReactNode }) {
  return <p className="text-md text-fg-muted">{children}</p>;
}

export const LINK = 'rounded-sm text-accent underline underline-offset-2 hover:text-accent-hover';

function TrustLabel({ trust }: { trust: string | undefined }) {
  return trust ? (
    <span className="ml-2 rounded-sm bg-surface-2 px-1 text-sm text-fg-muted">{trust}</span>
  ) : null;
}

// ---- 1. Author ----

/**
 * Who wrote the line and whom they acted for, apart from each other, and how far the name
 * can be trusted; then, on demand, the author record: the full chain, each agent's owner,
 * the model and harness with their trust labels, and the ids.
 */
export function AuthorSection({ author, viewer }: { author: Author; viewer?: string | undefined }) {
  const principal = principalOf(author);
  const through = handedThrough(author);
  return (
    <Section title="Author">
      {isNamed(author) ? (
        <div className="mb-3">
          <AuthorChip author={author} />
        </div>
      ) : null}
      <Facts>
        <Fact term="Written by">
          {isNamed(author) ? identityName(author.actor) : 'no one named'}, {writerKind(author)}
        </Fact>
        {principal ? (
          <Fact term="Acting for">
            {nameOf(principal, viewer)}
            {through.length > 0
              ? `, through ${through.map((i) => nameOf(i, viewer)).join(', then ')}`
              : ''}
          </Fact>
        ) : author.kind === 'ai' ? (
          <Fact term="Acting for">no one named on the record</Fact>
        ) : null}
      </Facts>
      <p className="mt-2 text-sm text-fg-muted">
        {author.origin === 'implicit'
          ? isNamed(author)
            ? 'No author record: taken from the stamp or the note.'
            : 'No author record, and neither the line nor its note names a writer.'
          : author.identity_trust === 'local'
            ? 'The server applied this identity; it did not prove it.'
            : 'The writer signed in with a credential.'}
      </p>
      <Technical label="Author record">
        <Facts>
          <Fact term="Chain">
            <ol className="flex flex-col gap-1">
              {author.chain.length === 0 ? (
                <li>
                  <Mono>{author.actor}</Mono>
                </li>
              ) : (
                author.chain.map((identity, i) => (
                  <li
                    key={`${identity}-${String(i)}`}
                    className="flex flex-wrap items-baseline gap-x-2"
                  >
                    <Mono>{identity}</Mono>
                    {author.owners[identity] ? (
                      <span className="text-sm text-fg-muted">
                        owned by {identityName(author.owners[identity])}
                      </span>
                    ) : null}
                    {identity === author.actor ? (
                      <span className="text-sm text-fg-muted">wrote the line</span>
                    ) : null}
                  </li>
                ))
              )}
            </ol>
          </Fact>
          <Fact term="Kind">{authorKindLabel(author.kind)}</Fact>
          {author.model ? (
            <Fact term="Model">
              <Mono>{author.model}</Mono>
              <TrustLabel trust={author.model_trust} />
            </Fact>
          ) : null}
          {author.harness ? (
            <Fact term="Harness">
              <Mono>{author.harness}</Mono>
              <TrustLabel trust={author.harness_trust} />
            </Fact>
          ) : null}
          <Fact term="Identity trust">{author.identity_trust}</Fact>
          <Fact term="Author id">
            <Mono>{author.id}</Mono>
          </Fact>
          <Fact term="Origin">
            {author.origin}
            {author.origin === 'record' ? (
              <span className="block text-sm text-fg-muted">
                An author record names who wrote it.
              </span>
            ) : null}
          </Fact>
        </Facts>
      </Technical>
    </Section>
  );
}

// ---- 2. Evidence ----

function isNoteEnd(end: LinkEnd): end is NoteLoc {
  return 'note' in end;
}
function isCodeEnd(end: LinkEnd): end is CodeLoc {
  return 'path' in end && 'commit' in end;
}
function isCommitEnd(end: LinkEnd): end is CommitLoc {
  return 'commit' in end && !('path' in end);
}

function noteName(loc: { note: string }): string {
  return (loc.note.split('/').pop() ?? loc.note).replace(/\.md$/i, '');
}

/** Always in the page, so the sentence is announced when a cursor expiry restarts the list. */
function Restarted({ links }: { links: PagedLinks }) {
  return (
    <p role="status" className={links.restarted ? 'mt-2 text-sm text-fg-muted' : 'sr-only'}>
      {links.restarted
        ? 'The list changed while it was paged, so it started again from the first page.'
        : ''}
    </p>
  );
}

/**
 * A failed page: alone when nothing is loaded, else beside the loaded list (which stays),
 * where Try again asks for the failed page once more.
 */
function PageError({ links, loaded }: { links: PagedLinks; loaded: boolean }) {
  if (!links.error || !loaded) return null;
  return (
    <div className="mt-2">
      <ServerError error={links.error} onRetry={links.more ? links.loadMore : links.reload} />
    </div>
  );
}

function MoreButton({ links, label }: { links: PagedLinks; label: string }) {
  if (!links.more || links.error) return null;
  return (
    <Button variant="ghost" className="mt-2" onClick={links.loadMore} disabled={links.loading}>
      {links.loading ? 'Loading…' : label}
    </Button>
  );
}

/** A note path or citation target as the server compares them: no `./`, `/` or `.md`. */
function barePath(target: string): string {
  return target
    .trim()
    .replace(/^\.?\//, '')
    .replace(/\.md$/i, '');
}

/**
 * What to open for a cited source: the path the server resolved it to when that is
 * certain (the line's one source, or one cited by its path), else the title as cited,
 * which the inspector looks up, offering the candidates when several notes have it.
 */
function sourceNote(source: SourceRef, line: ObsLine, cited: PagedLinks | undefined): string {
  const paths = citedNotes(cited).map((to) => to.note);
  const byPath = paths.find((path) => barePath(path) === barePath(source.target));
  if (byPath !== undefined) return byPath;
  const targets = new Set(line.sources.filter((s) => s.resolved).map((s) => s.target));
  const only = new Set(paths);
  return targets.size === 1 && only.size === 1 ? (paths[0] ?? source.target) : source.target;
}

/** The notes a line's `src:` citations resolve to, from its outgoing `links`. */
function citedNotes(cited: PagedLinks | undefined): NoteLoc[] {
  return (cited?.edges ?? []).flatMap((e) => (e.name === 'src' && isNoteEnd(e.to) ? [e.to] : []));
}

/**
 * What the line itself cites, and only that: each source, openable or said to be
 * unavailable; the unsourced marker; and each code anchor with how it has drifted. What
 * was merely served to the writer is another section (`ServedSection`).
 */
export function EvidenceSection({
  line,
  cited,
  asOf,
}: {
  line: ObsLine;
  /** `links` relation edges out of the line, which say where its sources are. */
  cited?: PagedLinks | undefined;
  /** The day the view shows, kept on every inspector link. */
  asOf?: string | undefined;
}) {
  const nothing =
    line.sources.length === 0 && line.anchors.length === 0 && line.unsourced === undefined;
  return (
    <Section title="Evidence">
      <div className="flex flex-col gap-4">
        {nothing ? (
          <p className="rounded-md border border-warning bg-warning-soft px-3 py-2 text-md text-warning">
            This line cites no source and no code, so there is nothing here to check it against.
          </p>
        ) : null}
        {line.sources.length > 0 ? (
          <ul className="flex flex-col gap-3" aria-label="Sources">
            {line.sources.map((source, i) => (
              <li key={`${source.target}-${String(i)}`} className="flex flex-col gap-1">
                <span className="flex min-w-0 flex-wrap items-baseline gap-2">
                  <CitationGlyph className="self-center text-edge-citation" />
                  <span className="min-w-0 break-words text-fg">{source.target}</span>
                  {source.at ? (
                    <span className="text-sm text-fg-muted">{locatorText(source.at)}</span>
                  ) : null}
                  {source.resolved ? (
                    <RouterLink
                      to={inspectHref({
                        vault: line.loc.vault,
                        note: sourceNote(source, line, cited),
                        as_of: asOf,
                      })}
                      className={LINK}
                    >
                      Open source <span className="sr-only">{source.target}</span>
                    </RouterLink>
                  ) : (
                    <span className="text-sm font-medium text-warning">Source unavailable</span>
                  )}
                </span>
                {source.resolved ? null : (
                  <span className="pl-5 text-sm text-fg-muted">
                    The line cites it, but {line.loc.vault} holds no note by this name, so the claim
                    cannot be checked against it here.
                  </span>
                )}
              </li>
            ))}
          </ul>
        ) : null}
        {line.unsourced !== undefined ? (
          <p className="text-md text-fg">
            <span className="text-fg-muted">
              {line.sources.length === 0 && line.anchors.length === 0 ? 'No source is cited. ' : ''}
              The line is marked as the owner’s own call:{' '}
            </span>
            {line.unsourced}
          </p>
        ) : null}
        {line.anchors.length > 0 ? (
          <ul className="flex flex-col gap-3" aria-label="Code anchors">
            {line.anchors.map((anchor, i) => {
              const place = describeAnchor(anchor.anchor);
              return (
                <li key={`${anchor.anchor}-${String(i)}`} className="flex flex-col gap-1">
                  <span className="flex min-w-0 items-baseline gap-2">
                    <CodeGlyph className="shrink-0 self-center text-edge-anchor" />
                    <RouterLink
                      to={codeReaderHref(anchor.anchor, asOf)}
                      className={`${LINK} min-w-0 break-all font-mono text-mono`}
                    >
                      {place
                        ? `${place.place}${place.fragment ? `#${place.fragment}` : ''}`
                        : anchor.anchor}
                    </RouterLink>
                  </span>
                  <span className="flex flex-wrap items-center gap-2 pl-5 text-sm text-fg-muted">
                    <DriftChip drift={anchor.drift} />
                    <span>{driftText(anchor.drift)}</span>
                  </span>
                  <div className="pl-5">
                    <Technical label="Versions compared">
                      <span className="flex flex-wrap gap-2 text-sm text-fg-muted">
                        <span>basis {anchor.basis}</span>
                        {place ? (
                          <span>
                            pinned <Mono title={place.commit}>{shortOid(place.commit)}</Mono>
                          </span>
                        ) : null}
                        {anchor.head ? (
                          <span>
                            head <Mono title={anchor.head}>{shortOid(anchor.head)}</Mono>
                          </span>
                        ) : null}
                      </span>
                    </Technical>
                  </div>
                </li>
              );
            })}
          </ul>
        ) : null}
      </div>
    </Section>
  );
}

// ---- 6. Served to the session ----

/** Whether the line anchors this very span of code, or only another part or version of its file. */
function citesCode(line: ObsLine, to: CodeLoc): 'span' | 'file' | undefined {
  const served = describeAnchor(anchorFor(to));
  if (!served) return undefined;
  const same = line.anchors.flatMap((a) => {
    const cited = describeAnchor(a.anchor);
    return cited?.place === served.place ? [cited] : [];
  });
  // An anchor may shorten its commit (contract 4.3).
  // The server may name a symbol and its lines; the line can cite either.
  const byLines = { ...to };
  delete byLines.symbol;
  const fragments = [served.fragment];
  if (to.lines) fragments.push(describeAnchor(anchorFor(byLines))?.fragment);
  const span = same.some(
    (a) => fragments.includes(a.fragment) && served.commit.startsWith(a.commit),
  );
  return span ? 'span' : same.length > 0 ? 'file' : undefined;
}

/**
 * What the server had served to the writer's session before the write (`links` evidence
 * edges), without what the line cites. The record holds deliveries, not reading or use, and
 * covers the whole session, so the section says that and draws nothing from it. Only what
 * the viewer may read is listed; nothing, not even a count, is said about the rest.
 */
export function ServedSection({
  line,
  evidence,
  cited,
  asOf,
}: {
  line: ObsLine;
  /** `links` evidence edges out of the line. */
  evidence: PagedLinks;
  /** `links` relation edges out of the line: what its sources resolve to. */
  cited: PagedLinks;
  asOf?: string | undefined;
}) {
  const citedPaths = new Set(citedNotes(cited).map((to) => `${to.vault}\n${to.note}`));
  const isCited = (to: LinkEnd) =>
    isNoteEnd(to)
      ? citedPaths.has(`${to.vault}\n${to.note}`)
      : isCodeEnd(to) && citesCode(line, to) === 'span';
  const served = evidence.edges.filter((e) => !isCited(e.to));
  const notes = served.filter((e) => isNoteEnd(e.to));
  const code = served.filter((e) => isCodeEnd(e.to));
  const sameFile = code.some((e) => citesCode(line, e.to as CodeLoc) === 'file');
  const commits = served.filter((e) => isCommitEnd(e.to));
  const listed = notes.length + code.length + commits.length;
  // Until the cited notes are known, a cited one could be listed here as merely served.
  const waiting =
    (evidence.loading && evidence.edges.length === 0) ||
    (cited.loading && cited.edges.length === 0);
  const unsorted = cited.error !== undefined || cited.more;
  return (
    <Section
      title="Served to the session"
      count={
        waiting || evidence.error || !line.write_id
          ? undefined
          : `${String(listed)}${evidence.more ? ' so far' : ''}`
      }
    >
      {waiting ? (
        <LoadingState label="Loading what was served to the session" lines={2} />
      ) : evidence.error && evidence.edges.length === 0 ? (
        <ServerError error={evidence.error} onRetry={evidence.reload} />
      ) : listed === 0 ? (
        <Quiet>
          {!line.write_id
            ? 'No write was recorded for this line, so nothing says what was served before it.'
            : evidence.more
              ? 'So far, only what the line cites. There is more to load.'
              : evidence.edges.length > 0
                ? 'Nothing you can read was served to the writer’s session besides what the line cites.'
                : 'Nothing you can read was served to the writer’s session before this line.'}
        </Quiet>
      ) : (
        <>
          <p className="mb-3 text-md text-fg-muted">
            The server sent these to the writer’s session before the line was written.{' '}
            {unsorted
              ? 'Which of them the line also gives as evidence could not be checked.'
              : sameFile
                ? 'The line does not give them as evidence, except the files marked as cited.'
                : 'The line does not give them as evidence.'}{' '}
            Nothing records whether they were read or used.
          </p>
          <ul className="flex flex-col gap-1" aria-label="Served to the session">
            {notes.map((edge, i) => {
              const to = edge.to as NoteLoc;
              return (
                <li key={`n-${String(i)}`} className="flex min-w-0 items-baseline gap-2">
                  <RouterLink
                    to={inspectHref({
                      vault: to.vault,
                      note: to.note,
                      line: to.line_id,
                      as_of: asOf,
                    })}
                    className={`${LINK} min-w-0 truncate`}
                  >
                    {noteName(to)}
                  </RouterLink>
                  <span className="truncate text-sm text-fg-muted">{to.vault}</span>
                </li>
              );
            })}
            {code.map((edge, i) => {
              const to = edge.to as CodeLoc;
              return (
                <li key={`c-${String(i)}`} className="flex min-w-0 items-baseline gap-2">
                  <CodeGlyph className="shrink-0 self-center text-edge-anchor" />
                  <RouterLink
                    to={codeReaderHref(anchorFor(to), asOf)}
                    className={`${LINK} min-w-0 break-all font-mono text-mono`}
                  >
                    {to.path}
                    {to.symbol ? `#${to.symbol}` : ''}
                  </RouterLink>
                  <span className="truncate text-sm text-fg-muted">{to.repo}</span>
                  {citesCode(line, to) === 'file' ? (
                    <span className="shrink-0 text-sm text-fg-muted">
                      the line cites this file, at another part or version
                    </span>
                  ) : null}
                </li>
              );
            })}
            {commits.map((edge, i) => {
              const to = edge.to as CommitLoc;
              return (
                <li key={`m-${String(i)}`} className="flex min-w-0 items-baseline gap-2 text-md">
                  <span className="text-fg-muted">commit</span>
                  <Mono title={to.commit}>{shortOid(to.commit)}</Mono>
                  <span className="truncate text-sm text-fg-muted">{to.repo}</span>
                </li>
              );
            })}
          </ul>
        </>
      )}
      <PageError links={evidence} loaded={evidence.edges.length > 0} />
      <PageError links={cited} loaded={evidence.edges.length > 0} />
      <Restarted links={evidence} />
      <MoreButton links={evidence} label="Show more of what was served" />
      <MoreButton links={cited} label="Check more of what the line cites" />
    </Section>
  );
}

// ---- 3. Time ----

type StartOf = (loc: NoteLoc) => string | undefined;

/** The observation date, the `@effective` range, and when the line is current (`valid`). */
export function TimeSection({
  line,
  raw,
  startOf,
}: {
  line: ObsLine;
  raw: string | undefined;
  /** When a line of this note starts to hold, where the caller knows it. */
  startOf?: StartOf | undefined;
}) {
  const effective = raw === undefined ? undefined : parseLine(raw).effective;
  return (
    <Section title="Time">
      <Facts>
        <Fact term="Said or true on">
          <span className="tabular-nums">{line.date ?? 'no date on the line'}</span>
        </Fact>
        <Fact term="Written on">
          <span className="tabular-nums">{line.written ?? 'no date on the line'}</span>
        </Fact>
        {effective ? (
          <Fact term="Takes effect">
            <span className="tabular-nums">{rangeText(effective)}</span>
          </Fact>
        ) : null}
        <Fact term="Current">
          <span className="tabular-nums">{currentText(line, { raw, startOf })}</span>
        </Fact>
      </Facts>
    </Section>
  );
}

// ---- 4. Replacement ----

/** A failed step: the spec 9 error, or for a title more than one note has, the server's candidates. */
function StepFailure({
  error,
  asOf,
  onRetry,
}: {
  error: ApiError;
  asOf: string | undefined;
  onRetry: () => void;
}) {
  if (error.code !== 'ambiguous') return <ServerError error={error} onRetry={onRetry} />;
  const candidates = (error.body?.error.candidates ?? []).filter((c): c is NoteLoc => 'note' in c);
  return (
    <div className="flex flex-col gap-2">
      <ErrorState error={error} />
      {candidates.length > 0 ? (
        <ul aria-label="Notes with this title" className="flex flex-col gap-1">
          {candidates.map((c) => (
            <li key={`${c.vault}/${c.note}`} className="flex min-w-0 items-baseline gap-2">
              <RouterLink
                to={inspectHref({ vault: c.vault, note: c.note, as_of: asOf })}
                className={`${LINK} min-w-0 break-all font-mono text-mono`}
              >
                {c.note}
              </RouterLink>
              <span className="truncate text-sm text-fg-muted">{c.vault}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function StepRow({
  step,
  asOf,
  startOf,
  onRetry,
}: {
  step: ChainStep;
  asOf: string | undefined;
  startOf: StartOf | undefined;
  onRetry: () => void;
}) {
  const body = step.raw === undefined ? undefined : parseLine(step.raw).body;
  const label = step.current ? (
    <span className="text-sm font-medium text-accent">this line</span>
  ) : step.unresolved ? (
    <span className="text-sm text-warning">not found here</span>
  ) : step.failed ? (
    <span className="text-sm text-danger">
      {step.failed.code === 'ambiguous' ? 'names more than one note' : 'could not be read'}
    </span>
  ) : null;
  return (
    <li className="relative flex flex-col gap-1 pl-5">
      <span
        aria-hidden="true"
        className={`absolute top-2 left-1 size-2 rounded-full border ${step.current ? 'border-accent bg-accent' : 'border-edge-supersedes bg-surface'}`}
      />
      <span className="flex flex-wrap items-center gap-2">
        {label}
        {step.line ? <ProvenanceChip provenance={step.line.provenance} /> : null}
        {step.line ? <AuthorChip author={step.line.author} /> : null}
      </span>
      {step.current || !step.line ? (
        body ? (
          <LineText text={body} />
        ) : null
      ) : (
        <RouterLink
          to={inspectHref({
            vault: step.vault,
            note: step.note,
            line: step.line_id,
            as_of: asOf,
          })}
          className={LINK}
        >
          {body ? <LineText text={body} /> : `Open the line in ${noteName(step)}`}
        </RouterLink>
      )}
      {step.line?.valid ? (
        <span className="text-sm text-fg-muted tabular-nums">
          {`Current ${currentText(step.line, { raw: step.raw, startOf })}`.replace(
            /^Current never/,
            'Never current',
          )}
        </span>
      ) : null}
      <span className="text-sm text-fg-muted">
        {step.line ? '' : 'A line of '}
        {noteName(step)}
        {step.vault ? ` · ${step.vault}` : ''}
      </span>
      {step.unresolved || step.failed ? (
        <Technical label="The line it names">
          <Mono>{step.line_id}</Mono>
        </Technical>
      ) : null}
      {step.failed ? <StepFailure error={step.failed} asOf={asOf} onRetry={onRetry} /> : null}
    </li>
  );
}

/**
 * The `[supersedes]` / `superseded_by` chain, oldest first, each step a link to its
 * line; at most 20 steps until "Load more". Pointers that do not resolve say so.
 */
export function ReplacementSection({
  line,
  raw,
  asOf,
  startOf,
  cache,
}: {
  line: ObsLine;
  raw: string | undefined;
  asOf: string | undefined;
  /** When a line of this note starts to hold, where the caller knows it. */
  startOf?: StartOf | undefined;
  cache: ReadCache;
}) {
  const chain = useReplacementChain(line, raw, cache);
  const replaces = line.pointers.some((p) => p.type === 'supersedes');
  const replaced = (line.superseded_by?.length ?? 0) > 0;
  return (
    <Section title="Replacement">
      {!replaces && !replaced ? (
        <Quiet>Nothing replaced this line, and it replaces nothing.</Quiet>
      ) : chain.loading && chain.steps.length === 0 ? (
        <LoadingState label="Loading the replacement chain" lines={2} />
      ) : (
        <>
          <ol
            aria-label="Replacement chain, oldest first"
            className="relative flex flex-col gap-3 before:absolute before:top-2 before:bottom-2 before:left-2 before:w-px before:bg-line"
          >
            {chain.steps.map((step) => (
              <StepRow
                key={`${step.vault ?? ''}/${step.note}#${step.line_id}`}
                step={step}
                asOf={asOf}
                startOf={startOf}
                onRetry={chain.retry}
              />
            ))}
          </ol>
          {chain.more ? (
            <Button
              variant="ghost"
              className="mt-2"
              onClick={chain.loadMore}
              disabled={chain.loading}
            >
              {chain.loading ? 'Loading…' : 'Load more of the chain'}
            </Button>
          ) : null}
        </>
      )}
    </Section>
  );
}

// ---- 5. Cited by ----

const RELATION_WORD: Record<string, string> = {
  endorses: 'endorses',
  supersedes: 'supersedes',
  contradicts: 'contradicts',
  src: 'cites',
  mentions: 'mentions',
};

/** Lines that point at this one: endorsements, contradictions, replacements, mentions. */
export function CitedBySection({
  citedBy,
  asOf,
}: {
  citedBy: PagedLinks;
  asOf: string | undefined;
}) {
  const edges = citedBy.edges.filter((e) => isNoteEnd(e.from));
  return (
    <Section
      title="Cited by"
      count={citedBy.loading && edges.length === 0 ? undefined : edges.length}
    >
      {citedBy.error && citedBy.edges.length === 0 ? (
        <ServerError error={citedBy.error} onRetry={citedBy.reload} />
      ) : citedBy.loading && edges.length === 0 ? (
        <LoadingState label="Loading the lines that cite this one" lines={2} />
      ) : edges.length === 0 ? (
        <Quiet>No line you can read points at this one.</Quiet>
      ) : (
        <ul className="flex flex-col gap-3">
          {edges.map((edge: Link, i) => {
            const from = edge.from as NoteLoc;
            const body = edge.text === undefined ? undefined : parseLine(edge.text).body;
            return (
              <li
                key={`${from.vault}/${from.note}#${from.line_id ?? String(i)}`}
                className="flex flex-col gap-1"
              >
                <span className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-fg-muted">
                    {RELATION_WORD[edge.name ?? ''] ?? edge.name ?? 'points at'}
                  </span>
                  <RouterLink
                    to={inspectHref({
                      vault: from.vault,
                      note: from.note,
                      line: from.line_id,
                      as_of: asOf,
                    })}
                    className={`${LINK} min-w-0 truncate`}
                  >
                    {noteName(from)}
                  </RouterLink>
                  <span className="text-sm text-fg-muted">{from.vault}</span>
                  {edge.by ? <AuthorChip author={edge.by} /> : null}
                </span>
                {body ? (
                  <span className="line-clamp-2">
                    <LineText text={body} />
                  </span>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
      <PageError links={citedBy} loaded={citedBy.edges.length > 0} />
      <Restarted links={citedBy} />
      <MoreButton links={citedBy} label="Show more citing lines" />
    </Section>
  );
}

// ---- all six ----

/**
 * The lineage of `line`: author, evidence, time, replacement, cited by, and what was
 * served to the writer's session. It loads the served, cited and citing edges with
 * `links` and the replacement chain with `read`, as the signed-in caller, so only what
 * the caller may read is listed.
 */
export function LineagePanel({
  line,
  raw,
  asOf,
  startOf,
  viewer,
}: {
  line: ObsLine;
  /** The line as the file holds it, for its `@effective` range. */
  raw: string | undefined;
  asOf?: string | undefined;
  /** When a line of this note starts to hold, where the caller knows it. */
  startOf?: StartOf | undefined;
  /** The signed-in identity, called "you". */
  viewer?: string | undefined;
}) {
  const cache = useReadCache();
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
  return (
    <div className="flex flex-col gap-6">
      {/* Keyed by line, so a disclosure opened on one line is closed on the next. */}
      <AuthorSection key={`author-${lineKey}`} author={line.author} viewer={viewer} />
      <EvidenceSection key={`evidence-${lineKey}`} line={line} cited={cited} asOf={asOf} />
      <TimeSection line={line} raw={raw} startOf={startOf} />
      <ReplacementSection
        key={`replacement-${lineKey}`}
        line={line}
        raw={raw}
        asOf={asOf}
        startOf={startOf}
        cache={cache}
      />
      <CitedBySection citedBy={citedBy} asOf={asOf} />
      <ServedSection line={line} evidence={evidence} cited={cited} asOf={asOf} />
    </div>
  );
}
