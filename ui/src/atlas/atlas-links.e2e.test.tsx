import '../test/classic-atlas';
// The atlas beside a selected note, in the whole app (design spec 8.1, 8.3, 9, 12): its
// lines, what a selected line's author had read ("Had read"), its [supersedes] steps
// both ways, and the folders of a vault past the 2,000-note cap.

import { act, cleanup, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type {
  Link,
  LinksArgs,
  NoteLoc,
  ReadResult,
  StatusResult,
  ToolName,
} from '../api/generated';
import { CHECKSUM, COMMIT, LINES, NOTE_TEXT } from '../provenance/testing';
import { SESSION, STATUS } from '../test/fixtures';
import { MEMORY_CAP } from './data';
import { answerFromWorld, makeFixtureWorld } from './fixture';
import { graphClient, quietCanvas, renderApp, type GraphClient } from './test-helpers';

const world = makeFixtureWorld(SESSION.vaults.read, 60);
const eng = world.vaults.find((v) => v.id === 'eng');
function must<T>(value: T | undefined): T {
  if (value === undefined) throw new Error('fixture too small');
  return value;
}
const withLines = eng?.notes.filter((n) => n.lines > 0) ?? [];
const first = must(withLines[0]);
const second = must(withLines[1]);

const at = (path: string, line: number, lineId: string): NoteLoc => ({
  vault: 'eng',
  note: path,
  checksum: CHECKSUM,
  lines: [line, line],
  line_id: lineId,
});

/** `read` of the first note: the shared four-line note, moved to eng. */
const READ: ReadResult = {
  loc: { vault: 'eng', note: first.path, checksum: CHECKSUM },
  text: NOTE_TEXT,
  truncated: false,
  lines: LINES.map((l) => ({
    ...l,
    loc: { ...l.loc, vault: 'eng', note: first.path },
    // Its replacements are lines of the same note, moved with it.
    ...(l.superseded_by
      ? { superseded_by: l.superseded_by.map((by) => ({ ...by, vault: 'eng', note: first.path })) }
      : {}),
  })),
};
const FIRST_LINE = LINES[0]?.loc.line_id ?? '';
const SECOND_LINE = LINES[1]?.loc.line_id ?? '';

/** `links` answers: the second note's line replaces the first's; the first line had read the second note and some code. */
function links(args: LinksArgs): { more: boolean; edges: Link[] } {
  if (args.kind?.includes('relation')) {
    return {
      more: false,
      edges: [
        {
          kind: 'relation',
          name: 'supersedes',
          from: at(second.path, 12, 'eeeeeeeeeeee'),
          to: at(first.path, 8, FIRST_LINE),
          depth: 1,
        },
        {
          kind: 'relation',
          name: 'depends_on',
          from: at(first.path, 14, 'ffffffffffff'),
          to: at(second.path, 1, 'aaaaaaaaaaaa'),
          depth: 1,
        },
      ],
    };
  }
  const from = at(first.path, 8, args.line_id ?? '');
  // The second line's author had read only code.
  if (args.line_id === SECOND_LINE) {
    return {
      more: false,
      edges: [
        {
          kind: 'evidence',
          from,
          to: { repo: 'acme/ledger', commit: COMMIT },
          depth: 1,
        },
      ],
    };
  }
  return {
    more: false,
    edges: [
      {
        kind: 'evidence',
        from,
        to: { vault: 'eng', note: second.path, checksum: CHECKSUM },
        depth: 1,
      },
      {
        kind: 'evidence',
        from,
        to: { repo: 'acme/payments', path: 'src/refund.rs', commit: COMMIT, lines: [1, 9] },
        depth: 1,
      },
      // A server would never send this; the page still never names it.
      {
        kind: 'evidence',
        from,
        to: { vault: 'team/secret', note: 'plans.md', checksum: CHECKSUM },
        depth: 1,
      },
    ],
  };
}

/** `client` with `read` and `links` answered by their arguments. */
function withTools(
  client: GraphClient,
  answers: { read?: ReadResult; links?: typeof links; status?: StatusResult } = {},
): GraphClient & { toolCalls: Array<[ToolName, unknown]> } {
  const toolCalls: Array<[ToolName, unknown]> = [];
  return {
    ...client,
    toolCalls,
    call: ((tool: ToolName, args: unknown) => {
      toolCalls.push([tool, args]);
      if (tool === 'read') return Promise.resolve(answers.read ?? READ);
      if (tool === 'links') return Promise.resolve((answers.links ?? links)(args as LinksArgs));
      if (tool === 'status' && answers.status) return Promise.resolve(answers.status);
      return Promise.reject(new Error(`no answer for ${tool}`));
    }) as GraphClient['call'],
  };
}

/** The tree: its rows are one flat list, each with its level. */
function treeOf() {
  return screen.getByRole('tree', { name: 'Vaults you can read' });
}

beforeEach(() => {
  quietCanvas();
});

describe('a selected note beside the atlas', () => {
  it('offers Inspector without blaming the cap when a complete vault lacks the note', async () => {
    const router = renderApp(graphClient({ world }), '/atlas?vault=eng&note=gone.md');
    const status = await screen.findByRole('status', { name: 'Linked note' });
    const link = await within(status).findByRole('link', { name: 'Open in Inspector' });
    expect(link).toHaveAttribute('href', '/inspect?vault=eng&note=gone.md');
    expect(status).toHaveTextContent('The linked note is not on this map.');
    expect(status).not.toHaveTextContent('loads up to');

    const source = must(eng?.sources[0]);
    await act(() => router.navigate(`/atlas?vault=eng&note=${encodeURIComponent(source.path)}`));
    expect(await within(status).findByText(/This link points to a source/)).toBeVisible();
    expect(status).not.toHaveTextContent('not on this map');
    expect(within(status).getByRole('link')).toHaveAttribute(
      'href',
      `/inspect?vault=eng&note=${encodeURIComponent(source.path)}`,
    );
  });

  it('waits a frame after focus and cancels the notice if the address changes', async () => {
    const client = graphClient({
      answer: (query) => {
        const graph = answerFromWorld(world, query);
        if (query.vault) graph.cut = true;
        return graph;
      },
    });
    const router = renderApp(client, '/atlas?vault=eng');
    await screen.findByText(/The server cut part of eng/);
    const status = screen.getByRole('status', { name: 'Linked note' });
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame'] });
    const cancel = vi.spyOn(window, 'cancelAnimationFrame');
    try {
      await act(() => router.navigate('/atlas?vault=eng&note=first.md'));
      expect(status).toBeEmptyDOMElement();
      await act(() => router.navigate('/atlas?vault=eng&note=second.md'));
      expect(cancel).toHaveBeenCalled();
      expect(status).toBeEmptyDOMElement();
      act(() => {
        vi.advanceTimersToNextFrame();
      });
      expect(status).toHaveTextContent('The server returned only part of this vault.');
      expect(within(status).getByRole('link')).toHaveAttribute(
        'href',
        '/inspect?vault=eng&note=second.md',
      );
    } finally {
      cancel.mockRestore();
      vi.useRealTimers();
    }
  });

  it('shows the replacement in this note with its source, then returns to the map in one click', async () => {
    const user = userEvent.setup();
    const client = withTools(graphClient({ world }));
    const router = renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}`);
    const list = await screen.findByRole('listbox', { name: `Lines of ${first.title}` });
    list.focus();
    // The line replaced comes last.
    await user.keyboard('{End}');
    const focus = within(await screen.findByRole('region', { name: 'Decision focus' }));
    expect(focus.getByText(/The window becomes 45 days/)).toBeVisible();
    expect(focus.getByText('Replaced by')).toBeVisible();
    expect(focus.getAllByText('Pricing review 2026-11-28').length).toBeGreaterThan(0);
    expect(list).toHaveFocus();
    expect(within(list).getAllByRole('option').at(-1)).toHaveTextContent(/superseded/);
    expect(await screen.findByRole('heading', { name: 'Replacements' })).toBeVisible();
    const live = screen.getByRole('status', { name: 'Line selection' });
    expect(live).toHaveTextContent('1 replacement.');
    expect(live).not.toHaveTextContent(/Pricing review/);
    await user.keyboard('{ArrowUp}');
    expect(screen.getByRole('status', { name: 'Line selection' })).toBe(live);
    expect(live).toHaveTextContent(/^Decision details below\.$/);
    expect(live).toHaveAttribute('aria-live', 'polite');
    await user.click(screen.getByRole('button', { name: 'Back to overview' }));
    expect(router.state.location.search).toBe('?vault=eng');
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(treeOf()).toContainElement(document.activeElement as HTMLElement);
  });

  it('says a line corrected on its first day was current that day only', async () => {
    const before = must(READ.lines?.[0]);
    const after = must(READ.lines?.[2]);
    const day = '2026-11-28';
    const client = withTools(graphClient({ world }), {
      read: {
        ...READ,
        text: NOTE_TEXT.replace('2026-11-01', day)
          .replace('2026-11-02', day)
          .replace('2026-11-30', day),
        lines: [
          { ...before, written: day, date: day, valid: { from: day, to: day } },
          { ...after, written: day },
        ],
      },
    });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`);
    const focus = await screen.findByRole('region', { name: 'Decision focus' });
    expect(focus).toHaveTextContent(
      'Current on 2026-11-28 only: a newer line replaces it that day',
    );
    expect(focus).not.toHaveTextContent('exclusive');
  });

  it('uses the replacement start even when the line has its own later end', async () => {
    const before = must(READ.lines?.[0]);
    const after = must(READ.lines?.[2]);
    const client = withTools(graphClient({ world }), {
      read: {
        ...READ,
        text: NOTE_TEXT.replace('[decision]', '[decision] @effective[2026-12-01,2026-12-31)'),
        lines: [{ ...before, valid: { from: '2026-12-01', to: '2026-12-31' } }, after],
      },
    });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`);
    const focus = await screen.findByRole('region', { name: 'Decision focus' });
    expect(focus).toHaveTextContent(
      'Never current: a newer line replaces it from 2026-11-28, and it would start on 2026-12-01',
    );
  });

  it('keeps evidence defects, dates and broken replacement pointers in focus', async () => {
    const after = must(READ.lines?.[2]);
    const client = withTools(graphClient({ world }), {
      read: {
        ...READ,
        lines: [
          {
            ...after,
            sources: [],
            pointers: after.pointers.map((p) => ({ ...p, resolved: false })),
          },
        ],
      },
    });
    renderApp(
      client,
      `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${after.loc.line_id}`,
    );
    const focus = await screen.findByRole('region', { name: 'Decision focus' });
    expect(focus).toHaveTextContent('Evidence defect · no evidence');
    expect(focus).toHaveTextContent('Written 2026-11-30');
    expect(focus).toHaveTextContent('Observed 2026-11-28');
    expect(focus).toHaveTextContent(`Replaces Refund window #${FIRST_LINE} (unresolved)`);
  });

  it.each([
    ['contradicts', 'contradiction', 'Contradicts'],
    ['endorses', 'endorsed', 'Endorses'],
  ] as const)('keeps the category and %s target in focus', async (type, category, label) => {
    const after = must(READ.lines?.[2]);
    const client = withTools(graphClient({ world }), {
      read: {
        ...READ,
        lines: [
          {
            ...after,
            category,
            pointers: after.pointers.map((p) => ({ ...p, type })),
          },
        ],
      },
    });
    renderApp(
      client,
      `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${after.loc.line_id}`,
    );
    const focus = await screen.findByRole('region', { name: 'Decision focus' });
    expect(focus).toHaveTextContent(`[${category}]`);
    expect(focus).toHaveTextContent(`${label} Refund window #${FIRST_LINE}`);
    expect(
      within(screen.getByRole('listbox')).getByRole('option', { selected: true }),
    ).toHaveTextContent(`[${category}]`);
  });

  it('lists affected work even when filtered off the map, excluding self-links', async () => {
    const user = userEvent.setup();
    const client = withTools(
      graphClient({
        world: {
          ...world,
          edges: [second, first].map((target) => ({
            kind: 'relation' as const,
            name: 'depends_on',
            from: { vault: 'eng', note: first.path },
            to: { vault: 'eng', note: target.path },
          })),
        },
      }),
    );
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`);
    const work = await screen.findByRole('region', { name: 'Related work' });
    await user.click(screen.getByRole('checkbox', { name: 'eng' }));
    expect(within(work).getAllByRole('listitem')).toHaveLength(1);
    const related = within(work).getByRole('button', { name: second.title });
    expect(related).toBeVisible();
    await user.click(related);
    expect(await screen.findByRole('heading', { level: 2, name: second.title })).toBeVisible();
    expect(screen.getByRole('checkbox', { name: 'eng' })).not.toBeChecked();
  });

  it.each([false, true])(
    'distinguishes an unloaded neighbour vault from a cut selection (cut=%s)',
    async (cut) => {
      const client = withTools(
        graphClient({
          answer: (query) => {
            const answer = answerFromWorld({ ...world, edges: [] }, query);
            return query.vault === 'eng' && cut ? { ...answer, cut: true } : answer;
          },
        }),
      );
      renderApp(
        client,
        `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`,
      );
      const focus = within(await screen.findByRole('region', { name: 'Decision focus' }));
      if (cut) expect(focus.getByText(/Only part of this vault/)).toBeVisible();
      else {
        expect(focus.queryByRole('region', { name: 'Related work' })).toBeNull();
        expect(focus.getByText(/other vaults/)).toBeVisible();
      }
    },
  );

  it('explains a replacement lacking an id and returns to the old option on Escape', async () => {
    const user = userEvent.setup();
    const before = must(READ.lines?.[0]);
    const client = withTools(graphClient({ world }), {
      read: {
        ...READ,
        lines: [
          {
            ...before,
            superseded_by: [{ vault: 'eng', note: second.path, checksum: CHECKSUM, cut: true }],
          },
        ],
      },
    });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`);
    const list = await screen.findByRole('listbox');
    const option = within(list).getByRole('option', { selected: true });
    list.focus();
    expect(screen.getByText(/Some replacement details are unavailable/)).toBeVisible();
    const scroll = vi.spyOn(option, 'scrollIntoView');
    await user.keyboard('{Escape}');
    await waitFor(() => expect(scroll).toHaveBeenCalledWith({ block: 'nearest' }));
    expect(option).toHaveAttribute('aria-selected', 'false');
  });

  it('marks a successor that also ended and verifies the identity of another choice', async () => {
    const user = userEvent.setup();
    const before = must(READ.lines?.[0]);
    const after = must(READ.lines?.[2]);
    const stale = at(second.path, 15, 'aaaaaaaaaaaa');
    const client = withTools(graphClient({ world }), {
      read: {
        ...READ,
        lines: [
          { ...before, superseded_by: [after.loc, stale] },
          { ...after, valid: { from: '2026-11-28', to: '2026-12-01' }, superseded_by: [stale] },
        ],
      },
    });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`);
    const focus = within(await screen.findByRole('region', { name: 'Decision focus' }));
    expect(focus.getAllByText(/superseded/)).toHaveLength(2);
    expect(focus.getByText(/until 2026-12-01/)).toBeVisible();
    await user.selectOptions(focus.getByRole('combobox'), '1');
    // The read returns the first note again, not the named span of the second.
    expect(await focus.findByRole('link', { name: 'Find replacement in Inspector' })).toBeVisible();
    expect(focus.queryByText(/The window becomes/)).toBeNull();
  });

  it('keeps the vault and restores a visible tree row when filters hid the selection', async () => {
    const user = userEvent.setup();
    const router = renderApp(
      withTools(graphClient({ world })),
      `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`,
    );
    const back = await screen.findByRole('button', { name: 'Back to overview' });
    await user.click(screen.getByRole('checkbox', { name: 'eng' }));
    expect(
      within(treeOf()).queryByRole('treeitem', { name: new RegExp('^' + first.title + ',') }),
    ).toBeNull();
    await user.click(back);
    expect(router.state.location.search).toBe('?vault=eng');
    expect(within(treeOf()).getByRole('treeitem', { name: /^eng,/ })).toHaveFocus();
  });

  it('returns focus to the Vaults control on narrow screens', async () => {
    const user = userEvent.setup();
    renderApp(
      withTools(graphClient({ world })),
      `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`,
    );
    const back = await screen.findByRole('button', { name: 'Back to overview' });
    const vaults = screen.getByRole('button', { name: 'Vaults' });
    Object.defineProperty(vaults, 'offsetWidth', { value: 70 });
    await user.click(back);
    expect(vaults).toHaveFocus();
  });

  it('reads the exact replacement span and its source without moving to a different note', async () => {
    const user = userEvent.setup();
    const by = at(second.path, 12, 'eeeeeeeeeeee');
    const before = must(READ.lines?.[0]);
    const after = must(READ.lines?.[2]);
    const selected = { ...before, superseded_by: [{ ...by, vault: 'secret' }, by] };
    const base = withTools(graphClient({ world }), { read: { ...READ, lines: [selected] } });
    const client = {
      ...base,
      call: ((tool: ToolName, args: LinksArgs) => {
        if (tool === 'read' && args.note !== first.path) {
          base.toolCalls.push([tool, args]);
          if (args.note === second.path)
            return Promise.resolve({
              loc: by,
              lines: [{ ...after, loc: by }],
              text: '- [supersedes] New terms #stated',
              truncated: false,
            });
          return Promise.resolve({
            loc: { vault: 'eng', note: 'sources/review.md', checksum: CHECKSUM },
            text: 'Approved in the review',
            truncated: true,
          });
        }
        return base.call(tool as never, args as never);
      }) as GraphClient['call'],
    };
    const path = `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`;
    const router = renderApp(client, path);
    const focus = within(await screen.findByRole('region', { name: 'Decision focus' }));
    expect(await focus.findByText('New terms')).toBeVisible();
    expect(focus.getByRole('link', { name: `${second.path} #eeeeeeeeeeee` })).toHaveAttribute(
      'href',
      expect.stringContaining('line=eeeeeeeeeeee'),
    );
    expect(base.toolCalls).toContainEqual([
      'read',
      { vault: 'eng', note: second.path, lines: [12, 12], verbosity: 'detailed' },
    ]);
    expect(focus.queryByRole('combobox')).toBeNull();
    const sources = focus.getAllByRole('button', { name: 'Pricing review 2026-11-28' });
    await user.click(must(sources[1]));
    expect(await focus.findByText('Approved in the review')).toBeVisible();
    expect(focus.getByText(/Only the beginning/)).toBeVisible();
    expect(base.toolCalls).toContainEqual([
      'read',
      { vault: 'eng', note: 'Pricing review 2026-11-28', max_lines: 20 },
    ]);
    expect(base.toolCalls.some(([, args]) => (args as LinksArgs).vault === 'secret')).toBe(false);
    expect(router.state.location.pathname + router.state.location.search).toBe(path);
    await user.keyboard('{Escape}');
    expect(screen.getByRole('listbox')).toHaveFocus();
    expect(screen.queryByRole('region', { name: 'Decision focus' })).toBeNull();
  });

  it('asks for a line only while none is selected, and then shows when it holds first', async () => {
    const user = userEvent.setup();
    // What the page is asked to bring into sight: the row, then the start of its card.
    const shown: Element[] = [];
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (
      this: Element,
    ) {
      shown.push(this);
    });
    try {
      renderApp(
        withTools(graphClient({ world })),
        `/atlas?vault=eng&note=${encodeURIComponent(first.path)}`,
      );
      const list = await screen.findByRole('listbox', { name: `Lines of ${first.title}` });
      const hint = 'Select a line to see its evidence and what changed.';
      expect(screen.getByText(hint)).toBeVisible();
      expect(list).toHaveAccessibleDescription(hint);

      for (const [key, words, dated] of [
        ['{End}', /^The refund window is 30 days/, true],
        // This line has no dates.
        ['{ArrowUp}', /^Customers asked about it/, false],
      ] as const) {
        shown.length = 0;
        list.focus();
        await user.keyboard(key);
        const focus = within(await screen.findByRole('region', { name: 'Decision focus' }));
        expect(screen.queryByText(hint)).toBeNull();
        expect(list).not.toHaveAttribute('aria-describedby');
        // The list has said the sentence, so the card starts with what is new.
        const sentence = must(focus.getAllByText(words)[0]);
        const start = dated
          ? must(focus.getByText('Current 2026-11-01 until 2026-11-28').closest('p') ?? undefined)
          : sentence;
        if (dated) {
          expect(start).toHaveTextContent(/^Current .*Written .*Observed /);
          expect(start.compareDocumentPosition(sentence)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
        }
        const panel = must(list.closest('aside') ?? undefined);
        // Once each: Strict Mode runs the effect of a new card twice.
        expect([...new Set(shown.filter((part) => panel.contains(part)))]).toEqual([
          within(list).getByRole('option', { selected: true }),
          start,
        ]);
      }
      expect(scroll).toHaveBeenLastCalledWith({ block: 'nearest' });

      await user.keyboard('{Escape}');
      expect(screen.getByText(hint)).toBeVisible();
      expect(list).toHaveAccessibleDescription(hint);
    } finally {
      scroll.mockRestore();
    }
  });

  it('lists its lines, its replacements both ways, and what a selected line’s author had read', async () => {
    const user = userEvent.setup();
    const client = withTools(graphClient({ world }));
    const router = renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}`);
    const search = () => Object.fromEntries(new URLSearchParams(router.state.location.search));
    await screen.findByRole('heading', { name: first.title, level: 2 });

    const lines = await screen.findByRole('listbox', { name: `Lines of ${first.title}` });
    const options = within(lines).getAllByRole('option');
    expect(options).toHaveLength(4);
    expect(options.every((o) => o.getAttribute('aria-selected') === 'false')).toBe(true);
    // Those that hold come first, as the file has them, and the one replaced last.
    // Each starts with its words.
    const inOrder = () => {
      for (const [i, words] of [
        /^Refunds go through/,
        /^The window becomes 45 days/,
        /^Customers asked about it/,
        /^The refund window is 30 days.*superseded/,
      ].entries())
        expect(options[i]).toHaveTextContent(words);
    };
    inOrder();

    // Supersedes from links, both ways; a depends_on is not a replacement.
    const replaced = await screen.findByRole('button', {
      name: new RegExp(`Replaced by.*${second.title}`),
    });
    expect(replaced).toBeVisible();
    expect(screen.queryByRole('button', { name: /^Replaces/ })).toBeNull();
    expect(client.toolCalls).toContainEqual([
      'links',
      { vault: 'eng', note: first.path, kind: ['relation'], direction: 'both', limit: 200 },
    ]);

    // No line selected: nothing about evidence is asked or shown.
    expect(client.toolCalls.some(([, a]) => (a as LinksArgs).kind?.includes('evidence'))).toBe(
      false,
    );
    expect(screen.queryByRole('heading', { name: /^Had read/ })).toBeNull();

    // Selecting a line puts it in the address and lists what its author had read.
    await user.click(options.at(-1) as HTMLElement);
    expect(search()['line']).toBe(FIRST_LINE);
    expect(options.at(-1)).toHaveAttribute('aria-selected', 'true');
    // The shorter rows beside a selected line too.
    inOrder();
    expect(await screen.findByRole('heading', { name: 'Had read 1 note' })).toBeVisible();
    expect(client.toolCalls).toContainEqual([
      'links',
      {
        vault: 'eng',
        note: first.path,
        line_id: FIRST_LINE,
        kind: ['evidence'],
        direction: 'out',
        limit: 200,
      },
    ]);
    const had = screen
      .getByRole('heading', { name: 'Had read 1 note' })
      .closest('section') as HTMLElement;
    expect(within(had).getByRole('button', { name: new RegExp(second.title) })).toBeVisible();
    expect(had).toHaveTextContent(`acme/payments · src/refund.rs:1-9 @ ${COMMIT.slice(0, 12)}`);
    expect(document.body).not.toHaveTextContent('secret');

    // The arrows move the selection, replacing the address entry, and what is listed
    // follows the line.
    expect(router.state.historyAction).toBe('PUSH');
    // The click left focus on the list, so the arrows go on from there.
    expect(lines).toHaveFocus();
    await user.keyboard('{Home}');
    expect(search()['line']).toBe(SECOND_LINE);
    expect(router.state.historyAction).toBe('REPLACE');
    expect(lines).toHaveAttribute('aria-activedescendant', options[0]?.id);
    expect(await screen.findByRole('heading', { name: 'Had read 0 notes' })).toBeVisible();
    expect(client.toolCalls).toContainEqual([
      'links',
      expect.objectContaining({ line_id: SECOND_LINE, kind: ['evidence'] }),
    ]);
    const now = screen
      .getByRole('heading', { name: 'Had read 0 notes' })
      .closest('section') as HTMLElement;
    expect(now).toHaveTextContent(`acme/ledger @ ${COMMIT.slice(0, 12)}`);
    expect(within(now).queryByRole('button', { name: new RegExp(second.title) })).toBeNull();

    // Escape lets go of the line first, then of the note.
    await user.keyboard('{Escape}');
    expect(search()['line']).toBeUndefined();
    expect(search()['note']).toBe(first.path);
    await user.keyboard('{Escape}');
    expect(search()['note']).toBeUndefined();
  });

  it('names a repository on this disk by its folder, in what was read and what is anchored', async () => {
    const local = 'localhost/home/ada/work/payments';
    const other = 'localhost/home/ada/archive/payments';
    const anchor = `code://${local}/src/refund.rs#check@${COMMIT}`;
    const client = withTools(graphClient({ world }), {
      status: {
        ...STATUS,
        repos: [local, other].map((repo) => ({ repo, ref: 'main', lag_seconds: 0 })),
      },
      read: {
        ...READ,
        lines: (READ.lines ?? []).map((l) => ({
          ...l,
          anchors: [{ anchor, line: 8, drift: 'none', basis: 'symbol' }],
        })),
      },
      links: (args) => ({
        more: false,
        edges: args.kind?.includes('evidence')
          ? [
              {
                kind: 'evidence',
                from: at(first.path, 8, args.line_id ?? ''),
                to: { repo: local, path: 'src/refund.rs', commit: COMMIT },
                depth: 1,
              },
            ]
          : [],
      }),
    });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`);
    const short = COMMIT.slice(0, 12);
    const read = await screen.findByText(`work/payments · src/refund.rs @ ${short}`);
    expect(read).toHaveAttribute('title', local);
    const focus = within(await screen.findByRole('region', { name: 'Decision focus' }));
    const [link] = await focus.findAllByRole('link', {
      name: `work/payments/src/refund.rs#check@${short}`,
    });
    expect(link).toHaveAttribute('title', anchor);
  });

  it('opens on the line the address names, and Back returns to the note alone', async () => {
    const user = userEvent.setup();
    const client = withTools(graphClient({ world }));
    const router = renderApp(
      client,
      `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${SECOND_LINE}`,
    );
    const lines = await screen.findByRole('listbox', { name: `Lines of ${first.title}` });
    await waitFor(() => {
      expect(within(lines).getAllByRole('option')[0]).toHaveAttribute('aria-selected', 'true');
    });
    expect(await screen.findByRole('heading', { name: 'Had read 0 notes' })).toBeVisible();
    await user.click(within(lines).getAllByRole('option').at(-1) as HTMLElement);
    expect(await screen.findByRole('heading', { name: 'Had read 1 note' })).toBeVisible();
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe(FIRST_LINE);
    act(() => {
      void router.navigate(-1);
    });
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('line')).toBe(SECOND_LINE);
    });
  });
});

