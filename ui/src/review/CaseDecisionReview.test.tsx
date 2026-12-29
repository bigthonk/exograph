import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type {
  CaseDetailPage,
  CaseListItem,
  CaseListPage,
  CaseReview,
  CaseReviewHistory,
  CaseReviewRequest,
  CasesClient,
} from '../api/cases';
import { ApiError } from '../api/client';
import type { ReadResult, Session } from '../api/generated';
import { fakeApi, signedIn, WRITER } from '../compose/testing';
import { CHECKSUM, noteLoc, obsLine } from '../provenance/testing';
import { resetCaseSession, readCaseSession, caseSessionScopeKey } from './caseSession';
import { callerKey, resetImpactProgress } from './impactProgress';
import ReviewPage from './ReviewPage';

const EVENT = 'e'.repeat(64);
const PRIOR_H = '1'.repeat(64);
const CORR_H = '2'.repeat(64);
const SEATS_H = '3'.repeat(64);
const TICKETS_H = '4'.repeat(64);
const LUNCH_H = '5'.repeat(64);
const MUSIC_H = '6'.repeat(64);
const CAP_NOTE_H = '7'.repeat(64);
const SEATS_NOTE_H = '8'.repeat(64);
const PLAN_NOTE_H = '9'.repeat(64);

const CHECKSUM_CORR = `sha256:${'b'.repeat(64)}`;
const CHECKSUM_SEATS = `sha256:${'c'.repeat(64)}`;
const CHECKSUM_SEATS_NEW = `sha256:${'d'.repeat(64)}`;
const CHECKSUM_TICKETS = `sha256:${'e'.repeat(64)}`;
const CHECKSUM_LUNCH = `sha256:${'1'.repeat(64)}`;
const CHECKSUM_MUSIC = `sha256:${'2'.repeat(64)}`;
const CHECKSUM_PLAN = `sha256:${'3'.repeat(64)}`;

const BEA: Session = {
  ...WRITER,
  mode: 'hosted',
  caller: { actor: 'person:bea', chain: ['person:bea'], identity_trust: 'credential' },
  vaults: { read: ['org'], write: ['org'] },
};

const priorRev = {
  kind: 'line' as const,
  handle: PRIOR_H,
  vault: 'org',
  note: 'capacity.md',
  checksum: CHECKSUM,
  line: 1,
  line_id: 'abcdef123456',
};

const corrRev = {
  kind: 'line' as const,
  handle: CORR_H,
  vault: 'org',
  note: 'capacity.md',
  checksum: CHECKSUM_CORR,
  line: 2,
  line_id: 'feedfacecafe',
};

const seatsRev = {
  kind: 'line' as const,
  handle: SEATS_H,
  vault: 'org',
  note: 'seating.md',
  checksum: CHECKSUM_SEATS,
  line: 5,
  line_id: '111111111111',
};

const ticketsRev = {
  kind: 'line' as const,
  handle: TICKETS_H,
  vault: 'org',
  note: 'tickets.md',
  checksum: CHECKSUM_TICKETS,
  line: 5,
  line_id: '222222222222',
};

const lunchRev = {
  kind: 'line' as const,
  handle: LUNCH_H,
  vault: 'org',
  note: 'lunch.md',
  checksum: CHECKSUM_LUNCH,
  line: 5,
  line_id: '333333333333',
};

const musicRev = {
  kind: 'line' as const,
  handle: MUSIC_H,
  vault: 'org',
  note: 'music.md',
  checksum: CHECKSUM_MUSIC,
  line: 5,
  line_id: '444444444444',
};

const capNoteRev = {
  kind: 'note' as const,
  handle: CAP_NOTE_H,
  vault: 'org',
  note: 'capacity.md',
  checksum: CHECKSUM,
};

const seatsNoteRev = {
  kind: 'note' as const,
  handle: SEATS_NOTE_H,
  vault: 'org',
  note: 'seating.md',
  checksum: CHECKSUM_SEATS,
};

const planNoteRev = {
  kind: 'note' as const,
  handle: PLAN_NOTE_H,
  vault: 'org',
  note: 'sources/plan.md',
  checksum: CHECKSUM_PLAN,
};

