// The lineage of one observation line (design spec 8.3, wireframe 13.4): Author,
// Evidence, Time, Replacement and Cited by. Each section is exported on its own for a
// view that shows part of it (the atlas drawer); `LineagePanel` is all five, loading
// what it needs.

import { useId, type ReactNode } from 'react';
import { Link as RouterLink } from 'react-router';

import type { ApiError } from '../api/client';
import type { Author, CodeLoc, CommitLoc, Link, LinkEnd, NoteLoc, ObsLine } from '../api/generated';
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

/** A two-column list of facts: term on the left, value on the right. */
function Facts({ children }: { children: ReactNode }) {
  return (
    <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-2 text-md">
      {children}
    </dl>
  );
}

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-fg-muted">{term}</dt>
      <dd className="min-w-0 break-words text-fg">{children}</dd>
    </>
  );
}

function Mono({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <span className="font-mono text-mono" title={title}>
      {children}
    </span>
  );
}

function Quiet({ children }: { children: ReactNode }) {
  return <p className="text-md text-fg-muted">{children}</p>;
}

const LINK = 'rounded-sm text-accent underline underline-offset-2 hover:text-accent-hover';

function TrustLabel({ trust }: { trust: string | undefined }) {
  return trust ? (
    <span className="ml-2 rounded-sm bg-surface-2 px-1 text-sm text-fg-muted">{trust}</span>
  ) : null;
}

// ---- 1. Author ----

/** The author's full chain, each agent's owner, model and harness with trust, and the record. */
export function AuthorSection({ author }: { author: Author }) {
  return (
    <Section title="Author">
      <div className="mb-3">
        <AuthorChip author={author} />
      </div>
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
        <Fact term="Identity trust">
          {author.identity_trust}
          {author.identity_trust === 'local' ? (
            <span className="block text-sm text-fg-muted">
              The server applied this identity; it did not prove it.
            </span>
          ) : null}
        </Fact>
        <Fact term="Author id">
          <Mono>{author.id}</Mono>
        </Fact>
        <Fact term="Origin">
          {author.origin}
          <span className="block text-sm text-fg-muted">
            {author.origin === 'record'
              ? 'An author record names who wrote it.'
              : 'No author record: taken from the stamp or the note.'}
          </span>
        </Fact>
      </Facts>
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

/**
 * Each source and whether it resolves, the unsourced marker, each code anchor with its
 * drift, basis and head commit, and what the writer had read before writing ("Had read",
 * from `links` evidence edges). Only what the viewer may read is listed; nothing, not
 * even a count, is said about the rest.
 */
export function EvidenceSection({
  line,
  evidence,
  asOf,
}: {
  line: ObsLine;
  /** The day the view shows, kept on every inspector link. */
  asOf?: string | undefined;
  /** `links` evidence edges out of the line. */
  evidence: PagedLinks;
}) {
  const notes = evidence.edges.filter((e) => isNoteEnd(e.to));
  const code = evidence.edges.filter((e) => isCodeEnd(e.to));
  const commits = evidence.edges.filter((e) => isCommitEnd(e.to));
  const nothing =
    line.sources.length === 0 && line.anchors.length === 0 && line.unsourced === undefined;
  return (
    <Section title="Evidence">
      <div className="flex flex-col gap-4">
        {nothing ? (
          <p className="rounded-md border border-warning bg-warning-soft px-3 py-2 text-md text-warning">
            This line cites no source, anchors no code and carries no unsourced marker.
          </p>
        ) : null}
        {line.sources.length > 0 ? (
          <ul className="flex flex-col gap-2" aria-label="Sources">
            {line.sources.map((source, i) => (
              <li
                key={`${source.target}-${String(i)}`}
                className="flex flex-wrap items-baseline gap-2"
              >
                <CitationGlyph className="self-center text-edge-citation" />
                <span className="text-sm text-fg-muted">src</span>
                <span className="text-fg">{source.target}</span>
                {source.at ? (
                  <Mono>{source.at.startsWith('p.') ? source.at : `@${source.at}`}</Mono>
                ) : null}
                {source.resolved ? null : (
                  <span className="text-sm text-warning">does not resolve</span>
                )}
              </li>
            ))}
          </ul>
        ) : null}
        {line.unsourced !== undefined ? (
          <p className="text-md text-fg">
            <span className="text-fg-muted">Unsourced, owner fiat: </span>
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
                </li>
              );
            })}
          </ul>
        ) : null}
        <div>
          <h4 className="mb-2 text-md font-medium text-fg">
            Had read{' '}
            {evidence.loading && evidence.edges.length === 0 ? null : (
              <span className="font-normal text-fg-muted tabular-nums">
                {notes.length === 1 ? '1 note' : `${String(notes.length)} notes`}
                {evidence.more ? ' so far' : ''}
              </span>
            )}
          </h4>
          {evidence.error && evidence.edges.length === 0 ? (
            <ServerError error={evidence.error} onRetry={evidence.reload} />
          ) : evidence.loading && evidence.edges.length === 0 ? (
            <LoadingState label="Loading what the writer had read" lines={2} />
          ) : evidence.edges.length === 0 ? (
            <Quiet>
              {line.write_id
                ? 'Nothing you can read was served to the writer before this line.'
                : 'This line was not written through note_append, so no read-set was recorded.'}
            </Quiet>
          ) : (
            <ul className="flex flex-col gap-1" aria-label="Had read">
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
          )}
          <PageError links={evidence} loaded={evidence.edges.length > 0} />
          <Restarted links={evidence} />
          <MoreButton links={evidence} label="Show more of what it had read" />
        </div>
      </div>
    </Section>
  );
}

