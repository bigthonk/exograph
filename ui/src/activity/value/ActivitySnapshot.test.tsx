import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { fakeApi, signedIn } from '../../compose/testing';
import ActivityPage from '../ActivityPage';
import answers from './captured.json';

const path = '/activity?agent=relay&vault=org&since=2026-12-29&until=2026-12-29';
const button = () => screen.getByRole('button', { name: /Inspect recall/ });

function server(override?: (route: string, args: unknown) => unknown) {
  return fakeApi((route, args) => {
    const answer = override?.(route, args);
    if (answer !== undefined) return answer;
    const { agent, note, line_id } = args as { agent?: string; note?: string; line_id?: string };
    switch (route) {
      case 'trace':
        return answers.trace;
      case 'activity':
        return agent
          ? {
              more: false,
              writes: answers.activity.writes.map((w) => ({
                ...w,
                lines: w.lines.map((l) => ({ ...l, text: l.category })),
              })),
            }
          : {
              more: false,
              writes: answers.reads.flatMap((r) =>
                r.lines
                  .filter((l) => l.author.actor === 'agent:scout')
                  .map((l) => ({
                    ...r.loc,
                    author: l.author,
                    write_id: l.write_id,
                    lines: [],
                    t: '2026-12-29T06:21:41Z',
                  })),
              ),
            };
      case 'read':
        if (note === 'sources/pilot-log.md')
          return { loc: { vault: 'org', note }, lines: [], truncated: false };
        return answers.reads.find((r) => r.loc.note === note);
      case 'links':
        return answers.links.find((r) => r.edges[0]?.from.line_id === line_id);
      default:
        throw new Error(route);
    }
  });
}

