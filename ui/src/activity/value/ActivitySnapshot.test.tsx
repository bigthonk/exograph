import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { fakeApi, signedIn } from '../../compose/testing';
import ActivityPage from '../ActivityPage';
import answers from './captured.json';

const path = '/activity?agent=relay&vault=org&since=2026-12-25&until=2026-12-25';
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
                    t: '2026-12-25T06:21:41Z',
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
    vi.setSystemTime(new Date('2026-12-26T01:00:00Z'));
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
    expect(within(reuse).getByRole('button')).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(reuse).toHaveTextContent('Replaced');
    for (const [note, id] of [
      ['berths', '5a20de75421f'],
      ['crane', '875d751574ed'],
    ] as const) {
      expect(within(reuse).getByRole('link', { name: new RegExp(id) })).toHaveAttribute(
        'href',
        `/inspect?vault=org&note=${note}.md&line=${id}`,
      );
    }
    await user.selectOptions(screen.getByLabelText('Provenance'), 'hunch');
    expect(region).not.toBeInTheDocument();
    expect(button()).toHaveAttribute('aria-expanded', 'false');
  });

  it('keeps calls just inside the last 24 hours without date filters', async () => {
    const user = userEvent.setup();
    const event = answers.trace.events.find((e) => e.tool === 'read' && e.ok);
    const api = server((route) =>
      route === 'trace' ? { events: [{ ...event, t: '2026-12-25T01:00:00.500Z' }] } : undefined,
    );
    render(signedIn(<ActivityPage />, { api, path: '/activity?agent=relay' }));
    await user.click(await screen.findByRole('button', { name: /Inspect recall/ }));
    expect(await screen.findByRole('article', { name: 'Memories recalled' })).toHaveTextContent(
      '1 of 1',
    );
  });

  it('includes older visible writes when Since is unset', async () => {
    vi.setSystemTime(new Date('2026-12-27T01:00:00Z'));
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
            events: answers.trace.events.map((e) => ({ ...e, t: '2026-12-26T00:30:00Z' })),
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
    await user.click(within(reuse).getByRole('button'));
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
});
