import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import lift from '../../../examples/source-lineage/lift.jsonl?raw';
import { ApiError } from '../api/client';
import { LineagePanel } from './Lineage';
import {
  citedClient,
  citingVault,
  lineOf,
  recordedVault,
  withSession,
  type CitedCall,
  type CitedVault,
} from './testing';

const VAULT = recordedVault(lift);
const FIVE = '41dd9bed37a1';
const TRACE = 'Trace to recorded origins';

function panel(vault: CitedVault, note: string, which: string | number, asOf?: string) {
  const { line, raw } = lineOf(vault, note, which);
  return <LineagePanel line={line} raw={raw} asOf={asOf} />;
}
const show = (
  client = citedClient(VAULT),
  which: string | number = FIVE,
  {
    vault = VAULT,
    note = 'claims.md',
    asOf,
  }: { vault?: CitedVault; note?: string; asOf?: string } = {},
) => {
  const view = render(withSession(panel(vault, note, which, asOf), client));
  return { client, user: userEvent.setup(), view };
};
const group = () => screen.getByRole('group', { name: 'Recorded origins' });
const origins = () => screen.findByRole('list', { name: 'Visible origins' });
/** Holds the first `read` until `go`. */
function held() {
  let go: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => (go = resolve));
  let first = true;
  return {
    before: async ({ tool }: CitedCall) => {
      if (tool !== 'read' || !first) return;
      first = false;
      await gate;
    },
    go: () => {
      go();
    },
  };
}

describe('the origins behind a line', () => {
  it('asks nothing for them until a person does', async () => {
    const { client, user } = show();
    await screen.findByText('No line you can read points at this one.');
    const before = client.asked.length;
    expect(client.asked.some(({ tool }) => tool === 'read')).toBe(false);
    await user.click(screen.getByRole('button', { name: TRACE }));
    await origins();
    expect(client.asked.length - before).toBe(14);
  });

  it('shows five paths as two origins, and each path with a link for every step', async () => {
    const { user } = show();
    await user.click(screen.getByRole('button', { name: TRACE }));
    const list = await origins();
    expect(within(group()).getByRole('status')).toHaveTextContent(
      '5 citation paths lead to 2 recorded origins.',
    );
    expect(group()).toHaveTextContent('they are not separate confirmations');
    expect(group()).toHaveTextContent('not proven independent');
    expect(group()).not.toHaveTextContent('Incomplete');
    const [notice, visit] = [...list.children] as HTMLElement[];
    expect(list.children).toHaveLength(2);
    if (!notice || !visit) throw new Error('two origins');
    expect(notice.querySelector('summary')).toHaveTextContent(
      /^notice org\/sources\/notice\.md · 4 paths$/,
    );
    expect(visit.querySelector('summary')).toHaveTextContent(
      /^visit org\/sources\/visit\.md · 1 path$/,
    );
    // Closed until asked for.
    expect(notice.querySelector('details')?.open).toBe(false);
    await user.click(within(notice).getByText('· 4 paths'));
    expect(notice.querySelector('details')?.open).toBe(true);
    const paths = [...within(notice).getByRole('list', { name: 'Citation paths' }).children];
    expect(paths.map((p) => [...p.querySelectorAll('a')].map((a) => a.textContent))).toEqual([
      ['notice'],
      ['digest', 'notice'],
      ['paper', 'notice'],
      ['scout', 'digest', 'notice'],
    ]);
    const longest = within(paths[3] as HTMLElement);
    expect(longest.getByRole('link', { name: 'digest' })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=digest.md&line=59d8a6ff7488',
    );
    expect(longest.getByRole('link', { name: 'notice' })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=sources%2Fnotice.md',
    );
    expect(paths[3]).toHaveTextContent('editor');
    expect(notice).toHaveTextContent('Version sha256:85bbdd21…');
  });

  it('works from the keyboard, and the focus stays on the button', async () => {
    const { user } = show();
    const button = screen.getByRole('button', { name: TRACE });
    button.focus();
    await user.keyboard('{Enter}');
    await origins();
    expect(screen.getByRole('button', { name: 'Trace again' })).toHaveFocus();
    await user.tab();
    expect(document.activeElement).toHaveTextContent(/^notice org\/sources\/notice\.md · 4 paths$/);
  });

  it('marks a partial answer, and names each place where it stopped', async () => {
    const { user } = show(undefined, '0491b7b99873');
    await user.click(screen.getByRole('button', { name: TRACE }));
    const list = await screen.findByRole('list', { name: 'What was not followed to an origin' });
    expect(within(group()).getByRole('status')).toHaveTextContent(
      'Incomplete: 1 citation path leads to 1 recorded origin so far.',
    );
    const rows = [...list.children].map((row) => row.textContent);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toBe('This line names a source or line that leads to nothing here.');
    expect(rows[1]).toMatch(
      /^loop org\/loop\.md was already on the path: .* in a circle\.1 path stopped here/,
    );
  });

  it('says that one origin is repeated, not confirmed', async () => {
    const { user } = show(undefined, '95dc972e5f14');
    await user.click(screen.getByRole('button', { name: TRACE }));
    expect(await origins()).toHaveTextContent(/^notice org\/sources\/notice\.md · 3 paths/);
    expect(within(group()).getByRole('status')).toHaveTextContent(
      '3 citation paths lead to the same recorded origin.',
    );
  });

  it('keeps the day shown on its links, and says the trace is of now', async () => {
    const { user } = show(undefined, FIVE, { asOf: '2026-11-15T10:00:00Z' });
    await user.click(screen.getByRole('button', { name: TRACE }));
    const list = await origins();
    expect(group()).toHaveTextContent('as they are now, not as they were on 2026-11-15.');
    for (const link of list.querySelectorAll('a')) {
      expect(link.getAttribute('href')).toContain('as_of=2026-11-15');
    }
  });

  it('tells two origins of one file name apart by their folders', async () => {
    const vault = citingVault({ a: ['sources/east/report', 'sources/west/report'] });
    const { user } = show(citedClient(vault), 0, { vault, note: 'a.md' });
    await user.click(screen.getByRole('button', { name: TRACE }));
    const list = await origins();
    expect(list.children[0]).toHaveTextContent('org/sources/east/report.md');
    expect(list.children[1]).toHaveTextContent('org/sources/west/report.md');
  });

  it('is offered on a line that only endorses, which is not said to rest on nothing', async () => {
    const { user } = show(undefined, '202c8133b040', { note: 'review.md' });
    expect(screen.getByRole('region', { name: 'Evidence' })).toHaveTextContent(
      'It endorses another line.',
    );
    expect(screen.queryByText(/nothing here to check it against/)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: TRACE }));
    expect(await origins()).toHaveTextContent(/3 paths/);
  });

  it('offers nothing on a line that cites nothing', () => {
    const vault = citingVault({ a: [] });
    show(citedClient(vault), 0, { vault, note: 'a.md' });
    expect(screen.queryByRole('group', { name: 'Recorded origins' })).not.toBeInTheDocument();
  });
});

