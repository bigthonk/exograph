// The Atlas in the whole app, with the trace of the frame, when access is withdrawn while
// something that follows a write is still on its way: the listing of its vault, the reading
// of the map, or the call itself on the stream. What the call named is then no longer the
// viewer's to see (bus.ts), wherever it had got to: the panel over an empty map, the status
// that a screen reader hears, the address, and the label on the canvas. Each case stands
// beside the same one without a withdrawal, where the name is shown.
//
// The map answers the same in both: what differs is only what the live call said. The first
// note of a memory is told of in the panel, the status and the address. The canvas names who
// wrote only for a note added to a listing that was on screen, so that is a later write.

import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import type { Session } from '../api/generated';
import { EMPTY, LocalMemory, NOTE, SESSION, WRITTEN } from '../atlas/onboarding/testing';
import { graphClient, recordingContext, renderApp, withPath2D } from '../atlas/test-helpers';
import type { Graph } from '../atlas/types';
import { STATUS } from '../test/fixtures';
import { publishMemoryChange } from './changes';
import type { LiveSource, StreamHandlers } from './types';

const live = vi.hoisted(() => ({ source: undefined as LiveSource | undefined }));
// The frame mounts its host without a source. The tests drive that stream by hand, as
// access.test.tsx does with a host of its own.
vi.mock('./source', async (original) => {
  const real = await original<typeof import('./source')>();
  return {
    ...real,
    resolveLiveSource: (injected?: LiveSource, own?: boolean) =>
      real.resolveLiveSource(injected ?? live.source, own),
  };
});

const watching: MutationObserver[] = [];
beforeAll(() => import('../atlas/AtlasPage'), 30_000);
afterEach(() => {
  for (const watch of watching.splice(0)) watch.disconnect();
  live.source = undefined;
  vi.unstubAllGlobals();
});

/** A new memory: the server has counted no note, source or repository. */
const NOTHING = {
  ...STATUS,
  vault: { ...STATUS.vault, notes: 0, lines: 0, skipped: { unreadable: 0, oversize: 0 } },
  totals: { ...STATUS.totals, repos: 0 },
  repos: [],
};
const VAULT = 'person/alice';
const ACTOR = 'agent:claude-code';
const LATER = 'projects/harbour-walk.md';
const STEPS = 'No notes on the map yet';
/** What the status says of a first note that no call named. */
const UNNAMED = `The first note is on the map, in ${VAULT}.`;
const NAMED = `The first note is on the map: ${NOTE}, in ${VAULT}.`;

/** The answers of onboarding/testing.ts for a memory with `count` notes, all in one vault. */
async function mapWith(count: 0 | 1 | 2): Promise<{ overview: Graph; listing: Graph }> {
  if (count === 0) return { overview: EMPTY, listing: EMPTY };
  const memory = new LocalMemory();
  memory.indexed = 0;
  const [overview, listing] = await Promise.all([memory.graph({}), memory.graph({ vault: VAULT })]);
  if (count === 1) return { overview, listing };
  const [vault] = listing.vaults;
  const [folder] = vault?.folders ?? [];
  const [note] = folder?.notes ?? [];
  if (!vault || !folder || !note) throw new Error('The fixture lists no note');
  const notes = [note, { ...note, path: LATER, title: 'Harbour walk' }];
  return {
    overview: {
      ...overview,
      vaults: overview.vaults.map((each) => (each.id === VAULT ? { ...each, notes: 2 } : each)),
    },
    listing: {
      ...listing,
      vaults: [
        {
          ...vault,
          notes: 2,
          folder_index: [{ path: folder.path, notes: 2 }],
          folders: [{ ...folder, notes }],
        },
      ],
    },
  };
}

function gate() {
  let open = () => {};
  const passed = new Promise<void>((resolve) => {
    open = resolve;
  });
  return { passed, open };
}

const pause = (ms: number) => act(() => new Promise((resolve) => setTimeout(resolve, ms)));
const panel = () => document.querySelector<HTMLElement>('[data-onboarding]');
/** Every status of the page, as a screen reader has them. */
const said = () =>
  screen
    .queryAllByRole('status')
    .map((status) => status.textContent)
    .join('\n');
