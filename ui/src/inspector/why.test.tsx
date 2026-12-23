// The Why panel (issue 373): a person's statement, an assistant's inference, a replaced
// fact and an unavailable source, each in plain language; what a line cites apart from
// what was served to the writer's session; ids only on demand; and no reasons given.

import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { Link, ObsLine } from '../api/generated';
import { rawLine } from '../provenance';
import {
  ADA,
  ANCHOR,
  COMMIT,
  LINES,
  NOTE_READ,
  VAULT,
  evidenceEdge,
  noteLoc,
  obsLine,
  scriptedClient,
  withSession,
} from '../provenance/testing';
import { WhyPanel } from './WhyPanel';

function fixture(i: number): ObsLine {
  const line = LINES[i];
  if (!line) throw new Error(`no line ${String(i)}`);
  return line;
}

const SOURCE = noteLoc(1, 'aaaaaaaaaaaa', VAULT, 'sources/pricing-review-2026-11-28.md');
const src = (from: ObsLine, to = SOURCE): Link => ({
  kind: 'relation',
  name: 'src',
  from: from.loc,
  to,
  depth: 1,
});

function show(
  line: ObsLine,
  options: {
    served?: Link[];
    cited?: Link[] | ApiError;
    asOf?: string;
    viewer?: string;
  } = {},
) {
  const client = scriptedClient((tool, args) => {
    if (tool === 'read') return NOTE_READ;
    if ((args['kind'] as string[]).includes('evidence')) {
      return { more: false, edges: options.served ?? [] };
    }
    if (args['direction'] === 'in') return { more: false, edges: [] };
    if (options.cited instanceof ApiError) return options.cited;
    return { more: false, edges: options.cited ?? [] };
  });
  const { container } = render(
    withSession(
      <WhyPanel
        line={line}
        raw={rawLine(NOTE_READ, line)}
        asOf={options.asOf}
        viewer={options.viewer}
      />,
      client,
    ),
  );
  return container;
}

/** The panel's text with every closed disclosure left out: what a reader sees first. */
function visibleText(container: HTMLElement): string {
  const copy = container.cloneNode(true) as HTMLElement;
  for (const details of copy.querySelectorAll('details:not([open])')) details.remove();
  return copy.textContent;
}

