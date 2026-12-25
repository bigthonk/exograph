import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { PLANTED, SCOPES, SESSION, TODAY, VAULT, World } from '../../recap/review/testing';
import { ThemeProvider } from '../../theme/theme';
import * as files from './file';
import type { Look, PublicFile } from './file';
import { shareReader, type ReadShare } from './read';
import type { Models } from './selection';
import { SharePanel, type SharePanelProps } from './SharePanel';

const PERIOD = { before: '2026-12-20', after: TODAY, label: '2026-12-21 – 2026-12-27' };
const FILE: PublicFile = {
  blob: new Blob(['the file']),
  fileName: 'graph-portrait.png',
  width: 2400,
  height: 3000,
  words: 'A public description.',
  preview: { from: 'png', blob: new Blob(['the file']) },
  still: null,
};

interface Asked {
  models: Models;
  look: Look;
  signal: AbortSignal;
  onProgress: (part: number) => void;
  done: (file: PublicFile) => void;
  fail: (error: Error) => void;
}
let asked: Asked[];
let world: World;
/** Set to hold the server's next answers back until it is called. */
let gate: Promise<void> | null;
/** How the browser opens the finished picture again, and what it is drawn on. */
let opened: () => Promise<unknown>;
let context: { drawImage: () => void } | null;
const urls = { made: vi.fn(), revoked: vi.fn() };
const closed = vi.fn();
const saved: string[] = [];

beforeEach(() => {
  asked = [];
  saved.length = 0;
  world = new World();
  gate = null;
  for (const mock of [urls.made, urls.revoked, closed]) mock.mockReset();
  urls.made.mockReturnValue('blob:file');
  Object.assign(URL, { createObjectURL: urls.made, revokeObjectURL: urls.revoked });
  opened = () => Promise.resolve({ width: 4, height: 5, close: () => undefined });
  vi.stubGlobal('createImageBitmap', () => opened());
  context = { drawImage: vi.fn() };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(() => context as never);
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    saved.push(this.download);
  });
  vi.spyOn(files, 'makeFile').mockImplementation(
    (models, look, signal, onProgress) =>
      new Promise((done, fail) => {
        asked.push({ models, look, signal, onProgress, done, fail });
      }),
  );
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  for (const name of ['createObjectURL', 'revokeObjectURL']) Reflect.deleteProperty(URL, name);
});

const reads = async (...args: Parameters<ReadShare>) => {
  const reading = await shareReader(world.api, SCOPES)(...args);
  // Held back after the server has answered: a slow answer that nobody waits for any more.
  await gate;
  return reading;
};
const readOf = (projects: string): ReadShare =>
  Object.assign((...args: Parameters<ReadShare>) => reads(...args), { projects });
const read = readOf('harbor');
const panel = (props: Partial<SharePanelProps> = {}) => (
  <StrictMode>
    <ThemeProvider>
      <SharePanel session={SESSION} period={PERIOD} read={read} onClose={closed} {...props} />
    </ThemeProvider>
  </StrictMode>
);

const approve = () => screen.getByRole('button', { name: /^Approve these notes/ });
const button = (name: string) => screen.getByRole('button', { name });
async function choose(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('checkbox', { name: /team\/harbor/ }));
}
async function preview(user: ReturnType<typeof userEvent.setup>, file = FILE) {
  await choose(user);
  await user.click(approve());
  await waitFor(() => expect(asked).toHaveLength(1));
  act(() => asked[0]?.done(file));
  await screen.findByRole('heading', { name: 'This is all that others will see' });
  await waitFor(() => expect(button('Save to this device')).toBeEnabled());
}

it('shows period, exclusions and transformation, and makes nothing until it is approved', async () => {
  const user = userEvent.setup();
  render(panel({ exclusions: { categories: ['canary-salary'], words: ['zzz'] } }));
  expect(screen.getByRole('heading', { name: 'Make a public picture' })).toHaveFocus();
  expect(
    await screen.findByRole('checkbox', { name: /team\/harbor · 56 notes/ }),
  ).not.toBeChecked();
  expect(screen.getByText(/2026-12-21 – 2026-12-27/)).toBeVisible();
  expect(
    screen.getByText(/Your exclusions \(1 category, 1 word\) leave out 20 notes/),
  ).toBeVisible();
  expect(screen.getByRole('region', { name: 'What becomes public' })).toBeVisible();
  expect(approve()).toBeDisabled();
  expect(screen.getByText('Choose at least one vault first.')).toBeVisible();
  await choose(user);
  expect(approve()).toBeEnabled();
  expect(asked).toHaveLength(0);
  expect(urls.made).not.toHaveBeenCalled();
});

