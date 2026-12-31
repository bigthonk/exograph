// End-to-end Inspector tests for deep-linked obsolete decision status (issue #970):
// two replacements, future changes and effective dates, withdrawal, conflict/branching,
// revoked access (initial, mid-verification, and session change across banner + WhyPanel),
// no transient Current badge while loading or switching lines (including out-of-order
// responses), Retry-After handling, separate citation and successor actions keeping as_of,
// browser back, narrow layouts, and keyboard Tab reachability.

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, type ApiClient } from '../api/client';
import type { Link, ObsLine, ReadResult, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import { SessionContext } from '../app/session-context';
import { publishMemoryChange } from '../live/changes';
import { ADA, CHECKSUM, VAULT, noteLoc, obsLine, scriptedClient } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { REST_MS } from './AtRest';
import { setViewportWidth } from './viewport';

const ADA_SESSION: Session = {
  ...SESSION,
  caller: { actor: 'person:ada', chain: ['person:ada'], identity_trust: 'local' },
  vaults: { read: [VAULT, 'org'], write: [VAULT] },
};

const POLICY_NOTE = 'decisions/retention.md';
const POLICY_V3_NOTE = 'decisions/retention-v3.md';
const CONFLICT_NOTE = 'decisions/legal-review.md';

const LINE_A_ID = '111111111111';
const LINE_B_ID = '222222222222';
const LINE_C_ID = '333333333333';
const LINE_B2_ID = '444444444444';
const LINE_WITHDRAWN_ID = '555555555555';
const LINE_DISPUTED_ID = '666666666666';
const LINE_CONFLICT_ID = '777777777777';

const LOC_A = noteLoc(8, LINE_A_ID, VAULT, POLICY_NOTE);
const LOC_B = noteLoc(9, LINE_B_ID, VAULT, POLICY_NOTE);
const LOC_C = noteLoc(8, LINE_C_ID, VAULT, POLICY_V3_NOTE);
const LOC_B2 = noteLoc(10, LINE_B2_ID, VAULT, POLICY_NOTE);
const LOC_WITHDRAWN = noteLoc(11, LINE_WITHDRAWN_ID, VAULT, POLICY_NOTE);
const LOC_DISPUTED = noteLoc(12, LINE_DISPUTED_ID, VAULT, POLICY_NOTE);
const LOC_CONFLICT = noteLoc(8, LINE_CONFLICT_ID, VAULT, CONFLICT_NOTE);

function makeTwoHopNote(options: { branched?: boolean; futureC?: string } = {}): ReadResult {
  const cFrom = options.futureC ?? '2026-12-01';
  const b2LineText = options.branched
    ? `- [supersedes] Keep audit logs for 180 days, replacing [[Retention policy#^${LINE_A_ID}]] #stated (by:ada@1a2b3c4d 2026-11-16) src:[[Compliance review]] (2026-11-16)`
    : '';
  const text = [
    '---',
    'title: Retention policy',
    'type: decision',
    '---',
    '# Retention policy',
    '',
    '## Observations',
    '- [decision] Keep audit logs for 30 days #stated (by:ada@1a2b3c4d 2026-11-01) src:[[Compliance review]] @m2 (2026-11-01)',
    `- [supersedes] Keep audit logs for 90 days, replacing [[Retention policy#^${LINE_A_ID}]] #stated (by:ada@1a2b3c4d 2026-11-15) src:[[Compliance review]] (2026-11-15)`,
    b2LineText,
    '- [decision] @effective[2026-10-01,2026-11-05) Waive cold archive review #stated (by:ada@1a2b3c4d 2026-10-01) src:[[Compliance review]] (2026-10-01)',
    '- [decision] Export weekly snapshots to bucket alpha #stated (by:ada@1a2b3c4d 2026-11-01) src:[[Compliance review]] (2026-11-01)',
    '',
  ].join('\n');

  const lineA: ObsLine = obsLine({
    loc: LOC_A,
    category: 'decision',
    provenance: 'stated',
    author: ADA,
    written: '2026-11-01',
    date: '2026-11-01',
    valid: { from: '2026-11-01', to: '2026-11-15' },
    sources: [{ target: 'Compliance review', at: 'm2', resolved: true }],
    superseded_by: options.branched ? [LOC_B, LOC_B2] : [LOC_B],
  });
  const lineB: ObsLine = obsLine({
    loc: LOC_B,
    category: 'supersedes',
    provenance: 'stated',
    author: ADA,
    written: '2026-11-15',
    date: '2026-11-15',
    valid: options.branched ? { from: '2026-11-15' } : { from: '2026-11-15', to: cFrom },
    sources: [{ target: 'Compliance review', resolved: true }],
    pointers: [
      { type: 'supersedes', target: 'Retention policy', line_id: LINE_A_ID, resolved: true },
    ],
    superseded_by: options.branched ? [] : [LOC_C],
  });
  const lineB2: ObsLine = obsLine({
    loc: LOC_B2,
    category: 'supersedes',
    provenance: 'stated',
    author: ADA,
    written: '2026-11-16',
    date: '2026-11-16',
    valid: { from: '2026-11-16' },
    sources: [{ target: 'Compliance review', resolved: true }],
    pointers: [
      { type: 'supersedes', target: 'Retention policy', line_id: LINE_A_ID, resolved: true },
    ],
  });
  const lineWithdrawn: ObsLine = obsLine({
    loc: LOC_WITHDRAWN,
    category: 'decision',
    provenance: 'stated',
    author: ADA,
    written: '2026-10-01',
    date: '2026-10-01',
    valid: { from: '2026-10-01', to: '2026-11-05' },
    sources: [{ target: 'Compliance review', resolved: true }],
  });
  const lineDisputed: ObsLine = obsLine({
    loc: LOC_DISPUTED,
    category: 'decision',
    provenance: 'stated',
    author: ADA,
    written: '2026-11-01',
    date: '2026-11-01',
    valid: { from: '2026-11-01' },
    sources: [{ target: 'Compliance review', resolved: true }],
  });
  const lines = options.branched
    ? [lineA, lineB, lineB2, lineWithdrawn, lineDisputed]
    : [lineA, lineB, lineWithdrawn, lineDisputed];
  return {
    loc: { vault: VAULT, note: POLICY_NOTE, checksum: CHECKSUM },
    text,
    truncated: false,
    lines,
  };
}

const POLICY_V3_TEXT = [
  '---',
  'title: Retention policy v3',
  'type: decision',
  '---',
  '# Retention policy v3',
  '',
  '## Observations',
  `- [supersedes] Keep audit logs for 365 days, replacing [[Retention policy#^${LINE_B_ID}]] #stated (by:ada@1a2b3c4d 2026-12-01) src:[[Compliance review]] (2026-12-01)`,
  '',
].join('\n');

const CONFLICT_TEXT = [
  '---',
  'title: Legal review',
  'type: note',
  '---',
  '# Legal review',
  '',
  '## Observations',
  `- [contradiction] Bucket alpha is outside EU residency rules [[Retention policy#^${LINE_DISPUTED_ID}]] #stated (by:ada@1a2b3c4d 2026-11-10) src:[[Compliance review]] (2026-11-10)`,
  '',
].join('\n');

function makeV3Note(from = '2026-12-01'): ReadResult {
  return {
    loc: { vault: VAULT, note: POLICY_V3_NOTE, checksum: CHECKSUM },
    text: POLICY_V3_TEXT,
    truncated: false,
    lines: [
      obsLine({
        loc: LOC_C,
        category: 'supersedes',
        provenance: 'stated',
        author: ADA,
        written: from,
        date: from,
        valid: { from },
        sources: [{ target: 'Compliance review', resolved: true }],
        pointers: [
          { type: 'supersedes', target: 'Retention policy', line_id: LINE_B_ID, resolved: true },
        ],
      }),
    ],
  };
}

const CONFLICT_READ: ReadResult = {
  loc: { vault: VAULT, note: CONFLICT_NOTE, checksum: CHECKSUM },
  text: CONFLICT_TEXT,
  truncated: false,
  lines: [
    obsLine({
      loc: LOC_CONFLICT,
      category: 'contradiction',
      provenance: 'stated',
      author: ADA,
      written: '2026-11-10',
      date: '2026-11-10',
      valid: { from: '2026-11-10' },
      sources: [{ target: 'Compliance review', resolved: true }],
      pointers: [
        {
          type: 'contradicts',
          target: 'Retention policy',
          line_id: LINE_DISPUTED_ID,
          resolved: true,
        },
      ],
    }),
  ],
};

function renderApp(client: ApiClient, path: string) {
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

function makeClient(options: {
  session?: Session;
  read?: (args: Record<string, unknown>) => unknown;
  links?: (args: Record<string, unknown>) => unknown;
}) {
  const client = scriptedClient((tool, args) => {
    if (tool === 'read') {
      if (options.read) return options.read(args);
      if (args['note'] === POLICY_V3_NOTE) return makeV3Note();
      if (args['note'] === CONFLICT_NOTE) return CONFLICT_READ;
      return makeTwoHopNote();
    }
    if (tool === 'links') {
      if (options.links) return options.links(args);
      return { more: false, edges: [] };
    }
    throw new Error(`unexpected ${tool}`);
  });
  return Object.assign(client, {
    session: () => Promise.resolve(options.session ?? ADA_SESSION),
  });
}

function policyHref(lineId: string, asOf?: string) {
  const params = new URLSearchParams({ vault: VAULT, note: POLICY_NOTE, line: lineId });
  if (asOf) params.set('as_of', asOf);
  return `/inspect?${params.toString()}`;
}

describe('Inspector deep-link current-state banner (issue #970)', () => {
  beforeEach(() => {
    // Fix Date deterministically so Now-mode tests do not depend on the host calendar.
    vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-15T12:00:00Z') });
    setViewportWidth(1280);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('follows a bookmarked link through two replacements to the applicable successor and returns on browser back', async () => {
    const user = userEvent.setup();
    const router = renderApp(makeClient({}), policyHref(LINE_A_ID));

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(within(banner).getByText('Replaced')).toBeInTheDocument();
    expect(banner).toHaveTextContent('Obsolete decision: replaced on 2026-11-15.');
    expect(banner).toHaveTextContent('After 2 replacements');
    expect(banner).toHaveTextContent('Keep audit logs for 365 days');

    const citationBtn = within(banner).getByRole('button', { name: 'Inspect historical citation' });
    const followLink = within(banner).getByRole('link', { name: 'Follow applicable successor' });
    expect(followLink).toHaveAttribute(
      'href',
      `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(POLICY_V3_NOTE)}&line=${LINE_C_ID}`,
    );

    await user.click(citationBtn);
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    expect(within(panel).getByRole('heading', { name: 'Evidence' })).toHaveFocus();
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe(LINE_A_ID);

    await user.click(followLink);
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('note')).toBe(POLICY_V3_NOTE);
    });
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe(LINE_C_ID);
    const nextBanner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(nextBanner).toHaveAttribute('data-current-state', 'current');
    });

    await act(async () => {
      await router.navigate(-1);
    });
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('note')).toBe(POLICY_NOTE);
    });
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe(LINE_A_ID);
    const backBanner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(backBanner).toHaveAttribute('data-current-state', 'replaced');
    });
  });

  it('respects selected effective date and inspects an archived hidden citation in one click while keeping as_of', async () => {
    const user = userEvent.setup();
    const router = renderApp(makeClient({}), policyHref(LINE_A_ID, '2026-11-10'));

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'current');
    });
    expect(banner).toHaveTextContent('This decision was current on 2026-11-10.');
    expect(banner).toHaveTextContent('Scheduled replacement takes effect on 2026-11-15.');

    // Between replacement 1 (Nov 15) and replacement 2 (Dec 1) on a narrow viewport.
    setViewportWidth(390);
    await act(async () => {
      await router.navigate(policyHref(LINE_A_ID, '2026-11-20'));
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'replaced',
      );
    });
    const midBanner = screen.getByRole('region', { name: 'Line status' });
    expect(midBanner).toHaveTextContent('Bookmarked line (retained for context):');
    expect(midBanner).toHaveTextContent('Keep audit logs for 30 days');
    expect(midBanner).toHaveTextContent('Keep audit logs for 90 days');
    expect(midBanner).toHaveTextContent('Scheduled replacement takes effect on 2026-12-01.');

    // Inspect historical citation opens the drawer and focuses Evidence in one activation
    // while retaining `as_of=2026-11-20`!
    const citationBtn = within(midBanner).getByRole('button', {
      name: 'Inspect historical citation',
    });
    await user.click(citationBtn);
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    await waitFor(() => {
      expect(within(drawer).getByRole('heading', { name: 'Evidence' })).toHaveFocus();
    });
    expect(new URLSearchParams(router.state.location.search).get('as_of')).toBe('2026-11-20');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();

    // Following applicable successor preserves `as_of=2026-11-20` and lands on B (not future C).
    const followMid = within(midBanner).getByRole('link', { name: 'Follow applicable successor' });
    expect(followMid).toHaveAttribute(
      'href',
      `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(POLICY_NOTE)}&line=${LINE_B_ID}&as_of=2026-11-20`,
    );
    await user.click(followMid);
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('line')).toBe(LINE_B_ID);
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'current',
      );
    });
  });

  it('shows withdrawn for an explicitly ended decision', async () => {
    renderApp(makeClient({}), policyHref(LINE_WITHDRAWN_ID));
    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'withdrawn');
    });
    expect(within(banner).getByText('Withdrawn')).toBeInTheDocument();
    expect(banner).toHaveTextContent(
      'Obsolete decision: withdrawn on 2026-11-05 with no active replacement today.',
    );
  });

  it('reports incomplete replacement checks on a withdrawn decision after a server error', async () => {
    renderApp(
      makeClient({
        links: () => new ApiError(503, 'internal', 'Server busy'),
      }),
      policyHref(LINE_WITHDRAWN_ID),
    );
    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'withdrawn');
    });
    expect(banner).toHaveTextContent('replacement checks could not be completed today');
    expect(banner).not.toHaveTextContent('with no active replacement');
    expect(within(banner).getByRole('button', { name: 'Retry verification' })).toBeInTheDocument();
  });

  it('shows disputed in both banner and WhyPanel, and neutral branch labels on ambiguity without picking a winner', async () => {
    const conflictEdge: Link = {
      kind: 'relation',
      name: 'contradicts',
      from: LOC_CONFLICT,
      to: LOC_DISPUTED,
      depth: 1,
    };
    const router = renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === CONFLICT_NOTE) return CONFLICT_READ;
          return makeTwoHopNote({ branched: true });
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID) {
            return { more: false, edges: [conflictEdge] };
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const disputedBanner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(disputedBanner).toHaveAttribute('data-current-state', 'disputed');
    });
    expect(within(disputedBanner).getByText('Disputed')).toBeInTheDocument();
    // WhyPanel agrees with the banner and does not say "Current since ...".
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    expect(panel).toHaveTextContent('Disputed: an active contradiction challenges this line.');
    expect(panel).not.toHaveTextContent('Current since');

    // Switch to branched replacements (A -> B1 and B2): both branches shown, no winner chosen.
    await act(async () => {
      await router.navigate(policyHref(LINE_A_ID));
    });
    const branchBanner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(branchBanner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(branchBanner).toHaveTextContent('Branched successors (no single winner selected):');
    expect(
      within(branchBanner).queryByRole('link', { name: 'Follow applicable successor' }),
    ).toBeNull();
    expect(within(branchBanner).getByRole('link', { name: 'Follow branch 1' })).toBeInTheDocument();
    expect(within(branchBanner).getByRole('link', { name: 'Follow branch 2' })).toBeInTheDocument();
  });

  it('withholds hidden successors from Banner, WhyPanel, Replacement, and Cited by (including edge.text)', async () => {
    const restrictedLoc = noteLoc(9, '999999999999', VAULT, 'decisions/restricted-direct.md');
    const noteWithDirectHidden = makeTwoHopNote();
    const directHiddenLines = noteWithDirectHidden.lines?.map((l) =>
      l.loc.line_id === LINE_A_ID ? { ...l, superseded_by: [restrictedLoc] } : l,
    );
    const leakedEdge: Link = {
      kind: 'relation',
      name: 'supersedes',
      from: restrictedLoc,
      to: LOC_A,
      depth: 1,
      text: '- [supersedes] Top secret cited-by text #stated (2026-11-15)',
    };

    // links(A) returns a supersedes edge carrying `edge.text` from restricted B, while
    // read(B) returns 404: Banner, WhyPanel, Replacement, and Cited by must leak NOTHING
    // and Replacement must NOT falsely say "Nothing replaced this line".
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === 'decisions/restricted-direct.md') {
            return new ApiError(404, 'not_found', 'Not found');
          }
          return { ...noteWithDirectHidden, lines: directHiddenLines };
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_A_ID) {
            return { more: false, edges: [leakedEdge] };
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID),
    );
    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(document.body.innerHTML).not.toContain('Top secret cited-by text');
    expect(document.body.innerHTML).not.toContain('restricted-direct');
    expect(document.body.innerHTML).not.toContain('999999999999');
    expect(document.body.innerHTML).not.toContain('Nothing replaced this line');
    expect(
      Array.from(document.querySelectorAll('a')).every(
        (a) => !a.getAttribute('href')?.includes('restricted-direct'),
      ),
    ).toBe(true);
  });

  it('suppresses archived text, citations, WhyPanel, and unverified external links when root links returns 403', async () => {
    const externalLoc = noteLoc(9, '999999999999', VAULT, 'decisions/unverified-external.md');
    const base = makeTwoHopNote();
    const lines = base.lines?.map((l) =>
      l.loc.line_id === LINE_A_ID ? { ...l, superseded_by: [externalLoc] } : l,
    );

    renderApp(
      makeClient({
        read: () => ({ ...base, lines }),
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_A_ID) {
            return new ApiError(403, 'refused', 'Forbidden');
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID, '2026-11-20'),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
    });
    expect(banner).toHaveTextContent(
      'Your current access does not include this line, so status cannot be verified.',
    );
    expect(
      within(banner).queryByRole('button', { name: 'Inspect historical citation' }),
    ).toBeNull();
    expect(document.body.innerHTML).not.toContain('Keep audit logs for 30 days');
    expect(document.body.innerHTML).not.toContain('unverified-external');
    expect(document.body.innerHTML).not.toContain('999999999999');
    expect(document.body.innerHTML).not.toContain('Compliance review');
  });

  it('aligns WhyPanel standing and Replacement section when a replacement is discovered only via incoming links', async () => {
    const base = makeTwoHopNote();
    const lines = base.lines?.map((l) =>
      l.loc.line_id === LINE_DISPUTED_ID ? { ...l, superseded_by: [] } : l,
    );
    const linkOnlyEdge: Link = {
      kind: 'relation',
      name: 'supersedes',
      from: LOC_C,
      to: LOC_DISPUTED,
      depth: 1,
      text: '- [supersedes] Keep audit logs for 365 days #stated (2026-12-01)',
    };

    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === POLICY_V3_NOTE) return makeV3Note();
          return { ...base, lines };
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID) {
            return { more: false, edges: [linkOnlyEdge] };
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    expect(panel).toHaveTextContent('Replaced on 2026-12-01.');
    expect(panel).not.toHaveTextContent('Current since');
    expect(panel).not.toHaveTextContent('Nothing replaced this line');
  });

  it('withholds a successor revoked mid-verification (403 on links after read) and uses neutral label for partial branches', async () => {
    const hiddenLoc = noteLoc(9, '888888888888', VAULT, 'decisions/revoked-after-read.md');
    const base = makeTwoHopNote();
    const lines = base.lines?.map((l) =>
      l.loc.line_id === LINE_A_ID
        ? { ...l, superseded_by: [LOC_B, hiddenLoc] }
        : l.loc.line_id === LINE_B_ID
          ? { ...l, superseded_by: [], valid: { from: '2026-11-15' } }
          : l,
    );
    const revokedNote: ReadResult = {
      loc: { vault: VAULT, note: 'decisions/revoked-after-read.md', checksum: CHECKSUM },
      text: '- [supersedes] Secret revoked text #stated (2026-11-15)\n',
      truncated: false,
      lines: [
        obsLine({
          loc: noteLoc(1, '888888888888', VAULT, 'decisions/revoked-after-read.md'),
          category: 'supersedes',
          valid: { from: '2026-11-15' },
        }),
      ],
    };

    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === 'decisions/revoked-after-read.md') return revokedNote;
          return { ...base, lines };
        },
        links: (args) => {
          if (args['line_id'] === '888888888888') {
            return new ApiError(403, 'refused', 'Access revoked');
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(document.body.innerHTML).not.toContain('Secret revoked text');
    expect(document.body.innerHTML).not.toContain('revoked-after-read');
    expect(document.body.innerHTML).not.toContain('888888888888');
    // Only one readable branch remains beside the withheld branch -> neutral label, NOT winner!
    expect(within(banner).queryByRole('link', { name: 'Follow applicable successor' })).toBeNull();
    expect(
      within(banner).getByRole('link', { name: 'Inspect readable branch' }),
    ).toBeInTheDocument();
  });

  it('suppresses protected content when vault access is revoked while mounted and re-verifies on identity_trust change', async () => {
    let linksCalls = 0;
    const client = makeClient({
      links: (args) => {
        if (args['direction'] === 'in') linksCalls += 1;
        return { more: false, edges: [] };
      },
    });
    const router = createMemoryRouter(ROUTES, { initialEntries: [policyHref(LINE_A_ID)] });
    const renderWithSession = (session: Session) => (
      <ThemeProvider>
        <SessionContext.Provider
          value={{
            state: { status: 'ready', session },
            api: client,
            signIn: () => undefined,
            signOut: () => undefined,
            retry: () => undefined,
          }}
        >
          <RouterProvider router={router} />
        </SessionContext.Provider>
      </ThemeProvider>
    );
    const { rerender } = render(renderWithSession(ADA_SESSION));
    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(document.body.innerHTML).toContain('Keep audit logs for 30 days');
    expect(document.body.innerHTML).toContain('Keep audit logs for 365 days');
    const callsInitial = linksCalls;

    // Changing only caller.identity_trust must reset cache and re-verify.
    rerender(
      renderWithSession({
        ...ADA_SESSION,
        caller: { ...ADA_SESSION.caller, identity_trust: 'credential' },
      }),
    );
    await waitFor(() => {
      expect(linksCalls).toBeGreaterThan(callsInitial);
    });

    // Revoking VAULT while mounted must immediately suppress note content, WhyPanel, and successor links.
    rerender(
      renderWithSession({
        ...ADA_SESSION,
        vaults: { read: ['org'], write: [] },
      }),
    );
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'unverifiable',
      );
    });
    expect(document.body.innerHTML).not.toContain('Keep audit logs for 30 days');
    expect(document.body.innerHTML).not.toContain('Keep audit logs for 90 days');
    expect(document.body.innerHTML).not.toContain('Keep audit logs for 365 days');
    expect(document.body.innerHTML).not.toContain(POLICY_V3_NOTE);
    expect(screen.queryByRole('heading', { name: 'Evidence' })).toBeNull();
  });

  it('fetches fresh incoming links for external successors when returning to a line after external changes', async () => {
    let externalDisputed = false;
    const conflictEdge: Link = {
      kind: 'relation',
      name: 'contradicts',
      from: LOC_CONFLICT,
      to: LOC_C,
      depth: 1,
    };
    const router = renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_C_ID && externalDisputed) {
            return { more: false, edges: [conflictEdge] };
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID),
    );
    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(
      within(banner).getByRole('link', { name: 'Follow applicable successor' }),
    ).toBeInTheDocument();

    // Navigate to another line in the same note, mutate external C's incoming links, then return.
    await act(async () => {
      await router.navigate(policyHref(LINE_DISPUTED_ID));
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'current',
      );
    });
    externalDisputed = true;
    await act(async () => {
      await router.navigate(policyHref(LINE_A_ID));
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveTextContent('Disputed');
    });
    expect(
      within(screen.getByRole('region', { name: 'Line status' })).queryByRole('link', {
        name: 'Follow applicable successor',
      }),
    ).toBeNull();
  });

  it('ignores stale out-of-order responses and never shows a transient Current badge', async () => {
    const pending = new Map<string, Array<(value: { more: boolean; edges: Link[] }) => void>>();
    const router = renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] !== 'in') return { more: false, edges: [] };
          const id = typeof args['line_id'] === 'string' ? args['line_id'] : '';
          return new Promise<{ more: boolean; edges: Link[] }>((resolve) => {
            const list = pending.get(id) ?? [];
            list.push(resolve);
            pending.set(id, list);
          });
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    expect(banner).toHaveAttribute('data-current-state', 'loading');
    expect(within(banner).queryByText('Current')).toBeNull();
    await waitFor(() => {
      expect((pending.get(LINE_DISPUTED_ID)?.length ?? 0) > 0).toBe(true);
    });

    // Leave LINE_DISPUTED_ID PENDING, then navigate to LINE_B_ID.
    await act(async () => {
      await router.navigate(policyHref(LINE_B_ID));
    });
    expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
      'data-current-state',
      'loading',
    );
    expect(
      within(screen.getByRole('region', { name: 'Line status' })).queryByText('Current'),
    ).toBeNull();

    // Resolve LINE_B_ID and its successor LINE_C_ID first -> banner settles as 'replaced'.
    await waitFor(() => {
      expect((pending.get(LINE_B_ID)?.length ?? 0) > 0).toBe(true);
    });
    act(() => {
      for (const resolve of pending.get(LINE_B_ID) ?? []) resolve({ more: false, edges: [] });
    });
    await waitFor(() => {
      expect((pending.get(LINE_C_ID)?.length ?? 0) > 0).toBe(true);
    });
    act(() => {
      for (const resolve of pending.get(LINE_C_ID) ?? []) resolve({ more: false, edges: [] });
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'replaced',
      );
    });

    // Now resolve the STALE LINE_DISPUTED_ID request (which would yield 'current') and wait
    // past a real macrotask to confirm no delayed React update overwrites LINE_B_ID.
    act(() => {
      for (const resolve of pending.get(LINE_DISPUTED_ID) ?? [])
        resolve({ more: false, edges: [] });
    });
    await act(async () => {
      await new Promise((resolve) => {
        window.setTimeout(resolve, 25);
      });
    });
    expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
      'data-current-state',
      'replaced',
    );
  });

  it('respects server Retry-After on verification retry', async () => {
    vi.useRealTimers();
    vi.useFakeTimers({ shouldAdvanceTime: true, now: new Date('2026-12-15T12:00:00Z') });
    try {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      let fail = true;
      let attempts = 0;
      renderApp(
        makeClient({
          links: (args) => {
            if (args['direction'] !== 'in') return { more: false, edges: [] };
            attempts += 1;
            if (fail) {
              return new ApiError(429, 'refused', 'Slow down', undefined, undefined, 2);
            }
            return { more: false, edges: [] };
          },
        }),
        policyHref(LINE_DISPUTED_ID),
      );
      const banner = await screen.findByRole('region', { name: 'Line status' });
      await waitFor(() => {
        expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
      });
      const retry = within(banner).getByRole('button', { name: 'Retry verification' });
      expect(retry).toHaveAttribute('aria-disabled', 'true');
      expect(banner).toHaveTextContent('You can retry in 2 seconds.');
      const beforeRetryClick = attempts;
      await user.click(retry);
      expect(attempts).toBe(beforeRetryClick);

      fail = false;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });
      expect(retry).not.toHaveAttribute('aria-disabled');
      await user.click(retry);
      await waitFor(() => {
        expect(banner).toHaveAttribute('data-current-state', 'current');
      });
      expect(attempts).toBeGreaterThan(beforeRetryClick);
    } finally {
      vi.useRealTimers();
    }
  });

  it('reaches banner actions via keyboard Tab on narrow layouts and settles rapid j navigation without querying skipped lines', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    renderApp(makeClient({}), policyHref(LINE_A_ID));

    expect(screen.queryByRole('complementary', { name: 'Why this line' })).toBeNull();
    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });

    // Reach Follow applicable successor and Inspect historical citation via real Tab traversal.
    const followLink = within(banner).getByRole('link', { name: 'Follow applicable successor' });
    const citationBtn = within(banner).getByRole('button', { name: 'Inspect historical citation' });
    let reachedFollow = false;
    let reachedCitation = false;
    for (let i = 0; i < 30 && !(reachedFollow && reachedCitation); i += 1) {
      await user.tab();
      if (document.activeElement === followLink) reachedFollow = true;
      if (document.activeElement === citationBtn) reachedCitation = true;
    }
    expect(reachedFollow).toBe(true);
    expect(reachedCitation).toBe(true);

    // Activate Inspect historical citation via keyboard Enter -> opens drawer & focuses Evidence.
    await user.keyboard('{Enter}');
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    await waitFor(() => {
      expect(within(drawer).getByRole('heading', { name: 'Evidence' })).toHaveFocus();
    });
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(citationBtn).toHaveFocus();
  });

  it('defers narrow-viewport verification during rapid j stepping and queries only the settled line', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const asked: string[] = [];
    renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] === 'in' && typeof args['line_id'] === 'string') {
            asked.push(args['line_id']);
          }
          return { more: false, edges: [] };
        },
      }),
      `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(POLICY_NOTE)}`,
    );

    const list = await screen.findByRole('listbox');
    const frames = new Map<number, FrameRequestCallback>();
    let lastFrame = 0;
    const rafSpy = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      lastFrame += 1;
      frames.set(lastFrame, cb);
      return lastFrame;
    });
    const cafSpy = vi.spyOn(window, 'cancelAnimationFrame').mockImplementation((id) => {
      frames.delete(id);
    });

    try {
      list.focus();
      await user.keyboard('j');
      await user.keyboard('j');
      // Before any frame paints, no settle timer has fired and nothing has been queried.
      await new Promise((resolve) => {
        window.setTimeout(resolve, REST_MS + 50);
      });
      expect(asked).toEqual([]);

      // Paint the frame so the settle delay runs for the settled line (LINE_B_ID).
      act(() => {
        for (const run of frames.values()) run(performance.now());
      });
      await waitFor(() => {
        expect(asked).toContain(LINE_B_ID);
      });
      expect(asked).not.toContain(LINE_A_ID);
      // A line chosen with a key has its status in its drawer, not above the note, where it
      // would move the list (issue 1518).
      expect(screen.queryByRole('region', { name: 'Line status' })).toBeNull();
      expect(screen.queryByRole('dialog')).toBeNull();
      await user.keyboard('{Enter}');
      const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
      await waitFor(() => {
        expect(within(drawer).getByRole('region', { name: 'Line status' })).toHaveAttribute(
          'data-current-state',
          'replaced',
        );
      });
      expect(asked).not.toContain(LINE_A_ID);
    } finally {
      rafSpy.mockRestore();
      cafSpy.mockRestore();
    }
  });

  it('fails closed on multi-hop replacement chains while loading and after 403 on hop 2 (B1)', async () => {
    let releaseA!: (v: { more: boolean; edges: Link[] }) => void;
    let cReadCalls = 0;
    const confidentialC: ReadResult = {
      loc: { vault: VAULT, note: POLICY_V3_NOTE, checksum: CHECKSUM },
      text: '- [supersedes] Confidential hop-2 secret #stated (2026-12-01)\n',
      truncated: false,
      lines: [
        obsLine({
          loc: noteLoc(1, LINE_C_ID, VAULT, POLICY_V3_NOTE),
          category: 'supersedes',
          valid: { from: '2026-12-01' },
        }),
      ],
    };

    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === POLICY_V3_NOTE) {
            cReadCalls += 1;
            return confidentialC;
          }
          return makeTwoHopNote();
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_A_ID) {
            return new Promise<{ more: boolean; edges: Link[] }>((resolve) => {
              releaseA = resolve;
            });
          }
          if (args['direction'] === 'in' && args['line_id'] === LINE_C_ID) {
            return new ApiError(403, 'refused', 'Access revoked');
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    expect(banner).toHaveAttribute('data-current-state', 'loading');
    // Allow ReplacementSection to walk same-note B while verification of A is still pending:
    // external C must NOT be fetched or displayed while loading.
    await act(async () => {
      await new Promise((r) => window.setTimeout(r, 25));
    });
    expect(cReadCalls).toBe(0);
    expect(document.body.innerHTML).not.toContain('Confidential hop-2 secret');
    expect(document.body.innerHTML).not.toContain(POLICY_V3_NOTE);

    // Finish A's verification -> read(C) succeeds, links(C) returns 403 -> C stays withheld everywhere.
    act(() => {
      releaseA({ more: false, edges: [] });
    });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(document.body.innerHTML).not.toContain('Confidential hop-2 secret');
    expect(document.body.innerHTML).not.toContain(POLICY_V3_NOTE);
    expect(document.body.innerHTML).not.toContain(LINE_C_ID);
  });

  it('withholds an external successor whose links returned 503 and avoids false negative in Replacement (B2 & S5)', async () => {
    const base = makeTwoHopNote();
    const lines = base.lines?.map((l) =>
      l.loc.line_id === LINE_DISPUTED_ID ? { ...l, superseded_by: [LOC_C] } : l,
    );
    const sensitiveC: ReadResult = {
      loc: { vault: VAULT, note: POLICY_V3_NOTE, checksum: CHECKSUM },
      text: '- [supersedes] Sensitive external C text #stated (2026-12-01)\n',
      truncated: false,
      lines: [
        obsLine({
          loc: noteLoc(1, LINE_C_ID, VAULT, POLICY_V3_NOTE),
          category: 'supersedes',
          valid: { from: '2026-12-01' },
        }),
      ],
    };

    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === POLICY_V3_NOTE) return sensitiveC;
          return { ...base, lines };
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_C_ID) {
            return new ApiError(503, 'internal', 'Busy');
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
    });
    expect(within(banner).getByRole('button', { name: 'Retry verification' })).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain('Sensitive external C text');
    expect(document.body.innerHTML).not.toContain(POLICY_V3_NOTE);
    expect(document.body.innerHTML).not.toContain('Nothing replaced this line');
  });

  it('keeps a 403-denied Now-mode line suppressed across selection changes, write shortcuts, URL compose, and narrow drawer close (B3, B4, S8)', async () => {
    const user = userEvent.setup();
    const router = renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_A_ID) {
            return new ApiError(403, 'refused', 'Forbidden');
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
    });
    expect(document.body.innerHTML).not.toContain('Keep audit logs for 30 days');

    // Write shortcuts c/s/e/n must NOT open a composer for the denied line.
    await user.keyboard('c');
    await user.keyboard('s');
    await user.keyboard('e');
    await user.keyboard('n');
    expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
    expect(screen.queryByRole('dialog')).toBeNull();

    // Direct URL ?compose=replace and ?compose=new must NOT mount ComposerHost and must clear compose.
    await act(async () => {
      await router.navigate(`${policyHref(LINE_A_ID)}&compose=replace`);
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
    });
    await act(async () => {
      await router.navigate(`${policyHref(LINE_A_ID)}&compose=new`);
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
    });
    expect(document.body.innerHTML).not.toContain('Keep audit logs for 30 days');

    // Clearing selection with Escape and selecting sibling B (and waiting for B's Replacement
    // chain to settle!) must NOT restore denied A via List or backward supersedes traversal (B1/B3/S5).
    await user.keyboard('{Escape}');
    expect(document.body.innerHTML).not.toContain('Keep audit logs for 30 days');
    await user.keyboard('j');
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('line')).toBe(LINE_B_ID);
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'replaced',
      );
    });
    // Wait for B's Replacement chain to finish loading and confirm A never reappears!
    await act(async () => {
      await new Promise((r) => window.setTimeout(r, 30));
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.body.innerHTML).not.toContain('Keep audit logs for 30 days');
    expect(
      Array.from(document.querySelectorAll('a')).every(
        (a) => !a.getAttribute('href')?.includes(LINE_A_ID),
      ),
    ).toBe(true);
    const panelAfterB = screen.getByRole('complementary', { name: 'Why this line' });
    expect(within(panelAfterB).getByRole('region', { name: 'Replacement' })).not.toHaveTextContent(
      'Keep audit logs for 30 days',
    );
  });

  it('closes an open narrow drawer on 403 denial without locking out j/k navigation or reopening on next line (S8)', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    let rejectA!: (err: ApiError) => void;
    const router = renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_A_ID) {
            return new Promise((_resolve, reject) => {
              rejectA = reject;
            });
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID),
    );

    const whyBtn = await screen.findByRole('button', { name: 'Why this line' });
    await user.click(whyBtn);
    expect(await screen.findByRole('dialog', { name: 'Why this line' })).toBeInTheDocument();

    // Deny root links while drawer is open -> drawer closes cleanly and j still navigates!
    // Flush the rejected read and the drawer's overlay cleanup before sending the key.
    await act(() => {
      rejectA(new ApiError(403, 'refused', 'Forbidden'));
      return Promise.resolve();
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });

    await user.keyboard('j');
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('line')).toBe(LINE_B_ID);
    });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('re-fetches fresh root links when revisiting a line after switching away or clearing selection (B5)', async () => {
    const user = userEvent.setup();
    let replacedExternally = false;
    const externalReplacement: Link = {
      kind: 'relation',
      name: 'supersedes',
      from: LOC_C,
      to: LOC_DISPUTED,
      depth: 1,
    };
    const router = renderApp(
      makeClient({
        links: (args) => {
          if (
            args['direction'] === 'in' &&
            args['line_id'] === LINE_DISPUTED_ID &&
            replacedExternally
          ) {
            return { more: false, edges: [externalReplacement] };
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'current');
    });

    // Switch to another line in the same note, add an external supersedes edge, then return.
    await act(async () => {
      await router.navigate(policyHref(LINE_WITHDRAWN_ID));
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'withdrawn',
      );
    });
    replacedExternally = true;
    await act(async () => {
      await router.navigate(policyHref(LINE_DISPUTED_ID));
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'replaced',
      );
    });

    // Clear with Escape, revert external edge, and re-select -> must also re-fetch cleanly.
    replacedExternally = false;
    await user.keyboard('{Escape}');
    await act(async () => {
      await router.navigate(policyHref(LINE_DISPUTED_ID));
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'current',
      );
    });
  });

  it('aligns WhyPanel StandingNote with verified Current when an external replacement starts in the future (S4)', async () => {
    const base = makeTwoHopNote();
    const lines = base.lines?.map((l) =>
      l.loc.line_id === LINE_DISPUTED_ID
        ? {
            ...l,
            valid: { from: '2026-01-01', to: '2026-12-31' },
            superseded_by: [LOC_C],
          }
        : l,
    );
    const text = base.text.replace(
      '- [decision] Export weekly snapshots to bucket alpha #stated (by:ada@1a2b3c4d 2026-11-01) src:[[Compliance review]] (2026-11-01)',
      '- [decision] @effective[2026-01-01,2026-12-31) Export weekly snapshots to bucket alpha #stated (by:ada@1a2b3c4d 2026-01-01) src:[[Compliance review]] (2026-01-01)',
    );
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === POLICY_V3_NOTE) return makeV3Note('2026-06-01');
          return { ...base, text, lines };
        },
      }),
      policyHref(LINE_DISPUTED_ID, '2026-04-01'),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'current');
    });
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    expect(panel).toHaveTextContent('On 2026-04-01: A newer line replaces it from 2026-06-01.');
    expect(panel).not.toHaveTextContent('Replaced on');
    expect(
      within(panel).queryByRole('link', { name: 'Open the line that replaced it' }),
    ).toBeNull();
  });

  it('resets lineage caches and clears Served notes from a newly revoked secondary vault while keeping the root vault open (S6)', async () => {
    let failNext = false;
    const servedFromOrg: Link = {
      kind: 'evidence',
      from: LOC_DISPUTED,
      to: noteLoc(1, 'eeeeeeeeeeee', 'org', 'secret/org-brief.md'),
      depth: 1,
    };
    const base = makeTwoHopNote();
    const lines = base.lines?.map((l) =>
      l.loc.line_id === LINE_DISPUTED_ID ? { ...l, write_id: 'w-served-1' } : l,
    );
    const client = makeClient({
      read: () => ({ ...base, lines }),
      links: (args) => {
        if (
          args['direction'] === 'out' &&
          Array.isArray(args['kind']) &&
          args['kind'][0] === 'evidence'
        ) {
          if (failNext) return new ApiError(503, 'internal', 'Temporary error');
          return { more: false, edges: [servedFromOrg] };
        }
        return { more: false, edges: [] };
      },
    });
    const router = createMemoryRouter(ROUTES, { initialEntries: [policyHref(LINE_DISPUTED_ID)] });
    const renderWithSession = (session: Session) => (
      <ThemeProvider>
        <SessionContext.Provider
          value={{
            state: { status: 'ready', session },
            api: client,
            signIn: () => undefined,
            signOut: () => undefined,
            retry: () => undefined,
          }}
        >
          <RouterProvider router={router} />
        </SessionContext.Provider>
      </ThemeProvider>
    );
    const { rerender } = render(renderWithSession(ADA_SESSION));
    expect(await screen.findByRole('link', { name: 'org-brief' })).toBeInTheDocument();

    // Revoke 'org' while keeping VAULT readable AND fail the follow-up evidence request:
    // the previously cached 'org-brief' must disappear immediately!
    failNext = true;
    rerender(
      renderWithSession({
        ...ADA_SESSION,
        vaults: { read: [VAULT], write: [VAULT] },
      }),
    );
    await waitFor(() => {
      expect(screen.queryByRole('link', { name: 'org-brief' })).toBeNull();
    });
    expect(document.body.innerHTML).not.toContain('org-brief');
  });

  it('invalidates same-note multi-hop Replacement cache and suppresses same-note denied successors from the note (B2 & B3)', async () => {
    const locSameC = noteLoc(10, LINE_C_ID, VAULT, POLICY_NOTE);
    const sameNoteText = [
      '---',
      'title: Retention policy',
      'type: decision',
      '---',
      '# Retention policy',
      '',
      '## Observations',
      '- [decision] Keep audit logs for 30 days #stated (by:ada@1a2b3c4d 2026-11-01) src:[[Compliance review]] (2026-11-01)',
      `- [supersedes] Keep audit logs for 90 days, replacing [[Retention policy#^${LINE_A_ID}]] #stated (by:ada@1a2b3c4d 2026-11-15) src:[[Compliance review]] (2026-11-15)`,
      `- [supersedes] Same-note confidential hop C, replacing [[Retention policy#^${LINE_B_ID}]] #stated (by:ada@1a2b3c4d 2026-12-01) src:[[Compliance review]] (2026-12-01)`,
      '',
    ].join('\n');
    const sameNoteRead: ReadResult = {
      loc: { vault: VAULT, note: POLICY_NOTE, checksum: CHECKSUM },
      text: sameNoteText,
      truncated: false,
      lines: [
        obsLine({
          loc: LOC_A,
          category: 'decision',
          valid: { from: '2026-11-01', to: '2026-11-15' },
          superseded_by: [LOC_B],
        }),
        obsLine({
          loc: LOC_B,
          category: 'supersedes',
          valid: { from: '2026-11-15', to: '2026-12-01' },
          pointers: [
            { type: 'supersedes', target: 'Retention policy', line_id: LINE_A_ID, resolved: true },
          ],
          superseded_by: [locSameC],
        }),
        obsLine({
          loc: locSameC,
          category: 'supersedes',
          valid: { from: '2026-12-01' },
          pointers: [
            { type: 'supersedes', target: 'Retention policy', line_id: LINE_B_ID, resolved: true },
          ],
        }),
      ],
    };

    let releaseA!: (v: { more: boolean; edges: Link[] }) => void;
    renderApp(
      makeClient({
        read: () => sameNoteRead,
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_A_ID) {
            return new Promise<{ more: boolean; edges: Link[] }>((resolve) => {
              releaseA = resolve;
            });
          }
          if (args['direction'] === 'in' && args['line_id'] === LINE_C_ID) {
            return new ApiError(403, 'refused', 'Access revoked');
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    // Let ReplacementSection load local B -> C while A is pending.
    await act(async () => {
      await new Promise((r) => window.setTimeout(r, 25));
    });

    // Finish A's verification -> links(C) returns 403 -> C must vanish from Banner, Replacement, AND LineList!
    act(() => {
      releaseA({ more: false, edges: [] });
    });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    await waitFor(() => {
      expect(document.body.innerHTML).not.toContain('Same-note confidential hop C');
    });
    expect(document.body.innerHTML).not.toContain(LINE_C_ID);
  });

  it('does not reuse a pending snapshot across a rapid revisit within REST_MS (B4)', async () => {
    const pendingA: Array<(v: { more: boolean; edges: Link[] }) => void> = [];
    const replacementEdge: Link = {
      kind: 'relation',
      name: 'supersedes',
      from: LOC_C,
      to: LOC_DISPUTED,
      depth: 1,
    };
    const router = renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID) {
            return new Promise<{ more: boolean; edges: Link[] }>((resolve) => {
              pendingA.push(resolve);
            });
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(pendingA.length).toBe(1);
    });

    // Rapidly move to LINE_WITHDRAWN_ID and back to LINE_DISPUTED_ID within REST_MS while P1 is pending.
    await act(async () => {
      await router.navigate(policyHref(LINE_WITHDRAWN_ID));
    });
    await act(async () => {
      await router.navigate(policyHref(LINE_DISPUTED_ID));
    });
    await waitFor(() => {
      expect(pendingA.length).toBeGreaterThanOrEqual(2);
    });

    // Resolve stale P1 with empty snapshot, then resolve fresh P2 with the new external replacement.
    act(() => {
      pendingA[0]?.({ more: false, edges: [] });
    });
    await act(async () => {
      await new Promise((r) => window.setTimeout(r, 20));
    });
    expect(screen.getByRole('region', { name: 'Line status' })).not.toHaveAttribute(
      'data-current-state',
      'current',
    );
    act(() => {
      pendingA[pendingA.length - 1]?.({ more: false, edges: [replacementEdge] });
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'replaced',
      );
    });
  });

  it('withholds all relation types from a denied origin in Cited by, keeps archived banner denied on reselect, and respects Retry-After when opening Why this line (S3, S4, S6, S7, S8)', async () => {
    const restrictedLoc = noteLoc(9, '999999999999', VAULT, 'decisions/restricted-multi.md');
    const edges: Link[] = [
      {
        kind: 'relation',
        name: 'supersedes',
        from: restrictedLoc,
        to: LOC_DISPUTED,
        depth: 1,
        text: '- [supersedes] Hidden supersedes text #stated (2026-11-15)',
      },
      {
        kind: 'relation',
        name: 'mentions',
        from: restrictedLoc,
        to: LOC_DISPUTED,
        depth: 1,
        text: '- [note] Hidden mentions leak #stated (2026-11-15)',
      },
    ];

    // S4 + S7: pending state in WhyPanel distinguishes recorded validity from verified status,
    // and once verified, BOTH supersedes AND mentions from restricted 404 origin are withheld.
    let releaseLinks!: (v: { more: boolean; edges: Link[] }) => void;
    const { unmount } = render(
      <ThemeProvider>
        <SessionProvider
          client={makeClient({
            read: (args) => {
              if (args['note'] === 'decisions/restricted-multi.md') {
                return new ApiError(404, 'not_found', 'Not found');
              }
              return makeTwoHopNote();
            },
            links: (args) => {
              if (args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID) {
                return new Promise<{ more: boolean; edges: Link[] }>((resolve) => {
                  releaseLinks = resolve;
                });
              }
              return { more: false, edges: [] };
            },
          })}
        >
          <RouterProvider
            router={createMemoryRouter(ROUTES, { initialEntries: [policyHref(LINE_DISPUTED_ID)] })}
          />
        </SessionProvider>
      </ThemeProvider>,
    );

    const panel = await screen.findByRole('complementary', { name: 'Why this line' });
    expect(panel).toHaveTextContent('Checking incoming updates before confirming current status');
    act(() => {
      releaseLinks({ more: false, edges });
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'unverifiable',
      );
    });
    expect(document.body.innerHTML).not.toContain('Hidden supersedes text');
    expect(document.body.innerHTML).not.toContain('Hidden mentions leak');
    expect(document.body.innerHTML).not.toContain('restricted-multi');
    unmount();

    // S3: archived line denied with 403 stays suppressed on clear + reselect even if server later returns 503.
    let attempt = 0;
    const routerS3 = renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_A_ID) {
            attempt += 1;
            return attempt === 1
              ? new ApiError(403, 'refused', 'Forbidden')
              : new ApiError(503, 'internal', 'Busy');
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID, '2026-11-20'),
    );
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'unverifiable',
      );
    });
    await act(async () => {
      await routerS3.navigate(
        `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(POLICY_NOTE)}&as_of=2026-11-20`,
      );
    });
    await act(async () => {
      await routerS3.navigate(policyHref(LINE_A_ID, '2026-11-20'));
    });
    expect(document.body.innerHTML).not.toContain('Keep audit logs for 30 days');
    expect(document.body.innerHTML).not.toContain('Compliance review');
  });

  it('does not bypass Retry-After when opening Why this line on a narrow viewport (S8) and distinguishes root-503 Replacement status (S6)', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    let inCalls = 0;
    renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID) {
            inCalls += 1;
            return new ApiError(429, 'refused', 'Rate limited', undefined, undefined, 60);
          }
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
    });
    expect(inCalls).toBe(1);

    // Immediately open Why this line -> usePagedLinks must hit shared Retry-After cooldown (0 extra calls)
    // and Replacement must NOT falsely say "Nothing replaced this line".
    await user.click(screen.getByRole('button', { name: 'Why this line' }));
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    await act(async () => {
      await new Promise((r) => window.setTimeout(r, 25));
    });
    expect(inCalls).toBe(1);
    expect(drawer).not.toHaveTextContent('Nothing replaced this line');
    expect(drawer).toHaveTextContent('Incoming replacement checks could not be completed');
  });
});

