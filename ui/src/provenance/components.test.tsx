import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Link, NoteLoc, ReadResult } from '../api/generated';
import { AuthorChip, DriftChip, ProvenanceChip } from './chips';
import { CodeReader } from './CodeReader';
import { CHAIN_PAGE } from './data';
import { LineagePanel } from './Lineage';
import { LineRow } from './LineRow';
import {
  ADA,
  ANCHOR,
  CHECKSUM,
  COMMIT,
  CURSOR,
  LINES,
  NOTE,
  NOTE_READ,
  VAULT,
  evidenceEdge,
  noteLoc,
  obsLine,
  scriptedClient,
  withSession,
} from './testing';
import { rawLine } from './note';

/** The text of the Origin fact in the Author section. */
function originOf(author: HTMLElement): string {
  const term = within(author).getByText('Origin', { selector: 'dt' });
  return term.nextElementSibling?.textContent ?? '';
}

function line(i: number) {
  const found = LINES[i];
  if (!found) throw new Error(`no line ${String(i)}`);
  return found;
}

describe('chips say their fact in words (spec 11)', () => {
  it('names each provenance, including a line with no tag', () => {
    render(
      <>
        <ProvenanceChip provenance="stated" />
        <ProvenanceChip provenance="inferred" />
        <ProvenanceChip provenance="hunch" />
        <ProvenanceChip provenance={null} />
      </>,
    );
    for (const word of ['stated', 'inferred', 'hunch', 'no provenance tag']) {
      expect(screen.getByText(word)).toBeInTheDocument();
    }
  });

  it('gives an author chip the kind, the actor, whom it acted for and the chain', () => {
    const { container } = render(
      <>
        <AuthorChip author={ADA} />
        <AuthorChip author={CURSOR} />
      </>,
    );
    const [human, ai] = [...container.querySelectorAll('[data-author-kind]')];
    expect(human).toHaveTextContent('human ada');
    expect(ai).toHaveTextContent('AI cursor-ada for ada, chain person:ada, agent:cursor-ada');
    expect(ai).toHaveAttribute('title', 'person:ada → agent:cursor-ada');
  });

  it('names drift for assistive technology', () => {
    const { container } = render(
      <>
        <DriftChip drift="changed" />
        <DriftChip drift="gone" compact />
      </>,
    );
    const [changed, gone] = [...container.querySelectorAll('[data-drift]')];
    expect(changed).toHaveTextContent('Code anchor changed');
    expect(gone).toHaveTextContent('Code anchor gone');
  });
});

describe('a line row (spec 8.3)', () => {
  it('shows category, words without the tokens the chips repeat, chips and dates', () => {
    render(<LineRow line={line(0)} raw={rawLine(NOTE_READ, line(0))} />);
    expect(screen.getByText('[decision]')).toBeInTheDocument();
    expect(screen.getByText('The refund window is 30 days')).toBeInTheDocument();
    expect(screen.queryByText(/by:ada/)).not.toBeInTheDocument();
    expect(screen.getByText('stated')).toBeInTheDocument();
    expect(screen.getByText('written 2026-11-02')).toBeInTheDocument();
    expect(screen.getByText('observed 2026-11-01')).toBeInTheDocument();
    expect(screen.getByText('superseded')).toBeInTheDocument();
    expect(screen.getByText('1 source')).toBeInTheDocument();
  });

  it('keeps code anchors as plain text and marks drift', () => {
    render(<LineRow line={line(1)} raw={rawLine(NOTE_READ, line(1))} />);
    expect(screen.getByText(ANCHOR)).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(screen.getByText('Code anchor changed')).toBeInTheDocument();
    expect(screen.getByText('AI')).toBeInTheDocument();
  });

  it('does not mark a line replaced on a day before its replacement', () => {
    const raw = rawLine(NOTE_READ, line(0));
    const { rerender } = render(<LineRow line={line(0)} raw={raw} asOf="2026-11-10" />);
    expect(screen.queryByText('superseded')).not.toBeInTheDocument();
    expect(screen.getByText('The refund window is 30 days')).not.toHaveClass('line-through');
    rerender(<LineRow line={line(0)} raw={raw} asOf="2026-11-28" />);
    expect(screen.getByText('superseded')).toBeInTheDocument();
  });

  it('says when the text of a line was not read', () => {
    render(<LineRow line={line(0)} raw={undefined} />);
    expect(screen.getByText('The text of this line was not read.')).toBeInTheDocument();
  });

  it('marks a defect and what a replacement replaces', () => {
    const { rerender } = render(<LineRow line={line(3)} raw={rawLine(NOTE_READ, line(3))} />);
    expect(screen.getByText('defect')).toBeInTheDocument();
    expect(screen.getByText('no provenance tag')).toBeInTheDocument();
    rerender(<LineRow line={line(2)} raw={rawLine(NOTE_READ, line(2))} />);
    expect(screen.getByText('replaces #d7e2abc9b87a')).toBeInTheDocument();
  });
});

