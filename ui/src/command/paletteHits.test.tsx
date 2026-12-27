import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Hit, SearchResult } from '../api/generated';
import { ApiError } from '../api/client';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import { fakeClient, SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { parseCitation, resolveCitation, unavailable } from './citation';
import { recentNotes, rememberNote, resetRecentNotes } from './recent';
import { resetPalettePause } from './usePaletteHits';

const NOTE = {
  loc: {
    vault: 'eng',
    note: 'refund.md',
    checksum: 'sha256:' + 'a'.repeat(64),
    line_id: 'aaaaaaaaaaaa',
  },
  scope: 'notes',
  score: 1,
  text: ['The refund window is 30 days'],
  line: {
    loc: {
      vault: 'eng',
      note: 'refund.md',
      checksum: 'sha256:' + 'a'.repeat(64),
      line_id: 'aaaaaaaaaaaa',
    },
    category: 'decision',
    provenance: 'stated',
    author: {
      id: 'abcd1234',
      kind: 'human',
      actor: 'person:alice',
      chain: ['person:alice'],
      owners: {},
      identity_trust: 'local',
      origin: 'record',
    },
    sources: [{ target: 'sync', resolved: true }],
    pointers: [],
    anchors: [],
  },
} satisfies Hit;

function renderApp(client: ReturnType<typeof fakeClient>, path = '/atlas') {
  const router = createMemoryRouter(ROUTES, { initialEntries: [path] });
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return router;
}

afterEach(() => {
  resetRecentNotes();
  resetPalettePause();
});

describe('palette citations', () => {
  // The exact answer to renamed-by-its-old-name in eval/resolution_cases.
  const loc = { checksum: NOTE.loc.checksum, vault: 'org', note: 'policies/flexible-location.md' };
  const line_id = '974d9ed39090';
  const citation = `org:${loc.note}#^${line_id}`;
  const answer = {
    loc,
    text: '# Flexible location\n- [supersedes] Three days',
    truncated: false,
    lines: [{ ...NOTE.line, loc: { ...loc, line_id, lines: [2, 2] } }],
  };
  const session = { ...SESSION, vaults: { read: ['org', 'team/quay'], write: [] } };

  async function paste(text: string, client = fakeClient({ read: answer }, session)) {
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=previous');
    await screen.findByRole('heading', { name: 'Search', level: 1 });
    await user.click(await screen.findByDisplayValue('previous'));
    await user.keyboard('{Control>}k{/Control}');
    await user.paste(text);
    return { user, client, router, dialog: within(screen.getByRole('dialog')) };
  }

  it('opens the exact copied line, bypasses general search and returns with Back', async () => {
    const { user, client, router, dialog } = await paste(citation);
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/search');
    expect(await dialog.findByRole('option', { name: /Open exact line/ })).toHaveTextContent(
      loc.note,
    );
    expect(client.calls.filter((c) => c.tool === 'read')).toEqual([
      { tool: 'read', args: { vault: 'org', note: loc.note, verbosity: 'detailed' } },
    ]);
    expect(JSON.stringify(client.calls)).not.toContain(citation);
    await user.keyboard('{Enter}');
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    expect(router.state.location.pathname).toBe('/inspect');
    expect(Object.fromEntries(new URLSearchParams(router.state.location.search))).toMatchObject({
      vault: 'org',
      note: loc.note,
      line: line_id,
    });
    await act(() => router.navigate(-1));
    await screen.findByRole('heading', { name: 'Search', level: 1 });
    expect(router.state.location.search).toBe('?q=previous');
    await act(() => router.navigate(1));
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    expect(recentNotes()).toEqual([]);
    // The router publishes its next path before the new view and its keyboard
    // handlers mount. Wait for each page as a keyboard user would.
    await user.keyboard('ga');
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    expect(router.state.location.pathname).toBe('/atlas');
    expect(new URLSearchParams(router.state.location.search).get('note')).toBe(loc.note);
    await user.keyboard('gi');
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    expect(router.state.location.pathname).toBe('/inspect');
    expect(new URLSearchParams(router.state.location.search).get('note')).toBe(loc.note);
    expect(recentNotes()).toEqual([]);
    await act(() => router.navigate('/inspect?vault=org&note=other.md&via=citation'));
    await act(() => router.navigate(-1));
    expect(new URLSearchParams(router.state.location.search).get('note')).toBe(loc.note);
    expect(recentNotes()).toEqual([]);
  });

  it('keeps ordinary words and facets in search and rejects malformed or external references', () => {
    for (const text of [
      'Flexible location',
      'path:old.md',
      'vault:org plan.md',
      'refund #stated',
      'who wrote README.md',
      'see guide.md#setup',
    ]) {
      expect(parseCitation(text, session)).toBeNull();
    }
    for (const text of [
      '[[Plan#^123]]',
      'Plan.md#',
      'Plan.md#^',
      'Plan.md#123456789abc',
      'Plan.md#^123456789abcx',
      'Plan.md#^123456789abc#^123456789abc',
      'team/../read.md',
      'org/../read.md',
      '//host/Plan.md',
      'https://example.test/org/Plan.md#^123456789abc',
      'javascript:alert(1).md',
      '[[Plan]]; New note',
      '[[Plan#^123456789abc]',
    ])
      expect(parseCitation(text, session)).toMatch(/^Use a note path/);
    expect(parseCitation('team/private/read.md', session)).toBe(unavailable);
    expect(parseCitation(citation, { ...session, cut: true })).toBe(unavailable);
    expect(parseCitation(citation, { ...session, vaults: { ...session.vaults, cut: true } })).toBe(
      unavailable,
    );
    expect(parseCitation('[[ADR: Why?]]', session)).toMatchObject({ note: 'ADR: Why?' });
    expect(parseCitation('[[10:30 standup]]', session)).toMatchObject({ note: '10:30 standup' });
    expect(parseCitation('eng:my note.md', SESSION)).toMatchObject({
      vault: 'eng',
      note: 'my note.md',
    });
    const nested = { ...SESSION, vaults: { read: ['eng', 'eng/core'], write: [] } };
    for (const text of ['eng/core:plan.md', 'eng/core/plan.md']) {
      expect(parseCitation(text, nested)).toMatchObject({ vault: 'eng/core', note: 'plan.md' });
    }
  });

  it('remembers an independent Inspector visit after the Atlas selection changes', async () => {
    const router = renderApp(
      fakeClient({}, session),
      '/inspect?vault=org&note=plan.md&via=citation',
    );
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    expect(recentNotes()).toEqual([]);
    await act(() => router.navigate('/atlas?vault=org&note=other.md'));
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await act(() => router.navigate('/inspect?vault=org&note=plan.md'));
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    expect(recentNotes()).toEqual([{ vault: 'org', note: 'plan.md', title: 'plan' }]);
  });

  it('checks a Unicode path in a nested vault and escapes it as data', async () => {
    const note = 'café/東京 & 東京.md';
    const client = fakeClient(
      { read: { ...answer, loc: { ...loc, vault: 'team/quay', note }, lines: [] } },
      session,
    );
    const { user, router, dialog } = await paste('team/quay/' + note, client);
    await dialog.findByRole('option', { name: /Open exact note/ });
    await user.keyboard('{Enter}');
    await waitFor(() => expect(router.state.location.pathname).toBe('/inspect'));
    const params = new URLSearchParams(router.state.location.search);
    expect(params.get('vault')).toBe('team/quay');
    expect(params.get('note')).toBe(note);
    expect(params.has('line')).toBe(false);
  });

  it('asks which duplicate to check and keeps the line ID when choosing by keyboard', async () => {
    const client = fakeClient({ read: answer }, session);
    const inner = client.call.bind(client);
    const candidates = [
      { ...loc, vault: 'team/quay' },
      loc,
      loc,
      { ...loc, vault: 'person/other' },
    ];
    client.call = (tool, args, options) => {
      if (tool === 'read' && 'vault' in args && args.vault === 'team/quay') {
        return Promise.resolve({ ...answer, loc: candidates[0], lines: [] } as never);
      }
      if (tool === 'read' && !('vault' in args)) {
        return Promise.reject(
          new ApiError(409, 'ambiguous', 'several', {
            error: { code: 'ambiguous', message: 'several', candidates },
          }),
        );
      }
      return inner(tool, args, options);
    };
    const { user, router, dialog } = await paste(`[[Flexible location#^${line_id}]]`, client);
    await dialog.findByRole('option', { name: /Choose a vault/ });
    expect(dialog.getAllByRole('option')).toHaveLength(3);
    expect(dialog.queryByText(/person\/other/)).toBeNull();
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/search');
    await user.keyboard('{ArrowDown}{Enter}');
    await dialog.findByRole('option', { name: /No exact match in this note/ });
    await user.keyboard('{ArrowDown}{Enter}');
    await dialog.findByRole('option', { name: /Choose a vault/ });
    await user.keyboard('{ArrowDown}{ArrowDown}{Enter}');
    expect(await dialog.findByRole('option', { name: /Open exact line/ })).toHaveTextContent(
      line_id,
    );
    expect(client.calls.find((c) => c.tool === 'read')?.args).toMatchObject({
      vault: 'org',
      note: loc.note,
    });
  });

  const sharedId = '15458cac6986';
  const wiki = `[[Flexible location#^${sharedId}]]`;

  function duplicateDecisions() {
    const quay = { ...loc, vault: 'team/quay', checksum: 'sha256:' + 'b'.repeat(64) };
    const client = fakeClient({ read: answer }, session);
    const inner = client.call.bind(client);
    const reads: unknown[] = [];
    client.call = (tool, args, options) => {
      if (tool !== 'read') return inner(tool, args, options);
      reads.push(args);
      if (!('vault' in args))
        return Promise.reject(
          new ApiError(409, 'ambiguous', 'private detail', {
            error: {
              code: 'ambiguous',
              message: 'private detail',
              candidates: [loc, quay, { ...loc, vault: 'person/other' }],
            },
          }),
        );
      const target = args.vault === 'org' ? loc : quay;
      const days = target === loc ? 'Three' : 'Five';
      // An identical observation has the same ID. The decision beside it differs.
      return Promise.resolve({
        ...answer,
        loc: target,
        text: `# Flexible location\n- [fact] Reviewed weekly\n\n- [decision] ${days} days`,
        lines: [
          { ...NOTE.line, category: 'fact', loc: { ...target, line_id: sharedId, lines: [2, 2] } },
          {
            ...NOTE.line,
            loc: {
              ...target,
              line_id: target === loc ? '99bba4ed0de2' : '676c9729330d',
              lines: [4, 4],
            },
          },
        ],
      } as never);
    };
    return { client, reads };
  }

  it('previews the chosen decision when two vaults share the title, path and line ID', async () => {
    const { client, reads } = duplicateDecisions();
    const { user, router, dialog } = await paste(wiki, client);
    await dialog.findByRole('option', { name: /Choose a vault/ });
    await user.keyboard('{Enter}');
    expect(reads).toEqual([{ note: 'Flexible location', verbosity: 'detailed' }]);
    expect(dialog.queryByText(/person\/other|private detail/)).toBeNull();
    await user.keyboard('{ArrowDown}{Enter}');
    const first = await dialog.findByRole('option', { name: /Open exact line/ });
    expect(first).toHaveTextContent(/Preview.*Reviewed weekly.*Three days/);
    expect(first).not.toHaveTextContent('Five days');
    await user.keyboard('{ArrowDown}{Enter}');
    await dialog.findByRole('option', { name: /Choose a vault/ });
    await user.keyboard('{End}{Enter}');
    const second = await dialog.findByRole('option', { name: /Open exact line/ });
    expect(second).toHaveTextContent(/team\/quay.*Preview.*Reviewed weekly.*Five days/);
    expect(second).not.toHaveTextContent('Three days');
    expect(router.state.location.search).toBe('?q=previous');
    expect(recentNotes()).toEqual([]);
    await user.keyboard('{Enter}');
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    expect(Object.fromEntries(new URLSearchParams(router.state.location.search))).toEqual({
      vault: 'team/quay',
      note: loc.note,
      line: sharedId,
      via: 'citation',
    });
    expect(reads.slice(3, 5)).toEqual(
      Array(2).fill({
        vault: 'team/quay',
        note: loc.note,
        verbosity: 'detailed',
      }),
    );
    expect(JSON.stringify([...reads, ...client.calls])).not.toContain(wiki);
    await act(() => router.navigate(-1));
    expect(router.state.location.search).toBe('?q=previous');
    expect(recentNotes()).toEqual([]);
  });

  it('previews the first observation for a duplicate without a line ID', async () => {
    const { client } = duplicateDecisions();
    const { user, dialog } = await paste('[[Flexible location]]', client);
    await dialog.findByRole('option', { name: /Choose a vault/ });
    await user.keyboard('{End}{Enter}');
    expect(await dialog.findByRole('option', { name: /Open exact note/ })).toHaveTextContent(
      /Preview.*Reviewed weekly.*Five days/,
    );
  });

  it.each([2, 3, 4, 5])(
    'shows decisions around a shared fact across a split after line %i',
    async (split) => {
      const text = [
        '# Flexible location',
        '- [decision] Three days',
        '- [fact] Reviewed weekly',
        '- [fact] Applies to staff',
        '- [decision] Book by Friday',
      ];
      const client = fakeClient();
      const page = (start: number, end: number) => ({
        loc: { ...loc, lines: [start, end] },
        text: text.slice(start - 1, end).join('\n'),
        lines: ['99bba4ed0de2', sharedId, '111111111111', '222222222222']
          .map((id, i) => ({
            ...NOTE.line,
            category: i === 0 || i === 3 ? 'decision' : 'fact',
            loc: { ...loc, line_id: id, lines: [i + 2, i + 2] },
          }))
          .slice(Math.max(0, start - 2), end - 1),
        truncated: end < text.length,
        ...(end < text.length ? { next: [end + 1, text.length] } : {}),
      });
      client.call = (_, args) =>
        Promise.resolve(('lines' in args ? page(split + 1, text.length) : page(1, split)) as never);
      const result = await resolveCitation(
        client,
        session,
        {
          note: 'Flexible location',
          vault: undefined,
          line: sharedId,
          choice: { vault: loc.vault, note: loc.note },
        },
        new AbortController().signal,
      );
      expect('found' in result && result.preview).toMatch(
        /Reviewed weekly.*Three days.*Applies to staff.*Book by Friday/s,
      );
    },
  );

  function repeated(split = true) {
    const client = fakeClient({}, session);
    const revision = { ...loc };
    const inner = client.call.bind(client);
    const reads: unknown[] = [];
    const writes = ['sample.1', 'sample.2'];
    client.call = (tool, args, options) => {
      if (tool !== 'read') return inner(tool, args, options);
      reads.push(args);
      const first = 'lines' in args ? args.lines[0] : 1;
      const last = split && first === 1 ? 3 : 5;
      const text = [
        '# Flexible location',
        '- [fact] Reviewed weekly',
        '- [decision] Three days',
        '- [decision] Five days',
        '- [fact] Reviewed weekly',
      ];
      const rows = [2, 3, 4, 5].filter((n) => n >= first && n <= last);
      return Promise.resolve({
        loc: { ...revision, lines: [first, last] },
        text: text.slice(first - 1, last).join('\n'),
        truncated: last === 3,
        ...(last === 3 ? { next: [4, 5] } : {}),
        // Metadata order need not match file order.
        lines: rows.reverse().map((n) => {
          const match = n === 2 || n === 5;
          return {
            ...NOTE.line,
            category: match ? 'fact' : 'decision',
            written: '2026-01-01',
            write_id: match ? writes[n === 2 ? 0 : 1] : undefined,
            loc: { ...revision, line_id: match ? sharedId : String(n).repeat(12), lines: [n, n] },
          };
        }),
      } as never);
    };
    return { client, reads, writes, revision };
  }

  it('copies just the chosen write across pages by keyboard, after checking both pages again', async () => {
    const { client, reads } = repeated();
    const { user, dialog, router } = await paste(wiki, client);
    const copy = await dialog.findByRole('option', { name: /Copy citation for occurrence 2/ });
    expect(copy).toHaveTextContent('Line 5 · Write ID: sample.2');
    const write = vi.spyOn(navigator.clipboard, 'writeText');
    await user.keyboard('{End}{ArrowUp}');
    expect(dialog.getByRole('combobox')).toHaveAttribute('aria-activedescendant', copy.id);
    expect(write).not.toHaveBeenCalled();
    await user.keyboard('{Enter}');
    await dialog.findByRole('option', { name: /^Copied citation for occurrence 2/ });
    expect(reads).toHaveLength(4);
    expect(reads.slice(2)).toEqual(reads.slice(0, 2));
    expect(write).toHaveBeenCalledTimes(1);
    expect(await navigator.clipboard.readText()).toBe(
      [
        wiki,
        'Vault: org',
        'Note: ' + loc.note,
        'Revision: ' + loc.checksum,
        'Line in this revision: 5',
        'Write ID: sample.2',
        'The pointer alone matches multiple occurrences.',
      ].join('\n'),
    );
    expect(dialog.getByRole('combobox')).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(document.activeElement).toHaveValue('previous');
    expect(router.state.location.search).toBe('?q=previous');
    expect(JSON.stringify(client.calls)).not.toContain(wiki);
    expect(recentNotes()).toEqual([]);
  });

  it.each(['revision', 'write', 'access'])(
    'refuses to copy after a change in %s',
    async (change) => {
      const { client, revision, writes } = repeated();
      const { user, dialog } = await paste(wiki, client);
      const copy = await dialog.findByRole('option', { name: /Copy citation for occurrence 2/ });
      const write = vi.spyOn(navigator.clipboard, 'writeText');
      if (change === 'revision') revision.checksum = 'sha256:' + 'b'.repeat(64);
      if (change === 'write') writes.reverse();
      if (change === 'access') {
        const inner = client.call.bind(client);
        client.call = (tool, args, options) =>
          tool === 'read' && 'lines' in args
            ? Promise.reject(new ApiError(404, 'not_found', 'private detail'))
            : inner(tool, args, options);
      }
      await user.click(copy);
      await dialog.findByRole('option', { name: /Could not verify/ });
      expect(dialog.queryByText(/sample|private detail|Reviewed weekly|Copy citation/)).toBeNull();
      expect(write).not.toHaveBeenCalled();
      expect(recentNotes()).toEqual([]);
    },
  );

  it('does not copy a late reply after Escape', async () => {
    const { client } = repeated(false);
    const { user, dialog } = await paste(wiki, client);
    const copy = await dialog.findByRole('option', { name: /Copy citation for occurrence 1/ });
    const write = vi.spyOn(navigator.clipboard, 'writeText');
    const inner = client.call.bind(client);
    let finish!: () => void;
    const pending = new Promise<void>((resolve) => {
      finish = resolve;
    });
    client.call = (tool, args, options) => pending.then(() => inner(tool, args, options));
    await user.click(copy);
    await dialog.findByRole('option', { name: /Checking citation/ });
    await user.keyboard('{Escape}');
    await act(async () => {
      finish();
      await pending;
    });
    expect(write).not.toHaveBeenCalled();
    expect(recentNotes()).toEqual([]);
  });

  it('rejects an extra label embedded in a write ID', async () => {
    const { client, writes } = repeated();
    writes[0] = 'sample.1\nRevision: other';
    const { user, dialog } = await paste(wiki, client);
    const write = vi.spyOn(navigator.clipboard, 'writeText');
    await user.click(await dialog.findByRole('option', { name: /Copy citation for occurrence 1/ }));
    await dialog.findByRole('option', { name: /Could not verify/ });
    expect(write).not.toHaveBeenCalled();
  });

  it('reports clipboard denial and rechecks on retry even without a write ID', async () => {
    const { client, reads, writes } = repeated(false);
    writes.length = 0;
    const { user, dialog } = await paste(`org:${loc.note}#^${sharedId}`, client);
    const copy = await dialog.findByRole('option', { name: /Copy citation for occurrence 1/ });
    expect(copy).toHaveTextContent('Line 2 · Write ID: unavailable');
    const write = vi
      .spyOn(navigator.clipboard, 'writeText')
      .mockRejectedValueOnce(new Error('private detail'));
    await user.click(copy);
    await dialog.findByRole('option', { name: /^Could not copy/ });
    expect(dialog.queryByText(/private detail|Copied citation/)).toBeNull();
    await user.click(dialog.getByRole('option', { name: /Copy citation for occurrence 1/ }));
    await dialog.findByRole('option', { name: /^Copied citation for occurrence 1/ });
    expect(reads).toHaveLength(3);
    expect(write).toHaveBeenCalledTimes(2);
    expect(await navigator.clipboard.readText()).toBe(
      [
        `[[${loc.note}#^${sharedId}]]`,
        'Vault: org',
        'Note: ' + loc.note,
        'Revision: ' + loc.checksum,
        'Line in this revision: 2',
        'Write ID: unavailable',
        'The pointer alone matches multiple occurrences.',
      ].join('\n'),
    );
    expect(recentNotes()).toEqual([]);
  });

  it('compares writes across pages by keyboard and opens only the rechecked note', async () => {
    const { client, reads } = repeated();
    const { user, dialog, router } = await paste(wiki, client);
    const warning = await dialog.findByRole('option', { name: /2 occurrences/ });
    expect(warning).toHaveTextContent(/cannot select a specific occurrence/);
    expect(dialog.queryByText('Open exact line')).toBeNull();
    const field = dialog.getByRole('combobox');
    expect(field).toHaveFocus();
    await user.keyboard('{Enter}{ArrowDown}');
    const first = dialog.getByRole('option', { name: /Occurrence 1/ });
    expect(first).toHaveAttribute('aria-selected', 'true');
    expect(first).toHaveTextContent(
      /org.*flexible-location.md.*sample.1.*person:alice.*2026-01-01/,
    );
    expect(first).toHaveTextContent(/Line 2.*Reviewed weekly.*Three days/);
    expect(first).not.toHaveTextContent('Five days');
    await user.keyboard('{Enter}{ArrowDown}');
    const second = dialog.getByRole('option', { name: /Occurrence 2/ });
    expect(field).toHaveAttribute('aria-activedescendant', second.id);
    expect(second).toHaveTextContent(/sample.2.*Line 5.*Reviewed weekly.*Five days/);
    expect(second).not.toHaveTextContent('Three days');
    expect(field).toHaveFocus();
    expect(router.state.location.search).toBe('?q=previous');
    expect(reads).toHaveLength(2);
    expect(reads[1]).toEqual({
      vault: 'org',
      note: loc.note,
      lines: [4, 5],
      verbosity: 'detailed',
    });
    await user.keyboard('{End}{Enter}');
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    expect(reads.slice(2, 4)).toEqual(reads.slice(0, 2));
    expect(Object.fromEntries(new URLSearchParams(router.state.location.search))).toEqual({
      vault: 'org',
      note: loc.note,
      via: 'citation',
    });
    expect(JSON.stringify(client.calls)).not.toContain(wiki);
    expect(recentNotes()).toEqual([]);
  });

  it('never follows the old line link if a second write appears on Enter', async () => {
    const { client } = repeated();
    const inner = client.call.bind(client);
    client.call = (tool, args, options) =>
      tool === 'read' && 'lines' in args
        ? Promise.resolve({
            loc: { ...loc, lines: [4, 5] },
            text: 'Last\nPage',
            lines: [],
            truncated: false,
          } as never)
        : inner(tool, args, options);
    const { user, dialog, router } = await paste(wiki, client);
    await dialog.findByRole('option', { name: /Open exact line/ });
    client.call = inner;
    await user.keyboard('{Enter}');
    await dialog.findByRole('option', { name: /Could not verify/ });
    expect(router.state.location.search).toBe('?q=previous');
    expect(recentNotes()).toEqual([]);
  });

  it.each(['reordered', 'revoked'])('drops %s occurrences on recheck', async (change) => {
    const { client, writes } = repeated();
    const { user, dialog, router } = await paste(`org:${loc.note}#^${sharedId}`, client);
    await dialog.findByRole('option', { name: /2 occurrences/ });
    if (change === 'reordered') writes.reverse();
    else {
      const inner = client.call.bind(client);
      client.call = (tool, args, options) =>
        tool === 'read' && 'lines' in args
          ? Promise.reject(new ApiError(404, 'not_found', 'private detail'))
          : inner(tool, args, options);
    }
    await user.keyboard('{End}{Enter}');
    await dialog.findByRole('option', { name: /Could not verify/ });
    expect(dialog.queryByText(/sample|private detail|Reviewed weekly/)).toBeNull();
    expect(dialog.getByRole('combobox')).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(document.activeElement).toHaveValue('previous');
    expect(router.state.location.search).toBe('?q=previous');
    expect(recentNotes()).toEqual([]);
  });

  it('keeps repeated lines with missing write IDs separate in a chosen vault', async () => {
    const { client, writes } = repeated(false);
    writes.length = 0;
    const inner = client.call.bind(client);
    client.call = (tool, args, options) =>
      tool === 'read' && !('vault' in args)
        ? Promise.reject(
            new ApiError(409, 'ambiguous', 'several', {
              error: {
                code: 'ambiguous',
                message: 'several',
                candidates: [loc, { ...loc, vault: 'team/quay' }],
              },
            }),
          )
        : inner(tool, args, options);
    const { user, dialog } = await paste(wiki, client);
    await dialog.findByRole('option', { name: /Choose a vault/ });
    await user.keyboard('{ArrowDown}{Enter}');
    await dialog.findByRole('option', { name: /2 occurrences/ });
    expect(dialog.getAllByRole('option', { name: /Write ID unavailable/ })).toHaveLength(2);
    expect(dialog.queryByText(/team\/quay/)).toBeNull();
    await user.keyboard('{End}{Enter}');
    await dialog.findByRole('option', { name: /Choose a vault/ });
    expect(dialog.queryByText(/Reviewed weekly/)).toBeNull();
  });

  it('opens a unique title without depending on observation metadata', async () => {
    const { dialog } = await paste(
      '[[Flexible location]]',
      fakeClient(
        {
          read: { ...answer, lines: [{ ...NOTE.line, loc }] },
        },
        session,
      ),
    );
    await dialog.findByRole('option', { name: /Open exact note/ });
  });

  it('opens a unique line without attributing it to a shortened author', async () => {
    const client = fakeClient(
      {
        read: {
          ...answer,
          lines: answer.lines.map((row) => ({
            ...row,
            author: { ...row.author, actor: 'partial actor', cut: true },
          })),
        },
      },
      session,
    );
    const { user, dialog, router } = await paste(citation, client);
    const row = await dialog.findByRole('option', { name: /Open exact line/ });
    expect(row).toHaveTextContent('Author unavailable');
    expect(row).not.toHaveTextContent('partial actor');
    await user.keyboard('{Enter}');
    await waitFor(() => expect(router.state.location.pathname).toBe('/inspect'));
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe(line_id);
  });

  it('withholds both links when a match is still uncertain after 25 reads', async () => {
    const client = fakeClient({}, session);
    const inner = client.call.bind(client);
    let reads = 0;
    client.call = (tool, args, options) => {
      if (tool !== 'read') return inner(tool, args, options);
      reads++;
      const n = 'lines' in args ? args.lines[0] : 1;
      return Promise.resolve({
        loc: { ...loc, lines: [n, n] },
        text: n === 2 ? '- [supersedes] Three days' : 'Context',
        lines: n === 2 ? answer.lines : [],
        truncated: true,
        next: [n + 1, 26],
      } as never);
    };
    const { user, dialog, router } = await paste(citation, client);
    await dialog.findByRole('option', { name: /Could not verify uniqueness within 25 reads/ });
    expect(dialog.queryByRole('option', { name: /Copy citation/ })).toBeNull();
    expect(dialog.queryByRole('option', { name: /Open/ })).toBeNull();
    await user.keyboard('{Enter}{End}{Enter}');
    const preview = dialog.getByRole('option', { name: /Occurrence 1.*Three days/ });
    expect(preview).toHaveAttribute('aria-disabled', 'true');
    expect(dialog.getByRole('combobox')).toHaveFocus();
    expect(dialog.getByRole('combobox')).toHaveAttribute('aria-activedescendant', preview.id);
    expect(reads).toBe(25);
    expect(router.state.location.search).toBe('?q=previous');
    expect(recentNotes()).toEqual([]);
  });

  it.each([400, 10_000, 10_001])(
    'distinguishes a verified line %i from unread context at the read limit',
    async (at) => {
      const client = fakeClient();
      let calls = 0;
      client.call = (_, args) => {
        calls++;
        const first = 'lines' in args ? args.lines[0] : 1;
        const last = first + 399;
        const rows = Array<string>(400).fill('');
        if (first === 1) rows[0] = '# Flexible location';
        if (first === 401) rows[0] = 'Context on the next page';
        const match = at >= first && at <= last;
        if (match) rows[at - first] = '- [fact] Reviewed weekly';
        return Promise.resolve({
          loc: { ...loc, lines: [first, last] },
          text: rows.join('\n') + '\n',
          lines: match
            ? [
                {
                  ...NOTE.line,
                  category: 'fact',
                  loc: { ...loc, line_id: sharedId, lines: [at, at] },
                },
              ]
            : [],
          truncated: true,
          next: [last + 1, 10_001],
        } as never);
      };
      const result = await resolveCitation(
        client,
        session,
        {
          note: 'Flexible location',
          vault: undefined,
          line: sharedId,
          choice: { vault: loc.vault, note: loc.note },
        },
        new AbortController().signal,
      );
      expect(calls).toBe(25);
      if (at > 10_000) {
        expect(result).toEqual({ message: unavailable });
        return;
      }
      expect(result).toMatchObject({
        incomplete: true,
        occurrences: [{ number: at }],
      });
      expect(result).not.toHaveProperty('found');
      expect('occurrences' in result && result.occurrences[0]?.preview).toContain(
        'Reviewed weekly',
      );
      if (at === 400)
        expect('occurrences' in result && result.occurrences[0]?.preview).toContain(
          'Context on the next page',
        );
    },
  );

  it('uses file order for a title preview and refuses missing observation data', async () => {
    const client = fakeClient();
    const choice = { vault: loc.vault, note: loc.note };
    const resolve = () =>
      resolveCitation(
        client,
        session,
        { note: 'Flexible location', vault: undefined, line: undefined, choice },
        new AbortController().signal,
      );
    client.call = () =>
      Promise.resolve({
        ...answer,
        text: answer.text + '\n- [fact] Reviewed weekly',
        lines: [
          { ...NOTE.line, category: 'fact', loc: { ...loc, line_id: sharedId, lines: [3, 3] } },
          ...answer.lines,
        ],
      } as never);
    const result = await resolve();
    expect('found' in result && result.preview).toMatch(/^Preview · Line 2/);
    client.call = () => Promise.resolve({ loc, text: answer.text, truncated: false } as never);
    expect(await resolve()).toEqual({ message: unavailable });
  });

  it.each(['revoked', 'changed'])(
    'drops a %s preview on Enter without opening another vault',
    async (change) => {
      const { client } = duplicateDecisions();
      const { user, router, dialog } = await paste(wiki, client);
      await dialog.findByRole('option', { name: /Choose a vault/ });
      await user.keyboard('{ArrowDown}{Enter}');
      expect(await dialog.findByRole('option', { name: /Open exact line/ })).toHaveTextContent(
        'Three days',
      );
      const updated = { ...loc, checksum: 'sha256:' + 'c'.repeat(64) };
      client.call = () =>
        change === 'revoked'
          ? Promise.reject(new ApiError(404, 'not_found', 'private detail'))
          : Promise.resolve({
              ...answer,
              loc: updated,
              text: '# Flexible location\n- [fact] Reviewed weekly\n\n- [decision] Six days',
              lines: [{ ...NOTE.line, loc: { ...updated, line_id: sharedId, lines: [2, 2] } }],
            } as never);
      await user.keyboard('{Enter}');
      await dialog.findByRole('option', { name: /Could not verify/ });
      expect(dialog.queryByText(/Three days|private detail|Open exact/)).toBeNull();
      expect(router.state.location.search).toBe('?q=previous');
      expect(recentNotes()).toEqual([]);
    },
  );

  it.each([
    [
      citation,
      { ...answer, lines: [{ ...NOTE.line, loc: { ...loc, line_id: '974d9ed39091' } }] },
      /No exact match/,
    ],
    ['[[Flexible Location]]', answer, /No exact match/],
    [
      `org:sources/spec.md#^${line_id}`,
      { loc: { ...loc, note: 'sources/spec.md' }, text: '# Spec', truncated: false },
      /No exact match/,
    ],
    [citation, { loc, text: '# Spec', truncated: false }, /Could not verify/],
    [citation, { ...answer, text: '# Flexible location' }, /Could not verify/],
    [
      citation,
      { ...answer, lines: [{ ...NOTE.line, loc: { ...loc, line_id } }] },
      /Could not verify/,
    ],
    [citation, { ...answer, loc: { ...loc, vault: 'team/quay' } }, /Could not verify/],
    [citation, { ...answer, loc: { ...loc, note: 'other/' + loc.note } }, /Could not verify/],
    [citation, { ...answer, lines: [], cut: true }, /Could not verify/],
    [citation, { ...answer, lines: [], truncated: true }, /Could not verify/],
  ] as const)('never opens a near or incomplete answer for %s', async (text, read, message) => {
    const { user, router, dialog } = await paste(text, fakeClient({ read }, session));
    expect(await dialog.findByRole('option', { name: message })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/search');
    expect(recentNotes()).toEqual([]);
  });

  it('reads later spans of the same note for a line', async () => {
    const client = fakeClient(
      { read: { ...answer, text: '- [supersedes] Three days', loc: { ...loc, lines: [2, 2] } } },
      session,
    );
    const inner = client.call.bind(client);
    client.call = (tool, args, options) =>
      tool === 'read' && !('lines' in args)
        ? Promise.resolve({
            ...answer,
            text: '# Flexible location\n',
            loc: { ...loc, lines: [1, 1] },
            lines: [],
            truncated: true,
            next: [2, 2],
          } as never)
        : inner(tool, args, options);
    const { dialog } = await paste(`${loc.note}#^${line_id}`, client);
    expect(await dialog.findByRole('option', { name: /Open exact line/ })).toHaveTextContent(
      /Line 2.*Three days/,
    );
    expect(client.calls.find((c) => c.tool === 'read')?.args).toMatchObject({
      vault: 'org',
      note: loc.note,
      lines: [2, 2],
    });
  });

  it('checks the rest of a long note before offering the simple unique line path', async () => {
    const client = fakeClient(
      { read: { ...answer, loc: { ...loc, lines: [1, 2] }, truncated: true, next: [3, 3] } },
      session,
    );
    const inner = client.call.bind(client);
    let tails = 0;
    client.call = (tool, args, options) => {
      if (tool !== 'read' || !('lines' in args)) return inner(tool, args, options);
      tails++;
      return Promise.resolve({
        loc: { ...loc, lines: [3, 3] },
        text: 'Last',
        lines: [],
        truncated: false,
      } as never);
    };
    const { dialog, user, router } = await paste(`[[Flexible location#^${line_id}]]`, client);
    const row = await dialog.findByRole('option', { name: /Open exact line/ });
    expect(row).toHaveTextContent(/Preview · Line 2.*Three days/);
    expect(row).not.toHaveTextContent(/Above|Below/);
    expect(tails).toBe(1);
    await user.keyboard('{Enter}');
    await waitFor(() => expect(router.state.location.pathname).toBe('/inspect'));
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe(line_id);
    expect(tails).toBeGreaterThanOrEqual(2);
  });

  it('discards the match on permission loss and restores the prior field on Escape', async () => {
    const { user, router, client, dialog } = await paste(citation);
    await dialog.findByRole('option', { name: /Open exact line/ });
    client.call = () => Promise.reject(new ApiError(404, 'not_found', 'private detail'));
    await user.keyboard('{Enter}');
    await dialog.findByRole('option', { name: /Could not verify/ });
    expect(dialog.queryByText(/private detail/)).toBeNull();
    await user.keyboard('{Escape}');
    expect(router.state.location.search).toBe('?q=previous');
    expect(document.activeElement).toHaveValue('previous');
    expect(recentNotes()).toEqual([]);
  });

  it('distinguishes a removed line on Enter from a failed read', async () => {
    const { user, client, dialog } = await paste(citation);
    await dialog.findByRole('option', { name: /Open exact line/ });
    client.call = () => Promise.resolve({ ...answer, lines: [] } as never);
    await user.keyboard('{Enter}');
    await dialog.findByRole('option', { name: /No exact match/ });
  });

  it('does not infer absence from gaps, changed versions, cut lines or exhausted reads', async () => {
    const first = {
      ...answer,
      text: '# Flexible location\n',
      lines: [],
      loc: { ...loc, lines: [1, 1] },
      truncated: true,
      next: [2, 3],
    };
    const last = { ...answer, lines: [], loc: { ...loc, lines: [2, 3] } };
    for (const page of [
      { ...last, loc: { ...loc, lines: [3, 3] } },
      { ...last, loc: { ...loc, lines: [2, 2] } },
      { ...last, loc: { ...last.loc, checksum: 'different' } },
      { ...last, lines: [{ ...NOTE.line, loc: { ...loc, line_id, cut: true } }] },
      { ...last, lines: [{ ...NOTE.line, loc: { ...loc, line_id, note: 'other.md' } }] },
    ]) {
      const client = fakeClient();
      let count = 0;
      client.call = () => Promise.resolve((count++ === 0 ? first : page) as never);
      expect(
        await resolveCitation(
          client,
          session,
          { ...loc, line: line_id },
          new AbortController().signal,
        ),
      ).toEqual({ message: unavailable });
      expect(count).toBe(2);
    }
    const client = fakeClient();
    let calls = 0;
    client.call = () => {
      calls++;
      return Promise.resolve({
        ...first,
        loc: { ...loc, lines: [calls, calls] },
        next: [calls + 1, 30],
      } as never);
    };
    expect(
      await resolveCitation(
        client,
        session,
        { ...loc, line: line_id },
        new AbortController().signal,
      ),
    ).toEqual({ message: unavailable });
    expect(calls).toBe(25);
  });

  it('ignores a late verification after the user moves on', async () => {
    const { user, router, client, dialog } = await paste(citation);
    await dialog.findByRole('option', { name: /Open exact line/ });
    let finish!: () => void;
    const pending = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const inner = client.call.bind(client);
    client.call = (tool, args, options) =>
      tool === 'read' ? pending.then(() => answer as never) : inner(tool, args, options);
    await user.keyboard('{Enter}');
    await user.clear(dialog.getByRole('combobox'));
    await user.paste('refund');
    await act(async () => {
      finish();
      await pending;
    });
    expect(dialog.getByRole('option', { name: /Search for/ })).toHaveTextContent('refund');
    expect(router.state.location.search).toBe('?q=previous');
  });
});

describe('palette note hits', () => {
  it('lists recent notes first when the query is empty', async () => {
    const user = userEvent.setup();
    rememberNote({ vault: 'eng', note: 'refund.md', title: 'Refund window' });
    renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    const options = within(screen.getByRole('dialog')).getAllByRole('option');
    expect(options[0]).toHaveTextContent('Refund window');
    expect(options[0]).toHaveTextContent('eng');
  });

  it('loads live note hits after Search for, with the spec search arguments', async () => {
    const user = userEvent.setup();
    const answer: SearchResult = { more: false, hits: [NOTE] };
    const client = fakeClient({ search: answer });
    const router = renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund');
    expect(within(screen.getByRole('dialog')).getAllByRole('option')[0]).toHaveTextContent(
      'Search for “refund”',
    );
    await waitFor(() => {
      expect(
        within(screen.getByRole('dialog'))
          .getAllByRole('option')
          .some((option) => option.textContent.includes('stated')),
      ).toBe(true);
    });
    expect(client.calls.some((call) => call.tool === 'search')).toBe(true);
    expect(client.calls.find((call) => call.tool === 'search')?.args).toEqual({
      query: 'refund',
      scope: ['notes'],
      limit: 8,
      verbosity: 'detailed',
    });
    await user.keyboard('{ArrowDown}{Enter}');
    expect(router.state.location.pathname).toBe('/inspect');
  });

  it('marks only replaced hits, whether the replacement is on the hit or its line', async () => {
    const user = userEvent.setup();
    const next = { ...NOTE.line.loc, line_id: 'bbbbbbbbbbbb' };
    const other = { ...NOTE.line.loc, line_id: 'cccccccccccc' };
    const hits: Hit[] = [
      { ...NOTE, superseded_by: [next] },
      {
        ...NOTE,
        loc: other,
        text: ['The refund window is 45 days'],
        line: { ...NOTE.line, loc: other, superseded_by: [next] },
      },
      {
        ...NOTE,
        loc: next,
        line: { ...NOTE.line, loc: next },
        text: ['The refund window is 60 days'],
      },
    ];
    renderApp(fakeClient({ search: { more: false, hits } }));
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}refund');
    const dialog = within(screen.getByRole('dialog'));
    expect(await dialog.findByRole('option', { name: /30 days/ })).toHaveTextContent('superseded');
    expect(dialog.getByRole('option', { name: /45 days/ })).toHaveTextContent('superseded');
    expect(dialog.getByRole('option', { name: /60 days/ })).not.toHaveTextContent('superseded');
  });

  it('says what each hit says before whose it is, and names a hit on the note itself', async () => {
    const user = userEvent.setup();
    const next = { ...NOTE.line.loc, line_id: 'bbbbbbbbbbbb' };
    const { vault, note, checksum } = NOTE.loc;
    const hits: Hit[] = [
      {
        ...NOTE,
        text: ['- [decision] Orchid opens on Monday. #stated (by:alice 2026-10-01)'],
        superseded_by: [next],
      },
      {
        ...NOTE,
        loc: next,
        line: { ...NOTE.line, loc: next, author: { ...NOTE.line.author, kind: 'ai' } },
        text: ['- [supersedes] Orchid opens on Tuesday. #stated (by:claude@0a1b2c3d 2026-10-02)'],
      },
      { loc: { vault, note, checksum }, scope: 'notes', score: 1 },
    ];
    renderApp(fakeClient({ search: { more: false, hits } }));
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}refund');
    const dialog = within(screen.getByRole('dialog'));
    const monday = await dialog.findByRole('option', { name: /Monday/ });
    expect(monday.textContent).toBe(
      'Orchid opens on Monday.supersededrefund · eng · human · stated',
    );
    const [, tuesday, title] = dialog.getAllByRole('option').slice(1);
    expect(tuesday?.textContent).toBe('Orchid opens on Tuesday.refund · eng · AI · stated');
    expect(title?.textContent).toBe('refundeng');
  });

  it('leaves a palette hit unmarked before its replacement takes effect', async () => {
    const user = userEvent.setup();
    const hit = {
      ...NOTE,
      line: { ...NOTE.line, valid: { from: '2026-10-01', to: '2026-10-20' } },
      superseded_by: [{ ...NOTE.line.loc, line_id: 'bbbbbbbbbbbb' }],
    };
    renderApp(fakeClient({ search: { more: false, hits: [hit] } }));
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}refund as_of:2026-10-19');
    expect(await screen.findByRole('option', { name: /30 days/ })).not.toHaveTextContent(
      'superseded',
    );
  });

  it('leaves a hit unmarked until its replacement starts, and gives the day', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'setTimeout', 'clearTimeout'],
      now: new Date(2027, 0, 13, 23, 58),
      shouldAdvanceTime: true,
    });
    try {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      const hit = (to: string, id: string, text: string): Hit => ({
        ...NOTE,
        loc: { ...NOTE.loc, line_id: id },
        text: [text],
        line: { ...NOTE.line, valid: { from: '2026-10-01', to } },
        superseded_by: [{ ...NOTE.line.loc, line_id: 'bbbbbbbbbbbb' }],
      });
      const hits = [
        hit('2027-01-14', 'aaaaaaaaaaaa', '- [decision] The refund window is 30 days #stated'),
        // An end of its own does not tell when the replacement starts.
        hit(
          '2027-01-14',
          'cccccccccccc',
          '- [decision] @effective[2026-10-01,2027-01-14) The refund window is 45 days #stated',
        ),
        hit('2026-10-20', 'dddddddddddd', '- [decision] The refund window is 60 days #stated'),
      ];
      renderApp(fakeClient({ search: { more: false, hits } }));
      await screen.findByRole('heading', { name: 'Atlas', level: 1 });
      await user.keyboard('{Control>}k{/Control}refund');
      await screen.findByRole('option', { name: /30 days/ });
      const row = (name: RegExp) => screen.getByRole('option', { name });
      expect(row(/30 days/)).not.toHaveTextContent('superseded');
      expect(row(/30 days/)).toHaveTextContent('Will be replaced from 2027-01-14');
      for (const name of [/45 days/, /60 days/]) {
        expect(row(name)).toHaveTextContent('superseded');
        expect(row(name)).not.toHaveTextContent('Will be replaced');
      }
      act(() => {
        vi.advanceTimersByTime(3 * 60_000);
      });
      expect(row(/30 days/)).toHaveTextContent('superseded');
      expect(row(/30 days/)).not.toHaveTextContent('Will be replaced');
    } finally {
      vi.useRealTimers();
    }
  });

  it('passes palette vault and author facets into the live note search', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: { more: false, hits: [NOTE] } });
    renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund vault:eng is:human');
    await waitFor(() => {
      expect(client.calls.some((call) => call.tool === 'search')).toBe(true);
    });
    expect(client.calls.find((call) => call.tool === 'search')?.args).toEqual({
      query: 'refund',
      scope: ['notes'],
      limit: 8,
      verbosity: 'detailed',
      vault: ['eng'],
      author: { kind: 'human' },
    });
  });

  it('passes palette facets through to Search', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: { more: false, hits: [] } });
    const router = renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund vault:eng{Enter}');
    expect(router.state.location.pathname).toBe('/search');
    expect(router.state.location.search).toContain('q=refund');
    expect(router.state.location.search).toContain('vault=eng');
  });

  it('opens Search with palette facets and no query words', async () => {
    const user = userEvent.setup();
    const router = renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('vault:eng{Enter}');
    expect(router.state.location.pathname).toBe('/search');
    expect(router.state.location.search).toContain('vault=eng');
    expect(router.state.location.search).not.toContain('q=');
  });

  it('keeps the selected row when live hits arrive', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: { more: false, hits: [NOTE] } });
    const inner = client.call.bind(client);
    client.call = (tool, args) => {
      if (tool === 'search') {
        return new Promise((resolve, reject) => {
          window.setTimeout(() => {
            void inner(tool, args).then(resolve, reject);
          }, 250);
        });
      }
      return inner(tool, args);
    };
    const router = renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('status');
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getAllByRole('option')[0]).toHaveTextContent('Status');
    await user.keyboard('{ArrowDown}');
    const chosen = within(dialog)
      .getAllByRole('option')
      .find((option) => option.getAttribute('aria-selected') === 'true');
    const title = chosen?.textContent ?? '';
    expect(title.length).toBeGreaterThan(0);
    await waitFor(() => {
      expect(
        within(dialog)
          .getAllByRole('option')
          .some((option) => option.textContent.includes('stated')),
      ).toBe(true);
    });
    const still = within(dialog)
      .getAllByRole('option')
      .find((option) => option.getAttribute('aria-selected') === 'true');
    expect(still).toHaveTextContent(title);
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).not.toBe('/inspect');
  });

  it('keeps commands and shows one error row when search fails', async () => {
    const user = userEvent.setup();
    const client = fakeClient();
    client.call = (tool, args) => {
      client.calls.push({ tool, args });
      if (tool === 'search') {
        return Promise.reject(new ApiError(409, 'not_indexed', 'the index cannot answer yet'));
      }
      return Promise.reject(new Error(`no answer for ${tool}`));
    };
    renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund');
    expect(
      await screen.findByRole('option', { name: /index cannot answer yet/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /Search for/ })).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('searches again when the error row is chosen and a retry can help', async () => {
    const user = userEvent.setup();
    const client = fakeClient();
    let searches = 0;
    client.call = (tool, args) => {
      client.calls.push({ tool, args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      searches += 1;
      return searches === 1
        ? Promise.reject(new ApiError(409, 'not_indexed', 'the index cannot answer yet'))
        : Promise.resolve({ more: false, hits: [NOTE], vaults: ['eng'] } as never);
    };
    renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund');
    const row = await screen.findByRole('option', { name: /index cannot answer yet/ });
    expect(row).toHaveTextContent('not_indexed · Choose to search again');
    expect(row).not.toHaveAttribute('aria-disabled');
    await user.click(row);
    expect(
      await screen.findByRole('option', { name: /The refund window is 30 days/ }),
    ).toBeInTheDocument();
    expect(searches).toBe(2);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('only shows the message of a refusal a retry cannot help', async () => {
    const user = userEvent.setup();
    const client = fakeClient();
    let searches = 0;
    client.call = (tool, args) => {
      client.calls.push({ tool, args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      searches += 1;
      return Promise.reject(new ApiError(403, 'refused', 'not a vault you can read'));
    };
    renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund');
    const row = await screen.findByRole('option', { name: /not a vault you can read/ });
    expect(row).not.toHaveTextContent('search again');
    expect(row).toHaveAttribute('aria-disabled', 'true');
    await user.click(row);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 300));
    });
    expect(searches).toBe(1);
  });

  it('searches again for a query that failed, when it is typed again', async () => {
    const user = userEvent.setup();
    const client = fakeClient();
    const queries: string[] = [];
    client.call = (tool, args) => {
      client.calls.push({ tool, args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      queries.push((args as { query: string }).query);
      return Promise.reject(
        new ApiError(0, 'network', 'The Exograph server could not be reached.'),
      );
    };
    renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund');
    await screen.findByRole('option', { name: /could not be reached/ });
    await user.keyboard('s{Backspace}');
    await waitFor(() => {
      expect(queries.filter((q) => q === 'refund')).toHaveLength(2);
    });
  });

  describe('after a 429 with Retry-After', () => {
    /** A server that refuses the first search with Retry-After: 3, then answers. */
    function limited() {
      const client = fakeClient();
      const queries: string[] = [];
      client.call = (tool, args) => {
        client.calls.push({ tool, args });
        if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
        queries.push((args as { query: string }).query);
        return queries.length === 1
          ? Promise.reject(new ApiError(429, 'refused', 'Slow down.', undefined, undefined, 3))
          : Promise.resolve({ more: false, hits: [NOTE], vaults: ['eng'] } as never);
      };
      return { client, queries };
    }
    const PAUSED =
      'refused · Paused: the server asked to wait 3 seconds; you can search again then.';
    const advance = (ms: number) =>
      act(async () => {
        await vi.advanceTimersByTimeAsync(ms);
      });

    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
    });
    afterEach(() => {
      vi.useRealTimers();
    });

    it('pauses live search for the wait, then sends what was typed since', async () => {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      const { client, queries } = limited();
      renderApp(client);
      await screen.findByRole('heading', { name: 'Atlas', level: 1 });
      await user.keyboard('{Control>}k{/Control}');
      await user.keyboard('refund');
      // The server's message and code, and the wait, in words that stay put.
      const row = await screen.findByRole('option', { name: /Slow down\./ });
      expect(row).toHaveTextContent(PAUSED);
      expect(row).toHaveAttribute('aria-disabled', 'true');
      expect(queries).toEqual(['refund']);
      // More typing during the wait sends nothing.
      await user.keyboard(' window');
      await advance(1000);
      expect(queries).toEqual(['refund']);
      expect(screen.getByRole('option', { name: /Slow down\./ })).toHaveTextContent(PAUSED);
      // Once the wait is over, the query typed since is sent, without a keystroke.
      await advance(2500);
      await waitFor(() => {
        expect(queries).toEqual(['refund', 'refund window']);
      });
      expect(
        await screen.findByRole('option', { name: /The refund window is 30 days/ }),
      ).toBeInTheDocument();
      expect(screen.queryByRole('option', { name: /Slow down\./ })).toBeNull();
    });

    it('does nothing on Enter on the paused row', async () => {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      const { client, queries } = limited();
      renderApp(client);
      await screen.findByRole('heading', { name: 'Atlas', level: 1 });
      await user.keyboard('{Control>}k{/Control}');
      await user.keyboard('refund');
      const row = await screen.findByRole('option', { name: /Slow down\./ });
      for (let i = 0; i < 10 && row.getAttribute('aria-selected') !== 'true'; i += 1) {
        await user.keyboard('{ArrowDown}');
      }
      expect(row).toHaveAttribute('aria-selected', 'true');
      await user.keyboard('{Enter}');
      expect(screen.getByRole('dialog')).toBeInTheDocument();
      // Had Enter asked for a retry, the refused query would go out once the wait is over.
      const said = () =>
        screen.getAllByRole('status').filter((r) => r.textContent === 'You can search again now.');
      expect(said()).toHaveLength(0);
      await advance(5000);
      expect(queries).toEqual(['refund']);
      // The end of the wait is said once.
      expect(said()).toHaveLength(1);
      expect(screen.getByRole('option', { name: /Slow down\./ })).toHaveTextContent(
        'refused · Choose to search again',
      );
    });

    it('does not resend the refused query on its own; choosing the row does', async () => {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      const { client, queries } = limited();
      renderApp(client);
      await screen.findByRole('heading', { name: 'Atlas', level: 1 });
      await user.keyboard('{Control>}k{/Control}');
      await user.keyboard('refund');
      expect(await screen.findByRole('option', { name: /Slow down\./ })).toHaveTextContent(PAUSED);
      await advance(5000);
      expect(queries).toEqual(['refund']);
      const row = screen.getByRole('option', { name: /Slow down\./ });
      expect(row).toHaveTextContent('refused · Choose to search again');
      await user.click(row);
      await waitFor(() => {
        expect(queries).toEqual(['refund', 'refund']);
      });
      expect(
        await screen.findByRole('option', { name: /The refund window is 30 days/ }),
      ).toBeInTheDocument();
    });

    it('keeps what is left of the wait when the palette is closed and opened again', async () => {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      const { client, queries } = limited();
      renderApp(client);
      await screen.findByRole('heading', { name: 'Atlas', level: 1 });
      await user.keyboard('{Control>}k{/Control}');
      await user.keyboard('refund');
      await screen.findByRole('option', { name: /Slow down\./ });
      await advance(2000);
      await user.keyboard('{Escape}');
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      await user.keyboard('{Control>}k{/Control}');
      await user.keyboard('window');
      // Still paused, naming the whole wait the server asked for, and nothing sent.
      const row = await screen.findByRole('option', { name: /Slow down\./ });
      expect(row).toHaveTextContent(PAUSED);
      expect(queries).toEqual(['refund']);
      // About a second was left: the query goes out then, not three seconds later.
      await advance(1300);
      await waitFor(() => {
        expect(queries).toEqual(['refund', 'window']);
      });
    });
  });
});
