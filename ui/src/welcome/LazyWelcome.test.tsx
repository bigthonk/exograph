// The welcome page and the sample walkthrough come in a chunk of their own. Does the Atlas
// leave it alone until one of them is shown, and does the reader keep a page, a retry and
// the way to the Atlas while it loads or when it cannot be loaded?

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { beforeEach, expect, it, vi } from 'vitest';

import { answerFromWorld, makeFixtureWorld } from '../atlas/fixture';
import { graphClient, quietCanvas, renderApp } from '../atlas/test-helpers';
import { KeyboardContext, type KeyboardValue } from '../keyboard/context';
import { STATUS } from '../test/fixtures';
import { LazyWelcome, type LoadWelcome } from './LazyWelcome';

/** How often the page's module was asked for, and what holds its answer back. */
const chunk = vi.hoisted(() => {
  let open: () => void = () => undefined;
  const held = new Promise<void>((resolve) => {
    open = resolve;
  });
  return { loads: 0, held, open };
});
vi.mock('./Welcome', async (original) => {
  chunk.loads += 1;
  await chunk.held;
  return original();
});

/** An answer held back until the test lets it through or fails it. */
function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (error: Error) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** Lets answers already given reach the page, so that "not shown" is said of a settled page. */
async function settled() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

type Module = Awaited<ReturnType<LoadWelcome>>;
const STUB: Module = { Welcome: () => <h1>The page that arrived</h1> };

/** The page alone at `path`, from a loader the test answers. */
function renderAlone(path: string) {
  const answers: Array<ReturnType<typeof deferred<Module>>> = [];
  const load: LoadWelcome = () => {
    const answer = deferred<Module>();
    answers.push(answer);
    return answer.promise;
  };
  const onOpenAtlas = vi.fn();
  // The overlays a view has said are open, as the frame counts them.
  const overlays = { open: 0 };
  const keyboard: KeyboardValue = {
    characterKeys: true,
    setCharacterKeys: () => undefined,
    overlayOpen: false,
    openKeyboardMap: () => undefined,
    registerOverlay: () => {
      overlays.open += 1;
      return () => {
        overlays.open -= 1;
      };
    },
  };
  const mount = () => {
    const router = createMemoryRouter(
      [{ path: '/atlas', element: <LazyWelcome load={load} onOpenAtlas={onOpenAtlas} /> }],
      { initialEntries: [path] },
    );
    const view = render(
      <KeyboardContext value={keyboard}>
        <RouterProvider router={router} />
      </KeyboardContext>,
    );
    return { router, unmount: view.unmount };
  };
  return { answers, onOpenAtlas, overlays, mount, ...mount() };
}

beforeEach(() => {
  quietCanvas();
  localStorage.setItem('exograph.atlas.skin', 'classic');
  sessionStorage.clear();
});

// First of the file: the module counted here is loaded once for all of its tests.
it('leaves the chunk alone on a populated root, and shows a loading state in place of the Atlas while it loads', async () => {
  const user = userEvent.setup();
  const world = makeFixtureWorld(['eng'], 2);
  const client = graphClient({
    answer: (query) => answerFromWorld(world, query),
    tools: { status: STATUS },
  });
  const router = renderApp(client, '/atlas');
  await screen.findByRole('heading', { name: 'Atlas', level: 1 });
  await waitFor(() => expect(screen.getByRole('treeitem', { name: /^eng, / })).toBeVisible());
  await act(() => router.navigate('/atlas?vault=eng'));
  await settled();
  // A run that never asks for the welcome page or the walkthrough does not fetch them.
  expect(chunk.loads).toBe(0);

  await act(() => router.navigate('/atlas?vault=eng&walkthrough=1#evidence'));
  await waitFor(() => expect(chunk.loads).toBe(1));
  expect(screen.getByRole('status')).toHaveTextContent('Loading the sample walkthrough');
  // Neither the map of the project nor a sample that is not there yet.
  expect(screen.queryByRole('heading', { name: 'Atlas', level: 1 })).toBeNull();
  expect(screen.queryByRole('tree')).toBeNull();
  expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();

  await act(async () => {
    chunk.open();
    await chunk.held;
  });
  // As before: the heading of the page takes the focus, and the way back keeps the address.
  const heading = await screen.findByRole('heading', { level: 1, name: 'Sample memory' });
  expect(heading).toHaveFocus();
  expect(screen.queryByRole('status', { name: 'Loading the sample walkthrough' })).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Return to current project' }));
  expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
  expect(router.state.location.search).toBe('?vault=eng');
  expect(router.state.location.hash).toBe('#evidence');

  // Once it has arrived it is not asked for again, and is there with no loading state.
  await act(() => router.navigate('/atlas?vault=eng&walkthrough=1'));
  expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
  expect(chunk.loads).toBe(1);
});

