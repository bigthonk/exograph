import { useState, type ReactNode } from 'react';

import type { Hit, ObsLine, ReadResult, SearchResult } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { Button } from '../components/Button';
import { parseRelation } from '../provenance/model';
import { headingText, isSource, lineKinds, noteTitle, textByLine } from '../provenance/note';

interface Check {
  vault: string;
  note: string;
  phrase: string;
}

function uncertain(reason: string) {
  return <p className="text-warning">Could not confirm a match. {reason}</p>;
}

const access =
  'Check the exact path and your access. A missing or inaccessible note can look the same. Try again after indexing.';
const incomplete =
  'The server returned an incomplete answer. Check the note in Inspector or try a more specific phrase.';
const unindexed = 'Notes have not been indexed yet.';
const checksumPattern = /^sha256:[0-9a-f]{64}$/;

function numbers(lines: number[]) {
  if (lines.length === 1) return `line ${lines[0]}`;
  return (
    'lines ' +
    lines.slice(0, 10).join(', ') +
    (lines.length > 10 ? ` and ${lines.length - 10} more` : '')
  );
}

// A null comparison means search did not supply a complete answer for this file.
function compare(check: Check, read: ReadResult, checksum: string, search: Partial<SearchResult>) {
  const { vault, note, phrase } = check;
  const results: Partial<Hit>[] | undefined = search.hits;
  if (
    !results ||
    search.more !== false ||
    search.partial?.length ||
    search.cut ||
    search.skipped?.length ||
    search.match
  ) {
    return null;
  }
  // A title has no span. A hit elsewhere in the same file says nothing about a paragraph.
  let title = false;
  let otherVersion = false;
  const hits = new Set<number>();
  for (const { loc, cut } of results) {
    if (
      cut ||
      !loc ||
      loc.cut ||
      !('note' in loc) ||
      loc.vault !== vault ||
      loc.note !== note ||
      !checksumPattern.test(loc.checksum)
    ) {
      return null;
    }
    if (loc.checksum !== checksum) otherVersion = true;
    if (loc.lines) hits.add(loc.lines[0]);
    else title = true;
  }

  const text = textByLine(read);
  const mismatch = uncertain(
    'The note and search results disagree. The index may be behind recent edits. Try again after indexing.',
  );
  if (otherVersion || title !== noteTitle(text, note).includes(phrase)) return mismatch;

  const source = isSource(note);
  const kinds = lineKinds([...text.values()]);
  const observations = new Set(read.lines?.map((line) => line.loc.lines?.[0]));
  const outside: number[] = [];
  const structure: number[] = [];
  const indexed: number[] = [];
  for (const [n, line] of text) {
    if (!line.includes(phrase)) continue;
    if (source || observations.has(n)) indexed.push(n);
    else if (kinds[n - 1] !== 'text' || headingText(line) !== undefined || parseRelation(line))
      structure.push(n);
    else outside.push(n);
  }
  if (hits.size !== indexed.length || indexed.some((line) => !hits.has(line))) return mismatch;

  return (
    <>
      {title ? (
        <p>Title hit. Search returns the whole note for its title, without a line number.</p>
      ) : null}
      {indexed.length > 0 ? (
        source ? (
          <p>
            Source text hits · {numbers(indexed)}. Search checks every line under{' '}
            <code>sources/</code>, even bullets.
          </p>
        ) : (
          <p>
            Observation hits · {numbers(indexed)}. Inspect their evidence before relying on them. A
            hand edit can inherit an author.
          </p>
        )
      ) : null}
      {structure.length > 0 ? (
        <p>
          Markdown structure · {numbers(structure)}. Metadata, headings, relations and code blocks
          have no separate line hits. A matching title returns the whole note.
        </p>
      ) : null}
      {outside.length > 0 ? (
        <>
          <p>
            Outside observations · {numbers(outside)}. The note contains this text. In an ordinary
            note, search matches the title and observations only. Plain paragraphs have no search
            hit of their own.
          </p>
          <p>
            Hand edits are unsupported. To record a verified fact, use New observation in Inspector
            if you can write here. Cite the real source and keep private material private.
          </p>
        </>
      ) : null}
      {!title && !indexed.length && !structure.length && !outside.length ? (
        <p>No exact match in the version served. Check spelling and capitalization.</p>
      ) : null}
      <p className="text-fg-muted">
        The index may be behind recent edits. Check again after sync. In Search, clear filters and
        try a distinctive word.
      </p>
    </>
  );
}

function useNoteRead({ note, vault }: Check) {
  const read = useToolQuery('read', { note, vault, verbosity: 'detailed', max_lines: 2000 });
  const detail: Partial<ReadResult> | undefined = read.data;
  const loc = detail?.loc;
  // A read can resolve a title to a different path. Only search a confirmed file.
  const exact =
    detail?.vaults?.includes(vault) &&
    loc &&
    'note' in loc &&
    loc.note === note &&
    loc.vault === vault;
  const short =
    exact &&
    (detail.cut ||
      detail.next ||
      detail.truncated !== false ||
      typeof detail.text !== 'string' ||
      loc.lines ||
      loc.cut ||
      !checksumPattern.test(loc.checksum) ||
      (!isSource(note) && !detail.lines) ||
      detail.lines?.some(({ cut, loc }: Partial<ObsLine>) => cut || loc?.cut || !loc?.lines));
  return { ...read, exact, checksum: exact && !short ? loc.checksum : undefined };
}