const itemSeats = {
  candidate: {
    revision: seatsRev,
    reason: 'decision' as const,
    observed: '2026-06-01',
    valid: ['2026-06-01', null] as [string | null, string | null],
  },
  paths: [[{ from: seatsRev, kind: 'mentions', to: capNoteRev }]],
  paths_truncated: false,
};

const itemTickets = {
  candidate: {
    revision: ticketsRev,
    reason: 'decision' as const,
    observed: '2026-06-01',
    valid: ['2026-06-01', null] as [string | null, string | null],
  },
  paths: [
    [
      { from: ticketsRev, kind: 'mentions', to: seatsNoteRev },
      { from: seatsRev, kind: 'mentions', to: capNoteRev },
    ],
  ],
  paths_truncated: false,
};

const itemLunch = {
  candidate: {
    revision: lunchRev,
    reason: 'decision' as const,
    observed: '2026-06-01',
    valid: ['2026-06-01', null] as [string | null, string | null],
  },
  paths: [[{ from: lunchRev, kind: 'served', to: capNoteRev }]],
  paths_truncated: false,
};

const itemMusic = {
  candidate: {
    revision: musicRev,
    reason: 'decision' as const,
    observed: '2026-06-01',
    valid: ['2026-06-01', null] as [string | null, string | null],
  },
  paths: [],
  paths_truncated: false,
};

const itemsAll = [itemSeats, itemTickets, itemLunch, itemMusic];

const listItem: CaseListItem = {
  event: EVENT,
  commit: 6,
  through: 5,
  recorded_at: '2026-06-04T09:00:00Z',
  expires_at: '2026-06-11T09:00:00Z',
  complete: true,
  prior: priorRev,
  correction: {
    revision: corrRev,
    observed: '2026-06-04',
    valid: ['2026-06-04', null],
  },
};

function makeListPage(overrides: Partial<CaseListPage> = {}): CaseListPage {
  return {
    version: 1,
    status: 'complete',
    complete: true,
    project: 'fair',
    scope: 'org',
    reader: 'person:bea',
    cases: [listItem],
    more: false,
    ...overrides,
  };
}

function makeDetailPage(overrides: Partial<CaseDetailPage> = {}): CaseDetailPage {
  return {
    version: 1,
    status: 'complete',
    case: {
      project: 'fair',
      scope: 'org',
      event: EVENT,
      reader: 'person:bea',
      expires_at: '2026-06-11T09:00:00Z',
    },
    before: { through: 5, prior: priorRev, complete: true },
    correction: {
      commit: 6,
      revision: corrRev,
      recorded_at: '2026-06-04T09:00:00Z',
      observed: '2026-06-04',
      valid: ['2026-06-04', null],
    },
    items: itemsAll,
    more: false,
    ...overrides,
  };
}

