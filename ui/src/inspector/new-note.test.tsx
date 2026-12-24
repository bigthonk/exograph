// The palette's New observation and New note (design spec 5), and the composer on its own
// at `/inspect?compose=new` (8.4): any note of a vault the person writes, new or not;
// once written, the Inspector opens the note on the new line. The composer is stood in
// for by one that appends at once; Composer.test.tsx checks the real one's create mode.

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { AppendResult, ReadResult, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import type { ComposerProps } from '../provenance';
import {
  ADA,
  CHECKSUM,
  LINES,
  NOTE,
  NOTE_READ,
  VAULT,
  noteLoc,
  obsLine,
  scriptedClient,
} from '../provenance/testing';
import { WRITER } from '../compose/testing';
import { SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import {
  REASON_AS_OF,
  REASON_NO_VAULT,
  REASON_NOT_A_PERSON,
  REASON_READ_ONLY,
  REASON_SOURCE,
} from './gate';
import { setViewportWidth } from './viewport';

const asked = vi.hoisted(() => ({ requests: [] as ComposerProps['request'][] }));

const NEW_ID = 'eeeeeeeeeeee';

vi.mock('./ComposerHost', () => ({
  ComposerHost: ({ request, onDone, onCancel }: ComposerProps) => {
    asked.requests.push(request);
    // The person named the note in the composer: the fixtures' note.
    const result: AppendResult = {
      vault: request.vault,
      note: request.note || 'decisions/refund-window.md',
      checksum: `sha256:${'1'.repeat(64)}`,
      write_id: 'w-0010',
      author: ADA,
      written: [{ line: 15, line_id: 'eeeeeeeeeeee' }],
      text: ['- [decision] Refunds close after 30 days #stated (by:ada@1a2b3c4d 2026-12-21)'],
    };
    return (
      <div role="dialog" aria-label="Stand-in composer">
        <button
          type="button"
          onClick={() => {
            onDone(result);
          }}
        >
          Append
        </button>
        <button type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    );
  },
}));

/** The note as read once the new line is in its file. */
const WRITTEN: ReadResult = {
  ...NOTE_READ,
  text: `${NOTE_READ.text}- [decision] Refunds close after 30 days #stated (by:ada@1a2b3c4d 2026-12-21)\n`,
  lines: [
    ...LINES,
    obsLine({ loc: noteLoc(15, NEW_ID), category: 'decision', date: '2026-12-21' }),
  ],
};

function setup(
  at: string,
  session: Session = WRITER,
  read: (written: boolean, args: Record<string, unknown>) => unknown = (written) =>
    written ? WRITTEN : NOTE_READ,
) {
  let written = false;
  const client = scriptedClient((tool, args) => {
    if (tool === 'links') return { more: false, edges: [] };
    if (tool === 'read') return read(written, args);
    if (tool === 'search') return { hits: [], more: false };
    throw new Error(`unexpected ${tool}`);
  });
  const router = createMemoryRouter(ROUTES, { initialEntries: ['/atlas', at] });
  render(
    <ThemeProvider>
      <SessionProvider client={Object.assign(client, { session: () => Promise.resolve(session) })}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return {
    router,
    write: () => {
      written = true;
    },
  };
}

const params = (router: ReturnType<typeof setup>['router']) =>
  Object.fromEntries(new URLSearchParams(router.state.location.search));

async function runInPalette(user: ReturnType<typeof userEvent.setup>, title: string) {
  await user.keyboard('{Control>}k{/Control}');
  const dialog = screen.getByRole('dialog', { name: 'Command palette' });
  await user.keyboard(title);
  expect(within(dialog).getAllByRole('option')[0]).toHaveTextContent(title);
  await user.keyboard('{Enter}');
  await act(() => Promise.resolve());
}

const HREF = `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTE)}`;

describe('the composer on its own', () => {
  beforeEach(() => {
    setViewportWidth(1280);
    asked.requests = [];
  });

  it('starts empty in the person’s own vault, and opens the note it wrote on the new line', async () => {
    const user = userEvent.setup();
    const { router, write } = setup('/inspect?compose=new');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    expect(asked.requests[0]).toEqual({
      kind: 'new',
      vault: WRITER.vaults.write[0],
      note: '',
      title: '',
      checksum: '',
    });
    write();
    await user.click(screen.getByRole('button', { name: 'Append' }));
    const list = await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    expect(router.state.location.pathname).toBe('/inspect');
    await waitFor(() => {
      expect(params(router)).toEqual({ vault: VAULT, note: NOTE, line: NEW_ID });
    });
    expect(await within(list).findByRole('option', { selected: true })).toHaveTextContent(
      'Refunds close after 30 days',
    );
    expect(list).toHaveFocus();
    expect(screen.getByText('Appended 1 line to Refund window.')).toBeInTheDocument();
    // The composer's entry gave way to the note's: Back goes to where it was opened from.
    await act(() => router.navigate(-1));
    expect(router.state.location.pathname).toBe('/atlas');
  });

  it('reads the write out through a live region there from the first render', async () => {
    const user = userEvent.setup();
    let release: (() => void) | undefined;
    const { write } = setup('/inspect?compose=new', WRITER, (written) =>
      written
        ? new Promise((resolve) => {
            release = () => {
              resolve(WRITTEN);
            };
          })
        : NOTE_READ,
    );
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    write();
    await user.click(screen.getByRole('button', { name: 'Append' }));
    // The note is loading: the region is there, empty, before the summary comes.
    await screen.findByText('Loading the note', { exact: false });
    const region = document.querySelector('[aria-live="polite"].sr-only');
    expect(region).not.toBeNull();
    expect(region).toHaveTextContent('');
    act(() => {
      release?.();
    });
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    expect(document.querySelector('[aria-live="polite"].sr-only')).toBe(region);
    await waitFor(() => expect(region).toHaveTextContent('Appended 1 line to Refund window.'));
  });

  it('says the write once: a later reason, asked again, does not bring it back', async () => {
    const user = userEvent.setup();
    const { router, write } = setup('/inspect?compose=new');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    write();
    await user.click(screen.getByRole('button', { name: 'Append' }));
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    const region = document.querySelector('[aria-live="polite"].sr-only');
    await waitFor(() => expect(region).toHaveTextContent('Appended 1 line to Refund window.'));
    // At a past date the same view refuses New observation, and says why each time.
    await act(() =>
      router.navigate(
        `${router.state.location.pathname}${router.state.location.search}&as_of=2026-11-15`,
      ),
    );
    await runInPalette(user, 'New observation');
    await waitFor(() => expect(region).toHaveTextContent(REASON_AS_OF));
    await runInPalette(user, 'New observation');
    expect(region).toHaveTextContent(/^$/);
    await waitFor(() => expect(region).toHaveTextContent(REASON_AS_OF));
  });

  it('focuses the written line while it waits for the index', async () => {
    const user = userEvent.setup();
    // The note as first read does not list the new line yet.
    setup('/inspect?compose=new');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    await user.click(screen.getByRole('button', { name: 'Append' }));
    const row = await screen.findByText('Appended (indexing…)');
    const list = screen.getByRole('listbox', { name: 'Lines of Refund window' });
    expect(list).toHaveFocus();
    expect(list).toHaveAttribute('aria-activedescendant', row.closest('[role="option"]')?.id);
  });

  it('says nothing of the write again once the entry is read', async () => {
    const user = userEvent.setup();
    const { router, write } = setup('/inspect?compose=new');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    write();
    await user.click(screen.getByRole('button', { name: 'Append' }));
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    expect(router.state.location.state).toBeNull();
  });

  it('Cancel leaves the Inspector without a note', async () => {
    const user = userEvent.setup();
    const { router } = setup('/inspect?compose=new');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(params(router)).toEqual({});
    expect(screen.getByRole('heading', { name: 'Pick a note to inspect.' })).toBeInTheDocument();
    // The palette's view is gone, so focus is not left on nothing (spec 7).
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Inspector', level: 1 })).toHaveFocus(),
    );
  });

  it.each([
    [
      'a caller who is not one person',
      {
        ...WRITER,
        caller: {
          actor: 'agent:ada-bot',
          chain: ['person:ada', 'agent:ada-bot'],
          identity_trust: 'local' as const,
        },
      },
      '/inspect?compose=new',
      REASON_NOT_A_PERSON,
    ],
    [
      'a person with no vault to write',
      { ...WRITER, vaults: { read: [VAULT], write: [] } },
      '/inspect?compose=new',
      REASON_NO_VAULT,
    ],
    ['a past date', WRITER, '/inspect?compose=new&as_of=2026-11-15', REASON_AS_OF],
  ])('is not opened for %s, and says why', async (_name, session, at, reason) => {
    setup(at, session);
    expect(await screen.findByText(reason)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('the composer on its own at a date the page refuses', () => {
  beforeEach(() => {
    setViewportWidth(1280);
    asked.requests = [];
  });

  it('opens at Now, as the page shows, not as at a past date', async () => {
    setup('/inspect?compose=new&as_of=garbage');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    expect(screen.queryByText(REASON_AS_OF)).not.toBeInTheDocument();
  });
});

describe('the palette’s New observation and New note', () => {
  beforeEach(() => {
    setViewportWidth(1280);
    asked.requests = [];
  });

  it('New note opens the composer on its own, from any view', async () => {
    const user = userEvent.setup();
    const { router } = setup('/search');
    await screen.findByRole('heading', { name: 'Search', level: 1 });
    await runInPalette(user, 'New note');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    expect(router.state.location.pathname).toBe('/inspect');
    expect(params(router)).toEqual({ compose: 'new' });
    expect(asked.requests[0]).toMatchObject({ kind: 'new', note: '' });
  });

  it.each(['New note', 'New observation'])(
    '%s from a view at a past date stays at that date, and says why nothing is written',
    async (title) => {
      const user = userEvent.setup();
      const { router } = setup('/search?q=refund&as_of=2026-11-15', { ...SESSION, ...WRITER });
      await screen.findByRole('heading', { name: 'Search', level: 1 });
      await runInPalette(user, title);
      expect(router.state.location.pathname).toBe('/inspect');
      expect(params(router)).toEqual({ compose: 'new', as_of: '2026-11-15' });
      expect(await screen.findByText(REASON_AS_OF)).toBeInTheDocument();
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    },
  );

  it('New observation writes to the note shown, as n does there', async () => {
    const user = userEvent.setup();
    const { router } = setup(HREF);
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await runInPalette(user, 'New observation');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    expect(params(router)).toEqual({ vault: VAULT, note: NOTE, compose: 'new' });
    expect(asked.requests[0]).toMatchObject({ kind: 'new', vault: VAULT, note: NOTE });
  });

  it('New observation on a note the person cannot write says why, and opens nothing', async () => {
    const user = userEvent.setup();
    const { router } = setup(HREF, { ...WRITER, vaults: { read: [VAULT], write: ['org'] } });
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await runInPalette(user, 'New observation');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(params(router)).toEqual({ vault: VAULT, note: NOTE });
    const region = document.querySelector('[aria-live="polite"].sr-only');
    await waitFor(() => expect(region).toHaveTextContent(REASON_READ_ONLY));
    // Asked again, it is said again: the region empties before the same words return.
    await runInPalette(user, 'New observation');
    expect(region).toHaveTextContent(/^$/);
    await waitFor(() => expect(region).toHaveTextContent(REASON_READ_ONLY));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('New observation on a note that cannot be read opens the composer on its own', async () => {
    const user = userEvent.setup();
    const { router } = setup('/inspect?vault=org&note=missing.md', WRITER, () =>
      Promise.reject(new ApiError(404, 'not_found', 'no note missing.md')),
    );
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    await runInPalette(user, 'New observation');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    expect(params(router)).toEqual({ compose: 'new' });
  });

  it('New observation with no note shown opens the composer on its own', async () => {
    const user = userEvent.setup();
    const { router } = setup('/search', { ...SESSION, ...WRITER });
    await screen.findByRole('heading', { name: 'Search', level: 1 });
    await runInPalette(user, 'New observation');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    expect(params(router)).toEqual({ compose: 'new' });
  });
});

// The server refuses every write under sources/, in a vault the person writes too.
describe('New observation on a source', () => {
  const SOURCE = 'sources/mynotes/garden.md';
  const AT = { vault: VAULT, note: SOURCE };

  beforeEach(() => {
    setViewportWidth(1280);
    asked.requests = [];
  });

  /** The source open in the Inspector, and its New observation button. */
  async function open(more: Record<string, string> = {}) {
    const read: ReadResult = {
      loc: { vault: VAULT, note: SOURCE, checksum: CHECKSUM },
      text: '# Garden\n\nTomatoes go in the south bed.\n',
      truncated: false,
    };
    const { router } = setup(
      `/inspect?${new URLSearchParams({ ...AT, ...more }).toString()}`,
      WRITER,
      () => read,
    );
    await screen.findByRole('region', { name: 'Text of the note' });
    return { router, button: screen.getByRole('button', { name: /^New observation/ }) };
  }

  function expectNoComposer(router: ReturnType<typeof setup>['router']) {
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(asked.requests).toEqual([]);
    expect(params(router)).toEqual(AT);
  }

  it('is off on the button, which says why', async () => {
    const user = userEvent.setup();
    const { router, button } = await open();
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toHaveAccessibleDescription(REASON_SOURCE);
    expect(screen.getByText(REASON_SOURCE)).toBeVisible();
    await user.click(button);
    expectNoComposer(router);
  });

  it('is not opened with n', async () => {
    const user = userEvent.setup();
    const { router } = await open();
    await user.keyboard('n');
    expectNoComposer(router);
  });

  it('is not opened from the palette, which says why', async () => {
    const user = userEvent.setup();
    const { router } = await open();
    await runInPalette(user, 'New observation');
    const region = document.querySelector('[aria-live="polite"].sr-only');
    await waitFor(() => expect(region).toHaveTextContent(REASON_SOURCE));
    expectNoComposer(router);
  });

  it.each([
    ['its path', SOURCE],
    ['its title', 'Garden'],
  ])('is not opened by an address that asks for it by %s', async (_name, note) => {
    await open({ note, compose: 'new' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(asked.requests).toEqual([]);
  });

  it('leaves New note, which names its own note, as it is', async () => {
    const user = userEvent.setup();
    const { router } = await open();
    await runInPalette(user, 'New note');
    await screen.findByRole('dialog', { name: 'Stand-in composer' });
    expect(params(router)).toEqual({ compose: 'new' });
    expect(asked.requests[0]).toMatchObject({ kind: 'new', note: '' });
  });
});
