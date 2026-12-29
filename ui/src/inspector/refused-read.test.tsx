// What a refused or cut answer takes off the screen, as a table (issue #970): the read
// it answers (a span of the open note, the whole open note, the links of a successor, the
// successor's record), the answer (403, 404, or an answer the server cut), and each place
// on the screen that showed what the answer was about (text, evidence, status, compose,
// Follow, Cited by). A row names every place that still shows it; none may.
//
// The clock is the real one: the readings of a changed memory are scheduled by it. No
// date here depends on the day the tests run.

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { Link, LinksResult, ObsLine, ReadResult, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { publishMemoryChange } from '../live/changes';
import { ADA, CHECKSUM, VAULT, noteLoc, obsLine, scriptedClient } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import '../test/views';
import { ThemeProvider } from '../theme/theme';
import { setViewportWidth } from './viewport';

const ADA_SESSION: Session = {
  ...SESSION,
  caller: { actor: 'person:ada', chain: ['person:ada'], identity_trust: 'local' },
  vaults: { read: [VAULT], write: [VAULT] },
};

const NOTE = 'decisions/retention.md';
const X_NOTE = 'decisions/snapshots-next.md';
const A_ID = '111111111111';
const B_ID = '222222222222';
const D_ID = '666666666666';
const X_ID = 'abababababab';
const LOC_A = noteLoc(8, A_ID, VAULT, NOTE);
const LOC_B = noteLoc(9, B_ID, VAULT, NOTE);
const LOC_D = noteLoc(10, D_ID, VAULT, NOTE);
const LOC_X = noteLoc(8, X_ID, VAULT, X_NOTE);

// Each place has words of its own, so a row can say which place still shows a line.
const A_TEXT = 'Keep audit logs for 30 days';
const B_TEXT = 'Keep audit logs for 90 days';
const D_TEXT = 'Export weekly snapshots to bucket alpha';
const X_TEXT = 'Export daily snapshots to bucket omega';
const A_SOURCE = 'Compliance review';
const B_SOURCE = 'Security review';
const B_CITES_A = 'Ninety days, as Cited by has it';
const X_MENTIONS_D = 'Omega mention, as Cited by has it';
const X_REPLACES_D = 'Omega replacement, as Cited by has it';

const NOTE_TEXT = [
  '---',
  'title: Retention policy',
  'type: decision',
  '---',
  '# Retention policy',
  '',
  '## Observations',
  `- [decision] ${A_TEXT} #stated (by:ada@1a2b3c4d 2026-11-01) src:[[${A_SOURCE}]] (2026-11-01)`,
  `- [supersedes] ${B_TEXT}, replacing [[Retention policy#^${A_ID}]] #stated (by:ada@1a2b3c4d 2026-11-15) src:[[${B_SOURCE}]] (2026-11-15)`,
  `- [decision] ${D_TEXT} #stated (by:ada@1a2b3c4d 2026-11-01) src:[[${A_SOURCE}]] (2026-11-01)`,
  '',
].join('\n');

const LINE_A = obsLine({
  loc: LOC_A,
  category: 'decision',
  written: '2026-11-01',
  date: '2026-11-01',
  valid: { from: '2026-11-01', to: '2026-11-15' },
  sources: [{ target: A_SOURCE, resolved: true }],
  superseded_by: [LOC_B],
});
const LINE_B = obsLine({
  loc: LOC_B,
  category: 'supersedes',
  written: '2026-11-15',
  date: '2026-11-15',
  valid: { from: '2026-11-15' },
  sources: [{ target: B_SOURCE, resolved: true }],
  pointers: [{ type: 'supersedes', target: 'Retention policy', line_id: A_ID, resolved: true }],
});
const LINE_D = obsLine({
  loc: LOC_D,
  category: 'decision',
  written: '2026-11-01',
  date: '2026-11-01',
  valid: { from: '2026-11-01' },
  sources: [{ target: A_SOURCE, resolved: true }],
});
// A replacement of D that starts far in the future, in a note of its own.
const LINE_X = obsLine({
  loc: LOC_X,
  category: 'supersedes',
  author: ADA,
  written: '2026-11-20',
  date: '2026-11-20',
  valid: { from: '2999-01-01' },
  sources: [{ target: 'Omega review', resolved: true }],
  pointers: [{ type: 'supersedes', target: 'Retention policy', line_id: D_ID, resolved: true }],
});

function noteRead(lines: ObsLine[] = [LINE_A, LINE_B, LINE_D]): ReadResult {
  return {
    loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM },
    text: NOTE_TEXT,
    truncated: false,
    lines,
  };
}
function xRead(line: ObsLine = LINE_X): ReadResult {
  return {
    loc: { vault: VAULT, note: X_NOTE, checksum: CHECKSUM },
    text: `${'\n'.repeat(7)}- [supersedes] @effective[2999-01-01,) ${X_TEXT}, replacing [[Retention policy#^${D_ID}]] #stated (by:ada@1a2b3c4d 2026-11-20) src:[[Omega review]] (2026-11-20)\n`,
    truncated: false,
    lines: [line],
  };
}
function edge(name: string, from: typeof LOC_A, to: typeof LOC_A, text: string): Link {
  return {
    kind: 'relation',
    name,
    from,
    to,
    depth: 1,
    text: `- [${name}] ${text} #stated (2026-11-20)`,
  };
}