describe('a trace under way', () => {
  it('can be cancelled: nothing of it is shown, then or later', async () => {
    const gate = held();
    const { client, user } = show(citedClient(VAULT, gate));
    await user.click(screen.getByRole('button', { name: TRACE }));
    expect(within(group()).getByRole('status')).toHaveTextContent('Following the citations…');
    // A second press, as of a double click, starts nothing.
    await user.click(screen.getByRole('button', { name: TRACE }));
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByRole('button', { name: TRACE })).toHaveFocus();
    expect(within(group()).getByRole('status')).toHaveTextContent('Cancelled.');
    const reads = client.asked.filter(({ tool }) => tool === 'read');
    expect(reads).toHaveLength(1);
    expect(reads[0]?.signal?.aborted).toBe(true);
    await act(async () => {
      gate.go();
      await Promise.resolve();
    });
    expect(screen.queryByRole('list', { name: 'Visible origins' })).not.toBeInTheDocument();
    expect(client.asked.filter(({ tool }) => tool === 'read')).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: TRACE }));
    await origins();
  });

  it('gives the focus back when it ends while Cancel has it', async () => {
    const gate = held();
    const { user } = show(citedClient(VAULT, gate));
    await user.click(screen.getByRole('button', { name: TRACE }));
    await user.tab();
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    gate.go();
    await origins();
    expect(screen.getByRole('button', { name: 'Trace again' })).toHaveFocus();
  });

  it('ends with its line: another line starts without an answer', async () => {
    const gate = held();
    const { client, user, view } = show(citedClient(VAULT, gate));
    await user.click(screen.getByRole('button', { name: TRACE }));
    view.rerender(withSession(panel(VAULT, 'claims.md', '95dc972e5f14'), client));
    expect(client.asked.find(({ tool }) => tool === 'read')?.signal?.aborted).toBe(true);
    await act(async () => {
      gate.go();
      await Promise.resolve();
    });
    expect(screen.getByRole('button', { name: TRACE })).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Visible origins' })).not.toBeInTheDocument();
  });

  it('ends with its note too, when another note has the same line', async () => {
    const { client, user, view } = show();
    await user.click(screen.getByRole('button', { name: TRACE }));
    await origins();
    const { line, raw } = lineOf(VAULT, 'claims.md', FIVE);
    const copy = { ...line, loc: { ...line.loc, note: 'copy.md' } };
    view.rerender(withSession(<LineagePanel line={copy} raw={raw} />, client));
    expect(screen.queryByRole('list', { name: 'Visible origins' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: TRACE })).toBeInTheDocument();
  });

  it('shows a server that cannot answer, and tries again', async () => {
    let fail = true;
    const { user } = show(
      citedClient(VAULT, {
        before: ({ tool }) => {
          if (tool === 'read' && fail) throw new ApiError(0, 'network', 'No answer came.');
        },
      }),
    );
    await user.click(screen.getByRole('button', { name: TRACE }));
    const alert = await within(group()).findByRole('alert');
    expect(alert).toHaveTextContent('No answer came.');
    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    await origins();
    expect(screen.getByRole('button', { name: 'Trace again' })).toHaveFocus();
  });

  it('drops an answer it showed when the vault has closed since, and says no more', async () => {
    let closed = false;
    const vaults = ['org'];
    const client = citedClient(VAULT, {
      before: ({ tool }) => {
        if (closed && tool === 'read') throw new ApiError(404, 'not_found', 'no note "notice"');
      },
      vaults,
    });
    const { user } = show(client);
    await user.click(screen.getByRole('button', { name: TRACE }));
    await origins();
    closed = true;
    vaults.pop();
    await user.click(screen.getByRole('button', { name: 'Trace again' }));
    await within(group()).findByText(/^You can no longer read this vault/);
    expect(group()).not.toHaveTextContent(/notice|digest|\d/);
  });
});