it('shows the file first and saves those very bytes, once, when Save is pressed', async () => {
  const user = userEvent.setup();
  render(panel());
  await preview(user);
  expect(Object.keys(asked[0] ?? {})).toContain('models');
  expect(JSON.stringify(asked[0]?.models)).not.toMatch(PLANTED);
  const shown = screen.getByRole('region', { name: 'This is all that others will see' });
  expect(shown).toHaveTextContent('graph-portrait.png · 2400 × 3000 pixels · 1 KiB');
  expect(shown).toHaveTextContent('A public description.');
  expect(shown.innerHTML).not.toMatch(PLANTED);
  expect(screen.getByText(/2026-12-21 – 2026-12-27/)).toBeVisible();
  expect(urls.made).not.toHaveBeenCalled();

  let open = () => {};
  gate = new Promise((done) => (open = done));
  await user.dblClick(button('Save to this device'));
  expect(saved).toEqual([]);
  open();
  expect(
    await screen.findAllByText(/^Handed to your browser to save as graph-portrait/),
  ).toHaveLength(2);
  expect(saved).toEqual(['graph-portrait.png']);
  expect(urls.made).toHaveBeenCalledExactlyOnceWith(FILE.blob);
});

it('lets the saved file go once the browser has had time to take it', async () => {
  vi.useFakeTimers();
  files.saveFile(FILE);
  expect(document.querySelector('a')).toBeNull();
  await vi.advanceTimersByTimeAsync(9000);
  expect(urls.revoked).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(1000);
  expect(urls.revoked).toHaveBeenCalledExactlyOnceWith('blob:file');
});

it.each<[string, () => void]>([
  ['the access to the vault ended', () => world.revoke(VAULT)],
  ['the access to a vault nobody ticked ended', () => world.revoke('org')],
  ['a note was written', () => world.write()],
  [
    'a listing came back shortened',
    () => {
      world.change = (graph) => ({ ...graph, cut: true });
    },
  ],
])('throws the preview away when %s before Save', async (_name, change) => {
  const user = userEvent.setup();
  render(panel());
  await preview(user);
  change();
  await user.click(button('Save to this device'));
  expect(await screen.findAllByText(/nothing was kept/)).not.toHaveLength(0);
  expect(screen.queryByText('A public description.')).toBeNull();
  expect(saved).toEqual([]);
  expect(urls.made).not.toHaveBeenCalled();
  expect(screen.getByRole('heading', { name: 'Make a public picture' })).toHaveFocus();
});

it.each<[string, () => void]>([
  [
    'the server cannot say',
    () => {
      world.broken = new Error('canary: /vault/canary-old');
    },
  ],
  [
    'somebody else answers',
    () => {
      world.session = { ...SESSION, caller: { ...SESSION.caller, actor: 'person:bob' } };
    },
  ],
])('saves nothing when %s, and repeats no word of it', async (_name, change) => {
  const user = userEvent.setup();
  render(panel());
  await preview(user);
  change();
  await user.click(button('Save to this device'));
  expect(await screen.findByText(/could not be checked, so nothing can be made/)).toBeVisible();
  expect(document.body).not.toHaveTextContent(/canary|bob/);
  expect(saved).toEqual([]);
  world.broken = null;
  world.session = SESSION;
  await user.click(button('Try again'));
  expect(await screen.findByRole('checkbox', { name: /team\/harbor/ })).toBeVisible();
});

it('asks again before it draws: a change since the form was read draws nothing', async () => {
  const user = userEvent.setup();
  render(panel());
  await choose(user);
  world.revoke(VAULT);
  await user.click(approve());
  expect(await screen.findAllByText(/nothing was kept/)).not.toHaveLength(0);
  expect(asked).toHaveLength(0);
  expect(screen.queryByRole('checkbox', { name: /team\/harbor/ })).toBeNull();
  // Given back, the vault is not ticked by itself.
  world.session = SESSION;
  await user.click(screen.getByRole('checkbox', { name: /^org/ }));
  await user.click(approve());
  expect(await screen.findByRole('checkbox', { name: /team\/harbor/ })).not.toBeChecked();
});