it('says that the welcome page could not be loaded, with a retry and the way to the Atlas', async () => {
  const user = userEvent.setup();
  const { answers, onOpenAtlas, overlays, mount, unmount } = renderAlone('/atlas');
  expect(screen.getByRole('status')).toHaveTextContent('Loading the welcome page');
  expect(screen.queryByRole('alert')).toBeNull();
  // The welcome page is no overlay, loading or not: the keys of the frame stay as they are.
  expect(overlays.open).toBe(0);

  await act(async () => {
    answers[0]?.reject(new TypeError('Failed to fetch dynamically imported module'));
    await answers[0]?.promise.catch(() => undefined);
  });
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('The server could not be reached');
  expect(alert).toHaveTextContent('The welcome page could not be loaded.');
  // The browser's own words name the file; they are not the reader's to act on.
  expect(alert).not.toHaveTextContent('dynamically imported');
  expect(screen.queryByRole('status')).toBeNull();

  // The Atlas does not wait for the page.
  await user.click(screen.getByRole('button', { name: 'Open Atlas' }));
  expect(onOpenAtlas).toHaveBeenCalledTimes(1);

  // Try again asks once more, and says that it is loading meanwhile.
  await user.click(screen.getByRole('button', { name: 'Try again' }));
  await waitFor(() => expect(answers).toHaveLength(2));
  expect(screen.getByRole('status')).toHaveTextContent('Loading the welcome page');
  expect(screen.queryByRole('alert')).toBeNull();

  // A second failure is told as the first was.
  await act(async () => {
    answers[1]?.reject(new TypeError('Failed to fetch dynamically imported module'));
    await answers[1]?.promise.catch(() => undefined);
  });
  await user.click(
    within(await screen.findByRole('alert')).getByRole('button', { name: 'Try again' }),
  );
  await waitFor(() => expect(answers).toHaveLength(3));
  await act(async () => {
    answers[2]?.resolve(STUB);
    await answers[2]?.promise;
  });
  expect(await screen.findByRole('heading', { name: 'The page that arrived' })).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.queryByRole('status')).toBeNull();

  // Shown a second time, the page that has arrived is there at once: it is not asked for
  // again, and no loading state comes before it.
  unmount();
  mount();
  expect(screen.getByRole('heading', { name: 'The page that arrived' })).toBeVisible();
  expect(screen.queryByRole('status')).toBeNull();
  expect(answers).toHaveLength(3);
});

it('lets the reader of a walkthrough that could not be loaded go back to their project', async () => {
  const user = userEvent.setup();
  const { answers, onOpenAtlas, overlays, router } = renderAlone(
    '/atlas?vault=eng&note=decisions.md&walkthrough=1#evidence',
  );
  expect(screen.getByRole('status')).toHaveTextContent('Loading the sample walkthrough');
  // As under the walkthrough itself, the keys of the Atlas underneath are quiet from the
  // moment it is asked for, and while its failure is in front.
  expect(overlays.open).toBe(1);
  await act(async () => {
    answers[0]?.reject(new TypeError('Failed to fetch dynamically imported module'));
    await answers[0]?.promise.catch(() => undefined);
  });
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The sample walkthrough could not be loaded.',
  );
  expect(screen.getByRole('button', { name: 'Try again' })).toBeVisible();
  expect(overlays.open).toBe(1);
  // The way out is the walkthrough's own: the selection and the fragment stay.
  expect(screen.queryByRole('button', { name: 'Open Atlas' })).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Return to current project' }));
  expect(router.state.location.search).toBe('?vault=eng&note=decisions.md');
  expect(router.state.location.hash).toBe('#evidence');
  expect(onOpenAtlas).not.toHaveBeenCalled();
  // Back in the project, the keys are its own again.
  expect(overlays.open).toBe(0);
});