const NONE: LinksResult = { more: false, edges: [] };

/** The links every row starts from: B replaces A; X mentions D, and on page two replaces it. */
function links(args: Record<string, unknown>): LinksResult {
  if (args['direction'] !== 'in') return NONE;
  if (args['line_id'] === A_ID) {
    return { more: false, edges: [edge('supersedes', LOC_B, LOC_A, B_CITES_A)] };
  }
  if (args['line_id'] === D_ID) {
    return args['cursor'] === 'p2'
      ? { more: false, edges: [edge('supersedes', LOC_X, LOC_D, X_REPLACES_D)] }
      : { more: true, cursor: 'p2', edges: [edge('mentions', LOC_X, LOC_D, X_MENTIONS_D)] };
  }
  return NONE;
}

function renderApp(
  answers: {
    read?: (args: Record<string, unknown>) => unknown;
    links?: (args: Record<string, unknown>) => unknown;
  },
  path: string,
) {
  const client = scriptedClient((tool, args) => {
    if (tool === 'read') {
      const own = answers.read?.(args);
      if (own !== undefined) return own;
      return args['note'] === X_NOTE ? xRead() : noteRead();
    }
    if (tool === 'links') return answers.links?.(args) ?? links(args);
    throw new Error(`unexpected ${tool}`);
  });
  client.session = () => Promise.resolve(ADA_SESSION);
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

function href(lineId: string, compose?: string) {
  const params = new URLSearchParams({ vault: VAULT, note: NOTE, line: lineId });
  if (compose) params.set('compose', compose);
  return `/inspect?${params.toString()}`;
}

const REFUSALS = {
  403: () => new ApiError(403, 'refused', 'Forbidden'),
  404: () => new ApiError(404, 'not_found', 'Not found'),
} as const;

type Place = 'text' | 'evidence' | 'status' | 'compose' | 'Follow' | 'Cited by';

/** Which of `checks` are true: the places that still show what they must not. */
function shown(checks: Partial<Record<Place, boolean>>): Place[] {
  return (Object.keys(checks) as Place[]).filter((place) => checks[place]);
}
function html() {
  return document.body.innerHTML;
}
function has(...words: string[]) {
  return words.some((word) => html().includes(word));
}
function linkTo(lineId: string) {
  return Array.from(document.querySelectorAll('a')).some((a) =>
    (a.getAttribute('href') ?? '').includes(lineId),
  );
}
function follow() {
  return screen.queryByRole('link', { name: 'Follow applicable successor' }) !== null;
}
/** The state the banner gives the line, when it gives one. */
function badge() {
  return document.querySelector('[data-status-badge]')?.getAttribute('data-status-badge');
}
function composer() {
  return screen.queryByRole('dialog', { name: /^(?!Why this line)/ }) !== null;
}
async function settle(ms = 50) {
  await act(async () => {
    await new Promise((r) => window.setTimeout(r, ms));
  });
}

beforeEach(() => {
  setViewportWidth(1280);
});

describe('a refused read of a span of the open note', () => {
  // A is replaced by B, a line of the same note. The drawer of A reads B again, by its
  // span, and that read is refused: B is withdrawn, wherever it was shown.
  it.each([403, 404] as const)(
    'span, %i: takes the successor in that span off every place',
    async (status) => {
      setViewportWidth(390);
      const user = userEvent.setup();
      let refused = 0;
      const router = renderApp(
        {
          read: (args) => {
            if (JSON.stringify(args['lines']) !== '[9,9]') return undefined;
            refused += 1;
            return REFUSALS[status]();
          },
        },
        href(A_ID),
      );

      const banner = await screen.findByRole('region', { name: 'Decision status' });
      await waitFor(() => {
        expect(banner).toHaveAttribute('data-current-state', 'replaced');
      });
      // Before the refusal, the page shows B as what replaced A.
      expect(follow()).toBe(true);
      expect(has(B_TEXT)).toBe(true);

      await user.click(screen.getByRole('button', { name: 'Why this line' }));
      await screen.findByRole('dialog', { name: 'Why this line' });
      await waitFor(() => {
        expect(refused).toBeGreaterThan(0);
      });
      await settle();
      const inDrawer = shown({
        text: has(B_TEXT),
        'Cited by': has(B_CITES_A),
        Follow: follow() || linkTo(B_ID),
      });

      // Escape closes the drawer of A, which stays readable: only B is gone.
      await user.keyboard('{Escape}');
      await waitFor(() => {
        expect(screen.queryByRole('dialog')).toBeNull();
      });
      expect(has(A_TEXT)).toBe(true);
      const afterEscape = shown({ text: has(B_TEXT), Follow: follow() || linkTo(B_ID) });

      // The address of B itself, asking for a composer: no status, citation or composer.
      await act(async () => {
        await router.navigate(href(B_ID, 'replace'));
      });
      await waitFor(() => {
        expect(screen.getByRole('region', { name: 'Decision status' })).not.toHaveAttribute(
          'data-current-state',
          'loading',
        );
      });
      await settle();
      const atItsAddress = shown({
        text: has(B_TEXT),
        evidence: has(B_SOURCE, 'Historical citation'),
        status: badge() !== 'unverifiable',
        compose: composer() || new URLSearchParams(router.state.location.search).has('compose'),
        Follow: follow(),
      });

      expect({ inDrawer, afterEscape, atItsAddress }).toEqual({
        inDrawer: [],
        afterEscape: [],
        atItsAddress: [],
      });
      expect(screen.getByRole('region', { name: 'Decision status' })).toHaveTextContent(
        'Access to this decision is unavailable under your current permissions.',
      );
    },
  );

  it('control: a span that is read again without complaint leaves the successor where it was', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    let reread = 0;
    renderApp(
      {
        read: (args) => {
          if (JSON.stringify(args['lines']) === '[9,9]') reread += 1;
          return undefined;
        },
      },
      href(A_ID),
    );
    const banner = await screen.findByRole('region', { name: 'Decision status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    await user.click(screen.getByRole('button', { name: 'Why this line' }));
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    await waitFor(() => {
      expect(reread).toBeGreaterThan(0);
    });
    await within(drawer).findByText(B_CITES_A);
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });
    expect(has(B_TEXT)).toBe(true);
    expect(follow()).toBe(true);
  });
});