it('cancels the drawing, and a file that comes late is not shown', async () => {
  const user = userEvent.setup();
  render(panel());
  await choose(user);
  await user.click(screen.getByRole('radio', { name: 'Short silent movie' }));
  await user.click(approve());
  expect(button('Cancel')).toHaveFocus();
  await waitFor(() => expect(asked).toHaveLength(1));
  act(() => asked[0]?.onProgress(0.4));
  expect(screen.getByRole('progressbar')).toHaveValue(0.4);
  expect(button('Cancel')).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(asked[0]?.signal.aborted).toBe(true);
  expect(screen.getAllByText('Cancelled. Nothing was kept.')).toHaveLength(2);
  await act(async () => {
    asked[0]?.onProgress(0.5);
    asked[0]?.done(FILE);
    await Promise.resolve();
  });
  expect(screen.queryByRole('progressbar')).toBeNull();
  expect(screen.queryByText('A public description.')).toBeNull();
  // What was chosen is still there to try again.
  expect(screen.getByRole('radio', { name: 'Short silent movie' })).toBeChecked();
  expect(approve()).toBeEnabled();
});

it.each<[string, (view: ReturnType<typeof render>) => Promise<void>]>([
  ['the preview is discarded', () => userEvent.click(button('Discard the preview'))],
  [
    'the panel is closed',
    (view) => {
      view.unmount();
      return Promise.resolve();
    },
  ],
  [
    'the page hears of another reach',
    (view) => {
      world.revoke(VAULT);
      view.rerender(panel({ session: world.session }));
      return Promise.resolve();
    },
  ],
  [
    'the page goes on to another project',
    (view) => {
      view.rerender(panel({ read: readOf('another') }));
      return Promise.resolve();
    },
  ],
])('saves nothing when %s while the access is checked', async (_name, leave) => {
  const user = userEvent.setup();
  const view = render(panel());
  await preview(user);
  let open = () => {};
  gate = new Promise((done) => (open = done));
  await user.click(button('Save to this device'));
  await leave(view);
  await act(async () => {
    open();
    await new Promise((done) => setTimeout(done, 20));
  });
  expect(saved).toEqual([]);
  expect(urls.made).not.toHaveBeenCalled();
  expect(screen.queryByText('A public description.')).toBeNull();
});

it('starts anew when the session, the period or the exclusions change', async () => {
  const user = userEvent.setup();
  const view = render(panel());
  await preview(user);
  view.rerender(panel({ exclusions: { folders: ['canary-old'] } }));
  expect(await screen.findAllByText(/changed, so this starts again/)).not.toHaveLength(0);
  expect(screen.queryByText('A public description.')).toBeNull();
  expect(screen.getByRole('checkbox', { name: /team\/harbor · 55 notes/ })).not.toBeChecked();
  // An equal session, or a new function for the same reading, starts nothing.
  await user.click(screen.getByRole('checkbox', { name: /team\/harbor/ }));
  view.rerender(
    panel({
      exclusions: { folders: ['canary-old'] },
      session: structuredClone(SESSION),
      read: readOf('harbor'),
    }),
  );
  expect(screen.getByRole('checkbox', { name: /team\/harbor/ })).toBeChecked();
});

it('makes no picture of one end while the other was not listed whole', async () => {
  const user = userEvent.setup();
  world.change = (graph) =>
    graph.resolved?.date === PERIOD.before ? { ...graph, cut: true } : graph;
  render(panel());
  await choose(user);
  expect(screen.getByRole('radio', { name: 'One picture' })).toBeChecked();
  expect(approve()).toBeDisabled();
  expect(button('List them again')).toBeVisible();
});

it('never makes another kind than the one asked for', async () => {
  const user = userEvent.setup();
  world.notes = world.notes.filter((note) => !note.path.startsWith('canary-old'));
  render(panel());
  await choose(user);
  expect(approve()).toBeEnabled();
  for (const kind of ['Before and after', 'Short silent movie']) {
    await user.click(screen.getByRole('radio', { name: kind }));
    expect(approve()).toBeDisabled();
    expect(screen.getByText(/both ends of the period take a vault/)).toBeVisible();
  }
  expect(asked).toHaveLength(0);
});

it('says why a movie became a picture, and goes back when a file cannot be drawn', async () => {
  const user = userEvent.setup();
  const view = render(panel());
  await preview(user, { ...FILE, still: 'low-memory' });
  expect(
    screen.getByText(/little memory, so the file is the movie’s closing picture/),
  ).toBeVisible();
  view.unmount();

  asked = [];
  render(panel());
  await choose(user);
  await user.click(approve());
  await waitFor(() => expect(asked).toHaveLength(1));
  await act(async () => {
    asked[0]?.fail(new Error('canary'));
    await Promise.resolve();
  });
  expect(screen.getAllByText('The file could not be made here. Nothing was kept.')).toHaveLength(2);
  expect(document.body).not.toHaveTextContent('Error');
});

