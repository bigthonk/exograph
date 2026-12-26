// End-to-end Inspector tests for deep-linked obsolete decision status (issue #970):
// two replacements, future changes and effective dates, withdrawal, conflict/branching,
// revoked access (initial, mid-verification, and session change across banner + WhyPanel),
// no transient Current badge while loading or switching lines (including out-of-order
// responses), Retry-After handling, separate citation and successor actions keeping as_of,
// browser back, narrow layouts, and keyboard Tab reachability.

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, type ApiClient } from '../api/client';
import type { Link, ObsLine, ReadResult, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import { SessionContext } from '../app/session-context';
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
    setViewportWidth(1280);
  });

  it('follows a bookmarked link through two replacements to the applicable successor and returns on browser back', async () => {
    const user = userEvent.setup();
    const router = renderApp(makeClient({}), policyHref(LINE_A_ID));

    const banner = await screen.findByRole('region', { name: 'Decision status' });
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
    const nextBanner = await screen.findByRole('region', { name: 'Decision status' });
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
    const backBanner = await screen.findByRole('region', { name: 'Decision status' });
    await waitFor(() => {
      expect(backBanner).toHaveAttribute('data-current-state', 'replaced');
    });
  });

  it('respects selected effective date and inspects an archived hidden citation in one click while keeping as_of', async () => {
    const user = userEvent.setup();
    const router = renderApp(makeClient({}), policyHref(LINE_A_ID, '2026-11-10'));

    const banner = await screen.findByRole('region', { name: 'Decision status' });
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
      expect(screen.getByRole('region', { name: 'Decision status' })).toHaveAttribute(
        'data-current-state',
        'replaced',
      );
    });
    const midBanner = screen.getByRole('region', { name: 'Decision status' });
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
      expect(screen.getByRole('region', { name: 'Decision status' })).toHaveAttribute(
        'data-current-state',
        'current',
      );
    });
  });

  it('shows withdrawn for an explicitly ended decision', async () => {
    renderApp(makeClient({}), policyHref(LINE_WITHDRAWN_ID));
    const banner = await screen.findByRole('region', { name: 'Decision status' });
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
    const banner = await screen.findByRole('region', { name: 'Decision status' });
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

    const disputedBanner = await screen.findByRole('region', { name: 'Decision status' });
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
    const branchBanner = await screen.findByRole('region', { name: 'Decision status' });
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
    const banner = await screen.findByRole('region', { name: 'Decision status' });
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

    const banner = await screen.findByRole('region', { name: 'Decision status' });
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

    const banner = await screen.findByRole('region', { name: 'Decision status' });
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

    const banner = await screen.findByRole('region', { name: 'Decision status' });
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
    const banner = await screen.findByRole('region', { name: 'Decision status' });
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
      expect(screen.getByRole('region', { name: 'Decision status' })).toHaveAttribute(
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
    const banner = await screen.findByRole('region', { name: 'Decision status' });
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
      expect(screen.getByRole('region', { name: 'Decision status' })).toHaveAttribute(
        'data-current-state',
        'current',
      );
    });
    externalDisputed = true;
    await act(async () => {
      await router.navigate(policyHref(LINE_A_ID));
    });
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Decision status' })).toHaveTextContent('Disputed');
    });
    expect(
      within(screen.getByRole('region', { name: 'Decision status' })).queryByRole('link', {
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

    const banner = await screen.findByRole('region', { name: 'Decision status' });
    expect(banner).toHaveAttribute('data-current-state', 'loading');
    expect(within(banner).queryByText('Current')).toBeNull();
    await waitFor(() => {
      expect((pending.get(LINE_DISPUTED_ID)?.length ?? 0) > 0).toBe(true);
    });

    // Leave LINE_DISPUTED_ID PENDING, then navigate to LINE_B_ID.
    await act(async () => {
      await router.navigate(policyHref(LINE_B_ID));
    });
    expect(screen.getByRole('region', { name: 'Decision status' })).toHaveAttribute(
      'data-current-state',
      'loading',
    );
    expect(
      within(screen.getByRole('region', { name: 'Decision status' })).queryByText('Current'),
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
      expect(screen.getByRole('region', { name: 'Decision status' })).toHaveAttribute(
        'data-current-state',
        'replaced',
      );
    });

    // Now resolve the STALE LINE_DISPUTED_ID request (which would yield 'current'):
    // the active 'replaced' verdict for LINE_B_ID must NOT be overwritten.
    act(() => {
      for (const resolve of pending.get(LINE_DISPUTED_ID) ?? [])
        resolve({ more: false, edges: [] });
    });
    await Promise.resolve();
    expect(screen.getByRole('region', { name: 'Decision status' })).toHaveAttribute(
      'data-current-state',
      'replaced',
    );
  });

  it('respects server Retry-After on verification retry', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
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
      const banner = await screen.findByRole('region', { name: 'Decision status' });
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
    const banner = await screen.findByRole('region', { name: 'Decision status' });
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
        expect(screen.getByRole('region', { name: 'Decision status' })).toHaveAttribute(
          'data-current-state',
          'replaced',
        );
      });
      expect(asked).toContain(LINE_B_ID);
      expect(asked).not.toContain(LINE_A_ID);
    } finally {
      rafSpy.mockRestore();
      cafSpy.mockRestore();
    }
  });
});