/** The vault was listed with `notes` of them, so they are on the map. */
const listedWith = (notes: number) =>
  waitFor(
    () => {
      const name = new RegExp(`^person/alice, ${String(notes)} notes?\\b`);
      expect(screen.getByRole('treeitem', { name })).not.toHaveAttribute('aria-busy');
    },
    { timeout: 5000 },
  );

type Write = 'first' | 'later';
type Held = 'listing' | 'read' | 'stream';
type Withdrawal = 'a narrower answer' | 'a refusal';

/**
 * An assistant saves a note, the first of the memory or a later one, and `held` is still on
 * its way when access is withdrawn (or is not, for the control). Everything held is let go
 * afterwards, and the page is given time.
 */
async function saved(write: Write, held: Held, withdrawal: Withdrawal | null) {
  withPath2D();
  const recorded = recordingContext();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(recorded.ctx);
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 800, 600));
  const streams: StreamHandlers[] = [];
  live.source = {
    start(handlers) {
      streams.push(handlers);
      handlers.onOpen();
    },
  };
  const note = write === 'first' ? NOTE : LATER;
  /** The call of the write, on the stream that is open now. */
  const call = (seq = WRITTEN.seq) => {
    const stream = streams.at(-1);
    if (!stream) throw new Error('No live stream');
    act(() => {
      stream.onEvent({
        ...WRITTEN,
        seq,
        t: new Date().toISOString(),
        subject: { kind: 'note', vault: VAULT, note },
        write: { vault: VAULT, note, line_ids: [`58944434dae${String(seq)}`] },
      });
    });
  };

  const before = await mapWith(write === 'first' ? 0 : 1);
  const after = await mapWith(write === 'first' ? 1 : 2);
  let written = false;
  // The listing that has the new note waits here, and so do the readings of the map that
  // count it, in the case that holds them. All that is asked before the write is answered.
  const listing = gate();
  let listed = false;
  let reading: ReturnType<typeof gate> | null = null;
  let counted = false;
  const client = graphClient({
    answer: async ({ vault }) => {
      // The answer is made when it is asked for, and is on its way from then on.
      const now = written ? after : before;
      if (vault === undefined) {
        if (written && reading) {
          counted = true;
          await reading.passed;
        }
        return now.overview;
      }
      if (vault !== VAULT) return EMPTY;
      if (written) {
        listed = true;
        await listing.passed;
      }
      return now.listing;
    },
    session: SESSION,
    tools: { status: NOTHING },
  });
  const session = vi.spyOn(client, 'session');
  const router = renderApp(client, '/atlas?live=1');
  const addresses: string[] = [];
  router.subscribe(({ location }) => addresses.push(location.search));
  if (write === 'first') await screen.findByRole('heading', { name: STEPS });
  else await listedWith(1);
  await waitFor(() => expect(streams.length).toBeGreaterThan(0));
  await pause(100);

  // The assistant saves the note, and the index has it at once.
  written = true;
  if (held === 'read') {
    reading = gate();
    call();
    if (write === 'first') {
      expect(await screen.findByRole('heading', { name: `Saved in ${VAULT}` })).toBeVisible();
      expect(panel()).toHaveTextContent(NOTE);
    }
    // The reading that follows a write has begun, and counts the note.
    await waitFor(() => expect(counted).toBe(true), { timeout: 5000 });
  } else if (held === 'listing') {
    call();
    // The map has counted the note, and tells of a first one by name. Its vault is being
    // listed.
    if (write === 'first') await waitFor(() => expect(said()).toContain(NAMED), { timeout: 5000 });
    await waitFor(() => expect(listed).toBe(true), { timeout: 5000 });
  } else {
    // The map reads the note before its call comes: of a first one, only the vault is told.
    act(() => {
      publishMemoryChange('look');
    });
    if (write === 'first') {
      await waitFor(() => expect(said()).toContain(UNNAMED), { timeout: 5000 });
    }
    await waitFor(() => expect(listed).toBe(true), { timeout: 5000 });
  }
  expect(router.state.location.search).toBe('?live=1');

  // From here on nothing may show what the call named, not even for one render.
  const shown = new Set<string>();
  const look = () => shown.add(`${said()}\n${panel()?.textContent ?? ''}`);
  const watch = new MutationObserver(look);
  watching.push(watch);
  const drawnFrom = recorded.calls.length;
  if (withdrawal) {
    const fewer: Session = { ...SESSION, vaults: { read: ['org'], write: [] } };
    let answer: (now: Session) => void = () => undefined;
    session.mockReturnValueOnce(
      new Promise<Session>((resolve) => {
        answer = resolve;
      }),
    );
    await act(async () => {
      if (withdrawal === 'a refusal') streams.at(-1)?.onLost('Access refused', true);
      else fireEvent(window, new Event('focus'));
      await Promise.resolve();
    });
    watch.observe(document.body, { subtree: true, childList: true, characterData: true });
    look();
    // The stream that was open gives the call while the answer is awaited, and after it.
    if (held === 'stream') call();
    await pause(50);
    if (withdrawal === 'a narrower answer') {
      await act(async () => {
        answer(fewer);
        await Promise.resolve();
      });
      expect(await screen.findByRole('alert')).toHaveTextContent(/Trace access/);
    }
    if (held === 'stream') call(WRITTEN.seq + 1);
  } else if (held === 'stream') {
    call();
  }
  reading?.open();
  listing.open();
  await listedWith(write === 'first' ? 1 : 2);
  return {
    /** The status and the panel, at every change of the page since the withdrawal. */
    shown: () => {
      look();
      return [...shown].join('\n');
    },
    said,
    /** The address, at every change of it. */
    addresses: () => addresses.join('\n'),
    note: () => new URLSearchParams(router.state.location.search).get('note'),
    opened: () => screen.queryByRole('complementary', { name: 'Fernhill picnic' }) !== null,
    /** What the canvas wrote since the withdrawal, or since the same moment without one. */
    drawn: () =>
      recorded.calls
        .slice(drawnFrom)
        .filter(({ name }) => name === 'fillText')
        .map(({ args }) => String(args[0])),
  };
}

