import '../test/classic-atlas';
// The atlas as a person uses it, in the whole app (router, shell, session, palette):
// design spec 8.1, 13.1, 13.2 and 13.13, with the keyboard paths of sections 6 and 7,
// the states of section 9 and the writes-off rule of section 17.

import { act, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { SESSION, STATUS } from '../test/fixtures';
import { useAtlasFiring } from '.';
import { publishLiveEvent } from '../live/bus';
import { finishedCall } from '../live/fixture';
import { subscribeAtlas, type AtlasSignal } from './firing';
import { TRACE_STEP_STATE } from './live/pulse';
import { answerFromWorld, makeFixtureWorld } from './fixture';
import { graphClient, quietCanvas, renderApp } from './test-helpers';
import type { Graph, GraphQuery } from './types';

const world = makeFixtureWorld(SESSION.vaults.read, 60);
const eng = world.vaults.find((v) => v.id === 'eng');
if (!eng) throw new Error('no eng vault');
const folderOf = (path: string) => (path.includes('/') ? (path.split('/')[0] ?? '') : '');
const firstFolder =
  [...new Set(eng.notes.map((n) => folderOf(n.path)).filter(Boolean))].sort()[0] ?? '';
const folderNotes = eng.notes.filter((n) => folderOf(n.path) === firstFolder);
const firstNote = folderNotes[0];
const secondNote = folderNotes[1];
if (!firstNote || !secondNote) throw new Error('fixture folder too small');

function tree() {
  return screen.getByRole('tree', { name: 'Vaults you can read' });
}

async function openAtlas(path = '/atlas', client = graphClient({ world })) {
  const router = renderApp(client, path);
  await screen.findByRole('heading', { name: 'Atlas', level: 1 });
  await within(await screen.findByRole('tree', { name: 'Vaults you can read' })).findByRole(
    'treeitem',
    { name: /^eng, / },
  );
  return { router, client };
}

const search = (router: Awaited<ReturnType<typeof openAtlas>>['router']) =>
  Object.fromEntries(new URLSearchParams(router.state.location.search));

beforeEach(() => {
  quietCanvas();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('the atlas', () => {
  it('lists exactly the vaults the session reads, and asks for no other', async () => {
    const { client } = await openAtlas();
    const vaults = within(tree())
      .getAllByRole('treeitem')
      .map((item) => item.getAttribute('aria-label'));
    expect(vaults).toEqual([
      `eng, ${eng.notes.length} notes`,
      `shared, ${world.vaults[1]?.notes.length ?? 0} notes`,
    ]);
    expect(client.graphCalls[0]).toEqual({});
    expect(
      client.graphCalls.every(
        (q) => q.vault === undefined || SESSION.vaults.read.includes(q.vault),
      ),
    ).toBe(true);
    // The canvas is decorative: hidden from assistive technology and not a tab stop.
    const canvas = screen.getByTestId('atlas-canvas');
    expect(canvas).toHaveAttribute('aria-hidden', 'true');
    expect(canvas).not.toHaveAttribute('tabindex');
  });

  it('drops a vault outside reach even if an answer names it', async () => {
    const leaky = graphClient({
      world,
      answer: (q) => {
        const graph = answerFromWorld(world, q);
        return q.vault === undefined
          ? { ...graph, vaults: [...graph.vaults, { id: 'secret', notes: 9 }] }
          : graph;
      },
    });
    await openAtlas('/atlas', leaky);
    expect(within(tree()).queryByRole('treeitem', { name: /secret/ })).toBeNull();
    expect(screen.queryByText('secret')).toBeNull();
  });

  it('says it is loading until the graph answers', async () => {
    let release: (graph: Graph) => void = () => undefined;
    const held = graphClient({
      world,
      answer: (q: GraphQuery) =>
        q.vault === undefined
          ? new Promise<Graph>((resolve) => {
              release = resolve;
            })
          : answerFromWorld(world, q),
    });
    renderApp(held, '/atlas');
    expect(await screen.findByText('Loading the atlas', { selector: 'p' })).toBeVisible();
    await act(async () => {
      release(answerFromWorld(world, {}));
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(screen.queryByText('Loading the atlas', { selector: 'p' })).toBeNull();
    });
  });

  it('shows the server’s error with Try again, and recovers', async () => {
    let fail = true;
    const flaky = graphClient({
      world,
      answer: (q) => {
        if (fail) throw new ApiError(409, 'not_indexed', 'The index cannot answer yet.');
        return answerFromWorld(world, q);
      },
    });
    const user = userEvent.setup();
    renderApp(flaky, '/atlas');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The index cannot answer yet.');
    expect(alert).toHaveTextContent('not_indexed');
    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(await within(tree()).findByRole('treeitem', { name: /^eng, / })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('waits calmly when the server asks for time, offering Try again once it has passed', async () => {
    let refuse = true;
    const busy = graphClient({
      world,
      answer: (q) => {
        if (refuse) {
          throw new ApiError(429, 'refused', 'Too many requests.', undefined, undefined, 1);
        }
        return answerFromWorld(world, q);
      },
    });
    const user = userEvent.setup();
    renderApp(busy, '/atlas');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The server asked to slow down');
    expect(alert).toHaveTextContent('Too many requests.');
    const again = within(alert).getByRole('button', { name: 'Try again' });
    expect(again).toHaveAttribute('aria-disabled', 'true');
    expect(again).toHaveAccessibleDescription(
      'The server asked to wait 1 second before trying again.',
    );
    refuse = false;
    const asked = busy.graphCalls.length;
    await user.click(again);
    expect(busy.graphCalls).toHaveLength(asked);
    await waitFor(
      () => {
        expect(again).not.toHaveAttribute('aria-disabled');
      },
      { timeout: 3000 },
    );
    // The early click asked for nothing, not even once the wait was over.
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(busy.graphCalls).toHaveLength(asked);
    expect(screen.getByRole('alert')).toHaveTextContent('The server asked to slow down');
    await user.click(again);
    expect(await within(tree()).findByRole('treeitem', { name: /^eng, / })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('shows a vault refused for a while before another that failed', async () => {
    const client = graphClient({
      world,
      answer: (q) => {
        if (q.vault === 'eng') throw new ApiError(500, 'internal', 'The index broke.');
        if (q.vault === 'shared') {
          throw new ApiError(429, 'refused', 'Too many requests.', undefined, undefined, 30);
        }
        return answerFromWorld(world, q);
      },
    });
    const user = userEvent.setup();
    await openAtlas('/atlas', client);
    for (const name of [/^eng, /, /^shared, /]) {
      within(tree()).getByRole('treeitem', { name }).focus();
      await user.keyboard('{ArrowRight}');
    }
    await waitFor(() => {
      expect(new Set(client.graphCalls.map((q) => q.vault))).toEqual(
        new Set([undefined, 'eng', 'shared']),
      );
    });
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('The server asked to slow down');
    });
    expect(screen.getByRole('alert')).not.toHaveTextContent('The index broke.');
  });

  it('says when there is nothing to read yet, offering New note to a writer', async () => {
    const empty = graphClient({
      tools: {
        status: {
          ...STATUS,
          vault: { ...STATUS.vault, notes: 0, lines: 0 },
          totals: { ...STATUS.totals, repos: 0 },
          repos: [],
        },
      },
      answer: () => ({
        vaults: [
          { id: 'eng', notes: 0 },
          { id: 'shared', notes: 0 },
        ],
        reefs: [],
        edges: [],
        ticks: [],
        more: false,
      }),
    });
    renderApp(empty, '/atlas');
    expect(
      await screen.findByRole('heading', { name: 'No notes you can read yet.' }),
    ).toBeVisible();
    expect(screen.getByRole('button', { name: 'New note' })).not.toHaveAttribute('aria-disabled');
  });

  it('is walked with the keyboard: arrows move, Right opens, the note is selected, Enter inspects', async () => {
    const user = userEvent.setup();
    const { router } = await openAtlas();
    const vault = within(tree()).getByRole('treeitem', { name: /^eng, / });
    expect(vault).toHaveAttribute('tabindex', '0');
    expect(vault).toHaveAttribute('aria-level', '1');
    expect(vault).toHaveAttribute('aria-setsize', '2');
    expect(vault).toHaveAttribute('aria-posinset', '1');
    expect(vault).toHaveAttribute('aria-expanded', 'false');
    vault.focus();
    await user.keyboard('{ArrowRight}');
    await waitFor(() => {
      expect(vault).toHaveAttribute('aria-expanded', 'true');
    });
    const folder = await within(tree()).findByRole('treeitem', {
      name: new RegExp(`^${firstFolder}, `),
    });
    await user.keyboard('{ArrowRight}');
    expect(folder).toHaveFocus();
    expect(folder).toHaveAttribute('aria-level', '2');
    await user.keyboard('{ArrowRight}{ArrowRight}');
    const note = within(tree()).getByRole('treeitem', {
      name: `${firstNote.title}, ${firstNote.lines} ${firstNote.lines === 1 ? 'line' : 'lines'}, eng`,
    });
    expect(note).toHaveFocus();
    expect(note).toHaveAttribute('aria-selected', 'true');
    expect(search(router)).toMatchObject({ vault: 'eng', note: firstNote.path });
    expect(screen.getByRole('heading', { name: firstNote.title, level: 2 })).toBeVisible();
    // Left goes back to the folder, Home to the first vault, End to the last row.
    await user.keyboard('{ArrowLeft}');
    expect(folder).toHaveFocus();
    await user.keyboard('{Home}');
    expect(vault).toHaveFocus();
    await user.keyboard('{End}');
    expect(within(tree()).getByRole('treeitem', { name: /^shared, / })).toHaveFocus();
    // Back to the note, and Enter opens it in the Inspector, carrying its vault.
    note.focus();
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/inspect');
    expect(search(router)).toEqual({ vault: 'eng', note: firstNote.path });
  });

  it('opens the folder the address names, and Back restores the view before a choice', async () => {
    const user = userEvent.setup();
    const { router } = await openAtlas(
      `/atlas?vault=eng&folder=${encodeURIComponent(firstFolder)}`,
    );
    const folder = await within(tree()).findByRole('treeitem', {
      name: new RegExp(`^${firstFolder}, `),
    });
    expect(folder).toHaveAttribute('aria-expanded', 'true');
    expect(folder).toHaveAttribute('tabindex', '0');
    const note = await within(tree()).findByRole('treeitem', {
      name: new RegExp(`^${firstNote.title}, `),
    });
    await user.click(within(note).getByText(firstNote.title));
    expect(note).toHaveFocus();
    expect(search(router)).toEqual({ vault: 'eng', folder: firstFolder, note: firstNote.path });
    expect(screen.getByRole('heading', { name: firstNote.title, level: 2 })).toBeVisible();
    act(() => {
      void router.navigate(-1);
    });
    await waitFor(() => {
      expect(search(router)).toEqual({ vault: 'eng', folder: firstFolder });
    });
    expect(note).toHaveAttribute('aria-selected', 'false');
    expect(
      screen.queryByRole('heading', { name: firstNote.title, level: 2 }),
    ).not.toBeInTheDocument();
  });

  it('moves to the next and previous note with ] and [, focuses the neighbourhood with f, and Escape steps back', async () => {
    const user = userEvent.setup();
    const { router } = await openAtlas(
      `/atlas?vault=eng&note=${encodeURIComponent(firstNote.path)}`,
    );
    const note = await within(tree()).findByRole('treeitem', {
      name: new RegExp(`^${firstNote.title}, `),
    });
    note.focus();
    await user.keyboard(']');
    expect(search(router)['note']).toBe(secondNote.path);
    await user.keyboard('[[');
    expect(search(router)['note']).toBe(firstNote.path);
    const hood = screen.getByRole('button', { name: "Focus the selected note's neighbourhood" });
    expect(hood).toHaveAttribute('aria-pressed', 'false');
    await user.keyboard('f');
    expect(hood).toHaveAttribute('aria-pressed', 'true');
    // The neighbourhood follows the selection to the next note.
    await user.keyboard(']');
    expect(search(router)['note']).toBe(secondNote.path);
    expect(hood).toHaveAttribute('aria-pressed', 'true');
    await user.keyboard('{Escape}');
    expect(search(router)['note']).toBeUndefined();
    expect(hood).toHaveAttribute('aria-pressed', 'true');
    await user.keyboard('{Escape}');
    expect(hood).toHaveAttribute('aria-pressed', 'false');
  });

  it('takes an Escape pressed as soon as the page shows a change, before the effects after it', async () => {
    const { router } = await openAtlas(
      `/atlas?vault=eng&note=${encodeURIComponent(firstNote.path)}`,
    );
    const note = await within(tree()).findByRole('treeitem', {
      name: new RegExp(`^${firstNote.title}, `),
    });
    const hood = screen.getByRole('button', { name: "Focus the selected note's neighbourhood" });
    const escape = () => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    /** Presses Escape in the very task that shows the selection as `shown`. */
    const escapeOnce = (shown: string) =>
      new Promise<void>((done) => {
        const seen = new MutationObserver(() => {
          if (note.getAttribute('aria-selected') !== shown) return;
          seen.disconnect();
          escape();
          done();
        });
        seen.observe(note, { attributes: true });
      });
    // As in a browser: act() would run the effects before anything else could happen.
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', false);
    try {
      escape();
      await vi.waitFor(() => {
        expect(note).toHaveAttribute('aria-selected', 'false');
      });
      // Back selects the note again, and Escape clears it again.
      const cleared = escapeOnce('true');
      void router.navigate(-1);
      await cleared;
      await vi.waitFor(() => {
        expect(search(router)['note']).toBeUndefined();
        expect(note).toHaveAttribute('aria-selected', 'false');
      });
      // With the neighbourhood focused, the second Escape right after the first releases it.
      void router.navigate(-1);
      await vi.waitFor(() => {
        expect(note).toHaveAttribute('aria-selected', 'true');
      });
      hood.click();
      await vi.waitFor(() => {
        expect(hood).toHaveAttribute('aria-pressed', 'true');
      });
      const released = escapeOnce('false');
      escape();
      await released;
      await vi.waitFor(() => {
        expect(hood).toHaveAttribute('aria-pressed', 'false');
      });
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('takes atlas keys only while the tree or the toolbar has focus', async () => {
    const user = userEvent.setup();
    const { router } = await openAtlas(
      `/atlas?vault=eng&note=${encodeURIComponent(firstNote.path)}`,
    );
    await within(tree()).findByRole('treeitem', { name: new RegExp(`^${firstNote.title}, `) });
    screen.getByRole('button', { name: 'Now' }).focus();
    await user.keyboard(']f');
    expect(search(router)['note']).toBe(firstNote.path);
    expect(
      screen.getByRole('button', { name: "Focus the selected note's neighbourhood" }),
    ).toHaveAttribute('aria-pressed', 'false');
    // From the toolbar they work.
    screen.getByRole('button', { name: 'Zoom in' }).focus();
    await user.keyboard(']');
    expect(search(router)['note']).toBe(secondNote.path);
  });

  it('pans, zooms and fits from toolbar buttons that are ordinary tab stops', async () => {
    await openAtlas();
    const controls = screen.getByRole('group', { name: 'Atlas controls' });
    for (const name of [
      'Pan left',
      'Pan right',
      'Pan up',
      'Pan down',
      'Zoom in',
      'Zoom out',
      'Fit the atlas',
    ]) {
      const button = within(controls).getByRole('button', { name });
      expect(button).not.toHaveAttribute('tabindex', '-1');
      expect(button.tagName).toBe('BUTTON');
    }
  });

  it('turns writes off while it shows a past date, and back on at Now', async () => {
    const user = userEvent.setup();
    const { router } = await openAtlas(
      `/atlas?vault=eng&note=${encodeURIComponent(firstNote.path)}&as_of=2025-06-01`,
    );
    const banner = await screen.findByText(
      'Viewing lines valid on 2025-06-01. Edges are current. Writes are off.',
    );
    expect(banner.closest('[role="status"]')).not.toBeNull();
    await screen.findByRole('heading', { name: firstNote.title, level: 2 });
    const write = screen.getByRole('button', { name: 'New observation' });
    expect(write).toHaveAttribute('aria-disabled', 'true');
    expect(write).toHaveAccessibleDescription(/Writes are off while the map shows a past date/);
    await user.click(write);
    expect(router.state.location.pathname).toBe('/atlas');
    // Inspecting carries the date, so the Inspector's writes are off too.
    await user.click(screen.getByRole('button', { name: /Open in Inspector/ }));
    expect(search(router)).toMatchObject({
      vault: 'eng',
      note: firstNote.path,
      as_of: '2025-06-01',
    });
    router.navigate(-1).catch(() => undefined);
    await screen.findByRole('heading', { name: firstNote.title, level: 2 });
    await user.click(screen.getByRole('button', { name: 'Now' }));
    await waitFor(() => {
      expect(screen.queryByText(/Writes are off\./)).toBeNull();
    });
    expect(search(router)['as_of']).toBeUndefined();
    expect(screen.getByRole('button', { name: 'New observation' })).not.toHaveAttribute(
      'aria-disabled',
    );
  });

  it('keeps the last good date when the server refuses one, and shows its message', async () => {
    const { router } = await openAtlas('/atlas?as_of=main');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('as_of must be a day');
    await waitFor(() => {
      expect(search(router)['as_of']).toBeUndefined();
    });
    expect(screen.getByTestId('atlas-as-of')).toHaveTextContent('Now');
    expect(screen.queryByText(/Writes are off\./)).toBeNull();
  });

  it('steps the scrubber with the keyboard and asks for that date', async () => {
    const user = userEvent.setup();
    const { router, client } = await openAtlas();
    const slider = screen.getByRole('slider', { name: 'View the brain as of' });
    expect(slider).toHaveAttribute('aria-valuetext', 'Now');
    slider.focus();
    await user.keyboard('{ArrowLeft}');
    const last = world.ticks.at(-1) ?? '';
    await waitFor(() => {
      expect(search(router)['as_of']).toBe(last);
    });
    await waitFor(() => {
      expect(client.graphCalls.some((q) => q.as_of === last && q.vault === undefined)).toBe(true);
    });
    expect(
      await screen.findByText(`Viewing lines valid on ${last}. Edges are current. Writes are off.`),
    ).toBeVisible();
    await waitFor(() => {
      expect(slider).toHaveAttribute('aria-valuetext', last);
    });
  });

  it('filters notes without moving them, and says when none match', async () => {
    const user = userEvent.setup();
    await openAtlas('/atlas?vault=eng');
    const vault = within(tree()).getByRole('treeitem', { name: /^eng, / });
    await waitFor(() => {
      expect(vault).toHaveAttribute('aria-expanded', 'true');
      expect(vault).not.toHaveAttribute('aria-busy');
    });
    const filters = screen.getByRole('region', { name: 'Atlas filters' });
    await user.click(within(filters).getByRole('checkbox', { name: 'Drifted code anchors' }));
    // Open every folder: only notes with a drifted anchor are listed.
    // The rows are one flat list: eng's folders are its level-2 rows (shared stays shut).
    const folders = () =>
      within(tree())
        .queryAllByRole('treeitem', { expanded: false })
        .filter((i) => i.getAttribute('aria-level') === '2');
    for (const folder of folders()) {
      await user.click(folder.firstElementChild as HTMLElement);
    }
    const listed = within(tree())
      .queryAllByRole('treeitem')
      .filter((i) => !i.hasAttribute('aria-expanded'));
    const drifted = new Set(eng.notes.filter((n) => n.drifted > 0).map((n) => n.title));
    expect(listed.length).toBe([...drifted].length);
    // Hide both vaults: nothing matches.
    await user.click(within(filters).getByRole('checkbox', { name: 'eng' }));
    await user.click(within(filters).getByRole('checkbox', { name: 'shared' }));
    expect(
      await screen.findByRole('heading', { name: 'No notes match these filters' }),
    ).toBeVisible();
    await user.click(screen.getAllByRole('button', { name: 'Clear filters' })[0] as HTMLElement);
    expect(screen.queryByRole('heading', { name: 'No notes match these filters' })).toBeNull();
  });

  it('lets the live firing overlay paint on it while it is open', async () => {
    const { result } = renderHook(() => useAtlasFiring());
    expect(result.current.isListening()).toBe(false);
    await openAtlas();
    expect(result.current.isListening()).toBe(true);
    expect(() => {
      result.current.fire({ kind: 'hit', places: [{ vault: 'eng', note: firstNote.path }] });
      result.current.focus([{ vault: 'eng', note: firstNote.path }]);
    }).not.toThrow();
  });

  it('turns live firing on and off with its toggle and with l, off by default (spec 8.6)', async () => {
    const user = userEvent.setup();
    const { router } = await openAtlas();
    // The overlay's marks of a call (liveOverlay/), and pulses of the engine's own, which
    // would paint the same call twice.
    const marks = () => document.querySelectorAll('[data-testid=live-overlay] [data-kind=hit]');
    const pulses: AtlasSignal[] = [];
    const unsubscribe = subscribeAtlas((signal) => {
      if (signal.type === 'pulse') pulses.push(signal);
    });
    const call = finishedCall({
      seq: 1,
      tool: 'search',
      touched: [{ kind: 'note', vault: 'eng', note: firstNote.path }],
    });
    const publish = async () => {
      act(() => {
        publishLiveEvent(call);
      });
      await act(() => new Promise((resolve) => setTimeout(resolve, 60)));
    };
    try {
      const toggle = screen.getByRole('button', { name: 'Live firing' });
      expect(toggle).toHaveAttribute('aria-pressed', 'false');
      expect(toggle).toHaveAttribute('aria-keyshortcuts', 'l');
      await publish();
      expect(marks()).toHaveLength(0);

      // l is an atlas key: it needs focus in the tree or the toolbar (spec 6).
      screen.getByRole('heading', { name: 'Atlas', level: 1 }).focus();
      await user.keyboard('l');
      expect(toggle).toHaveAttribute('aria-pressed', 'false');

      within(tree()).getAllByRole('treeitem')[0]?.focus();
      await user.keyboard('l');
      expect(toggle).toHaveAttribute('aria-pressed', 'true');
      expect(search(router).live).toBe('1');
      // While on, each live call of the frame's stream is told on the map, once.
      await publish();
      expect(marks()).toHaveLength(1);

      await user.click(toggle);
      expect(toggle).toHaveAttribute('aria-pressed', 'false');
      expect(search(router).live).toBeUndefined();
      expect(marks()).toHaveLength(0);
      await publish();
      expect(marks()).toHaveLength(0);
      expect(pulses).toEqual([]);
    } finally {
      unsubscribe();
    }
  });

  it('offers no made-up growth: a preview of writes that never happened', async () => {
    await openAtlas('/atlas?live=1');
    expect(screen.queryByRole('button', { name: /preview growth/i })).toBeNull();
    expect(screen.queryByText(/preview growth/i)).toBeNull();
  });

  it('opens with live firing on from the address', async () => {
    await openAtlas('/atlas?live=1');
    expect(screen.getByRole('button', { name: 'Live firing' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('focuses a note through the live door once its vault has loaded', async () => {
    const { result } = renderHook(() => useAtlasFiring());
    const { router, client } = await openAtlas();
    const target = secondNote;
    // The note is not on the map yet: its vault's notes load when it is focused.
    const asked = () => client.graphCalls.filter((q) => q.vault === 'eng').length;
    expect(asked()).toBe(0);
    act(() => {
      result.current.focus([{ vault: 'eng', note: target.path }]);
    });
    await waitFor(() => {
      expect(search(router).note).toBe(target.path);
    });
    expect(search(router).vault).toBe('eng');
    expect(asked()).toBeGreaterThan(0);
  });

  /** The atlas at `path` with the `eng` vault's notes held until `arrive`. */
  async function heldEng(path = '/atlas') {
    let release: (() => void) | null = null;
    const held = graphClient({
      world,
      answer: async (q: GraphQuery) => {
        if (q.vault === 'eng') {
          await new Promise<void>((resolve) => {
            release = resolve;
          });
        }
        return answerFromWorld(world, q);
      },
    });
    const { result } = renderHook(() => useAtlasFiring());
    const { router } = await openAtlas(path, held);
    const loaded = () => screen.getByText(/notes loaded$/).textContent;
    /** Lets the vault's notes arrive, waits until the map has them, then settles. */
    const arrive = async () => {
      await waitFor(() => {
        expect(release).not.toBeNull();
      });
      const before = loaded();
      act(() => {
        release?.();
      });
      await waitFor(() => {
        expect(loaded()).not.toBe(before);
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 50));
      });
    };
    return { router, arrive, firing: result };
  }

  const target = secondNote.path;
  const sharedNote = world.vaults[1]?.notes[0];
  if (!sharedNote) throw new Error('no shared note');

  it('names a note not loaded yet in the address, and selects it when its vault arrives', async () => {
    const { router, arrive, firing } = await heldEng();
    act(() => {
      firing.current.focus([{ vault: 'eng', note: target }]);
    });
    expect(search(router)).toMatchObject({ vault: 'eng', note: target });
    await arrive();
    expect(search(router)).toMatchObject({ vault: 'eng', note: target });
    expect(await screen.findByRole('heading', { name: secondNote.title })).toBeInTheDocument();
    // One step, one history entry: Back returns to the atlas as it was.
    await act(async () => {
      await router.navigate(-1);
    });
    expect(search(router).vault).toBeUndefined();
    expect(search(router).note).toBeUndefined();
  });

  it('focuses a note asked for while the atlas is still loading', async () => {
    let release: (() => void) | null = null;
    const held = graphClient({
      world,
      answer: async (q: GraphQuery) => {
        if (q.vault === undefined) {
          await new Promise<void>((resolve) => {
            release = resolve;
          });
        }
        return answerFromWorld(world, q);
      },
    });
    const { result } = renderHook(() => useAtlasFiring());
    const router = renderApp(held, '/atlas');
    await waitFor(() => {
      expect(result.current.isListening()).toBe(true);
      expect(release).not.toBeNull();
    });
    act(() => {
      result.current.focus([{ vault: 'eng', note: target }]);
    });
    act(() => {
      release?.();
    });
    expect(await screen.findByRole('heading', { name: secondNote.title })).toBeInTheDocument();
    expect(search(router)).toMatchObject({ vault: 'eng', note: target });
  });

  it('focuses a note of another vault than the one in view', async () => {
    const { router, arrive, firing } = await heldEng(
      `/atlas?vault=shared&note=${encodeURIComponent(sharedNote.path)}`,
    );
    await screen.findByRole('heading', { name: sharedNote.title });
    act(() => {
      firing.current.focus([{ vault: 'eng', note: target }]);
    });
    await arrive();
    expect(search(router)).toMatchObject({ vault: 'eng', note: target });
  });

  it('keeps the selection when the vault in view lacks the note', async () => {
    const { result } = renderHook(() => useAtlasFiring());
    const { router } = await openAtlas(
      `/atlas?vault=shared&note=${encodeURIComponent(sharedNote.path)}`,
    );
    await screen.findByRole('heading', { name: sharedNote.title });
    act(() => {
      result.current.focus([{ vault: 'shared', note: 'not/there.md' }]);
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(search(router)).toMatchObject({ vault: 'shared', note: sharedNote.path });
  });

  it('focuses a note of the vault in view while its notes are still loading', async () => {
    const { router, arrive, firing } = await heldEng('/atlas?vault=eng');
    act(() => {
      firing.current.focus([{ vault: 'eng', note: target }]);
    });
    expect(search(router)).toMatchObject({ vault: 'eng', note: target });
    await arrive();
    expect(await screen.findByRole('heading', { name: secondNote.title })).toBeInTheDocument();
  });

  it('keeps the selection when a whole vault out of view lacks the note', async () => {
    const { result } = renderHook(() => useAtlasFiring());
    const { router } = await openAtlas(
      `/atlas?vault=eng&note=${encodeURIComponent(firstNote.path)}`,
    );
    await screen.findByRole('heading', { name: firstNote.title });
    // eng stays listed whole while another vault is in view.
    await act(async () => {
      await router.navigate(`/atlas?vault=shared&note=${encodeURIComponent(sharedNote.path)}`);
    });
    await screen.findByRole('heading', { name: sharedNote.title });
    act(() => {
      result.current.focus([{ vault: 'eng', note: 'not/there.md' }]);
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(search(router)).toMatchObject({ vault: 'shared', note: sharedNote.path });
  });

  it('opened by a step on another view, names its note in that entry: Back leaves the atlas', async () => {
    const { result } = renderHook(() => useAtlasFiring());
    const router = renderApp(graphClient({ world }), '/search');
    await screen.findByRole('heading', { name: 'Search', level: 1 });
    await act(async () => {
      await router.navigate('/atlas', { state: TRACE_STEP_STATE });
    });
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await waitFor(() => {
      expect(result.current.isListening()).toBe(true);
    });
    act(() => {
      result.current.focus([{ vault: 'eng', note: target }]);
    });
    expect(await screen.findByRole('heading', { name: secondNote.title })).toBeInTheDocument();
    expect(search(router)).toMatchObject({ vault: 'eng', note: target });
    await act(async () => {
      await router.navigate(-1);
    });
    expect(router.state.location.pathname).toBe('/search');
  });

  it('does not bring a note back after the person went Back', async () => {
    const { router, arrive, firing } = await heldEng();
    act(() => {
      firing.current.focus([{ vault: 'eng', note: target }]);
    });
    await act(async () => {
      await router.navigate(-1);
    });
    await arrive();
    expect(search(router).vault).toBeUndefined();
    expect(search(router).note).toBeUndefined();
  });

  it('lists its keys in the keyboard map', async () => {
    const user = userEvent.setup();
    await openAtlas();
    screen.getByRole('heading', { name: 'Atlas', level: 1 }).focus();
    await user.keyboard('?');
    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText("Atlas: focus the selected note's neighbourhood"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText('Scrubber: oldest tick, or now')).toBeInTheDocument();
  });
});