function verificationProblem(after: ReturnType<typeof useNoteRead>) {
  if (after.exact) return 'The server returned an incomplete note. Check the note in Inspector.';
  const code = after.error?.code;
  if (code === 'not_indexed') return unindexed;
  if (code === 'network' || code === 'internal') return 'Check your connection to the server.';
  return 'Check the path and your access.';
}

// Mount only after a complete search. Even agreeing hits can predate a save.
function Verified({
  check,
  checksum,
  children,
}: {
  check: Check;
  checksum: string;
  children: ReactNode;
}) {
  const after = useNoteRead(check);
  if (after.loading) return <p>Checking whether the note changed…</p>;
  if (!after.checksum) {
    return (
      <p className="text-warning">
        Could not verify the note version after searching. {verificationProblem(after)} Choose Check
        phrase again to retry.
      </p>
    );
  }
  if (after.checksum !== checksum) {
    return (
      <p className="text-warning">
        The note changed during the check. Choose Check phrase again for the new version.
      </p>
    );
  }
  return children;
}

function Result({ check }: { check: Check }) {
  const { note, vault, phrase } = check;
  const read = useNoteRead(check);
  const search = useToolQuery(
    'search',
    read.checksum
      ? {
          scope: ['notes'],
          vault: [vault],
          path: note,
          query: phrase,
          mode: 'literal',
          case_sensitive: true,
          limit: 200,
        }
      : null,
  );

  if (read.loading || search.loading) return <p>Checking the note and search index…</p>;
  if (read.error?.code === 'not_indexed' || search.error?.code === 'not_indexed') {
    return uncertain(`${unindexed} Try again after indexing.`);
  }
  if (read.error?.code === 'network' || read.error?.code === 'internal') {
    return uncertain('The server could not return the note. Check your connection and try again.');
  }
  if (!read.data || !read.exact) return uncertain(access);
  if (!read.checksum) return uncertain(incomplete);
  if (!search.data) return uncertain('Search was unavailable. Check your access and try again.');
  if (!search.data.vaults?.includes(vault)) return uncertain(access);
  if (search.data.unindexed?.notes) return uncertain(`${unindexed} Try again after indexing.`);
  const comparison = compare(check, read.data, read.checksum, search.data);
  if (!comparison) return uncertain(incomplete);
  return (
    <Verified check={check} checksum={read.checksum}>
      {comparison}
    </Verified>
  );
}

const field =
  'mt-1 min-h-9 w-full rounded-md border border-line-control bg-bg px-2 py-1 text-md text-fg';

export function NoteSearchCheck({ vaults }: { vaults: string[] }) {
  const [vault, setVault] = useState(vaults.length === 1 ? (vaults[0] ?? '') : '');
  const [note, setNote] = useState('');
  const [phrase, setPhrase] = useState('');
  const [attempt, setAttempt] = useState(0);
  const valid =
    vault &&
    vaults.includes(vault) &&
    note &&
    note === note.trim() &&
    !note.includes('*') &&
    phrase.trim();

  return (
    <form
      autoComplete="off"
      className="space-y-3 text-sm"
      onChange={() => setAttempt(0)}
      onSubmit={(event) => {
        event.preventDefault();
        if (valid) setAttempt((n) => n + 1);
      }}
    >
      <p className="text-fg-muted">
        Check one note without changing it. Enter a phrase from one line using the same
        capitalization.
      </p>
      <div className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-[1fr_1.5fr_2fr_auto]">
        <label className="min-w-0">
          Vault
          <select
            className={field}
            value={vault}
            onChange={(event) => setVault(event.target.value)}
          >
            <option value="">Choose a vault</option>
            {vaults.map((id) => (
              <option key={id}>{id}</option>
            ))}
          </select>
        </label>
        <label className="min-w-0">
          Note path
          <input
            className={field}
            value={note}
            spellCheck={false}
            autoComplete="off"
            placeholder="folder/note.md"
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
        <label className="min-w-0">
          Exact phrase
          <input
            className={field}
            value={phrase}
            spellCheck={false}
            autoComplete="off"
            onChange={(event) => setPhrase(event.target.value)}
          />
        </label>
        <Button type="submit" disabled={!valid}>
          Check phrase
        </Button>
      </div>
      {note.includes('*') ? (
        <p>Paths with * cannot be checked because search treats * as a wildcard.</p>
      ) : null}
      {note !== note.trim() ? <p>Remove spaces at the start or end of the path.</p> : null}
      {/* Editing unmounts the last check, cancelling its requests. A retry reads afresh. */}
      <div role="status" className="space-y-2">
        {attempt && valid && vault ? (
          <Result key={attempt} check={{ vault, note, phrase }} />
        ) : null}
      </div>
    </form>
  );
}