/** Answers for the lineage of LINES: evidence, citing lines, the chain reads. */
function lineageClient(
  options: { evidence?: Link[]; citedBy?: Link[]; failEvidence?: boolean } = {},
) {
  return scriptedClient((tool, args) => {
    if (tool === 'links') {
      if (args['kind'] && (args['kind'] as string[]).includes('evidence')) {
        if (options.failEvidence)
          return new ApiError(409, 'not_indexed', 'The index is not ready.');
        return { more: false, edges: options.evidence ?? [] };
      }
      return { more: false, edges: options.citedBy ?? [] };
    }
    if (tool === 'read') return NOTE_READ;
    throw new Error(`unexpected ${tool}`);
  });
}

describe('the lineage panel (spec 8.3)', () => {
  it('has the six sections, headed as the spec names them', async () => {
    render(
      withSession(
        <LineagePanel line={line(0)} raw={rawLine(NOTE_READ, line(0))} />,
        lineageClient(),
      ),
    );
    for (const name of [
      'Author',
      'Evidence',
      'Time',
      'Replacement',
      'Cited by',
      'Served to the session',
    ]) {
      expect(screen.getByRole('heading', { name })).toBeInTheDocument();
    }
    await screen.findByText('No line you can read points at this one.');
  });

  it('shows the full author chain with owners, model and harness and their trust', () => {
    render(
      withSession(
        <LineagePanel line={line(1)} raw={rawLine(NOTE_READ, line(1))} />,
        lineageClient(),
      ),
    );
    const author = screen.getByRole('region', { name: 'Author' });
    expect(within(author).getByText('person:ada')).toBeInTheDocument();
    expect(within(author).getByText('agent:cursor-ada')).toBeInTheDocument();
    expect(within(author).getByText('owned by ada')).toBeInTheDocument();
    expect(within(author).getByText('example/model-1')).toBeInTheDocument();
    expect(within(author).getByText('client-reported')).toBeInTheDocument();
    expect(within(author).getByText('configured')).toBeInTheDocument();
    expect(within(author).getByText('credential')).toBeInTheDocument();
    expect(within(author).getByText('5e6f7a8b')).toBeInTheDocument();
    expect(within(author).getByText('An author record names who wrote it.')).toBeInTheDocument();
    expect(originOf(author)).toMatch(/^record/);
  });

  it('says when no author record names the writer', () => {
    render(withSession(<LineagePanel line={line(3)} raw={undefined} />, lineageClient()));
    const author = screen.getByRole('region', { name: 'Author' });
    expect(originOf(author)).toMatch(/^implicit/);
    expect(
      within(author).getByText('No author record: taken from the stamp or the note.'),
    ).toBeInTheDocument();
  });

  it('keeps the day shown on every inspector link it builds', async () => {
    const seen = noteLoc(3, 'aaaaaaaaaaaa', 'team/platform', 'sources/pricing-review.md');
    const client = lineageClient({
      evidence: [
        evidenceEdge(line(1).loc, seen),
        {
          kind: 'evidence',
          from: line(1).loc,
          to: { repo: 'example.test/acme/payments', path: 'src/refund.rs', commit: COMMIT },
          depth: 1,
        },
      ],
    });
    render(
      withSession(
        <LineagePanel line={line(1)} raw={rawLine(NOTE_READ, line(1))} asOf="2026-11-15" />,
        client,
      ),
    );
    const evidence = screen.getByRole('region', { name: 'Evidence' });
    const read = await screen.findByRole('list', { name: 'Served to the session' });
    expect(within(read).getByRole('link', { name: 'pricing-review' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=sources%2Fpricing-review.md&line=aaaaaaaaaaaa&as_of=2026-11-15',
    );
    expect(within(read).getByRole('link', { name: 'src/refund.rs' }).getAttribute('href')).toMatch(
      /&as_of=2026-11-15$/,
    );
    expect(
      within(evidence)
        .getByRole('link', {
          name: 'example.test/acme/payments/src/refund.rs#RefundService.check_window',
        })
        .getAttribute('href'),
    ).toMatch(/&as_of=2026-11-15$/);
  });

  it('says a local identity is applied, not proved', () => {
    render(
      withSession(
        <LineagePanel line={line(0)} raw={rawLine(NOTE_READ, line(0))} />,
        lineageClient(),
      ),
    );
    expect(screen.getByText(/applied this identity; it did not prove it/)).toBeInTheDocument();
  });

  it('lists sources, code anchors as links with drift, and counts only the visible read-set', async () => {
    const seen = noteLoc(3, 'aaaaaaaaaaaa', 'team/platform', 'sources/pricing-review.md');
    const other = noteLoc(5, 'bbbbbbbbbbbb', 'org', 'projects/payments.md');
    const client = lineageClient({
      evidence: [
        evidenceEdge(line(1).loc, seen),
        evidenceEdge(line(1).loc, other),
        {
          kind: 'evidence',
          from: line(1).loc,
          to: { repo: 'example.test/acme/payments', path: 'src/refund.rs', commit: COMMIT },
          depth: 1,
        },
      ],
    });
    render(withSession(<LineagePanel line={line(1)} raw={rawLine(NOTE_READ, line(1))} />, client));
    const evidence = screen.getByRole('region', { name: 'Evidence' });
    const anchor = within(evidence).getByRole('link', {
      name: 'example.test/acme/payments/src/refund.rs#RefundService.check_window',
    });
    expect(anchor).toHaveAttribute('href', `/inspect?anchor=${encodeURIComponent(ANCHOR)}`);
    expect(evidence.querySelector('[data-drift]')).toHaveTextContent('Code anchor changed');
    expect(within(evidence).getByText('basis symbol')).toBeInTheDocument();
    // What was served is counted and listed apart from the evidence.
    const served = screen.getByRole('region', { name: 'Served to the session' });
    expect(await within(served).findByText('3')).toBeInTheDocument();
    const read = within(served).getByRole('list', { name: 'Served to the session' });
    expect(within(evidence).queryByText('pricing-review')).not.toBeInTheDocument();
    expect(within(read).getByRole('link', { name: 'pricing-review' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=sources%2Fpricing-review.md&line=aaaaaaaaaaaa',
    );
    expect(within(read).getByRole('link', { name: 'src/refund.rs' })).toBeInTheDocument();
    expect(client.calls).toContainEqual({
      tool: 'links',
      args: {
        note: NOTE,
        vault: VAULT,
        line_id: '7eb7bae91f7a',
        kind: ['evidence'],
        direction: 'out',
        limit: 50,
        verbosity: 'concise',
      },
    });
  });

  it('says nothing about read-set entries it was not given', async () => {
    render(
      withSession(
        <LineagePanel line={line(0)} raw={rawLine(NOTE_READ, line(0))} />,
        lineageClient(),
      ),
    );
    const served = screen.getByRole('region', { name: 'Served to the session' });
    expect(await within(served).findByText('0')).toBeInTheDocument();
    expect(
      within(served).getByText(
        'Nothing you can read was served to the writer’s session before this line.',
      ),
    ).toBeInTheDocument();
  });

  it('flags a line with no evidence', async () => {
    render(
      withSession(
        <LineagePanel line={line(3)} raw={rawLine(NOTE_READ, line(3))} />,
        lineageClient(),
      ),
    );
    expect(screen.getByText(/cites no source and no code/)).toBeInTheDocument();
    // No record is not a count of none.
    expect(await screen.findByText(/^No write was recorded for this line/)).toBeInTheDocument();
    const served = screen.getByRole('region', { name: 'Served to the session' });
    expect(within(served).queryByText('0')).not.toBeInTheDocument();
  });

  it('shows the error of a failed evidence call, and retries it', async () => {
    const user = userEvent.setup();
    const client = lineageClient({ failEvidence: true });
    render(withSession(<LineagePanel line={line(0)} raw={rawLine(NOTE_READ, line(0))} />, client));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The index is not ready.');
    expect(alert).toHaveTextContent('not_indexed');
    const before = client.calls.length;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    await waitFor(() => {
      expect(client.calls.length).toBeGreaterThan(before);
    });
  });

  it('shows the time of a line: observed, effective and valid', () => {
    const raw =
      '- [status] @effective[2026-06-10,2026-07-27) Quotes were cached #stated (2026-07-27)';
    render(
      withSession(
        <LineagePanel
          line={{ ...line(0), valid: { from: '2026-06-10', to: '2026-07-27' } }}
          raw={raw}
        />,
        lineageClient(),
      ),
    );
    const time = screen.getByRole('region', { name: 'Time' });
    expect(within(time).getByText('Takes effect').nextElementSibling).toHaveTextContent(
      /^2026-06-10 until 2026-07-27$/,
    );
    // The end is the line's own, and a newer line replaces it: that can come sooner.
    expect(within(time).getByText('Current').nextElementSibling).toHaveTextContent(
      /^2026-06-10 until 2026-07-27 at the latest: a newer line replaces it$/,
    );
    expect(within(time).getByText('2026-11-01')).toBeInTheDocument();
  });

  it('walks the replacement chain oldest first, each step a link', async () => {
    render(
      withSession(
        <LineagePanel line={line(0)} raw={rawLine(NOTE_READ, line(0))} />,
        lineageClient(),
      ),
    );
    const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
    await waitFor(() => {
      expect(within(chain).getAllByRole('listitem')).toHaveLength(2);
    });
    const [first, second] = within(chain).getAllByRole('listitem');
    expect(first).toHaveTextContent('The refund window is 30 days');
    expect(first).toHaveTextContent('this line');
    expect(first).toHaveTextContent('Current 2026-11-01 until 2026-11-28');
    // Named by its words, not its id, and by who wrote it.
    expect(second).not.toHaveTextContent('a1b2c3d4e5f6');
    expect(second).toHaveTextContent('human ada');
    expect(
      within(second as HTMLElement).getByRole('link', { name: /^The window becomes 45 days/ }),
    ).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=decisions%2Frefund-window.md&line=a1b2c3d4e5f6',
    );
  });

  it('walks back from a replacement to what it replaced', async () => {
    render(
      withSession(
        <LineagePanel line={line(2)} raw={rawLine(NOTE_READ, line(2))} />,
        lineageClient(),
      ),
    );
    const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
    await waitFor(() => {
      expect(within(chain).getAllByRole('listitem')).toHaveLength(2);
    });
    const [first, second] = within(chain).getAllByRole('listitem');
    expect(
      within(first as HTMLElement).getByRole('link', { name: 'The refund window is 30 days' }),
    ).toHaveAttribute('href', expect.stringMatching(/&line=d7e2abc9b87a$/));
    expect(second).toHaveTextContent('this line');
  });

  it('says when a pointer in the chain does not resolve', async () => {
    const broken = obsLine({
      loc: noteLoc(10, 'a1b2c3d4e5f6'),
      category: 'supersedes',
      pointers: [
        { type: 'supersedes', target: 'Gone note', line_id: 'cccccccccccc', resolved: false },
      ],
    });
    render(withSession(<LineagePanel line={broken} raw={undefined} />, lineageClient()));
    const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
    expect(await within(chain).findByText('not found here')).toBeInTheDocument();
    expect(chain).toHaveTextContent('A line of Gone note');
  });

  it('loads at most 20 steps of a long chain, then offers more', async () => {
    const user = userEvent.setup();
    // A line superseded by 25 lines in turn, each read from its own span.
    const id = (n: number) => n.toString(16).padStart(12, '0');
    const step = (n: number) =>
      obsLine({
        loc: noteLoc(100 + n, id(n)),
        superseded_by: n < 25 ? [noteLoc(101 + n, id(n + 1))] : [],
      });
    const client = scriptedClient((tool, args) => {
      if (tool === 'links') return { more: false, edges: [] };
      const lines = args['lines'] as [number, number];
      const n = lines[0] - 100;
      const read: ReadResult = {
        loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM, lines },
        text: `- [fact] Step ${String(n)} #stated\n`,
        truncated: false,
        lines: [step(n)],
      };
      return read;
    });
    render(withSession(<LineagePanel line={step(0)} raw="- [fact] Step 0 #stated" />, client));
    const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
    await waitFor(() => {
      expect(within(chain).getAllByRole('listitem')).toHaveLength(CHAIN_PAGE + 1);
    });
    await user.click(screen.getByRole('button', { name: 'Load more of the chain' }));
    await waitFor(() => {
      expect(within(chain).getAllByRole('listitem')).toHaveLength(26);
    });
    expect(
      screen.queryByRole('button', { name: 'Load more of the chain' }),
    ).not.toBeInTheDocument();
  });

  it('lists the lines that cite this one, with how they relate', async () => {
    const from: NoteLoc = noteLoc(20, 'dddddddddddd', 'org', 'reviews/q4.md');
    const citing: Link = {
      kind: 'relation',
      name: 'endorses',
      from,
      to: line(1).loc,
      depth: 1,
      by: { actor: 'person:ben', kind: 'human' },
      text: '- [endorsed] Checked [[Refund window#^7eb7bae91f7a]] #stated (by:ben 2026-12-01) (2026-12-01)',
    };
    const client = lineageClient({ citedBy: [citing] });
    render(withSession(<LineagePanel line={line(1)} raw={rawLine(NOTE_READ, line(1))} />, client));
    const cited = screen.getByRole('region', { name: 'Cited by' });
    expect(await within(cited).findByText('endorses')).toBeInTheDocument();
    expect(within(cited).getByRole('link', { name: /q4/ })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=reviews%2Fq4.md&line=dddddddddddd',
    );
    expect(within(cited).getByText('ben')).toBeInTheDocument();
    expect(client.calls).toContainEqual({
      tool: 'links',
      args: {
        note: NOTE,
        vault: VAULT,
        line_id: '7eb7bae91f7a',
        kind: ['relation'],
        direction: 'in',
        limit: 20,
        verbosity: 'detailed',
      },
    });
  });

  it('follows the cursor when more citing lines exist', async () => {
    const user = userEvent.setup();
    const edge = (n: number): Link => ({
      kind: 'relation',
      name: 'mentions',
      from: noteLoc(n, n.toString(16).padStart(12, '0'), 'org', `n${String(n)}.md`),
      to: line(0).loc,
      depth: 1,
    });
    const client = scriptedClient((tool, args) => {
      if (tool === 'read') return NOTE_READ;
      if ((args['kind'] as string[]).includes('evidence')) return { more: false, edges: [] };
      return args['cursor'] === 'next'
        ? { more: false, edges: [edge(2)] }
        : { more: true, cursor: 'next', edges: [edge(1)] };
    });
    render(withSession(<LineagePanel line={line(0)} raw={undefined} />, client));
    await user.click(await screen.findByRole('button', { name: 'Show more citing lines' }));
    expect(await screen.findByRole('link', { name: /^n2/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /^n1/ })).toBeInTheDocument();
  });
});

describe('the lineage, read the way the server answers', () => {
  it('says where in a source a citation points, and that a missing source is unavailable', () => {
    const cited = obsLine({
      loc: noteLoc(8, 'd7e2abc9b87a'),
      sources: [
        { target: 'Handbook', at: 'p.41', resolved: true },
        { target: 'Thread', at: 'm4', resolved: false },
      ],
    });
    render(withSession(<LineagePanel line={cited} raw={undefined} />, lineageClient()));
    const sources = screen.getByRole('list', { name: 'Sources' });
    const [handbook, thread] = within(sources).getAllByRole('listitem');
    if (!handbook || !thread) throw new Error('two sources');
    expect(handbook).toHaveTextContent(/Handbook\s*page 41/);
    expect(within(handbook).getByRole('link', { name: 'Open source Handbook' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=Handbook',
    );
    expect(thread).toHaveTextContent(/Thread\s*message 4/);
    expect(thread).toHaveTextContent('Source unavailable');
    expect(within(thread).queryByRole('link')).not.toBeInTheDocument();
  });

  it('looks for a pointed-at line only in the pointing note’s vault, span by span', async () => {
    const pointing = obsLine({
      loc: noteLoc(30, 'ffffffffffff', 'org', 'later.md'),
      pointers: [
        { type: 'supersedes', target: 'Long note', line_id: 'aaaaaaaaaaaa', resolved: true },
      ],
    });
    const target = obsLine({ loc: noteLoc(450, 'aaaaaaaaaaaa', 'org', 'long.md') });
    const client = scriptedClient((tool, args) => {
      if (tool === 'links') return { more: false, edges: [] };
      return args['lines']
        ? {
            loc: { vault: 'org', note: 'long.md', checksum: CHECKSUM, lines: [401, 450] },
            text: `${'x\n'.repeat(49)}- [fact] Found it #stated\n`,
            truncated: false,
            lines: [target],
          }
        : {
            loc: { vault: 'org', note: 'long.md', checksum: CHECKSUM, lines: [1, 400] },
            text: 'x\n'.repeat(400),
            truncated: true,
            next: [401, 450],
            lines: [],
          };
    });
    render(withSession(<LineagePanel line={pointing} raw={undefined} />, client));
    const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
    expect(await within(chain).findByText('Found it')).toBeInTheDocument();
    const reads = client.calls.filter((c) => c.tool === 'read').map((c) => c.args);
    expect(reads).toEqual([
      { note: 'Long note', vault: 'org', verbosity: 'detailed' },
      { note: 'Long note', vault: 'org', verbosity: 'detailed', lines: [401, 450] },
    ]);
  });

  it('tells a read that failed from a pointer that does not resolve, and tries again', async () => {
    const user = userEvent.setup();
    let fail = true;
    const client = scriptedClient((tool) => {
      if (tool === 'links') return { more: false, edges: [] };
      if (fail) return new ApiError(503, 'internal', 'The server is busy.');
      return NOTE_READ;
    });
    render(withSession(<LineagePanel line={line(2)} raw={undefined} />, client));
    const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
    expect(await within(chain).findByText('could not be read')).toBeInTheDocument();
    const alert = within(chain).getByRole('alert');
    expect(alert).toHaveTextContent('The server is busy.');
    expect(alert).toHaveTextContent('internal');
    expect(within(chain).queryByText('not found here')).not.toBeInTheDocument();
    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(await within(chain).findByText('The refund window is 30 days')).toBeInTheDocument();
  });

  it('reads a long note to its end for a pointed-at line, past any count of spans', async () => {
    const pointing = obsLine({
      loc: noteLoc(30, 'ffffffffffff', 'org', 'later.md'),
      pointers: [
        { type: 'supersedes', target: 'Huge note', line_id: 'aaaaaaaaaaaa', resolved: true },
      ],
    });
    const SPANS = 15;
    const target = obsLine({ loc: noteLoc(SPANS * 10, 'aaaaaaaaaaaa', 'org', 'huge.md') });
    const client = scriptedClient((tool, args) => {
      if (tool === 'links') return { more: false, edges: [] };
      const from = (args['lines'] as [number, number] | undefined)?.[0] ?? 1;
      const last = from + 9 >= SPANS * 10;
      return {
        loc: { vault: 'org', note: 'huge.md', checksum: CHECKSUM, lines: [from, from + 9] },
        text: `${'x\n'.repeat(9)}${last ? '- [fact] At the end #stated' : 'x'}\n`,
        truncated: !last,
        ...(last ? {} : { next: [from + 10, from + 19] }),
        lines: last ? [target] : [],
      };
    });
    render(withSession(<LineagePanel line={pointing} raw={undefined} />, client));
    const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
    expect(await within(chain).findByText('At the end')).toBeInTheDocument();
    expect(within(chain).queryByText('not found here')).not.toBeInTheDocument();
    expect(client.calls.filter((c) => c.tool === 'read')).toHaveLength(SPANS);
  });

  it('offers the server’s candidates when a pointer names more than one note', async () => {
    const pointing = obsLine({
      loc: noteLoc(30, 'ffffffffffff', 'org', 'later.md'),
      pointers: [
        { type: 'supersedes', target: 'Pricing', line_id: 'aaaaaaaaaaaa', resolved: true },
      ],
    });
    const client = scriptedClient((tool) => {
      if (tool === 'links') return { more: false, edges: [] };
      return new ApiError(409, 'ambiguous', 'Two notes are named Pricing.', {
        error: {
          code: 'ambiguous',
          message: 'Two notes are named Pricing.',
          candidates: [
            { vault: 'org', note: 'a/pricing.md', checksum: CHECKSUM },
            { vault: 'org', note: 'b/pricing.md', checksum: CHECKSUM },
          ],
        },
      });
    });
    render(withSession(<LineagePanel line={pointing} raw={undefined} />, client));
    const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
    expect(await within(chain).findByText('names more than one note')).toBeInTheDocument();
    expect(within(chain).queryByText('not found here')).not.toBeInTheDocument();
    expect(within(chain).getByRole('alert')).toHaveTextContent('ambiguous');
    const picks = within(chain).getByRole('list', { name: 'Notes with this title' });
    expect(within(picks).getByRole('link', { name: 'b/pricing.md' })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=b%2Fpricing.md',
    );
  });

  it('shows a 429 on a lineage read calmly, with Try again after Retry-After', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      let fail = true;
      const client = scriptedClient((tool) => {
        if (tool === 'links') return { more: false, edges: [] };
        if (fail) return new ApiError(429, 'refused', 'Slow down.', undefined, undefined, 2);
        return NOTE_READ;
      });
      render(withSession(<LineagePanel line={line(2)} raw={undefined} />, client));
      const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
      const alert = await within(chain).findByRole('alert');
      expect(alert).toHaveTextContent('The server asked to slow down');
      expect(alert.closest('.border-danger')).toBeNull();
      const retry = within(alert).getByRole('button', { name: 'Try again' });
      expect(retry).toHaveAttribute('aria-disabled', 'true');
      fail = false;
      const before = client.calls.length;
      await user.click(retry);
      expect(client.calls.length).toBe(before);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000);
      });
      await user.click(retry);
      expect(await within(chain).findByText('The refund window is 30 days')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('keeps the lines it has when a later page fails, and asks for that page again', async () => {
    const user = userEvent.setup();
    const edge = (n: number): Link => ({
      kind: 'relation',
      name: 'mentions',
      from: noteLoc(n, n.toString(16).padStart(12, '0'), 'org', `n${String(n)}.md`),
      to: line(0).loc,
      depth: 1,
    });
    let fail = true;
    const client = scriptedClient((tool, args) => {
      if (tool === 'read') return NOTE_READ;
      if ((args['kind'] as string[]).includes('evidence')) return { more: false, edges: [] };
      if (args['cursor']) {
        if (fail) return new ApiError(503, 'internal', 'The server is busy.');
        return { more: false, edges: [edge(2)] };
      }
      return { more: true, cursor: 'next', edges: [edge(1)] };
    });
    render(withSession(<LineagePanel line={line(0)} raw={undefined} />, client));
    await user.click(await screen.findByRole('button', { name: 'Show more citing lines' }));
    const cited = screen.getByRole('region', { name: 'Cited by' });
    const alert = await within(cited).findByRole('alert');
    expect(alert).toHaveTextContent('The server is busy.');
    expect(within(cited).getByRole('link', { name: /^n1/ })).toBeInTheDocument();
    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(await within(cited).findByRole('link', { name: /^n2/ })).toBeInTheDocument();
    expect(within(cited).getByRole('link', { name: /^n1/ })).toBeInTheDocument();
    expect(within(cited).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('starts a list again from its first page when its cursor expires, and says so', async () => {
    const user = userEvent.setup();
    const edge = (n: number): Link => ({
      kind: 'relation',
      name: 'mentions',
      from: noteLoc(n, n.toString(16).padStart(12, '0'), 'org', `n${String(n)}.md`),
      to: line(0).loc,
      depth: 1,
    });
    let expired = true;
    const client = scriptedClient((tool, args) => {
      if (tool === 'read') return NOTE_READ;
      if ((args['kind'] as string[]).includes('evidence')) return { more: false, edges: [] };
      if (args['cursor']) {
        if (expired) {
          expired = false;
          return new ApiError(410, 'cursor_expired', 'The cursor expired.');
        }
        return { more: false, edges: [edge(2)] };
      }
      return { more: true, cursor: 'next', edges: [edge(1)] };
    });
    render(withSession(<LineagePanel line={line(0)} raw={undefined} />, client));
    await user.click(await screen.findByRole('button', { name: 'Show more citing lines' }));
    const restarted = await screen.findByText(/started again from the first page/);
    expect(restarted).toHaveAttribute('role', 'status');
    expect(screen.getByRole('link', { name: /^n1/ })).toBeInTheDocument();
    const cursors = client.calls
      .filter((c) => c.tool === 'links' && c.args['direction'] === 'in')
      .map((c) => c.args['cursor']);
    expect(cursors).toEqual([undefined, 'next', undefined]);
  });
});

describe('the code reader (spec 8.2, 13.15)', () => {
  const SPAN: ReadResult = {
    loc: {
      repo: 'example.test/acme/payments',
      path: 'src/refund.rs',
      commit: COMMIT,
      lines: [40, 42],
    },
    text: 'pub fn check_window(days: u32) -> bool {\n    days <= 30\n}\n',
    truncated: false,
    cited_by: [noteLoc(9, '7eb7bae91f7a')],
  };

  it('shows path, commit, numbered lines and the notes that cite the span', async () => {
    const client = scriptedClient((_tool, args) => (args['anchor'] ? SPAN : NOTE_READ));
    render(withSession(<CodeReader anchor={ANCHOR} />, client));
    expect(screen.getByRole('status')).toHaveTextContent('Reading the span');
    expect(await screen.findByRole('heading', { name: 'src/refund.rs' })).toBeInTheDocument();
    expect(screen.getByText(COMMIT.slice(0, 10))).toBeInTheDocument();
    const table = screen.getByRole('table');
    expect(within(table).getByRole('rowheader', { name: '41' })).toBeInTheDocument();
    expect(within(table).getByText('days <= 30', { exact: false })).toBeInTheDocument();
    // Named by its title, as the server names the note.
    expect(await screen.findByRole('link', { name: 'Refund window' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=decisions%2Frefund-window.md&line=7eb7bae91f7a',
    );
    expect(await screen.findByText('inferred')).toBeInTheDocument();
    expect(client.calls[0]).toEqual({
      tool: 'read',
      args: { anchor: ANCHOR, verbosity: 'detailed' },
    });
  });

  it('keeps the day shown on the links to citing lines', async () => {
    const many = Array.from({ length: 13 }, (_, i) =>
      noteLoc(9, '7eb7bae91f7a', 'team/platform', `n${String(i)}.md`),
    );
    const client = scriptedClient((_tool, args) =>
      args['anchor'] ? { ...SPAN, cited_by: many } : NOTE_READ,
    );
    render(withSession(<CodeReader anchor={ANCHOR} asOf="2026-11-15" />, client));
    expect(await screen.findByRole('link', { name: 'n0' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=n0.md&line=7eb7bae91f7a&as_of=2026-11-15',
    );
    expect(screen.getByRole('link', { name: 'n12.md' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=n12.md&line=7eb7bae91f7a&as_of=2026-11-15',
    );
  });

  it('names a citing note from its first lines and reads a later line from its span', async () => {
    const far = noteLoc(450, '7eb7bae91f7a');
    const target = obsLine({ loc: far, provenance: 'hunch' });
    const client = scriptedClient((_tool, args) => {
      if (args['anchor']) return { ...SPAN, cited_by: [far] };
      return args['lines']
        ? {
            loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM, lines: [450, 450] },
            text: '- [fact] Far down #hunch\n',
            truncated: false,
            lines: [target],
          }
        : {
            loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM, lines: [1, 400] },
            text: 'intro\n## Far note\n',
            truncated: true,
            next: [401, 800],
            lines: [],
          };
    });
    render(withSession(<CodeReader anchor={ANCHOR} />, client));
    expect(await screen.findByText('Far down')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Far note' })).toBeInTheDocument();
    expect(screen.getByText('hunch')).toBeInTheDocument();
    expect(client.calls.map((c) => c.args['lines'])).toEqual([undefined, undefined, [450, 450]]);
  });

  it('reads a citing line with no span, and shows a citing read that fails', async () => {
    const user = userEvent.setup();
    const noSpan: NoteLoc = { ...noteLoc(9, '7eb7bae91f7a') };
    delete noSpan.lines;
    const failing = noteLoc(4, 'bbbbbbbbbbbb', 'org', 'other.md');
    let fail = true;
    const client = scriptedClient((_tool, args) => {
      if (args['anchor']) return { ...SPAN, cited_by: [noSpan, failing] };
      if (args['vault'] === 'org') {
        return fail
          ? new ApiError(503, 'internal', 'The server is busy.')
          : { ...NOTE_READ, loc: { ...NOTE_READ.loc, vault: 'org', note: 'other.md' }, lines: [] };
      }
      return NOTE_READ;
    });
    render(withSession(<CodeReader anchor={ANCHOR} />, client));
    expect(await screen.findByText('inferred')).toBeInTheDocument();
    expect(client.calls).toContainEqual({
      tool: 'read',
      args: { note: NOTE, vault: VAULT, verbosity: 'detailed' },
    });
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The server is busy.');
    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(
      await screen.findByText('This line is not in what was read of the note.'),
    ).toBeInTheDocument();
  });

  it('shows nothing of the last span while another anchor loads', async () => {
    let answer: (value: ReadResult) => void = () => undefined;
    const client = scriptedClient((_tool, args) =>
      args['anchor'] === ANCHOR ? SPAN : new Promise<ReadResult>((resolve) => (answer = resolve)),
    );
    const { rerender } = render(withSession(<CodeReader anchor={ANCHOR} />, client));
    expect(await screen.findByRole('rowheader', { name: '41' })).toBeInTheDocument();
    const other = `code://example.test/acme/payments/src/other.rs@${COMMIT}`;
    rerender(withSession(<CodeReader anchor={other} />, client));
    expect(screen.queryByRole('rowheader', { name: '41' })).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Reading the span');
    answer({ ...SPAN, loc: { ...SPAN.loc, path: 'src/other.rs' }, cited_by: [] });
    expect(await screen.findByRole('heading', { name: 'src/other.rs' })).toBeInTheDocument();
  });

  it('says when no note cites the span', async () => {
    const client = scriptedClient(() => ({ ...SPAN, cited_by: [] }));
    render(withSession(<CodeReader anchor={ANCHOR} />, client));
    expect(await screen.findByText('This span has no citing notes.')).toBeInTheDocument();
  });

  it('shows the server error, and reads the next span of a long one', async () => {
    const user = userEvent.setup();
    let fail = true;
    const client = scriptedClient((_tool, args) => {
      if (fail) {
        fail = false;
        return new ApiError(404, 'not_found', 'no such repository');
      }
      return args['lines']
        ? { ...SPAN, loc: { ...SPAN.loc, lines: [43, 44] }, text: 'a\nb\n', cited_by: [] }
        : { ...SPAN, truncated: true, next: [43, 44] };
    });
    render(withSession(<CodeReader anchor={ANCHOR} />, client));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('no such repository');
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    await user.click(await screen.findByRole('button', { name: 'Read lines 43–44' }));
    expect(await screen.findByRole('rowheader', { name: '44' })).toBeInTheDocument();
  });
});