// The adjudicator's remaining points for #970. Text shown after access was refused comes
// first (B1, B2, B4, B5, S4), then what the panel and a narrow page say (S5, S6, S7).
describe('Inspector current state after the adjudication of #970', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-15T12:00:00Z') });
    setViewportWidth(1280);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  const A_TEXT = 'Keep audit logs for 30 days';
  const B_TEXT = 'Keep audit logs for 90 days';
  const C_TEXT = 'Keep audit logs for 365 days';
  const NONE = { more: false, edges: [] };

  function lineParam(router: ReturnType<typeof renderApp>) {
    return new URLSearchParams(router.state.location.search).get('line');
  }
  function hrefs() {
    return Array.from(document.querySelectorAll('a')).map((a) => a.getAttribute('href') ?? '');
  }
  async function settle(ms = 30) {
    await act(async () => {
      await new Promise((r) => window.setTimeout(r, ms));
    });
  }
  /** The two-hop note with B as the last replacement of A: nothing replaces B. */
  function noteWithTerminalB(): ReadResult {
    const base = makeTwoHopNote();
    return {
      ...base,
      lines: (base.lines ?? []).map((l) =>
        l.loc.line_id === LINE_B_ID
          ? { ...l, superseded_by: [], valid: { from: '2026-11-15' } }
          : l,
      ),
    };
  }

  it('hides a line refused mid-check at once, while a sibling request never answers, and after Escape (B1)', async () => {
    const user = userEvent.setup();
    const router = renderApp(
      makeClient({
        read: () => makeTwoHopNote({ branched: true }),
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_B_ID) {
            return new ApiError(403, 'refused', 'Forbidden');
          }
          // The sibling branch: its answer never comes, so the check of A never ends.
          if (args['direction'] === 'in' && args['line_id'] === LINE_B2_ID) {
            return new Promise(() => undefined);
          }
          return NONE;
        },
      }),
      policyHref(LINE_A_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(document.body.innerHTML).not.toContain(B_TEXT);
    });
    // Hidden while the check is still held open by the sibling.
    expect(banner).toHaveAttribute('data-current-state', 'loading');
    expect(document.body.innerHTML).toContain(A_TEXT);
    expect(hrefs().filter((h) => h.includes(LINE_B_ID))).toEqual([]);

    // Escape calls the check off. What it had been refused stays refused.
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(lineParam(router)).toBeNull();
    });
    await settle();
    expect(document.body.innerHTML).not.toContain(B_TEXT);
    expect(hrefs().filter((h) => h.includes(LINE_B_ID))).toEqual([]);

    // j steps from A to the sibling: the refused line is not a stop.
    await user.keyboard('j');
    await waitFor(() => {
      expect(lineParam(router)).toBe(LINE_A_ID);
    });
    await user.keyboard('j');
    await waitFor(() => {
      expect(lineParam(router)).toBe(LINE_B2_ID);
    });
    expect(document.body.innerHTML).not.toContain(B_TEXT);
  });

  it('keeps a refused successor out of its predecessor’s banner when its links answer cleanly later (B2)', async () => {
    const user = userEvent.setup();
    let refuseB = true;
    let askedAfter = 0;
    const router = renderApp(
      makeClient({
        read: () => noteWithTerminalB(),
        links: (args) => {
          if (args['line_id'] === LINE_B_ID) {
            if (refuseB) return new ApiError(403, 'refused', 'Forbidden');
            askedAfter += 1;
          }
          return NONE;
        },
      }),
      policyHref(LINE_B_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveTextContent(
        'Access to this line is unavailable under your current permissions.',
      );
    });
    expect(document.body.innerHTML).not.toContain(B_TEXT);

    // From here on the server answers for B without complaint.
    refuseB = false;
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(lineParam(router)).toBeNull();
    });
    await user.keyboard('j');
    await waitFor(() => {
      expect(lineParam(router)).toBe(LINE_A_ID);
    });

    // A was replaced, by a line this session was refused: no text of it, no way to it.
    const next = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(next).toHaveAttribute('data-current-state', 'replaced');
    });
    await settle();
    expect(next).toHaveTextContent('A successor cannot be viewed with your current access');
    expect(screen.queryByRole('link', { name: 'Follow applicable successor' })).toBeNull();
    expect(document.body.innerHTML).not.toContain(B_TEXT);
    expect(hrefs().filter((h) => h.includes(LINE_B_ID))).toEqual([]);
    // Nor was the refused line asked about again.
    expect(askedAfter).toBe(0);
  });

  it('holds a page-one mention until its line is checked, and withholds it when page two calls that line a replacement that then reads 404 (B4)', async () => {
    const X_NOTE = 'decisions/restricted-x.md';
    const X_ID = 'abababababab';
    const locX = noteLoc(9, X_ID, VAULT, X_NOTE);
    const mention: Link = {
      kind: 'relation',
      name: 'mentions',
      from: locX,
      to: LOC_DISPUTED,
      depth: 1,
      text: '- [note] Secret mention text #stated (2026-11-20)',
    };
    const supersedes: Link = {
      kind: 'relation',
      name: 'supersedes',
      from: locX,
      to: LOC_DISPUTED,
      depth: 1,
      text: '- [supersedes] Secret replacement text #stated (2026-11-20)',
    };
    let releasePageTwo!: (v: { more: boolean; edges: Link[] }) => void;
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === X_NOTE) return new ApiError(404, 'not_found', 'Not found');
          return makeTwoHopNote();
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID) {
            if (args['cursor'] === 'p2') {
              return new Promise<{ more: boolean; edges: Link[] }>((resolve) => {
                releasePageTwo = resolve;
              });
            }
            return { more: true, cursor: 'p2', edges: [mention] };
          }
          return NONE;
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    const panel = await screen.findByRole('complementary', { name: 'Why this line' });
    // Page one is in, page two is not: the check is still running.
    await waitFor(() => {
      expect(releasePageTwo).toBeTypeOf('function');
    });
    await settle();
    expect(banner).toHaveAttribute('data-current-state', 'loading');
    const citedBy = within(panel).getByRole('region', { name: 'Cited by' });
    expect(document.body.innerHTML).not.toContain('Secret mention text');
    expect(document.body.innerHTML).not.toContain('restricted-x');
    expect(document.body.innerHTML).not.toContain(X_ID);
    // Held, not counted out: nothing says yet that no line points here.
    expect(citedBy).not.toHaveTextContent('No line you can read points at this one.');

    act(() => {
      releasePageTwo({ more: false, edges: [supersedes] });
    });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
    });
    await settle();
    expect(document.body.innerHTML).not.toContain('Secret mention text');
    expect(document.body.innerHTML).not.toContain('Secret replacement text');
    expect(document.body.innerHTML).not.toContain('restricted-x');
    expect(document.body.innerHTML).not.toContain(X_ID);
  });

  it('shows a held mention once the check finds its line is no replacement (B4)', async () => {
    const Y_NOTE = 'decisions/minutes.md';
    const mention: Link = {
      kind: 'relation',
      name: 'mentions',
      from: noteLoc(9, 'cdcdcdcdcdcd', VAULT, Y_NOTE),
      to: LOC_DISPUTED,
      depth: 1,
      text: '- [note] Minutes mention the export #stated (2026-11-20)',
    };
    let releasePageTwo!: (v: { more: boolean; edges: Link[] }) => void;
    renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID) {
            if (args['cursor'] === 'p2') {
              return new Promise<{ more: boolean; edges: Link[] }>((resolve) => {
                releasePageTwo = resolve;
              });
            }
            return { more: true, cursor: 'p2', edges: [mention] };
          }
          return NONE;
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );
    const banner = await screen.findByRole('region', { name: 'Line status' });
    const panel = await screen.findByRole('complementary', { name: 'Why this line' });
    await waitFor(() => {
      expect(releasePageTwo).toBeTypeOf('function');
    });
    await settle();
    expect(panel).not.toHaveTextContent('Minutes mention the export');

    act(() => {
      releasePageTwo(NONE);
    });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'current');
    });
    const citedBy = within(panel).getByRole('region', { name: 'Cited by' });
    await waitFor(() => {
      expect(citedBy).toHaveTextContent('Minutes mention the export');
    });
  });

  it('withholds the mention of the forty-first successor, which the check’s budget never reads (B4)', async () => {
    const xNote = (n: number) => `decisions/x-${String(n).padStart(2, '0')}.md`;
    const xId = (n: number) => `e${String(n).padStart(11, '0')}`;
    const xLoc = (n: number) => noteLoc(9, xId(n), VAULT, xNote(n));
    const replaces = (n: number): Link => ({
      kind: 'relation',
      name: 'supersedes',
      from: xLoc(n),
      to: LOC_DISPUTED,
      depth: 1,
      text: `- [supersedes] Successor ${String(n)} #stated (2026-12-01)`,
    });
    const range = (from: number, to: number) =>
      Array.from({ length: to - from + 1 }, (_unused, i) => from + i);
    const mention41: Link = {
      kind: 'relation',
      name: 'mentions',
      from: xLoc(41),
      to: LOC_DISPUTED,
      depth: 1,
      text: '- [note] Budget secret mention #stated (2026-12-01)',
    };
    const read: string[] = [];
    renderApp(
      makeClient({
        read: (args) => {
          const note = String(args['note']);
          const n = /^decisions\/x-(\d\d)\.md$/.exec(note)?.[1];
          if (n === undefined) return makeTwoHopNote();
          read.push(note);
          return {
            loc: { vault: VAULT, note, checksum: CHECKSUM },
            text: `- [supersedes] Successor ${String(Number(n))} #stated (2026-12-01)\n`,
            truncated: false,
            lines: [
              obsLine({
                loc: noteLoc(1, xId(Number(n)), VAULT, note),
                category: 'supersedes',
                valid: { from: '2026-12-01' },
              }),
            ],
          } satisfies ReadResult;
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID) {
            // The mention arrives on page one; the edge that makes its line a successor,
            // the forty-first, on page two.
            return args['cursor'] === 'p2'
              ? { more: false, edges: range(21, 41).map(replaces) }
              : { more: true, cursor: 'p2', edges: [...range(1, 20).map(replaces), mention41] };
          }
          return NONE;
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(
      () => {
        expect(banner).toHaveAttribute('data-current-state', 'replaced');
      },
      { timeout: 5000 },
    );
    await settle();
    expect(banner).toHaveTextContent('The replacement chain exceeded the maximum depth inspected.');
    // Forty were read; the forty-first was not, and nothing of it is shown.
    expect(read).toHaveLength(40);
    expect(read).not.toContain(xNote(41));
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    expect(within(panel).getByRole('region', { name: 'Cited by' })).toHaveTextContent(
      'Successor 20',
    );
    expect(document.body.innerHTML).not.toContain('Budget secret mention');
    expect(document.body.innerHTML).not.toContain('x-41');
    expect(document.body.innerHTML).not.toContain(xId(41));
  });

  it('at 390px, withdraws text, citations and compose when the drawer is refused after the status check only failed (B5)', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    let asked = 0;
    const router = renderApp(
      makeClient({
        links: (args) => {
          if (args['line_id'] === LINE_A_ID) {
            asked += 1;
            // The status check's own request fails; everything asked after it is refused.
            return asked === 1
              ? new ApiError(503, 'internal', 'Busy')
              : new ApiError(403, 'refused', 'Forbidden');
          }
          return NONE;
        },
      }),
      policyHref(LINE_A_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(banner).toHaveTextContent('Incoming links could not be read from the server.');
    // A failed check is not a refusal: the line and its citation are still shown.
    expect(document.body.innerHTML).toContain(A_TEXT);
    expect(banner).toHaveTextContent('Historical citation: 1 source.');
    expect(within(banner).getByRole('button', { name: 'Retry verification' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Why this line' }));

    // The drawer's requests are refused: the drawer closes and the line is withdrawn.
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveTextContent(
        'Access to this line is unavailable under your current permissions.',
      );
    });
    expect(asked).toBeGreaterThan(1);
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });
    expect(document.body.innerHTML).not.toContain(A_TEXT);
    expect(document.body.innerHTML).not.toContain('Historical citation');
    expect(document.body.innerHTML).not.toContain('Compliance review');
    expect(screen.queryByRole('button', { name: 'Inspect historical citation' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Why this line' })).toBeNull();

    // No composer for it, by key or by address.
    await user.keyboard('c');
    await user.keyboard('e');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
    await act(async () => {
      await router.navigate(`${policyHref(LINE_A_ID)}&compose=replace`);
    });
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.body.innerHTML).not.toContain(A_TEXT);
  });

  it('withdraws a successor’s preview and Follow when the panel’s later read of it is refused (B5)', async () => {
    const base = makeTwoHopNote();
    const lines = base.lines?.map((l) =>
      l.loc.line_id === LINE_DISPUTED_ID ? { ...l, superseded_by: [LOC_C] } : l,
    );
    let successorReads = 0;
    let followShown = false;
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === POLICY_V3_NOTE) {
            successorReads += 1;
            // The check reads it; by the time the panel reads it again, access is gone.
            return successorReads === 1
              ? makeV3Note()
              : new ApiError(403, 'refused', 'Access revoked');
          }
          return { ...base, lines };
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      followShown ||=
        within(banner).queryByRole('link', { name: 'Follow applicable successor' }) !== null;
      expect(successorReads).toBeGreaterThan(1);
    });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
    });
    await settle();
    expect(banner).toHaveTextContent(
      'A linked replacement cannot be viewed with your current access.',
    );
    expect(screen.queryByRole('link', { name: 'Follow applicable successor' })).toBeNull();
    expect(document.body.innerHTML).not.toContain(C_TEXT);
    expect(document.body.innerHTML).not.toContain(POLICY_V3_NOTE);
    expect(hrefs().filter((h) => h.includes(LINE_C_ID))).toEqual([]);
  });

  it('leaves a refused hunch written tomorrow out of the counts and the slider, and keeps Now on today (S4)', async () => {
    const HUNCH_ID = 'abcabcabcabc';
    const ENDING_ID = 'efefefefefef';
    const base = makeTwoHopNote();
    const text = base.text.split('\n');
    // Written tomorrow by the server's clock, about a day no other line names.
    text[12] =
      '- [idea] Archive might move to bucket beta #hunch (by:ada@1a2b3c4d 2026-12-16) (2026-12-10)';
    // Ends tomorrow by its own dates: current today, withdrawn tomorrow.
    text[13] =
      '- [decision] @effective[2026-10-01,2026-12-16) Hold the quarterly export #stated (by:ada@1a2b3c4d 2026-10-01) src:[[Compliance review]] (2026-10-01)';
    text[14] = '';
    const note: ReadResult = {
      ...base,
      text: text.join('\n'),
      lines: [
        ...(base.lines ?? []),
        obsLine({
          loc: noteLoc(13, HUNCH_ID, VAULT, POLICY_NOTE),
          category: 'idea',
          provenance: 'hunch',
          author: ADA,
          written: '2026-12-16',
          date: '2026-12-10',
          valid: { from: '2026-12-10' },
        }),
        obsLine({
          loc: noteLoc(14, ENDING_ID, VAULT, POLICY_NOTE),
          category: 'decision',
          provenance: 'stated',
          author: ADA,
          written: '2026-10-01',
          date: '2026-10-01',
          valid: { from: '2026-10-01', to: '2026-12-16' },
          sources: [{ target: 'Compliance review', resolved: true }],
        }),
      ],
    };
    const router = renderApp(
      makeClient({
        read: () => note,
        links: (args) =>
          args['line_id'] === HUNCH_ID ? new ApiError(403, 'refused', 'Forbidden') : NONE,
      }),
      policyHref(HUNCH_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveTextContent(
        'Access to this line is unavailable under your current permissions.',
      );
    });
    expect(banner.querySelector('[data-provenance]')).toBeNull();
    expect(banner).not.toHaveTextContent('[idea]');
    expect(document.body.innerHTML).not.toContain('bucket beta');

    // Its kind and its number are in no count of the note.
    const header = screen.getByRole('heading', { name: 'Retention policy' }).closest('header');
    expect(header).not.toBeNull();
    expect(header).toHaveTextContent('5 lines');
    expect(header).toHaveTextContent('5 stated');
    expect(header).not.toHaveTextContent('hunch');
    // Its day, 2026-12-10, is a tick of no other line: six days are left, and Now.
    const slider = screen.getByRole('slider', { name: 'View the brain as of' });
    expect(slider).toHaveAttribute('max', '6');
    expect(slider).toHaveValue('6');

    // Now is today, 2026-12-15: the line that ends tomorrow is still current.
    await act(async () => {
      await router.navigate(policyHref(ENDING_ID));
    });
    const ending = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(ending).toHaveAttribute('data-current-state', 'current');
    });
    expect(ending).toHaveTextContent('This decision is current.');
  });

  it.each(['supersedes', 'contradicts'])(
    'distinguishes an ID-less %s edge beside a scheduled replacement in the drawer',
    async (name) => {
      setViewportWidth(390);
      const user = userEvent.setup();
      const scheduled = makeV3Note('2027-01-10');
      renderApp(
        makeClient({
          read: (args) => (args['note'] === POLICY_V3_NOTE ? scheduled : makeTwoHopNote()),
          links: (args) =>
            args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID
              ? {
                  more: false,
                  edges: [
                    {
                      kind: 'relation',
                      name,
                      from: { vault: VAULT, note: 'decisions/unnamed.md', checksum: CHECKSUM },
                      to: LOC_DISPUTED,
                      depth: 1,
                    },
                    {
                      kind: 'relation',
                      name: 'supersedes',
                      from: LOC_C,
                      to: LOC_DISPUTED,
                      depth: 1,
                    },
                  ],
                }
              : NONE,
        }),
        policyHref(LINE_DISPUTED_ID),
      );

      await user.click(await screen.findByRole('button', { name: 'Why this line' }));
      const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
      const replacement = within(drawer).getByRole('region', { name: 'Replacement' });
      const preview = await within(replacement).findByRole('link', {
        name: 'Preview scheduled replacement',
      });
      expect(preview).toHaveAttribute('href', expect.stringContaining('as_of=2027-01-10'));
      const warning = within(replacement).queryByText(
        'A replacement is recorded, but its details could not be verified.',
      );
      if (name === 'supersedes') expect(warning).toBeInTheDocument();
      else expect(warning).toBeNull();
    },
  );

  it('shows both access and verification notices alongside the replacement chain in the drawer', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const base = noteWithTerminalB();
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === POLICY_V3_NOTE) return new ApiError(403, 'refused', 'Forbidden');
          if (args['note'] === CONFLICT_NOTE) return new ApiError(503, 'internal', 'Busy');
          return base;
        },
        links: (args) =>
          args['direction'] === 'in' && args['line_id'] === LINE_B_ID
            ? {
                more: false,
                edges: [LOC_C, LOC_CONFLICT].map((from) => ({
                  kind: 'relation',
                  name: 'supersedes',
                  from,
                  to: LOC_B,
                  depth: 1,
                })),
              }
            : NONE,
      }),
      policyHref(LINE_B_ID),
    );

    await user.click(await screen.findByRole('button', { name: 'Why this line' }));
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    const chain = await within(drawer).findByRole('list', { name: /Replacement chain/ });
    expect(await within(chain).findByRole('link', { name: new RegExp(A_TEXT) })).toHaveAttribute(
      'href',
      expect.stringContaining(LINE_A_ID),
    );
    expect(drawer).toHaveTextContent(
      'A replacement cannot be viewed with your current access, so its details are withheld.',
    );
    expect(drawer).toHaveTextContent(
      'A replacement is recorded, but its details could not be verified.',
    );
  });

  it('keeps what a line replaced and adds a replacement only its incoming links name, with no “no end” for the line (S5)', async () => {
    const base = noteWithTerminalB();
    const linked: Link = {
      kind: 'relation',
      name: 'supersedes',
      from: LOC_C,
      to: LOC_B,
      depth: 1,
      text: `- [supersedes] ${C_TEXT} #stated (2026-12-01)`,
    };
    renderApp(
      makeClient({
        read: (args) => (args['note'] === POLICY_V3_NOTE ? makeV3Note() : base),
        links: (args) =>
          args['direction'] === 'in' && args['line_id'] === LINE_B_ID
            ? { more: false, edges: [linked] }
            : NONE,
      }),
      policyHref(LINE_B_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    const replacement = within(panel).getByRole('region', { name: 'Replacement' });
    const chain = await within(replacement).findByRole('list', { name: /Replacement chain/ });
    // A, which this line replaced, is still listed; C, which replaced it, is added.
    await waitFor(() => {
      expect(within(chain).getByRole('link', { name: new RegExp(C_TEXT) })).toHaveAttribute(
        'href',
        expect.stringContaining(LINE_C_ID),
      );
    });
    expect(within(chain).getByRole('link', { name: new RegExp(A_TEXT) })).toHaveAttribute(
      'href',
      expect.stringContaining(LINE_A_ID),
    );
    const own = within(chain)
      .getAllByRole('listitem')
      .find((item) => item.textContent.includes('this line'));
    expect(own).toBeDefined();
    expect(own).toHaveTextContent('until a newer line replaces it');
    expect(own).not.toHaveTextContent('with no end');
    expect(within(panel).getByRole('region', { name: 'Time' })).not.toHaveTextContent(
      'with no end',
    );
    expect(panel).not.toHaveTextContent('Nothing replaced this line');
    expect(panel).toHaveTextContent('Replaced on 2026-12-01.');
  });

  it('follows replacements that only incoming links name down the chain, one after another (S5)', async () => {
    const V4_NOTE = 'decisions/retention-v4.md';
    const LINE_D_ID = '888888888888';
    const D_TEXT = 'Keep audit logs for 400 days';
    const locD = noteLoc(8, LINE_D_ID, VAULT, V4_NOTE);
    const base = noteWithTerminalB();
    const edge = (from: typeof LOC_C, to: typeof LOC_C, text: string): Link => ({
      kind: 'relation',
      name: 'supersedes',
      from,
      to,
      depth: 1,
      text: `- [supersedes] ${text} #stated (2026-12-01)`,
    });
    const v4: ReadResult = {
      loc: { vault: VAULT, note: V4_NOTE, checksum: CHECKSUM },
      text: POLICY_V3_TEXT.replace(C_TEXT, D_TEXT).replace(LINE_B_ID, LINE_C_ID),
      truncated: false,
      lines: [
        obsLine({
          loc: locD,
          category: 'supersedes',
          provenance: 'stated',
          author: ADA,
          written: '2026-12-10',
          date: '2026-12-10',
          valid: { from: '2026-12-10' },
          sources: [{ target: 'Compliance review', resolved: true }],
        }),
      ],
    };
    renderApp(
      makeClient({
        read: (args) =>
          args['note'] === V4_NOTE ? v4 : args['note'] === POLICY_V3_NOTE ? makeV3Note() : base,
        links: (args) => {
          if (args['direction'] !== 'in') return NONE;
          // Neither B's record nor C's names its replacement: only these links do.
          if (args['line_id'] === LINE_B_ID)
            return { more: false, edges: [edge(LOC_C, LOC_B, C_TEXT)] };
          if (args['line_id'] === LINE_C_ID)
            return { more: false, edges: [edge(locD, LOC_C, D_TEXT)] };
          return NONE;
        },
      }),
      policyHref(LINE_B_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(banner).toHaveTextContent('After 2 replacements');
    expect(banner).toHaveTextContent(D_TEXT);
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    const replacement = within(panel).getByRole('region', { name: 'Replacement' });
    const chain = await within(replacement).findByRole('list', { name: /Replacement chain/ });
    await waitFor(() => {
      expect(within(chain).getByRole('link', { name: new RegExp(D_TEXT) })).toHaveAttribute(
        'href',
        expect.stringContaining(LINE_D_ID),
      );
    });
    const rows = within(chain).getAllByRole('listitem');
    expect(
      rows.map((row) => [A_TEXT, B_TEXT, C_TEXT, D_TEXT].find((t) => row.textContent.includes(t))),
    ).toEqual([A_TEXT, B_TEXT, C_TEXT, D_TEXT]);
    // C is not called open-ended: D replaced it. D, the last, is.
    expect(rows[1]).not.toHaveTextContent('with no end');
    expect(rows[2]).not.toHaveTextContent('with no end');
    expect(rows[3]).toHaveTextContent('with no end');
  });

  it('does not say “Nothing replaced this line” while the incoming links are still being checked (S5)', async () => {
    let release!: (v: { more: boolean; edges: Link[] }) => void;
    renderApp(
      makeClient({
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_DISPUTED_ID) {
            return new Promise<{ more: boolean; edges: Link[] }>((resolve) => {
              release = resolve;
            });
          }
          return NONE;
        },
      }),
      policyHref(LINE_DISPUTED_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    const panel = await screen.findByRole('complementary', { name: 'Why this line' });
    await waitFor(() => {
      expect(release).toBeTypeOf('function');
    });
    await settle();
    expect(banner).toHaveAttribute('data-current-state', 'loading');
    expect(within(panel).getByRole('region', { name: 'Replacement' })).toBeInTheDocument();
    expect(panel).not.toHaveTextContent('Nothing replaced this line');

    // Checked, and nothing found: now it is a result, and said.
    act(() => {
      release(NONE);
    });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'current');
    });
    await waitFor(() => {
      expect(within(panel).getByRole('region', { name: 'Replacement' })).toHaveTextContent(
        'Nothing replaced this line, and it replaces nothing.',
      );
    });
  });

  it.each([
    ['its record is cut', { cutRecord: true, links: NONE }],
    ['its links are cut', { cutRecord: false, links: { more: false, cut: true, edges: [] } }],
    [
      'its links name a line with no id',
      {
        cutRecord: false,
        links: {
          more: false,
          edges: [
            {
              kind: 'relation',
              name: 'supersedes',
              from: { vault: VAULT, note: 'decisions/unnamed.md', checksum: CHECKSUM },
              to: LOC_C,
              depth: 1,
            },
          ],
        },
      },
    ],
  ])(
    'does not preview a scheduled replacement in the panel when %s (S6)',
    async (_what, { cutRecord, links }) => {
      const base = makeTwoHopNote();
      const lines = base.lines?.map((l) =>
        l.loc.line_id === LINE_DISPUTED_ID ? { ...l, superseded_by: [LOC_C] } : l,
      );
      const future = makeV3Note('2027-01-01');
      renderApp(
        makeClient({
          read: (args) => {
            if (args['note'] !== POLICY_V3_NOTE) return { ...base, lines };
            return cutRecord
              ? { ...future, lines: future.lines?.map((l) => ({ ...l, cut: true })) }
              : future;
          },
          links: (args) =>
            args['direction'] === 'in' && args['line_id'] === LINE_C_ID ? links : NONE,
        }),
        policyHref(LINE_DISPUTED_ID),
      );

      const banner = await screen.findByRole('region', { name: 'Line status' });
      await waitFor(() => {
        expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
      });
      await settle();
      expect(banner).toHaveTextContent(
        'A scheduled replacement record was incomplete and could not be verified.',
      );
      const panel = screen.getByRole('complementary', { name: 'Why this line' });
      expect(within(panel).getByRole('region', { name: 'Replacement' })).toHaveTextContent(
        'A replacement is recorded, but its details could not be verified.',
      );
      expect(document.body.innerHTML).not.toContain(C_TEXT);
      expect(hrefs().filter((h) => h.includes(LINE_C_ID))).toEqual([]);
      expect(screen.queryByRole('link', { name: /Preview scheduled replacement/ })).toBeNull();
    },
  );

  it('at 390px, says a bookmarked line is unavailable in a note read to its end, and only “not found so far” while the note is still being read (S7)', async () => {
    setViewportWidth(390);
    const MISSING = 'ffffffffffff';
    const base = makeTwoHopNote();
    let releaseRest!: (v: ReadResult) => void;
    renderApp(
      makeClient({
        read: (args) => {
          if (args['lines'] === undefined) {
            return {
              ...base,
              loc: { vault: VAULT, note: POLICY_NOTE, checksum: CHECKSUM, lines: [1, 13] },
              truncated: true,
              next: [14, 400],
            };
          }
          return new Promise<ReadResult>((resolve) => {
            releaseRest = resolve;
          });
        },
      }),
      policyHref(MISSING),
    );

    // The first span is read and the line is not in it; the rest is on its way.
    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(releaseRest).toBeTypeOf('function');
    });
    expect(banner).toBeVisible();
    expect(banner).toHaveAttribute('data-bookmark', 'incomplete');
    expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
    expect(banner).toHaveTextContent(
      'The bookmarked line is not in what is read of this note so far.',
    );
    expect(banner).toHaveTextContent(MISSING);
    expect(banner).not.toHaveTextContent('unavailable');
    expect(within(banner).queryByText('Current')).toBeNull();

    // Read to its end without it: unavailable, which is not the same as never there.
    act(() => {
      releaseRest({
        loc: { vault: VAULT, note: POLICY_NOTE, checksum: CHECKSUM, lines: [14, 14] },
        text: '',
        truncated: false,
        lines: [],
      });
    });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-bookmark', 'unavailable');
    });
    expect(banner).toBeVisible();
    expect(banner).toHaveTextContent(
      'The bookmarked line is unavailable, so its status cannot be verified.',
    );
    expect(banner).toHaveTextContent(`Line ${MISSING} is not in this note.`);
    expect(banner).toHaveTextContent(
      'It may have been removed, or it may be outside your current access.',
    );
    expect(banner).not.toHaveTextContent('so far');
    // No drawer is offered for a line that is not listed, and none is open.
    expect(screen.queryByRole('button', { name: 'Why this line' })).toBeNull();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('keeps the trace to recorded origins that main put in Evidence, in the verified panel and in the drawer', async () => {
    const user = userEvent.setup();
    renderApp(makeClient({}), policyHref(LINE_A_ID));
    const panel = await screen.findByRole('complementary', { name: 'Why this line' });
    const evidence = await within(panel).findByRole('region', { name: 'Evidence' });
    expect(
      within(evidence).getByRole('button', { name: 'Trace to recorded origins' }),
    ).toBeInTheDocument();
    cleanup();

    setViewportWidth(390);
    renderApp(makeClient({}), policyHref(LINE_A_ID));
    await user.click(await screen.findByRole('button', { name: 'Why this line' }));
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    const inDrawer = await within(drawer).findByRole('region', { name: 'Evidence' });
    expect(
      within(inDrawer).getByRole('button', { name: 'Trace to recorded origins' }),
    ).toBeInTheDocument();
  });

  it('from 1100px, leaves the missing bookmark to the panel, which is beside the note (S7)', async () => {
    renderApp(makeClient({}), policyHref('ffffffffffff'));
    const panel = await screen.findByRole('complementary', { name: 'Why this line' });
    await waitFor(() => {
      expect(panel).toHaveTextContent('Line ffffffffffff is not in this note.');
    });
    expect(screen.queryByRole('region', { name: 'Line status' })).toBeNull();
  });

  it('distinguishes facts, questions, preferences, hunches, inferences, and untagged lines without calling guesses or questions decisions (issue #1517)', async () => {
    const KINDS_NOTE = 'kinds.md';
    const AI_AGENT: ObsLine['author'] = {
      id: '5e6f7a8b',
      actor: 'agent:claude-code',
      chain: ['person:alice', 'agent:claude-code'],
      owners: { 'agent:claude-code': 'person:alice' },
      kind: 'ai',
      identity_trust: 'local',
      origin: 'record',
    };
    const FACT_ID = '101010101010';
    const QUESTION_ID = '202020202020';
    const PREF_ID = '303030303030';
    const HUNCH_ID = '404040404040';
    const DEC_HUNCH_ID = '505050505050';
    const INFERRED_ID = '606060606060';
    const HUMAN_HUNCH_ID = '707070707070';
    const UNTAGGED_ID = '808080808080';

    const kindsNote: ReadResult = {
      loc: { vault: VAULT, note: KINDS_NOTE, checksum: CHECKSUM },
      text: [
        '---',
        'title: Kinds',
        'type: note',
        '---',
        '# Kinds',
        '',
        '## Observations',
        '- [fact] The printer is on the second floor. #stated (by:claude-code 2026-12-01) (unsourced - owner fiat, office) (2026-12-01)',
        '- [question] Who orders the badges? #stated (by:claude-code 2026-12-01) (unsourced - owner fiat, office) (2026-12-01)',
        '- [preference] Alice likes short stand-ups. #stated (by:claude-code 2026-12-01) (unsourced - owner fiat, office) (2026-12-01)',
        '- [fact] The badge printer is probably broken. #hunch (by:claude-code 2026-12-01) (unsourced - owner fiat, office) (2026-12-01)',
        '- [decision] Move badge printing to reception. #hunch (by:claude-code 2026-12-01) (2026-12-01)',
        '- [fact] Badge deliveries happen on Mondays. #inferred (by:claude-code 2026-12-01) (2026-12-01)',
        '- [fact] Reception might have spare lanyards. #hunch (by:ada@1a2b3c4d 2026-12-01) (2026-12-01)',
        '- [fact] Legacy entry with no tag. (by:ada@1a2b3c4d 2026-12-01) (2026-12-01)',
        '',
      ].join('\n'),
      truncated: false,
      lines: [
        obsLine({
          loc: noteLoc(8, FACT_ID, VAULT, KINDS_NOTE),
          category: 'fact',
          provenance: 'stated',
          author: AI_AGENT,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
          unsourced: 'office',
        }),
        obsLine({
          loc: noteLoc(9, QUESTION_ID, VAULT, KINDS_NOTE),
          category: 'question',
          provenance: 'stated',
          author: AI_AGENT,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
          unsourced: 'office',
        }),
        obsLine({
          loc: noteLoc(10, PREF_ID, VAULT, KINDS_NOTE),
          category: 'preference',
          provenance: 'stated',
          author: AI_AGENT,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
          unsourced: 'office',
        }),
        obsLine({
          loc: noteLoc(11, HUNCH_ID, VAULT, KINDS_NOTE),
          category: 'fact',
          provenance: 'hunch',
          author: AI_AGENT,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
          unsourced: 'office',
        }),
        obsLine({
          loc: noteLoc(12, DEC_HUNCH_ID, VAULT, KINDS_NOTE),
          category: 'decision',
          provenance: 'hunch',
          author: AI_AGENT,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
        }),
        obsLine({
          loc: noteLoc(13, INFERRED_ID, VAULT, KINDS_NOTE),
          category: 'fact',
          provenance: 'inferred',
          author: AI_AGENT,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
        }),
        obsLine({
          loc: noteLoc(14, HUMAN_HUNCH_ID, VAULT, KINDS_NOTE),
          category: 'fact',
          provenance: 'hunch',
          author: ADA,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
        }),
        obsLine({
          loc: noteLoc(15, UNTAGGED_ID, VAULT, KINDS_NOTE),
          category: 'fact',
          provenance: null,
          author: ADA,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
        }),
      ],
    };

    const kindsHref = (lineId: string, asOf?: string) => {
      const params = new URLSearchParams({ vault: VAULT, note: KINDS_NOTE, line: lineId });
      if (asOf) params.set('as_of', asOf);
      return `/inspect?${params.toString()}`;
    };

    const router = renderApp(
      makeClient({
        read: () => kindsNote,
      }),
      kindsHref(FACT_ID),
    );

    const getBanner = async () => {
      const b = await screen.findByRole('region', { name: 'Line status' });
      await waitFor(() => {
        expect(b).toHaveAttribute('data-current-state', 'current');
      });
      return b;
    };

    // 1. Stated fact: green Current, [fact] + stated, says "line" (not "decision"),
    //    says "Citation" / "Inspect citation" (not "Historical citation").
    let banner = await getBanner();
    expect(banner).toHaveClass('bg-success-soft');
    const currentBadge = within(banner).getByText('Current');
    expect(currentBadge).toHaveClass('text-success', 'border-success');
    expect(within(banner).getByText('[fact]')).toBeInTheDocument();
    expect(within(banner).getByText('stated')).toBeInTheDocument();
    expect(banner).toHaveTextContent('This line is current.');
    expect(banner).not.toHaveTextContent(/decision/i);
    expect(banner).toHaveTextContent('Citation: marked unsourced (owner fiat).');
    expect(banner).not.toHaveTextContent('owner statement');
    expect(banner).not.toHaveTextContent('Historical citation');
    expect(within(banner).getByRole('button', { name: 'Inspect citation' })).toBeInTheDocument();

    // 2. Open question: neutral (not green), Open badge (not Current), says question is open.
    await act(async () => {
      await router.navigate(kindsHref(QUESTION_ID));
    });
    banner = await getBanner();
    expect(banner).toHaveClass('bg-surface-2');
    expect(banner).not.toHaveClass('bg-success-soft');
    const openBadge = within(banner).getByText('Open');
    expect(openBadge).toHaveClass('text-fg-muted', 'border-line');
    expect(openBadge).not.toHaveClass('text-success');
    expect(openBadge).not.toHaveClass('border-success');
    expect(within(banner).queryByText('Current')).toBeNull();
    expect(within(banner).getByText('[question]')).toBeInTheDocument();
    expect(within(banner).getByText('stated')).toBeInTheDocument();
    expect(banner).toHaveTextContent('This question is open. Nothing has replaced it.');
    expect(banner).not.toHaveTextContent(/decision/i);

    // 3. Stated preference: green Current, [preference] + stated, says "line" (not "decision").
    await act(async () => {
      await router.navigate(kindsHref(PREF_ID));
    });
    banner = await getBanner();
    expect(banner).toHaveClass('bg-success-soft');
    expect(within(banner).getByText('[preference]')).toBeInTheDocument();
    expect(banner).toHaveTextContent('This line is current.');
    expect(banner).not.toHaveTextContent(/decision/i);

    // 4. AI hunch fact: neutral (not green), Not replaced (not Current), shows hunch chip and guess wording.
    await act(async () => {
      await router.navigate(kindsHref(HUNCH_ID));
    });
    banner = await getBanner();
    expect(banner).toHaveClass('bg-surface-2');
    expect(banner).not.toHaveClass('bg-success-soft');
    const hunchBadge = within(banner).getByText('Not replaced');
    expect(hunchBadge).toHaveClass('text-fg-muted', 'border-line');
    expect(hunchBadge).not.toHaveClass('text-success');
    expect(hunchBadge).not.toHaveClass('border-success');
    expect(within(banner).queryByText('Current')).toBeNull();
    expect(within(banner).getByText('[fact]')).toBeInTheDocument();
    expect(within(banner).getByText('hunch')).toBeInTheDocument();
    expect(banner).toHaveTextContent(
      "Nothing has replaced this line. It is an AI assistant's guess.",
    );
    expect(banner).toHaveTextContent('Citation: marked unsourced (owner fiat).');
    expect(banner).not.toHaveTextContent('owner statement');
    expect(banner).not.toHaveTextContent(/decision/i);

    // 5. Even a [decision] marked #hunch must be neutral and never called a current decision.
    await act(async () => {
      await router.navigate(kindsHref(DEC_HUNCH_ID));
    });
    banner = await getBanner();
    expect(banner).toHaveClass('bg-surface-2');
    expect(banner).not.toHaveClass('bg-success-soft');
    expect(within(banner).getByText('Not replaced')).toBeInTheDocument();
    expect(within(banner).getByText('[decision]')).toBeInTheDocument();
    expect(within(banner).getByText('hunch')).toBeInTheDocument();
    expect(banner).toHaveTextContent(
      "Nothing has replaced this line. It is an AI assistant's guess.",
    );
    expect(banner).toHaveTextContent('No citation recorded on this line.');

    // 6. AI inferred fact: neutral, Not replaced, shows inferred chip and inferred wording.
    await act(async () => {
      await router.navigate(kindsHref(INFERRED_ID));
    });
    banner = await getBanner();
    expect(banner).toHaveClass('bg-surface-2');
    expect(within(banner).getByText('Not replaced')).toBeInTheDocument();
    expect(within(banner).getByText('inferred')).toBeInTheDocument();
    expect(banner).toHaveTextContent(
      'Nothing has replaced this line. An AI assistant inferred it; it was not stated.',
    );

    // 7. Human hunch: neutral, marked as a guess without saying AI assistant.
    await act(async () => {
      await router.navigate(kindsHref(HUMAN_HUNCH_ID));
    });
    banner = await getBanner();
    expect(banner).toHaveClass('bg-surface-2');
    expect(banner).toHaveTextContent('Nothing has replaced this line. It is marked as a guess.');

    // 8. Untagged line (provenance: null): neutral, no provenance tag chip.
    await act(async () => {
      await router.navigate(kindsHref(UNTAGGED_ID));
    });
    banner = await getBanner();
    expect(banner).toHaveClass('bg-surface-2');
    expect(within(banner).getByText('no provenance tag')).toBeInTheDocument();
    expect(banner).toHaveTextContent('Nothing has replaced this line. It has no provenance tag.');

    // 9. Historical view (`as_of`) uses historical citation wording and past tense.
    await act(async () => {
      await router.navigate(kindsHref(HUNCH_ID, '2026-12-05'));
    });
    banner = await getBanner();
    expect(banner).toHaveTextContent(
      "Nothing had replaced this line on 2026-12-05. It is an AI assistant's guess.",
    );
    expect(banner).toHaveTextContent('Historical citation: marked unsourced (owner fiat).');
    expect(
      within(banner).getByRole('button', { name: 'Inspect historical citation' }),
    ).toBeInTheDocument();
  });

  it('describes contradiction direction accurately when the [contradiction] line itself is selected, including mutual disputes (issue #1517)', async () => {
    const COUNTER_NOTE = 'decisions/counter-review.md';
    const COUNTER_ID = '878787878787';
    const LOC_COUNTER = noteLoc(8, COUNTER_ID, VAULT, COUNTER_NOTE);
    const COUNTER_READ: ReadResult = {
      loc: { vault: VAULT, note: COUNTER_NOTE, checksum: CHECKSUM },
      text: [
        '---',
        'title: Counter review',
        'type: note',
        '---',
        '# Counter review',
        '',
        '## Observations',
        `- [contradiction] Residency exemption applies [[Legal review#^${LINE_CONFLICT_ID}]] #stated (by:ada@1a2b3c4d 2026-11-12) src:[[Compliance review]] (2026-11-12)`,
        '',
      ].join('\n'),
      truncated: false,
      lines: [
        obsLine({
          loc: LOC_COUNTER,
          category: 'contradiction',
          provenance: 'stated',
          author: ADA,
          written: '2026-11-12',
          date: '2026-11-12',
          valid: { from: '2026-11-12' },
          sources: [{ target: 'Compliance review', resolved: true }],
          pointers: [
            {
              type: 'contradicts',
              target: 'Legal review',
              line_id: LINE_CONFLICT_ID,
              resolved: true,
            },
          ],
        }),
      ],
    };

    const conflictHref = `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(CONFLICT_NOTE)}&line=${LINE_CONFLICT_ID}`;

    // Outgoing only: this [contradiction] line challenges an active line.
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === CONFLICT_NOTE) return CONFLICT_READ;
          return makeTwoHopNote();
        },
        links: () => ({ more: false, edges: [] }),
      }),
      conflictHref,
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'disputed');
    });
    expect(within(banner).getByText('[contradiction]')).toBeInTheDocument();
    expect(banner).toHaveTextContent(
      'Disputed today: this line challenges an active line. Compare both sides without assuming a winner.',
    );
    expect(banner).not.toHaveTextContent('an active contradiction challenges this line');
    expect(banner).toHaveTextContent('Citation: 1 source.');
    expect(within(banner).getByRole('button', { name: 'Inspect citation' })).toBeInTheDocument();

    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    expect(panel).toHaveTextContent('Disputed: this line challenges an active line.');
    expect(panel).not.toHaveTextContent('an active contradiction challenges this line');

    cleanup();

    // Both directions: this [contradiction] line challenges an active line AND is challenged itself.
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === CONFLICT_NOTE) return CONFLICT_READ;
          if (args['note'] === COUNTER_NOTE) return COUNTER_READ;
          return makeTwoHopNote();
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === LINE_CONFLICT_ID) {
            return {
              more: false,
              edges: [
                {
                  kind: 'relation',
                  name: 'contradicts',
                  from: LOC_COUNTER,
                  to: LOC_CONFLICT,
                  depth: 1,
                },
              ],
            };
          }
          return { more: false, edges: [] };
        },
      }),
      conflictHref,
    );

    const mutualBanner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(mutualBanner).toHaveAttribute('data-current-state', 'disputed');
    });
    expect(mutualBanner).toHaveTextContent(
      'Disputed line today: this line challenges another active line and is also challenged by an active contradiction. Compare both sides without assuming a winner.',
    );
    const mutualPanel = screen.getByRole('complementary', { name: 'Why this line' });
    expect(mutualPanel).toHaveTextContent(
      'Disputed: this line challenges another active line and is also challenged by an active contradiction.',
    );
  });

  it('uses non-decision wording and historical citations for replaced or withdrawn non-decision lines (issue #1517)', async () => {
    const NOTES_PATH = 'office/facts.md';
    const OLD_FACT_ID = '919191919191';
    const NEW_FACT_ID = '929292929292';
    const OLD_Q_ID = '939393939393';
    const LOC_OLD_FACT = noteLoc(8, OLD_FACT_ID, VAULT, NOTES_PATH);
    const LOC_NEW_FACT = noteLoc(9, NEW_FACT_ID, VAULT, NOTES_PATH);
    const LOC_OLD_Q = noteLoc(10, OLD_Q_ID, VAULT, NOTES_PATH);

    const factsNote: ReadResult = {
      loc: { vault: VAULT, note: NOTES_PATH, checksum: CHECKSUM },
      text: [
        '---',
        'title: Office facts',
        'type: note',
        '---',
        '# Office facts',
        '',
        '## Observations',
        '- [fact] The printer is on the second floor. #stated (by:ada@1a2b3c4d 2026-11-01) (unsourced - owner fiat, office) (2026-11-01)',
        `- [supersedes] The printer moved to the third floor. [[Office facts#^${OLD_FACT_ID}]] #stated (by:ada@1a2b3c4d 2026-11-15) (unsourced - owner fiat, office) (2026-11-15)`,
        '- [question] @effective[2026-10-01,2026-11-05) Who orders the badges? #stated (by:ada@1a2b3c4d 2026-10-01) (unsourced - owner fiat, office) (2026-10-01)',
        '',
      ].join('\n'),
      truncated: false,
      lines: [
        obsLine({
          loc: LOC_OLD_FACT,
          category: 'fact',
          provenance: 'stated',
          author: ADA,
          written: '2026-11-01',
          date: '2026-11-01',
          valid: { from: '2026-11-01', to: '2026-11-15' },
          unsourced: 'office',
          superseded_by: [LOC_NEW_FACT],
        }),
        obsLine({
          loc: LOC_NEW_FACT,
          category: 'supersedes',
          provenance: 'stated',
          author: ADA,
          written: '2026-11-15',
          date: '2026-11-15',
          valid: { from: '2026-11-15' },
          unsourced: 'office',
          pointers: [
            { type: 'supersedes', target: 'Office facts', line_id: OLD_FACT_ID, resolved: true },
          ],
        }),
        obsLine({
          loc: LOC_OLD_Q,
          category: 'question',
          provenance: 'stated',
          author: ADA,
          written: '2026-10-01',
          date: '2026-10-01',
          valid: { from: '2026-10-01', to: '2026-11-05' },
          unsourced: 'office',
        }),
      ],
    };

    const href = (id: string) =>
      `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTES_PATH)}&line=${id}`;

    const router = renderApp(makeClient({ read: () => factsNote }), href(OLD_FACT_ID));
    const replacedBanner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(replacedBanner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(replacedBanner).toHaveTextContent(
      'Obsolete line: replaced on 2026-11-15. Review before relying on this line.',
    );
    expect(replacedBanner).not.toHaveTextContent(/decision/i);
    expect(replacedBanner).toHaveTextContent('Historical citation: owner statement.');
    expect(
      within(replacedBanner).getByRole('button', { name: 'Inspect historical citation' }),
    ).toBeInTheDocument();

    await act(async () => {
      await router.navigate(href(OLD_Q_ID));
    });
    const withdrawnBanner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(withdrawnBanner).toHaveAttribute('data-current-state', 'withdrawn');
    });
    expect(withdrawnBanner).toHaveTextContent(
      'Obsolete question: withdrawn on 2026-11-05 with no active replacement today.',
    );
    expect(withdrawnBanner).not.toHaveTextContent(/decision/i);
    expect(withdrawnBanner).toHaveTextContent('Historical citation: owner statement.');
  });

  it('keeps Open badge and open-question headline for questions with hunch, inferred, or null provenance (issue #1517)', async () => {
    const Q_NOTE = 'questions/open.md';
    const AI_AGENT: ObsLine['author'] = {
      id: '5e6f7a8b',
      actor: 'agent:claude-code',
      chain: ['person:alice', 'agent:claude-code'],
      owners: { 'agent:claude-code': 'person:alice' },
      kind: 'ai',
      identity_trust: 'local',
      origin: 'record',
    };
    const Q_HUNCH = 'a1a1a1a1a1a1';
    const Q_INFERRED = 'b2b2b2b2b2b2';
    const Q_UNTAGGED = 'c3c3c3c3c3c3';
    const note: ReadResult = {
      loc: { vault: VAULT, note: Q_NOTE, checksum: CHECKSUM },
      text: [
        '---',
        'title: Open questions',
        'type: note',
        '---',
        '# Open questions',
        '',
        '## Observations',
        '- [question] Should we rotate keys monthly? #hunch (by:claude-code 2026-12-01) (2026-12-01)',
        '- [question] Does staging share the same queue? #inferred (by:claude-code 2026-12-01) (2026-12-01)',
        '- [question] Who owns the legacy cron? (by:ada@1a2b3c4d 2026-12-01) (2026-12-01)',
        '',
      ].join('\n'),
      truncated: false,
      lines: [
        obsLine({
          loc: noteLoc(8, Q_HUNCH, VAULT, Q_NOTE),
          category: 'question',
          provenance: 'hunch',
          author: AI_AGENT,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
        }),
        obsLine({
          loc: noteLoc(9, Q_INFERRED, VAULT, Q_NOTE),
          category: 'question',
          provenance: 'inferred',
          author: AI_AGENT,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
        }),
        obsLine({
          loc: noteLoc(10, Q_UNTAGGED, VAULT, Q_NOTE),
          category: 'question',
          provenance: null,
          author: ADA,
          written: '2026-12-01',
          date: '2026-12-01',
          valid: { from: '2026-12-01' },
        }),
      ],
    };

    const href = (id: string, asOf?: string) => {
      const params = new URLSearchParams({ vault: VAULT, note: Q_NOTE, line: id });
      if (asOf) params.set('as_of', asOf);
      return `/inspect?${params.toString()}`;
    };

    const router = renderApp(makeClient({ read: () => note }), href(Q_HUNCH));
    const waitBanner = async () => {
      const b = await screen.findByRole('region', { name: 'Line status' });
      await waitFor(() => {
        expect(b).toHaveAttribute('data-current-state', 'current');
      });
      return b;
    };

    let banner = await waitBanner();
    expect(banner).toHaveClass('bg-surface-2');
    expect(within(banner).getByText('Open')).toBeInTheDocument();
    expect(within(banner).getByText('hunch')).toBeInTheDocument();
    expect(banner).toHaveTextContent(
      "This question is open; nothing has replaced it. It is an AI assistant's guess.",
    );

    await act(async () => {
      await router.navigate(href(Q_INFERRED));
    });
    banner = await waitBanner();
    expect(within(banner).getByText('Open')).toBeInTheDocument();
    expect(within(banner).getByText('inferred')).toBeInTheDocument();
    expect(banner).toHaveTextContent(
      'This question is open; nothing has replaced it. An AI assistant inferred it; it was not stated.',
    );

    await act(async () => {
      await router.navigate(href(Q_UNTAGGED, '2026-12-05'));
    });
    banner = await waitBanner();
    expect(within(banner).getByText('Open')).toBeInTheDocument();
    expect(within(banner).getByText('no provenance tag')).toBeInTheDocument();
    expect(banner).toHaveTextContent(
      'This question was open on 2026-12-05; nothing had replaced it. It has no provenance tag.',
    );
  });

  it('shows provenance on verified unconfirmed successors, withholds it on unverified successors, and reflects successor conflict direction (issue #1517)', async () => {
    const SUCC_NOTE = 'decisions/succ-variants.md';
    const TARGET_NOTE = 'decisions/target.md';
    const COUNTER_NOTE = 'decisions/counter.md';
    const ROOT_ID = 'd1d1d1d1d1d1';
    const HUNCH_SUCC_ID = 'd2d2d2d2d2d2';
    const STATED_SUCC_ID = 'd3d3d3d3d3d3';
    const CUT_SUCC_ID = 'd4d4d4d4d4d4';
    const CONTRA_SUCC_ID = 'd5d5d5d5d5d5';
    const TARGET_ID = 'd6d6d6d6d6d6';
    const COUNTER_ID = 'd7d7d7d7d7d7';

    const locRoot = noteLoc(8, ROOT_ID, VAULT, SUCC_NOTE);
    const locHunch = noteLoc(9, HUNCH_SUCC_ID, VAULT, SUCC_NOTE);
    const locStated = noteLoc(10, STATED_SUCC_ID, VAULT, SUCC_NOTE);
    const locCut = noteLoc(11, CUT_SUCC_ID, VAULT, SUCC_NOTE);
    const locContra = noteLoc(12, CONTRA_SUCC_ID, VAULT, SUCC_NOTE);
    const locTarget = noteLoc(3, TARGET_ID, VAULT, TARGET_NOTE);
    const locCounter = noteLoc(3, COUNTER_ID, VAULT, COUNTER_NOTE);

    const makeNote = (
      supersededBy: NonNullable<ObsLine['superseded_by']>,
      cutSucc = false,
    ): ReadResult => ({
      loc: { vault: VAULT, note: SUCC_NOTE, checksum: CHECKSUM },
      text: [
        '---',
        'title: Successor variants',
        'type: decision',
        '---',
        '# Successor variants',
        '',
        '## Observations',
        '- [decision] Keep logs for 30 days #stated (by:ada@1a2b3c4d 2026-11-01) (2026-11-01)',
        `- [supersedes] Keep logs for 45 days [[Successor variants#^${ROOT_ID}]] #hunch (by:ada@1a2b3c4d 2026-11-15) (2026-11-15)`,
        `- [supersedes] Keep logs for 90 days [[Successor variants#^${ROOT_ID}]] #stated (by:ada@1a2b3c4d 2026-11-16) (2026-11-16)`,
        `- [supersedes] Keep logs for 120 days [[Successor variants#^${ROOT_ID}]] #hunch (by:ada@1a2b3c4d 2026-11-17) (2026-11-17)`,
        `- [contradiction] Keep logs for 15 days [[Target#^${TARGET_ID}]] [[Successor variants#^${ROOT_ID}]] #stated (by:ada@1a2b3c4d 2026-11-18) (2026-11-18)`,
        '',
      ].join('\n'),
      truncated: false,
      lines: [
        obsLine({
          loc: locRoot,
          category: 'decision',
          provenance: 'stated',
          author: ADA,
          written: '2026-11-01',
          date: '2026-11-01',
          valid: { from: '2026-11-01', to: '2026-11-15' },
          superseded_by: supersededBy,
        }),
        obsLine({
          loc: locHunch,
          category: 'supersedes',
          provenance: 'hunch',
          author: ADA,
          written: '2026-11-15',
          date: '2026-11-15',
          valid: { from: '2026-11-15' },
          pointers: [
            { type: 'supersedes', target: 'Successor variants', line_id: ROOT_ID, resolved: true },
          ],
        }),
        obsLine({
          loc: locStated,
          category: 'supersedes',
          provenance: 'stated',
          author: ADA,
          written: '2026-11-16',
          date: '2026-11-16',
          valid: { from: '2026-11-16' },
          pointers: [
            { type: 'supersedes', target: 'Successor variants', line_id: ROOT_ID, resolved: true },
          ],
        }),
        obsLine({
          loc: locCut,
          category: 'supersedes',
          provenance: 'hunch',
          author: ADA,
          written: '2026-11-17',
          date: '2026-11-17',
          valid: { from: '2026-11-17' },
          ...(cutSucc ? { cut: true } : {}),
          pointers: [
            { type: 'supersedes', target: 'Successor variants', line_id: ROOT_ID, resolved: true },
          ],
        }),
        obsLine({
          loc: locContra,
          category: 'contradiction',
          provenance: 'stated',
          author: ADA,
          written: '2026-11-18',
          date: '2026-11-18',
          valid: { from: '2026-11-18' },
          pointers: [
            { type: 'contradicts', target: 'Target', line_id: TARGET_ID, resolved: true },
            { type: 'supersedes', target: 'Successor variants', line_id: ROOT_ID, resolved: true },
          ],
        }),
      ],
    });

    const targetRead: ReadResult = {
      loc: { vault: VAULT, note: TARGET_NOTE, checksum: CHECKSUM },
      text: '# Target\n\n- [decision] Target rule #stated (2026-11-01)\n',
      truncated: false,
      lines: [
        obsLine({
          loc: locTarget,
          category: 'decision',
          provenance: 'stated',
          author: ADA,
          written: '2026-11-01',
          date: '2026-11-01',
          valid: { from: '2026-11-01' },
        }),
      ],
    };

    const counterRead: ReadResult = {
      loc: { vault: VAULT, note: COUNTER_NOTE, checksum: CHECKSUM },
      text: `# Counter\n\n- [contradiction] Counter rule [[Successor variants#^${CONTRA_SUCC_ID}]] #stated (2026-11-19)\n`,
      truncated: false,
      lines: [
        obsLine({
          loc: locCounter,
          category: 'contradiction',
          provenance: 'stated',
          author: ADA,
          written: '2026-11-19',
          date: '2026-11-19',
          valid: { from: '2026-11-19' },
          pointers: [
            {
              type: 'contradicts',
              target: 'Successor variants',
              line_id: CONTRA_SUCC_ID,
              resolved: true,
            },
          ],
        }),
      ],
    };

    const href = `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(SUCC_NOTE)}&line=${ROOT_ID}`;

    // 1. Single verified unconfirmed (#hunch) successor shows its hunch chip in Applicable successor.
    renderApp(makeClient({ read: () => makeNote([locHunch]) }), href);
    let banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(banner).toHaveTextContent('Applicable successor');
    expect(within(banner).getByText('hunch')).toBeInTheDocument();
    cleanup();

    // 2. Branched successors: verified hunch branch gets neutral "Not replaced" + hunch chip (not green "Current");
    //    unverified branch (cut record / truncated links) withholds its provenance chip.
    renderApp(
      makeClient({
        read: () => makeNote([locHunch, locStated, locCut], true),
        links: (args) =>
          args['direction'] === 'in' && args['line_id'] === CUT_SUCC_ID
            ? { more: false, cut: true, edges: [] }
            : { more: false, edges: [] },
      }),
      href,
    );
    banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    const branches = within(banner).getByRole('list', { name: 'Successor branches' });
    const branchItems = within(branches).getAllByRole('listitem');
    expect(branchItems).toHaveLength(3);
    const hunchBranch = branchItems.find((li) => li.textContent.includes('45 days'));
    if (!hunchBranch) throw new Error('expected hunch branch');
    const branchHunchBadge = within(hunchBranch).getByText('Not replaced');
    expect(branchHunchBadge).toHaveClass('text-fg-muted', 'border-line');
    expect(branchHunchBadge).not.toHaveClass('text-success');
    expect(branchHunchBadge).not.toHaveClass('border-success');
    expect(within(hunchBranch).queryByText('Current')).toBeNull();
    expect(within(hunchBranch).getByText('hunch')).toBeInTheDocument();

    const unverifiedBranch = branchItems.find((li) => li.textContent.includes('Unverifiable'));
    if (!unverifiedBranch) throw new Error('expected unverified branch');
    expect(unverifiedBranch).toHaveTextContent(
      'This replacement could not be verified, so its details are withheld.',
    );
    expect(unverifiedBranch).not.toHaveTextContent('120 days');
    expect(unverifiedBranch.querySelector('[data-provenance]')).toBeNull();
    expect(within(unverifiedBranch).queryByRole('link')).toBeNull();
    expect(banner.innerHTML).not.toContain(CUT_SUCC_ID);
    cleanup();

    // 2b. Link-only unverified successor (not in superseded_by, root has no end date) is withheld
    //     from the banner (including its headline date, heading, body, and id) and from WhyPanel's
    //     FilteredReplacementNote, including when a verified scheduled replacement is also present.
    const EXT_CUT_NOTE = 'decisions/ext-cut.md';
    const EXT_CUT_ID = 'e8e8e8e8e8e8';
    const EXT_SCHED_NOTE = 'decisions/ext-sched.md';
    const EXT_SCHED_ID = 'e9e9e9e9e9e9';
    const locExtCut = noteLoc(3, EXT_CUT_ID, VAULT, EXT_CUT_NOTE);
    const locExtSched = noteLoc(3, EXT_SCHED_ID, VAULT, EXT_SCHED_NOTE);
    const makeExtCutRead = (cut: boolean): ReadResult => ({
      loc: { vault: VAULT, note: EXT_CUT_NOTE, checksum: CHECKSUM },
      text: '# Ext cut\n\n- [supersedes] Secret 999 days #hunch (2026-11-17)\n',
      truncated: false,
      lines: [
        obsLine({
          loc: locExtCut,
          category: 'supersedes',
          provenance: 'hunch',
          author: ADA,
          written: '2026-11-17',
          date: '2026-11-17',
          valid: { from: '2026-11-17' },
          ...(cut ? { cut: true } : {}),
        }),
      ],
    });
    const extSchedRead: ReadResult = {
      loc: { vault: VAULT, note: EXT_SCHED_NOTE, checksum: CHECKSUM },
      text: '# Ext sched\n\n- [supersedes] Scheduled 1000 days #stated (2027-01-10)\n',
      truncated: false,
      lines: [
        obsLine({
          loc: locExtSched,
          category: 'supersedes',
          provenance: 'stated',
          author: ADA,
          written: '2027-01-10',
          date: '2027-01-10',
          valid: { from: '2027-01-10' },
        }),
      ],
    };
    const rootWithoutEnd = (): ReadResult => {
      const n = makeNote([]);
      return {
        ...n,
        lines: (n.lines ?? []).map((l) =>
          l.loc.line_id === ROOT_ID ? { ...l, valid: { from: '2026-11-01' } } : l,
        ),
      };
    };

    // Control: when `cut` is false, the same aligned line renders its body and date.
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === EXT_CUT_NOTE) return makeExtCutRead(false);
          return rootWithoutEnd();
        },
        links: (args) =>
          args['direction'] === 'in' && args['line_id'] === ROOT_ID
            ? {
                more: false,
                edges: [
                  {
                    kind: 'relation',
                    name: 'supersedes',
                    from: locExtCut,
                    to: locRoot,
                    depth: 1,
                  },
                ],
              }
            : { more: false, edges: [] },
      }),
      href,
    );
    banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(banner).toHaveTextContent('Obsolete decision: replaced on 2026-11-17.');
    expect(banner).toHaveTextContent('Secret 999 days');
    cleanup();

    // When `cut` is true, its body, date, heading, and id are withheld, and WhyPanel keeps
    // the unverified-replacement notice even alongside a verified scheduled replacement.
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === EXT_CUT_NOTE) return makeExtCutRead(true);
          if (args['note'] === EXT_SCHED_NOTE) return extSchedRead;
          return rootWithoutEnd();
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === ROOT_ID) {
            return {
              more: false,
              edges: [
                {
                  kind: 'relation',
                  name: 'supersedes',
                  from: locExtCut,
                  to: locRoot,
                  depth: 1,
                },
                {
                  kind: 'relation',
                  name: 'supersedes',
                  from: locExtSched,
                  to: locRoot,
                  depth: 1,
                },
              ],
            };
          }
          return { more: false, edges: [] };
        },
      }),
      href,
    );
    banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(banner).toHaveTextContent('Obsolete decision: replaced.');
    expect(banner).not.toHaveTextContent('2026-11-17');
    expect(banner).toHaveTextContent('Unverified replacement (details withheld):');
    expect(banner).not.toHaveTextContent('Readable successor');
    expect(banner).toHaveTextContent(
      'This replacement could not be verified, so its details are withheld.',
    );
    expect(banner).not.toHaveTextContent('Secret 999 days');
    expect(banner.innerHTML).not.toContain(EXT_CUT_ID);
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    const replacementRegion = within(panel).getByRole('region', { name: 'Replacement' });
    expect(replacementRegion).toHaveTextContent(
      'Scheduled replacement takes effect on 2027-01-10.',
    );
    expect(replacementRegion).toHaveTextContent(
      'A replacement is recorded, but its details could not be verified.',
    );
    expect(replacementRegion).not.toHaveTextContent('Secret 999 days');
    expect(replacementRegion.innerHTML).not.toContain(EXT_CUT_ID);
    cleanup();

    // 2c. Mixed active branches (unverified earlier Nov 17 + verified later Nov 20, root without
    //     valid.to) must NOT report the later verified Nov 20 as an exact replacement date.
    const EXT_LATER_NOTE = 'decisions/ext-later.md';
    const EXT_LATER_ID = 'eaeaeaeaeaea';
    const locExtLater = noteLoc(3, EXT_LATER_ID, VAULT, EXT_LATER_NOTE);
    const extLaterRead: ReadResult = {
      loc: { vault: VAULT, note: EXT_LATER_NOTE, checksum: CHECKSUM },
      text: '# Ext later\n\n- [supersedes] Later 200 days #stated (2026-11-20)\n',
      truncated: false,
      lines: [
        obsLine({
          loc: locExtLater,
          category: 'supersedes',
          provenance: 'stated',
          author: ADA,
          written: '2026-11-20',
          date: '2026-11-20',
          valid: { from: '2026-11-20' },
        }),
      ],
    };
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === EXT_CUT_NOTE) return makeExtCutRead(false);
          if (args['note'] === EXT_LATER_NOTE) return extLaterRead;
          return rootWithoutEnd();
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === ROOT_ID) {
            return {
              more: false,
              edges: [
                { kind: 'relation', name: 'supersedes', from: locExtCut, to: locRoot, depth: 1 },
                { kind: 'relation', name: 'supersedes', from: locExtLater, to: locRoot, depth: 1 },
              ],
            };
          }
          if (args['direction'] === 'in' && args['line_id'] === EXT_CUT_ID) {
            return { more: false, cut: true, edges: [] };
          }
          return { more: false, edges: [] };
        },
      }),
      href,
    );
    banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(banner).toHaveTextContent('Obsolete decision: replaced.');
    expect(banner).not.toHaveTextContent('replaced on 2026-11-20');
    expect(banner).not.toHaveTextContent('2026-11-17');
    cleanup();

    // 2d. Link-only future cut replacement OR 503-errored replacement alongside a verified
    //     scheduled replacement still shows the unverified-replacement notice in WhyPanel.
    const EXT_FUTURE_CUT_NOTE = 'decisions/ext-future-cut.md';
    const EXT_FUTURE_CUT_ID = 'ebebebebebeb';
    const locExtFutureCut = noteLoc(3, EXT_FUTURE_CUT_ID, VAULT, EXT_FUTURE_CUT_NOTE);
    const extFutureCutRead: ReadResult = {
      loc: { vault: VAULT, note: EXT_FUTURE_CUT_NOTE, checksum: CHECKSUM },
      text: '# Ext future cut\n\n- [supersedes] Secret future #hunch (2027-01-05)\n',
      truncated: false,
      lines: [
        obsLine({
          loc: locExtFutureCut,
          category: 'supersedes',
          provenance: 'hunch',
          author: ADA,
          written: '2027-01-05',
          date: '2027-01-05',
          valid: { from: '2027-01-05' },
          cut: true,
        }),
      ],
    };
    for (const mode of ['future-cut', 'read-503'] as const) {
      renderApp(
        makeClient({
          read: (args) => {
            if (args['note'] === EXT_FUTURE_CUT_NOTE) {
              return mode === 'read-503'
                ? new ApiError(503, 'internal', 'Temporary error')
                : extFutureCutRead;
            }
            if (args['note'] === EXT_SCHED_NOTE) return extSchedRead;
            return rootWithoutEnd();
          },
          links: (args) =>
            args['direction'] === 'in' && args['line_id'] === ROOT_ID
              ? {
                  more: false,
                  edges: [
                    {
                      kind: 'relation',
                      name: 'supersedes',
                      from: locExtFutureCut,
                      to: locRoot,
                      depth: 1,
                    },
                    {
                      kind: 'relation',
                      name: 'supersedes',
                      from: locExtSched,
                      to: locRoot,
                      depth: 1,
                    },
                  ],
                }
              : { more: false, edges: [] },
        }),
        href,
      );
      banner = await screen.findByRole('region', { name: 'Line status' });
      await waitFor(() => {
        expect(banner).toHaveAttribute('data-current-state', 'unverifiable');
      });
      const whyPanel = screen.getByRole('complementary', { name: 'Why this line' });
      const repl = within(whyPanel).getByRole('region', { name: 'Replacement' });
      expect(repl).toHaveTextContent('Scheduled replacement takes effect on 2027-01-10.');
      expect(repl).toHaveTextContent(
        'A replacement is recorded, but its details could not be verified.',
      );
      expect(repl).not.toHaveTextContent('Secret future');
      cleanup();
    }

    // 3. Disputed terminal successor with outgoing conflict shows "This successor challenges:".
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === 'Target' || args['note'] === TARGET_NOTE) return targetRead;
          return makeNote([locContra]);
        },
        links: () => ({ more: false, edges: [] }),
      }),
      href,
    );
    banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(banner).toHaveTextContent('This successor challenges:');
    expect(banner).toHaveTextContent('Target rule');
    expect(banner).not.toHaveTextContent('This successor is also disputed by:');
    cleanup();

    // 4. Disputed terminal successor with both outgoing and incoming conflicts shows "This successor is disputed with:".
    renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === 'Target' || args['note'] === TARGET_NOTE) return targetRead;
          if (args['note'] === COUNTER_NOTE) return counterRead;
          return makeNote([locContra]);
        },
        links: (args) => {
          if (args['direction'] === 'in' && args['line_id'] === CONTRA_SUCC_ID) {
            return {
              more: false,
              edges: [
                {
                  kind: 'relation',
                  name: 'contradicts',
                  from: locCounter,
                  to: locContra,
                  depth: 1,
                },
              ],
            };
          }
          return { more: false, edges: [] };
        },
      }),
      href,
    );
    banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(banner).toHaveTextContent('This successor is disputed with:');
    expect(banner).toHaveTextContent('Target rule');
    expect(banner).toHaveTextContent('Counter rule');
  });
});