// ---- 3. Time ----

/** The observation date, the `@effective` range, and when the line holds (`valid`). */
export function TimeSection({ line, raw }: { line: ObsLine; raw: string | undefined }) {
  const effective = raw === undefined ? undefined : parseLine(raw).effective;
  return (
    <Section title="Time">
      <Facts>
        <Fact term="Observed">
          <span className="tabular-nums">{line.date ?? 'no date on the line'}</span>
        </Fact>
        <Fact term="Written">
          <span className="tabular-nums">{line.written ?? 'no stamp'}</span>
        </Fact>
        <Fact term="Effective">
          <span className="tabular-nums">
            {effective
              ? effective.to
                ? `${effective.from} to ${effective.to} (exclusive)`
                : `from ${effective.from}, open`
              : 'not set'}
          </span>
        </Fact>
        <Fact term="Valid">
          <span className="tabular-nums">
            {line.valid
              ? line.valid.to
                ? `${line.valid.from} to ${line.valid.to} (exclusive)`
                : `from ${line.valid.from}, still holds`
              : 'unknown'}
          </span>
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
  onRetry,
}: {
  step: ChainStep;
  asOf: string | undefined;
  onRetry: () => void;
}) {
  const body = step.raw === undefined ? undefined : parseLine(step.raw).body;
  const label = step.current ? (
    <span className="text-sm font-medium text-accent">this line</span>
  ) : step.unresolved ? (
    <span className="text-sm text-warning">does not resolve</span>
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
        {step.current || step.unresolved || step.failed ? (
          <Mono>#{step.line_id}</Mono>
        ) : (
          <RouterLink
            to={inspectHref({
              vault: step.vault,
              note: step.note,
              line: step.line_id,
              as_of: asOf,
            })}
            className={`${LINK} font-mono text-mono`}
          >
            #{step.line_id}
          </RouterLink>
        )}
        {label}
        {step.line ? <ProvenanceChip provenance={step.line.provenance} /> : null}
        {step.line?.valid ? (
          <span className="text-sm text-fg-muted tabular-nums">
            valid {step.line.valid.from}
            {step.line.valid.to ? ` to ${step.line.valid.to}` : ', open'}
          </span>
        ) : null}
      </span>
      <span className="text-sm text-fg-muted">
        {noteName(step)}
        {step.vault ? ` · ${step.vault}` : ''}
      </span>
      {body ? (
        <span className="line-clamp-2">
          <LineText text={body} />
        </span>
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
  cache,
}: {
  line: ObsLine;
  raw: string | undefined;
  asOf: string | undefined;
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
                    {from.line_id ? <Mono> #{from.line_id}</Mono> : null}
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

// ---- all five ----

/**
 * The lineage of `line`: author, evidence, time, replacement, cited by. It loads the
 * evidence and citing edges with `links` and the replacement chain with `read`, as the
 * signed-in caller, so only what the caller may read is listed.
 */
export function LineagePanel({
  line,
  raw,
  asOf,
}: {
  line: ObsLine;
  /** The line as the file holds it, for its `@effective` range. */
  raw: string | undefined;
  asOf?: string | undefined;
}) {
  const cache = useReadCache();
  const subject = line.loc.line_id
    ? { note: line.loc.note, vault: line.loc.vault, line_id: line.loc.line_id }
    : null;
  const evidence = usePagedLinks(
    subject
      ? { ...subject, kind: ['evidence'], direction: 'out', limit: 50, verbosity: 'concise' }
      : null,
  );
  const citedBy = usePagedLinks(
    subject
      ? { ...subject, kind: ['relation'], direction: 'in', limit: 20, verbosity: 'detailed' }
      : null,
  );
  return (
    <div className="flex flex-col gap-6">
      <AuthorSection author={line.author} />
      <EvidenceSection line={line} evidence={evidence} asOf={asOf} />
      <TimeSection line={line} raw={raw} />
      <ReplacementSection line={line} raw={raw} asOf={asOf} cache={cache} />
      <CitedBySection citedBy={citedBy} asOf={asOf} />
    </div>
  );
}
