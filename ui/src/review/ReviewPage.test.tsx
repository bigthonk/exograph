import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, RouterProvider, Routes, createMemoryRouter, useLocation } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, type SessionInfo } from '../api/client';
import type {
  CorrectionDraft,
  Lines,
  ObsLine,
  Review,
  ReviewItem,
  Session,
} from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { ThemeProvider } from '../theme/theme';
import { appendResult, fakeApi, signedIn, WRITER } from '../compose/testing';
import { forgetVaultSources } from '../compose/useVaultSources';
import {
  ANCHOR,
  CHECKSUM,
  LINES,
  NOTE,
  NOTE_READ,
  NOTE_TEXT,
  noteLoc,
  obsLine,
  VAULT,
} from '../provenance/testing';
import { SESSION_REFRESH_MS } from '../compose/useComposer';
import { publishMemoryChange } from '../live/changes';
import ReviewPage, { INDEX_POLL_MS, INDEX_WAIT_MS } from './ReviewPage';

const RAW = NOTE_TEXT.split('\n');

const DEFECT: ReviewItem = {
  kind: 'defect',
  vault: VAULT,
  note: NOTE,
  line_id: '0f1e2d3c4b5a',
  reason: 'no provenance tag',
  text: RAW[10] ?? '',
  provenance: null,
};
const DRIFT: ReviewItem = {
  kind: 'drift',
  vault: VAULT,
  note: NOTE,
  line_id: '7eb7bae91f7a',
  reason: 'changed',
  text: RAW[8] ?? '',
  provenance: 'inferred',
};
const INFERENCE: ReviewItem = {
  kind: 'inference',
  vault: 'org',
  note: 'people/teams.md',
  line_id: 'abcdefabcdef',
  reason: 'unreviewed #hunch',
  text: '- [fact] Platform owns refunds #hunch (by:claude-code@015ee0e9 2026-12-01) (2026-12-01)',
  provenance: 'hunch',
};
const ALL = [DEFECT, DRIFT, INFERENCE];

afterEach(() => {
  forgetVaultSources();
  vi.useRealTimers();
});

function review(items: ReviewItem[], extra: Partial<Review> = {}): Review {
  return { total: items.length, items, more: false, ...extra };
}

function draftOf(item: ReviewItem): CorrectionDraft {
  const inferred = item.provenance === 'inferred' || item.provenance === 'hunch';
  return {
    vault: item.vault,
    note: item.note,
    line_id: item.line_id,
    title: 'Refund window',
    expected_checksum: CHECKSUM,
    original_category: 'fact',
    original_text: item.text,
    provenance: item.provenance,
    label: inferred ? 'supersede' : 'correct',
    category: 'supersedes',
    text:
      item.kind === 'drift'
        ? `Customers asked about it ${ANCHOR}, replaces [[Refund window#^${item.line_id}]]`
        : `Customers asked about it, replaces [[Refund window#^${item.line_id}]]`,
    offered_sources: [],
    offered_unsourced: null,
    anchors: item.kind === 'drift' ? [ANCHOR] : [],
  };
}

/** Answers the inbox from `queue()` and its per-kind counts, and reads the fixture note. */
function inboxApi(
  queue: (query: Record<string, unknown>) => Review | Error = () => review(ALL),
  read: (lines: Lines | undefined) => unknown = () => NOTE_READ,
) {
  return fakeApi(
    (route, args) => {
      const query = args as Record<string, unknown>;
      if (route === 'review') {
        if (query['limit'] === 1 && query['kind']) {
          const all = queue({});
          return all instanceof Error
            ? all
            : review([], { total: all.items.filter((i) => i.kind === query['kind']).length });
        }
        return queue(query);
      }
      if (route === 'review_draft') {
        const item = ALL.find((candidate) => candidate.line_id === query['line_id']) ?? DEFECT;
        return draftOf(item);
      }
      if (route === 'review_accept' || route === 'review_correct' || route === 'review_dismiss') {
        const vault = typeof query['vault'] === 'string' ? query['vault'] : VAULT;
        const note = typeof query['note'] === 'string' ? query['note'] : NOTE;
        const text = typeof query['text'] === 'string' ? query['text'] : '';
        return appendResult({
          vault,
          note,
          observations: [{ category: 'endorsed', text, provenance: 'stated' }],
        });
      }
      if (route === 'read') return read(query['lines'] as Lines | undefined);
      if (route === 'graph') return { vaults: [], reefs: [], edges: [], ticks: [], more: false };
      return new Error(`unexpected ${route}`);
    },
    { sessions: true },
  );
}

function Where() {
  const location = useLocation();
  return <p data-testid="where">{location.pathname + location.search + location.hash}</p>;
}

function renderInbox({
  api = inboxApi(),
  session = WRITER,
  path = '/review',
}: {
  api?: ReturnType<typeof fakeApi>;
  session?: Session;
  path?: string;
} = {}) {
  const user = userEvent.setup({
    advanceTimers: (ms) => {
      if (vi.isFakeTimers()) vi.advanceTimersByTime(ms);
    },
  });
  render(
    signedIn(
      <>
        <Routes>
          <Route path="/review" element={<ReviewPage />} />
          <Route path="/inspect" element={<h1>Inspector</h1>} />
        </Routes>
        <Where />
      </>,
      { api, session, path },
    ),
  );
  return { user, api };
}

async function confirmUnsourced(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
  // The form is there once the write session has opened.
  await user.click(await within(dialog).findByRole('radio', { name: 'Unsourced' }));
  await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'support review');
  await waitFor(() => {
    expect(within(dialog).getByRole('button', { name: 'Append' })).not.toHaveAttribute(
      'aria-disabled',
    );
  });
}

function items() {
  return within(screen.getByRole('list', { name: 'Review inbox' })).getAllByRole('article');
}

function delayedReply() {
  let release!: () => void;
  const pending = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { pending, release };
}

