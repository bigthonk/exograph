// A line and its immediate successors, independent of the camera. A graph relation
// belongs to a note. Only the line's own superseded_by identifies its replacements.
import { useEffect, useRef, useState, type Ref } from 'react';
import { Link } from 'react-router';

import type { NoteLoc } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { Button } from '../components/Button';
import { ServerError } from '../components/RetryLater';
import {
  AuthorChip,
  CategoryTag,
  DriftChip,
  ProvenanceChip,
  SupersededMark,
  replacedCount,
  replacementsOn,
  codeReaderHref,
  describeAnchor,
  defectReason,
  inspectHref,
  inspectLineHref,
  rawLine,
} from '../provenance';
import { currentSentence } from '../provenance/plain';
import { useRepositoryNames } from './code/names';
import { decisionText } from './decisionText';
import { replacedLaterBy } from './links';
import type { ShownLine } from './NoteLines';
import type { SceneEdge } from './model';

const LINK = 'text-accent underline underline-offset-2';

interface FocusProps {
  selection: ShownLine;
  /** Only lines visible on the chosen day. */
  lines: readonly ShownLine[];
  asOf: string | null;
  /** The day the lines are marked for: that of `asOf`, or today for now. */
  lineDay: string;
  startOf?: (loc: NoteLoc) => string | undefined;
  relations: readonly SceneEdge[];
  partial?: 'vault' | 'other-vaults' | undefined;
  onOverview: () => void;
  onSelectNote?: (key: string) => void;
  /** The prototype must never open a synthetic reference in a real vault. */
  sample?: {
    sources: ReadonlyMap<string, { path: string; text: string }>;
    source: string | null;
    onSource: (path: string | null) => void;
  };
}

function sameLine(a: NoteLoc, b: NoteLoc) {
  return a.vault === b.vault && a.note === b.note && a.line_id === b.line_id;
}

function SourcePreview({ vault, note }: { vault: string; note: string }) {
  const read = useToolQuery('read', { vault, note, max_lines: 20 });
  if (read.loading) return <p role="status">Reading source…</p>;
  if (read.error) return <ServerError error={read.error} onRetry={read.reload} />;
  return (
    <>
      <p>{read.data?.text}</p>
      {read.data?.truncated ? (
        <p>Only the beginning of this source is shown. The cited passage may come later.</p>
      ) : null}
      <Link className={LINK} to={inspectHref({ vault, note })}>
        Open full source in Inspector
      </Link>
    </>
  );
}

function Source({
  vault,
  note,
  sample,
}: {
  vault: string;
  note: string;
  sample: FocusProps['sample'];
}) {
  const [expanded, setExpanded] = useState(false);
  const source = sample?.sources.get(note);
  const open = sample ? sample.source === source?.path : expanded;
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        className={`min-h-6 text-left ${LINK}`}
        onClick={() => {
          if (sample && source) sample.onSource(open ? null : source.path);
          else setExpanded(!open);
        }}
      >
        {note}
      </button>
      {open && (
        <div className="mt-1 border-l-2 border-edge-citation pl-2 whitespace-pre-wrap">
          {sample ? <p>{source?.text}</p> : <SourcePreview vault={vault} note={note} />}
        </div>
      )}
    </>
  );
}

