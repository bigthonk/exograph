import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import stall from '../../../eval/manual_edits/fixture/stall.md?raw';
import { ApiError } from '../api/client';
import type { NoteLoc, SearchResult } from '../api/generated';
import { CHECKSUM, scriptedClient, withSession } from '../provenance/testing';
import { SESSION, STATUS } from '../test/fixtures';
import StatusPage from './StatusPage';

const note = 'stall.md';
const source = 'sources/stall.md';
const vault = 'shared'; // Readable, with no write access.
const empty = { vaults: [vault], more: false, hits: [] };
const otherChecksum = `sha256:${'1'.repeat(64)}`;

function place(path: string, line?: number): NoteLoc {
  return { note: path, vault, checksum: CHECKSUM, ...(line ? { lines: [line, line] } : {}) };
}

// Detailed read identifies observations by line, even when identical prose appears elsewhere.
function read(path: string) {
  return {
    loc: place(path),
    text: stall,
    truncated: false,
    vaults: [vault],
    ...(path === source ? {} : { lines: [10, 11].map((n) => ({ loc: place(path, n) })) }),
  };
}

function hits(path: string, ...numbers: number[]): SearchResult {
  return {
    ...empty,
    hits: numbers.map((n) => ({ scope: 'notes', score: 1, loc: place(path, n) })),
  };
}

function showResponses(noteRead: () => unknown, search: () => unknown) {
  const client = scriptedClient((tool) => {
    if (tool === 'status') return STATUS;
    if (tool === 'read') return noteRead();
    if (tool === 'search') return search();
    throw new Error(tool);
  });
  render(withSession(<StatusPage />, client));
  return () => client.calls.filter((call) => call.tool !== 'status');
}

function show(detail: unknown, search: unknown, laterRead = detail) {
  let reads = 0;
  return showResponses(
    () => (reads++ === 0 ? detail : laterRead),
    () => search,
  );
}

function expectChecks(calls: ReturnType<typeof show>, count = 1) {
  const requests = calls();
  expect(requests.map((call) => call.tool)).toEqual(
    Array.from({ length: count }, () => ['read', 'search', 'read']).flat(),
  );
  for (let i = 0; i < requests.length; i += 3) expect(requests[i + 2]).toEqual(requests[i]);
}

const button = () => screen.getByRole('button', { name: 'Check phrase' });

function enter(path: string, phrase: string) {
  fireEvent.change(screen.getByLabelText('Vault'), { target: { value: vault } });
  fireEvent.change(screen.getByLabelText('Note path'), { target: { value: path } });
  fireEvent.change(screen.getByLabelText('Exact phrase'), { target: { value: phrase } });
}

