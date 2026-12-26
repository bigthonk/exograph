import { act, fireEvent, render, screen } from '@testing-library/react';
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

function show(detail: unknown, search: unknown) {
  const client = scriptedClient((tool) => {
    if (tool === 'status') return STATUS;
    if (tool === 'read') return detail;
    if (tool === 'search') return search;
    throw new Error(tool);
  });
  render(withSession(<StatusPage />, client));
  return () => client.calls.filter((call) => call.tool !== 'status');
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
    ]);
    expect(JSON.stringify([localStorage, sessionStorage, location.href])).not.toContain('marigold');
    expect(screen.getByLabelText('Exact phrase')).toHaveAttribute('autocomplete', 'off');
    expect(screen.getByLabelText('Note path')).toHaveAttribute('autocomplete', 'off');
  });

  it('treats even the bullets under sources/ as plain source text', async () => {
    show(read(source), hits(source, 6, 10, 11));
    enter(source, 'marigold');
    fireEvent.click(button());
    expect(await screen.findByText(/Source text hits.*6, 10, 11/)).toBeInTheDocument();
    expect(screen.queryByText(/Observation hits/)).toBeNull();
  });

  it.each([note, source])('reports the whole-note title separately in %s', async (path) => {
    show(read(path), path === source ? hits(path, 0, 2) : hits(path, 0));
    enter(path, 'Kiosk');
    fireEvent.click(button());
    expect(await screen.findByText(/Title hit/)).toBeInTheDocument();
    if (path === source) expect(screen.getByText(/Source text hits.*2/)).toBeInTheDocument();
    expect(screen.queryByText(/Outside observations|Hand edits/)).toBeNull();
  });

  it.each([
    [stall, 'Kiosk'],
    ['# Market hours', 'Market'],
    ['An ordinary paragraph.', 'stall'],
  ])('detects a missing title hit in %s', async (text, phrase) => {
    show({ ...read(note), text, lines: [] }, empty);
    enter(note, phrase);
    fireEvent.click(button());
    expect(await screen.findByText(/disagree.*index may be behind/)).toBeInTheDocument();
    expect(screen.queryByText(/No exact match|Hand edits/)).toBeNull();
  });

  it('separates headings and relations from hand-edited prose', async () => {
    const text = '# Hours\n## Market\n- depends_on [[Market]]';
    show({ ...read(note), text, lines: [] }, empty);
    enter(note, 'Market');
    fireEvent.click(button());
    expect(await screen.findByText(/Markdown structure.*2, 3/)).toBeInTheDocument();
    expect(screen.queryByText(/No exact match|Hand edits/)).toBeNull();
  });

  it('reports a readable paragraph alone even when search has no hits', async () => {
    show({ ...read(note), lines: [], text: 'The marigold stall opens at dawn.' }, empty);
    enter(note, 'marigold stall');
    fireEvent.click(button());
    expect(await screen.findByText(/Outside observations.*1/)).toBeInTheDocument();
    expect(screen.getByText(/New observation/)).toBeInTheDocument();
    expect(screen.queryByText(/No exact match/)).toBeNull();
  });

  it('limits a negative answer to the version served', async () => {
    show(read(note), empty);
    enter(note, 'noon');
    fireEvent.click(button());
    expect(await screen.findByText(/No exact match.*version/)).toBeInTheDocument();
    expect(screen.getByText(/index.*behind/)).toBeInTheDocument();
  });

  it('keeps spaces at both ends of a literal phrase', async () => {
    const calls = show({ ...read(note), text: 'marigold', lines: [] }, empty);
    enter(note, ' marigold ');
    fireEvent.click(button());
    expect(await screen.findByText(/No exact match/)).toBeInTheDocument();
    expect(calls()[1]?.args).toMatchObject({ query: ' marigold ' });
  });

  it.each(['read', 'search'])('explains an unindexed %s', async (tool) => {
    const error = new ApiError(409, 'not_indexed', 'secret');
    show(tool === 'read' ? error : read(note), error);
    enter(note, 'noon');
    fireEvent.click(button());
    expect(await screen.findByText(/have not been indexed/)).toBeInTheDocument();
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
    expect(calls().map((call) => call.tool)).toEqual(['read', 'search', 'read', 'search']);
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
    ['other version', { ...empty, hits: [{ loc: { ...place(note), checksum: 'older' } }] }],
    ['other vault', { ...empty, hits: [{ loc: { ...place(note), vault: 'eng' } }] }],
    ['denied search', new ApiError(403, 'refused', 'secret')],
  ])('keeps %s distinct from a negative result', async (_, answer) => {
    show(read(note), answer);
    enter(note, 'noon');
    fireEvent.click(button());
    expect(await screen.findByText(/Could not confirm/)).toBeInTheDocument();
    expect(screen.queryByText(/No exact match|secret/)).toBeNull();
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