function Fact({
  item,
  lineDay,
  startOf,
  asOf,
  sample,
  start,
}: {
  item: ShownLine;
  lineDay: string;
  startOf?: FocusProps['startOf'];
  asOf: string | null;
  sample: FocusProps['sample'];
  /** Its first words: the dates, or the sentence of a line that has none. */
  start?: Ref<HTMLParagraphElement>;
}) {
  const { line, raw } = item;
  const names = useRepositoryNames();
  const day = asOf ?? undefined;
  const defect = defectReason(line);
  const count = replacedCount(line, lineDay, { raw, startOf });
  const dated = line.valid !== undefined || Boolean(line.written) || Boolean(line.date);
  return (
    <div className="flex flex-col gap-2 rounded-md border border-line bg-surface p-3">
      {/* Before the sentence, which the list above the card already shows. */}
      {dated ? (
        <p ref={start} className="flex scroll-mb-4 flex-wrap gap-x-2 text-fg-muted">
          {line.valid ? (
            <span>
              {asOf ? `From ${line.valid.from}` : currentSentence(line, { raw, startOf })}
            </span>
          ) : null}
          {line.written && <span>Written {line.written}</span>}
          {line.date && <span>Observed {line.date}</span>}
        </p>
      ) : null}
      <p ref={dated ? undefined : start} className="scroll-mb-4 text-md font-medium text-fg">
        {decisionText(item)}
      </p>
      <div className="flex flex-wrap items-center gap-1">
        <CategoryTag category={line.category} />
        <AuthorChip author={line.author} />
        <ProvenanceChip provenance={line.provenance} />
        {count > 0 ? <SupersededMark count={count} /> : null}
      </div>
      {defect && <p className="text-warning">Evidence defect · {defect}</p>}
      {line.pointers.map((p, i) => (
        <p key={i}>
          {p.type === 'supersedes'
            ? 'Replaces'
            : p.type === 'contradicts'
              ? 'Contradicts'
              : 'Endorses'}{' '}
          {p.target} #{p.line_id}
          {p.resolved ? '' : ' (unresolved)'}
        </p>
      ))}
      {line.sources.map((s, i) => (
        <div key={`${s.target}-${i}`}>
          <span className="text-fg-muted">Cites </span>
          {!s.resolved ? (
            <span>{s.target} (unresolved)</span>
          ) : asOf === null || sample ? (
            <Source vault={line.loc.vault} note={s.target} sample={sample} />
          ) : (
            <Link
              className={LINK}
              to={inspectHref({ vault: line.loc.vault, note: s.target, as_of: day })}
            >
              {s.target}
            </Link>
          )}
          {s.at ? <span className="text-fg-muted"> · {s.at}</span> : null}
        </div>
      ))}
      {line.unsourced !== undefined ? <p>Unsourced · {line.unsourced}</p> : null}
      {line.anchors.map((a, i) => {
        const ref = describeAnchor(a.anchor);
        const title = ref
          ? `${names.inPlace(ref.place)}${ref.fragment ? '#' + ref.fragment : ''}@${ref.commit.slice(0, 12)}`
          : a.anchor;
        return (
          <div key={i} className="flex flex-wrap items-center gap-1">
            <span className="text-fg-muted">Anchors to</span>
            {sample ? (
              <code title={a.anchor}>{title}</code>
            ) : (
              <Link className={LINK} title={a.anchor} to={codeReaderHref(a.anchor, day)}>
                {title}
              </Link>
            )}
            <DriftChip drift={a.drift} compact />
          </div>
        );
      })}
      {line.cut ? <p>Some details were cut by the server.</p> : null}
    </div>
  );
}

// For a different note, or a line beyond the first read, request just its span.
// Check the identity again in case the file changed under the indexed pointer.
function OtherLine({ loc, lineDay }: { loc: NoteLoc; lineDay: string }) {
  const read = useToolQuery('read', {
    vault: loc.vault,
    note: loc.note,
    verbosity: 'detailed',
    ...(loc.lines ? { lines: loc.lines } : {}),
  });
  if (read.loading) return <p role="status">Reading replacement…</p>;
  if (read.error) return <ServerError error={read.error} onRetry={read.reload} />;
  const line = read.data?.lines?.find((l) => sameLine(l.loc, loc));
  return read.data && line ? (
    <Fact
      item={{ line, raw: rawLine(read.data, line) }}
      lineDay={lineDay}
      asOf={null}
      sample={undefined}
    />
  ) : (
    <Link className={LINK} to={inspectLineHref(loc)}>
      Find replacement in Inspector
    </Link>
  );
}