describe('a refused read of the whole open note', () => {
  // The note is open on A, all of it read. The memory changes, the note is read again in
  // the background, and that read is refused: nothing of the note stays, until a read
  // of it succeeds. Beside the note from 1100px; below, in the drawer and behind it.
  it.each([
    [403, 1280],
    [404, 1280],
    [403, 390],
    [404, 390],
  ] as const)(
    'whole note, %i, at %ipx: takes the note off every place until it is read again',
    async (status, width) => {
      setViewportWidth(width);
      const narrow = width < 1100;
      const user = userEvent.setup();
      let refuse = false;
      let refused = 0;
      const router = renderApp(
        {
          read: (args) => {
            if (!refuse || args['note'] !== NOTE) return undefined;
            refused += 1;
            return REFUSALS[status]();
          },
        },
        href(A_ID),
      );

      const banner = await screen.findByRole('region', { name: 'Decision status' });
      await waitFor(() => {
        expect(banner).toHaveAttribute('data-current-state', 'replaced');
      });
      if (narrow) await user.click(screen.getByRole('button', { name: 'Why this line' }));
      const panel = narrow
        ? await screen.findByRole('dialog', { name: 'Why this line' })
        : screen.getByRole('complementary', { name: 'Why this line' });
      await within(panel).findByText(B_CITES_A);
      // Every place shows the note before the refusal.
      expect(
        shown({
          text: has(A_TEXT) && has(B_TEXT) && has(D_TEXT),
          evidence: has(A_SOURCE) && has('Historical citation'),
          status: badge() === 'replaced',
          Follow: follow() && linkTo(B_ID),
          'Cited by': has(B_CITES_A),
        }),
      ).toEqual(['text', 'evidence', 'status', 'Follow', 'Cited by']);

      refuse = true;
      publishMemoryChange('look');
      await waitFor(
        () => {
          expect(refused).toBeGreaterThan(0);
        },
        { timeout: 4000 },
      );
      await settle();
      const afterRefusal = shown({
        text: has(A_TEXT, B_TEXT, D_TEXT, 'Retention policy'),
        evidence: has(A_SOURCE, B_SOURCE, 'Historical citation'),
        status: badge() !== 'unverifiable',
        // A is the line the address names, and the frame's links carry the address on.
        Follow: follow() || linkTo(B_ID) || linkTo(D_ID),
        'Cited by': has(B_CITES_A),
      });
      // The drawer stays, with nothing of the line in it, and Escape shows nothing behind it.
      let afterEscape: Place[] = [];
      if (narrow) {
        expect(panel).toBeInTheDocument();
        expect(panel).toHaveTextContent('the details of this line are withheld');
        await user.keyboard('{Escape}');
        await waitFor(() => {
          expect(screen.queryByRole('dialog')).toBeNull();
        });
        afterEscape = shown({
          text: has(A_TEXT, B_TEXT, D_TEXT, 'Retention policy'),
          evidence: has(A_SOURCE, B_SOURCE, 'Historical citation'),
          status: badge() !== 'unverifiable',
          Follow: follow() || linkTo(B_ID) || linkTo(D_ID),
        });
      }

      // No composer: by key, for the line or for the note, or by address.
      await user.keyboard('c');
      await user.keyboard('e');
      await user.keyboard('n');
      const byKey = composer();
      await act(async () => {
        await router.navigate(href(A_ID, 'replace'));
      });
      await settle();
      const byAddress =
        composer() || new URLSearchParams(router.state.location.search).has('compose');
      const compose = shown({ compose: byKey || byAddress, text: has(A_TEXT, B_TEXT, D_TEXT) });

      expect({ afterRefusal, afterEscape, compose }).toEqual({
        afterRefusal: [],
        afterEscape: [],
        compose: [],
      });
      expect(screen.getByRole('region', { name: 'Decision status' })).toHaveTextContent(
        'Access to this decision is unavailable under your current permissions.',
      );
      expect(html()).toContain('Your current access does not include this note.');

      // A read that succeeds brings the note back.
      refuse = false;
      publishMemoryChange('look');
      await waitFor(
        () => {
          expect(has(A_TEXT)).toBe(true);
        },
        { timeout: 4000 },
      );
      await waitFor(() => {
        expect(badge()).toBe('replaced');
      });
      expect(follow()).toBe(true);
      expect(has(B_TEXT)).toBe(true);
    },
    20_000,
  );

  it('control: a refresh that only fails (503) keeps the note as it was last read', async () => {
    let fail = false;
    let failed = 0;
    renderApp(
      {
        read: (args) => {
          if (!fail || args['note'] !== NOTE) return undefined;
          failed += 1;
          return new ApiError(503, 'internal', 'Unavailable');
        },
      },
      href(A_ID),
    );
    const banner = await screen.findByRole('region', { name: 'Decision status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    fail = true;
    publishMemoryChange('look');
    await waitFor(
      () => {
        expect(failed).toBeGreaterThan(0);
      },
      { timeout: 4000 },
    );
    await settle();
    expect(has(A_TEXT) && has(B_TEXT) && has(D_TEXT)).toBe(true);
    expect(badge()).toBe('replaced');
    expect(follow()).toBe(true);
  }, 20_000);
});

describe('a refusal that answers a request made before the note was read again', () => {
  // The panel's request for D is still unanswered when the memory changes and the note is
  // read again, without complaint. The refusal that then answers the old request is of the
  // note as it was before: what the new reading shows stays.
  it('control: withdraws nothing of the note as it is read now', async () => {
    let refuse: ((error: ApiError) => void) | undefined;
    let wholeReads = 0;
    renderApp(
      {
        read: (args) => {
          if (args['note'] === NOTE && args['lines'] === undefined) wholeReads += 1;
          return undefined;
        },
        links: (args) =>
          args['line_id'] === D_ID && args['direction'] === 'out' && !refuse
            ? new Promise((_resolve, reject) => {
                refuse = reject;
              })
            : undefined,
      },
      href(D_ID),
    );
    const banner = await screen.findByRole('region', { name: 'Decision status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'current');
    });
    await waitFor(() => {
      expect(refuse).toBeTypeOf('function');
    });
    const before = wholeReads;
    publishMemoryChange('look');
    await waitFor(
      () => {
        expect(wholeReads).toBeGreaterThan(before);
      },
      { timeout: 4000 },
    );
    await settle();

    act(() => {
      refuse?.(REFUSALS[403]());
    });
    await settle();
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Decision status' })).toHaveAttribute(
        'data-current-state',
        'current',
      );
    });
    expect(has(D_TEXT) && has(A_TEXT) && has(B_TEXT)).toBe(true);
    expect(html()).not.toContain('Access to this decision is unavailable');
  }, 20_000);
});