function defaultReads(
  overrides: Partial<Record<string, ReadResult>> = {},
): Record<string, ReadResult> {
  return {
    'capacity.md': {
      loc: { vault: 'org', note: 'capacity.md', checksum: CHECKSUM_CORR },
      text: '- [fact] The hall seats 80 people.\n- [supersedes] The hall seats 40 people.',
      lines: [
        obsLine({
          loc: { ...noteLoc(1, 'abcdef123456', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
          superseded_by: [
            { ...noteLoc(2, 'feedfacecafe', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
          ],
        }),
        obsLine({
          loc: { ...noteLoc(2, 'feedfacecafe', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
          category: 'supersedes',
        }),
      ],
      truncated: false,
    },
    'seating.md': {
      loc: { vault: 'org', note: 'seating.md', checksum: CHECKSUM_SEATS },
      text: '\n\n\n\n- [decision] Set out 80 chairs.',
      lines: [
        obsLine({
          loc: { ...noteLoc(5, '111111111111', 'org', 'seating.md'), checksum: CHECKSUM_SEATS },
        }),
      ],
      truncated: false,
    },
    'tickets.md': {
      loc: { vault: 'org', note: 'tickets.md', checksum: CHECKSUM_TICKETS },
      text: '\n\n\n\n- [decision] Sell 80 tickets.',
      lines: [
        obsLine({
          loc: { ...noteLoc(5, '222222222222', 'org', 'tickets.md'), checksum: CHECKSUM_TICKETS },
        }),
      ],
      truncated: false,
    },
    'lunch.md': {
      loc: { vault: 'org', note: 'lunch.md', checksum: CHECKSUM_LUNCH },
      text: '\n\n\n\n- [decision] Serve lentil soup.',
      lines: [
        obsLine({
          loc: { ...noteLoc(5, '333333333333', 'org', 'lunch.md'), checksum: CHECKSUM_LUNCH },
        }),
      ],
      truncated: false,
    },
    'music.md': {
      loc: { vault: 'org', note: 'music.md', checksum: CHECKSUM_MUSIC },
      text: '\n\n\n\n- [decision] Book a string quartet.',
      lines: [
        obsLine({
          loc: { ...noteLoc(5, '444444444444', 'org', 'music.md'), checksum: CHECKSUM_MUSIC },
        }),
      ],
      truncated: false,
    },
    'sources/plan.md': {
      loc: { vault: 'org', note: 'sources/plan.md', checksum: CHECKSUM_PLAN },
      text: '# Plan\nVenue plan.',
      truncated: false,
    },
    ...overrides,
  };
}

function setupCaseUi({
  url = '/review?vault=org&note=capacity.md&line=abcdef123456&correction=feedfacecafe',
  session = BEA,
  reads = defaultReads(),
  cases,
}: {
  url?: string;
  session?: Session;
  reads?: Record<string, ReadResult>;
  cases: Partial<CasesClient>;
}) {
  const submitCalls: CaseReviewRequest[] = [];
  const base = fakeApi((route, args) => {
    if (route === 'review') return { items: [], total: 0, more: false };
    if (route === 'read') {
      const note = (args as { note?: string }).note ?? '';
      const result = reads[note];
      if (!result) return new ApiError(404, 'not_found', `no note ${note}`);
      return result;
    }
    if (route === 'links') return { more: false, edges: [] };
    return new Error(`unexpected route ${route}`);
  });

  const casesClient: CasesClient = {
    listCases: cases.listCases ?? (() => Promise.resolve(makeListPage())),
    readCase: cases.readCase ?? (() => Promise.resolve(makeDetailPage())),
    readReviews: cases.readReviews ?? (() => Promise.resolve({ event: EVENT, reviews: [] })),
    submitReview: async (body, options) => {
      submitCalls.push(body);
      if (cases.submitReview) return cases.submitReview(body, options);
      return {
        id: 'a'.repeat(64),
        event: body.event,
        candidate: body.candidate,
        verdict: body.verdict,
        evidence: typeof body.evidence === 'string' ? corrRev : planNoteRev,
        reviewer: session.caller.chain.join(' > '),
        identity_trust: session.caller.identity_trust,
        provenance: 'human',
        recorded_at: '2026-06-04T09:05:00Z',
        ...(body.amends ? { amends: body.amends } : {}),
        ...(body.verifies ? { verifies: body.verifies } : {}),
      };
    },
  };

  const api = { ...base, cases: casesClient };
  const rendered = render(
    signedIn(
      <Routes>
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/inspect" element={<h1>Inspector</h1>} />
      </Routes>,
      { api, path: url, session },
    ),
  );
  return { ...rendered, api, base, submitCalls, user: userEvent.setup() };
}

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
  resetCaseSession();
  resetImpactProgress();
});

describe('CaseDecisionReview inside CorrectionImpact', () => {
  it('shows original correction, exact revisions, paths and gaps; viewing, inspecting or skipping never submits a verdict', async () => {
    const { submitCalls, base, user } = setupCaseUi({
      cases: {
        readCase: () =>
          Promise.resolve(
            makeDetailPage({
              items: [itemSeats, itemTickets, itemMusic],
              more: true,
              cursor: 'page2',
              status: 'partial',
            }),
          ),
      },
    });

    await screen.findByText(/Set out 80 chairs/);
    expect(screen.getByText(/Original \(before correction\)/)).toBeInTheDocument();
    expect(screen.getByText(/Sell 80 tickets/)).toBeInTheDocument();
    expect(screen.getByText(/Book a string quartet/)).toBeInTheDocument();
    expect(screen.getByText(/No captured path to the corrected line/)).toBeInTheDocument();
    expect(screen.getByText(/Unread candidate pages remain/)).toBeInTheDocument();

    // Mark tickets inspected (personal browser progress): independent of service verdicts!
    await user.click(
      screen.getByRole('button', { name: 'Mark inspected: tickets.md, line 222222222222' }),
    );
    expect(screen.getByText(/1 of 3 loaded inspected/)).toBeInTheDocument();
    expect(screen.getByText(/0 judged · 3 unreviewed/)).toBeInTheDocument();

    // Skip music: still unreviewed, never submits a verdict!
    await user.click(screen.getByRole('button', { name: 'Skip: music.md, line 444444444444' }));
    expect(screen.getByText(/0 judged · 3 unreviewed \(1 skipped\)/)).toBeInTheDocument();

    // Verify ZERO verdicts were submitted and ZERO graph writes happened.
    expect(submitCalls).toHaveLength(0);
    expect(base.calls.some((c) => c.tool === 'note_append')).toBe(false);

    // Shown candidates were recorded separately from verdicts (excluding unread page 2).
    const scopeKey = caseSessionScopeKey({ project: 'fair', scope: 'org', event: EVENT });
    const sessionState = readCaseSession(callerKey(BEA), scopeKey).session;
    expect(sessionState.shown).toEqual([SEATS_H, TICKETS_H, MUSIC_H]);
    expect(sessionState.shown).not.toContain(LUNCH_H);
    expect(sessionState.skipped).toEqual([MUSIC_H]);
  });

  it('keeps other reviewers and agent-reported verdicts hidden until submission, then reveals conflict and history', async () => {
    const history: CaseReview[] = [
      {
        id: '1'.repeat(64),
        event: EVENT,
        candidate: SEATS_H,
        verdict: 'retain',
        evidence: planNoteRev,
        reviewer: 'person:alex',
        identity_trust: 'credential',
        provenance: 'human',
        recorded_at: '2026-06-04T09:01:00Z',
      },
      {
        id: '2'.repeat(64),
        event: EVENT,
        candidate: SEATS_H,
        verdict: 'uncertain',
        evidence: corrRev,
        reviewer: 'person:alex > agent:helper',
        identity_trust: 'credential',
        provenance: 'agent_reported',
        recorded_at: '2026-06-04T09:02:00Z',
      },
    ];

    const { submitCalls, user } = setupCaseUi({
      cases: {
        readReviews: () => Promise.resolve({ event: EVENT, reviews: [...history] }),
        submitReview: (body) => {
          const saved: CaseReview = {
            id: '3'.repeat(64),
            event: body.event,
            candidate: body.candidate,
            verdict: body.verdict,
            evidence: corrRev,
            reviewer: 'person:bea',
            identity_trust: 'credential',
            provenance: 'human',
            recorded_at: '2026-06-04T09:03:00Z',
          };
          history.push(saved);
          return Promise.resolve(saved);
        },
      },
    });

    await screen.findByText(/Set out 80 chairs/);
    const seatsCard = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    expect(seatsCard).not.toBeNull();

    // Before Bea submits: NO hint of Alex's verdict, agent:helper, or conflict anywhere in the DOM!
    expect(seatsCard).toHaveTextContent(/Independent review: other reviewers' judgments/);
    expect(seatsCard).not.toHaveTextContent(
      /person:alex|agent:helper|Conflicting|Retain|Uncertain/i,
    );

    // Open judgment form -> choose Revise + Correction line -> confirm -> save.
    await user.click(within(seatsCard).getByRole('button', { name: /Record judgment/ }));
    expect(within(seatsCard).getByRole('radio', { name: 'Revise' })).toHaveFocus();
    await user.click(within(seatsCard).getByRole('radio', { name: 'Revise' }));
    await user.click(within(seatsCard).getByRole('radio', { name: /Correction line/ }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Review and confirm' }));

    expect(within(seatsCard).getByText(/Confirm judgment before saving/)).toBeInTheDocument();
    expect(
      within(seatsCard).getByText(/No graph notes or decisions will be edited/),
    ).toBeInTheDocument();
    expect(submitCalls).toHaveLength(0);

    await user.click(within(seatsCard).getByRole('button', { name: 'Confirm and save judgment' }));

    expect(submitCalls).toHaveLength(1);
    expect(submitCalls[0]).toMatchObject({
      event: EVENT,
      candidate: SEATS_H,
      verdict: 'revise',
      evidence: CORR_H,
    });

    // After submission: Bea's verdict AND Alex's disagreement & agent-reported history are revealed!
    await within(seatsCard).findByText(/Your saved judgment:/);
    expect(within(seatsCard).getByText('Verdict: Revise')).toBeInTheDocument();
    expect(within(seatsCard).getByText('Conflicting judgments')).toBeInTheDocument();
    expect(seatsCard).toHaveTextContent(/person:alex/);
    expect(seatsCard).toHaveTextContent(/agent:helper/);
    expect(within(seatsCard).getByText('Judgment history (3)')).toBeInTheDocument();
  });

  it('supports note-reference evidence lookup, idempotent retry on transient failure, and attributed amendment', async () => {
    const history: CaseReview[] = [];
    let failOnce = true;

    const { submitCalls, user } = setupCaseUi({
      cases: {
        readReviews: () => Promise.resolve({ event: EVENT, reviews: [...history] }),
        submitReview: (body) => {
          if (failOnce) {
            failOnce = false;
            return Promise.reject(
              new ApiError(503, 'case_unavailable', 'lock busy; retry', undefined, undefined, 5),
            );
          }
          const saved: CaseReview = {
            id: (history.length + 1).toString(16).repeat(64),
            event: body.event,
            candidate: body.candidate,
            verdict: body.verdict,
            evidence: typeof body.evidence === 'string' ? corrRev : planNoteRev,
            reviewer: 'person:bea',
            identity_trust: 'credential',
            provenance: 'human',
            recorded_at: `2026-06-04T09:0${String(history.length + 1)}:00Z`,
            ...(body.amends ? { amends: body.amends } : {}),
          };
          history.push(saved);
          return Promise.resolve(saved);
        },
      },
    });

    await screen.findByText(/Serve lentil soup/);
    const lunchCard = document.querySelector(`[data-case-candidate="${LUNCH_H}"]`) as HTMLElement;

    await user.click(within(lunchCard).getByRole('button', { name: /Record judgment/ }));
    await user.click(within(lunchCard).getByRole('radio', { name: 'Retain' }));
    await user.click(
      within(lunchCard).getByRole('radio', { name: /Another pre-change note in org/ }),
    );
    await user.type(within(lunchCard).getByLabelText(/Note path in org/), 'sources/plan.md');
    await user.click(within(lunchCard).getByRole('button', { name: 'Look up revision' }));
    expect(within(lunchCard).getByLabelText(/Note checksum/)).toHaveValue(CHECKSUM_PLAN);

    await user.click(within(lunchCard).getByRole('button', { name: 'Review and confirm' }));
    await user.click(within(lunchCard).getByRole('button', { name: 'Confirm and save judgment' }));

    // First attempt failed with 503: alert shows retry and keeps exact same request_id!
    const alert = await within(lunchCard).findByRole('alert');
    expect(alert).toHaveTextContent(/lock busy/);
    expect(alert).toHaveTextContent(/wait 5s/);
    await user.click(within(lunchCard).getByRole('button', { name: 'Retry submission' }));

    await within(lunchCard).findByText('Verdict: Retain');
    expect(submitCalls).toHaveLength(2);
    expect(submitCalls[1]?.request_id).toBe(submitCalls[0]?.request_id);
    expect(submitCalls[1]?.evidence).toEqual({
      project: 'fair',
      vault: 'org',
      note: 'sources/plan.md',
      checksum: CHECKSUM_PLAN,
    });

    // Amend judgment: sends amends + a NEW request_id and preserves history.
    await user.click(within(lunchCard).getByRole('button', { name: /Amend judgment/ }));
    await user.click(within(lunchCard).getByRole('radio', { name: 'Uncertain' }));
    await user.click(within(lunchCard).getByRole('radio', { name: /Correction line/ }));
    await user.click(within(lunchCard).getByRole('button', { name: 'Review and confirm' }));
    await user.click(within(lunchCard).getByRole('button', { name: 'Confirm and save judgment' }));

    await within(lunchCard).findByText('Verdict: Uncertain');
    expect(submitCalls).toHaveLength(3);
    expect(submitCalls[2]?.amends).toBe('1'.repeat(64));
    expect(submitCalls[2]?.request_id).not.toBe(submitCalls[1]?.request_id);
    expect(within(lunchCard).getByText('Amended (2 versions)')).toBeInTheDocument();
    expect(within(lunchCard).getByText('Judgment history (2)')).toBeInTheDocument();
  });

  it('handles stale candidates and 409 review_conflict without silently retargeting', async () => {
    const staleReads = defaultReads({
      'seating.md': {
        loc: { vault: 'org', note: 'seating.md', checksum: CHECKSUM_SEATS_NEW },
        text: '\n\n\n\n- [decision] Set out 40 chairs.',
        truncated: false,
      },
    });

    const { user } = setupCaseUi({
      reads: staleReads,
      cases: {
        submitReview: () =>
          Promise.reject(
            new ApiError(
              409,
              'review_conflict',
              'check the revision, request ID and latest reviews',
            ),
          ),
      },
    });

    await screen.findByText(/Stale candidate · note changed/);
    const seatsCard = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    // Never substitutes the newer file's text ("40 chairs") for pre-change text!
    expect(seatsCard).not.toHaveTextContent(/Set out 40 chairs/);

    await user.click(within(seatsCard).getByRole('button', { name: /Record judgment/ }));
    await user.click(within(seatsCard).getByRole('radio', { name: 'Revise' }));
    await user.click(within(seatsCard).getByRole('radio', { name: /Correction line/ }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Review and confirm' }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Confirm and save judgment' }));

    const alert = await within(seatsCard).findByRole('alert');
    expect(alert).toHaveTextContent(/Conflict \(409\)/);
    expect(within(seatsCard).getByText('Unreviewed')).toBeInTheDocument();
  });

  it('preserves assigned presentation order across interruptions and recovers saved verdicts on a fresh client', async () => {
    const savedHistory: CaseReview[] = [
      {
        id: 'a'.repeat(64),
        event: EVENT,
        candidate: LUNCH_H,
        verdict: 'retain',
        evidence: planNoteRev,
        reviewer: 'person:bea',
        identity_trust: 'credential',
        provenance: 'human',
        recorded_at: '2026-06-04T09:05:00Z',
      },
    ];

    // Visit 1: server presents [tickets, seats].
    const firstVisit = setupCaseUi({
      cases: {
        readCase: () => Promise.resolve(makeDetailPage({ items: [itemTickets, itemSeats] })),
        readReviews: () => Promise.resolve({ event: EVENT, reviews: savedHistory }),
      },
    });
    await screen.findByText(/Sell 80 tickets/);
    const firstOrder = Array.from(document.querySelectorAll('[data-case-candidate]')).map((el) =>
      el.getAttribute('data-case-candidate'),
    );
    expect(firstOrder).toEqual([TICKETS_H, SEATS_H]);
    firstVisit.unmount();
    resetCaseSession();

    // Visit 2 (interrupted & resumed): server returns [seats, tickets], UI preserves [tickets, seats]!
    const resumed = setupCaseUi({
      cases: {
        readCase: () => Promise.resolve(makeDetailPage({ items: [itemSeats, itemTickets] })),
        readReviews: () => Promise.resolve({ event: EVENT, reviews: savedHistory }),
      },
    });
    await screen.findByText(/Sell 80 tickets/);
    const resumedOrder = Array.from(document.querySelectorAll('[data-case-candidate]')).map((el) =>
      el.getAttribute('data-case-candidate'),
    );
    expect(resumedOrder).toEqual([TICKETS_H, SEATS_H]);
    resumed.unmount();

    // Fresh authorized client (empty localStorage): opens /review, clicks case, recovers saved verdict!
    window.localStorage.clear();
    resetCaseSession();
    resetImpactProgress();
    const fresh = setupCaseUi({
      url: '/review',
      cases: {
        listCases: () => Promise.resolve(makeListPage()),
        readCase: () => Promise.resolve(makeDetailPage()),
        readReviews: () => Promise.resolve({ event: EVENT, reviews: savedHistory }),
      },
    });
    const openLink = await screen.findByRole('link', { name: 'Open decision review' });
    await fresh.user.click(openLink);
    await screen.findByText(/Serve lentil soup/);
    const lunchCard = document.querySelector(`[data-case-candidate="${LUNCH_H}"]`) as HTMLElement;
    expect(within(lunchCard).getByText('Verdict: Retain')).toBeInTheDocument();
    expect(screen.getByText(/0 of 4 loaded inspected/)).toBeInTheDocument();
  });

  it('clears restricted case data on revoked access, handles expired cases, 503 history failures, and Escape cancellation', async () => {
    let revoked = false;
    const { user, unmount } = setupCaseUi({
      cases: {
        readCase: () =>
          revoked
            ? Promise.reject(new ApiError(404, 'not_found', 'no revision case found'))
            : Promise.resolve(makeDetailPage()),
        readReviews: () =>
          revoked
            ? Promise.reject(new ApiError(404, 'not_found', 'no revision case found'))
            : Promise.resolve({ event: EVENT, reviews: [] }),
        submitReview: () => {
          revoked = true;
          return Promise.reject(new ApiError(404, 'not_found', 'no revision case found'));
        },
      },
    });

    await screen.findByText(/Set out 80 chairs/);
    const seatsCard = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;

    // Escape closes editor and restores focus to Record judgment button.
    const recordBtn = within(seatsCard).getByRole('button', { name: /Record judgment/ });
    await user.click(recordBtn);
    await user.keyboard('{Escape}');
    expect(recordBtn).toHaveFocus();

    // Submit after access revocation clears case data immediately.
    await user.click(recordBtn);
    await user.click(within(seatsCard).getByRole('radio', { name: 'Revise' }));
    await user.click(within(seatsCard).getByRole('radio', { name: /Correction line/ }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Review and confirm' }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Confirm and save judgment' }));

    const accessAlert = await screen.findByRole('alert');
    expect(accessAlert).toHaveTextContent(/unavailable with your current access/);
    expect(screen.queryByText(/Set out 80 chairs/)).toBeNull();
    unmount();

    // 503 on readReviews never masquerades as empty reviews and disables submission.
    const unavailable = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: () => Promise.resolve(makeDetailPage()),
        readReviews: () => Promise.reject(new ApiError(503, 'case_unavailable', 'history damaged')),
      },
    });
    const histAlert = await screen.findByRole('alert');
    expect(histAlert).toHaveTextContent(/Do not assume this case is unreviewed/);
    const card2 = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    await unavailable.user.click(within(card2).getByRole('button', { name: /Record judgment/ }));
    expect(within(card2).getByRole('button', { name: 'Review and confirm' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    unavailable.unmount();

    // cursor_expired on Load more candidates restarts cleanly from page 1.
    let pageCalls = 0;
    let resolvePending: ((page: CaseDetailPage) => void) | undefined;
    const paging = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: (_event, query) => {
          pageCalls += 1;
          if (!query?.cursor) {
            return Promise.resolve(
              makeDetailPage({
                items: [itemSeats],
                more: true,
                cursor: 'cur-1',
                status: 'partial',
              }),
            );
          }
          if (pageCalls === 2) {
            return new Promise<CaseDetailPage>((resolve) => {
              resolvePending = resolve;
            });
          }
          return Promise.reject(new ApiError(410, 'cursor_expired', 'cursor expired'));
        },
        readReviews: (): Promise<CaseReviewHistory> =>
          Promise.resolve({ event: EVENT, reviews: [] }),
      },
    });
    const loadMoreBtn = await screen.findByRole('button', { name: 'Load more candidates' });
    await paging.user.click(loadMoreBtn);
    await paging.user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Load more candidates' })).toHaveFocus();
    act(() => {
      resolvePending?.(makeDetailPage({ items: [itemTickets], more: false }));
    });
    await paging.user.click(screen.getByRole('button', { name: 'Load more candidates' }));
    expect(await screen.findByText(/Reloaded from page 1/)).toBeInTheDocument();
    paging.unmount();
  });
});