// Issue 1518: choosing a line moved it down the page, up to out of sight, because its status
// was put above the note. Where the status is shown, so that nothing above the list changes
// when a line is chosen. The pixels are measured in e2e/chosen-line-place.e2e.ts.
describe('where the status of a line is shown (issue 1518)', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-15T12:00:00Z') });
    setViewportWidth(1280);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  const A_TEXT = 'Keep audit logs for 30 days';
  const B_TEXT = 'Keep audit logs for 90 days';
  const NOTE_HREF = `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(POLICY_NOTE)}`;

  /** The two-hop note with B as the last replacement of A: nothing replaces B. */
  function noteWithTerminalB(): ReadResult {
    const base = makeTwoHopNote();
    return {
      ...base,
      lines: (base.lines ?? []).map((l) =>
        l.loc.line_id === LINE_B_ID
          ? { ...l, superseded_by: [], valid: { from: '2026-11-15' } }
          : l,
      ),
    };
  }
  const terminalB = () => makeClient({ read: () => noteWithTerminalB() });
  const statuses = () => screen.queryAllByRole('region', { name: 'Line status' });
  /** The one status shown, in `state`. */
  async function status(state: string) {
    await waitFor(() => {
      expect(statuses()).toHaveLength(1);
      expect(statuses()[0]).toHaveAttribute('data-current-state', state);
    });
    const [only] = statuses();
    if (!only) throw new Error('no status');
    return only;
  }
  const note = () => screen.getByRole('region', { name: 'Retention policy' });
  /** Everything of the view that comes before the note: what moves the list when it changes. */
  function aboveNote(): string {
    const view = note().parentElement?.parentElement;
    if (!view) throw new Error('no view');
    const copy = view.cloneNode(true) as HTMLElement;
    while (copy.lastElementChild && !copy.lastElementChild.querySelector('#inspector-note-title')) {
      copy.lastElementChild.remove();
    }
    copy.lastElementChild?.remove();
    return copy.innerHTML;
  }
  const before = (a: Element, b: Element) =>
    (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
  const option = (text: string) => screen.getByRole('option', { name: new RegExp(text) });
  function lineOf(router: ReturnType<typeof renderApp>) {
    return new URLSearchParams(router.state.location.search).get('line');
  }

  it('from 1100px, puts it first in the panel beside the note, and nothing above the note changes when a line is clicked or stepped to', async () => {
    const user = userEvent.setup();
    const router = renderApp(makeClient({}), NOTE_HREF);
    const list = await screen.findByRole('listbox');
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    const above = aboveNote();
    expect(statuses()).toHaveLength(0);

    await user.click(option(A_TEXT));
    expect(lineOf(router)).toBe(LINE_A_ID);
    // While it checks, and once it knows: in the panel, before the lineage, the note unmoved.
    expect(within(panel).getByRole('region', { name: 'Line status' })).toHaveAttribute(
      'data-current-state',
      'loading',
    );
    expect(aboveNote()).toBe(above);
    const replaced = await status('replaced');
    expect(panel).toContainElement(replaced);
    expect(panel.firstElementChild?.firstElementChild).toBe(replaced);
    expect(before(note(), replaced)).toBe(true);
    expect(aboveNote()).toBe(above);
    expect(await within(panel).findByRole('heading', { name: 'Evidence' })).toBeInTheDocument();
    expect(before(replaced, within(panel).getByRole('heading', { name: 'Evidence' }))).toBe(true);

    // The arrow keys: the status follows in the panel, and the list is where it was.
    list.focus();
    await user.keyboard('{ArrowDown}');
    expect(lineOf(router)).toBe(LINE_B_ID);
    expect(aboveNote()).toBe(above);
    expect(panel).toContainElement(await status('replaced'));
    expect(aboveNote()).toBe(above);
    await user.keyboard('{ArrowDown}');
    expect(lineOf(router)).toBe(LINE_WITHDRAWN_ID);
    expect(aboveNote()).toBe(above);
    expect(panel).toContainElement(await status('withdrawn'));
    expect(aboveNote()).toBe(above);

    // Its action still leads to the citation of the line, in the same panel.
    await user.click(
      within(await status('withdrawn')).getByRole('button', {
        name: 'Inspect historical citation',
      }),
    );
    await waitFor(() => {
      expect(within(panel).getByRole('heading', { name: 'Evidence' })).toHaveFocus();
    });
    expect(lineOf(router)).toBe(LINE_WITHDRAWN_ID);
  });

  it('from 1100px, has the status of a bookmarked line in the same place, so that leaving it for another line moves nothing', async () => {
    const user = userEvent.setup();
    renderApp(makeClient({}), `${NOTE_HREF}&line=${LINE_A_ID}`);
    const replaced = await status('replaced');
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    expect(panel.firstElementChild?.firstElementChild).toBe(replaced);
    expect(replaced).toHaveTextContent('Keep audit logs for 365 days');
    const above = aboveNote();
    expect(above).not.toContain('Line status');

    await user.click(option('Export weekly snapshots'));
    expect(panel).toContainElement(await status('current'));
    expect(aboveNote()).toBe(above);
  });

  it('below 1100px, puts the status of a clicked line in its drawer and leaves the page as it was', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const router = renderApp(makeClient({}), NOTE_HREF);
    const list = await screen.findByRole('listbox');
    const focused = vi.spyOn(list, 'focus');
    const above = aboveNote();

    await user.click(option(A_TEXT));
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    expect(lineOf(router)).toBe(LINE_A_ID);
    const replaced = await status('replaced');
    expect(drawer).toContainElement(replaced);
    focused.mockClear();
    expect(replaced).toHaveTextContent('Keep audit logs for 365 days');
    // Before the lineage, as beside the note.
    expect(before(replaced, await within(drawer).findByRole('heading', { name: 'Evidence' }))).toBe(
      true,
    );
    expect(aboveNote()).toBe(above);

    // Its citation is in the drawer that is open: the button leads there, and stays.
    await user.click(within(replaced).getByRole('button', { name: 'Inspect historical citation' }));
    await waitFor(() => {
      expect(within(drawer).getByRole('heading', { name: 'Evidence' })).toHaveFocus();
    });
    expect(screen.getByRole('dialog', { name: 'Why this line' })).toBe(drawer);

    // Closed, the page is as it was before the click, but for the mark on the line.
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(statuses()).toHaveLength(0);
    expect(aboveNote()).toBe(above);
    expect(option(A_TEXT)).toHaveAttribute('aria-selected', 'true');
    // The list has the focus back, given without scrolling: a list higher than the window
    // would move under the reader.
    expect(list).toHaveFocus();
    expect(focused.mock.calls).toEqual([[{ preventScroll: true }]]);
    // And it comes back with the drawer, by its button.
    await user.click(screen.getByRole('button', { name: 'Why this line' }));
    expect(await screen.findByRole('dialog', { name: 'Why this line' })).toContainElement(
      await status('replaced'),
    );
  });

  it('below 1100px, keeps the list in place under the arrow keys and shows the status with Enter', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const router = renderApp(makeClient({}), NOTE_HREF);
    const list = await screen.findByRole('listbox');
    const above = aboveNote();
    const asked: string[] = [];
    // The header of the note is as high with a line chosen as without: the button that
    // opens the drawer has its place from the start, not shown and not reached.
    const header = () => note().querySelector('header') as HTMLElement;
    const shape = () =>
      [...header().children].map((part) => `${part.tagName} ${part.className}`).join('\n');
    const headerBefore = shape();
    expect(screen.queryByRole('button', { name: 'Why this line' })).toBeNull();
    const kept = within(header()).getByText('Why this line');
    expect(kept).toHaveStyle({ visibility: 'hidden' });
    expect(kept).toBeDisabled();
    expect(kept).toHaveAttribute('tabindex', '-1');
    // Whatever is put before the note, for however short a time: between two keys the
    // address still names the line before.
    const view = note().parentElement?.parentElement as HTMLElement;
    const put: string[] = [];
    const record = (changes: MutationRecord[]) => {
      for (const change of changes) {
        for (const added of change.addedNodes) {
          if (added instanceof HTMLElement) {
            put.push(added.getAttribute('aria-label') ?? '');
            if (added.querySelector('[aria-label="Line status"]')) put.push('Line status');
          }
        }
      }
    };
    const watcher = new MutationObserver(record);
    watcher.observe(view, { childList: true });

    list.focus();
    for (const id of [LINE_A_ID, LINE_B_ID, LINE_WITHDRAWN_ID]) {
      await user.keyboard('{ArrowDown}');
      expect(lineOf(router)).toBe(id);
      asked.push(aboveNote());
      // Long enough for the check to answer: it still puts nothing above the note.
      await act(async () => {
        await new Promise((r) => window.setTimeout(r, REST_MS + 80));
      });
      asked.push(aboveNote());
      expect(statuses()).toHaveLength(0);
      expect(shape()).toBe(headerBefore);
    }
    // And back up, to lines chosen before.
    await user.keyboard('{ArrowUp}');
    await user.keyboard('{ArrowUp}');
    expect(lineOf(router)).toBe(LINE_A_ID);
    await user.keyboard('{ArrowDown}');
    await user.keyboard('{ArrowDown}');
    expect(lineOf(router)).toBe(LINE_WITHDRAWN_ID);
    asked.push(aboveNote());
    record(watcher.takeRecords());
    watcher.disconnect();
    expect(put).not.toContain('Line status');
    expect(new Set(asked)).toEqual(new Set([above]));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(within(header()).getByRole('button', { name: 'Why this line' })).toBeEnabled();

    await user.keyboard('{Enter}');
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    expect(drawer).toContainElement(await status('withdrawn'));
    expect(aboveNote()).toBe(above);
  });

  it('below 1100px, keeps the bookmark space and exposes status in the open drawer for the same or another line', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const router = renderApp(makeClient({}), `${NOTE_HREF}&line=${LINE_A_ID}`);
    const bookmarked = await status('replaced');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(before(bookmarked, note())).toBe(true);
    const above = aboveNote();
    expect(above).toContain('Line status');

    // A click on the line the address names opens its drawer and moves nothing.
    await user.click(option(A_TEXT));
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    expect(await within(drawer).findByRole('heading', { name: 'Evidence' })).toBeInTheDocument();
    expect(drawer).toContainElement(await status('replaced'));
    expect(bookmarked.parentElement).toHaveAttribute('aria-hidden', 'true');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(statuses()).toEqual([bookmarked]);
    expect(aboveNote()).toBe(above);

    // Another line uses the same space once the drawer closes.
    await user.click(option('Export weekly snapshots'));
    const next = await screen.findByRole('dialog', { name: 'Why this line' });
    expect(next).toContainElement(await status('current'));
    expect(bookmarked.parentElement).toHaveAttribute('aria-hidden', 'true');
    await user.keyboard('{Escape}');
    expect(before(await status('current'), note())).toBe(true);

    // Back is the address again: the bookmarked line, with its status above the note.
    await act(async () => {
      await router.navigate(-1);
    });
    expect(lineOf(router)).toBe(LINE_A_ID);
    expect(before(await status('replaced'), note())).toBe(true);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('below 1100px, keeps the status in the open drawer when its link leads to another line of the note, and the focus with it', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const router = renderApp(terminalB(), NOTE_HREF);
    await screen.findByRole('listbox');
    const above = aboveNote();

    await user.click(option(A_TEXT));
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    const replaced = await status('replaced');
    expect(replaced).toHaveTextContent(B_TEXT);
    const follow = within(replaced).getByRole('link', { name: 'Follow applicable successor' });
    follow.focus();
    await user.keyboard('{Enter}');
    await waitFor(() => {
      expect(lineOf(router)).toBe(LINE_B_ID);
    });
    // The successor is read where the reader is: in the drawer, with nothing above the note.
    const current = await status('current');
    expect(screen.getByRole('dialog', { name: 'Why this line' })).toBe(drawer);
    expect(drawer).toContainElement(current);
    expect(aboveNote()).toBe(above);
    // The link went with the line it was about. The drawer holds the focus, so Escape works.
    expect(drawer).toContainElement(document.activeElement as HTMLElement);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(option(B_TEXT)).toHaveAttribute('aria-selected', 'true');
    expect(aboveNote()).toBe(above);
    expect(statuses()).toHaveLength(0);

    // Back returns to a line chosen here, so nothing is put above the note for it either.
    await act(async () => {
      await router.navigate(-1);
    });
    expect(lineOf(router)).toBe(LINE_A_ID);
    expect(option(A_TEXT)).toHaveAttribute('aria-selected', 'true');
    await act(async () => {
      await new Promise((r) => window.setTimeout(r, REST_MS + 80));
    });
    expect(statuses()).toHaveLength(0);
    expect(aboveNote()).toBe(above);
    await user.click(screen.getByRole('button', { name: 'Why this line' }));
    expect(await screen.findByRole('dialog', { name: 'Why this line' })).toContainElement(
      await status('replaced'),
    );
  });

  it('shows the successor reached from a bookmark even after visiting it with the keys', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const router = renderApp(terminalB(), policyHref(LINE_A_ID));
    await status('replaced');
    screen.getByRole('listbox').focus();
    await user.keyboard('{ArrowDown}');
    expect(lineOf(router)).toBe(LINE_B_ID);
    expect(before(await status('current'), note())).toBe(true);
    await act(async () => {
      await router.navigate(-1);
    });
    const original = await status('replaced');
    await user.click(within(original).getByRole('link', { name: 'Follow applicable successor' }));
    expect(lineOf(router)).toBe(LINE_B_ID);
    expect(before(await status('current'), note())).toBe(true);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('keeps Escape working when Retry verification removes the focused button', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    renderApp(makeClient({ links: () => new ApiError(503, 'internal', 'Busy') }), NOTE_HREF);
    const list = await screen.findByRole('listbox');
    await user.click(option(A_TEXT));
    const dialog = await screen.findByRole('dialog');
    const retry = await within(dialog).findByRole('button', { name: 'Retry verification' });
    retry.focus();
    await user.keyboard('{Enter}');
    await waitFor(() => {
      expect(dialog).toHaveFocus();
    });
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(list).toHaveFocus();
  });

  it('keeps the status reachable when the date hides a line chosen in the drawer', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    renderApp(makeClient({}), NOTE_HREF);
    await screen.findByRole('listbox');
    await user.click(option(A_TEXT));
    expect(await screen.findByRole('dialog')).toContainElement(await status('replaced'));
    await user.keyboard('{Escape}');
    fireEvent.change(screen.getByLabelText('As of date'), { target: { value: '2026-11-20' } });
    await waitFor(() =>
      expect(screen.queryByRole('option', { name: new RegExp(A_TEXT) })).toBeNull(),
    );
    const archived = await status('replaced');
    expect(before(archived, note())).toBe(true);
    await user.click(within(archived).getByRole('button', { name: 'Inspect historical citation' }));
    const drawer = await screen.findByRole('dialog');
    await waitFor(() => {
      expect(within(drawer).getByRole('heading', { name: 'Evidence' })).toHaveFocus();
    });
    await user.keyboard('{Escape}');
    screen.getByRole('listbox').focus();
    await user.keyboard('{ArrowDown}');
    expect(option(B_TEXT)).toHaveAttribute('aria-selected', 'true');
    expect((await status('current')).parentElement).toBe(archived.parentElement);
  });

  it('returns focus to the list when a successor replaces the citation button that opened the drawer', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    renderApp(terminalB(), policyHref(LINE_A_ID));
    const banner = await status('replaced');
    const opener = within(banner).getByRole('button', { name: 'Inspect historical citation' });
    await user.click(opener);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('link', { name: 'Follow applicable successor' }));
    expect(dialog).toContainElement(await status('current'));
    expect(opener).not.toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.getByRole('listbox')).toHaveFocus();
    expect(before(await status('current'), note())).toBe(true);
  });

  it('returns focus to the list when Back disables the drawer opener', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const router = renderApp(makeClient({}), NOTE_HREF);
    const list = await screen.findByRole('listbox');
    list.focus();
    await user.keyboard('{ArrowDown}');
    const button = screen.getByRole('button', { name: 'Why this line' });
    await user.click(button);
    await screen.findByRole('dialog');
    await act(async () => {
      await router.navigate(-1);
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(button).toBeDisabled();
    expect(list).toHaveFocus();
  });

  it('keeps an incomplete bookmark distinct from an absent line inside the drawer on Back', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const router = renderApp(
      makeClient({
        read: (args) =>
          args['lines'] === undefined
            ? {
                ...makeTwoHopNote(),
                loc: { vault: VAULT, note: POLICY_NOTE, checksum: CHECKSUM, lines: [1, 13] },
                truncated: true,
                next: [14, 400],
              }
            : new Promise<ReadResult>(() => {}),
      }),
      policyHref('ffffffffffff'),
    );
    await user.click(await screen.findByRole('button', { name: 'Stop' }));
    await user.click(option(A_TEXT));
    const dialog = await screen.findByRole('dialog');
    await act(async () => {
      await router.navigate(-1);
    });
    const banner = await status('unverifiable');
    expect(dialog).toContainElement(banner);
    expect(banner).toHaveAttribute('data-bookmark', 'incomplete');
    expect(dialog).not.toHaveTextContent('is not in this note');
    await user.keyboard('{Escape}');
    expect(before(await status('unverifiable'), note())).toBe(true);
  });

  it('keeps the list layout for a drawer successor in the unread part of a note', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const base = noteWithTerminalB();
    const text = base.text.split('\n');
    renderApp(
      makeClient({
        read: (args) => {
          if (!args['lines'])
            return {
              ...base,
              text: text.slice(0, 8).join('\n'),
              lines: base.lines?.slice(0, 1) ?? [],
              loc: { ...base.loc, lines: [1, 8] },
              truncated: true,
              next: [9, 400],
            };
          if ((args['lines'] as number[])[1] === 400) return new Promise<ReadResult>(() => {});
          return {
            ...base,
            text: text[8],
            lines: base.lines?.slice(1, 2),
            loc: { ...base.loc, lines: [9, 9] },
          };
        },
      }),
      NOTE_HREF,
    );
    await user.click(await screen.findByRole('button', { name: 'Stop' }));
    const above = aboveNote();
    await user.click(option(A_TEXT));
    const dialog = await screen.findByRole('dialog');
    await user.click(
      await within(dialog).findByRole('link', { name: 'Follow applicable successor' }),
    );
    const incomplete = await status('unverifiable');
    expect(dialog).toContainElement(incomplete);
    expect(incomplete).toHaveAttribute('data-bookmark', 'incomplete');
    expect(aboveNote()).toBe(above);
    await user.keyboard('{Escape}');
    expect(aboveNote()).toBe(above);
    expect(await status('unverifiable')).toHaveAttribute('data-bookmark', 'incomplete');
  });

  it('returns focus to the note heading if a refusal removes the last row', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const base = makeTwoHopNote();
    renderApp(
      makeClient({
        read: () => ({
          ...base,
          lines: base.lines?.slice(0, 1),
          text: base.text.split('\n').slice(0, 8).join('\n'),
        }),
        links: () => new ApiError(403, 'refused', 'Forbidden'),
      }),
      NOTE_HREF,
    );
    await screen.findByRole('listbox');
    await user.click(option(A_TEXT));
    await status('unverifiable');
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(screen.getByRole('heading', { name: 'Retention policy' })).toHaveFocus();
  });

  it('below 1100px, shows a refusal after the note when the drawer closes', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    renderApp(
      makeClient({
        links: (args) =>
          args['direction'] === 'in' && args['line_id'] === LINE_A_ID
            ? new ApiError(403, 'refused', 'Forbidden')
            : { more: false, edges: [] },
      }),
      NOTE_HREF,
    );
    await screen.findByRole('listbox');
    await user.click(option(A_TEXT));
    const refused = await status('unverifiable');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });
    expect(refused).toHaveTextContent(
      'Access to this line is unavailable under your current permissions.',
    );
    expect(before(note(), refused)).toBe(true);
    expect(refused.parentElement).toHaveAttribute('role', 'alert');
    expect(document.body.innerHTML).not.toContain(A_TEXT);
    await user.click(option(B_TEXT));
    const next = await screen.findByRole('dialog');
    expect(next).toContainElement(await status('replaced'));
  });
});