describe('the day the lines are ordered and marked for', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  /** Today's line of 30 days, until the 26th, and the one of 45 days from then on. */
  const [today, , next] = READ.lines ?? [];
  const moved = (written?: string): ReadResult => ({
    ...READ,
    lines: [
      { ...must(today), valid: { from: '2026-12-01', to: '2026-12-26' } },
      { ...must(next), valid: { from: '2026-12-26' }, ...(written ? { written } : {}) },
    ],
  });
  const days = async () =>
    within(await screen.findByRole('listbox', { name: `Lines of ${first.title}` }))
      .getAllByRole('option')
      .map((o) => /30 days|45 days/.exec(o.textContent)?.[0]);

  it('moves on at midnight while the map is open, with nothing read again', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'setTimeout', 'clearTimeout'],
      now: new Date(2026, 11, 25, 23, 58),
      shouldAdvanceTime: true,
    });
    const client = withTools(graphClient({ world }), { read: moved() });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}`);
    // The correction starts tomorrow, so today's line is still the one to read.
    expect(await days()).toEqual(['30 days', '45 days']);
    const list = screen.getByRole('listbox', { name: `Lines of ${first.title}` });
    const marks = () => list.querySelectorAll('[data-mark="superseded"], .line-through').length;
    expect(marks()).toBe(0);
    const reads = () => client.toolCalls.filter(([tool]) => tool === 'read').length;
    const before = reads();
    act(() => {
      vi.advanceTimersByTime(3 * 60_000);
    });
    expect(await days()).toEqual(['45 days', '30 days']);
    expect(marks()).toBe(2);
    expect(reads()).toBe(before);
  });

  it('gives the day of a replacement still to come, and calls nothing superseded', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 11, 25, 12) });
    // The map counts what is recorded, whatever its date.
    const counted = structuredClone(world);
    const note = counted.vaults
      .find((v) => v.id === 'eng')
      ?.notes.find((n) => n.path === first.path);
    must(note).superseded = 1;
    const client = withTools(graphClient({ world: counted }), {
      read: moved(),
      links: () => ({ more: false, edges: [] }),
    });
    const router = renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}`);
    const panel = await screen.findByRole('complementary', { name: first.title });
    expect(await days()).toEqual(['30 days', '45 days']);
    expect(panel).not.toHaveTextContent('superseded');
    const line = `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`;
    await act(() => router.navigate(line));
    const focus = await screen.findByRole('region', { name: 'Decision focus' });
    expect(focus).toHaveTextContent('Current 2026-12-01 until 2026-12-26');
    expect(within(focus).getByText('Will be replaced from 2026-12-26 by')).toBeVisible();
    expect(within(focus).queryByText('Replaced by')).toBeNull();
    expect(focus).toHaveTextContent('The window becomes 45 days');
    expect(screen.getByRole('status', { name: 'Line selection' })).toHaveTextContent(
      /^Decision details below\. Will be replaced from 2026-12-26\.$/,
    );
    expect(panel).not.toHaveTextContent('superseded');
  });

  it('shows the replacement that holds before one still to come', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 11, 25, 12) });
    const [old, , now] = READ.lines ?? [];
    const coming = { ...must(now), loc: at(first.path, 11, 'cccccccccccc') };
    const client = withTools(graphClient({ world }), {
      read: {
        ...READ,
        lines: [
          {
            ...must(old),
            valid: { from: '2026-11-01', to: '2026-11-28' },
            superseded_by: [coming.loc, must(now).loc],
          },
          { ...must(now), valid: { from: '2026-11-28' } },
          { ...coming, valid: { from: '2027-01-14' } },
        ],
      },
    });
    const user = userEvent.setup();
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`);
    const focus = await screen.findByRole('region', { name: 'Decision focus' });
    expect(within(focus).getByText('Replaced by')).toBeVisible();
    expect(within(focus).getByText('superseded')).toBeVisible();
    const choose = within(focus).getByRole('combobox', { name: 'Replacement' });
    expect(choose).toHaveDisplayValue(/^2 of 2/);
    await user.selectOptions(choose, '0');
    expect(within(focus).getByText('Will be replaced from 2027-01-14 by')).toBeVisible();
  });

  it('shows the replacement that starts soonest when none has started', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 11, 25, 12) });
    const [old, , next] = READ.lines ?? [];
    const last = { ...must(next), loc: at(first.path, 11, 'cccccccccccc') };
    const client = withTools(graphClient({ world }), {
      read: {
        ...READ,
        lines: [
          {
            ...must(old),
            valid: { from: '2026-12-01', to: '2027-01-14' },
            superseded_by: [last.loc, must(next).loc],
          },
          { ...must(next), valid: { from: '2027-01-14' } },
          { ...last, valid: { from: '2027-02-01' } },
        ],
      },
    });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`);
    const focus = await screen.findByRole('region', { name: 'Decision focus' });
    expect(focus).toHaveTextContent('Current 2026-12-01 until 2027-01-14');
    expect(within(focus).getByText('Will be replaced from 2027-01-14 by')).toBeVisible();
  });

  it('says the same of a replacement in another note, also where that note is listed', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 11, 25, 12) });
    const by = at(second.path, 12, 'eeeeeeeeeeee');
    const old = { ...must(today), superseded_by: [by] };
    const show = (to: string) => {
      const client = withTools(graphClient({ world }), {
        read: { ...READ, lines: [{ ...old, valid: { from: '2026-12-01', to } }] },
      });
      return renderApp(
        client,
        `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}`,
      );
    };
    show('2027-01-14');
    const focus = await screen.findByRole('region', { name: 'Decision focus' });
    expect(within(focus).getByText('Will be replaced from 2027-01-14 by')).toBeVisible();
    const listed = await screen.findByRole('region', { name: 'Replacements' });
    expect(listed).toHaveTextContent('Will be replaced from 2027-01-14 by#eeeeeeeeeeee');
    cleanup();
    show('2026-12-25');
    expect(await screen.findByRole('region', { name: 'Replacements' })).toHaveTextContent(
      'Replaced by#eeeeeeeeeeee',
    );
  });

  it('is the server’s where it is a day ahead of the reader', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 11, 25, 20) });
    const client = withTools(graphClient({ world }), { read: moved('2026-12-26') });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}`);
    expect(await days()).toEqual(['45 days', '30 days']);
  });
});

describe('a call refused for a while', () => {
  it('keeps Try again for the lines idle until the server’s wait has passed', async () => {
    const user = userEvent.setup();
    let refuse = true;
    const base = withTools(graphClient({ world }));
    const client = {
      ...base,
      call: ((tool: ToolName, args: unknown) => {
        if (tool === 'read' && refuse) {
          base.toolCalls.push([tool, args]);
          return Promise.reject(
            new ApiError(429, 'refused', 'Too many requests.', undefined, undefined, 1),
          );
        }
        return base.call(tool as never, args as never);
      }) as GraphClient['call'],
    };
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}`);
    const failed = await screen.findByText(/The lines could not be loaded/);
    const again = within(failed).getByRole('button', { name: 'Try again' });
    expect(again).toHaveAttribute('aria-disabled', 'true');
    expect(again).toHaveAccessibleDescription(
      'The server asked to wait 1 second before trying again.',
    );
    refuse = false;
    const reads = () => base.toolCalls.filter(([tool]) => tool === 'read').length;
    const asked = reads();
    await user.click(again);
    expect(reads()).toBe(asked);
    await waitFor(
      () => {
        expect(again).not.toHaveAttribute('aria-disabled');
      },
      { timeout: 3000 },
    );
    expect(screen.getByText('You can try again now.')).toHaveAttribute('role', 'status');
    await user.click(again);
    expect(await screen.findByRole('listbox', { name: `Lines of ${first.title}` })).toBeVisible();
  });
});