const HELD: readonly Held[] = ['listing', 'read', 'stream'];
const WITHDRAWN = HELD.flatMap((held) =>
  (['a narrower answer', 'a refusal'] as const).map((withdrawal) => ({ held, withdrawal })),
);
const SOON = { timeout: 5000 };
/** Time for what would follow the last thing awaited: a selection, an effect, some frames. */
const AFTER_MS = 400;

describe('a first write on the Atlas, with something of it still on its way', () => {
  it.each(HELD)(
    'is named in the status and in the address while access stays (held %s)',
    async (held) => {
      const page = await saved('first', held, null);
      await waitFor(() => expect(page.said()).toContain(NAMED), SOON);
      await waitFor(() => expect(page.note()).toBe(NOTE), SOON);
      await waitFor(() => expect(page.opened()).toBe(true), SOON);
    },
    20_000,
  );

  it.each(WITHDRAWN)(
    'is not named in the panel, the status or the address after $withdrawal, when the held $held comes',
    async ({ held, withdrawal }) => {
      const page = await saved('first', held, withdrawal);
      // The map's own answer is all that is told, as when no call was seen.
      await waitFor(() => expect(page.said()).toContain(UNNAMED), SOON);
      await pause(AFTER_MS);
      expect(page.said()).toContain(UNNAMED);
      expect(page.shown()).not.toContain(NOTE);
      expect(page.shown()).not.toMatch(/Saved in/);
      // The address, and the note's panel that follows it.
      expect(page.addresses()).not.toMatch(/note=|fernhill/);
      expect(page.note()).toBeNull();
      expect(page.opened()).toBe(false);
      expect(page.drawn().join('\n')).not.toContain(ACTOR);
    },
    20_000,
  );
});

describe('a later write on the Atlas, with something of it still on its way', () => {
  it.each(HELD)(
    'has its actor on the canvas while access stays (held %s)',
    async (held) => {
      const page = await saved('later', held, null);
      await waitFor(() => expect(page.drawn()).toContain(`${ACTOR}   ·   +1 note`), SOON);
    },
    20_000,
  );

  it.each(WITHDRAWN)(
    'has no actor on the canvas after $withdrawal, when the held $held comes',
    async ({ held, withdrawal }) => {
      const page = await saved('later', held, withdrawal);
      // The note is new on the map, and nobody is named for it.
      await waitFor(() => expect(page.drawn()).toContain('+1 note'), SOON);
      await pause(AFTER_MS);
      expect(page.drawn().join('\n')).not.toContain(ACTOR);
      expect(page.note()).toBeNull();
    },
    20_000,
  );
});