describe('an interrupted Review draft', () => {
  function signIn(token: string) {
    window.history.replaceState(null, '', `/review#token=${token}`);
    act(() => {
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });
  }

  async function start(action: string) {
    const user = userEvent.setup();
    const api = inboxApi(() => review([DEFECT]));
    const bound = inboxApi(() => review([]));
    api.session = () => Promise.resolve({ ...WRITER, rootId: 'a'.repeat(32) });
    api.bindSession = () => bound;
    vi.spyOn(api, 'post').mockResolvedValueOnce({
      ...draftOf(DEFECT),
      offered_sources: [{ title: 'Minutes' }],
    });
    const router = createMemoryRouter(ROUTES, { initialEntries: ['/review'] });
    render(
      <ThemeProvider>
        <SessionProvider client={api}>
          <RouterProvider router={router} />
        </SessionProvider>
      </ThemeProvider>,
    );
    await user.click(await screen.findByRole('button', { name: action }));
    await user.type(await screen.findByLabelText('Where the owner stated it'), 'team meeting');
    return { user, api, bound, router };
  }

  it.each([
    ['Endorse', 'review_accept'],
    ['Dismiss', 'review_dismiss'],
  ])(
    'restores %s with both evidence inputs, asks again about original sources and waits for Append',
    async (action, route) => {
      const { user, bound } = await start(action);
      const text = screen.getByRole<HTMLTextAreaElement>('textbox', { name: /^Text/ });
      await user.type(text, ' private words');
      const words = text.value;
      await user.click(screen.getByLabelText('Minutes'));
      await user.type(screen.getByLabelText('Source title'), 'Decision log');
      const checksum = `sha256:${'2'.repeat(64)}`;
      const calls = vi.spyOn(bound, 'post').mockResolvedValueOnce({
        ...draftOf(DEFECT),
        title: 'New title',
        expected_checksum: checksum,
        offered_sources: [{ title: 'Minutes' }],
      });
      signIn('fresh');
      expect(await screen.findByText(/Draft restored/)).toHaveTextContent('Minutes');
      expect(screen.getByRole('dialog')).toHaveAccessibleName(`${action} line ${DEFECT.line_id}`);
      expect(screen.getByRole('textbox', { name: /^Text/ })).toHaveValue(
        words.replace('Refund window', 'New title'),
      );
      expect(screen.getByLabelText('Minutes')).not.toBeChecked();
      expect(screen.getByLabelText('Source title')).toHaveValue('Decision log');
      await user.click(screen.getByRole('radio', { name: 'Unsourced' }));
      expect(screen.getByLabelText('Where the owner stated it')).toHaveValue('team meeting');
      expect(calls).toHaveBeenCalledExactlyOnceWith(
        'review_draft',
        { vault: VAULT, note: NOTE, line_id: DEFECT.line_id },
        expect.objectContaining({ session: 'w1' }),
      );
      await user.click(screen.getByRole('button', { name: 'Append' }));
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
      expect(
        screen.getByText(`${action === 'Endorse' ? 'Endorsed' : 'Dismissed'} (indexing…)`),
      ).toBeVisible();
      expect(screen.getByText('Appended 1 line to New title.')).toBeInTheDocument();
      expect(calls).toHaveBeenCalledTimes(2);
      expect(calls).toHaveBeenLastCalledWith(
        route,
        expect.objectContaining({ unsourced: 'team meeting', expected_checksum: checksum }),
        { session: 'w1' },
      );
      signIn('again');
      await screen.findByRole('button', { name: action });
      expect(screen.queryByRole('dialog')).toBeNull();
    },
  );

  it('reports a discarded draft if the root marker disappears during a recovered session', async () => {
    const { user, api } = await start('Correct');
    const bind = vi.spyOn(api, 'bindSession');
    signIn('fresh');
    await screen.findByText(/Draft restored/);
    const binding = bind.mock.calls[0]?.[0];
    act(() => {
      expect(binding?.accept({ ...WRITER, rootId: null })).toBe(false);
    });
    await screen.findByRole('list', { name: 'Review inbox' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByText(/Your draft was discarded/)).toBeVisible();
    expect(screen.queryByText(/team meeting/)).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Dismiss notice' }));
    expect(screen.queryByText(/Your draft was discarded/)).toBeNull();
  });

  it('marks a recovered correction as pending and opens its correction check', async () => {
    const { user, router } = await start('Correct');
    await user.type(screen.getByRole('textbox', { name: /^Text/ }), ' on Friday');
    signIn('fresh');
    await screen.findByText(/Draft restored/);
    expect(screen.getByRole('textbox', { name: /^Text/ })).toHaveValue(
      `${draftOf(DEFECT).text} on Friday`,
    );
    expect(screen.getByLabelText('Where the owner stated it')).toHaveValue('team meeting');
    await user.click(screen.getByRole('button', { name: 'Append' }));
    expect(await screen.findByText('Superseded (indexing…)')).toBeVisible();
    expect(new URLSearchParams(router.state.location.search).get('correction')).toBe(
      'feedfacecafe',
    );
  });

  it('holds inbox readings under a recovered dialog and returns focus on Escape', async () => {
    const { user, api } = await start('Endorse');
    signIn('fresh');
    await screen.findByText(/Draft restored/);
    const readings = () =>
      api.calls.filter((c) => c.tool === 'review' && (c.args as { limit?: number }).limit === 50)
        .length;
    const before = readings();
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1400));
    });
    expect(readings()).toBe(before);
    await user.keyboard('{Escape}');
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 1, name: 'Review' })).toHaveFocus(),
    );
    await waitFor(() => expect(readings()).toBe(before + 1), { timeout: 3000 });
  });

  it('keeps text available after the draft read fails, through retry and another restart', async () => {
    const { user, bound } = await start('Correct');
    await user.click(screen.getByLabelText('Anchor in the text'));
    vi.spyOn(bound, 'post').mockRejectedValueOnce(new ApiError(404, 'not_found', 'Missing line'));
    signIn('fresh');
    expect(await screen.findByRole('region', { name: 'Recovered draft' })).toHaveTextContent(
      'team meeting',
    );
    expect(screen.getByRole('region', { name: 'Recovered draft' })).toHaveTextContent(
      'Anchor in the text',
    );
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText(/Draft restored/);
    await user.click(screen.getByLabelText('Unsourced'));
    await user.type(screen.getByLabelText('Where the owner stated it'), ' edited');
    signIn('again');
    expect(await screen.findByLabelText('Where the owner stated it')).toHaveValue(
      'team meeting edited',
    );
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    signIn('last');
    await screen.findByRole('button', { name: 'Correct' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it.each([
    ['another root', { rootId: 'b'.repeat(32) }],
    [
      'another caller',
      { caller: { ...WRITER.caller, actor: 'person:bob', chain: ['person:bob'] } },
    ],
    ['lost write access', { vaults: { ...WRITER.vaults, write: [] } }],
    ['lost read access', { vaults: { ...WRITER.vaults, read: [] } }],
  ] satisfies Array<[string, Partial<SessionInfo>]>)(
    'discards a Review draft without redrafting on %s',
    async (_, changed) => {
      const { api, bound } = await start('Dismiss');
      vi.spyOn(api, 'session').mockResolvedValueOnce({
        ...WRITER,
        rootId: 'a'.repeat(32),
        ...changed,
      });
      signIn('different');
      await screen.findByRole('list', { name: 'Review inbox' });
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(bound.opened).toEqual([]);
    },
  );
});

describe('the review inbox', () => {
  it('lists defects, drift and unreviewed inferences with the line, the reason and Open', async () => {
    const { api } = renderInbox();
    const list = await screen.findByRole('list', { name: 'Review inbox' });
    const [defect, drift, inference] = within(list).getAllByRole('article');
    if (!defect || !drift || !inference) throw new Error('three items');

    expect(defect).toHaveTextContent('Defect');
    expect(defect).toHaveTextContent('no provenance tag');
    expect(defect).toHaveTextContent('Customers asked about it');
    expect(
      within(defect).getByText('no provenance tag', {
        selector: '[data-provenance] *, [data-provenance]',
      }),
    ).toBeInTheDocument();
    expect(drift).toHaveTextContent('Drift');
    expect(within(drift).getByText('anchor changed')).toBeInTheDocument();
    expect(inference).toHaveTextContent('Unreviewed inference');
    expect(inference).toHaveTextContent('Platform owns refunds');

    const open = within(drift).getByRole('link', { name: /Open refund-window, line 7eb7bae91f7a/ });
    expect(open).toHaveAttribute(
      'href',
      `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTE)}&line=7eb7bae91f7a`,
    );
    // The queue, and one count per kind for the strip.
    expect(api.calls).toContainEqual({ tool: 'review', args: { limit: 50 } });
    for (const kind of ['defect', 'drift', 'inference']) {
      expect(api.calls).toContainEqual({ tool: 'review', args: { kind, limit: 1 } });
    }
    const strip = screen.getByRole('navigation', { name: 'Review queues' });
    await waitFor(() => {
      expect(within(strip).getByRole('link', { name: 'All 3' })).toHaveAttribute(
        'aria-current',
        'page',
      );
    });
    expect(within(strip).getByRole('link', { name: 'Defects 1' })).toBeInTheDocument();
    expect(within(strip).getByRole('link', { name: 'Drifted 1' })).toBeInTheDocument();
    expect(
      within(strip).getByRole('link', { name: 'Unreviewed inferences 1' }),
    ).toBeInTheDocument();
  });

  it('filters by kind from the URL', async () => {
    const { api, user } = renderInbox({
      api: inboxApi((q) => review(ALL.filter((i) => !q['kind'] || i.kind === q['kind']))),
      path: '/review?kind=drift',
    });
    await screen.findByRole('list', { name: 'Review inbox' });
    expect(items()).toHaveLength(1);
    expect(api.calls).toContainEqual({ tool: 'review', args: { kind: 'drift', limit: 50 } });
    const strip = screen.getByRole('navigation', { name: 'Review queues' });
    await user.click(within(strip).getByRole('link', { name: /Defects/ }));
    expect(screen.getByTestId('where')).toHaveTextContent('/review?kind=defect');
    await waitFor(() => {
      expect(items()[0]).toHaveTextContent('no provenance tag');
    });
  });

  it('offers Endorse and the replacement action only in a writable vault, labelled by provenance', async () => {
    renderInbox();
    await screen.findByRole('list', { name: 'Review inbox' });
    const [defect, drift, inference] = items();
    if (!defect || !drift || !inference) throw new Error('three items');
    expect(within(defect).getByRole('button', { name: 'Correct' })).toBeInTheDocument();
    expect(within(defect).getByRole('button', { name: 'Endorse' })).toBeInTheDocument();
    expect(within(defect).getByRole('button', { name: 'Dismiss' })).toBeInTheDocument();
    expect(within(drift).getByRole('button', { name: 'Supersede' })).toBeInTheDocument();
    // org is read-only for this caller.
    expect(within(inference).queryByRole('button')).not.toBeInTheDocument();
    expect(within(inference).getByRole('link', { name: /^Open/ })).toBeInTheDocument();
  });

  it('hides every composer from a caller that is not a single person', async () => {
    renderInbox({
      session: {
        ...WRITER,
        mode: 'hosted',
        caller: {
          actor: 'agent:cursor-ada',
          chain: ['person:ada', 'agent:cursor-ada'],
          identity_trust: 'credential',
        },
      },
    });
    await screen.findByRole('list', { name: 'Review inbox' });
    expect(
      screen.queryByRole('button', { name: /Correct|Supersede|Endorse|Dismiss/ }),
    ).not.toBeInTheDocument();
  });

  it('corrects a line as #stated, marks it until the index drops it, and announces the append', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let cleared = false;
    const api = inboxApi(() => review(cleared ? [DRIFT, INFERENCE] : ALL));
    const { user } = renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    const defect = items()[0];
    if (!defect) throw new Error('defect');
    const correct = within(defect).getByRole('button', { name: 'Correct' });
    await user.click(correct);

    const dialog = await screen.findByRole('dialog', { name: 'Correct line 0f1e2d3c4b5a' });
    expect(api.calls).toContainEqual({
      tool: 'review_draft',
      args: { vault: VAULT, note: NOTE, line_id: '0f1e2d3c4b5a' },
      session: 'w1',
    });
    expect(api.opened).toEqual(['w1']);
    const text = await within(dialog).findByLabelText('Text');
    expect(text).toHaveValue('Customers asked about it, replaces [[Refund window#^0f1e2d3c4b5a]]');
    await confirmUnsourced(user, dialog);
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    const writes = api.calls.filter((call) => call.tool === 'review_correct');
    expect(writes).toHaveLength(1);
    expect(writes[0]?.args).toMatchObject({
      vault: VAULT,
      note: NOTE,
      line_id: '0f1e2d3c4b5a',
      expected_checksum: CHECKSUM,
      unsourced: 'support review',
    });
    expect(writes[0]?.args).not.toHaveProperty('model');
    expect(
      within(items()[0] ?? document.body).getByText(/Superseded \(indexing…\)/),
    ).toBeInTheDocument();
    expect(screen.getByText('Appended 1 line to Refund window.')).toBeInTheDocument();

    // Once a second the queue is read again; when the index drops the line, so does the inbox.
    const before = api.calls.filter(
      (c) => c.tool === 'review' && c.args && (c.args as { limit?: number }).limit !== 1,
    ).length;
    await act(async () => {
      vi.advanceTimersByTime(INDEX_POLL_MS);
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(
        api.calls.filter((c) => c.tool === 'review' && (c.args as { limit?: number }).limit !== 1)
          .length,
      ).toBeGreaterThan(before);
    });
    cleared = true;
    await act(async () => {
      vi.advanceTimersByTime(INDEX_POLL_MS);
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(items()).toHaveLength(2);
    });
    expect(screen.queryByText(/indexing/)).not.toBeInTheDocument();
  });

  it('keeps the mark and offers Retry when the index has not caught up after 15 seconds', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { user, api } = renderInbox();
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(
      within(items()[1] ?? document.body).getByRole('button', { name: 'Supersede' }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Supersede line 7eb7bae91f7a' });
    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: 'Append' })).not.toHaveAttribute(
        'aria-disabled',
      );
    });
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(api.calls.some((call) => call.tool === 'review_correct')).toBe(true);
    await act(async () => {
      vi.advanceTimersByTime(INDEX_WAIT_MS + INDEX_POLL_MS);
      await Promise.resolve();
    });
    const drift = items()[1];
    if (!drift) throw new Error('drift');
    await waitFor(() => {
      expect(within(drift).getByText(/Superseded \(still indexing\)/)).toBeInTheDocument();
    });
    await user.click(within(drift).getByRole('button', { name: 'Retry' }));
    expect(within(drift).getByText(/Superseded \(indexing…\)/)).toBeInTheDocument();
  });

  it('clears the mark once the index shows the new line superseding the original, even if the item stays', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const original = LINES.find((l) => l.loc.line_id === DRIFT.line_id);
    if (!original) throw new Error('fixture');
    const written = obsLine({ loc: noteLoc(12, 'feedfacecafe'), category: 'supersedes' });
    let stage: 'none' | 'line' | 'both' = 'none';
    const lineReads: Lines[] = [];
    const api = inboxApi(undefined, (lines) => {
      if (!lines) return NOTE_READ;
      lineReads.push(lines);
      const at: ObsLine[] =
        lines[0] === 12
          ? stage === 'none'
            ? []
            : [written]
          : [
              stage === 'both'
                ? { ...original, superseded_by: [noteLoc(12, 'feedfacecafe')] }
                : original,
            ];
      return { ...NOTE_READ, truncated: false, lines: at };
    });
    const { user } = renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(
      within(items()[1] ?? document.body).getByRole('button', { name: 'Supersede' }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Supersede line 7eb7bae91f7a' });
    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: 'Append' })).not.toHaveAttribute(
        'aria-disabled',
      );
    });
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    const tick = async () => {
      await act(async () => {
        vi.advanceTimersByTime(INDEX_POLL_MS);
        await Promise.resolve();
      });
    };
    await tick();
    await waitFor(() => {
      expect(lineReads).toContainEqual([12, 12]);
    });
    // The new line is there, but the original does not name it yet: still pending.
    stage = 'line';
    await tick();
    await waitFor(() => {
      expect(lineReads).toContainEqual([9, 9]);
    });
    expect(within(items()[1] ?? document.body).getByText(/indexing…/)).toBeInTheDocument();
    stage = 'both';
    await tick();
    await waitFor(() => {
      expect(screen.queryByText(/indexing/)).not.toBeInTheDocument();
    });
    const drift = items()[1];
    if (!drift) throw new Error('drift');
    expect(within(drift).getByRole('button', { name: 'Supersede' })).toBeInTheDocument();
  });

  it('checks only the written line when the original cannot be read back', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const written = obsLine({ loc: noteLoc(12, 'feedfacecafe'), category: 'supersedes' });
    const api = inboxApi(undefined, (lines) =>
      lines ? { ...NOTE_READ, truncated: false, lines: [written] } : new Error('read failed'),
    );
    const { user } = renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(
      within(items()[1] ?? document.body).getByRole('button', { name: 'Supersede' }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Supersede line 7eb7bae91f7a' });
    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: 'Append' })).not.toHaveAttribute(
        'aria-disabled',
      );
    });
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    await act(async () => {
      vi.advanceTimersByTime(INDEX_POLL_MS);
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(screen.queryByText(/indexing/)).not.toBeInTheDocument();
    });
  });

  it('does not prefill a drifted anchor when endorsing, and keeps the text after a stale checksum', async () => {
    let drafts = 0;
    const api = inboxApi();
    const inner = api.post.bind(api);
    api.post = ((route, body, options) => {
      if (route === 'review_draft') {
        drafts += 1;
        const draft = draftOf(DRIFT);
        return Promise.resolve(
          drafts === 1 ? draft : { ...draft, expected_checksum: `sha256:${'1'.repeat(64)}` },
        );
      }
      if (route === 'review_accept' && drafts === 1) {
        return Promise.reject(
          new ApiError(409, 'stale_checksum', 'the note changed', {
            error: { code: 'stale_checksum', message: 'the note changed' },
          }),
        );
      }
      return inner(route, body, options);
    }) as typeof api.post;
    const { user } = renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    const drift = items()[1];
    if (!drift) throw new Error('drift');
    await user.click(within(drift).getByRole('button', { name: 'Endorse' }));
    const dialog = await screen.findByRole('dialog', { name: 'Endorse line 7eb7bae91f7a' });
    const text = await within(dialog).findByLabelText('Text');
    await waitFor(() => {
      expect(text).toHaveValue('Accepted [[Refund window#^7eb7bae91f7a]]');
    });
    expect(within(dialog).getByRole('button', { name: 'Append' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    await user.type(text, ` ${ANCHOR}`);
    await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
    await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'owner confirmed');
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    expect(await within(dialog).findByText(/Your text is kept; submit again/)).toBeInTheDocument();
    expect(text).toHaveValue(`Accepted [[Refund window#^7eb7bae91f7a]] ${ANCHOR}`);
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(drafts).toBe(2);
    const writes = api.calls.filter((call) => call.tool === 'review_accept');
    expect(writes).toHaveLength(1);
    expect((writes[0]?.args as { expected_checksum?: string }).expected_checksum).toBe(
      `sha256:${'1'.repeat(64)}`,
    );
  });

  it('dismisses a line through the dismiss route', async () => {
    const { user, api } = renderInbox();
    await screen.findByRole('list', { name: 'Review inbox' });
    const defect = items()[0];
    if (!defect) throw new Error('defect');
    await user.click(within(defect).getByRole('button', { name: 'Dismiss' }));
    const dialog = await screen.findByRole('dialog', { name: 'Dismiss line 0f1e2d3c4b5a' });
    await confirmUnsourced(user, dialog);
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(api.calls.some((call) => call.tool === 'review_dismiss')).toBe(true);
    expect(
      within(items()[0] ?? document.body).getByText(/Dismissed \(indexing…\)/),
    ).toBeInTheDocument();
  });

  it('keeps the triage dialog body scrollable and padded, with Cancel and Append in a separate footer', async () => {
    let answerDraft: ((value: CorrectionDraft) => void) | undefined;
    const base = inboxApi();
    const inner = base.post.bind(base);
    base.post = ((route, body, options) => {
      if (route === 'review_draft') {
        return new Promise<CorrectionDraft>((resolve) => {
          answerDraft = resolve;
        });
      }
      return inner(route, body, options);
    }) as typeof base.post;
    const { user } = renderInbox({ api: base });
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Endorse' }));

    const dialog = await screen.findByRole('dialog', { name: 'Endorse line 0f1e2d3c4b5a' });
    // While drafting: identity and loading state live in a scrollable padded container,
    // separate from the pinned Cancel footer.
    const loadingText = await within(dialog).findByText('Drafting the review');
    const loadingScroll = loadingText.closest('.overflow-y-auto');
    expect(loadingScroll).toBeInTheDocument();
    expect(loadingScroll).toHaveClass('px-6');
    const loadingCancel = within(dialog).getByRole('button', { name: 'Cancel' });
    expect(loadingScroll?.contains(loadingCancel)).toBe(false);
    expect(loadingCancel.closest('.px-6')).toBeInTheDocument();

    await waitFor(() => {
      expect(answerDraft).toBeDefined();
    });
    act(() => {
      answerDraft?.(draftOf(DEFECT));
    });

    const text = await within(dialog).findByLabelText('Text');
    expect(text).toHaveFocus();
    const form = text.closest('form');
    expect(form).toHaveClass('min-h-0', 'flex-1');
    const formScroll = text.closest('.overflow-y-auto');
    expect(formScroll).toBeInTheDocument();
    expect(formScroll).toHaveClass('px-6', 'min-h-0', 'flex-1');

    const append = within(dialog).getByRole('button', { name: 'Append' });
    const cancel = within(dialog).getByRole('button', { name: 'Cancel' });
    expect(formScroll?.contains(append)).toBe(false);
    expect(formScroll?.contains(cancel)).toBe(false);
    expect(append.closest('.px-6')).toBeInTheDocument();
    const reasonId = append.getAttribute('aria-describedby');
    expect(reasonId).toBeTruthy();
    expect(document.getElementById(reasonId ?? '')).toHaveTextContent(
      'Confirm a source, a code:// anchor, or an unsourced marker.',
    );

    // Escape still reaches the dialog after the delayed draft replaces the loading body.
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  it('ignores repeated Ctrl+Enter and double-clicks after a stale checksum', async () => {
    let attempts = 0;
    const api = inboxApi();
    const inner = api.post.bind(api);
    api.post = (route, body, options) => {
      if (route === 'review_accept') {
        attempts += 1;
        if (attempts === 1) {
          return Promise.reject(
            new ApiError(409, 'stale_checksum', 'the note changed', {
              error: { code: 'stale_checksum', message: 'the note changed' },
            }),
          );
        }
      }
      return inner(route, body, options);
    };
    const { user } = renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Endorse' }));
    const dialog = await screen.findByRole('dialog', { name: 'Endorse line 0f1e2d3c4b5a' });
    await confirmUnsourced(user, dialog);

    const text = within(dialog).getByLabelText('Text');
    await user.click(text);
    await user.keyboard('{Control>}{Enter}{/Control}');

    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent(/Your text is kept; submit again/);
    expect(attempts).toBe(1);

    // Held Ctrl+Enter (repeat: true) and the second click of a double-click (detail: 2)
    // must not silently confirm the refreshed draft.
    fireEvent.keyDown(text, { key: 'Enter', ctrlKey: true, repeat: true });
    const append = within(dialog).getByRole('button', { name: 'Append' });
    fireEvent.click(append, { detail: 2 });
    expect(attempts).toBe(1);
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    // A distinct click submits the refreshed draft.
    await user.click(append);
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(attempts).toBe(2);
  });

  it.each([404, 200, 409])('keeps focus on retry and ignores %i after Escape', async (status) => {
    const reply = delayedReply();
    let attempts = 0;
    const api = inboxApi();
    const inner = api.post.bind(api);
    api.post = (route, body, options) => {
      if (route === 'review_accept') {
        attempts += 1;
        if (attempts === 1) {
          return Promise.reject(
            new ApiError(409, 'stale_checksum', 'the note changed', {
              error: { code: 'stale_checksum', message: 'the note changed' },
            }),
          );
        }
        const result = inner(route, body, options);
        return reply.pending.then(() => {
          if (status === 404) throw new ApiError(404, 'not_found', 'no such write session');
          if (status === 409) throw new ApiError(409, 'stale_checksum', 'the note changed');
          return result;
        });
      }
      return inner(route, body, options);
    };
    const { user } = renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Endorse' }));
    const dialog = await screen.findByRole('dialog', { name: 'Endorse line 0f1e2d3c4b5a' });
    await confirmUnsourced(user, dialog);

    const text = within(dialog).getByLabelText('Text');
    await user.click(text);
    await user.keyboard('{Control>}{Enter}{/Control}');

    const alert = await within(dialog).findByRole('alert');
    expect(alert.parentElement).toHaveFocus();

    // Retry from the focused error wrapper; focus must move inside the dialog before unmount.
    await user.keyboard('{Control>}{Enter}{/Control}');
    await waitFor(() => {
      expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument();
    });
    expect(attempts).toBe(2);
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(text).toHaveFocus();

    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(api.closed).toEqual(['w1']);
    const calls = api.calls.length;
    await act(async () => {
      reply.release();
      await reply.pending;
    });
    expect(api.opened).toEqual(['w1']);
    expect(api.calls).toHaveLength(calls);
    expect(screen.queryByText(/Endorsed \(indexing…\)/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Appended 1 line/)).not.toBeInTheDocument();
  });

  it('moves keyboard focus to the save error after a failed shortcut submission', async () => {
    const api = inboxApi();
    const inner = api.post.bind(api);
    api.post = (route, body, options) => {
      if (route === 'review_accept') {
        return Promise.reject(
          new ApiError(409, 'stale_checksum', 'the note changed', {
            error: { code: 'stale_checksum', message: 'the note changed' },
          }),
        );
      }
      return inner(route, body, options);
    };
    const { user } = renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Endorse' }));
    const dialog = await screen.findByRole('dialog', { name: 'Endorse line 0f1e2d3c4b5a' });
    await confirmUnsourced(user, dialog);

    const text = within(dialog).getByLabelText('Text');
    await user.click(text);
    expect(text).toHaveFocus();
    await user.keyboard('{Control>}{Enter}{/Control}');

    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent(/Your text is kept; submit again/);
    const wrapper = alert.parentElement;
    expect(wrapper).toHaveAttribute('tabindex', '-1');
    expect(wrapper).toHaveFocus();
  });

  it('keeps the scrollable error body keyboard-focusable alongside Cancel when drafting fails', async () => {
    const api = inboxApi();
    const inner = api.post.bind(api);
    api.post = (route, body, options) => {
      if (route === 'review_draft') {
        return Promise.reject(
          new ApiError(500, 'internal', 'The draft failed with a long diagnostic message.'),
        );
      }
      return inner(route, body, options);
    };
    const { user } = renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Endorse' }));

    const dialog = await screen.findByRole('dialog', { name: 'Endorse line 0f1e2d3c4b5a' });
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'The draft failed with a long diagnostic message.',
    );
    const body = within(dialog).getByRole('region', { name: 'Review draft' });
    const cancel = within(dialog).getByRole('button', { name: 'Cancel' });
    expect(body).toHaveAttribute('tabindex', '0');
    expect(body).toHaveFocus();
    await user.tab();
    expect(cancel).toHaveFocus();
    await user.tab();
    expect(body).toHaveFocus();
  });

  it('ends the write session when the person cancels, and sends it on the write', async () => {
    const { user, api } = renderInbox();
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Dismiss' }));
    const first = await screen.findByRole('dialog', { name: 'Dismiss line 0f1e2d3c4b5a' });
    await waitFor(() => {
      expect(api.calls.some((call) => call.tool === 'review_draft')).toBe(true);
    });
    await user.click(within(first).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => {
      expect(api.closed).toEqual(['w1']);
    });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Dismiss' }));
    const second = await screen.findByRole('dialog', { name: 'Dismiss line 0f1e2d3c4b5a' });
    await confirmUnsourced(user, second);
    await user.click(within(second).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(api.opened).toEqual(['w1', 'w2']);
    expect(api.calls.find((call) => call.tool === 'review_dismiss')?.session).toBe('w2');
    // The server ends a session with its write; the page does not close it again.
    expect(api.closed).toEqual(['w1']);
  });

  it('opens a fresh session and drafts again before a write after a long pause', async () => {
    const now = vi.spyOn(Date, 'now');
    now.mockReturnValue(1_000_000);
    const { user, api } = renderInbox();
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Dismiss' }));
    const dialog = await screen.findByRole('dialog', { name: 'Dismiss line 0f1e2d3c4b5a' });
    await confirmUnsourced(user, dialog);
    now.mockReturnValue(1_000_000 + SESSION_REFRESH_MS + 1);
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    const triage = api.calls
      .filter((call) => call.tool.startsWith('review_'))
      .map((call) => `${call.tool}:${String(call.session)}`);
    expect(triage).toEqual(['review_draft:w1', 'review_draft:w2', 'review_dismiss:w2']);
    expect(api.closed).toEqual(['w1']);
    now.mockRestore();
  });

  it('does not write after Escape while refreshing an idle session’s draft', async () => {
    const now = vi.spyOn(Date, 'now').mockReturnValue(1_000_000);
    const { user, api } = renderInbox();
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Dismiss' }));
    const dialog = await screen.findByRole('dialog');
    await confirmUnsourced(user, dialog);
    now.mockReturnValue(1_000_000 + SESSION_REFRESH_MS + 1);

    const reply = delayedReply();
    const inner = api.post.bind(api);
    api.post = (route, body, options) => {
      const result = inner(route, body, options);
      return route === 'review_draft' ? reply.pending.then(() => result) : result;
    };
    await user.keyboard('{Control>}{Enter}{/Control}');
    expect(api.calls.at(-1)).toMatchObject({ tool: 'review_draft', session: 'w2' });
    await user.keyboard('{Escape}');
    expect(api.closed).toEqual(['w1', 'w2']);
    const calls = api.calls.length;
    await act(async () => {
      reply.release();
      await reply.pending;
    });
    expect(api.calls).toHaveLength(calls);
  });

  it('opens another session and keeps the text when the server has ended the first', async () => {
    const api = inboxApi();
    const inner = api.post.bind(api);
    let refused = false;
    api.post = (route, body, options) => {
      if (route === 'review_dismiss' && !refused) {
        refused = true;
        return Promise.reject(
          new ApiError(404, 'not_found', 'no such write session', {
            error: { code: 'not_found', message: 'no such write session' },
          }),
        );
      }
      return inner(route, body, options);
    };
    const { user } = renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Dismiss' }));
    const dialog = await screen.findByRole('dialog', { name: 'Dismiss line 0f1e2d3c4b5a' });
    const text = await within(dialog).findByLabelText('Text');
    await user.type(text, ' checked');
    const typed = (text as HTMLTextAreaElement).value;
    await confirmUnsourced(user, dialog);
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    expect(
      await within(dialog).findByText(/write session had ended\. Your text is kept/),
    ).toBeInTheDocument();
    expect(text).toHaveValue(typed);
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(refused).toBe(true);
    expect(api.opened).toEqual(['w1', 'w2']);
    expect(api.closed).toEqual(['w1']);
    const writes = api.calls.filter((call) => call.tool === 'review_dismiss');
    expect(writes.map((call) => call.session)).toEqual(['w2']);
  });

  it('moves with j and k, and Enter opens the item in the Inspector', async () => {
    const { user } = renderInbox();
    await screen.findByRole('list', { name: 'Review inbox' });
    const titles = items().map((a) => within(a).getAllByRole('link')[0]);
    await user.keyboard('j');
    expect(titles[0]).toHaveFocus();
    await user.keyboard('j');
    expect(titles[1]).toHaveFocus();
    await user.keyboard('j');
    expect(titles[2]).toHaveFocus();
    await user.keyboard('j');
    expect(titles[2]).toHaveFocus();
    await user.keyboard('k');
    expect(titles[1]).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('heading', { name: 'Inspector' })).toBeInTheDocument();
    expect(screen.getByTestId('where')).toHaveTextContent('line=7eb7bae91f7a');
  });
});

describe('the inbox states', () => {
  it('says when there is nothing to review', async () => {
    renderInbox({ api: inboxApi(() => review([])) });
    expect(await screen.findByRole('heading', { name: 'Nothing to review.' })).toBeInTheDocument();
    expect(screen.getByText('Defects and drifted anchors will land here.')).toBeInTheDocument();
  });

  it('shows the loading state until the inbox answers', async () => {
    let answer: (value: Review) => void = () => undefined;
    const api = fakeApi((route, args) =>
      route === 'review' && (args as { limit?: number }).limit === 50
        ? new Promise<Review>((resolve) => {
            answer = resolve;
          })
        : review([]),
    );
    renderInbox({ api });
    expect(screen.getByRole('status')).toHaveTextContent('Loading the inbox');
    act(() => {
      answer(review([DRIFT]));
    });
    expect(await screen.findByRole('list', { name: 'Review inbox' })).toBeInTheDocument();
  });

  it('shows the server’s error above the queue, and tries again', async () => {
    let fail = true;
    const { user } = renderInbox({
      api: inboxApi(() =>
        fail ? new ApiError(409, 'not_indexed', 'The index is being rebuilt.') : review([DRIFT]),
      ),
    });
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The index is being rebuilt.');
    expect(alert).toHaveTextContent('not_indexed');
    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('list', { name: 'Review inbox' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('pages with Load more, and starts over when the cursor expires', async () => {
    let expire = false;
    const { user, api } = renderInbox({
      api: inboxApi((q) => {
        if (q['cursor'] === 'c2') {
          return expire
            ? new ApiError(410, 'cursor_expired', 'The index moved.')
            : review([INFERENCE], { total: 3 });
        }
        return review([DEFECT, DRIFT], { total: 3, more: true, cursor: 'c2' });
      }),
    });
    await screen.findByRole('list', { name: 'Review inbox' });
    expect(screen.getByText('Showing 2 of 3')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => {
      expect(items()).toHaveLength(3);
    });
    expect(api.calls).toContainEqual({ tool: 'review', args: { limit: 50, cursor: 'c2' } });

    expire = true;
    await user.click(screen.getByRole('link', { name: /Defects/ }));
    await user.click(screen.getByRole('link', { name: /^All/ }));
    await screen.findByRole('button', { name: 'Load more' });
    await user.click(screen.getByRole('button', { name: 'Load more' }));
    expect(await screen.findByRole('status')).toHaveTextContent('starts again from the first page');
    await waitFor(() => {
      expect(items()).toHaveLength(2);
    });
  });
});

describe('the inbox left open while the memory is written to elsewhere', () => {
  it('reads the queue and its counts again, with the items shown kept meanwhile', async () => {
    let queue = [DEFECT, DRIFT];
    const { api } = renderInbox({ api: inboxApi(() => review(queue)) });
    await screen.findByRole('list', { name: 'Review inbox' });
    expect(items()).toHaveLength(2);
    const loading = vi.fn();
    const observer = new MutationObserver(() => {
      if (screen.queryByRole('status')?.textContent.includes('Loading')) loading();
    });
    observer.observe(document.body, { childList: true, subtree: true });
    const asked = api.calls.filter((c) => c.tool === 'review').length;

    // An assistant's new inference joins the queue.
    queue = [DEFECT, DRIFT, INFERENCE];
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(
      () => {
        expect(items()).toHaveLength(3);
      },
      { timeout: 3000 },
    );
    observer.disconnect();
    expect(loading).not.toHaveBeenCalled();
    // The list, a page of it (two items were shown), and each kind's count.
    const again = api.calls.filter((c) => c.tool === 'review').slice(asked);
    expect(again.map((c) => c.args)).toEqual(
      expect.arrayContaining([
        { limit: 50 },
        { kind: 'defect', limit: 1 },
        { kind: 'drift', limit: 1 },
        { kind: 'inference', limit: 1 },
      ]),
    );
  });

  it('reads nothing under an open composer, and once when it closes', async () => {
    let queue = [DEFECT, DRIFT];
    const { user, api } = renderInbox({ api: inboxApi(() => review(queue)) });
    await screen.findByRole('list', { name: 'Review inbox' });
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Dismiss' }));
    const dialog = await screen.findByRole('dialog', { name: 'Dismiss line 0f1e2d3c4b5a' });
    await user.click(await within(dialog).findByRole('radio', { name: 'Unsourced' }));
    const where = within(dialog).getByLabelText('Where the owner stated it');
    await user.type(where, 'support review');
    const asked = api.calls.filter((c) => c.tool === 'review').length;

    queue = [DEFECT, DRIFT, INFERENCE];
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1400));
    });
    expect(api.calls.filter((c) => c.tool === 'review')).toHaveLength(asked);
    expect(items()).toHaveLength(2);
    expect(where).toHaveValue('support review');

    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => {
      expect(items()).toHaveLength(3);
    });
  });

  it('leaves the counts on their way to finish when the next reading comes', async () => {
    let release: (() => void) | undefined;
    let slow = false;
    const api = fakeApi((route, args) => {
      const query = args as Record<string, unknown>;
      if (route !== 'review') return new Error(`unexpected ${route}`);
      if (query['limit'] === 1 && query['kind']) {
        const answer = review([], { total: 1 });
        if (!slow || query['kind'] !== 'defect') return answer;
        return new Promise((resolve) => {
          release = () => {
            resolve(answer);
          };
        });
      }
      return review(ALL);
    });
    renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    const countsAsked = () =>
      api.calls.filter((c) => c.tool === 'review' && (c.args as { kind?: string }).kind).length;
    await waitFor(() => {
      expect(countsAsked()).toBe(3);
    });
    slow = true;
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(
      () => {
        expect(release).toBeDefined();
      },
      { timeout: 3000 },
    );
    expect(countsAsked()).toBe(6);
    // The reading two seconds after the write finds the defect count still on its way.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 2300));
    });
    expect(countsAsked()).toBe(6);
    slow = false;
    act(() => {
      release?.();
    });
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(
      () => {
        expect(countsAsked()).toBe(9);
      },
      { timeout: 3000 },
    );
  });

  it('calls off a reading on its way when a composer opens, and reads when it closes', async () => {
    let queue = [DEFECT, DRIFT];
    let release: (() => void) | undefined;
    let wait = false;
    const slow = (query: Record<string, unknown>): Review | Error => {
      // The quiet reading of the list waits.
      if (!wait || query['limit'] !== 50 || release) return review(queue);
      return new Promise<Review>((resolve) => {
        release = () => {
          resolve(review(queue));
        };
      }) as unknown as Review;
    };
    const { user } = renderInbox({ api: inboxApi(slow) });
    await screen.findByRole('list', { name: 'Review inbox' });
    queue = [DEFECT, DRIFT, INFERENCE];
    wait = true;
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(
      () => {
        expect(release).toBeDefined();
      },
      { timeout: 3000 },
    );
    await user.click(within(items()[0] ?? document.body).getByRole('button', { name: 'Dismiss' }));
    const dialog = await screen.findByRole('dialog', { name: 'Dismiss line 0f1e2d3c4b5a' });
    await act(async () => {
      release?.();
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    // The answer is not put under the composer.
    expect(items()).toHaveLength(2);
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(
      () => {
        expect(items()).toHaveLength(3);
      },
      { timeout: 3000 },
    );
  });

  it('rests the readings for the time a refused count asks for', async () => {
    let refuse = false;
    const api = fakeApi((route, args) => {
      const query = args as Record<string, unknown>;
      if (route !== 'review') return new Error(`unexpected ${route}`);
      if (query['limit'] === 1 && query['kind']) {
        if (refuse && query['kind'] === 'drift') {
          return new ApiError(429, 'refused', 'Later.', undefined, undefined, 2);
        }
        return review([], { total: 1 });
      }
      return review(ALL);
    });
    renderInbox({ api });
    await screen.findByRole('list', { name: 'Review inbox' });
    const asked = () => api.calls.filter((c) => c.tool === 'review').length;
    await waitFor(() => {
      expect(asked()).toBe(4);
    });
    // The list and two counts come back; the count of drift is refused.
    refuse = true;
    // The rest runs from the refusal, a quarter of a second or more after this.
    const from = Date.now();
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(
      () => {
        expect(asked()).toBe(8);
      },
      { timeout: 3000 },
    );
    refuse = false;
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    expect(asked()).toBe(8);
    await waitFor(
      () => {
        expect(asked()).toBe(12);
      },
      { timeout: 3000 },
    );
    expect(Date.now() - from).toBeGreaterThanOrEqual(2000);
  });
});