describe('a note on a past date', () => {
  it('keeps the selected date on source links and leaves future replacements out of focus', async () => {
    const client = withTools(graphClient({ world }));
    renderApp(
      client,
      `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}&as_of=2026-11-25`,
    );
    const focus = within(await screen.findByRole('region', { name: 'Decision focus' }));
    expect(focus.queryByText('Replaced by')).toBeNull();
    expect(focus.getByText('From 2026-11-01')).toBeVisible();
    expect(focus.getByRole('link', { name: 'Pricing review 2026-11-28' })).toHaveAttribute(
      'href',
      '/inspect?vault=eng&note=Pricing+review+2026-11-28&as_of=2026-11-25',
    );
    expect(
      client.toolCalls.every(
        ([tool, args]) => tool !== 'read' || (args as LinksArgs).note === first.path,
      ),
    ).toBe(true);
  });

  it('distinguishes a replacement outside the historical read from an unreplaced line', async () => {
    const before = must(READ.lines?.[0]);
    const client = withTools(graphClient({ world }), {
      read: {
        ...READ,
        lines: [
          {
            ...before,
            valid: { from: '2026-11-01' },
            superseded_by: [at(second.path, 12, 'eeeeeeeeeeee')],
          },
        ],
      },
    });
    renderApp(
      client,
      `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&line=${FIRST_LINE}&as_of=2026-11-25`,
    );
    expect(await screen.findByText(/outside the lines shown/)).toBeVisible();
    expect(await screen.findByRole('heading', { name: 'Replacements' })).toBeVisible();
  });

  it('lists the lines that held that day, reading the note without as_of', async () => {
    // The first line has no end date of its own: only when its replacement (the third
    // line, from the 28th) starts says it was not yet replaced on the 25th.
    const lines = (READ.lines ?? []).map((l, i) =>
      i === 0 ? { ...l, valid: { from: '2026-11-01' } } : l,
    );
    const client = withTools(graphClient({ world }), { read: { ...READ, lines } });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&as_of=2026-11-25`);
    const list = await screen.findByRole('listbox', { name: `Lines of ${first.title}` });
    // Held on the 25th: the first and the second (from the 20th). Not the third, which
    // holds from the 28th, nor the undated fourth, which GET /api/graph does not count
    // on a past date either.
    const options = within(list).getAllByRole('option');
    expect(options).toHaveLength(2);
    expect(list).not.toHaveTextContent('The window becomes 45 days');
    expect(list).not.toHaveTextContent('Customers asked about it');
    expect(options[0]?.querySelector('[data-mark="superseded"]')).toBeNull();
    const reads = client.toolCalls.filter(([tool]) => tool === 'read');
    expect(reads.length).toBeGreaterThan(0);
    for (const [, args] of reads) expect(args).not.toHaveProperty('as_of');
  });

  it('reads a time as the UTC day it falls on, as the graph counts it', async () => {
    const lines = (READ.lines ?? []).map((l, i) =>
      i === 0 ? { ...l, valid: { from: '2026-11-01' } } : l,
    );
    const client = withTools(graphClient({ world }), { read: { ...READ, lines } });
    // 23:30 on the 27th at -02:00 is the 28th in UTC: the third line, and its
    // replacement of the first, already hold.
    const asOf = encodeURIComponent('2026-11-27T23:30:00-02:00');
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}&as_of=${asOf}`);
    const list = await screen.findByRole('listbox', { name: `Lines of ${first.title}` });
    await waitFor(() => {
      expect(within(list).getAllByRole('option')).toHaveLength(3);
    });
    expect(list).toHaveTextContent('The window becomes 45 days');
    expect(
      within(list).getAllByRole('option').at(-1)?.querySelector('[data-mark="superseded"]'),
    ).not.toBeNull();
  });

  it('marks a line replaced once its replacement holds', async () => {
    const client = withTools(graphClient({ world }));
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}`);
    const list = await screen.findByRole('listbox', { name: `Lines of ${first.title}` });
    expect(
      within(list).getAllByRole('option').at(-1)?.querySelector('[data-mark="superseded"]'),
    ).not.toBeNull();
  });
});

describe('a long note, or one with many relations', () => {
  it('says the lines were cut, and that replacements may be past what was listed', async () => {
    const client = withTools(graphClient({ world }), {
      read: { ...READ, truncated: true, next: [2001, 4000] },
      links: (args) =>
        args.kind?.includes('relation')
          ? {
              more: true,
              edges: [
                {
                  kind: 'relation',
                  name: 'depends_on',
                  from: at(first.path, 14, 'ffffffffffff'),
                  to: at(second.path, 1, 'aaaaaaaaaaaa'),
                  depth: 1,
                },
              ],
            }
          : { more: false, edges: [] },
    });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(first.path)}`);
    expect(
      await screen.findByText(/The note is longer than one read: only its first lines are listed/),
    ).toBeVisible();
    expect(client.toolCalls).toContainEqual([
      'read',
      expect.objectContaining({ note: first.path, max_lines: 2000, verbosity: 'detailed' }),
    ]);
    const replacements = await screen.findByRole('heading', { name: 'Replacements' });
    expect(replacements.closest('section')).toHaveTextContent(
      'some replacements may not be listed',
    );
    expect(screen.queryByRole('button', { name: /^Replace/ })).toBeNull();
  });
});