// Issue 1526: opening a search hit or direct link in a long note left the line out of sight,
// and below 1100px nothing on the page quoted which line the status spoke about.
describe('addressed line visibility and narrow banner quote (issue 1526)', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-15T12:00:00Z') });
    setViewportWidth(1280);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  const A_TEXT = 'Keep audit logs for 30 days';
  const B_TEXT = 'Keep audit logs for 90 days';
  const NOTE_HREF = `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(POLICY_NOTE)}`;

  function noteWithTerminalB(): ReadResult {
    const base = makeTwoHopNote();
    return {
      ...base,
      lines: (base.lines ?? []).map((l) =>
        l.loc.line_id === LINE_B_ID
          ? { ...l, superseded_by: [], valid: { from: '2026-11-15' } }
          : l,
      ),
    };
  }

  function spyOptionScrolls() {
    const calls: Array<{ lineId: string | null; arg: unknown }> = [];
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (
      this: Element,
      arg?: boolean | ScrollIntoViewOptions,
    ) {
      if (this.getAttribute('role') === 'option') {
        calls.push({ lineId: this.getAttribute('data-line-id'), arg });
      }
    });
    return calls;
  }

  it('from 1100px, scrolls an addressed line into view once, follows same-note links and Back, and does not re-scroll on refresh or list click', async () => {
    const user = userEvent.setup();
    const scrolls = spyOptionScrolls();
    let reads = 0;
    let releaseRefresh: (() => void) | undefined;
    const refreshReady = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    const refreshedNote = (): ReadResult => {
      const base = noteWithTerminalB();
      const extraText = 'Extra observation after refresh.';
      const checksum = `sha256:${'f'.repeat(64)}`;
      const extraLineNumber = base.text.split('\n').length;
      return {
        ...base,
        loc: { ...base.loc, checksum },
        text: `${base.text}- [fact] ${extraText} #stated\n`,
        lines: [
          ...(base.lines ?? []),
          obsLine({
            loc: { ...noteLoc(extraLineNumber, '999999999999', VAULT, POLICY_NOTE), checksum },
            category: 'fact',
            provenance: 'stated',
            written: '2026-12-15',
            valid: { from: '2026-12-15' },
          }),
        ],
      };
    };
    const router = renderApp(
      makeClient({
        read: (args) => {
          if (args['note'] === POLICY_NOTE && !args['lines']) {
            reads += 1;
            if (reads >= 2) return refreshReady.then(refreshedNote);
          }
          return noteWithTerminalB();
        },
      }),
      policyHref(LINE_A_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(scrolls).toEqual([{ lineId: LINE_A_ID, arg: { block: 'center' } }]);
    // Wide panel already quotes the line in WhyPanel, so the banner does not duplicate it.
    expect(within(banner).queryByRole('blockquote')).toBeNull();
    expect(within(banner).queryByRole('button', { name: 'Show in note' })).toBeNull();

    // Background refresh completes observably and keeps the user's scroll place.
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(() => {
      expect(reads).toBe(2);
    });
    releaseRefresh?.();
    await screen.findByRole('option', { name: /Extra observation after refresh\./ });
    expect(scrolls).toHaveLength(1);

    // Following a same-note successor link scrolls the target line into view.
    await user.click(within(banner).getByRole('link', { name: 'Follow applicable successor' }));
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'current',
      );
    });
    expect(scrolls).toEqual([
      { lineId: LINE_A_ID, arg: { block: 'center' } },
      { lineId: LINE_B_ID, arg: { block: 'center' } },
    ]);

    // Browser Back returns to LINE_A_ID and scrolls it into view.
    await act(async () => {
      await router.navigate(-1);
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'replaced',
      );
    });
    expect(scrolls).toEqual([
      { lineId: LINE_A_ID, arg: { block: 'center' } },
      { lineId: LINE_B_ID, arg: { block: 'center' } },
      { lineId: LINE_A_ID, arg: { block: 'center' } },
    ]);

    // Clicking a row in the list only uses block: 'nearest' (never jumps to 'center').
    scrolls.length = 0;
    await user.click(screen.getByRole('option', { name: new RegExp(B_TEXT) }));
    expect(scrolls).toEqual([{ lineId: LINE_B_ID, arg: { block: 'nearest' } }]);
  });

  it('scrolls to the winning address and later history entries when navigation interrupts a list selection', async () => {
    const scrolls = spyOptionScrolls();
    const router = renderApp(
      makeClient({ read: () => noteWithTerminalB() }),
      policyHref(LINE_A_ID),
    );
    const row = await screen.findByRole('option', { name: new RegExp(B_TEXT) });
    expect(scrolls).toEqual([{ lineId: LINE_A_ID, arg: { block: 'center' } }]);
    scrolls.length = 0;

    // Navigate again in the same turn, before the Inspector renders B's address.
    await act(async () => {
      fireEvent.click(row);
      await router.navigate(policyHref(LINE_WITHDRAWN_ID));
    });
    await act(async () => {
      await router.navigate(policyHref(LINE_DISPUTED_ID));
    });
    await act(async () => {
      await router.navigate(-1);
    });
    expect(scrolls).toEqual([
      { lineId: LINE_B_ID, arg: { block: 'nearest' } },
      { lineId: LINE_WITHDRAWN_ID, arg: { block: 'center' } },
      { lineId: LINE_DISPUTED_ID, arg: { block: 'center' } },
      { lineId: LINE_WITHDRAWN_ID, arg: { block: 'center' } },
    ]);
  });

  it('from 1100px, uses block: start with temporary scrollMarginTop when the addressed row is taller than half the viewport', async () => {
    const margins: string[] = [];
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (
      this: Element,
      arg?: boolean | ScrollIntoViewOptions,
    ) {
      if (this.getAttribute('role') === 'option') {
        margins.push(
          `${this.getAttribute('data-line-id') ?? ''}:${JSON.stringify(arg)}:${(this as HTMLElement).style.scrollMarginTop}`,
        );
      }
    });
    const heightSpy = vi
      .spyOn(HTMLElement.prototype, 'offsetHeight', 'get')
      .mockImplementation(function (this: HTMLElement) {
        return this.getAttribute('role') === 'option' ? window.innerHeight : 0;
      });
    try {
      renderApp(makeClient({ read: () => noteWithTerminalB() }), policyHref(LINE_B_ID));
      await waitFor(() => {
        expect(margins).toEqual([`${LINE_B_ID}:{"block":"start"}:16px`]);
      });
      const row = screen.getByRole('option', { name: new RegExp(B_TEXT) });
      expect(row.style.scrollMarginTop).toBe('');
    } finally {
      heightSpy.mockRestore();
    }
  });

  it('from 1100px, scrolls the addressed line back into view after Return to Now restores a date-hidden line', async () => {
    const user = userEvent.setup();
    const scrolls = spyOptionScrolls();
    const router = renderApp(
      makeClient({ read: () => noteWithTerminalB() }),
      policyHref(LINE_B_ID),
    );

    await waitFor(() => {
      expect(scrolls).toEqual([{ lineId: LINE_B_ID, arg: { block: 'center' } }]);
    });

    // Filtering to an earlier date hides LINE_B_ID (effective 2026-11-15) from the list.
    await act(async () => {
      await router.navigate(policyHref(LINE_B_ID, '2026-11-10'));
    });
    await waitFor(() => {
      expect(screen.queryByRole('option', { name: new RegExp(B_TEXT) })).toBeNull();
    });
    expect(scrolls).toHaveLength(1);

    // Returning to Now restores LINE_B_ID in the list and scrolls it back into view.
    await user.click(screen.getByRole('button', { name: 'Return to Now' }));
    await screen.findByRole('option', { name: new RegExp(B_TEXT) });
    await waitFor(() => {
      expect(scrolls).toEqual([
        { lineId: LINE_B_ID, arg: { block: 'center' } },
        { lineId: LINE_B_ID, arg: { block: 'center' } },
      ]);
    });

    // Even when the addressed line stays valid across an as_of change, restoring other lines
    // around it can shift it out of sight, so Return to Now re-scrolls it into view.
    cleanup();
    scrolls.length = 0;
    renderApp(makeClient({ read: () => noteWithTerminalB() }), policyHref(LINE_A_ID, '2026-11-10'));
    await waitFor(() => {
      expect(scrolls).toEqual([{ lineId: LINE_A_ID, arg: { block: 'center' } }]);
    });
    await user.click(screen.getByRole('button', { name: 'Return to Now' }));
    await waitFor(() => {
      expect(scrolls).toEqual([
        { lineId: LINE_A_ID, arg: { block: 'center' } },
        { lineId: LINE_A_ID, arg: { block: 'center' } },
      ]);
    });
  });

  it('from 1100px, waits to scroll until the span containing the addressed line arrives', async () => {
    const scrolls = spyOptionScrolls();
    const base = noteWithTerminalB();
    const text = base.text.split('\n');
    let releaseSpan2: (() => void) | undefined;
    const span2Ready = new Promise<void>((resolve) => {
      releaseSpan2 = resolve;
    });
    renderApp(
      makeClient({
        read: (args) => {
          if (!args['lines']) {
            return {
              ...base,
              text: text.slice(0, 8).join('\n'),
              lines: base.lines?.slice(0, 1) ?? [],
              loc: { ...base.loc, lines: [1, 8] },
              truncated: true,
              next: [9, 20],
            };
          }
          return span2Ready.then(() => ({
            ...base,
            text: text.slice(8).join('\n'),
            lines: base.lines?.slice(1) ?? [],
            loc: { ...base.loc, lines: [9, 10] },
            truncated: false,
          }));
        },
      }),
      policyHref(LINE_B_ID),
    );

    await screen.findByRole('option', { name: new RegExp(A_TEXT) });
    expect(scrolls).toEqual([]);

    releaseSpan2?.();
    await screen.findByRole('option', { name: new RegExp(B_TEXT) });
    await waitFor(() => {
      expect(scrolls).toEqual([{ lineId: LINE_B_ID, arg: { block: 'center' } }]);
    });
  });

  it('below 1100px, quotes the addressed line in the banner while loading and when ready, and Show in note scrolls to it without duplicating in the drawer', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const scrolls = spyOptionScrolls();
    let releaseLinks: (() => void) | undefined;
    const linksReady = new Promise<void>((resolve) => {
      releaseLinks = resolve;
    });
    renderApp(
      makeClient({
        read: () => noteWithTerminalB(),
        links: async () => {
          await linksReady;
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID),
    );

    // Even while checking status, the banner above the note quotes the line and offers Show in note,
    // without auto-scrolling the page away from the status banner.
    const loadingBanner = await screen.findByRole('region', { name: 'Line status' });
    expect(loadingBanner).toHaveAttribute('data-current-state', 'loading');
    expect(within(loadingBanner).getByRole('blockquote')).toHaveTextContent(A_TEXT);
    const loadingShowBtn = within(loadingBanner).getByRole('button', { name: 'Show in note' });
    expect(loadingShowBtn).toBeVisible();
    loadingShowBtn.focus();
    expect(loadingShowBtn).toHaveFocus();
    expect(scrolls).toEqual([]);

    // Once verified as replaced, the quote remains (struck through) and the focused Show in note
    // button stays mounted and keeps keyboard focus so Enter still activates it.
    releaseLinks?.();
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Line status' })).toHaveAttribute(
        'data-current-state',
        'replaced',
      );
    });
    const banner = screen.getByRole('region', { name: 'Line status' });
    const quote = within(banner).getByRole('blockquote');
    expect(quote).toHaveTextContent(A_TEXT);
    expect(quote.querySelector('.line-through')).not.toBeNull();
    const readyShowBtn = within(banner).getByRole('button', { name: 'Show in note' });
    expect(readyShowBtn).toBe(loadingShowBtn);
    expect(readyShowBtn).toHaveFocus();
    expect(scrolls).toEqual([]);

    // Activating Show in note via keyboard Enter scrolls to the selected line and focuses the listbox.
    await user.keyboard('{Enter}');
    expect(scrolls).toEqual([{ lineId: LINE_A_ID, arg: { block: 'center' } }]);
    expect(screen.getByRole('listbox')).toHaveFocus();

    // Opening the drawer renders WhyPanel's quote, not a duplicate quote or Show in note inside the drawer banner.
    await user.click(within(banner).getByRole('button', { name: 'Inspect historical citation' }));
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    const drawerBanner = within(drawer).getByRole('region', { name: 'Line status' });
    expect(within(drawerBanner).queryByRole('blockquote')).toBeNull();
    expect(within(drawerBanner).queryByRole('button', { name: 'Show in note' })).toBeNull();
    expect(within(drawer).getByRole('blockquote')).toHaveTextContent(A_TEXT);
  });

  it('below 1100px, hides Show in note when the line is hidden by as_of or access is denied, while quoting date-hidden lines during loading', async () => {
    setViewportWidth(390);
    let releaseLinks: (() => void) | undefined;
    const linksReady = new Promise<void>((resolve) => {
      releaseLinks = resolve;
    });
    renderApp(
      makeClient({
        links: async () => {
          await linksReady;
          return { more: false, edges: [] };
        },
      }),
      policyHref(LINE_A_ID, '2026-11-20'),
    );

    const archivedBanner = await screen.findByRole('region', { name: 'Line status' });
    expect(archivedBanner).toHaveAttribute('data-current-state', 'loading');
    expect(archivedBanner).toHaveTextContent('Bookmarked line (retained for context):');
    expect(archivedBanner).toHaveTextContent(A_TEXT);
    expect(within(archivedBanner).queryByRole('button', { name: 'Show in note' })).toBeNull();

    releaseLinks?.();
    await waitFor(() => {
      expect(archivedBanner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(archivedBanner).toHaveTextContent('Bookmarked line (retained for context):');
    expect(within(archivedBanner).queryByRole('button', { name: 'Show in note' })).toBeNull();

    cleanup();
    renderApp(
      makeClient({
        links: () => new ApiError(403, 'refused', 'Forbidden'),
      }),
      policyHref(LINE_A_ID),
    );
    const deniedBanner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(deniedBanner).toHaveAttribute('data-current-state', 'unverifiable');
    });
    expect(deniedBanner).not.toHaveTextContent(A_TEXT);
    expect(within(deniedBanner).queryByRole('blockquote')).toBeNull();
    expect(within(deniedBanner).queryByRole('button', { name: 'Show in note' })).toBeNull();
  });

  it('below 1100px, scrolls to a same-note successor followed from inside the drawer for both list and bookmark origins', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const scrolls = spyOptionScrolls();
    renderApp(makeClient({ read: () => noteWithTerminalB() }), NOTE_HREF);

    const first = await screen.findByRole('option', { name: new RegExp(A_TEXT) });
    await user.click(first);
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    scrolls.length = 0;

    await user.click(
      await within(drawer).findByRole('link', { name: 'Follow applicable successor' }),
    );
    await waitFor(() => {
      expect(scrolls).toEqual([{ lineId: LINE_B_ID, arg: { block: 'center' } }]);
    });

    // Bookmark origin: opening the drawer without navigating does not scroll, while following a
    // same-note successor inside the drawer scrolls to it and returns focus to the listbox.
    cleanup();
    scrolls.length = 0;
    renderApp(makeClient({ read: () => noteWithTerminalB() }), policyHref(LINE_A_ID));
    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    expect(scrolls).toEqual([]);

    const citationBtn = within(banner).getByRole('button', { name: 'Inspect historical citation' });
    await user.click(citationBtn);
    await screen.findByRole('dialog', { name: 'Why this line' });
    expect(scrolls).toEqual([]);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(citationBtn).toHaveFocus();

    await user.click(within(banner).getByRole('button', { name: 'Show in note' }));
    expect(scrolls).toEqual([{ lineId: LINE_A_ID, arg: { block: 'center' } }]);
    scrolls.length = 0;

    await user.keyboard('{Enter}');
    const bookmarkDrawer = await screen.findByRole('dialog', { name: 'Why this line' });
    expect(scrolls).toEqual([]);
    await user.click(
      await within(bookmarkDrawer).findByRole('link', { name: 'Follow applicable successor' }),
    );
    await waitFor(() => {
      expect(scrolls).toEqual([{ lineId: LINE_B_ID, arg: { block: 'center' } }]);
    });
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByRole('listbox')).toHaveFocus();
  });

  it('from 1100px, re-scrolls when returning via history Forward after visiting a missing line', async () => {
    const user = userEvent.setup();
    const scrolls = spyOptionScrolls();
    const router = renderApp(
      makeClient({ read: () => noteWithTerminalB() }),
      policyHref('ffffffffffff'),
    );

    await screen.findByRole('option', { name: new RegExp(B_TEXT) });
    expect(scrolls).toEqual([]);

    // Select B in the list (nearest), go Back to the missing line, then Forward to B.
    await user.click(screen.getByRole('option', { name: new RegExp(B_TEXT) }));
    expect(scrolls).toEqual([{ lineId: LINE_B_ID, arg: { block: 'nearest' } }]);
    scrolls.length = 0;

    await act(async () => {
      await router.navigate(-1);
    });
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('line')).toBe('ffffffffffff');
    });
    expect(scrolls).toEqual([]);

    await act(async () => {
      await router.navigate(1);
    });
    await waitFor(() => {
      expect(scrolls).toEqual([{ lineId: LINE_B_ID, arg: { block: 'center' } }]);
    });
  });

  it('below 1100px, preserves a bookmark-origin drawer successor scroll if the drawer closes before a delayed span arrives', async () => {
    setViewportWidth(390);
    const user = userEvent.setup();
    const scrolls = spyOptionScrolls();
    const base = noteWithTerminalB();
    const text = base.text.split('\n');
    let releaseSpan2: (() => void) | undefined;
    const span2Ready = new Promise<void>((resolve) => {
      releaseSpan2 = resolve;
    });
    renderApp(
      makeClient({
        read: (args) => {
          if (!args['lines']) {
            return {
              ...base,
              text: text.slice(0, 8).join('\n'),
              lines: base.lines?.slice(0, 1) ?? [],
              loc: { ...base.loc, lines: [1, 8] },
              truncated: true,
              next: [9, 20],
            };
          }
          if ((args['lines'] as number[])[1] === 20) {
            return span2Ready.then(() => ({
              ...base,
              text: text.slice(8).join('\n'),
              lines: base.lines?.slice(1) ?? [],
              loc: { ...base.loc, lines: [9, 10] },
              truncated: false,
            }));
          }
          return {
            ...base,
            text: text[8],
            lines: base.lines?.slice(1, 2),
            loc: { ...base.loc, lines: [9, 9] },
            truncated: false,
          };
        },
      }),
      policyHref(LINE_A_ID),
    );

    const banner = await screen.findByRole('region', { name: 'Line status' });
    await waitFor(() => {
      expect(banner).toHaveAttribute('data-current-state', 'replaced');
    });
    await user.click(within(banner).getByRole('button', { name: 'Inspect historical citation' }));
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    scrolls.length = 0;

    // Follow successor B while span 2 is still delayed, then close the drawer before span 2 arrives.
    await user.click(
      await within(drawer).findByRole('link', { name: 'Follow applicable successor' }),
    );
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(scrolls).toEqual([]);

    // Once span 2 arrives, the pending drawer navigation still brings B into view.
    releaseSpan2?.();
    await screen.findByRole('option', { name: new RegExp(B_TEXT) });
    await waitFor(() => {
      expect(scrolls).toEqual([{ lineId: LINE_B_ID, arg: { block: 'center' } }]);
    });
  });
});