describe('a successor only partly known, mentioned on one page of links and named a replacement on the next', () => {
  // D is current. X, in another note, mentions D on the first page of D's incoming links
  // and replaces it, from a day far ahead, on the second. The panel shows one page of
  // Cited by; the check reads both.
  const CUT = {
    links: {
      links: (args: Record<string, unknown>) =>
        args['direction'] === 'in' && args['line_id'] === X_ID
          ? { more: false, cut: true, edges: [] }
          : undefined,
    },
    successor: {
      read: (args: Record<string, unknown>) =>
        args['note'] === X_NOTE ? xRead({ ...LINE_X, cut: true }) : undefined,
    },
  } as const;

  it.each(['links', 'successor'] as const)(
    '%s, cut: keeps the successor out of every place',
    async (read) => {
      const user = userEvent.setup();
      renderApp(CUT[read], href(D_ID));

      const banner = await screen.findByRole('region', { name: 'Decision status' });
      await waitFor(() => {
        expect(banner).not.toHaveAttribute('data-current-state', 'loading');
      });
      const panel = screen.getByRole('complementary', { name: 'Why this line' });
      const citedBy = within(panel).getByRole('region', { name: 'Cited by' });
      await waitFor(() => {
        expect(citedBy).not.toHaveAttribute('aria-busy', 'true');
      });
      await settle();
      const onPageOne = shown({
        text: has(X_TEXT),
        status: badge() === 'current',
        Follow: follow() || linkTo(X_ID),
        'Cited by': has(X_MENTIONS_D, X_REPLACES_D) || has(X_NOTE),
      });

      // With the second page shown too, it is the same.
      const more = within(citedBy).queryByRole('button', { name: /more/i });
      if (more) await user.click(more);
      await settle();
      const onBothPages = shown({
        Follow: linkTo(X_ID),
        'Cited by': has(X_MENTIONS_D, X_REPLACES_D) || has(X_NOTE),
      });

      expect({ onPageOne, onBothPages }).toEqual({ onPageOne: [], onBothPages: [] });
      expect(has(D_TEXT)).toBe(true);
    },
  );

  it('control: a successor read whole, with whole links, is shown in Cited by on both pages', async () => {
    const user = userEvent.setup();
    renderApp({}, href(D_ID));
    const banner = await screen.findByRole('region', { name: 'Decision status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'current');
    });
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    const citedBy = within(panel).getByRole('region', { name: 'Cited by' });
    await within(citedBy).findByText(X_MENTIONS_D);
    expect(linkTo(X_ID)).toBe(true);
    await user.click(within(citedBy).getByRole('button', { name: /more/i }));
    await within(citedBy).findByText(X_REPLACES_D);
  });
});