describe('a vault past the 2,000-note cap', () => {
  const big = makeFixtureWorld(SESSION.vaults.read, 5200);
  const huge = big.vaults.find((v) => v.notes.length > MEMORY_CAP);
  if (!huge) throw new Error('no vault past the cap');
  const counts = new Map<string, number>();
  for (const n of huge.notes) {
    const top = n.path.includes('/') ? (n.path.split('/')[0] ?? '') : '';
    counts.set(top, (counts.get(top) ?? 0) + 1);
  }

  it('offers the linked note in Inspector when the map stops just before it', async () => {
    const outside = must(huge.notes[MEMORY_CAP]);
    const inside = must(huge.notes[MEMORY_CAP - 1]);
    const selection = new URLSearchParams({
      vault: huge.id,
      note: outside.path,
      decision: SECOND_LINE,
      line: FIRST_LINE,
      source: 'sources/a & b.md',
      as_of: '2025-06-01',
    });
    let release: (() => void) | undefined;
    const client = graphClient({
      answer: async (query) => {
        if (query.cursor && !release) {
          await new Promise<void>((resolve) => {
            release = resolve;
          });
        }
        return answerFromWorld(big, query, { pageSize: 500 });
      },
    });
    const router = renderApp(client, `/atlas?${selection.toString()}&compare=open`);
    await waitFor(() => expect(release).toBeDefined());
    const status = screen.getByRole('status', { name: 'Linked note' });
    expect(status).toBeEmptyDOMElement();
    act(() => release?.());

    const link = await within(status).findByRole('link', { name: 'Open in Inspector' });
    expect(link).toBeVisible();
    expect(link).toHaveAttribute('href', `/inspect?${selection.toString()}`);
    expect(status).toHaveTextContent('The linked note is not on this map.');
    expect(status).toHaveTextContent(`Atlas loads up to ${MEMORY_CAP.toLocaleString()} notes`);
    expect(status.closest('[data-atlas-held]')).toHaveAttribute(
      'data-atlas-held',
      String(MEMORY_CAP),
    );

    selection.set('note', inside.path);
    await act(() => router.navigate(`/atlas?${selection.toString()}`));
    expect(await screen.findByRole('heading', { name: inside.title })).toBeVisible();
    expect(status).toBeEmptyDOMElement();
  });

  it('mentions a folder limit only for a note outside the loaded folder', async () => {
    const user = userEvent.setup();
    const router = renderApp(graphClient({ world: big }), `/atlas?vault=${huge.id}&note=gone.md`);
    const status = await screen.findByRole('status', { name: 'Linked note' });
    await within(status).findByText(/Atlas loads up to/);
    const folder = must([...counts.keys()].find((path) => path !== ''));
    await user.selectOptions(
      screen.getByRole('combobox', { name: `Folder in ${huge.id}` }),
      folder,
    );
    expect(await within(status).findByText(/Only one folder/)).toBeVisible();
    await act(() => router.navigate(`/atlas?vault=${huge.id}&note=${folder}/gone.md`));
    expect(await within(status).findByText(/The linked note is not on this map/)).toBeVisible();
    expect(status).not.toHaveTextContent('Only one folder');
  });

  it('names every folder, with its count, and loads one the cap kept out', async () => {
    const user = userEvent.setup();
    const client = graphClient({ world: big, pageSize: 500 });
    renderApp(client, `/atlas?vault=${encodeURIComponent(huge.id)}`);
    const vault = await within(
      await screen.findByRole('tree', { name: 'Vaults you can read' }),
    ).findByRole('treeitem', { name: new RegExp(`^${huge.id}, `) });
    await waitFor(() => {
      expect(vault).toHaveAttribute('aria-expanded', 'true');
      expect(vault).not.toHaveAttribute('aria-busy');
    });
    expect(await screen.findByText(/Pick a folder in Filters to draw the rest/)).toBeVisible();

    // Filters list every folder of the vault, held or not, with its count.
    const select = screen.getByRole('combobox', { name: `Folder in ${huge.id}` });
    const named = within(select)
      .getAllByRole('option')
      .map((o) => o.textContent);
    const expected = [...counts.entries()]
      .sort(([a], [b]) => (a < b ? -1 : 1))
      .map(([path, n]) => `${path || 'Top level'} (${n.toLocaleString()})`);
    expect(named).toEqual(['All folders', ...expected]);

    // A folder the cap cut short says so.
    const cut = within(treeOf()).getAllByRole('treeitem', { name: /, partial, / });
    expect(cut.length).toBeGreaterThan(0);
    expect(cut[0]).toHaveAccessibleDescription(/Only part of its [\d,]+ notes are loaded/);

    // The tree names the folders the cap kept out, and Enter loads one.
    const unloaded = within(treeOf()).getAllByRole('treeitem', { name: /, not loaded, / });
    expect(unloaded.length).toBeGreaterThan(0);
    const row = unloaded[0] as HTMLElement;
    const path = (row.getAttribute('aria-label') ?? '').split(',')[0] ?? '';
    expect(row).toHaveAccessibleDescription(/Press Enter to load this folder/);
    row.focus();
    await user.keyboard('{Enter}');
    await waitFor(() => {
      expect(client.graphCalls.at(-1)).toMatchObject({ vault: huge.id, folder: path });
    });
    const loaded = await within(treeOf()).findByRole('treeitem', {
      name: `${path}, ${(counts.get(path) ?? 0).toLocaleString()} notes`,
    });
    expect(loaded).toHaveAttribute('aria-expanded');
    expect(select).toHaveValue(path);
    // The folder filter now hides the other folders in the tree, as it hides their
    // notes; Filters still names every one, so another can be picked.
    expect(within(treeOf()).queryAllByRole('treeitem', { name: /, not loaded, / })).toEqual([]);
    expect(
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(named);
    // Listed whole again, up to the cap: the folders it kept out are named again.
    const before = client.graphCalls.length;
    await user.click(screen.getAllByRole('button', { name: 'Clear filters' })[0] as HTMLElement);
    await waitFor(
      () => {
        expect(client.graphCalls.slice(before)).toContainEqual({ vault: huge.id });
        expect(
          within(treeOf()).getAllByRole('treeitem', { name: /, not loaded, / }).length,
        ).toBeGreaterThan(0);
      },
      { timeout: 3000 },
    );
  });
});