describe('Inspect recall and citations in the write log', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-30T01:00:00Z'));
  });
  afterEach(() => {
    vi.useRealTimers();
  });
  it('opens only on request, shows the two measures and lets a keyboard user inspect both lines', async () => {
    const user = userEvent.setup();
    const api = server();
    render(signedIn(<ActivityPage />, { api, path }));
    await screen.findByRole('list', { name: 'Agent writes' });
    expect(api.calls.map((call) => call.tool)).toEqual(['activity']);
    button().focus();
    await user.keyboard('{Enter}');
    const region = await screen.findByRole('region', { name: 'What memory was used for' });
    expect(within(region).getAllByRole('article')).toHaveLength(2);
    expect(within(region).getByRole('article', { name: 'Memories recalled' })).toHaveTextContent(
      '3 of 4',
    );
    const reuse = within(region).getByRole('article', { name: 'Reused across sessions' });
    expect(reuse).toHaveTextContent('3 of 3');
    expect(reuse).toHaveAttribute('data-state', 'complete');
    await user.tab();
    await user.keyboard('{Enter}');
    await user.tab();
    expect(document.activeElement).toHaveAttribute(
      'href',
      expect.stringMatching(/^\/inspect\?vault=org&note=/),
    );
    await user.tab({ shift: true });
    await user.keyboard('{Enter}');
    await user.tab();
    expect(within(reuse).getByRole('button', { name: /Show the records/ })).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(reuse).toHaveTextContent('Replaced');
    for (const [note, id] of [
      ['berths', '9930e8e2e99c'],
      ['crane', 'f710267d4257'],
    ] as const) {
      expect(within(reuse).getByRole('link', { name: new RegExp(id) })).toHaveAttribute(
        'href',
        `/inspect?vault=org&note=${note}.md&line=${id}`,
      );
    }
    expect(reuse).toHaveTextContent('Downstream breakdown');
    const breakdownButton = within(reuse).getByRole('button', {
      name: /Show downstream breakdown/,
    });
    await user.click(breakdownButton);
    expect(
      within(reuse).getByRole('heading', { name: 'Distinct downstream decisions (1)' }),
    ).toBeVisible();
    expect(within(reuse).getByRole('heading', { name: 'Non-decision lines (3)' })).toBeVisible();
    await user.selectOptions(screen.getByLabelText('Provenance'), 'hunch');
    expect(region).not.toBeInTheDocument();
    expect(button()).toHaveAttribute('aria-expanded', 'false');
  });

  it('keeps calls just inside the last 24 hours without date filters', async () => {
    const user = userEvent.setup();
    const event = answers.trace.events.find((e) => e.tool === 'read' && e.ok);
    const api = server((route) =>
      route === 'trace' ? { events: [{ ...event, t: '2026-12-29T01:00:00.500Z' }] } : undefined,
    );
    render(signedIn(<ActivityPage />, { api, path: '/activity?agent=relay' }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    expect(await screen.findByRole('article', { name: 'Memories recalled' })).toHaveTextContent(
      '1 of 1',
    );
  });

  it('includes older visible writes when Since is unset', async () => {
    vi.setSystemTime(new Date('2026-12-31T01:00:00Z'));
    const user = userEvent.setup();
    render(signedIn(<ActivityPage />, { api: server(), path: '/activity?agent=relay' }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    expect(
      await screen.findByRole('article', { name: 'Reused across sessions' }),
    ).toHaveTextContent('3 of 3');
  });

  it('reports an incomplete trace when the whole page is newer than the selected dates', async () => {
    const user = userEvent.setup();
    const api = server((route) =>
      route === 'trace'
        ? {
            events: answers.trace.events.map((e) => ({ ...e, t: '2026-12-30T00:30:00Z' })),
            older: 'epoch-1',
          }
        : undefined,
    );
    render(signedIn(<ActivityPage />, { api, path }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    const recall = await screen.findByRole('article', { name: 'Memories recalled' });
    expect(recall).toHaveAttribute('data-state', 'partial');
    expect(recall).toHaveTextContent('Not known');
    expect(recall).toHaveTextContent('The tool calls were not read to the end');
  });

  it('keeps a read-only visit separate from citations and drops other agents and vaults', async () => {
    const user = userEvent.setup();
    const event = answers.trace.events.find((e) => e.tool === 'read' && e.ok);
    const api = server((route) => {
      if (route === 'activity') return { writes: [], more: false };
      if (route === 'trace')
        return {
          events: [
            event,
            {
              ...event,
              seq: 92,
              chain: ['person:ada', 'agent:scout'],
              subject: { kind: 'note', vault: 'org', note: 'other.md' },
            },
            { ...event, seq: 93, subject: { kind: 'note', vault: 'person:bo', note: 'hidden.md' } },
          ],
        };
    });
    render(signedIn(<ActivityPage />, { api, path }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    const recall = await screen.findByRole('article', { name: 'Memories recalled' });
    expect(recall).toHaveTextContent('1 of 1');
    await user.click(within(recall).getByRole('button'));
    expect(recall).not.toHaveTextContent(/other.md|hidden.md/);
    expect(screen.getByRole('article', { name: 'Reused across sessions' })).toHaveTextContent(
      'None in this window',
    );
    expect(api.calls.map((c) => c.tool)).toEqual(['activity', 'trace']);
  });

  it('leaves recall unavailable for provenance and does not treat a refused source as a miss', async () => {
    const user = userEvent.setup();
    const api = server((route, args) => {
      if (route === 'read' && (args as { note: string }).note === 'berths.md')
        return new Error('private detail');
    });
    render(signedIn(<ActivityPage />, { api, path: path + '&prov=stated' }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    expect(await screen.findByText(/Calls have no provenance/)).toBeVisible();
    expect(api.calls.some((c) => c.tool === 'trace')).toBe(false);
    const reuse = screen.getByRole('article', { name: 'Reused across sessions' });
    expect(reuse).toHaveTextContent('2 of 2');
    expect(reuse).toHaveTextContent('Incomplete');
    await user.click(within(reuse).getByRole('button', { name: /Show the records/ }));
    await user.click(within(reuse).getByRole('button', { name: /Show downstream breakdown/ }));
    expect(reuse).not.toHaveTextContent(/berths.md|private detail/);
  });

  it('stops the old reading on filter change even if a call ignores cancellation', async () => {
    const user = userEvent.setup();
    let resolve!: (answer: unknown) => void;
    const pending = new Promise((done) => {
      resolve = done;
    });
    const api = server((route) => (route === 'links' ? pending : undefined));
    render(signedIn(<ActivityPage />, { api, path }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    await user.selectOptions(screen.getByLabelText('Vault'), '');
    resolve(answers.links[1]);
    await screen.findByRole('button', { name: /Inspect recall/ });
    expect(api.calls.filter((c) => c.tool === 'links')).toHaveLength(1);
    expect(api.calls.some((c) => c.tool === 'read')).toBe(false);
    expect(screen.queryByText(/What memory was used for/)).toBeNull();
  });

  it('bounds fan-out, skips other vaults and never scores incomplete link pages as misses', async () => {
    const user = userEvent.setup();
    const first = answers.activity.writes[0];
    if (!first) throw new Error('missing captured write');
    const ids = Array.from({ length: 13 }, (_, i) => String(i).padStart(12, '0'));
    const api = server((route, args) => {
      const { note, line_id, agent } = args as { note: string; line_id: string; agent?: string };
      if (route === 'activity' && agent)
        return {
          more: true,
          writes: [
            { ...first, lines: ids.map((id) => ({ ...first.lines[0], line_id: id, text: id })) },
          ],
        };
      if (route === 'links') {
        const from = { vault: 'org', note, line_id };
        const edges = Array.from({ length: 30 }, (_, i) => ({
          from,
          to: { vault: i === 0 ? 'person/bo' : 'org', note: `source${String(i)}.md` },
          kind: 'evidence',
        }));
        return { more: line_id === ids[0], edges };
      }
      if (route === 'read')
        return {
          loc: { vault: 'org', note },
          truncated: false,
          lines:
            note === first.note
              ? ids.map((id) => ({
                  loc: { vault: 'org', note, line_id: id },
                  write_id: first.write_id,
                  author: first.author,
                }))
              : [],
        };
    });
    render(signedIn(<ActivityPage />, { api, path }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    const reuse = await screen.findByRole('article', { name: 'Reused across sessions' });
    expect(reuse).toHaveTextContent('Incomplete');
    expect(reuse).toHaveTextContent('The links between lines were not read to the end');
    expect(api.calls.filter((c) => c.tool === 'links')).toHaveLength(12);
    expect(api.calls.filter((c) => c.tool === 'read')).toHaveLength(24);
    expect(JSON.stringify(api.calls)).not.toContain('person/bo');
    expect(api.calls).toHaveLength(39);
  });

  it('separates repeated links in one decision, identical wording in two decisions, replaced lines, and incomplete logs', async () => {
    const user = userEvent.setup();
    const baseWrite = answers.activity.writes[0];
    const baseRead = answers.reads.find((r) => r.loc.note === 'berths.md');
    const craneRead = answers.reads.find((r) => r.loc.note === 'crane.md');
    if (!baseWrite || !baseRead || !craneRead) throw new Error('missing captured fixtures');
    const berthLine1 = baseRead.lines[0];
    const craneLine = craneRead.lines[0];
    if (!berthLine1 || !craneLine) throw new Error('missing captured lines');

    const berthLine2 = {
      ...berthLine1,
      loc: { ...berthLine1.loc, line_id: '5a20de75421e', lines: [13, 13] },
      write_id: 'd81eecf8e4ed.2',
    };
    const decision1Id = 'f710267d4257';
    const decision2Id = '875d751574ee';
    const correctionId = '875d751574ef';
    const unclassifiedId = '875d751574f0';
    const cutDecisionId = '875d751574f1';
    const sameWording = 'Use the north berth';
    // As the server gives a line to `read` and to `links`: its lines in one version of the note.
    const stands = (note: string, line_id: string | undefined, row = 12) => ({
      vault: 'org',
      note,
      line_id,
      lines: [row, row],
      checksum: `sha256:${'0'.repeat(64)}`,
    });

    const api = server((route, args) => {
      const { agent, note, line_id } = args as { agent?: string; note?: string; line_id?: string };
      if (route === 'activity' && agent) {
        return {
          more: true,
          writes: [
            {
              ...baseWrite,
              note: 'crane.md',
              write_id: 'f06974ca6f01.1',
              lines: [
                {
                  line_id: decision1Id,
                  category: 'decision',
                  provenance: 'stated',
                  text: `- [decision] ${sameWording} #stated (by:relay@3ade172e 2026-12-29) (2026-12-29)`,
                },
              ],
            },
            {
              ...baseWrite,
              note: 'dock.md',
              write_id: 'f06974ca6f01.2',
              lines: [
                {
                  line_id: decision2Id,
                  category: 'decision',
                  provenance: 'stated',
                  text: `- [decision] ${sameWording} #stated (by:relay@3ade172e 2026-12-29) (2026-12-29)`,
                },
              ],
            },
            {
              ...baseWrite,
              note: 'crane.md',
              write_id: 'f06974ca6f01.3',
              lines: [
                {
                  line_id: correctionId,
                  category: 'supersedes',
                  provenance: 'stated',
                  text: `- [supersedes] Update berth choice #stated (by:relay@3ade172e 2026-12-29) (2026-12-29)`,
                },
              ],
            },
            {
              ...baseWrite,
              note: 'misc.md',
              write_id: 'f06974ca6f01.4',
              lines: [
                {
                  line_id: unclassifiedId,
                  category: '',
                  provenance: 'stated',
                  text: 'Unlabelled note line',
                },
              ],
            },
            {
              ...baseWrite,
              note: 'cut.md',
              write_id: 'f06974ca6f01.5',
              lines: [
                {
                  line_id: cutDecisionId,
                  category: 'decision',
                  provenance: 'stated',
                  text: '- [decision] Shortened destination #stated (by:relay@3ade172e 2026-12-29) (2026-12-29)',
                },
              ],
            },
          ],
        };
      }
      if (route === 'activity' && !agent) {
        return {
          more: false,
          writes: [
            {
              vault: 'org',
              note: 'berths.md',
              author: berthLine1.author,
              write_id: berthLine1.write_id,
              lines: [],
              t: '2026-12-29T06:21:41Z',
            },
            {
              vault: 'org',
              note: 'berths.md',
              author: berthLine2.author,
              write_id: berthLine2.write_id,
              lines: [],
              t: '2026-12-29T06:21:42Z',
            },
          ],
        };
      }
      if (route === 'links') {
        const from = stands(note ?? '', line_id, line_id === correctionId ? 13 : 12);
        const evidence = {
          from,
          to: { vault: 'org', note: 'berths.md' },
          kind: 'evidence',
          depth: 1,
        };
        if (line_id === decision1Id) {
          return {
            more: false,
            edges: [
              evidence,
              { from, to: berthLine1.loc, kind: 'relation', name: 'mentions', depth: 1 },
              { from, to: berthLine1.loc, kind: 'relation', name: 'depends_on', depth: 1 },
              { from, to: berthLine2.loc, kind: 'relation', name: 'mentions', depth: 1 },
            ],
          };
        }
        return {
          more: false,
          edges: [
            evidence,
            { from, to: berthLine1.loc, kind: 'relation', name: 'mentions', depth: 1 },
          ],
        };
      }
      if (route === 'read') {
        if (note === 'berths.md') {
          return { loc: { vault: 'org', note }, truncated: false, lines: [berthLine1, berthLine2] };
        }
        if (note === 'crane.md') {
          return {
            loc: { vault: 'org', note },
            truncated: false,
            lines: [
              {
                ...craneLine,
                loc: stands(note, decision1Id),
                category: 'decision',
                write_id: 'f06974ca6f01.1',
                superseded_by: [{ vault: 'org', note, line_id: correctionId }],
              },
              {
                ...craneLine,
                loc: stands(note, correctionId, 13),
                category: 'supersedes',
                write_id: 'f06974ca6f01.3',
              },
            ],
          };
        }
        if (note === 'dock.md') {
          return {
            loc: { vault: 'org', note },
            truncated: false,
            lines: [
              {
                ...craneLine,
                loc: stands(note, decision2Id),
                category: 'decision',
                write_id: 'f06974ca6f01.2',
              },
            ],
          };
        }
        if (note === 'misc.md') {
          return {
            loc: { vault: 'org', note },
            truncated: false,
            lines: [
              {
                ...craneLine,
                loc: stands(note, unclassifiedId),
                category: '',
                write_id: 'f06974ca6f01.4',
              },
            ],
          };
        }
        if (note === 'cut.md') {
          return {
            loc: { vault: 'org', note },
            truncated: false,
            lines: [
              {
                ...craneLine,
                loc: stands(note, cutDecisionId),
                category: 'decision',
                write_id: 'f06974ca6f01.5',
                cut: true,
              },
            ],
          };
        }
      }
      return undefined;
    });

    render(signedIn(<ActivityPage />, { api, path }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));

    const reuse = await screen.findByRole('article', { name: 'Reused across sessions' });
    expect(reuse).toHaveAttribute('data-state', 'partial');
    expect(reuse).toHaveTextContent('Incomplete');
    expect(reuse).toHaveTextContent('The agents’ writes were not read to the end.');
    expect(reuse).toHaveTextContent(
      'Some citation destinations could not be classified as decisions or non-decisions.',
    );
    expect(reuse).toHaveTextContent(
      'A recorded decision line does not show that the decision was executed.',
    );
    expect(reuse).toHaveTextContent('Counts cover only the checked visible records.');

    const summary = within(reuse).getByRole('region', { name: 'Downstream breakdown' });
    expect(summary).toHaveTextContent('Cross-session citations7');
    expect(summary).toHaveTextContent('Distinct downstream decisions2(4 citations)');
    expect(summary).toHaveTextContent('Non-decision lines1(1 citation)');
    expect(summary).toHaveTextContent('Unclassified destinations2(2 citations)');

    await user.click(within(reuse).getByRole('button', { name: /Show downstream breakdown/ }));

    expect(
      within(reuse).getByRole('heading', { name: 'Distinct downstream decisions (2)' }),
    ).toBeVisible();
    expect(within(reuse).getByRole('heading', { name: 'Non-decision lines (1)' })).toBeVisible();
    expect(
      within(reuse).getByRole('heading', { name: 'Unclassified destinations (2)' }),
    ).toBeVisible();

    const firstDecision = within(reuse).getByRole('link', {
      name: `${sameWording}, crane.md, line ${decision1Id} in org`,
    });
    expect(firstDecision).toHaveAttribute(
      'href',
      `/inspect?vault=org&note=crane.md&line=${decision1Id}`,
    );
    const secondDecision = within(reuse).getByRole('link', {
      name: `${sameWording}, dock.md, line ${decision2Id} in org`,
    });
    expect(secondDecision).toHaveAttribute(
      'href',
      `/inspect?vault=org&note=dock.md&line=${decision2Id}`,
    );
    expect(
      within(reuse).getByRole('link', {
        name: `Update berth choice, crane.md, line ${correctionId} in org`,
      }),
    ).toHaveAttribute('href', `/inspect?vault=org&note=crane.md&line=${correctionId}`);
    expect(
      within(reuse).getByRole('link', {
        name: `Unlabelled note line, misc.md, line ${unclassifiedId} in org`,
      }),
    ).toHaveAttribute('href', `/inspect?vault=org&note=misc.md&line=${unclassifiedId}`);
    expect(
      within(reuse).getByRole('link', {
        name: `Shortened destination, cut.md, line ${cutDecisionId} in org`,
      }),
    ).toHaveAttribute('href', `/inspect?vault=org&note=cut.md&line=${cutDecisionId}`);
    expect(reuse).toHaveTextContent('Destination observation line was shortened by the server.');

    const firstDecisionItem = firstDecision.closest('li');
    if (!firstDecisionItem) throw new Error('missing decision list item');
    expect(firstDecisionItem).toHaveTextContent('Replaced line');
    expect(firstDecisionItem).toHaveTextContent('(3 citations)');
    expect(within(firstDecisionItem).getAllByRole('link')).toHaveLength(4);
    expect(within(firstDecisionItem).getByRole('link', { name: /5a20de75421e/ })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=berths.md&line=5a20de75421e',
    );
  });

  it('preserves the verified destination write identity when an earlier unselected write shares a line_id', async () => {
    const user = userEvent.setup();
    const baseWrite = answers.activity.writes[0];
    const berthRead = answers.reads.find((r) => r.loc.note === 'berths.md');
    const craneRead = answers.reads.find((r) => r.loc.note === 'crane.md');
    if (!baseWrite || !berthRead || !craneRead) throw new Error('missing captured fixtures');
    const berthLine = berthRead.lines[0];
    const craneLine = craneRead.lines[0];
    if (!berthLine || !craneLine) throw new Error('missing captured lines');

    // Source is written by scout (session d81eecf8e4ed.1) at 08:00.
    // Relay wrote the same decision line_id at 09:00, and scout repeated it at 10:00.
    // Filtering to scout selects only scout's 10:00 write (same session as source -> 0 reuse).
    const api = server((route, args) => {
      const { agent, note } = args as { agent?: string; note?: string };
      if (route === 'activity' && agent) {
        return {
          more: false,
          writes: [
            {
              ...baseWrite,
              author: berthLine.author,
              note: 'crane.md',
              write_id: 'd81eecf8e4ed.2',
              t: '2026-12-29T10:00:00Z',
              lines: [
                {
                  line_id: craneLine.loc.line_id,
                  category: 'decision',
                  provenance: 'stated',
                  text: '- [decision] Repeated by scout #stated',
                },
              ],
            },
          ],
        };
      }
      if (route === 'activity' && !agent) {
        return {
          more: false,
          writes: [
            {
              vault: 'org',
              note: 'berths.md',
              author: berthLine.author,
              write_id: 'd81eecf8e4ed.1',
              lines: [],
              t: '2026-12-29T08:00:00Z',
            },
            {
              vault: 'org',
              note: 'crane.md',
              author: craneLine.author,
              write_id: 'f06974ca6f01.1',
              lines: [],
              t: '2026-12-29T09:00:00Z',
            },
            {
              vault: 'org',
              note: 'crane.md',
              author: berthLine.author,
              write_id: 'd81eecf8e4ed.2',
              lines: [],
              t: '2026-12-29T10:00:00Z',
            },
          ],
        };
      }
      if (route === 'links') {
        const from = craneLine.loc;
        return {
          more: false,
          edges: [
            { from, to: { vault: 'org', note: 'berths.md' }, kind: 'evidence', depth: 1 },
            { from, to: berthLine.loc, kind: 'relation', name: 'mentions', depth: 1 },
          ],
        };
      }
      if (route === 'read' && note === 'crane.md') {
        return {
          loc: { vault: 'org', note: 'crane.md' },
          truncated: false,
          lines: [
            { ...craneLine, write_id: 'f06974ca6f01.1' },
            { ...craneLine, author: berthLine.author, write_id: 'd81eecf8e4ed.2' },
          ],
        };
      }
      return undefined;
    });

    render(
      signedIn(<ActivityPage />, {
        api,
        path: '/activity?agent=scout&vault=org&since=2026-12-29&until=2026-12-29',
      }),
    );
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    const reuse = await screen.findByRole('article', { name: 'Reused across sessions' });
    expect(reuse).toHaveAttribute('data-state', 'complete');
    expect(reuse).toHaveTextContent('None in this window');
    expect(within(reuse).getByRole('region', { name: 'Downstream breakdown' })).toHaveTextContent(
      'None in this window: 0 cross-session citations',
    );
  });

  it('returns Unavailable when no selected destination passes both links and read verification', async () => {
    const user = userEvent.setup();
    const baseWrite = answers.activity.writes[0];
    const craneRead = answers.reads.find((r) => r.loc.note === 'crane.md');
    if (!baseWrite || !craneRead) throw new Error('missing captured fixtures');
    const craneLine = craneRead.lines[0];
    if (!craneLine) throw new Error('missing captured line');
    const idA = 'f710267d4257';
    const idB = '875d751574ee';

    const api = server((route, args) => {
      const { agent, note, line_id } = args as { agent?: string; note?: string; line_id?: string };
      if (route === 'activity' && agent) {
        return {
          more: false,
          writes: [
            {
              ...baseWrite,
              note: 'a.md',
              write_id: 'f06974ca6f01.1',
              lines: [{ line_id: idA, category: 'decision', provenance: 'stated', text: 'A' }],
            },
            {
              ...baseWrite,
              note: 'b.md',
              write_id: 'f06974ca6f01.2',
              lines: [{ line_id: idB, category: 'decision', provenance: 'stated', text: 'B' }],
            },
          ],
        };
      }
      if (route === 'links') {
        if (line_id === idA) return { more: false, edges: [] };
        return new Error('links failed for B');
      }
      if (route === 'read') {
        if (note === 'a.md') return new Error('read failed for A');
        if (note === 'b.md') {
          return {
            loc: { vault: 'org', note: 'b.md' },
            truncated: false,
            lines: [
              {
                ...craneLine,
                loc: { vault: 'org', note: 'b.md', line_id: idB },
                write_id: 'f06974ca6f01.2',
              },
            ],
          };
        }
      }
      return undefined;
    });

    render(signedIn(<ActivityPage />, { api, path }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    const reuse = await screen.findByRole('article', { name: 'Reused across sessions' });
    expect(reuse).toHaveAttribute('data-state', 'unavailable');
    expect(reuse).toHaveTextContent('Not known');
    expect(within(reuse).queryByRole('region', { name: 'Downstream breakdown' })).toBeNull();
  });

  it('preserves earlier source history when a repeated observation is also a selected destination', async () => {
    const user = userEvent.setup();
    const baseWrite = answers.activity.writes[0];
    const berthRead = answers.reads.find((r) => r.loc.note === 'berths.md');
    const craneRead = answers.reads.find((r) => r.loc.note === 'crane.md');
    if (!baseWrite || !berthRead || !craneRead) throw new Error('missing captured fixtures');
    const berthLine = berthRead.lines[0];
    const craneLine = craneRead.lines[0];
    if (!berthLine || !craneLine) throw new Error('missing captured lines');

    // S1 (scout) wrote A yesterday. S2 (relay) repeated A at 09:00 today.
    // S1 (scout) wrote D at 10:00 today citing A. Both today's writes are selected.
    // Full source history shows S1 wrote A first, so D is same-session (0 confirmed citations).
    const api = server((route, args) => {
      const { note, line_id } = args as { agent?: string; note?: string; line_id?: string };
      if (route === 'activity' && (args as { since?: string }).since) {
        return {
          more: false,
          writes: [
            {
              ...baseWrite,
              author: berthLine.author,
              note: 'crane.md',
              write_id: 'd81eecf8e4ed.2',
              t: '2026-12-29T10:00:00Z',
              lines: [
                {
                  line_id: craneLine.loc.line_id,
                  category: 'decision',
                  provenance: 'stated',
                  text: '- [decision] Scout decision citing A #stated',
                },
              ],
            },
            {
              ...baseWrite,
              author: craneLine.author,
              note: 'berths.md',
              write_id: 'f06974ca6f01.1',
              t: '2026-12-29T09:00:00Z',
              lines: [
                {
                  line_id: berthLine.loc.line_id,
                  category: 'rule',
                  provenance: 'stated',
                  text: '- [rule] Repeated A by relay #stated',
                },
              ],
            },
          ],
        };
      }
      if (route === 'activity') {
        return {
          more: false,
          writes: [
            {
              vault: 'org',
              note: 'berths.md',
              author: berthLine.author,
              write_id: 'd81eecf8e4ed.1',
              lines: [],
              t: '2026-12-28T08:00:00Z',
            },
            {
              vault: 'org',
              note: 'berths.md',
              author: craneLine.author,
              write_id: 'f06974ca6f01.1',
              lines: [],
              t: '2026-12-29T09:00:00Z',
            },
            {
              vault: 'org',
              note: 'crane.md',
              author: berthLine.author,
              write_id: 'd81eecf8e4ed.2',
              lines: [],
              t: '2026-12-29T10:00:00Z',
            },
          ],
        };
      }
      if (route === 'links') {
        if (line_id === craneLine.loc.line_id) {
          return {
            more: false,
            edges: [
              {
                from: craneLine.loc,
                to: { vault: 'org', note: 'berths.md' },
                kind: 'evidence',
                depth: 1,
              },
              {
                from: craneLine.loc,
                to: berthLine.loc,
                kind: 'relation',
                name: 'mentions',
                depth: 1,
              },
            ],
          };
        }
        return { more: false, edges: [] };
      }
      if (route === 'read' && note === 'berths.md') {
        return {
          loc: { vault: 'org', note: 'berths.md' },
          truncated: false,
          lines: [
            { ...berthLine, write_id: 'd81eecf8e4ed.1', written: '2026-12-28' },
            {
              ...berthLine,
              author: craneLine.author,
              write_id: 'f06974ca6f01.1',
              written: '2026-12-29',
            },
          ],
        };
      }
      if (route === 'read' && note === 'crane.md') {
        return {
          loc: { vault: 'org', note: 'crane.md' },
          truncated: false,
          lines: [{ ...craneLine, author: berthLine.author, write_id: 'd81eecf8e4ed.2' }],
        };
      }
      return undefined;
    });

    render(
      signedIn(<ActivityPage />, {
        api,
        path: '/activity?vault=org&since=2026-12-29&until=2026-12-29',
      }),
    );
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    const reuse = await screen.findByRole('article', { name: 'Reused across sessions' });
    expect(reuse).toHaveAttribute('data-state', 'complete');
    expect(within(reuse).getByRole('region', { name: 'Downstream breakdown' })).toHaveTextContent(
      'None in this window: 0 cross-session citations',
    );
  });

  it('keeps scanning existing selected identities after hitting the 12-line cap so earlier writes are not missed', async () => {
    const user = userEvent.setup();
    const baseWrite = answers.activity.writes[0];
    const berthRead = answers.reads.find((r) => r.loc.note === 'berths.md');
    const craneRead = answers.reads.find((r) => r.loc.note === 'crane.md');
    if (!baseWrite || !berthRead || !craneRead) throw new Error('missing captured fixtures');
    const berthLine = berthRead.lines[0];
    const craneLine = craneRead.lines[0];
    if (!berthLine || !craneLine) throw new Error('missing captured lines');

    // Newest 12 unique line IDs include D (written by relay at 10:00).
    // An older write at 09:00 contains [13th line, D written by scout (source session)].
    const extraIds = Array.from({ length: 11 }, (_, i) => String(i + 1).padStart(12, '0'));
    const skippedId = '000000000099';
    const dId = craneLine.loc.line_id;

    const api = server((route, args) => {
      const { note, line_id } = args as { note?: string; line_id?: string };
      if (route === 'activity' && (args as { since?: string }).since) {
        return {
          more: false,
          writes: [
            {
              ...baseWrite,
              note: 'crane.md',
              write_id: 'f06974ca6f01.1',
              t: '2026-12-29T10:00:00Z',
              lines: [
                { line_id: dId, category: 'decision', provenance: 'stated', text: 'D by relay' },
                ...extraIds.map((id) => ({
                  line_id: id,
                  category: 'fact',
                  provenance: 'stated',
                  text: id,
                })),
              ],
            },
            {
              ...baseWrite,
              author: berthLine.author,
              note: 'crane.md',
              write_id: 'd81eecf8e4ed.2',
              t: '2026-12-29T09:00:00Z',
              lines: [
                { line_id: skippedId, category: 'fact', provenance: 'stated', text: 'skipped' },
                { line_id: dId, category: 'decision', provenance: 'stated', text: 'D by scout' },
              ],
            },
          ],
        };
      }
      if (route === 'activity') {
        return {
          more: false,
          writes: [
            {
              vault: 'org',
              note: 'berths.md',
              author: berthLine.author,
              write_id: 'd81eecf8e4ed.1',
              lines: [],
              t: '2026-12-29T08:00:00Z',
            },
            {
              vault: 'org',
              note: 'crane.md',
              author: berthLine.author,
              write_id: 'd81eecf8e4ed.2',
              lines: [],
              t: '2026-12-29T09:00:00Z',
            },
            {
              vault: 'org',
              note: 'crane.md',
              author: craneLine.author,
              write_id: 'f06974ca6f01.1',
              lines: [],
              t: '2026-12-29T10:00:00Z',
            },
          ],
        };
      }
      if (route === 'links') {
        if (line_id === dId) {
          return {
            more: false,
            edges: [
              {
                from: craneLine.loc,
                to: { vault: 'org', note: 'berths.md' },
                kind: 'evidence',
                depth: 1,
              },
              {
                from: craneLine.loc,
                to: berthLine.loc,
                kind: 'relation',
                name: 'mentions',
                depth: 1,
              },
            ],
          };
        }
        return { more: false, edges: [] };
      }
      if (route === 'read' && note === 'crane.md') {
        return {
          loc: { vault: 'org', note: 'crane.md' },
          truncated: false,
          lines: [
            { ...craneLine, author: berthLine.author, write_id: 'd81eecf8e4ed.2' },
            { ...craneLine, write_id: 'f06974ca6f01.1' },
            ...extraIds.map((id) => ({
              ...craneLine,
              loc: { vault: 'org', note: 'crane.md', line_id: id },
              category: 'fact',
              write_id: 'f06974ca6f01.1',
            })),
          ],
        };
      }
      return undefined;
    });

    render(
      signedIn(<ActivityPage />, {
        api,
        path: '/activity?vault=org&since=2026-12-29&until=2026-12-29',
      }),
    );
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    const reuse = await screen.findByRole('article', { name: 'Reused across sessions' });
    expect(reuse).toHaveAttribute('data-state', 'partial');
    expect(within(reuse).getByRole('region', { name: 'Downstream breakdown' })).toHaveTextContent(
      'None found so far',
    );
    expect(api.calls.filter((c) => c.tool === 'links')).toHaveLength(12);
  });

  it.each([
    ['the earlier write listed first', true],
    ['the later write listed first', false],
  ])(
    'leaves the decision unresolved when the read lost the earlier of two selected writes of its line (%s)',
    async (_order, earlierFirst) => {
      const user = userEvent.setup();
      const baseWrite = answers.activity.writes[0];
      const berthRead = answers.reads.find((r) => r.loc.note === 'berths.md');
      const craneRead = answers.reads.find((r) => r.loc.note === 'crane.md');
      if (!baseWrite || !berthRead || !craneRead) throw new Error('missing captured fixtures');
      const berthLine = berthRead.lines[0];
      const craneLine = craneRead.lines[0];
      if (!berthLine || !craneLine) throw new Error('missing captured lines');

      // Scout wrote A yesterday. Today scout wrote decision D citing A at 09:00, and relay
      // wrote the same line again at 10:00. Activity lists both writes of D. The note was
      // restored before it was read, and the read returns relay's copy only: counted alone,
      // it would be one decision that another session took from scout's memory.
      const decision = {
        line_id: craneLine.loc.line_id,
        category: 'decision',
        provenance: 'stated',
        text: '- [decision] Decision citing A #stated',
      };
      const scoutWrite = {
        ...baseWrite,
        author: berthLine.author,
        note: 'crane.md',
        write_id: 'd81eecf8e4ed.2',
        t: '2026-12-29T09:00:00Z',
        lines: [decision],
      };
      const relayWrite = {
        ...baseWrite,
        author: craneLine.author,
        note: 'crane.md',
        write_id: 'f06974ca6f01.1',
        t: '2026-12-29T10:00:00Z',
        lines: [decision],
      };
      const listed = earlierFirst ? [scoutWrite, relayWrite] : [relayWrite, scoutWrite];
      const api = server((route, args) => {
        const { note, line_id } = args as { note?: string; line_id?: string };
        if (route === 'activity' && (args as { since?: string }).since) {
          return { more: false, writes: listed };
        }
        if (route === 'activity') {
          return {
            more: false,
            writes: [
              {
                vault: 'org',
                note: 'berths.md',
                author: berthLine.author,
                write_id: 'd81eecf8e4ed.1',
                lines: [],
                t: '2026-12-28T08:00:00Z',
              },
              ...listed,
            ],
          };
        }
        if (route === 'links') {
          if (line_id !== craneLine.loc.line_id) return { more: false, edges: [] };
          const from = craneLine.loc;
          return {
            more: false,
            edges: [
              { from, to: { vault: 'org', note: 'berths.md' }, kind: 'evidence', depth: 1 },
              { from, to: berthLine.loc, kind: 'relation', name: 'mentions', depth: 1 },
            ],
          };
        }
        if (route === 'read' && note === 'berths.md') {
          return {
            loc: { vault: 'org', note: 'berths.md' },
            truncated: false,
            lines: [{ ...berthLine, write_id: 'd81eecf8e4ed.1', written: '2026-12-28' }],
          };
        }
        if (route === 'read' && note === 'crane.md') {
          return {
            loc: { vault: 'org', note: 'crane.md' },
            truncated: false,
            lines: [{ ...craneLine, write_id: 'f06974ca6f01.1' }],
          };
        }
        return undefined;
      });

      render(
        signedIn(<ActivityPage />, {
          api,
          path: '/activity?vault=org&since=2026-12-29&until=2026-12-29',
        }),
      );
      await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
      const reuse = await screen.findByRole('article', { name: 'Reused across sessions' });
      expect(reuse).toHaveAttribute('data-state', 'partial');
      expect(reuse).toHaveTextContent('None found so far');
      const summary = within(reuse).getByRole('region', { name: 'Downstream breakdown' });
      expect(summary).toHaveTextContent(
        'None found so far: no cross-session citations in the checked visible records.',
      );
      expect(summary).not.toHaveTextContent('Distinct downstream decisions');
      expect(summary).toHaveTextContent(
        'Not settled by the records: 1 citation across 1 destination (unresolved citations are excluded from confirmed counts).',
      );
      await user.click(within(reuse).getByRole('button', { name: /Show downstream breakdown/ }));
      expect(
        within(reuse).queryByRole('heading', { name: /Distinct downstream decisions/ }),
      ).toBeNull();
      expect(
        within(reuse).getByRole('heading', { name: 'Not settled by the records (1)' }),
      ).toBeVisible();
      expect(reuse).toHaveTextContent(
        'The log lists a write of this line that the read did not return, so which session wrote it first is not settled.',
      );
      // Neither write is given as the line's own: which was first is the open question.
      expect(reuse).not.toHaveTextContent('Write f06974ca6f01.1');
      expect(reuse).not.toHaveTextContent('Write d81eecf8e4ed.2');
    },
  );

  it.each([
    ['only the later writing was served the note, earlier write listed first', 13, true],
    ['only the later writing was served the note, later write listed first', 13, false],
    ['the first writing was served the note, earlier write listed first', 12, true],
    ['the first writing was served the note, later write listed first', 12, false],
    ['the note changed after `links`, earlier write listed first', 12, true, 'changed'],
    ['the note changed after `links`, later write listed first', 13, false, 'changed'],
  ])(
    'judges the first writing of a repeated decision by its own evidence (%s)',
    async (_case, servedLine, earlierFirst, versions = 'one') => {
      const user = userEvent.setup();
      const baseWrite = answers.activity.writes[0];
      const berthRead = answers.reads.find((r) => r.loc.note === 'berths.md');
      const craneRead = answers.reads.find((r) => r.loc.note === 'crane.md');
      if (!baseWrite || !berthRead || !craneRead) throw new Error('missing captured fixtures');
      const berthLine = berthRead.lines[0];
      const craneLine = craneRead.lines[0];
      if (!berthLine || !craneLine) throw new Error('missing captured lines');

      // Scout wrote A yesterday. Today, within one second, relay wrote decision D naming the
      // whole of A, wrote a line of its own to A, and wrote D again. The two writings of D
      // share a line id and stand on lines 12 and 13 of the note. `links` gives each edge
      // with the line it leaves, and only one of the writings was served A.
      const t = '2026-12-29T09:00:00Z';
      const relay = { ...baseWrite, author: craneLine.author, t };
      const decision = {
        line_id: craneLine.loc.line_id,
        category: 'decision',
        provenance: 'stated',
        text: '- [decision] Decision naming A #stated',
      };
      const own = { ...decision, line_id: 'd07d47ab38cf', category: 'rule' };
      const listed = [
        { ...relay, note: 'crane.md', write_id: 'f06974ca6f01.1', lines: [decision] },
        { ...relay, note: 'berths.md', write_id: 'f06974ca6f01.2', lines: [own] },
        { ...relay, note: 'crane.md', write_id: 'f06974ca6f01.3', lines: [decision] },
      ];
      if (!earlierFirst) listed.reverse();
      const at = (line: number) => ({ ...craneLine.loc, lines: [line, line] });
      // What `links` saw: the note as `read` has it, or as it was before a line was added.
      const seen = (line: number) =>
        versions === 'one' ? at(line) : { ...at(line), checksum: `sha256:${'0'.repeat(64)}` };
      const rule = { vault: 'org', note: 'berths.md' };
      const edges = [
        { from: seen(12), to: rule, kind: 'relation', name: 'mentions', depth: 1 },
        { from: seen(13), to: rule, kind: 'relation', name: 'mentions', depth: 1 },
        { from: seen(servedLine), to: rule, kind: 'evidence', depth: 1 },
      ];
      const copies = [
        { ...craneLine, loc: at(12), write_id: 'f06974ca6f01.1' },
        { ...craneLine, loc: at(13), write_id: 'f06974ca6f01.3' },
      ];
      const api = server((route, args) => {
        const { note, line_id } = args as { note?: string; line_id?: string };
        if (route === 'activity' && (args as { since?: string }).since) {
          return { more: false, writes: listed };
        }
        if (route === 'activity') {
          return {
            more: false,
            writes: [
              {
                vault: 'org',
                note: 'berths.md',
                author: berthLine.author,
                write_id: 'd81eecf8e4ed.1',
                lines: [],
                t: '2026-12-28T08:00:00Z',
              },
              ...listed,
            ],
          };
        }
        if (route === 'links') {
          const found = line_id === craneLine.loc.line_id ? edges : [];
          return { more: false, edges: earlierFirst ? found : [...found].reverse() };
        }
        if (route === 'read' && note === 'berths.md') {
          return {
            loc: rule,
            truncated: false,
            lines: [
              { ...berthLine, write_id: 'd81eecf8e4ed.1', written: '2026-12-28' },
              {
                ...berthLine,
                loc: { ...berthLine.loc, line_id: own.line_id, lines: [13, 13] },
                author: craneLine.author,
                write_id: 'f06974ca6f01.2',
              },
            ],
          };
        }
        if (route === 'read' && note === 'crane.md') {
          return {
            loc: { vault: 'org', note: 'crane.md' },
            truncated: false,
            lines: earlierFirst ? copies : [...copies].reverse(),
          };
        }
        return undefined;
      });

      render(
        signedIn(<ActivityPage />, {
          api,
          path: '/activity?vault=org&since=2026-12-29&until=2026-12-29',
        }),
      );
      await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
      const reuse = await screen.findByRole('article', { name: 'Reused across sessions' });
      const summary = within(reuse).getByRole('region', { name: 'Downstream breakdown' });
      if (versions === 'changed') {
        // Asked again, `links` still spoke of another version: nothing is counted either way.
        const asked = api.calls.filter((call) => call.tool === 'links');
        expect(asked.map((call) => (call.args as { line_id: string }).line_id).sort()).toEqual(
          [craneLine.loc.line_id, craneLine.loc.line_id, craneLine.loc.line_id, own.line_id].sort(),
        );
        expect(reuse).toHaveAttribute('data-state', 'partial');
        expect(reuse).toHaveTextContent('Incomplete');
        expect(reuse).not.toHaveTextContent('1 of 1');
        expect(summary).toHaveTextContent(
          'None found so far: no cross-session citations in the checked visible records.',
        );
        expect(summary).not.toHaveTextContent('Distinct downstream decisions');
        expect(summary).toHaveTextContent(
          'Not settled by the records: 1 citation across 1 destination (unresolved citations are excluded from confirmed counts).',
        );
        await user.click(within(reuse).getByRole('button', { name: /Show downstream breakdown/ }));
        expect(reuse).toHaveTextContent(
          'The records do not say which writing of this line the evidence belongs to: the note changed while it was read, or an edge gives no version or no lines.',
        );
      } else if (servedLine === 13) {
        // When relay first wrote D it had not been served A, and when it was, A was its own.
        expect(summary).toHaveTextContent(
          'None found so far: no cross-session citations in the checked visible records.',
        );
        expect(summary).not.toHaveTextContent('Distinct downstream decisions');
        expect(summary).not.toHaveTextContent('Not settled by the records');
        expect(reuse).not.toHaveTextContent('1 of 1');
      } else {
        expect(reuse).toHaveAttribute('data-state', 'complete');
        expect(reuse).toHaveTextContent('1 of 1');
        expect(summary).toHaveTextContent('Distinct downstream decisions1(1 citation)');
        expect(summary).not.toHaveTextContent('Not settled by the records');
      }
    },
  );
});