describe('the Why panel', () => {
  it('shows a person’s statement as theirs, with the exact words and when it is current', async () => {
    show(fixture(2), { viewer: 'person:ada', cited: [src(fixture(2))] });
    expect(screen.getByRole('heading', { level: 2, name: 'You stated this' })).toBeInTheDocument();
    expect(screen.getByRole('blockquote')).toHaveTextContent(
      'The window becomes 45 days, replacing [[Refund window#^d7e2abc9b87a]]',
    );
    expect(screen.getByText(/^Current since 2026-11-28\.$/)).toBeInTheDocument();
    const author = screen.getByRole('region', { name: 'Author' });
    expect(author).toHaveTextContent('ada, a person');
    expect(within(author).queryByText('Acting for')).not.toBeInTheDocument();
    await screen.findByText('No line you can read points at this one.');
  });

  it('shows an inference as the assistant’s, and the person only as the one it acted for', async () => {
    show(fixture(1), { viewer: 'person:ada' });
    expect(
      screen.getByRole('heading', { level: 2, name: 'cursor-ada, an AI assistant, inferred this' }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/marked it as worked out, not stated\. You did not write it\.$/),
    ).toBeInTheDocument();
    const author = screen.getByRole('region', { name: 'Author' });
    expect(within(author).getByText('Acting for').nextElementSibling).toHaveTextContent('you');
    expect(screen.getByText('This code has changed since the version cited.')).toBeInTheDocument();
    await screen.findByText('No line you can read points at this one.');
  });

  it('says a replaced fact is replaced, when, and by which line', async () => {
    show(fixture(0));
    const note = screen.getByText(/^Replaced on 2026-11-28\./);
    expect(note).toHaveTextContent('It was current from 2026-11-01 until then.');
    expect(
      within(note).getByRole('link', { name: 'Open the line that replaced it' }),
    ).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=decisions%2Frefund-window.md&line=a1b2c3d4e5f6',
    );
    const chain = await screen.findByRole('list', { name: 'Replacement chain, oldest first' });
    expect(await within(chain).findByText(/The window becomes 45 days/)).toBeInTheDocument();
  });

  it('shows a line as current on a day before its replacement', async () => {
    show(fixture(0), { asOf: '2026-11-15' });
    expect(
      screen.getByText(
        'On 2026-11-15: Current since 2026-11-01. A newer line replaces it from 2026-11-28.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /that replaced it/ })).not.toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Open source Pricing review 2026-11-28' }),
    ).toHaveAttribute('href', expect.stringMatching(/&as_of=2026-11-15$/));
    await screen.findByText('No line you can read points at this one.');
  });

  it('says a source is unavailable, and offers nothing to open', async () => {
    const line = obsLine({
      loc: noteLoc(8, 'd7e2abc9b87a'),
      sources: [{ target: 'Lost minutes', at: 'm4', resolved: false }],
    });
    show(line);
    const sources = screen.getByRole('list', { name: 'Sources' });
    expect(sources).toHaveTextContent('Lost minutes');
    expect(sources).toHaveTextContent('Source unavailable');
    expect(sources).toHaveTextContent(
      'team/platform holds no note by this name, so the claim cannot be checked against it here.',
    );
    expect(within(sources).queryByRole('link')).not.toBeInTheDocument();
    await screen.findByText('No line you can read points at this one.');
  });

  it('opens a source at the path the server resolved, once it is known', async () => {
    show(fixture(2), { cited: [src(fixture(2))] });
    const link = screen.getByRole('link', { name: 'Open source Pricing review 2026-11-28' });
    // By its title until then, which the inspector looks up.
    expect(link).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=Pricing+review+2026-11-28',
    );
    await expect
      .poll(() => link.getAttribute('href'))
      .toBe('/inspect?vault=team%2Fplatform&note=sources%2Fpricing-review-2026-11-28.md');
  });

  it('keeps the title of each source when it cannot tell which path is whose', async () => {
    const line = {
      ...fixture(2),
      sources: [
        { target: 'One', resolved: true },
        { target: 'sources/two', resolved: true },
      ],
    };
    show(line, {
      cited: [
        src(line, noteLoc(1, 'aaaaaaaaaaaa', VAULT, 'sources/a.md')),
        src(line, noteLoc(1, 'bbbbbbbbbbbb', VAULT, 'sources/two.md')),
      ],
    });
    // The one cited by its path is certain; the other is left to the title lookup.
    const two = screen.getByRole('link', { name: 'Open source sources/two' });
    await expect.poll(() => two.getAttribute('href')).toMatch(/note=sources%2Ftwo\.md$/);
    expect(screen.getByRole('link', { name: 'Open source One' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fplatform&note=One',
    );
  });

  it('lists what was merely served apart from what is cited, and claims no use of it', async () => {
    const line = {
      ...fixture(1),
      sources: [{ target: 'Pricing review 2026-11-28', resolved: true }],
    };
    const other = noteLoc(5, 'bbbbbbbbbbbb', 'org', 'projects/payments.md');
    const code = {
      repo: 'example.test/acme/payments',
      path: 'src/refund.rs',
      symbol: 'RefundService.check_window',
      commit: COMMIT,
    };
    show(line, {
      cited: [src(line)],
      served: [
        evidenceEdge(line.loc, SOURCE),
        evidenceEdge(line.loc, other),
        // The very span the line anchors, and another file.
        { kind: 'evidence', from: line.loc, to: code, depth: 1 },
        {
          kind: 'evidence',
          from: line.loc,
          to: { repo: code.repo, path: 'src/ledger.rs', commit: COMMIT },
          depth: 1,
        },
      ],
    });
    const region = screen.getByRole('region', { name: 'Served to the session' });
    const served = await within(region).findByRole('list', { name: 'Served to the session' });
    expect(
      within(served)
        .getAllByRole('link')
        .map((a) => a.textContent),
    ).toEqual(['payments', 'src/ledger.rs']);
    expect(region).toHaveTextContent(
      'The server sent these to the writer’s session before the line was written. The line does not give them as evidence. Nothing records whether they were read or used.',
    );
    const evidence = screen.getByRole('region', { name: 'Evidence' });
    expect(evidence).toHaveTextContent('Pricing review 2026-11-28');
    expect(evidence).not.toHaveTextContent('src/ledger.rs');
    expect(within(evidence).queryByText('payments')).not.toBeInTheDocument();
    expect(evidence).toHaveTextContent(ANCHOR.slice('code://'.length, ANCHOR.indexOf('@')));
  });

  it('marks a served file whose other part the line cites, and knows a shortened commit', async () => {
    const file = { repo: 'example.test/acme/payments', path: 'src/refund.rs', commit: COMMIT };
    // Served with its lines too; the symbol is what the line cites.
    // A symbol is a part of the file, not the whole of it.
    const part = { ...file, symbol: 'RefundService' };
    const span = {
      ...file,
      symbol: 'RefundService.check_window',
      lines: [10, 20] as [number, number],
    };
    const line = {
      ...fixture(1),
      anchors: fixture(1).anchors.map((a) => ({
        ...a,
        anchor: a.anchor.replace(COMMIT, COMMIT.slice(0, 7)),
      })),
    };
    show(line, {
      served: [file, part, span].map((to) => ({ kind: 'evidence', from: line.loc, to, depth: 1 })),
    });
    const served = await screen.findByRole('list', { name: 'Served to the session' });
    expect(within(served).getAllByRole('listitem')).toHaveLength(2);
    expect(served).toHaveTextContent(/(.*the line cites this file, at another part or version){2}/);
    expect(screen.getByRole('region', { name: 'Served to the session' })).toHaveTextContent(
      'The line does not give them as evidence, except the files marked as cited.',
    );
  });

  it('does not say no source is cited beside one that is', async () => {
    show({
      ...fixture(1),
      sources: [{ target: 'Minutes', resolved: true }],
      unsourced: 'chat',
    });
    const evidence = screen.getByRole('region', { name: 'Evidence' });
    expect(evidence).toHaveTextContent('The line is marked as the owner’s own call: chat');
    expect(evidence).not.toHaveTextContent('No source is cited');
    await screen.findByText('No line you can read points at this one.');
  });

  it('tells a served symbol from a citation of its whole file', async () => {
    const file = { repo: 'example.test/acme/payments', path: 'src/refund.rs', commit: COMMIT };
    const line = {
      ...fixture(1),
      anchors: fixture(1).anchors.map((a) => ({ ...a, anchor: a.anchor.replace(/#[^@]*/, '') })),
    };
    show(line, {
      served: [
        { kind: 'evidence', from: line.loc, to: { ...file, symbol: 'RefundService' }, depth: 1 },
      ],
    });
    const served = await screen.findByRole('list', { name: 'Served to the session' });
    expect(served).toHaveTextContent('the line cites this file, at another part or version');
  });

  it('does not say what is uncited when the citations could not be read', async () => {
    const line = {
      ...fixture(1),
      sources: [{ target: 'Pricing review 2026-11-28', resolved: true }],
    };
    show(line, {
      cited: new ApiError(503, 'internal', 'The server is busy.'),
      served: [evidenceEdge(line.loc, SOURCE)],
    });
    const region = screen.getByRole('region', { name: 'Served to the session' });
    expect(await within(region).findByText(/could not be checked/)).toBeInTheDocument();
    expect(region).not.toHaveTextContent('The line does not give them as evidence');
    expect(within(region).getByRole('alert')).toHaveTextContent('The server is busy.');
  });

  it('gives no reasons, and names no tool, for a line with a long session behind it', async () => {
    const container = show(fixture(1), {
      served: [evidenceEdge(fixture(1).loc, SOURCE)],
    });
    await screen.findByRole('list', { name: 'Served to the session' });
    expect(container.textContent).not.toMatch(
      /\b(because|therefore|based on|led to|concluded|reason(ed|ing)?|searched|had read|tool calls?)\b/i,
    );
  });

  it('shows statement, provenance and dates first, and ids only on demand', async () => {
    const container = show(fixture(1));
    await screen.findByText('No line you can read points at this one.');
    const shown = visibleText(container);
    for (const id of ['7eb7bae91f7a', '5e6f7a8b', 'w-0002', 'sha256:', 'f'.repeat(10)]) {
      expect(shown).not.toContain(id);
    }
    // All there, in closed disclosures.
    const details = screen.getByText('Technical details').closest('details');
    expect(details).not.toHaveAttribute('open');
    expect(details).toHaveTextContent('7eb7bae91f7a');
    expect(details).toHaveTextContent('w-0002');
    // In order: who, the words, how it is known, when; then the sections.
    const order = [
      'inferred this',
      'Refunds go through',
      'marked it as worked out',
      'Current since 2026-11-20',
      'Written by',
      'Said or true on',
    ].map((text) => shown.indexOf(text));
    expect(order).not.toContain(-1);
    expect(order).toEqual([...order].sort((a, b) => a - b));
  });

  it('says the text was not read when it was not', async () => {
    const line = obsLine({ loc: noteLoc(99, 'cccccccccccc'), author: ADA });
    show(line);
    expect(screen.getByText('The text of this line was not read.')).toBeInTheDocument();
    await screen.findByText('No line you can read points at this one.');
  });
});