it('cannot save a file before it is on the page', async () => {
  let show: (image: unknown) => void = () => undefined;
  opened = () => new Promise((done) => (show = done));
  const user = userEvent.setup();
  render(panel());
  await choose(user);
  await user.click(approve());
  await waitFor(() => expect(asked).toHaveLength(1));
  act(() => asked[0]?.done(FILE));
  await screen.findByRole('heading', { name: 'This is all that others will see' });
  const before = world.calls.length;
  await user.click(button('Save to this device'));
  expect(button('Save to this device')).toBeDisabled();
  expect(world.calls).toHaveLength(before);
  show({ width: 4, height: 5, close: () => undefined });
  await waitFor(() => expect(button('Save to this device')).toBeEnabled());
  expect(context?.drawImage).toHaveBeenCalled();
  await user.click(button('Save to this device'));
  await waitFor(() => expect(saved).toEqual(['graph-portrait.png']));
});

it.each<[string, () => void]>([
  ['the browser cannot open again', () => (opened = () => Promise.reject(new Error('canary')))],
  ['the page has no canvas for', () => (context = null)],
])('does not offer a file that %s', async (_name, fail) => {
  fail();
  const user = userEvent.setup();
  render(panel());
  await choose(user);
  await user.click(approve());
  await waitFor(() => expect(asked).toHaveLength(1));
  act(() => asked[0]?.done(FILE));
  expect(await screen.findAllByText(/could not be made here/)).toHaveLength(2);
  expect(screen.queryByRole('button', { name: 'Save to this device' })).toBeNull();
});

it.each(['reduce', 'full'])('starts the movie from the motion setting %s', async (motion) => {
  window.localStorage.setItem('exograph.motion', motion);
  const user = userEvent.setup();
  render(panel());
  await choose(user);
  await user.click(screen.getByRole('radio', { name: 'Short silent movie' }));
  await user.click(approve());
  await waitFor(() => expect(asked).toHaveLength(1));
  expect(asked[0]?.look).toMatchObject({ kind: 'movie', gentle: motion === 'reduce' });
});

it.each(['Approve', 'Save'])(
  'drops what it showed as soon as %s hears of another reach',
  async (at) => {
    const user = userEvent.setup();
    render(panel());
    if (at === 'Save') await preview(user);
    else await choose(user);
    world.revoke(VAULT);
    // The session is answered, and the lists are not.
    let open = () => {};
    const { get } = world.api;
    world.api.get = (async (...args: Parameters<typeof get>) => {
      await new Promise<void>((done) => (open = done));
      return get(...args);
    }) as typeof get;
    await user.click(at === 'Save' ? button('Save to this device') : approve());
    await waitFor(() => expect(screen.queryByText(/team\/harbor/)).toBeNull());
    expect(screen.queryByText('A public description.')).toBeNull();
    // Nothing on the page leads back to it.
    expect(screen.queryByRole('button', { name: /Cancel|Discard|Save|Approve/ })).toBeNull();
    world.api.get = get;
    open();
    expect(await screen.findByRole('checkbox', { name: /^org/ })).toBeVisible();
    expect(screen.queryByText(/team\/harbor/)).toBeNull();
    expect(screen.getAllByText(/nothing was kept/)).not.toHaveLength(0);
    expect(saved).toEqual([]);
  },
);

it.each(['opening', 'Approve', 'Try again', 'Save'])(
  'asks for no list or text once the session is somebody else’s, at %s',
  async (at) => {
    const user = userEvent.setup();
    // The same reach, and a word to look for in every note.
    const other = { ...SESSION, caller: { ...SESSION.caller, actor: 'person:bob' } };
    if (at === 'opening') world.session = other;
    const onSession = vi.fn();
    render(panel({ exclusions: { words: ['zebra'] }, onSession }));
    if (at === 'Save') await preview(user);
    else if (at !== 'opening') await choose(user);
    if (at === 'Try again') {
      world.broken = new Error('gone');
      await user.click(approve());
      await screen.findByRole('button', { name: 'Try again' });
      world.broken = null;
    }
    if (at !== 'opening') {
      world.session = other;
      world.calls = [];
      await user.click(
        at === 'Approve' ? approve() : button(at === 'Save' ? 'Save to this device' : at),
      );
    }
    expect(await screen.findByText(/could not be checked, so nothing can be made/)).toBeVisible();
    // Two at the opening: strict mode mounts twice.
    expect(world.calls.filter((call) => call !== 'session')).toEqual([]);
    if (at !== 'opening') expect(world.calls).toEqual(['session']);
    expect(onSession).toHaveBeenLastCalledWith(other);
    expect(screen.queryByText('A public description.')).toBeNull();
    expect(saved).toEqual([]);
    expect(urls.made).not.toHaveBeenCalled();
  },
);