describe('Status explains the manual_edits controls', () => {
  it('separates the pasted paragraph from both observation hits in the same note', async () => {
    const calls = show(read(note), hits(note, 10, 11));
    enter(note, 'marigold');
    expect(calls()).toEqual([]);
    fireEvent.click(button());
    expect(await screen.findByText(/Outside observations.*6/)).toBeInTheDocument();
    expect(screen.getByText(/Observation hits.*10, 11/)).toBeInTheDocument();
    expect(screen.getByText(/Hand edits are unsupported/)).toBeInTheDocument();
    expect(calls()).toEqual([
      { tool: 'read', args: { vault, note, verbosity: 'detailed', max_lines: 2000 } },
      {
        tool: 'search',
        args: {
          vault: [vault],
          path: note,
          query: 'marigold',
          mode: 'literal',
          case_sensitive: true,
          scope: ['notes'],
          limit: 200,
        },
      },
      { tool: 'read', args: { vault, note, verbosity: 'detailed', max_lines: 2000 } },
    ]);
    expect(JSON.stringify([localStorage, sessionStorage, location.href])).not.toContain('marigold');
    expect(screen.getByLabelText('Exact phrase')).toHaveAttribute('autocomplete', 'off');
    expect(screen.getByLabelText('Note path')).toHaveAttribute('autocomplete', 'off');
  });

  it('treats even the bullets under sources/ as plain source text', async () => {
    const calls = show(read(source), hits(source, 6, 10, 11));
    enter(source, 'marigold');
    fireEvent.click(button());
    expect(await screen.findByText(/Source text hits.*6, 10, 11/)).toBeInTheDocument();
    expect(screen.queryByText(/Observation hits/)).toBeNull();
    expectChecks(calls);
  });

  it.each([note, source])('reports the whole-note title separately in %s', async (path) => {
    const calls = show(read(path), path === source ? hits(path, 0, 2) : hits(path, 0));
    enter(path, 'Kiosk');
    fireEvent.click(button());
    expect(await screen.findByText(/Title hit/)).toBeInTheDocument();
    if (path === source) expect(screen.getByText(/Source text hits.*2/)).toBeInTheDocument();
    expect(screen.queryByText(/Outside observations|Hand edits/)).toBeNull();
    expectChecks(calls);
  });

  it.each([
    [stall, 'Kiosk'],
    ['# Market hours', 'Market'],
    ['An ordinary paragraph.', 'stall'],
  ])('detects a missing title hit in %s', async (text, phrase) => {
    const calls = show({ ...read(note), text, lines: [] }, empty);
    enter(note, phrase);
    fireEvent.click(button());
    expect(await screen.findByText(/disagree.*index may be behind/)).toBeInTheDocument();
    expectChecks(calls);
    expect(screen.queryByText(/No exact match|Hand edits/)).toBeNull();
  });

  it('separates headings and relations from hand-edited prose', async () => {
    const text = '# Hours\n## Market\n- depends_on [[Market]]';
    const calls = show({ ...read(note), text, lines: [] }, empty);
    enter(note, 'Market');
    fireEvent.click(button());
    expect(await screen.findByText(/Markdown structure.*2, 3/)).toBeInTheDocument();
    expectChecks(calls);
    expect(screen.queryByText(/No exact match|Hand edits/)).toBeNull();
  });

  it('reports a readable paragraph alone even when search has no hits', async () => {
    const calls = show(
      { ...read(note), lines: [], text: 'The marigold stall opens at dawn.' },
      empty,
    );
    enter(note, 'marigold stall');
    fireEvent.click(button());
    expect(await screen.findByText(/Outside observations.*1/)).toBeInTheDocument();
    expect(screen.getByText(/New observation/)).toBeInTheDocument();
    expectChecks(calls);
    expect(screen.queryByText(/No exact match/)).toBeNull();
  });

  it('limits a negative answer to the version served', async () => {
    const calls = show(read(note), empty);
    enter(note, 'noon');
    fireEvent.click(button());
    expect(await screen.findByText(/No exact match.*version/)).toBeInTheDocument();
    expect(screen.getByText(/index.*behind/)).toBeInTheDocument();
    expectChecks(calls);
  });

  it('keeps spaces at both ends of a literal phrase', async () => {
    const calls = show({ ...read(note), text: 'marigold', lines: [] }, empty);
    enter(note, ' marigold ');
    fireEvent.click(button());
    expect(await screen.findByText(/No exact match/)).toBeInTheDocument();
    expect(calls()[1]?.args).toMatchObject({ query: ' marigold ' });
    expectChecks(calls);
  });

  it.each(['read', 'search'])('explains an unindexed %s', async (tool) => {
    const error = new ApiError(409, 'not_indexed', 'secret');
    const calls = show(tool === 'read' ? error : read(note), error);
    enter(note, 'noon');
    fireEvent.click(button());
    expect(await screen.findByText(/have not been indexed/)).toBeInTheDocument();
    expect(calls().map((call) => call.tool)).toEqual(
      tool === 'read' ? ['read'] : ['read', 'search'],
    );
    expect(screen.queryByText(/No exact match|secret/)).toBeNull();
  });

  it.each([new ApiError(0, 'network', 'secret'), new ApiError(500, 'internal', 'secret')])(
    'separates an unavailable read from a missing path (%#)',
    async (error) => {
      const calls = show(error, empty);
      enter(note, 'noon');
      fireEvent.click(button());
      expect(await screen.findByText(/server could not return the note/)).toBeInTheDocument();
      expect(screen.queryByText(/No exact match|secret|Check the exact path/)).toBeNull();
      expect(calls().map((call) => call.tool)).toEqual(['read']);
    },
  );

  it('checks afresh after delayed indexing', async () => {
    const result = hits(source);
    const calls = show(read(source), result);
    enter(source, 'marigold');
    fireEvent.click(button());
    expect(await screen.findByText(/disagree.*index may be behind/)).toBeInTheDocument();
    Object.assign(result, hits(source, 6, 10, 11));
    fireEvent.click(button());
    expect(await screen.findByText(/Source text hits.*6, 10, 11/)).toBeInTheDocument();
    expectChecks(calls, 2);
  });

  it.each([
    ['matching hits', 'marigold', hits(note, 10, 11)],
    ['missing hit', 'marigold', hits(note, 10)],
    ['negative result', 'noon', hits(note)],
  ] as const)(
    'checks the revision after a delayed search returns a stale answer (%s)',
    async (_, phrase, old) => {
      let finish!: (result: SearchResult) => void;
      const pending = new Promise<SearchResult>((resolve) => {
        finish = resolve;
      });
      let current = read(note);
      let result: Promise<SearchResult> | SearchResult = pending;
      const calls = showResponses(
        () => current,
        () => result,
      );
      enter(note, phrase);
      fireEvent.click(button());
      await waitFor(() => expect(calls().map((call) => call.tool)).toEqual(['read', 'search']));
      current = {
        ...read(note),
        loc: { ...place(note), checksum: otherChecksum },
        text: 'New text',
        lines: [],
      };
      finish(old);
      expect(await screen.findByText(/note changed.*Check phrase/i)).toBeInTheDocument();
      expect(
        screen.queryByText(/disagree|index may be behind|No exact match|Observation hits/),
      ).toBeNull();
      expectChecks(calls);
      // A third revision makes a retry distinguishable from reusing either read.
      const loc = { ...place(note), checksum: `sha256:${'2'.repeat(64)}` };
      current = { ...read(note), loc, text: `# ${phrase}`, lines: [] };
      result = { ...empty, hits: [{ scope: 'notes', score: 1, loc }] };
      fireEvent.click(button());
      expect(await screen.findByText(/Title hit/)).toBeInTheDocument();
      expectChecks(calls, 2);
    },
  );

  it('keeps a different search checksum visible when both reads agree', async () => {
    const result = hits(note, 10, 11);
    for (const hit of result.hits ?? []) {
      hit.loc = { ...hit.loc, checksum: otherChecksum };
    }
    const calls = show(read(note), result);
    enter(note, 'marigold');
    fireEvent.click(button());
    expect(await screen.findByText(/disagree.*index may be behind/)).toBeInTheDocument();
    expectChecks(calls);
  });

  it.each([
    new ApiError(403, 'refused', 'secret'),
    new ApiError(404, 'not_found', 'secret'),
    { ...read(note), vaults: [] },
    { ...read(note), loc: place('different.md') },
    { ...read(note), loc: { ...place(note), vault: 'eng' } },
  ])('keeps a missing or inaccessible second read private (%#)', async (answer) => {
    const calls = show(read(note), empty, answer);
    enter(note, 'marigold');
    fireEvent.click(button());
    expect(
      await screen.findByText(/could not verify.*path.*access.*Check phrase/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/disagree|index may be behind|No exact match|secret/)).toBeNull();
    expectChecks(calls);
  });

  it.each([
    { ...read(note), loc: { ...place(note), checksum: undefined } },
    { ...read(note), loc: { ...place(note), checksum: 'incomplete' } },
    { ...read(note), truncated: undefined },
    { ...read(note), truncated: true },
    { ...read(note), cut: true },
    { ...read(note), next: [12, 13] },
  ])(
    'withholds the index warning when the second read cannot verify the revision (%#)',
    async (answer) => {
      const calls = show(read(note), empty, answer);
      enter(note, 'marigold');
      fireEvent.click(button());
      expect(
        await screen.findByText(/could not verify.*incomplete.*Check phrase/i),
      ).toBeInTheDocument();
      expect(
        screen.queryByText(
          /disagree|index may be behind|No exact match|path and your access|secret/i,
        ),
      ).toBeNull();
      expectChecks(calls);
    },
  );

  it.each([
    [new ApiError(0, 'network', 'secret'), /could not verify.*connection.*Check phrase/i],
    [
      new ApiError(409, 'not_indexed', 'secret'),
      /could not verify.*not been indexed.*Check phrase/i,
    ],
  ] as const)(
    'explains verification errors without showing a negative result (%#)',
    async (error, message) => {
      const calls = show(read(note), empty, error);
      enter(note, 'noon');
      fireEvent.click(button());
      expect(await screen.findByText(message)).toBeInTheDocument();
      expect(screen.queryByText(/No exact match|secret/)).toBeNull();
      expectChecks(calls);
    },
  );

  it('drops a late search on a path change and a late verification on a vault change', async () => {
    // Only the phrase form must go quiet. Other Status cards can still say “Checking”.
    const phraseStatus = () => {
      const form = button().closest('form');
      if (!form) throw new Error('Missing Check phrase form');
      return within(form).getByRole('status');
    };
    let finishSearch!: (result: SearchResult) => void;
    let finishRead!: (result: ReturnType<typeof read>) => void;
    const pendingSearch = new Promise<SearchResult>((resolve) => {
      finishSearch = resolve;
    });
    const pendingRead = new Promise<ReturnType<typeof read>>((resolve) => {
      finishRead = resolve;
    });
    let reads = 0;
    const calls = showResponses(
      () => [read(note), read(source), pendingRead][reads++],
      () => (reads === 1 ? pendingSearch : empty),
    );
    enter(note, 'marigold');
    fireEvent.click(button());
    await waitFor(() => expect(calls().at(-1)?.tool).toBe('search'));
    enter(source, 'marigold');
    fireEvent.click(button());
    await waitFor(() => expect(reads).toBe(3));
    await act(async () => {
      finishSearch(empty);
      await pendingSearch;
    });
    expect(phraseStatus()).toHaveTextContent('Checking whether the note changed…');
    expect(phraseStatus()).not.toHaveTextContent(/disagree|index may be behind/);
    fireEvent.change(screen.getByLabelText('Vault'), { target: { value: 'eng' } });
    await act(async () => {
      finishRead(read(source));
      await pendingRead;
    });
    expect(phraseStatus()).toBeEmptyDOMElement();
    expect(calls().map((call) => call.tool)).toEqual(['read', 'search', 'read', 'search', 'read']);
  });

  it.each([
    ['unindexed', { ...empty, unindexed: { notes: true } }],
    ['more hits', { ...empty, more: true }],
    ['partial', { ...empty, partial: [{ vault, note }] }],
    ['skipped filter', { ...empty, skipped: [{ scope: 'notes', filter: 'path' }] }],
    ['partial match', { ...empty, match: 'partial' }],
    ['shortened hit', { ...empty, hits: [{ loc: place(note), cut: true }] }],
    ['shortened location', { ...empty, hits: [{ loc: { ...place(note), cut: true } }] }],
    ['cut', { ...empty, cut: true }],
    ['missing hits', { more: false, vaults: [vault] }],
    ['unknown completeness', { hits: [], vaults: [vault] }],
    ['lost access', { ...empty, vaults: [] }],
    ['invalid checksum', { ...empty, hits: [{ loc: { ...place(note), checksum: 'older' } }] }],
    ['missing location', { ...empty, hits: [{}] }],
    ['other vault', { ...empty, hits: [{ loc: { ...place(note), vault: 'eng' } }] }],
    ['denied search', new ApiError(403, 'refused', 'secret')],
  ])('keeps %s distinct from a negative result', async (_, answer) => {
    const calls = show(read(note), answer);
    enter(note, 'noon');
    fireEvent.click(button());
    expect(await screen.findByText(/Could not confirm/)).toBeInTheDocument();
    expect(screen.queryByText(/No exact match|secret/)).toBeNull();
    expect(calls().map((call) => call.tool)).toEqual(['read', 'search']);
  });

  it.each([
    new ApiError(404, 'not_found', 'secret'),
    new ApiError(403, 'refused', 'secret'),
    { ...read(note), loc: place('different.md') },
    { ...read(note), loc: place(note, 6) },
    { ...read(note), text: undefined },
    { ...read(note), lines: undefined },
    { ...read(note), next: [12, 13] },
    { ...read(note), lines: [{ loc: place(note, 10), cut: true }] },
    { ...read(note), lines: [{ loc: { ...place(note, 10), cut: true } }] },
    { ...read(note), truncated: undefined },
    { ...read(note), truncated: true },
    { ...read(note), cut: true },
  ])('does not send the phrase without a complete read of that path (%#)', async (answer) => {
    const calls = show(answer, empty);
    enter(note, 'marigold');
    fireEvent.click(button());
    expect(await screen.findByText(/Could not confirm/)).toBeInTheDocument();
    expect(calls().map((call) => call.tool)).toEqual(['read']);
    expect(screen.queryByText(/No exact match|secret/)).toBeNull();
  });

  it('never widens a path into a glob or takes a late answer for new input', async () => {
    let resolve!: (value: unknown) => void;
    const calls = show(
      new Promise((done) => {
        resolve = done;
      }),
      empty,
    );
    enter('*.md', 'marigold');
    fireEvent.click(button());
    enter(' stall.md ', 'marigold');
    expect(button()).toBeDisabled();
    expect(screen.getByText(/Remove spaces/)).toBeInTheDocument();
    expect(calls()).toEqual([]);
    enter(note, 'marigold');
    fireEvent.click(button());
    enter(note, 'noon');
    await act(async () => {
      resolve(read(note));
      await Promise.resolve();
    });
    expect(calls().map((call) => call.tool)).toEqual(['read']);
    expect(screen.queryByText(/No exact match|Outside observations/)).toBeNull();
  });

  it('does not offer a check to a caller without readable vaults', () => {
    const client = scriptedClient(() => STATUS);
    render(
      withSession(<StatusPage />, client, {
        session: { ...SESSION, vaults: { read: [], write: [] } },
      }),
    );
    expect(screen.queryByLabelText('Exact phrase')).toBeNull();
  });
});
