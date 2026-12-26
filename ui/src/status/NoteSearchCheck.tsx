import { useState } from 'react';

import type { ReadResult, SearchResult } from '../api/generated';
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
const changed =
  'The note and search results disagree. The index may be behind recent edits. Try again after indexing.';

function numbers(lines: number[]) {
  if (lines.length === 1) return `line ${lines[0]}`;
  return (
    'lines ' +
    lines.slice(0, 10).join(', ') +
    (lines.length > 10 ? ` and ${lines.length - 10} more` : '')
  );
}

function explain(
  { vault, note, phrase }: Check,
  read: ReadResult,
  checksum: string,
  search: Partial<SearchResult>,
) {
  if (!search.vaults?.includes(vault)) return uncertain(access);
  if (search.unindexed?.notes)
    return uncertain('Notes have not been indexed yet. Try again after indexing.');
  if (
    !search.hits ||
    search.more !== false ||
    search.partial?.length ||
    search.cut ||
    search.skipped?.length ||
    search.match
  ) {
    return uncertain(incomplete);
  }
  // A title has no span. A hit elsewhere in the same file says nothing about a paragraph.
  let title = false;
  const hits = new Set<number>();
  for (const hit of search.hits) {
    const { loc } = hit;
    if (hit.cut || loc.cut) return uncertain(incomplete);
    if (!('note' in loc) || loc.vault !== vault || loc.note !== note || loc.checksum !== checksum) {
      return uncertain(changed);
    }
    if (loc.lines) hits.add(loc.lines[0]);
    else title = true;
  }

  const text = textByLine(read);
  if (title !== noteTitle(text, note).includes(phrase)) return uncertain(changed);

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
  if (hits.size !== indexed.length || indexed.some((line) => !hits.has(line)))
    return uncertain(changed);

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

function Result({ check }: { check: Check }) {
  const { note, vault, phrase } = check;
  const read = useToolQuery('read', { note, vault, verbosity: 'detailed', max_lines: 2000 });
  const detail = read.data;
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
      detail.truncated ||
      typeof detail.text !== 'string' ||
      loc.lines ||
      loc.cut ||
      !loc.checksum ||
      (!isSource(note) && !detail.lines) ||
      detail.lines?.some((line) => line.cut || line.loc.cut || !line.loc.lines));
  const search = useToolQuery(
    'search',
    exact && !short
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
    return uncertain('Notes have not been indexed yet. Try again after indexing.');
  }
  if (read.error?.code === 'network' || read.error?.code === 'internal') {
    return uncertain('The server could not return the note. Check your connection and try again.');
  }
  if (!detail || !exact) return uncertain(access);
  if (short) return uncertain(incomplete);
  if (!search.data) return uncertain('Search was unavailable. Check your access and try again.');
  return explain(check, detail, loc.checksum, search.data);
}

const field = 'mt-1 h-9 w-full rounded-md border border-line-control bg-bg px-2 text-md text-fg';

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