export function DecisionFocus({
  selection,
  lines,
  asOf,
  lineDay,
  startOf,
  relations,
  partial,
  onOverview,
  onSelectNote,
  sample,
}: FocusProps) {
  const { loc, superseded_by: successors = [] } = selection.line;
  // Pointers resolve only within this vault (contract 7.8, row 39). The historical
  // map never introduces a replacement from outside its date-filtered read.
  const choices = successors.filter(
    (by) =>
      by.vault === loc.vault &&
      by.line_id &&
      (asOf === null || lines.some((l) => sameLine(l.line.loc, by))),
  );
  const on = replacementsOn(selection.line, lineDay, { raw: selection.raw, startOf });
  const started = on.filter((by) => by.started).length;
  const replaced = replacedCount(selection.line, lineDay, { raw: selection.raw, startOf });
  const laterOf = (loc: NoteLoc) => on.find((by) => by.loc === loc && !by.started);
  // What holds now is shown first, else what starts soonest, and last what gives no day: a
  // word sorts after every date.
  const [index, setIndex] = useState<number | null>(null);
  const starts = (loc: NoteLoc) => {
    const later = laterOf(loc);
    return later ? (later.from ?? 'unknown') : '';
  };
  const [soonest] = [...choices].sort((a, b) => starts(a).localeCompare(starts(b)));
  const next = (index === null ? soonest : choices[index]) ?? choices[0];
  const later = next && laterOf(next);
  const replacement = next && lines.find((l) => sameLine(l.line.loc, next));
  // Each line chosen mounts its own card. In a low window its start may be past the edge of
  // the panel. An effect, because the panel goes to its top in a layout effect.
  const start = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    start.current?.scrollIntoView({ block: 'nearest' });
  }, []);
  return (
    <section
      aria-label="Decision focus"
      className="flex flex-col gap-2 text-sm wrap-anywhere text-fg"
    >
      <Button onClick={onOverview}>Back to overview</Button>
      <div className="rounded-lg bg-surface-2 p-2">
        <Fact
          item={selection}
          lineDay={lineDay}
          startOf={startOf}
          asOf={asOf}
          sample={sample}
          start={start}
        />
        {replaced > started || (asOf === null ? on.length : started) > choices.length ? (
          <p>
            {asOf
              ? 'Some replacements are outside the lines shown for this date.'
              : 'Some replacement details are unavailable.'}
          </p>
        ) : null}
        {next ? (
          <>
            <div className="flex flex-wrap items-center gap-2 px-2 py-2 font-medium text-edge-supersedes">
              <span aria-hidden="true">↓</span>
              <span>{later ? replacedLaterBy(later.from) : 'Replaced by'}</span>
              {choices.length > 1 ? (
                <select
                  aria-label="Replacement"
                  value={choices.indexOf(next)}
                  className="max-w-full bg-surface text-fg"
                  onChange={(event) => setIndex(Number(event.target.value))}
                >
                  {choices.map((by, i) => (
                    <option key={i} value={i}>
                      {i + 1} of {choices.length} · {by.note} #{by.line_id}
                    </option>
                  ))}
                </select>
              ) : null}
            </div>
            {next.note !== loc.note && !sample ? (
              <Link className={LINK} to={inspectLineHref(next, asOf ?? undefined)}>
                {next.note} #{next.line_id}
              </Link>
            ) : null}
            {replacement ? (
              <Fact
                key={next.line_id}
                item={replacement}
                lineDay={lineDay}
                startOf={startOf}
                asOf={asOf}
                sample={sample}
              />
            ) : sample ? (
              <p>Replacement unavailable</p>
            ) : (
              <OtherLine key={`${next.note}:${next.line_id}`} loc={next} lineDay={lineDay} />
            )}
          </>
        ) : null}
      </div>
      {relations.length > 0 || partial === 'vault' ? (
        <section aria-label="Related work">
          <h3 className="mb-1 text-xs text-fg-subtle uppercase">Related work</h3>
          {partial === 'vault' ? (
            <p>Only part of this vault is loaded. Some links may be missing.</p>
          ) : null}
          <ul className="flex flex-col gap-2">
            {relations.map(({ from, name, toNote }, i) => {
              if (!toNote) return null;
              const outgoing = from.note.vault === loc.vault && from.note.path === loc.note;
              const target = outgoing ? toNote : from;
              const other = target.note;
              const title = sample ? (
                other.title
              ) : onSelectNote ? (
                <button
                  type="button"
                  className={`min-h-6 text-left ${LINK}`}
                  onClick={() => onSelectNote(target.key)}
                >
                  {other.title}
                </button>
              ) : (
                <Link
                  className={LINK}
                  to={inspectHref({
                    vault: other.vault,
                    note: other.path,
                    as_of: asOf ?? undefined,
                  })}
                >
                  {other.title}
                </Link>
              );
              return (
                <li key={i}>
                  {outgoing ? 'This note' : title}{' '}
                  <span className="font-medium text-edge-relation">
                    {(name ?? 'relates_to').replaceAll('_', ' ')}
                  </span>{' '}
                  {outgoing ? title : 'this note'}
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}
      {partial === 'other-vaults' ? (
        <p className="text-fg-muted">
          Some notes in other vaults are not loaded, so links may be missing.
        </p>
      ) : null}
    </section>
  );
}
