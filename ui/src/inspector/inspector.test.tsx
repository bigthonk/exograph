// The inspector in the real app shell (router, keyboard, session), against a scripted
// server: design spec 8.3, and the inspector rows of sections 6, 7, 9 and 11.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { ApiClient } from '../api/client';
import type { ReadResult, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import {
  ANCHOR,
  CHECKSUM,
  COMMIT,
  LINES,
  NOTE,
  NOTE_READ,
  NOTE_TEXT,
  VAULT,
  scriptedClient,
} from '../provenance/testing';
import { WriteTransportContext, type WriteTransport } from '../compose';
import { fakeTransport } from '../compose/testing';
import { SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { REST_MS } from './AtRest';
import { setViewportWidth } from './viewport';
import { REASON_AS_OF, REASON_READ_ONLY } from './gate';

const ADA_SESSION: Session = {
  ...SESSION,
  caller: { actor: 'person:ada', chain: ['person:ada'], identity_trust: 'local' },
  vaults: { read: [VAULT, 'org'], write: [VAULT] },
};

const HREF = `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTE)}`;

function renderApp(client: ApiClient, path: string, transport?: WriteTransport) {
  const router = createMemoryRouter(ROUTES, { initialEntries: [path] });
  const routed = <RouterProvider router={router} />;
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        {transport ? (
          <WriteTransportContext.Provider value={transport}>
            {routed}
          </WriteTransportContext.Provider>
        ) : (
          routed
        )}
      </SessionProvider>
    </ThemeProvider>,
  );
  return router;
}

/** A server holding the fixture note; `read` answers can be replaced per test. */
function server(
  options: {
    session?: Session;
    read?: (args: Record<string, unknown>) => unknown;
    links?: (args: Record<string, unknown>) => unknown;
  } = {},
) {
  const client = scriptedClient((tool, args) => {
    if (tool === 'read') return options.read ? options.read(args) : NOTE_READ;
    if (tool === 'links') return options.links ? options.links(args) : { more: false, edges: [] };
    throw new Error(`unexpected ${tool}`);
  });
  const session = options.session ?? ADA_SESSION;
  return Object.assign(client, { session: () => Promise.resolve(session) });
}

function params(router: ReturnType<typeof renderApp>) {
  return new URLSearchParams(router.state.location.search);
}

/** What the panel says of the fixture's line 7eb7bae91f7a, before anything else. */
const AI_HEADLINE = 'cursor-ada, an AI assistant, inferred this';

async function listbox() {
  return screen.findByRole('listbox', { name: 'Lines of Refund window' });
}

describe('the inspector', () => {
  beforeEach(() => {
    setViewportWidth(1280);
  });

  it('asks for a note when none is given, with the time-travel bar', async () => {
    const user = userEvent.setup();
    const router = renderApp(server(), '/inspect');
    expect(await screen.findByRole('heading', { name: 'Inspector', level: 1 })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Pick a note to inspect.' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open Search' })).toHaveAttribute('href', '/search');
    // The bar is always there (spec 4): no ticks yet, and the date field sets as_of.
    expect(screen.getByRole('slider', { name: 'View the brain as of' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('As of date'), { target: { value: '2026-11-15' } });
    expect(params(router).get('as_of')).toBe('2026-11-15');
    await user.click(screen.getByRole('button', { name: 'Now' }));
    expect(params(router).get('as_of')).toBeNull();
  });

  it('reads the note at detailed and lists every observation and relation in file order', async () => {
    let send: () => void = () => undefined;
    const sent = new Promise<void>((resolve) => {
      send = resolve;
    });
    const client = server({ read: () => sent.then(() => NOTE_READ) });
    renderApp(client, HREF);
    expect(await screen.findByText('Loading the note')).toBeInTheDocument();
    expect(screen.getByRole('slider', { name: 'View the brain as of' })).toBeInTheDocument();
    send();
    const list = await listbox();
    expect(client.calls[0]).toEqual({
      tool: 'read',
      args: { note: NOTE, vault: VAULT, verbosity: 'detailed' },
    });
    expect(screen.getByRole('heading', { name: 'Refund window', level: 2 })).toBeInTheDocument();
    expect(screen.getByText('sha256:ab12cd34…')).toHaveAttribute('title', CHECKSUM);
    const options = within(list).getAllByRole('option');
    expect(options).toHaveLength(5);
    expect(options[0]).toHaveTextContent('[decision]');
    expect(options[0]).toHaveTextContent('The refund window is 30 days');
    expect(options[1]).toHaveTextContent('Refunds go through code://');
    expect(options[4]).toHaveAccessibleName('Relation depends_on Payments Platform');
    expect(options[4]).toHaveAttribute('aria-disabled', 'true');
    // Options hold no links (spec 11).
    expect(within(list).queryAllByRole('link')).toEqual([]);
    expect(screen.getByText('4 lines')).toBeInTheDocument();
    expect(screen.getByText('1 defect')).toBeInTheDocument();
  });

  it('says what to do with no line selected', async () => {
    renderApp(server(), HREF);
    await listbox();
    expect(
      screen.getByText(
        'Select a line to see who wrote it, on what evidence, and what replaced it.',
      ),
    ).toBeInTheDocument();
  });

  it('selects the line the address names and shows its lineage', async () => {
    const citing = {
      kind: 'relation' as const,
      name: 'endorses',
      from: { vault: 'org', note: 'reviews/q4.md', checksum: CHECKSUM, line_id: 'dddddddddddd' },
      to: { vault: VAULT, note: NOTE, checksum: CHECKSUM, line_id: '7eb7bae91f7a' },
      depth: 1,
    };
    const client = server({
      links: (args) =>
        args['direction'] === 'in' ? { more: false, edges: [citing] } : { more: false, edges: [] },
    });
    renderApp(client, `${HREF}&line=7eb7bae91f7a`);
    const list = await listbox();
    const option = within(list).getAllByRole('option')[1];
    expect(option).toHaveAttribute('aria-selected', 'true');
    expect(list).toHaveAttribute('aria-activedescendant', option?.id);
    const lineage = screen.getByRole('complementary', { name: 'Why this line' });
    expect(within(lineage).getByRole('heading', { name: AI_HEADLINE })).toBeInTheDocument();
    for (const name of [
      'Author',
      'Evidence',
      'Time',
      'Replacement',
      'Cited by',
      'Served to the session',
    ]) {
      expect(within(lineage).getByRole('heading', { name })).toBeInTheDocument();
    }
    await waitFor(() => {
      expect(client.calls.filter((c) => c.tool === 'links')).toHaveLength(2);
    });
    const cited = within(lineage).getByRole('region', { name: 'Cited by' });
    expect(await within(cited).findByText('endorses')).toBeInTheDocument();
    expect(within(cited).getByRole('link', { name: /q4/ })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=reviews%2Fq4.md&line=dddddddddddd',
    );
    expect(client.calls.filter((c) => c.tool === 'links').map((c) => c.args)).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ line_id: '7eb7bae91f7a', kind: ['evidence'], direction: 'out' }),
        expect.objectContaining({ line_id: '7eb7bae91f7a', direction: 'in' }),
      ]),
    );
  });

  it('moves with j and k and the arrow keys, and keeps the line in the address', async () => {
    const user = userEvent.setup();
    const router = renderApp(server(), HREF);
    const list = await listbox();
    await user.keyboard('j');
    expect(params(router).get('line')).toBe('d7e2abc9b87a');
    expect(list).toHaveFocus();
    await user.keyboard('jj');
    expect(params(router).get('line')).toBe('a1b2c3d4e5f6');
    await user.keyboard('k');
    expect(params(router).get('line')).toBe('7eb7bae91f7a');
    await user.keyboard('{End}');
    expect(params(router).get('line')).toBe('0f1e2d3c4b5a');
    // The relation row after it cannot be selected.
    await user.keyboard('{ArrowDown}');
    expect(params(router).get('line')).toBe('0f1e2d3c4b5a');
    await user.keyboard('{Home}');
    expect(params(router).get('line')).toBe('d7e2abc9b87a');
    // A click selects the line and gives the list the focus, so its keys work next.
    screen.getByRole('slider', { name: 'View the brain as of' }).focus();
    await user.click(within(list).getAllByRole('option')[2] as HTMLElement);
    expect(params(router).get('line')).toBe('a1b2c3d4e5f6');
    expect(list).toHaveFocus();
    await user.keyboard('{ArrowUp}');
    expect(params(router).get('line')).toBe('7eb7bae91f7a');
  });

  it('goes to the last line on Up or k with nothing selected, and the first on Down or j', async () => {
    const user = userEvent.setup();
    const router = renderApp(server(), HREF);
    const list = await listbox();
    list.focus();
    await user.keyboard('{ArrowUp}');
    expect(params(router).get('line')).toBe('0f1e2d3c4b5a');
    await user.keyboard('{Escape}');
    await user.keyboard('{ArrowDown}');
    expect(params(router).get('line')).toBe('d7e2abc9b87a');
    await user.keyboard('{Escape}');
    await user.keyboard('k');
    expect(params(router).get('line')).toBe('0f1e2d3c4b5a');
    await user.keyboard('{Escape}');
    await user.keyboard('j');
    expect(params(router).get('line')).toBe('d7e2abc9b87a');
  });

  it('keeps each line in the history, so Back returns to the last one', async () => {
    const user = userEvent.setup();
    const router = renderApp(server(), `${HREF}&line=d7e2abc9b87a`);
    await listbox();
    await user.keyboard('jj');
    expect(params(router).get('line')).toBe('a1b2c3d4e5f6');
    await act(async () => {
      await router.navigate(-1);
    });
    expect(params(router).get('line')).toBe('7eb7bae91f7a');
    expect(await screen.findByRole('heading', { name: AI_HEADLINE })).toBeInTheDocument();
  });

  it('marks the line a key selects at once, and explains only the one it rests on', async () => {
    const user = userEvent.setup();
    const asked = new Set<unknown>();
    const links = (args: Record<string, unknown>) => {
      asked.add(args['line_id']);
      return { more: false, edges: [] };
    };
    renderApp(server({ links }), HREF);
    const list = await listbox();
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    // The status of the line comes first in the panel and is not held back (issue 1518): in
    // the frame of the key it only says that it checks, and nothing is asked for it.
    const status = () => panel.querySelector('[aria-label="Decision status"]');
    // What is drawn under it, whether or not it is held back (compose.test.tsx has what
    // that means).
    const drawn = () => {
      const copy = panel.cloneNode(true) as HTMLElement;
      copy.querySelector('[aria-label="Decision status"]')?.remove();
      return copy.innerHTML.replace(' inert=""', '');
    };
    const empty = drawn();
    expect(status()).toBeNull();
    // No frame is painted until the test says so.
    const frames = new Map<number, FrameRequestCallback>();
    let last = 0;
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((run) => {
      last += 1;
      frames.set(last, run);
      return last;
    });
    vi.spyOn(window, 'cancelAnimationFrame').mockImplementation((id) => {
      frames.delete(id);
    });
    const selected = () => within(list).getAllByRole('option', { selected: true });
    list.focus();
    await user.keyboard('j');
    const first = selected();
    expect(first).toHaveLength(1);
    expect(drawn()).toBe(empty);
    const checking = status()?.outerHTML;
    expect(status()).toHaveAttribute('data-current-state', 'loading');
    expect(status()).toHaveTextContent(/^Checking status…Verifying/);
    // A next key moves the mark. Until its frame is painted, no wait has begun.
    await user.keyboard('j');
    expect(selected()).toHaveLength(1);
    expect(selected()).not.toEqual(first);
    await new Promise((resolve) => {
      window.setTimeout(resolve, REST_MS + 50);
    });
    expect(drawn()).toBe(empty);
    expect(status()?.outerHTML).toBe(checking);
    expect(asked.size).toBe(0);
    act(() => {
      for (const run of frames.values()) run(performance.now());
    });
    expect(drawn()).toBe(empty);
    expect(status()?.outerHTML).toBe(checking);
    expect(await within(panel).findByRole('heading', { name: AI_HEADLINE })).toBeInTheDocument();
    // The server was not asked about the line passed on the way.
    expect([...asked]).toEqual(['7eb7bae91f7a']);
    // With nothing selected there is nothing to wait for.
    await user.keyboard('{Escape}');
    expect(drawn()).toBe(empty);
    expect(status()).toBeNull();
  });

  it('clears the selection on Escape, from the list or anywhere on the page', async () => {
    const user = userEvent.setup();
    const router = renderApp(server(), `${HREF}&line=d7e2abc9b87a`);
    const list = await listbox();
    list.focus();
    await user.keyboard('{Escape}');
    expect(params(router).get('line')).toBeNull();
    expect(list).not.toHaveAttribute('aria-activedescendant');
    // With the focus on an action or the slider, Escape still clears it.
    await user.keyboard('j');
    expect(params(router).get('line')).toBe('d7e2abc9b87a');
    (await screen.findByRole('button', { name: /^Correct/ })).focus();
    await user.keyboard('{Escape}');
    expect(params(router).get('line')).toBeNull();
    await user.keyboard('j');
    screen.getByRole('slider', { name: 'View the brain as of' }).focus();
    await user.keyboard('{Escape}');
    expect(params(router).get('line')).toBeNull();
    // Typing in the date field keeps Escape for the field.
    await user.keyboard('j');
    screen.getByLabelText('As of date').focus();
    await user.keyboard('{Escape}');
    expect(params(router).get('line')).toBe('d7e2abc9b87a');
  });

  it('clears with Escape a line the address names that this note or day does not show', async () => {
    const user = userEvent.setup();
    const router = renderApp(server(), `${HREF}&line=ffffffffffff`);
    await listbox();
    expect(screen.getByText(/is not in this note/)).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(params(router).get('line')).toBeNull();
    // Line 9 starts on 2026-11-20, so on 2026-11-15 it is not shown.
    await act(async () => {
      await router.navigate(`${HREF}&line=7eb7bae91f7a&as_of=2026-11-15`);
    });
    expect(await screen.findByText(/is not in this note on 2026-11-15/)).toBeInTheDocument();
    (await listbox()).focus();
    await user.keyboard('{Escape}');
    expect(params(router).get('line')).toBeNull();
  });

  it('opens the lineage as a modal drawer below 1100px, and gives the focus back', async () => {
    setViewportWidth(900);
    const user = userEvent.setup();
    const router = renderApp(server(), `${HREF}&line=d7e2abc9b87a`);
    const list = await listbox();
    // No side column; the selected line's lineage opens on Enter, a click, or the button.
    expect(screen.queryByRole('complementary', { name: 'Why this line' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Why this line' })).toBeInTheDocument();
    list.focus();
    await user.keyboard('j');
    expect(params(router).get('line')).toBe('7eb7bae91f7a');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.keyboard('{Enter}');
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    expect(drawer).toHaveAttribute('aria-modal', 'true');
    expect(drawer).toHaveFocus();
    expect(within(drawer).getByRole('heading', { name: AI_HEADLINE })).toBeInTheDocument();
    // The inspector's keys are off while it is open; Tab stays inside.
    await user.keyboard('j');
    expect(params(router).get('line')).toBe('7eb7bae91f7a');
    for (let i = 0; i < 12; i += 1) {
      await user.tab();
      expect(drawer.contains(document.activeElement)).toBe(true);
    }
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(list).toHaveFocus();
    // The selection stays; a click on a line opens it too.
    expect(params(router).get('line')).toBe('7eb7bae91f7a');
    await user.click(within(list).getAllByRole('option')[0] as HTMLElement);
    expect(await screen.findByRole('dialog', { name: 'Why this line' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    // From the button: the page behind is inert, and the focus goes back to the button.
    const opener = screen.getByRole('button', { name: 'Why this line' });
    const heading = screen.getByRole('heading', { name: 'Inspector', level: 1 });
    const frame = screen.getByRole('button', { name: 'Keyboard map' });
    await user.click(opener);
    expect(await screen.findByRole('dialog', { name: 'Why this line' })).toHaveFocus();
    // The whole app behind it: the view, its heading, and the frame.
    for (const behind of [list, opener, heading, frame]) {
      expect(behind.closest('[inert]')).not.toBeNull();
    }
    expect(screen.getByRole('dialog', { name: 'Why this line' }).closest('[inert]')).toBeNull();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
    for (const behind of [list, opener, heading, frame]) {
      expect(behind.closest('[inert]')).toBeNull();
    }
  });

  it('says the same of a coming replacement in the list and in the panel', async () => {
    const year = new Date().getFullYear() + 1;
    const lines = NOTE_READ.lines?.map((l) =>
      l.loc.line_id === 'd7e2abc9b87a' && l.valid
        ? { ...l, valid: { ...l.valid, to: `${String(year)}-06-01` } }
        : l.loc.line_id === 'a1b2c3d4e5f6'
          ? { ...l, valid: { from: `${String(year)}-06-01` } }
          : l,
    );
    renderApp(server({ read: () => ({ ...NOTE_READ, lines }) }), `${HREF}&line=d7e2abc9b87a`);
    const option = (await listbox()).querySelector('[data-line-id="d7e2abc9b87a"]');
    expect(option).not.toHaveTextContent('superseded');
    expect(
      screen.getByText(new RegExp(`A newer line replaces it from ${String(year)}-06-01\\.$`)),
    ).toBeInTheDocument();
  });

  it('keeps the focus in the panel when the link to the replacement is followed', async () => {
    const user = userEvent.setup();
    const router = renderApp(server(), `${HREF}&line=d7e2abc9b87a`);
    await listbox();
    await user.click(screen.getByRole('link', { name: 'Open the line that replaced it' }));
    expect(params(router).get('line')).toBe('a1b2c3d4e5f6');
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    // Until the panel shows that line the link keeps the focus, then its heading has it.
    expect(panel).toContainElement(document.activeElement as HTMLElement);
    await waitFor(() => {
      expect(within(panel).getByRole('heading', { level: 2 })).toHaveFocus();
    });
  });

  it('opens the drawer on the first line clicked, with none selected before', async () => {
    setViewportWidth(900);
    const user = userEvent.setup();
    renderApp(server(), HREF);
    const list = await listbox();
    await user.click(within(list).getAllByRole('option')[1] as HTMLElement);
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    expect(within(drawer).getByRole('heading', { name: AI_HEADLINE })).toBeInTheDocument();
    // Closed with its selection cleared, it stays closed when a key selects a line again.
    await user.keyboard('{Escape}');
    await user.keyboard('{Escape}');
    await user.keyboard('j');
    expect(within(list).getAllByRole('option')[0]).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('puts the vault and path into the address once the note is found by its title', async () => {
    const client = server();
    const router = renderApp(client, '/inspect?note=Refund%20window&line=d7e2abc9b87a');
    await listbox();
    await waitFor(() => {
      expect(params(router).get('vault')).toBe(VAULT);
    });
    expect(params(router).get('note')).toBe(NOTE);
    expect(params(router).get('line')).toBe('d7e2abc9b87a');
    expect(client.calls[0]?.args).toEqual({ note: 'Refund window', verbosity: 'detailed' });
    // The same note, named by its path: not a new view, and not read again.
    const list = await listbox();
    expect(screen.queryByText('Loading the note')).not.toBeInTheDocument();
    expect(within(list).getAllByRole('option')[0]).toHaveAttribute('aria-selected', 'true');
    // One read of the note (the lineage reads its replacement chain on its own).
    expect(client.calls.filter((c) => c.tool === 'read' && !c.args['lines'])).toHaveLength(1);
  });

  it('labels the replacement Supersede on an inferred line and Correct otherwise', async () => {
    const user = userEvent.setup();
    renderApp(server(), `${HREF}&line=7eb7bae91f7a`);
    await listbox();
    expect(screen.getByRole('button', { name: /^Supersede/ })).toBeInTheDocument();
    await user.keyboard('k');
    expect(await screen.findByRole('button', { name: /^Correct/ })).toBeInTheDocument();
    // A line with no provenance tag is corrected, not superseded.
    await user.keyboard('{End}');
    expect(await screen.findByRole('button', { name: /^Correct/ })).toBeInTheDocument();
  });

  it('keeps the actions visible but disabled, with the reason, in a vault it cannot write', async () => {
    const user = userEvent.setup();
    const router = renderApp(
      server({ session: { ...ADA_SESSION, vaults: { read: [VAULT], write: ['person/ada'] } } }),
      `${HREF}&line=d7e2abc9b87a`,
    );
    await listbox();
    const correct = screen.getByRole('button', { name: /^Correct/ });
    expect(correct).toHaveAttribute('aria-disabled', 'true');
    expect(correct).toHaveAccessibleDescription(REASON_READ_ONLY);
    expect(screen.getByRole('button', { name: /^Endorse/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    expect(screen.getByRole('button', { name: /^New observation/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    await user.click(correct);
    await user.keyboard('c');
    expect(params(router).get('compose')).toBeNull();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('hides the composers from a caller that is not a single person', async () => {
    renderApp(
      server({
        session: {
          ...ADA_SESSION,
          mode: 'hosted',
          caller: {
            actor: 'agent:cursor-ada',
            chain: ['person:ada', 'agent:cursor-ada'],
            identity_trust: 'credential',
          },
        },
      }),
      `${HREF}&line=d7e2abc9b87a`,
    );
    await listbox();
    expect(screen.queryByRole('button', { name: /^Correct/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Endorse/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^New observation/ })).not.toBeInTheDocument();
  });

  it('shows at as_of only the lines valid on that date, says writes are off, and turns them back on at Now', async () => {
    const user = userEvent.setup();
    const client = server();
    const router = renderApp(client, `${HREF}&line=d7e2abc9b87a&as_of=2026-11-15`);
    const list = await listbox();
    // read takes no as_of for a note: the page reads it whole and shows the lines valid
    // on the date (valid time), with the relations, which are current.
    expect(client.calls[0]).toEqual({
      tool: 'read',
      args: { note: NOTE, vault: VAULT, verbosity: 'detailed' },
    });
    expect(client.calls.filter((c) => 'as_of' in c.args)).toEqual([]);
    expect(
      within(list)
        .getAllByRole('option')
        .map((o) => o.id),
    ).toEqual(['inspector-line-8', 'inspector-line-11', 'inspector-line-14']);
    // Line 8 held on that day; it was replaced only on 2026-11-28.
    const eight = within(list).getAllByRole('option')[0];
    if (!eight) throw new Error('no line 8');
    expect(within(eight).queryByText('superseded')).not.toBeInTheDocument();
    expect(
      screen.getByText(
        (_, el) =>
          el?.getAttribute('role') === 'status' &&
          el.textContent ===
            'Viewing lines valid on 2026-11-15. Edges are current. Writes are off.Return to Now',
      ),
    ).toBeInTheDocument();
    const correct = screen.getByRole('button', { name: /^Correct/ });
    expect(correct).toHaveAttribute('aria-disabled', 'true');
    expect(correct).toHaveAccessibleDescription(REASON_AS_OF);
    const slider = screen.getByRole('slider', { name: 'View the brain as of' });
    expect(slider).toHaveAttribute('aria-valuetext', '2026-11-15');
    await user.click(screen.getByRole('button', { name: 'Return to Now' }));
    expect(params(router).get('as_of')).toBeNull();
    expect(await screen.findByRole('button', { name: /^Correct/ })).not.toHaveAttribute(
      'aria-disabled',
    );
    expect(screen.getByRole('slider', { name: 'View the brain as of' })).toHaveAttribute(
      'aria-valuetext',
      'Now',
    );
  });

  it('refuses an as_of that is not a date, and keeps showing Now', async () => {
    const user = userEvent.setup();
    const router = renderApp(server(), `${HREF}&as_of=main`);
    const list = await listbox();
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('as_of: “main” is not a date.');
    expect(alert).toHaveTextContent('invalid_argument');
    // Every line, as at Now, and no banner of a past day.
    expect(within(list).getAllByRole('option')).toHaveLength(5);
    expect(screen.queryByText(/Viewing lines valid on/)).not.toBeInTheDocument();
    await user.click(within(alert).getByRole('button', { name: 'Return to Now' }));
    expect(params(router).get('as_of')).toBeNull();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps the last good date when as_of turns invalid', async () => {
    const router = renderApp(server(), `${HREF}&as_of=2026-11-15`);
    const list = await listbox();
    await act(async () => {
      await router.navigate(`${HREF}&as_of=2026-02-30`);
    });
    expect(screen.getByRole('alert')).toHaveTextContent('“2026-02-30” is not a date');
    expect(within(list).getAllByRole('option')).toHaveLength(3);
    expect(screen.getByText(/Viewing lines valid on/)).toHaveTextContent('2026-11-15');
  });

  it('takes an RFC 3339 time for as_of', async () => {
    renderApp(server(), `${HREF}&as_of=2026-11-15T09:30:00Z`);
    const list = await listbox();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(within(list).getAllByRole('option')).toHaveLength(3);
  });

  it('steps the time-travel slider through the note’s dates', async () => {
    const router = renderApp(server(), HREF);
    await listbox();
    const slider = screen.getByRole('slider', { name: 'View the brain as of' });
    // Ticks: the dates lines start or stop holding, oldest first; the last step is Now.
    expect(slider).toHaveAttribute('max', '3');
    expect(slider).toHaveValue('3');
    // The browser's own Left, Right, Home and End move the native slider, and each step
    // arrives as a change event; jsdom has no slider keys, so the change is sent here.
    fireEvent.change(slider, { target: { value: '2' } });
    expect(params(router).get('as_of')).toBe('2026-11-28');
    fireEvent.change(await screen.findByRole('slider', { name: 'View the brain as of' }), {
      target: { value: '0' },
    });
    expect(params(router).get('as_of')).toBe('2026-11-01');
  });

  it('says a note it cannot find is not in a readable vault', async () => {
    renderApp(server({ read: () => new ApiError(404, 'not_found', 'no such note') }), HREF);
    expect(
      await screen.findByRole('heading', { name: 'That note is not in a vault you can read.' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('slider', { name: 'View the brain as of' })).toBeInTheDocument();
  });

  it('lets the person pick among the candidates of an ambiguous name', async () => {
    const body = {
      error: {
        code: 'ambiguous' as const,
        message: 'Two notes are titled Pricing.',
        candidates: [
          { vault: 'org', note: 'pricing.md', checksum: CHECKSUM },
          { vault: VAULT, note: 'projects/pricing.md', checksum: CHECKSUM },
        ],
      },
    };
    renderApp(
      server({ read: () => new ApiError(409, 'ambiguous', body.error.message, body) }),
      '/inspect?note=Pricing',
    );
    expect(
      await screen.findByRole('heading', { name: 'More than one note has this name' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'org pricing.md' })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=pricing.md',
    );
    expect(screen.getByRole('link', { name: `${VAULT} projects/pricing.md` })).toBeInTheDocument();
  });

  it('shows a server error with its code, and tries again', async () => {
    const user = userEvent.setup();
    let fail = true;
    renderApp(
      server({
        read: () => {
          if (!fail) return NOTE_READ;
          fail = false;
          return new ApiError(409, 'not_indexed', 'The index is being built.');
        },
      }),
      HREF,
    );
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The index is being built.');
    expect(alert).toHaveTextContent('not_indexed');
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(await listbox()).toBeInTheDocument();
  });

  it('asks to wait calmly on a 429, and offers Try again once Retry-After has passed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      let reads = 0;
      renderApp(
        server({
          read: () => {
            reads += 1;
            if (reads > 1) return NOTE_READ;
            return new ApiError(
              429,
              'refused',
              'Too many requests from this token.',
              undefined,
              undefined,
              3,
            );
          },
        }),
        HREF,
      );
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent('The server asked to slow down');
      expect(alert).toHaveTextContent('Too many requests from this token.');
      expect(alert).toHaveTextContent('refused');
      // Calm: the neutral surface, not the danger one.
      expect(alert.closest('.border-danger')).toBeNull();
      const retry = screen.getByRole('button', { name: 'Try again' });
      expect(retry).toHaveAttribute('aria-disabled', 'true');
      const why = 'The server asked to wait 3 seconds before trying again.';
      expect(retry).toHaveAccessibleDescription(why);
      expect(alert).toHaveTextContent('You can try again in 3 seconds.');
      expect(
        screen.getAllByRole('status').filter((r) => r.textContent === 'You can try again now.'),
      ).toHaveLength(0);
      // Pressed too soon, it keeps its focus and reads nothing.
      await user.click(retry);
      expect(retry).toHaveFocus();
      expect(reads).toBe(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000);
      });
      // The count moves on screen; the description does not, so it is not read each second.
      expect(alert).toHaveTextContent('You can try again in 2 seconds.');
      expect(retry).toHaveAccessibleDescription(why);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000);
      });
      expect(retry).not.toHaveAttribute('aria-disabled');
      // Said once in a status region when the wait is over, and shown beside the button.
      expect(
        screen.getAllByRole('status').filter((r) => r.textContent === 'You can try again now.'),
      ).toHaveLength(1);
      expect(retry).not.toHaveAttribute('aria-describedby');
      expect(alert).toHaveTextContent('You can try again now.');
      expect(reads).toBe(1);
      await user.click(retry);
      expect(await listbox()).toBeInTheDocument();
      expect(reads).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('says the server is busy on a 503, with Try again at once when it gave no wait', async () => {
    const user = userEvent.setup();
    let fail = true;
    renderApp(
      server({
        read: () => {
          if (!fail) return NOTE_READ;
          fail = false;
          return new ApiError(503, 'internal', 'Too many API sessions are open.');
        },
      }),
      HREF,
    );
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The server is busy');
    expect(alert).toHaveTextContent('Too many API sessions are open.');
    const retry = screen.getByRole('button', { name: 'Try again' });
    expect(retry).not.toHaveAttribute('aria-disabled');
    expect(retry).not.toHaveAttribute('aria-describedby');
    expect(alert).toHaveTextContent('Try again in a moment.');
    // No wait given, so no bar.
    expect(document.querySelector('[style*="width"]')).toBeNull();
    await user.click(retry);
    expect(await listbox()).toBeInTheDocument();
  });

  it('glides the wait bar only when motion is allowed', async () => {
    renderApp(
      server({
        read: () => new ApiError(429, 'refused', 'Slow down.', undefined, undefined, 30),
      }),
      HREF,
    );
    await screen.findByRole('alert');
    const fill = document.querySelector<HTMLElement>('[style*="width"]');
    expect(fill?.style.width).toBe('100%');
    const classes = fill?.className.split(' ') ?? [];
    expect(classes.filter((c) => c.includes('transition'))).toEqual([
      'motion-safe:transition-[width]',
    ]);
  });

  it('reads a truncated note span by span, from next', async () => {
    const lines = NOTE_TEXT.split('\n');
    const first: ReadResult = {
      loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM, lines: [1, 9] },
      text: `${lines.slice(0, 9).join('\n')}\n`,
      truncated: true,
      next: [10, 14],
      lines: LINES.slice(0, 2),
    };
    const second: ReadResult = {
      loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM, lines: [10, 14] },
      text: `${lines.slice(9, 14).join('\n')}\n`,
      truncated: false,
      lines: LINES.slice(2),
    };
    const client = server({ read: (args) => (args['lines'] ? second : first) });
    renderApp(client, HREF);
    await waitFor(async () => {
      expect(within(await listbox()).getAllByRole('option')).toHaveLength(5);
    });
    expect(client.calls.filter((c) => c.tool === 'read').map((c) => c.args['lines'])).toEqual([
      undefined,
      [10, 14],
    ]);
  });

  it('reads on to the end of a long note unless stopped', async () => {
    const span = (from: number): ReadResult => ({
      loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM, lines: [from, from] },
      text: from === 1 ? '# Refund window\n' : 'x\n',
      truncated: from < 12,
      ...(from < 12 ? { next: [from + 1, from + 1] as [number, number] } : {}),
      lines: [],
    });
    // Twelve spans, past any fixed count: all are read with no question asked.
    const all = server({ read: (args) => span((args['lines'] as number[] | undefined)?.[0] ?? 1) });
    renderApp(all, HREF);
    await waitFor(() => {
      expect(all.calls.filter((c) => c.tool === 'read')).toHaveLength(12);
    });
    expect(screen.queryByRole('button', { name: 'Load the rest' })).not.toBeInTheDocument();
  });

  it('stops reading a long note on Stop, and Load the rest reads on', async () => {
    const user = userEvent.setup();
    let release: () => void = () => undefined;
    let held = false;
    const client = server({
      read: (args) => {
        const from = (args['lines'] as number[] | undefined)?.[0] ?? 1;
        const answer: ReadResult = {
          loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM, lines: [from, from] },
          text: from === 1 ? '# Refund window\n' : 'x\n',
          truncated: from < 3,
          ...(from < 3 ? { next: [from + 1, from + 1] as [number, number] } : {}),
          lines: [],
        };
        // The second span, the first time it is asked for, waits until released.
        if (from !== 2 || held) return answer;
        held = true;
        return new Promise((resolve) => (release = () => resolve(answer)));
      },
    });
    renderApp(client, HREF);
    await user.click(await screen.findByRole('button', { name: 'Stop' }));
    act(() => {
      release();
    });
    expect(await screen.findByText('The note goes on from line 2.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Load the rest' }));
    await waitFor(() => {
      expect(client.calls.filter((c) => c.tool === 'read').map((c) => c.args['lines'])).toEqual([
        undefined,
        [2, 2],
        [2, 2],
        [3, 3],
      ]);
    });
    expect(screen.queryByRole('button', { name: 'Load the rest' })).not.toBeInTheDocument();
  });

  it('opens the composer for the selected line with c, and Escape gives focus back', async () => {
    const user = userEvent.setup();
    const transport = fakeTransport({ read: () => NOTE_READ });
    const router = renderApp(server(), `${HREF}&line=7eb7bae91f7a`, transport);
    const list = await listbox();
    list.focus();
    await user.keyboard('c');
    expect(params(router).get('compose')).toBe('replace');
    const dialog = await screen.findByRole('dialog', { name: 'Supersede line 7eb7bae91f7a' });
    expect(within(dialog).getByText('Writing as', { exact: false })).toHaveTextContent(
      'Writing as person:ada',
    );
    // The composer starts from the line's words and the pointer at it, in its own session.
    const text = within(dialog).getByRole('textbox', { name: /^Text/ });
    await waitFor(() => {
      expect(text).toHaveValue(
        `Refunds go through ${ANCHOR}, replacing [[Refund window#^7eb7bae91f7a]]`,
      );
    });
    expect(transport.calls[0]).toEqual({ op: 'open', session: 's1' });
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(params(router).get('compose')).toBeNull();
    expect(list).toHaveFocus();
    expect(transport.calls).toContainEqual({ op: 'close', session: 's1' });
  });

  it('opens Endorse with e and New observation with n, and quiets the frame keys', async () => {
    const user = userEvent.setup();
    renderApp(server(), `${HREF}&line=d7e2abc9b87a`, fakeTransport({ read: () => NOTE_READ }));
    await listbox();
    await user.keyboard('e');
    const endorse = await screen.findByRole('dialog', { name: 'Endorse line d7e2abc9b87a' });
    expect(
      within(endorse).getByRole('region', { name: 'The line you endorse' }),
    ).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await user.keyboard('n');
    const fresh = await screen.findByRole('dialog', { name: 'New observation' });
    // Off the text field, ? would open the keyboard map; behind a composer it does nothing.
    within(fresh).getByRole('button', { name: 'Cancel' }).focus();
    await user.keyboard('?');
    expect(screen.queryByRole('dialog', { name: 'Keyboard map' })).not.toBeInTheDocument();
    expect(screen.getByRole('dialog', { name: 'New observation' })).toBeInTheDocument();
  });

  it('refuses an as_of that is not a date with no note, and on the code reader', async () => {
    const user = userEvent.setup();
    const router = renderApp(server(), '/inspect?as_of=main');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('as_of: “main” is not a date.');
    expect(alert).toHaveTextContent('invalid_argument');
    expect(screen.getByLabelText('As of date')).toHaveValue('');
    await user.click(within(alert).getByRole('button', { name: 'Return to Now' }));
    expect(params(router).get('as_of')).toBeNull();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    const asked: Record<string, unknown>[] = [];
    const client = server({
      read: (args) => {
        asked.push(args);
        return {
          loc: {
            repo: 'example.test/acme/payments',
            path: 'src/refund.rs',
            commit: COMMIT,
            lines: [40, 42],
          },
          text: 'fn a() {}\n',
          truncated: false,
          cited_by: [],
        };
      },
    });
    renderApp(client, `/inspect?anchor=${encodeURIComponent(ANCHOR)}&as_of=yesterday`);
    expect(await screen.findAllByRole('heading', { name: 'src/refund.rs' })).not.toHaveLength(0);
    expect(
      screen.getAllByRole('alert').some((a) => a.textContent.includes('“yesterday” is not a date')),
    ).toBe(true);
    expect(asked.some((a) => 'as_of' in a)).toBe(false);
  });

  it('opens the code reader for an anchor', async () => {
    const client = server({
      read: () => ({
        loc: {
          repo: 'example.test/acme/payments',
          path: 'src/refund.rs',
          commit: COMMIT,
          lines: [40, 42],
        },
        text: 'fn a() {}\n',
        truncated: false,
        cited_by: [],
      }),
    });
    renderApp(client, `/inspect?anchor=${encodeURIComponent(ANCHOR)}`);
    expect(await screen.findByRole('heading', { name: 'src/refund.rs' })).toBeInTheDocument();
    expect(screen.getByText('This span has no citing notes.')).toBeInTheDocument();
    expect(screen.getByRole('slider', { name: 'View the brain as of' })).toBeInTheDocument();
  });

  it('lists its keys in the keyboard map', async () => {
    const user = userEvent.setup();
    renderApp(server(), HREF);
    await listbox();
    await user.keyboard('?');
    const map = await screen.findByRole('dialog', { name: 'Keyboard map' });
    expect(within(map).getByText('Inspector: next or previous line')).toBeInTheDocument();
    expect(
      within(map).getAllByText('Inspector: correct or supersede the selected line'),
    ).toHaveLength(2);
    expect(within(map).getByText('Inspector: endorse the selected line')).toBeInTheDocument();
    expect(within(map).getByText('Inspector: new observation on this note')).toBeInTheDocument();
  });
});
